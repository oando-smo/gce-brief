"""Record OANDO's intraday price from NGN Market into data/intraday/<yyyy-mm-dd>.json.

NGN Market refreshes NGX prices about every 20 minutes during trading hours. This runs every
10 minutes and only adds a point when the price snapshot has changed (new last_updated time).
Dates are Lagos time (WAT, UTC+1). The API key comes from the NGNMARKET_KEY secret.
"""
import json, os, sys, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

WAT = timezone(timedelta(hours=1))
SYMBOL = "OANDO"
KEY = os.environ.get("NGNMARKET_KEY", "").strip()
if not KEY:
    sys.exit("NGNMARKET_KEY secret is missing")

# The NGN Market plan has a monthly call quota, so never call outside NGX hours:
# Monday to Friday, 09:50 to 14:55 Lagos time. FORCE_RECORD=1 skips this check (manual test runs only).
_now = datetime.now(WAT)
if os.environ.get("FORCE_RECORD") != "1" and (_now.weekday() > 4 or not (9 * 60 + 50 <= _now.hour * 60 + _now.minute <= 14 * 60 + 55)):
    print("Outside NGX hours (%s Lagos); no API call made" % _now.strftime("%a %H:%M"))
    sys.exit(0)

req = urllib.request.Request(
    "https://api.ngnmarket.com/v1/companies?search=" + SYMBOL + "&limit=20",
    headers={
        "Authorization": "Bearer " + KEY,
        "Accept": "application/json",
        "User-Agent": "DailySituation/1.0 (+https://oando-smo.github.io/gce-brief/)",
    },
)
try:
    with urllib.request.urlopen(req, timeout=30) as r:
        for k, v in r.headers.items():  # the API reports the monthly quota in its headers
            if any(w in k.lower() for w in ("limit", "remaining", "quota", "reset")):
                print("API header", k + ":", v)
        body = json.load(r)
except urllib.error.HTTPError as e:
    sys.exit("NGN Market answered HTTP %s: %s" % (e.code, e.read()[:400].decode("utf-8", "replace")))

rows = body
for _ in range(3):  # the list sits at body["data"]["data"]; allow for other wrappers too
    if isinstance(rows, dict):
        rows = rows.get("data") or rows.get("companies") or rows.get("items") or []
co = next((c for c in rows or [] if str(c.get("symbol", "")).upper() == SYMBOL), None)
if not co:
    sys.exit("OANDO not in response: " + json.dumps(body)[:500])

def num(*names):
    for n in names:
        v = co.get(n)
        if v is not None:
            try:
                return float(v)
            except (TypeError, ValueError):
                pass
    return None

price = num("price", "current_price")
if price is None:
    sys.exit("No price in response: " + json.dumps(co)[:500])

now = datetime.now(WAT)
upd_raw = co.get("last_updated") or co.get("lastUpdated") or ""
try:
    upd = datetime.fromisoformat(str(upd_raw).replace("Z", "+00:00")).astimezone(WAT)
except ValueError:
    upd = now
if upd.date() != now.date():
    print("Snapshot is from", upd.isoformat(), "- market not updated today yet; nothing to record")
    sys.exit(0)

if not (9 * 60 <= upd.hour * 60 + upd.minute <= 17 * 60):
    print("Snapshot at", upd.strftime("%H:%M"), "is outside 09:00 to 17:00; not recorded")
    sys.exit(0)

path = os.path.join("data", "intraday", now.strftime("%Y-%m-%d") + ".json")
day = {"symbol": SYMBOL, "date": now.strftime("%Y-%m-%d"), "source": "NGN Market", "points": []}
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        day = json.load(f)

t = upd.strftime("%H:%M")
pts = day["points"]
if pts and pts[-1]["t"] == t and pts[-1]["p"] == price:
    print("No new snapshot since", t)
    sys.exit(0)

pts.append({"t": t, "p": price, "v": num("volume")})
day.update({
    "prev_close": num("prev_close", "previous_close"),
    "high": num("day_high", "high"),
    "low": num("day_low", "low"),
    "change_pct": num("price_change_percent", "change_percent"),
    "updated": upd.isoformat(timespec="minutes"),
})
with open(path, "w", encoding="utf-8") as f:
    json.dump(day, f, separators=(",", ":"))
print("Recorded", t, price)
