"""
泰國匯率查詢平台 — 插件式換匯所註冊表（15 家機構 / 16 筆牌告）
新增或停用換匯所時，只需在此檔新增解析函式並調整 EXCHANGES 清單，
scraper.py、GitHub Actions 與前端 index.html 皆會自動連動，無須修改其他檔案。
"""
from __future__ import annotations

import csv
import io
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import requests
from bs4 import BeautifulSoup

TZ_TW = timezone(timedelta(hours=8))
TZ_TH = timezone(timedelta(hours=7))

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)


def now_tw_iso() -> str:
    return datetime.now(TZ_TW).isoformat(timespec="seconds")


def now_tw_str() -> str:
    return datetime.now(TZ_TW).strftime("%Y-%m-%d %H:%M:%S")


def to_float(value: Any) -> float | None:
    if value is None:
        return None
    s = str(value).strip().replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def make_result(
    buy: float | None,
    sell: float | None,
    source_updated_at: str | None = None,
    denom: str | None = None,
    data_source: str | None = None,
) -> dict[str, Any]:
    return {
        "buy": round(buy, 4) if buy is not None else None,
        "sell": round(sell, 4) if sell is not None else None,
        "source_updated_at": source_updated_at,
        "denom": None,
        "data_source": data_source,
    }


def _http_get(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 15,
    encoding: str | None = None,
) -> requests.Response:
    hdrs = {"User-Agent": DEFAULT_UA}
    if headers:
        hdrs.update(headers)
    resp = requests.get(url, headers=hdrs, timeout=timeout)
    resp.raise_for_status()
    if encoding:
        resp.encoding = encoding
    return resp


def _http_post(
    url: str,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    timeout: int = 15,
) -> requests.Response:
    hdrs = {"User-Agent": DEFAULT_UA}
    if headers:
        hdrs.update(headers)
    resp = requests.post(url, headers=hdrs, json=json_body, timeout=timeout)
    resp.raise_for_status()
    return resp


# ---------------------------------------------------------------------------
# 1. Superrich 綠色 (JSON API - Authorization 由 GitHub Secret 注入)
# ---------------------------------------------------------------------------
def parse_superrich_green() -> dict[str, Any]:
    auth = os.environ.get("SUPERRICH_AUTH_HEADER", "").strip()
    if not auth:
        raise RuntimeError("缺少環境變數 SUPERRICH_AUTH_HEADER（請於 GitHub Secrets 設定）")
    url = "https://api.superrichthailand.com/api/v1/exchange-client/list?branchId=10&type=exchange"
    headers = {
        "Authorization": auth,
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.superrichthailand.com/#!/th/exchange",
        "Origin": "https://www.superrichthailand.com",
        "X-Requested-With": "XMLHttpRequest",
    }
    data = _http_get(url, headers=headers).json()
    items = (data.get("data") or {}).get("exchange", {}).get("TWD") or []
    if not items:
        raise ValueError("未找到 Superrich 綠色 TWD 匯率")
    item = items[0]
    return make_result(
        buy=to_float(item.get("buyText")),
        sell=to_float(item.get("sellText")),
        denom=item.get("denom") or item.get("unit") or "TWD",
    )


# ---------------------------------------------------------------------------
# 2. OH! Rich (JSON API)
# ---------------------------------------------------------------------------
def parse_oh_rich() -> dict[str, Any]:
    url = "https://wbranch-service-proxy-prd-dc.blueglacier-197f586e.southeastasia.azurecontainerapps.io/webflux/wosse/master/rates/denom/SDN"
    headers = {
        "Accept": "application/json, text/plain, */*",
        "X-Requested-With": "XMLHttpRequest",
    }
    payload = _http_get(url, headers=headers).json()
    rows = payload[0].get("result", [])
    for row in rows:
        if str(row.get("ccy", "")).strip().upper() == "TWD":
            d0 = (row.get("denomList") or [{}])[0]
            return make_result(
                buy=to_float(d0.get("buyingRate")),
                sell=to_float(d0.get("sellingRate")),
                denom=d0.get("denom") or "SDN",
            )
    raise ValueError("未找到 OH! Rich TWD 匯率")


