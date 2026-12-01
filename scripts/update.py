#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
台股盯盤 App 的每日資料更新程式（給 GitHub Actions 執行）

做的事：
  1. 抓證交所（上市）與櫃買中心（上櫃）的盤後資料：日K、三大法人
  2. 抓加權指數、除權息、本益比／殖利率、月營收
  3. 每天存成 data/days/YYYY-MM-DD.json（會提交回儲存庫，累積歷史）
  4. 產生網站用的 site/data/market.json 與 site/data/hist/代號.json

只用 Python 標準函式庫，不需要安裝套件。

用法：
  python scripts/update.py                 # 平常：補最近 7 天缺的資料
  python scripts/update.py --backfill 200  # 第一次：回補最近 200 個交易日
  python scripts/update.py --build-only    # 不抓資料，只重新產生網站
"""
import argparse, datetime as dt, glob, json, os, re, shutil, sys, time
import urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
DAYS = os.path.join(DATA, "days")
SITE = os.path.join(ROOT, "site")
TZ = dt.timezone(dt.timedelta(hours=8))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

KEEP_DAYS = 130     # market.json 每檔保留的交易日數（App 一次載入）
HIST_DAYS = 300     # 個股詳細頁的歷史日數（點進個股才載入）
INST_DAYS = 20      # market.json 保留的法人日數（個股頁會再載入完整的）
PRUNE_DAYS = 420    # data/days 最多保留幾天
GAP = {"www.twse.com.tw": 4.0, "www.tpex.org.tw": 2.5, "openapi.twse.com.tw": 1.0}

# 只保留普通股（1000~9999）與 ETF（00 開頭），排除權證等
KEEP = re.compile(r"^([1-9]\d{3}|00\d{2,4}[A-Z]?)$")

STATUS = {"runAt": "", "notes": [], "errors": [], "days": {}}


def log(msg):
    print(msg, flush=True)


def note_err(msg):
    log("  ❌ " + msg)
    STATUS["errors"].append(msg)


# ---------------------------------------------------------------- 網路
_last = {}
_fail = {}


def get_json(url, tries=3):
    host = urllib.parse.urlparse(url).netloc
    if _fail.get(host, 0) >= 4:
        raise RuntimeError(f"{host} 連續失敗太多次，本次執行先略過")
    for t in range(tries):
        wait = GAP.get(host, 2.0) - (time.time() - _last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        _last[host] = time.time()
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8"})
            with urllib.request.urlopen(req, timeout=45) as r:
                txt = r.read().decode("utf-8-sig", errors="replace").strip()
            if not txt or txt[0] not in "[{":
                raise ValueError("回應不是 JSON（可能被網站防護擋下）：" + txt[:60].replace("\n", " "))
            _fail[host] = 0
            return json.loads(txt)
        except Exception as e:  # noqa
            log(f"  ⚠ 第 {t + 1} 次失敗：{url}\n     {e}")
            time.sleep(10 * (t + 1))
    _fail[host] = _fail.get(host, 0) + 1
    raise RuntimeError(f"抓取失敗：{url}")


# ---------------------------------------------------------------- 解析工具
def clean(s):
    return re.sub(r"<[^>]+>", "", str(s if s is not None else "")).replace("=", "").replace('"', "").strip()


def num(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = clean(s).replace(",", "").replace("+", "").replace(" ", "")
    if s in ("", "-", "--", "---", "----", "N/A", "除權", "除息", "除權息", "X"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def tables(j):
    """找出回應裡所有 {fields:[...], data:[[...]]} 形式的表格（證交所／櫃買新版網站都是這個格式）"""
    out = []

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("fields"), list) and isinstance(o.get("data"), list):
                out.append(o)
            for v in o.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                if isinstance(v, dict):
                    walk(v)
    walk(j)
    return out


def col(fields, *pats, exclude=None):
    f = [re.sub(r"\s", "", clean(x)) for x in fields]
    for p in pats:
        for i, x in enumerate(f):
            if re.search(p, x) and not (exclude and re.search(exclude, x)):
                return i
    return -1


def roc_date(s):
    """'115/11/20'、'115年11月20日'、'1151120'、'2026/11/20'、'20261120' → '2026-11-20'"""
    s = clean(s)
    m = re.search(r"(\d{2,4})\s*[/\-年.]\s*(\d{1,2})\s*[/\-月.]\s*(\d{1,2})", s)
    if not m:
        m = re.match(r"^(\d{3,4})(\d{2})(\d{2})$", s)
    if not m:
        return None
    y = int(m.group(1))
    if y < 1911:
        y += 1911
    return f"{y:04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


def roc_ym(s):
    s = clean(s)
    m = re.search(r"(\d{2,4})\s*[/\-年.]\s*(\d{1,2})", s) or re.match(r"^(\d{3,4})(\d{2})$", s)
    if not m:
        return None
    y = int(m.group(1))
    if y < 1911:
        y += 1911
    return f"{y:04d}-{int(m.group(2)):02d}"


def r2(x):
    return None if x is None else round(x, 2)


# ---------------------------------------------------------------- 行情
def parse_prices(j):
    res = {}
    for t in tables(j):
        F = t["fields"]
        ic, icl = col(F, r"代號"), col(F, r"^收盤")
        if ic < 0 or icl < 0:
            continue
        io, ih, il = col(F, r"^開盤"), col(F, r"^最高"), col(F, r"^最低")
        iv = col(F, r"成交股數", r"成交量")
        isg, idf, ich = col(F, r"漲跌\(\+/-\)"), col(F, r"漲跌價差"), col(F, r"^漲跌$")
        inm = col(F, r"名稱")
        for r in t["data"]:
            if len(r) <= max(ic, icl):
                continue
            code = clean(r[ic])
            if not KEEP.match(code):
                continue
            o, h, l, c = (num(r[i]) if i >= 0 else None for i in (io, ih, il, icl))
            if not (o and h and l and c):
                continue
            v = num(r[iv]) if iv >= 0 else 0
            chg, flag = None, ""
            if isg >= 0 and idf >= 0:
                sg, d = clean(r[isg]), num(r[idf])
                if "X" in sg.upper():
                    flag = "X"
                if d is not None:
                    chg = -d if "-" in sg else (d if ("+" in sg or d == 0) else None)
            elif ich >= 0:
                chg = num(r[ich])
            res[code] = {"n": clean(r[inm]) if inm >= 0 else code, "v": [o, h, l, c, round((v or 0) / 1000), r2(chg), flag]}
    return res


def parse_openapi_twse(rows, want_date):
    """備援：OpenAPI STOCK_DAY_ALL（只有最新一天）"""
    res = {}
    for r in rows:
        if roc_date(r.get("Date", "")) not in (want_date, None):
            return {}
        code = clean(r.get("Code"))
        if not KEEP.match(code):
            continue
        o, h, l, c = (num(r.get(k)) for k in ("OpeningPrice", "HighestPrice", "LowestPrice", "ClosingPrice"))
        if not (o and h and l and c):
            continue
        res[code] = {"n": clean(r.get("Name")), "v": [o, h, l, c, round((num(r.get("TradeVolume")) or 0) / 1000), r2(num(r.get("Change"))), ""]}
    return res


def parse_openapi_tpex(rows, want_date):
    res = {}
    for r in rows:
        if roc_date(r.get("Date", "")) not in (want_date, None):
            return {}
        code = clean(r.get("SecuritiesCompanyCode"))
        if not KEEP.match(code):
            continue
        o, h, l, c = (num(r.get(k)) for k in ("Open", "High", "Low", "Close"))
        if not (o and h and l and c):
            continue
        res[code] = {"n": clean(r.get("CompanyName")), "v": [o, h, l, c, round((num(r.get("TradingShares")) or 0) / 1000), r2(num(r.get("Change"))), ""]}
    return res


# ---------------------------------------------------------------- 三大法人
def parse_inst(j, n_cols_fallback):
    """回傳 {代號: [外資, 投信, 自營商]}，單位：張"""
    res = {}
    for t in tables(j):
        checked = bad = 0
        F = t["fields"]
        ic = col(F, r"代號")
        jf = col(F, r"外.*資.*不含.*買賣超", r"外陸資.*買賣超", r"外資及陸資.*買賣超")
        jt = col(F, r"投信.*買賣超")
        jd = col(F, r"^自營商.*買賣超", exclude=r"外資|自行|避險")
        ds, dh = col(F, r"自營商.*自行.*買賣超"), col(F, r"自營商.*避險.*買賣超")
        byname = ic >= 0 and jf >= 0 and jt >= 0
        if not byname:
            # 欄名認不出來時，用已知的欄位位置（證交所 T86 19 欄；櫃買 dailyTrade 24 欄）
            if len(F) in n_cols_fallback:
                ic, jf, jt, jd = n_cols_fallback[len(F)]
                ds = dh = -1
                log(f"  （法人欄名認不出來，依欄位位置讀取，共 {len(F)} 欄）")
            else:
                note_err(f"法人表格欄位無法辨識：{[clean(x) for x in F][:8]}…")
                continue
        for r in t["data"]:
            if len(r) <= max(ic, jf, jt):
                continue
            code = clean(r[ic])
            if not KEEP.match(code):
                continue
            f, tt = num(r[jf]) or 0, num(r[jt]) or 0
            if jd >= 0:
                d = num(r[jd]) or 0
            else:
                d = (num(r[ds]) or 0 if ds >= 0 else 0) + (num(r[dh]) or 0 if dh >= 0 else 0)
            res[code] = [round(f / 1000), round(tt / 1000), round(d / 1000)]
            jtot = col(F, r"三大法人.*買賣超", r"合計") if byname else len(F) - 1
            if 0 <= jtot < len(r) and num(r[jtot]) is not None:
                checked += 1
                if abs(f + tt + d - num(r[jtot])) > 2000:
                    bad += 1
        if checked and bad > checked * 0.1:
            note_err(f"法人資料加總對不上（{bad}/{checked} 檔），欄位可能改版，請檢查")
    return res


# ---------------------------------------------------------------- 每日資料
def day_path(d):
    return os.path.join(DAYS, d + ".json")


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj, compact=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":") if compact else None, indent=None if compact else 1)
    os.replace(tmp, path)


def fetch_day(d, cal, latest):
    """抓一天的資料；已完整的部分不重抓"""
    ymd = d.replace("-", "")
    slash = d.replace("-", "/")
    day = load_json(day_path(d), {"d": d, "s": {}, "i": {}, "n": {}, "m": {}, "ok": {}})
    ok = day.setdefault("ok", {})

    # 上市行情
    if not ok.get("twse"):
        try:
            p = parse_prices(get_json(f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={ymd}&type=ALLBUT0999&response=json"))
            if not p and latest:
                log("  上市 MI_INDEX 沒資料，改用 OpenAPI 備援")
                p = parse_openapi_twse(get_json("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"), d)
            if p:
                for c, x in p.items():
                    day["s"][c], day["n"][c], day["m"][c] = x["v"], x["n"], "上市"
                ok["twse"] = len(p)
                log(f"  上市行情 {len(p)} 檔")
            else:
                if d < today():
                    cal.setdefault("closed", [])
                    if d not in cal["closed"]:
                        cal["closed"].append(d)
                log("  上市沒有資料（休市或尚未公布）")
                return None
        except Exception as e:
            note_err(f"{d} 上市行情：{e}")
            if not day["s"]:
                return None

    # 上櫃行情
    if not ok.get("tpex"):
        try:
            p = parse_prices(get_json(f"https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes?date={slash}&response=json"))
            if not p and latest:
                p = parse_openapi_tpex(get_json("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"), d)
            if p:
                for c, x in p.items():
                    day["s"][c], day["n"][c], day["m"][c] = x["v"], x["n"], "上櫃"
                ok["tpex"] = len(p)
                log(f"  上櫃行情 {len(p)} 檔")
        except Exception as e:
            note_err(f"{d} 上櫃行情：{e}")

    # 上市三大法人
    if not ok.get("inst_twse"):
        try:
            ins = parse_inst(get_json(f"https://www.twse.com.tw/rwd/zh/fund/T86?date={ymd}&selectType=ALLBUT0999&response=json"), {19: (0, 4, 10, 11)})
            if ins:
                day["i"].update(ins)
                ok["inst_twse"] = len(ins)
                log(f"  上市法人 {len(ins)} 檔")
        except Exception as e:
            note_err(f"{d} 上市法人：{e}")

    # 上櫃三大法人
    if not ok.get("inst_tpex"):
        try:
            ins = parse_inst(get_json(f"https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date={slash}&response=json"), {24: (0, 4, 13, 22)})
            if ins:
                day["i"].update(ins)
                ok["inst_tpex"] = len(ins)
                log(f"  上櫃法人 {len(ins)} 檔")
        except Exception as e:
            note_err(f"{d} 上櫃法人：{e}")

    save_json(day_path(d), day)
    STATUS["days"][d] = ok
    return day


# ---------------------------------------------------------------- 其他資料
def fetch_taiex(months):
    tx = {r[0]: r for r in load_json(os.path.join(DATA, "taiex.json"), [])}
    for ym in months:
        try:
            j = get_json(f"https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date={ym}01&response=json")
            n = 0
            for t in tables(j):
                F = t["fields"]
                idt, io, ih, il, ic = col(F, r"日期"), col(F, r"開盤"), col(F, r"最高"), col(F, r"最低"), col(F, r"收盤")
                if min(idt, io, ih, il, ic) < 0:
                    continue
                for r in t["data"]:
                    d = roc_date(r[idt])
                    vals = [num(r[i]) for i in (io, ih, il, ic)]
                    if d and all(vals):
                        tx[d] = [d] + vals
                        n += 1
            log(f"  加權指數 {ym}：{n} 天")
        except Exception as e:
            note_err(f"加權指數 {ym}：{e}")
    save_json(os.path.join(DATA, "taiex.json"), sorted(tx.values()))


def fetch_dividends(start, end):
    """除權除息計算結果表 → data/div.json {代號: [[除權息日, 參考價, 前收盤], ...]}"""
    div = load_json(os.path.join(DATA, "div.json"), {})

    def add(code, d, ref, pc):
        if not (KEEP.match(code) and d and ref and pc and ref > 0 and pc > 0):
            return 0
        lst = div.setdefault(code, [])
        if any(x[0] == d for x in lst):
            return 0
        lst.append([d, ref, pc])
        lst.sort()
        return 1

    def parse(j):
        n = 0
        for t in tables(j):
            F = t["fields"]
            ic, idt = col(F, r"代號"), col(F, r"資料日期", r"除權息日")
            ip, ir = col(F, r"除權息前收盤價"), col(F, r"^除權息參考價", r"參考價")
            if min(ic, idt, ip, ir) < 0:
                continue
            for r in t["data"]:
                n += add(clean(r[ic]), roc_date(r[idt]), num(r[ir]), num(r[ip]))
        return n
    s, e = start.replace("-", ""), end.replace("-", "")
    try:
        log(f"  上市除權息：{parse(get_json(f'https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate={s}&endDate={e}&response=json'))} 筆新資料")
    except Exception as ex:
        note_err(f"上市除權息：{ex}")
    try:
        log(f"  上櫃除權息：{parse(get_json(f'https://www.tpex.org.tw/www/zh-tw/bulletin/exDailyQ?startDate={start.replace(chr(45), chr(47))}&endDate={end.replace(chr(45), chr(47))}&response=json'))} 筆新資料")
    except Exception as ex:
        note_err(f"上櫃除權息（會改用漲跌推算）：{ex}")
    save_json(os.path.join(DATA, "div.json"), div)


def pick(row, *pats):
    for k in row:
        kk = re.sub(r"\s", "", k)
        for p in pats:
            if re.search(p, kk, re.I):
                return row[k]
    return None


def fetch_fund(asof):
    fund = load_json(os.path.join(DATA, "fund.json"), {})
    for name, url in (("上市", "https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL"),
                      ("上櫃", "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis")):
        try:
            rows = get_json(url)
            n = 0
            for r in rows if isinstance(rows, list) else []:
                code = clean(pick(r, r"^Code$", r"SecuritiesCompanyCode", r"代號", r"Code"))
                if not KEEP.match(code):
                    continue
                pe = num(pick(r, r"PEratio", r"PriceEarning", r"本益比"))
                yl = num(pick(r, r"DividendYield", r"Yield", r"殖利率"))
                pb = num(pick(r, r"PBratio", r"PriceBook", r"淨值比"))
                if pe is None and yl is None and pb is None:
                    continue
                fund[code] = {"pe": pe, "yld": yl, "pb": pb, "d": asof}
                n += 1
            log(f"  {name}本益比／殖利率 {n} 檔")
            if n == 0 and rows:
                note_err(f"{name}本益比：欄位認不出來，欄位有 {list(rows[0].keys())[:12]}")
        except Exception as e:
            note_err(f"{name}本益比：{e}")
    save_json(os.path.join(DATA, "fund.json"), fund)


def fetch_revenue():
    rev = load_json(os.path.join(DATA, "rev.json"), {})
    for name, url in (("上市", "https://openapi.twse.com.tw/v1/opendata/t187ap05_L"),
                      ("上櫃", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O")):
        try:
            rows = get_json(url)
            n = 0
            for r in rows if isinstance(rows, list) else []:
                code = clean(pick(r, r"公司代號", r"CompanyCode", r"Code"))
                ym = roc_ym(pick(r, r"資料年月", r"DataYearMonth", r"YearMonth") or "")
                v = num(pick(r, r"當月營收", r"CurrentMonth.*Revenue", r"MonthlyRevenue", r"Revenue.*CurrentMonth"))
                if not (KEEP.match(code) and ym and v is not None):
                    continue
                row = [ym, v,
                       r2(num(pick(r, r"上月比較增減", r"LastMonth.*Percent", r"MoM"))),
                       r2(num(pick(r, r"去年同月增減", r"LastYear.*Percent", r"YoY"))),
                       r2(num(pick(r, r"前期比較增減", r"Accumulated.*Percent", r"Cumulative.*Percent")))]
                lst = [x for x in rev.get(code, []) if x[0] != ym] + [row]
                rev[code] = sorted(lst)[-24:]
                n += 1
            log(f"  {name}月營收 {n} 檔")
            if n == 0 and rows:
                note_err(f"{name}月營收：欄位認不出來，欄位有 {list(rows[0].keys())[:12]}")
        except Exception as e:
            note_err(f"{name}月營收：{e}")
    save_json(os.path.join(DATA, "rev.json"), rev)


# ---------------------------------------------------------------- 產生網站資料
def derive_dividends(series, div):
    """用『收盤 − 官方漲跌 = 當日參考價』找出參考價 ≠ 前日收盤的日子（除權息、減資等），補上 TWT49U 沒有的"""
    added = 0
    for code, rows in series.items():
        have = {x[0] for x in div.get(code, [])}
        for a, b in zip(rows, rows[1:]):
            d, chg, flag = b[0], b[6], b[7]
            pc, c = a[4], b[4]
            if d in have or chg is None or flag == "X":
                continue
            ref = round(c - chg, 2)
            if ref > 0 and abs(ref - pc) > max(0.011, pc * 0.0005) and abs(ref / pc - 1) < 0.6:
                div.setdefault(code, []).append([d, ref, pc])
                added += 1
    for v in div.values():
        v.sort()
    return added


def build_site():
    log("▶ 產生網站資料")
    files = sorted(glob.glob(os.path.join(DAYS, "*.json")))[-HIST_DAYS:]
    days = [load_json(f, None) for f in files]
    days = [d for d in days if d and d.get("s")]
    if not days:
        log("  還沒有任何資料，請先執行回補")
    names, mkt, series, inst = {}, {}, {}, {}
    for d in days:
        names.update(d.get("n", {}))
        mkt.update(d.get("m", {}))
        for c, v in d["s"].items():
            series.setdefault(c, []).append([d["d"]] + v)
        for c, v in d.get("i", {}).items():
            inst.setdefault(c, []).append([d["d"]] + v)
    div = load_json(os.path.join(DATA, "div.json"), {})
    div = {k: [list(x) for x in v] for k, v in div.items()}
    log(f"  由漲跌推算除權息 {derive_dividends(series, div)} 筆")
    fund = load_json(os.path.join(DATA, "fund.json"), {})
    rev = load_json(os.path.join(DATA, "rev.json"), {})
    taiex = load_json(os.path.join(DATA, "taiex.json"), [])
    asof = days[-1]["d"] if days else ""
    latest_codes = set(days[-1]["s"].keys()) if days else set()

    out_data = os.path.join(SITE, "data")
    if os.path.isdir(out_data):
        shutil.rmtree(out_data)
    os.makedirs(os.path.join(out_data, "hist"), exist_ok=True)

    gdates = [d["d"] for d in days][-KEEP_DAYS:]
    gidx = {d: i for i, d in enumerate(gdates)}
    first_all = gdates[0] if gdates else ""

    def pack(rows):
        """把 K 線壓成『分』為單位的整數陣列：c 用前後差、o/h/l 用與收盤的差，大幅縮小檔案"""
        n = len(gdates)
        C, O, H, L, V = [None] * n, [None] * n, [None] * n, [None] * n, [None] * n
        prev = None
        for r in rows:
            i = gidx.get(r[0])
            if i is None:
                continue
            o, h, l, c = (int(round(x * 100)) for x in r[1:5])
            C[i] = c if prev is None else c - prev
            prev = c
            O[i], H[i], L[i], V[i] = o - c, h - max(o, c), min(o, c) - l, r[5]
        return {"c": C, "o": O, "h": H, "l": L, "v": V}

    S = {}
    for c, rows in series.items():
        if c not in latest_codes and (not rows or rows[-1][0] < (days[-20]["d"] if len(days) >= 20 else "")):
            continue  # 下市或長期停牌
        k = [r[:6] for r in rows]
        first = k[-KEEP_DAYS][0] if len(k) >= KEEP_DAYS else k[0][0]
        if not any(r[0] >= first_all for r in k):
            continue
        ii = [r for r in inst.get(c, []) if r[0] in gidx][-INST_DAYS:]
        S[c] = {"n": names.get(c, c), "m": mkt.get(c, ""),
                "k": pack(k),
                "i": [[gidx[r[0]]] + r[1:] for r in ii],
                "x": [x for x in div.get(c, []) if x[0] >= first_all]}
        if c in fund:
            S[c]["f"] = fund[c]
        if c in rev:
            S[c]["r"] = rev[c][-13:]
        save_json(os.path.join(out_data, "hist", c + ".json"),
                  {"k": k, "i": inst.get(c, []), "x": div.get(c, [])})
    STATUS["asof"] = asof
    market = {"v": 2, "asof": asof, "dates": gdates, "gen": dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M"),
              "days": len(days), "s": S, "idx": [r for r in taiex if not days or r[0] >= days[max(0, len(days) - KEEP_DAYS)]["d"]],
              "status": STATUS}
    save_json(os.path.join(out_data, "market.json"), market)
    sz = os.path.getsize(os.path.join(out_data, "market.json")) / 1e6
    log(f"  market.json：{len(S)} 檔、{len(days)} 個交易日、{sz:.1f} MB")

    for f in ("index.html", "manifest.json", "icon.svg"):
        if os.path.exists(os.path.join(ROOT, f)):
            shutil.copy(os.path.join(ROOT, f), os.path.join(SITE, f))
    open(os.path.join(SITE, ".nojekyll"), "w").close()


# ---------------------------------------------------------------- 主程式
def today():
    return dt.datetime.now(TZ).strftime("%Y-%m-%d")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backfill", default="0", help="回補最近幾個交易日（第一次建議 200）")
    ap.add_argument("--build-only", action="store_true")
    a = ap.parse_args()
    try:
        backfill = int(a.backfill or 0)
    except ValueError:
        backfill = 0
    STATUS["runAt"] = dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    os.makedirs(DAYS, exist_ok=True)

    if not a.build_only:
        cal = load_json(os.path.join(DATA, "calendar.json"), {"closed": []})
        closed = set(cal.get("closed", []))
        now = dt.datetime.now(TZ)
        t0 = now.date() if now.hour >= 15 else now.date() - dt.timedelta(days=1)  # 15:00 前不抓當天
        want, d = [], t0
        n_weekdays = max(backfill, 5)
        while len(want) < n_weekdays and (t0 - d).days < 600:
            if d.weekday() < 5 and d.isoformat() not in closed:
                want.append(d.isoformat())
            d -= dt.timedelta(days=1)
        want.sort()
        log(f"▶ 檢查 {len(want)} 個交易日：{want[0]} ~ {want[-1]}")
        done = 0
        for i, day in enumerate(want):
            old = load_json(day_path(day), {}).get("ok", {})
            if all(old.get(k) for k in ("twse", "tpex", "inst_twse", "inst_tpex")):
                continue
            log(f"● {day}（{i + 1}/{len(want)}）")
            fetch_day(day, cal, latest=(day == want[-1]))
            done += 1
            save_json(os.path.join(DATA, "calendar.json"), {"closed": sorted(set(cal.get("closed", [])))}, compact=False)
        log(f"  本次抓了 {done} 天")

        log("▶ 加權指數")
        months = sorted({w[:7].replace("-", "") for w in want})
        if backfill == 0:
            months = months[-2:]
        fetch_taiex(months)
        log("▶ 除權息")
        fetch_dividends(want[0] if backfill else want[max(0, len(want) - 10)], want[-1])
        log("▶ 本益比、殖利率")
        fetch_fund(want[-1])
        log("▶ 月營收")
        fetch_revenue()

        # 清掉太舊的每日檔
        files = sorted(glob.glob(os.path.join(DAYS, "*.json")))
        for f in files[:-PRUNE_DAYS]:
            os.remove(f)
        save_json(os.path.join(DATA, "status.json"), STATUS, compact=False)

    build_site()
    if STATUS["errors"]:
        log(f"⚠ 完成，但有 {len(STATUS['errors'])} 個錯誤（詳見上方紀錄）")
    else:
        log("✅ 完成")


if __name__ == "__main__":
    main()
