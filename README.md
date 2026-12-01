# 台股盯盤分析（自動更新版）

手機網頁版的台股分析 App。每個交易日收盤後，GitHub 會自動抓證交所、櫃買中心的公開資料，然後重新發布網站。你只要打開網址就能看到最新資料，完全免費。

- 上市＋上櫃全部普通股與 ETF（約 1,800 檔）
- 日K、成交量、三大法人、加權指數、除權息（自動還原）、本益比／殖利率、月營收
- AI 盯盤選股、自訂選股、策略回測、型態判定、停損停利警示
- 資料是**盤後資料**，不是盤中即時報價

---

## 一、第一次安裝（約 15 分鐘，請用電腦操作）

### 1. 註冊 GitHub
到 https://github.com 免費註冊帳號（已有帳號可略過）。

### 2. 建立儲存庫
1. 登入後點右上角 **＋** → **New repository**
2. Repository name 填：`tw-stock`（可自訂，會變成網址的一部分）
3. 選 **Public**（免費帳號的 GitHub Pages 必須是 Public）
4. 按 **Create repository**

### 3. 上傳檔案
1. 把下載的 zip 解壓縮
2. 在剛建好的儲存庫頁面，點 **uploading an existing file**
3. 把解壓後**資料夾裡面的所有東西**一起拖進網頁（包含 `.github`、`scripts`、`data` 三個資料夾和其他檔案）
4. 拉到最下面按 **Commit changes**

> ⚠️ `.github` 是隱藏資料夾：
> - Mac：在 Finder 按 `Command + Shift + .` 才看得到
> - Windows：檔案總管 → 檢視 → 勾選「隱藏的項目」
>
> 上傳完確認儲存庫裡有 `.github/workflows/update.yml`。如果沒有，點 **Add file → Create new file**，檔名輸入 `.github/workflows/update.yml`，把 zip 裡那個檔案的內容整個貼上，再按 Commit。

### 4. 開啟網站功能（GitHub Pages）
1. 儲存庫上方點 **Settings**
2. 左側點 **Pages**
3. 「Build and deployment」的 **Source** 選 **GitHub Actions**

### 5. 第一次回補歷史資料
1. 儲存庫上方點 **Actions**（如果出現提示，按綠色按鈕啟用 workflows）
2. 左側點 **更新股市資料並發布網站**
3. 右邊點 **Run workflow**，「回補最近幾個交易日」填 **200**，按綠色 **Run workflow**
4. 等 40～60 分鐘（為了不被證交所擋，程式會慢慢抓）。出現綠色勾勾就完成了

### 6. 打開 App
網址是：

```
https://你的GitHub帳號.github.io/tw-stock/
```

（也可以在 Settings → Pages 最上面看到網址）

**加到手機主畫面，用起來就像 App：**
- iPhone（Safari）：分享按鈕 → **加入主畫面**
- Android（Chrome）：右上角 ⋮ → **加到主畫面**

---

## 二、之後會自動做的事

- 每週一到週五 **台灣時間 18:05** 自動更新，**20:35** 再跑一次補抓較晚公布的資料
- GitHub 的排程常會延遲幾分鐘到一小時，屬正常現象
- 國定假日抓不到資料會自動記為休市
- 每天的原始資料存在 `data/days/`，最多保留約 420 個交易日

想立刻更新：Actions → 更新股市資料並發布網站 → Run workflow（回補欄留 0）。

---

## 三、常見問題

**Q：App 的「資料」頁顯示有錯誤？**
到 Actions 點最近一次執行，展開「抓取證交所、櫃買中心資料」看紀錄。常見原因：
- 「回應不是 JSON（可能被網站防護擋下）」：證交所偶爾會擋雲端主機，20:35 那次通常就會補上；隔天也會自動補抓最近幾天缺的資料。
- 「欄位認不出來」：官方改了格式，把紀錄文字複製給 Claude 修正程式。

**Q：我的自選股、庫存存在哪？**
存在你手機瀏覽器裡，別人看不到。換手機或清除瀏覽器資料前，請到 App 的「資料」頁按 **匯出設定** 備份，到新裝置再 **匯入設定**。

**Q：儲存庫是 Public，安全嗎？**
任何人都看得到程式碼和股市資料（本來就是公開資料），但看不到你的自選股、庫存等設定。網址如果分享給別人，對方也能使用 App。

**Q：排程停止了？**
GitHub 會停用 60 天沒有活動的儲存庫排程。這個專案每天都會自動提交資料，正常不會發生；若被停用，到 Actions 頁按 **Enable workflow**。

**Q：想修改 App？**
編輯 `index.html` 後提交，網站會自動重新發布（不會重抓資料）。

---

## 四、資料來源與授權

資料來自臺灣證券交易所、證券櫃檯買賣中心的公開資料（政府資料開放授權條款－第1版）：

| 資料 | 來源 |
| --- | --- |
| 上市日K | 證交所 MI_INDEX（每日收盤行情），備援 OpenAPI STOCK_DAY_ALL |
| 上櫃日K | 櫃買中心 dailyQuotes，備援 OpenAPI tpex_mainboard_daily_close_quotes |
| 三大法人 | 證交所 T86、櫃買中心 insti/dailyTrade |
| 加權指數 | 證交所 MI_5MINS_HIST |
| 除權息 | 證交所 TWT49U、櫃買中心 exDailyQ；抓不到時用「收盤－漲跌＝參考價」推算 |
| 本益比、殖利率 | 證交所 OpenAPI BWIBBU_ALL、櫃買中心 OpenAPI tpex_mainboard_peratio_analysis |
| 月營收 | 證交所 OpenAPI t187ap05_L、櫃買中心 OpenAPI mopsfin_t187ap05_O（從安裝後開始逐月累積） |

本 App 僅供學習與參考，不構成投資建議。