# ---------------------------------------------------------------------------
# 3. Grandsuperrich (HTML)
# ---------------------------------------------------------------------------
def parse_grandsuperrich() -> dict[str, Any]:
    url = "https://www.grandsuperrich.com/rate_fordemo_v3.php"
    soup = BeautifulSoup(_http_get(url).text, "html.parser")
    table = soup.select_one("#rateTable")
    if not table:
        raise ValueError("未找到 #rateTable")
    for row in table.select(".gsr-rate-row"):
        cur_el = row.select_one(".gsr-rate-currency")
        if not cur_el:
            continue
        code = cur_el.get_text(strip=True).split()[0].upper()
        if code == "TWD":
            buy = to_float(row.select_one(".gsr-rate-buy").get_text(strip=True))
            sell = to_float(row.select_one(".gsr-rate-sell").get_text(strip=True))
            return make_result(buy=buy, sell=sell)
    raise ValueError("未找到 Grandsuperrich TWD 匯率")


# ---------------------------------------------------------------------------
# 4. Siam Exchange (JSON API - HTTPS 優先 + 多端點備援 + 牌告時間 UTC+7 → UTC+8)
# ---------------------------------------------------------------------------
def parse_siam_exchange() -> dict[str, Any]:
    urls = (
        "https://siamexchange.co.th/api/web/index.php?r=v1%2Fcurrency%2Flist",
        "https://www.siamexchange.co.th/api/web/index.php?r=v1%2Fcurrency%2Flist",
        "http://siamexchange.co.th/api/web/index.php?r=v1%2Fcurrency%2Flist",
    )
    last_err: Exception | None = None
    for url in urls:
        try:
            rows = _http_get(url, timeout=12).json()
            for row in rows:
                if str(row.get("currency_name", "")).strip().upper() == "TWD":
                    src_ts = None
                    raw_ut = row.get("updated_at")
                    if raw_ut:
                        try:
                            dt_th = datetime.strptime(str(raw_ut).strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ_TH)
                            src_ts = dt_th.astimezone(TZ_TW).isoformat(timespec="seconds")
                        except ValueError:
                            src_ts = None
                    return make_result(
                        buy=to_float(row.get("buying")),
                        sell=to_float(row.get("selling")),
                        source_updated_at=src_ts,
                    )
            raise ValueError("未找到 Siam Exchange TWD 匯率")
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    raise RuntimeError(f"Siam Exchange 所有端點皆失敗：{last_err}")


# ---------------------------------------------------------------------------
# 5. Xone (HTML)
# ---------------------------------------------------------------------------
def parse_xone() -> dict[str, Any]:
    url = "https://www.x-one.co.th/"
    soup = BeautifulSoup(_http_get(url).text, "html.parser")
    table = soup.select_one("table#exchange-rate-table")
    if not table:
        raise ValueError("未找到 table#exchange-rate-table")
    for idx, tr in enumerate(table.select("tr")):
        if idx == 0:
            continue
        classes = tr.get("class") or []
        if "hidden" in classes or "gray-background" in classes:
            continue
        tds = tr.select("td")
        if len(tds) < 4:
            continue
        flag_text = tds[0].select_one(".flag-text")
        cur = flag_text.get_text(strip=True).upper() if flag_text else ""
        if cur == "TWD":
            return make_result(
                buy=to_float(tds[2].get_text(strip=True)),
                sell=to_float(tds[3].get_text(strip=True)),
            )
    raise ValueError("未找到 Xone TWD 匯率")


