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



def last_session():
    """The latest recorded day before today, or None."""
    folder = os.path.join("data", "intraday")
    days = sorted(f for f in os.listdir(folder) if f.endswith(".json") and f[:-5] < now.strftime("%Y-%m-%d")) if os.path.isdir(folder) else []
    for name in reversed(days):
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                d = json.load(f)
            if d.get("points"):
                return d
        except (OSError, ValueError):
            continue
    return None


# No trade today: a public holiday, or before the first trade
if snap["volume"] is not None and snap["volume"] <= 0:
    print("No OANDO shares traded today; nothing to record")
    sys.exit(0)
# NGN Market stamps its own update time, not the time of a trade, so on a day without trading it sends the last
# session again under today's date. On 1 Jan 2027 (a public holiday) that put all of 31 December's volume at 16:00.
if snap["source"] == "NGN Market":
    was = last_session()
    if was:
        end = was["points"][-1]
        same_volume = snap["volume"] is not None and snap["volume"] == end.get("v")
        old_base = snap["prev_close"] is not None and snap["prev_close"] == was.get("prev_close") and snap["prev_close"] != end.get("p")
        if same_volume or old_base:
            print("NGN Market is still sending the session of", was.get("date"), "; nothing to record")
            sys.exit(0)

path = os.path.join("data", "intraday", now.strftime("%Y-%m-%d") + ".json")
day = {"symbol": SYMBOL, "date": now.strftime("%Y-%m-%d"), "source": snap["source"], "points": []}
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        day = json.load(f)
t = upd.strftime("%H:%M")
pts = day["points"]
old_pts = list(pts)
dropped = 0
if snap["source"] != "NGN Market":
    # Back on the main feed: drop only the fallback points stamped at or after this trade (NGN Market lags and
    # stamps its own update time). Never clear the day: on 18 Dec 2026 a one-off fallback wiped 112 points.
    n0 = len(pts)
    pts[:] = [q for q in pts if not (q.get("s") == "n" and q["t"] >= t)]
    dropped = n0 - len(pts)
    if dropped:
        print("Dropped", dropped, "NGN Market fallback point(s)")
if pts and t < pts[-1]["t"]:
    print("Trade time", t, "is earlier than the last point", pts[-1]["t"], "; points kept as they are")
    sys.exit(0)
if not dropped and pts and pts[-1]["t"] == t and pts[-1]["p"] == snap["price"]:
    print("No new trade since", t)
    sys.exit(0)
pt = {"t": t, "p": snap["price"], "v": snap["volume"]}
if snap["source"] == "NGN Market":
    pt["s"] = "n"  # fallback point, replaced if the main feed comes back with a trade at or before this time
if pts and pts[-1]["t"] == t:
    pts[-1] = pt  # a later trade in the same minute
else:
    pts.append(pt)
day.update({"source": snap["source"], "prev_close": snap["prev_close"], "high": snap["high"], "low": snap["low"],
            "change_pct": snap["change_pct"], "updated": upd.isoformat(timespec="minutes")})
before = [q for q in old_pts if q.get("s") != "n"]
after = [q for q in pts if q.get("s") != "n"]
if len(after) < len(before):
    sys.exit("Refusing to save: %d main feed points would become %d" % (len(before), len(after)))
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w", encoding="utf-8") as f:
    json.dump(day, f, separators=(",", ":"))
print("Recorded", t, snap["price"], "from", snap["source"])
