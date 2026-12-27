"""
泰國匯率查詢平台 — 爬蟲主控程式
功能：
1. 依序執行 exchanges.py 中所有 enabled=True 的換匯所（單點隔離、失敗重試 1 次）。
2. 數值驗證防呆：0.5 <= buy <= sell <= 2.0。
3. 失敗者沿用 latest.json 上一筆並於 status.json 標記 stale。
4. 寫入 data/latest.json、data/status.json、data/history/YYYY-MM.json、
   data/history/index.json 及 data/history_daily.json。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from exchanges import EXCHANGES, ORDER_INDEX, reset_caches

TZ_TW = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
HISTORY_DIR = DATA_DIR / "history"

LATEST_PATH = DATA_DIR / "latest.json"
STATUS_PATH = DATA_DIR / "status.json"
INDEX_PATH = HISTORY_DIR / "index.json"
DAILY_PATH = DATA_DIR / "history_daily.json"

MIN_RATE = 0.5
MAX_RATE = 2.0
RETRY_WAIT_SEC = 3


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, payload: Any, compact: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        if compact:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(payload, f, ensure_ascii=False, indent=2)


def is_valid_rate(buy: float | None, sell: float | None) -> bool:
    if buy is None or sell is None:
        return False
    return MIN_RATE <= buy <= MAX_RATE and MIN_RATE <= sell <= MAX_RATE and sell >= buy


def fetch_with_retry(entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    last_err = None
    for attempt in range(2):
        try:
            res = entry["fn"]()
            buy, sell = res.get("buy"), res.get("sell")
            if not is_valid_rate(buy, sell):
                raise ValueError(f"數值異常 buy={buy}, sell={sell}")
            return res, None
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {exc}"
            if attempt == 0:
                time.sleep(RETRY_WAIT_SEC)
    return None, last_err


def sort_rates(rates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # 排序規則：買入高 → 賣出低（價差小）→ 固定常用順序
    return sorted(
        rates,
        key=lambda r: (
            -(r["buy"] if isinstance(r.get("buy"), (int, float)) else -1),
            (r["sell"] if isinstance(r.get("sell"), (int, float)) else 999),
            ORDER_INDEX.get(r["id"], 999),
        ),
    )


def update_monthly_history(new_records: list[dict[str, Any]], month_str: str) -> None:
    if not new_records:
        return
    month_path = HISTORY_DIR / f"{month_str}.json"
    rows: list[dict[str, Any]] = load_json(month_path, [])

    # 去重鍵：(YYYY-MM-DD HH, id)
    seen = {(r["t"][:13], r["id"]) for r in rows}
    added = 0
    for rec in new_records:
        key = (rec["t"][:13], rec["id"])
        if key in seen:
            continue
        rows.append(rec)
        seen.add(key)
        added += 1

    if added > 0:
        rows.sort(key=lambda r: (r["t"], ORDER_INDEX.get(r["id"], 999)))
        save_json(month_path, rows, compact=True)

    # 更新月份索引
    months = sorted(
        p.stem for p in HISTORY_DIR.glob("????-??.json") if re_month(p.stem)
    )
    save_json(INDEX_PATH, months, compact=True)


def re_month(stem: str) -> bool:
    return len(stem) == 7 and stem[4] == "-" and stem[:4].isdigit() and stem[5:].isdigit()


def update_daily_summary(new_records: list[dict[str, Any]]) -> None:
    if not new_records:
        return
    daily_rows: list[dict[str, Any]] = load_json(DAILY_PATH, [])
    daily_map: dict[tuple[str, str], dict[str, Any]] = {
        (r["d"], r["id"]): r for r in daily_rows
    }

    for rec in new_records:
        d = rec["t"][:10]
        eid = rec["id"]
        buy = rec["b"]
        sell = rec["s"]
        key = (d, eid)
        if key not in daily_map:
            daily_map[key] = {
                "d": d,
                "id": eid,
                "bh": buy,
                "bl": buy,
                "bc": buy,
                "sc": sell,
            }
        else:
            cur = daily_map[key]
            cur["bh"] = max(cur["bh"], buy)
            cur["bl"] = min(cur["bl"], buy)
            cur["bc"] = buy
            cur["sc"] = sell

    merged = sorted(
        daily_map.values(),
        key=lambda r: (r["d"], ORDER_INDEX.get(r["id"], 999)),
    )
    save_json(DAILY_PATH, merged, compact=True)


def main() -> int:
    reset_caches()
    now = datetime.now(TZ_TW)
    now_iso = now.isoformat(timespec="seconds")
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    month_str = now.strftime("%Y-%m")

    prev_latest = load_json(LATEST_PATH, {})
    prev_map = {r["id"]: r for r in prev_latest.get("rates", [])}
    prev_status = load_json(STATUS_PATH, {"items": {}}).get("items", {})

    rates_out: list[dict[str, Any]] = []
    status_items: dict[str, Any] = {}
    new_history_records: list[dict[str, Any]] = []

    ok_count = 0
    for entry in EXCHANGES:
        if not entry.get("enabled", True):
            continue
        eid = entry["id"]
        name = entry["name"]
        res, err = fetch_with_retry(entry)

        if res is not None:
            ok_count += 1
            buy = round(float(res["buy"]), 3)
            sell = round(float(res["sell"]), 3)
            spread = round(sell - buy, 3)
            record = {
                "id": eid,
                "name": name,
                "category": entry["category"],
                "currency": "TWD",
                "buy": buy,
                "sell": sell,
                "spread": spread,
                "denom": res.get("denom"),
                "url": entry.get("url"),
                "map_url": entry.get("map_url"),
                "crawled_at": now_iso,
                "source_updated_at": res.get("source_updated_at"),
                "data_source": res.get("data_source"),
                "status": "ok",
            }
            rates_out.append(record)
            status_items[eid] = {
                "name": name,
                "status": "ok",
                "last_ok_at": now_iso,
                "last_attempt_at": now_iso,
                "error": None,
            }
            new_history_records.append(
                {"t": now_str, "id": eid, "b": buy, "s": sell}
            )
            src_tag = f" [src={res.get('data_source')}]" if res.get("data_source") else ""
            print(f"[OK] {name}: buy={buy} sell={sell}{src_tag}")
        else:
            prev = prev_map.get(eid)
            prev_ok = (prev_status.get(eid) or {}).get("last_ok_at")
            if prev:
                fallback = dict(prev)
                fallback["status"] = "stale"
                rates_out.append(fallback)
                st = "stale"
            else:
                st = "error"
            status_items[eid] = {
                "name": name,
                "status": st,
                "last_ok_at": prev_ok,
                "last_attempt_at": now_iso,
                "error": err,
            }
            print(f"[FAIL] {name}: {err}", file=sys.stderr)

    sorted_rates = sort_rates(rates_out)
    non_bank = [r for r in sorted_rates if r["category"] == "exchange" and r.get("buy") is not None]
    best_buy = (
        {"id": non_bank[0]["id"], "name": non_bank[0]["name"], "rate": non_bank[0]["buy"]}
        if non_bank
        else None
    )
    best_sell_cand = sorted(
        non_bank, key=lambda r: (r["sell"], ORDER_INDEX.get(r["id"], 999))
    )
    best_sell = (
        {"id": best_sell_cand[0]["id"], "name": best_sell_cand[0]["name"], "rate": best_sell_cand[0]["sell"]}
        if best_sell_cand
        else None
    )

    latest_payload = {
        "updated_at": now_iso,
        "base_currency": "TWD",
        "quote_currency": "THB",
        "total_series": len(sorted_rates),
        "ok_count": ok_count,
        "best_buy": best_buy,
        "best_sell": best_sell,
        "rates": sorted_rates,
    }
    save_json(LATEST_PATH, latest_payload)

    status_payload = {
        "updated_at": now_iso,
        "ok_count": ok_count,
        "total_enabled": sum(1 for e in EXCHANGES if e.get("enabled", True)),
        "items": status_items,
    }
    save_json(STATUS_PATH, status_payload)

    if new_history_records:
        update_monthly_history(new_history_records, month_str)
        update_daily_summary(new_history_records)

    print(f"完成：{ok_count}/{status_payload['total_enabled']} 筆成功。")
    # 只要至少 1 家成功就視為正常結束，避免單一家改版讓整個 workflow 紅燈
    return 0 if ok_count > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())