# ---------------------------------------------------------------------------
# 6. Linda Exchange (HTML)
# ---------------------------------------------------------------------------
def parse_linda_exchange() -> dict[str, Any]:
    url = "https://www.lindaexchange.com/EN/exchange"
    soup = BeautifulSoup(_http_get(url).text, "html.parser")
    table = soup.select_one("table.currency-table")
    if not table:
        raise ValueError("未找到 table.currency-table")
    for tr in table.select("tbody tr"):
        tds = tr.select("td")
        if len(tds) < 4:
            continue
        cur_txt = tds[1].get_text(strip=True)
        code = cur_txt.split()[0].upper() if cur_txt else ""
        if code == "TWD":
            return make_result(
                buy=to_float(tds[2].get_text(strip=True)),
                sell=to_float(tds[3].get_text(strip=True)),
            )
    raise ValueError("未找到 Linda Exchange TWD 匯率")


# ---------------------------------------------------------------------------
# 7. k79 (HTML)
# ---------------------------------------------------------------------------
def parse_k79() -> dict[str, Any]:
    url = "https://www.k79exchange.com/"
    soup = BeautifulSoup(_http_get(url).text, "html.parser")
    table = soup.select_one("table.rateTable")
    if not table:
        raise ValueError("未找到 table.rateTable")
    for tr in table.select("tbody tr.header"):
        tds = tr.select("td")
        if len(tds) < 5:
            continue
        cur_txt = tds[2].get_text(strip=True)
        code = cur_txt.split()[0].upper() if cur_txt else ""
        if code == "TWD":
            return make_result(
                buy=to_float(tds[3].get_text(strip=True)),
                sell=to_float(tds[4].get_text(strip=True)),
            )
    raise ValueError("未找到 k79 TWD 匯率")


# ---------------------------------------------------------------------------
# 8. Twelvevictory (HTML)
# ---------------------------------------------------------------------------
def parse_twelvevictory() -> dict[str, Any]:
    url = "https://www.twelvevictory.com/en/exchange"
    soup = BeautifulSoup(_http_get(url).text, "html.parser")
    table = soup.select_one("table.text-nowrap.nowrap-controller.w-100")
    if not table:
        raise ValueError("未找到 Twelvevictory 匯率表")
    for tr in table.select("tbody tr"):
        tds = tr.select("td")
        if len(tds) < 4:
            continue
        cur_el = tds[0].select_one("div.text-curr h5")
        cur = cur_el.get_text(strip=True).upper() if cur_el else ""
        if cur == "TWD":
            buys = tds[2].select("div.text-center h5")
            sells = tds[3].select("div.text-center h5")
            buy_txt = (buys[1] if len(buys) > 1 else buys[0]).get_text(strip=True)
            sell_txt = (sells[1] if len(sells) > 1 else sells[0]).get_text(strip=True)
            return make_result(buy=to_float(buy_txt), sell=to_float(sell_txt))
    raise ValueError("未找到 Twelvevictory TWD 匯率")


# ---------------------------------------------------------------------------
# 9. TTexchange (JSON API)
# ---------------------------------------------------------------------------
def parse_tt_exchange() -> dict[str, Any]:
    url = "https://api.software.ttexchange.com/currencies?is_main=false&branch_id=1"
    rows = _http_get(url).json()
    for row in rows:
        if str(row.get("name", "")).strip().upper() == "TWD":
            return make_result(
                buy=to_float(row.get("current_buy_rate")),
                sell=to_float(row.get("current_sell_rate")),
            )
    raise ValueError("未找到 TTexchange TWD 匯率")


