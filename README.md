# 泰國換匯所即時匯率比價平台

純前端（HTML5 + Tailwind CSS + 原生 JavaScript）打造的泰國換匯所比價工具，支援一鍵部署於 **GitHub Pages**，並內建 **GitHub Actions** 定時更新 `data/rates.json` 的範本架構。

## 專案結構

- `index.html`：主網頁應用程式（優先讀取 `./data/rates.json`，離線或本機雙擊開啟時自動使用內建模擬資料）。
- `data/rates.json`：匯率資料檔，包含 9 間泰國換匯所的買入價（Buying）與賣出價（Selling）。
- `scripts/fetch_rates.py`：更新 `data/rates.json` 的 Python 腳本範本（可在此擴充真實爬蟲）。
- `.github/workflows/update-rates.yml`：GitHub Actions 自動排程工作流程。
