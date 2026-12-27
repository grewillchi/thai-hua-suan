# 泰划算｜泰國換匯即時比較（`thai-hua-suan`）

零後端、全自動的泰國換匯所 **TWD → THB** 即時比較與歷史趨勢平台。
內建 **15 家機構 / 16 筆牌告**（13 家泰國換匯所 + 盤谷銀行台灣分行 + 台灣銀行現金與即期），並已將 `2025/03`～`2026/12` 歷史資料清洗為每月 `.json` 檔案。

## 目錄結構

```text
├── .github/workflows/fetch_rates.yml   # 台灣時間 08:05–22:05 定時排程
├── scripts/
│   ├── exchanges.py                    # 插件式註冊表（新增/停用換匯所只改這支）
│   ├── scraper.py                      # 爬蟲主控（重試、防呆、去重、雙層 JSON）
│   └── migrate_history.py              # 一次性歷史資料清洗工具
├── data/
│   ├── latest.json                     # 最新即時快照
│   ├── status.json                     # 各家爬蟲健康狀態
│   ├── history_daily.json              # 每日彙總（近 3 月／半年／1 年／全部圖表）
│   └── history/
│       ├── index.json                  # 月份清單
│       └── YYYY-MM.json                # 每月每小時明細
├── index.html                          # 單檔互動網頁（GitHub Pages）
└── requirements.txt
```

## 上線部署步驟（約 5 分鐘）

1. **建立 GitHub Repository**：建立名為 `thai-hua-suan` 的 Repo，將本資料夾所有檔案上傳（含 `.github/` 隱藏資料夾）。
2. **設定 Secret（僅 1 組）**：
   - 進入 Repo → **Settings → Secrets and variables → Actions → New repository secret**
   - Name：`SUPERRICH_AUTH_HEADER`
   - Value：貼上原 `GAS.txt` 中 `Superrich綠色` 的 `Basic ...` 標頭字串
3. **開啟 GitHub Pages**：
   - 進入 **Settings → Pages**
   - Source 選 **Deploy from a branch** → Branch 選 `main`、資料夾選 `/ (root)` → Save
4. **首次手動實測**：
   - 進入 **Actions → Fetch Thailand FX Rates → Run workflow**
   - 等待約 30 秒，確認各家狀態與 `data/latest.json`、`data/status.json` 更新完成（含首次抓取的 `HappyRich (L02)`、`Superrich Orange` 與 `台灣銀行`）。

## 本機預覽

瀏覽器直接雙擊 `index.html`（`file://`）會因 CORS 限制無法讀取 JSON，請於本資料夾執行：

```bash
python3 -m http.server 8000
```

再開啟 `http://localhost:8000` 即可完整預覽。

## 關於 GitHub Actions 60 天自動停用規則

- **公開 Repo（Public）**：GitHub 會自動停用「連續 **60 天**沒有任何 Repo 活動」的 `schedule` 排程。由於本專案**每天會 commit 並推送更新的 `data/*.json`**，等同於每天刷新活躍紀錄，正常運作下**不需人工重新開啟**。
- **私有 Repo（Private）**：免費版每月有 `2,000` 分鐘額度；本專案每日 15 次 × 約 20–30 秒，每月僅消耗約 **150–225 分鐘**，且沒有 60 天停用限制的風險。

## 如何新增或停用換匯所

只需修改 `scripts/exchanges.py`：
1. **停用某家**：在 `EXCHANGES` 中將該筆 `"enabled": False`。
2. **新增一家**：新增一個 `parse_xxx()` 函式回傳 `make_result(buy=..., sell=..., source_updated_at=...)`，並加一筆到 `EXCHANGES` 清單。`scraper.py` 與前端 `index.html` 皆會自動連動，無須修改其他檔案。

## 本版更新重點

- **台灣銀行三層備援**：依序嘗試 **官方 CSV** → **HaoRate Open Data API v3** → **FinMind API**，避免雲端機房 IP 被擋時抓取失敗，並於畫面與 `data/latest.json` 註明實際來源（`data_source`）。
- **Siam Exchange 強化連線**：改以 `https://` 為主並支援 `https://www.`、`http://` 備援，同時擷取 `updated_at`（UTC+7 → UTC+8）作為真實牌告時間。
- **地圖連結與介面精簡**：所有 **16 筆** 牌告皆補上 Google 地圖連結（`map_url`，於機構名稱旁顯示 📍 圖示），修正 `Grandsuperrich` 首頁網址為 `https://www.grandsuperrich.com/`，並移除面額（`denom`）欄位顯示。

## 資料來源與致謝

- 泰國換匯所與盤谷銀行台灣分行：各機構官方公開牌告網頁或 API。
- 台灣銀行匯率備援：
  - [HaoRate 匯率好工具 Open Data API v3](https://app.haotool.org/ratewise/open-data/)（主要備援，附 `sourcePublishedAt` 牌告時間）
  - [FinMind Open Data](https://www.google.com/search?q=https%3A%2F%2Ffinmindtrade.com%2F)（次要備援，`TaiwanExchangeRate` 資料集）

---
*資料僅供參考，實際匯率以各換匯所與銀行現場臨櫃牌告為準。*