# ---------------------------------------------------------------------------
# 10. Ratchada Exchange (HTML, 牌告時間 UTC+7 → 轉 UTC+8)
# ---------------------------------------------------------------------------
def parse_ratchada() -> dict[str, Any]:
    url = "https://ratchadaexchange.shop/"
    html = _http_get(url).text
    soup = BeautifulSoup(html, "html.parser")
    plain = soup.get_text(" ", strip=True)

    src_ts = None
    m = re.search(r"Last\s*Update\s*:?\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})", plain, re.I)
    if m:
        dt_th = datetime.strptime(re.sub(r"\s+", " ", m.group(1)), "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ_TH)
        src_ts = dt_th.astimezone(TZ_TW).isoformat(timespec="seconds")

    trs = soup.select("table tr")
    for idx, tr in enumerate(trs):
        if tr.find("table"):
            continue
        row_txt = tr.get_text(" ", strip=True)
        if not re.search(r"\bTWD\b", row_txt, re.I):
            continue
        # 嘗試從本列與緊鄰下一列（若跨列顯示面額）找出兩個合法匯率
        candidates = [row_txt]
        if idx + 1 < len(trs) and not trs[idx + 1].find("table"):
            candidates.append(trs[idx + 1].get_text(" ", strip=True))
        for cand in candidates:
            nums = [float(x) for x in re.findall(r"\b\d+\.\d+\b", cand)]
            nums = [v for v in nums if 0.5 <= v <= 2.0]
            if len(nums) >= 2:
                buy, sell = nums[-2], nums[-1]
                if sell >= buy:
                    return make_result(buy=buy, sell=sell, source_updated_at=src_ts)

    # 備援：直接從純文字區塊擷取 TWD 後方兩個浮點數
    bm = re.search(r"\bTWD\b.{0,80}?(\d\.\d{2,5})\s+(\d\.\d{2,5})", plain, re.I)
    if bm:
        buy, sell = float(bm.group(1)), float(bm.group(2))
        if 0.5 <= buy <= sell <= 2.0:
            return make_result(buy=buy, sell=sell, source_updated_at=src_ts)
    raise ValueError("未找到 Ratchada Exchange TWD 匯率")


# ---------------------------------------------------------------------------
# 11. Vasu Exchange (HTML, 牌告時間 UTC+7 → 轉 UTC+8)
# ---------------------------------------------------------------------------
def parse_vasuexchange() -> dict[str, Any]:
    url = "https://www.vasuexchange.co.th/"
    html = _http_get(url).text
    soup = BeautifulSoup(html, "html.parser")
    plain = soup.get_text(" ", strip=True)

    src_ts = None
    m = re.search(
        r"Latest\s*Update\s*:?\s*(?:[A-Za-z]+\s+)?(\d{1,2}\s+[A-Za-z]+\s+\d{4}\s*[-,]?\s*\d{2}:\d{2})",
        plain,
        re.I,
    )
    if m:
        cleaned = re.sub(r"\s*[-,]\s*", " - ", m.group(1).strip())
        cleaned = re.sub(r"\s+", " ", cleaned)
        for fmt in ("%d %B %Y - %H:%M", "%d %b %Y - %H:%M"):
            try:
                dt_th = datetime.strptime(cleaned, fmt).replace(tzinfo=TZ_TH)
                src_ts = dt_th.astimezone(TZ_TW).isoformat(timespec="seconds")
                break
            except ValueError:
                continue

    for tr in soup.select("table tr"):
        if tr.find("table"):
            continue
        cells = tr.find_all(["td", "th"], recursive=False)
        if len(cells) < 3:
            continue
        row_txt = " ".join(c.get_text(" ", strip=True) for c in cells)
        if not re.search(r"\bTWD\b", row_txt, re.I):
            continue
        nums = [float(x) for x in re.findall(r"\b\d+\.\d+\b", row_txt)]
        nums = [v for v in nums if 0.5 <= v <= 2.0]
        if len(nums) >= 2:
            buy, sell = nums[-2], nums[-1]
            if sell >= buy:
                return make_result(buy=buy, sell=sell, source_updated_at=src_ts)

    # 備援：若改版為 div 排版，直接從純文字區塊擷取
    bm = re.search(r"\bTWD\b.{0,80}?(\d\.\d{2,5})\s+(\d\.\d{2,5})", plain, re.I)
    if bm:
        buy, sell = float(bm.group(1)), float(bm.group(2))
        if 0.5 <= buy <= sell <= 2.0:
            return make_result(buy=buy, sell=sell, source_updated_at=src_ts)

    raise ValueError("未找到 Vasu Exchange TWD 匯率")


# ---------------------------------------------------------------------------
# 12. HappyRich (L02 素萬那普機場, JSON API)
# ---------------------------------------------------------------------------
def parse_happyrich_l02() -> dict[str, Any]:
    url = "https://apihappyrichweboffical.happyrich.co.th/api/rates?location=L02&lang=th"
    payload = _http_get(url).json()
    src_ts = None
    eff = payload.get("effective_at")
    if eff:
        try:
            src_ts = datetime.fromisoformat(eff).astimezone(TZ_TW).isoformat(timespec="seconds")
        except ValueError:
            src_ts = None
    for cur in payload.get("currencies", []):
        if str(cur.get("code", "")).strip().upper() == "TWD":
            prod = (cur.get("products") or [{}])[0]
            return make_result(
                buy=to_float(prod.get("buy")),
                sell=to_float(prod.get("sell")),
                source_updated_at=src_ts,
                denom=prod.get("label"),
            )
    raise ValueError("未找到 HappyRich (L02) TWD 匯率")


# ---------------------------------------------------------------------------
# 13. Superrich Orange (JSON API POST, 取 is_default == true)
# ---------------------------------------------------------------------------
def parse_superrich_orange() -> dict[str, Any]:
    url = "https://www.superrich1965.com/spr/front/exchange-rate/get"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.superrich1965.com",
        "Referer": "https://www.superrich1965.com/en/exchange-rate",
    }
    payload = _http_post(url, headers=headers, json_body={}).json()
    data = payload.get("data") or {}
    src_ts = None
    ut = data.get("update_time")
    if ut:
        dt = datetime.fromtimestamp(float(ut) / 1000.0, tz=timezone.utc).astimezone(TZ_TW)
        src_ts = dt.isoformat(timespec="seconds")
    for cur in data.get("datas", []):
        if str(cur.get("currency_code", "")).strip().upper() == "TWD":
            denoms = cur.get("denom_list") or []
            chosen = next((d for d in denoms if d.get("is_default")), denoms[0] if denoms else None)
            if not chosen:
                break
            return make_result(
                buy=to_float(chosen.get("buy_rate_amount")),
                sell=to_float(chosen.get("sell_rate_amount")),
                source_updated_at=src_ts,
                denom=chosen.get("show_denom"),
            )
    raise ValueError("未找到 Superrich Orange TWD 匯率")


