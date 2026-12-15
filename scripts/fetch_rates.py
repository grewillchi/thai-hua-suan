"""
定時更新 data/rates.json 的腳本範本。
可搭配 GitHub Actions 定時執行，將爬取或 API 取得的最新匯率寫回 data/rates.json。
"""
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "rates.json"


def main():
    with DATA_FILE.open("r", encoding="utf-8") as f:
        exchanges = json.load(f)

    tz_bangkok = timezone(timedelta(hours=7))
    now_str = datetime.now(tz_bangkok).strftime("%Y-%m-%d %H:%M")

    for item in exchanges:
        # TODO: 在此處串接各換匯所真實 API 或爬蟲邏輯更新 item["rates"]
        item["updatedAt"] = now_str

    with DATA_FILE.open("w", encoding="utf-8") as f:
        json.dump(exchanges, f, ensure_ascii=False, indent=2)

    print(f"Updated {len(exchanges)} exchanges at {now_str} (ICT)")


if __name__ == "__main__":
    main()
