"""
一次性歷史資料清洗工具：
讀取「泰國匯率查詢表.xlsx」中的 [匯率資料] 工作表（約 147,331 筆），
保留既有 12 家 TWD 有效數值紀錄（含 Ratchada 與 Vasuexchange），
剔除空白測試列、USD 列、台銀「未找到」錯誤列與異常數值，
輸出：
- data/history/YYYY-MM.json
- data/history/index.json
- data/history_daily.json
- data/latest.json（以試算表最新快照初始化，尚未包含新加入的 3 家／4 筆）
- data/status.json
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import openpyxl

from exchanges import EXCHANGES, EXCHANGE_MAP, ORDER_INDEX

TZ_TW = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
HISTORY_DIR = DATA_DIR / "history"

NAME_TO_ID = {
    "Superrich綠色": "superrich_green",
    "OH! Rich": "oh_rich",
    "Grandsuperrich": "grandsuperrich",
    "Siam Exchange": "siam_exchange",
    "Xone": "xone",
    "Linda Exchange": "linda_exchange",
    "k79": "k79",
    "Twelvevictory": "twelvevictory",
    "TTexchange": "tt_exchange",
    "BangkokBank": "bangkok_bank",
    "Ratchada": "ratchada",
    "Vasuexchange": "vasuexchange",
}

MIN_RATE = 0.5
MAX_RATE = 2.0


def save_json(path: Path, payload: Any, compact: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        if compact:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(payload, f, ensure_ascii=False, indent=2)


def parse_ts(val: Any) -> datetime | None:
    if isinstance(val, datetime):
        return val.replace(tzinfo=TZ_TW)
    if val is None:
        return None
    s = str(val).strip()
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=TZ_TW)
        except ValueError:
            continue
    return None


def main(xlsx_path: str) -> None:
    wb = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
    ws = wb["匯率資料"]

    monthly: dict[str, list[dict[str, Any]]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()
    daily_map: dict[tuple[str, str], dict[str, Any]] = {}
    latest_by_id: dict[str, dict[str, Any]] = {}

    skipped_invalid = 0
    skipped_dedup = 0
    kept = 0

    for row in ws.iter_rows(min_row=2, values_only=True):
        if len(row) < 5:
            skipped_invalid += 1
            continue
        raw_name, cur, buy_raw, sell_raw, ts_raw = row[0], row[1], row[2], row[3], row[4]
        if raw_name is None or cur is None:
            skipped_invalid += 1
            continue
        eid = NAME_TO_ID.get(str(raw_name).strip())
        if not eid or str(cur).strip().upper() != "TWD":
            skipped_invalid += 1
            continue
        try:
            buy = round(float(buy_raw), 3)
            sell = round(float(sell_raw), 3)
        except (TypeError, ValueError):
            skipped_invalid += 1
            continue
        if not (MIN_RATE <= buy <= MAX_RATE and MIN_RATE <= sell <= MAX_RATE and sell >= buy):
            skipped_invalid += 1
            continue
        dt = parse_ts(ts_raw)
        if dt is None:
            skipped_invalid += 1
            continue

        t_str = dt.strftime("%Y-%m-%d %H:%M:%S")
        m_key = dt.strftime("%Y-%m")
        d_key = dt.strftime("%Y-%m-%d")
        dedup_key = (t_str[:13], eid)

        if dedup_key in seen:
            skipped_dedup += 1
            continue
        seen.add(dedup_key)

        monthly[m_key].append({"t": t_str, "id": eid, "b": buy, "s": sell})
        kept += 1

        # 更新每日彙總
        dk = (d_key, eid)
        if dk not in daily_map:
            daily_map[dk] = {"d": d_key, "id": eid, "bh": buy, "bl": buy, "bc": buy, "sc": sell, "_lt": t_str}
        else:
            c = daily_map[dk]
            if buy > c["bh"]:
                c["bh"] = buy
            if buy < c["bl"]:
                c["bl"] = buy
            if t_str >= c["_lt"]:
                c["bc"] = buy
                c["sc"] = sell
                c["_lt"] = t_str

        # 追蹤各家最新一筆
        prev = latest_by_id.get(eid)
        if prev is None or t_str >= prev["_t_str"]:
            meta = EXCHANGE_MAP[eid]
            latest_by_id[eid] = {
                "id": eid,
                "name": meta["name"],
                "category": meta["category"],
                "currency": "TWD",
                "buy": buy,
                "sell": sell,
                "spread": round(sell - buy, 3),
                "denom": None,
                "url": meta["url"],
                "crawled_at": dt.isoformat(timespec="seconds"),
                "source_updated_at": None,
                "status": "ok",
                "_t_str": t_str,
            }

    # 清除舊月檔後寫入
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    months = sorted(monthly.keys())
    for m in months:
        rows = sorted(monthly[m], key=lambda r: (r["t"], ORDER_INDEX.get(r["id"], 999)))
        save_json(HISTORY_DIR / f"{m}.json", rows, compact=True)
    save_json(HISTORY_DIR / "index.json", months, compact=True)

    # 寫入每日彙總
    daily_list = []
    for key in sorted(daily_map.keys(), key=lambda k: (k[0], ORDER_INDEX.get(k[1], 999))):
        item = dict(daily_map[key])
        item.pop("_lt", None)
        daily_list.append(item)
    save_json(DATA_DIR / "history_daily.json", daily_list, compact=True)

    # 初始化 latest.json（依規則排序）
    latest_rows = []
    status_items = {}
    max_iso = ""
    for eid, rec in latest_by_id.items():
        clean = dict(rec)
        clean.pop("_t_str", None)
        # Ratchada 與 Vasuexchange 尚未由新爬蟲實測刷新，標記歷史時間供辨識
        if clean["crawled_at"] > max_iso:
            max_iso = clean["crawled_at"]
        latest_rows.append(clean)
        status_items[eid] = {
            "name": clean["name"],
            "status": "ok",
            "last_ok_at": clean["crawled_at"],
            "last_attempt_at": clean["crawled_at"],
            "error": None,
        }

    # 其餘新加入尚未首抓的機構先在 status.json 標記 pending
    for e in EXCHANGES:
        if e["id"] not in status_items:
            status_items[e["id"]] = {
                "name": e["name"],
                "status": "pending",
                "last_ok_at": None,
                "last_attempt_at": None,
                "error": "等待 GitHub Actions 首次執行抓取",
            }

    latest_rows.sort(
        key=lambda r: (
            -r["buy"],
            r["sell"],
            ORDER_INDEX.get(r["id"], 999),
        )
    )
    non_bank = [r for r in latest_rows if r["category"] == "exchange"]
    best_buy = (
        {"id": non_bank[0]["id"], "name": non_bank[0]["name"], "rate": non_bank[0]["buy"]}
        if non_bank
        else None
    )
    best_sell_cand = sorted(non_bank, key=lambda r: (r["sell"], ORDER_INDEX.get(r["id"], 999)))
    best_sell = (
        {"id": best_sell_cand[0]["id"], "name": best_sell_cand[0]["name"], "rate": best_sell_cand[0]["sell"]}
        if best_sell_cand
        else None
    )

    save_json(
        DATA_DIR / "latest.json",
        {
            "updated_at": max_iso,
            "base_currency": "TWD",
            "quote_currency": "THB",
            "total_series": len(latest_rows),
            "ok_count": len(latest_rows),
            "best_buy": best_buy,
            "best_sell": best_sell,
            "rates": latest_rows,
        },
    )
    save_json(
        DATA_DIR / "status.json",
        {
            "updated_at": max_iso,
            "ok_count": len(latest_rows),
            "total_enabled": sum(1 for e in EXCHANGES if e.get("enabled", True)),
            "items": status_items,
        },
    )

    print(f"清洗完成！保留 {kept:,} 筆，去重 {skipped_dedup:,} 筆，剔除無效 {skipped_invalid:,} 筆")
    print(f"月份數：{len(months)}（{months[0]} ~ {months[-1]}）")
    print(f"每日彙總筆數：{len(daily_list):,}")


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "downloads/thailand_fx_sheet.xlsx"
    main(src)