# ---------------------------------------------------------------------------
# 14. BangkokBank 盤谷銀行台灣分行 (HTML Big5, 泰幣現金取倒數)
# ---------------------------------------------------------------------------
def parse_bangkok_bank() -> dict[str, Any]:
    url = "http://www.bbl.com.tw/exrate.asp"
    html = _http_get(url, encoding="big5").text
    table_start = html.find('<table style="width:430px; border:1px solid gray;"')
    if table_start == -1:
        raise ValueError("未找到 BangkokBank 匯率表格")
    table_end = html.find("</table>", table_start)
    table_html = html[table_start : table_end + 8]
    tr_list = re.findall(r"<tr>(.*?)</tr>", table_html, flags=re.S)
    if tr_list:
        tr_list.pop(0)  # 表頭

    src_ts = None
    if tr_list:
        tm = re.search(
            r'<td colspan=3 class="th1 th1">([\d-]+\s+\d{2}\s*:\s*\d{2})</td>',
            tr_list[-1],
        )
        if tm:
            raw_t = re.sub(r"\s+", " ", tm.group(1)).replace(" :", ":").replace(": ", ":").strip()
            dt = datetime.strptime(raw_t, "%Y-%m-%d %H:%M").replace(tzinfo=TZ_TW)
            src_ts = dt.isoformat(timespec="seconds")

    for row in tr_list[:-1]:
        thm = re.search(r'<th class="tdl th\d+" scope="row">(.+?)</th>', row)
        if not thm:
            continue
        label = thm.group(1).strip()
        if label.startswith("THB") and "泰幣現金" in label:
            tds = re.findall(r'<td class="tdr td\d+">([\d.]+)</td>', row)
            if len(tds) >= 2:
                bank_buy = to_float(tds[0])
                bank_sell = to_float(tds[1])
                if bank_buy and bank_sell:
                    return make_result(
                        buy=round(1.0 / bank_sell, 3),
                        sell=round(1.0 / bank_buy, 3),
                        source_updated_at=src_ts,
                    )
    raise ValueError("未找到 BangkokBank THB (泰幣現金) 匯率")


