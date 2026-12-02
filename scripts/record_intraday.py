"""Record OANDO's intraday price into data/intraday/<yyyy-mm-dd>.json.

Main source: the StockBubbles NGX feed (free, no key, no monthly quota). It carries the last trade price and the
time of the last trade, so a new point is added whenever OANDO trades. If that feed fails, NGN Market is used as a
fallback (it has a monthly call quota, so it is only called when StockBubbles fails). Dates are Lagos time (UTC+1).
Calls are only made Monday to Friday, 09:30 to 17:00 Lagos time (late trades after the 14:30 close are kept); FORCE_RECORD=1 skips that check for manual tests.
"""
import json, os, sys, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

WAT = timezone(timedelta(hours=1))
SYMBOL = "OANDO"
now = datetime.now(WAT)
if os.environ.get("FORCE_RECORD") != "1" and (now.weekday() > 4 or not (9 * 60 + 30 <= now.hour * 60 + now.minute <= 17 * 60)):
    print("Outside NGX hours (%s Lagos); no call made" % now.strftime("%a %H:%M"))
    sys.exit(0)

UA = "Mozilla/5.0 (DailySituation/1.0; +https://oando-smo.github.io/gce-brief/)"


def num(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def from_stockbubbles():
    req = urllib.request.Request("https://api.stockbubbles.com.ng/api/stocks/stock-data", headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        rows = json.load(r)
    co = next((c for c in rows if str(c.get("Symbol", "")).upper() == SYMBOL), None)
    if not co:
        raise RuntimeError("OANDO not in the StockBubbles feed")
    price = num(co.get("LastPrice"))
    if not price:
        raise RuntimeError("no price")
    t = co.get("LastTradeTime") or ""
    upd = datetime.fromisoformat(t[:19]).replace(tzinfo=WAT)
    chg = num(co.get("Change"))
    return {
        "source": "StockBubbles (NGX trades)", "price": price, "upd": upd, "volume": num(co.get("Volume")),
        "prev_close": round(price - chg, 2) if chg is not None else None,
        "high": num(co.get("High")), "low": num(co.get("Low")), "change_pct": num(co.get("PerChange")),
    }


def from_ngnmarket():
    key = os.environ.get("NGNMARKET_KEY", "").strip()
    if not key:
        raise RuntimeError("NGNMARKET_KEY secret is missing")
    req = urllib.request.Request("https://api.ngnmarket.com/v1/companies?search=" + SYMBOL + "&limit=20",
                                 headers={"Authorization": "Bearer " + key, "Accept": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        for k, v in r.headers.items():
            if any(w in k.lower() for w in ("limit", "remaining", "quota", "reset")):
                print("API header", k + ":", v)
        body = json.load(r)
    rows = body
    for _ in range(3):
        if isinstance(rows, dict):
            rows = rows.get("data") or rows.get("companies") or rows.get("items") or []
    co = next((c for c in rows or [] if str(c.get("symbol", "")).upper() == SYMBOL), None)
    if not co:
        raise RuntimeError("OANDO not in the NGN Market response")

    def g(*names):
        for n in names:
            v = num(co.get(n))
            if v is not None:
                return v
    price = g("price", "current_price")
    raw = str(co.get("last_updated") or co.get("lastUpdated") or "")
    upd = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(WAT)
    return {"source": "NGN Market", "price": price, "upd": upd, "volume": g("volume"), "prev_close": g("prev_close", "previous_close"),
            "high": g("day_high", "high"), "low": g("day_low", "low"), "change_pct": g("price_change_percent", "change_percent")}


try:
    snap = from_stockbubbles()
except Exception as e:
    print("StockBubbles failed:", e, "- trying NGN Market")
    try:
        snap = from_ngnmarket()
    except Exception as e2:
        sys.exit("No price source answered: %s" % e2)

upd = snap["upd"]
if upd.date() != now.date():
    print("Last trade", upd.isoformat(), "is not today; nothing to record")
    sys.exit(0)

path = os.path.join("data", "intraday", now.strftime("%Y-%m-%d") + ".json")
day = {"symbol": SYMBOL, "date": now.strftime("%Y-%m-%d"), "source": snap["source"], "points": []}
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        day = json.load(f)
if day.get("source") != snap["source"] and day.get("source") == "NGN Market":
    day = {"symbol": SYMBOL, "date": now.strftime("%Y-%m-%d"), "source": snap["source"], "points": []}  # replace the slower, older feed
t = upd.strftime("%H:%M")
pts = day["points"]
if pts and pts[-1]["t"] == t and pts[-1]["p"] == snap["price"]:
    print("No new trade since", t)
    sys.exit(0)
if pts and pts[-1]["t"] == t:
    pts[-1] = {"t": t, "p": snap["price"], "v": snap["volume"]}  # a later trade in the same minute
else:
    pts.append({"t": t, "p": snap["price"], "v": snap["volume"]})
day.update({"source": snap["source"], "prev_close": snap["prev_close"], "high": snap["high"], "low": snap["low"],
            "change_pct": snap["change_pct"], "updated": upd.isoformat(timespec="minutes")})
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w", encoding="utf-8") as f:
    json.dump(day, f, separators=(",", ":"))
print("Recorded", t, snap["price"], "from", snap["source"])