# ---------------------------------------------------------------------------
# 15 & 16. 台灣銀行（三層備援：BOT CSV → HaoRate Open Data v3 → FinMind API）
# ---------------------------------------------------------------------------
_BOT_DATA_CACHE: dict[str, Any] = {}


def _iso_to_tw(iso_str: str | None) -> str | None:
    if not iso_str:
        return None
    try:
        s = str(iso_str).strip().replace("Z", "+00:00")
        return datetime.fromisoformat(s).astimezone(TZ_TW).isoformat(timespec="seconds")
    except ValueError:
        return None


def _fetch_bot_from_csv() -> dict[str, Any]:
    url = "https://rate.bot.com.tw/xrt/flcsv/0/day"
    for ua in (
        "python-requests/2.31.0",
        "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)",
        DEFAULT_UA,
    ):
        resp = _http_get(
            url,
            headers={"User-Agent": ua, "Accept": "text/csv,text/plain,*/*"},
            encoding="utf-8-sig",
        )
        reader = csv.reader(io.StringIO(resp.text))
        for row in reader:
            if not row:
                continue
            code = row[0].lstrip("\ufeff").strip().strip('"').upper()
            if code == "THB" and len(row) >= 14:
                cash_buy, cash_sell = to_float(row[2]), to_float(row[12])
                spot_buy, spot_sell = to_float(row[3]), to_float(row[13])
                if cash_buy and cash_sell and spot_buy and spot_sell:
                    return {
                        "cash": (cash_buy, cash_sell),
                        "spot": (spot_buy, spot_sell),
                        "source_updated_at": None,
                        "data_source": "台灣銀行 CSV",
                    }
    raise ValueError("台灣銀行 CSV 中未找到有效 THB 匯率")


def _fetch_bot_from_haorate() -> dict[str, Any]:
    url = "https://app.haotool.org/ratewise/api/v3/summary.json"
    payload = _http_get(url, headers={"Accept": "application/json"}, timeout=15).json()
    cash_pair = None
    spot_pair = None
    src_ts = None
    for board in payload.get("boards") or []:
        if board.get("providerId") != "bot":
            continue
        thb = (board.get("rates") or {}).get("THB")
        if not thb:
            continue
        b, s = to_float(thb.get("buy")), to_float(thb.get("sell"))
        if not b or not s:
            continue
        dm = str(board.get("deliveryMethod", "")).lower()
        if dm == "cash":
            cash_pair = (b, s)
            src_ts = src_ts or _iso_to_tw(board.get("sourcePublishedAt"))
        elif dm in ("account", "spot"):
            spot_pair = (b, s)
            src_ts = src_ts or _iso_to_tw(board.get("sourcePublishedAt"))
    if cash_pair and spot_pair:
        return {
            "cash": cash_pair,
            "spot": spot_pair,
            "source_updated_at": src_ts,
            "data_source": "HaoRate 匯率好工具 v3",
        }
    raise ValueError("HaoRate v3 中未找到完整台灣銀行 THB 現金/即期匯率")


def _fetch_bot_from_finmind() -> dict[str, Any]:
    start_date = (datetime.now(TZ_TW) - timedelta(days=14)).strftime("%Y-%m-%d")
    url = (
        "https://api.finmindtrade.com/api/v4/data"
        f"?dataset=TaiwanExchangeRate&data_id=THB&start_date={start_date}"
    )
    payload = _http_get(url, headers={"Accept": "application/json"}, timeout=15).json()
    rows = payload.get("data") or []
    for row in reversed(rows):
        cb, cs = to_float(row.get("cash_buy")), to_float(row.get("cash_sell"))
        sb, ss = to_float(row.get("spot_buy")), to_float(row.get("spot_sell"))
        if cb and cs and sb and ss:
            d = str(row.get("date", "")).strip()
            src_ts = f"{d}T00:00:00+08:00" if re.match(r"^\d{4}-\d{2}-\d{2}$", d) else None
            return {
                "cash": (cb, cs),
                "spot": (sb, ss),
                "source_updated_at": src_ts,
                "data_source": "FinMind API",
            }
    raise ValueError("FinMind API 中未找到有效 THB 匯率")


def _fetch_bot_data() -> dict[str, Any]:
    if "data" in _BOT_DATA_CACHE:
        return _BOT_DATA_CACHE["data"]
    errors: list[str] = []
    for label, fn in (
        ("BOT CSV", _fetch_bot_from_csv),
        ("HaoRate v3", _fetch_bot_from_haorate),
        ("FinMind", _fetch_bot_from_finmind),
    ):
        try:
            data = fn()
            _BOT_DATA_CACHE["data"] = data
            return data
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {type(exc).__name__}: {exc}")
    raise RuntimeError("台灣銀行三層備援皆失敗 -> " + " | ".join(errors))


def reset_caches() -> None:
    _BOT_DATA_CACHE.clear()


def parse_taiwan_bank_cash() -> dict[str, Any]:
    data = _fetch_bot_data()
    bank_buy, bank_sell = data["cash"]
    return make_result(
        buy=round(1.0 / bank_sell, 3),
        sell=round(1.0 / bank_buy, 3),
        source_updated_at=data.get("source_updated_at"),
        data_source=data.get("data_source"),
    )


def parse_taiwan_bank_spot() -> dict[str, Any]:
    data = _fetch_bot_data()
    bank_buy, bank_sell = data["spot"]
    return make_result(
        buy=round(1.0 / bank_sell, 3),
        sell=round(1.0 / bank_buy, 3),
        source_updated_at=data.get("source_updated_at"),
        data_source=data.get("data_source"),
    )


# ---------------------------------------------------------------------------
# 單一註冊表（15 家機構 / 16 筆牌告）
# ---------------------------------------------------------------------------
EXCHANGES: list[dict[str, Any]] = [
    {
        "id": "superrich_green",
        "map_url": "https://maps.app.goo.gl/5tyved3gXkTKLLBu9",
        "name": "Superrich綠色",
        "category": "exchange",
        "default_checked_bank": False,
        "enabled": True,
        "url": "https://www.superrichthailand.com/#!/th/exchange",
        "fn": parse_superrich_green,
    },
    {
        "id": "grandsuperrich",
        "map_url": "https://maps.app.goo.gl/ERhYXjmEssqd5Pvo7",
        "name": "Grandsuperrich",
        "category": "exchange",
        "enabled": True,
        "url": "https://www.grandsuperrich.com/",
        "fn": parse_grandsuperrich,
    },
    {
        "id": "linda_exchange",
        "map_url": "https://www.google.com/maps/search/?api=1&query=Linda+Exchange+169+Pradipat+Rd+Bangkok",
        "name": "Linda Exchange",
        "category": "exchange",
        "enabled": True,
        "url": "https://www.lindaexchange.com/EN/exchange",
        "fn": parse_linda_exchange,
    },
    {
        "id": "siam_exchange",
        "map_url": "https://www.google.com/maps/search/?api=1&query=Siam+Exchange+422/3+Phaya+Thai+Rd+Bangkok",
        "name": "Siam Exchange",
        "category": "exchange",
        "enabled": True,
        "url": "http://siamexchange.co.th/",
        "fn": parse_siam_exchange,
    },
    {
        "id": "happyrich_l02",
        "map_url": "https://www.google.com/maps/search/?api=1&query=HappyRich+Exchange+Suvarnabhumi+Airport+B1",
        "name": "HappyRich (L02)",
        "category": "exchange",
        "enabled": True,
        "url": "https://happyrich.co.th/rates?location=L02",
        "fn": parse_happyrich_l02,
    },
    {
        "id": "vasuexchange",
        "map_url": "https://www.google.com/maps/search/?api=1&query=Vasu+Exchange+Sukhumvit+Soi+7/1+Bangkok",
        "name": "Vasu Exchange",
        "category": "exchange",
        "enabled": True,
        "url": "https://www.vasuexchange.co.th/",
        "fn": parse_vasuexchange,
    },
    {
        "id": "ratchada",
        "map_url": "https://www.google.com/maps/search/?api=1&query=Ratchada+Exchange+78/13+Pracha+Rat+Bamphen+Rd+Bangkok",
        "name": "Ratchada Exchange",
        "category": "exchange",
        "enabled": True,
        "url": "https://ratchadaexchange.shop/",
        "fn": parse_ratchada,
    },
    {
        "id": "oh_rich",
        "map_url": "https://www.google.com/maps/search/?api=1&query=OH+RiCH+Superrich+Sindhorn+Tower+1+Bangkok",
        "name": "OH! Rich",
        "category": "exchange",
        "enabled": True,
        "url": "https://www.ohrich.com/rate/",
        "fn": parse_oh_rich,
    },
    {
        "id": "xone",
        "map_url": "https://www.google.com/maps/search/?api=1&query=X-One+Currency+Exchange+149/7+Surawong+Rd+Bangkok",
        "name": "Xone",
        "category": "exchange",
        "enabled": True,
        "url": "https://www.x-one.co.th/",
        "fn": parse_xone,
    },
    {
        "id": "twelvevictory",
        "map_url": "https://www.google.com/maps/search/?api=1&query=Twelve+Victory+Exchange+231+Pradipat+Rd+Bangkok",
        "name": "Twelvevictory",
        "category": "exchange",
        "enabled": True,
        "url": "https://www.twelvevictory.com/en/exchange",
        "fn": parse_twelvevictory,
    },
    {
        "id": "k79",
        "map_url": "https://www.google.com/maps/search/?api=1&query=K79+Exchange+2063+Sukhumvit+Rd+Bangkok",
        "name": "k79",
        "category": "exchange",
        "enabled": True,
        "url": "https://www.k79exchange.com/",
        "fn": parse_k79,
    },
    {
        "id": "superrich_orange",
        "map_url": "https://maps.app.goo.gl/afKtm69hy7NYGCow8",
        "name": "Superrich Orange",
        "category": "exchange",
        "enabled": True,
        "url": "https://www.superrich1965.com/en/exchange-rate",
        "fn": parse_superrich_orange,
    },
    {
        "id": "tt_exchange",
        "map_url": "https://www.google.com/maps/search/?api=1&query=T.T.+Currency+Exchange+Pattaya+Headquarters",
        "name": "TTexchange",
        "category": "exchange",
        "enabled": True,
        "url": "https://ttexchange.com/",
        "fn": parse_tt_exchange,
    },
    {
        "id": "bangkok_bank",
        "map_url": "https://www.google.com/maps/search/?api=1&query=盤谷銀行+台北分行+台北市松江路121號",
        "name": "BangkokBank",
        "category": "bank",
        "enabled": True,
        "url": "http://www.bbl.com.tw/exrate.asp",
        "fn": parse_bangkok_bank,
    },
    {
        "id": "taiwan_bank_cash",
        "map_url": "https://www.google.com/maps/search/?api=1&query=台灣銀行+總行+台北市重慶南路一段120號",
        "name": "台灣銀行（現金）",
        "category": "bank",
        "enabled": True,
        "url": "https://rate.bot.com.tw/xrt?Lang=zh-TW",
        "fn": parse_taiwan_bank_cash,
    },
    {
        "id": "taiwan_bank_spot",
        "map_url": "https://www.google.com/maps/search/?api=1&query=台灣銀行+總行+台北市重慶南路一段120號",
        "name": "台灣銀行（即期）",
        "category": "bank",
        "enabled": True,
        "url": "https://rate.bot.com.tw/xrt?Lang=zh-TW",
        "fn": parse_taiwan_bank_spot,
    },
]

EXCHANGE_MAP: dict[str, dict[str, Any]] = {e["id"]: e for e in EXCHANGES}
ORDER_INDEX: dict[str, int] = {e["id"]: i for i, e in enumerate(EXCHANGES)}