"""Rebuild the market data string used by the Daily Situation pages (data/market.json).

This is a Python copy of the Power BI queries and of the DAX measure "GM Data Mkt" in the
GCE DAILY model, so the site can run the same page code without Power BI.

Output data/market.json:
  {"m": "<12 sections split by chr(167), rows by chr(182), fields by chr(166)>",
   "asof": "<UTC time>", "counts": {...}, "status": {"<source>": "ok" | "failed: ..."}}

Every source is fetched on its own. A source that fails keeps the rows saved in
data/market/cache.json from earlier runs, so one blocked website never empties a page.
Only the Python standard library is used.
"""
import json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

WAT = timezone(timedelta(hours=1))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_PATH = os.path.join(ROOT, "data", "market", "cache.json")
OUT_PATH = os.path.join(ROOT, "data", "market.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
F, R, S = chr(166), chr(182), chr(167)
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
STATUS = {}


# ---------------------------------------------------------------- helpers
def get(url, tries=3, accept="application/json", timeout=45):
    last = None
    for i in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            last = "HTTP %s" % e.code
            if e.code in (400, 401, 403, 404):
                break
        except Exception as e:  # network, timeout
            last = type(e).__name__ + ": " + str(e)[:80]
        time.sleep(2 + 3 * i)
    raise RuntimeError(last)


def jget(url, **kw):
    return json.loads(get(url, **kw))


def ms_date(ms):
    return (datetime(1970, 1, 1) + timedelta(milliseconds=ms)).date().isoformat()


def num(v):
    if v is None or v == "":
        return None
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return None


def rd(x, nd):
    """DAX style ROUND then text: half away from zero, no trailing zeros, blank as empty text."""
    if x is None:
        return ""
    d = Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-nd), rounding=ROUND_HALF_UP)
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def raw(x):
    if x is None:
        return ""
    s = repr(float(x))
    return s[:-2] if s.endswith(".0") else s


def load_cache():
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def run(name, cache, fn, merge=True):
    """Run one source. New rows overwrite cached rows with the same key; a failure keeps the cache."""
    try:
        rows = fn()
        if not rows:
            raise RuntimeError("no rows returned")
        old = cache.get(name, {}) if merge else {}
        old.update(rows)
        cache[name] = old
        STATUS[name] = "ok (%d rows)" % len(rows)
    except Exception as e:
        STATUS[name] = "failed: %s" % e
        cache.setdefault(name, {})


# ---------------------------------------------------------------- sources (keys are ISO dates)
def src_stockanalysis():
    d = jget("https://stockanalysis.com/api/symbol/a/NGX-OANDO/history?range=5Y&period=daily")["data"]
    out = {}
    for r in d:
        c = num(r.get("c"))
        if c and c > 0:
            out[r["t"][:10]] = [num(r.get("o")), num(r.get("h")), num(r.get("l")), c, num(r.get("v"))]
    return out


def src_naijaticker():
    txt = get("https://naijaticker.com/stocks/oando", accept="text/html").replace("\\", "")
    a = txt.index('"points":[{"d":') + len('"points":[{"d":')
    b = txt.index('],"label":"OANDO price"', a)
    recs = json.loads('[{"d":' + txt[a:b] + "]")
    return {r["d"][:10]: [r["c"], r["v"]] for r in recs if r.get("v") is not None}


def chart_pairs(url, key=None):
    d = jget(url)
    d = d[key] if key else d
    return {ms_date(p[0]): float(p[1]) for p in d if p[1] is not None and float(p[1]) > 0}


def src_sa_history():
    d = jget("https://api.stockanalysis.com/api/symbol/a/ngx-oando/history?type=chart")["data"]
    return {ms_date(p[0]): float(p[1]) for p in d if p[1] and float(p[1]) > 0}


def src_ngx():
    return chart_pairs("https://doclib.ngxgroup.com/REST/api/stockchartdata/NGOANDO00002")


def stockbubbles_row():
    src = jget("https://api.stockbubbles.com.ng/api/stocks/stock-data")
    for r in src:
        if str(r.get("Symbol", "")).upper() == "OANDO":
            return r
    raise RuntimeError("OANDO not in feed")


def src_live():
    r = stockbubbles_row()
    t = r["TradeDate"]
    d = date(t[0], t[1], t[2]).isoformat()
    if not num(r.get("Volume")):   # the feed moves to the new date on a public holiday too, with the old price and no volume
        raise RuntimeError("no OANDO trade on " + d)
    return {d: [num(r.get("Open")), num(r.get("High")), num(r.get("Low")), num(r.get("LastPrice")), num(r.get("Volume"))]}


def src_snapshot():
    r = stockbubbles_row()
    px, cap = num(r.get("LastPrice")), num(r.get("MarketCap"))
    if not px or not cap:
        raise RuntimeError("no price or market cap")
    return {"shares": cap / px}


def src_sa_peer(slug):
    return lambda: {ms_date(p[0]): float(p[1]) for p in jget("https://api.stockanalysis.com/api/symbol/a/%s/history?type=chart" % slug)["data"] if p[1] and float(p[1]) > 0}


def src_ngx_index():
    return chart_pairs("https://doclib.ngxgroup.com/REST/api/chartdata/NGXOILGAS?path=IndiciesData", "IndiciesData")


def yahoo(sym, since="2000-01-01"):
    last = None
    for host in ("query1", "query2"):
        try:
            res = jget("https://%s.finance.yahoo.com/v8/finance/chart/%s?period1=946684800&period2=9999999999&interval=1d" % (host, urllib.parse.quote(sym)))["chart"]["result"][0]
            break
        except Exception as e:
            last = e
    else:
        raise last
    off, cur = res["meta"].get("gmtoffset", 0), res["meta"].get("currency", "")
    cl = res["indicators"]["quote"][0]["close"]
    out = {}
    for t, c in zip(res["timestamp"], cl):
        if c is None or c <= 0:
            continue
        d = (datetime(1970, 1, 1) + timedelta(seconds=t + off)).date().isoformat()
        if d >= since:
            out[d] = round(c, 2)
    return out, cur


def yahoo_live(sym):
    """Latest price of a futures contract from the free Yahoo Finance chart feed (no key, a few minutes behind the exchange).
    Returns {date: price} for the date of the last trade, so it overwrites that day's row from the daily history."""
    last = None
    for host in ("query1", "query2"):
        try:
            res = jget("https://%s.finance.yahoo.com/v8/finance/chart/%s?interval=1m&range=1d" % (host, urllib.parse.quote(sym)))["chart"]["result"][0]
            break
        except Exception as e:
            last = e
    else:
        raise last
    meta = res["meta"]
    price, ts = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if not price or not ts or price <= 0:
        raise RuntimeError("no live price for " + sym)
    d = (datetime(1970, 1, 1) + timedelta(seconds=ts + meta.get("gmtoffset", 0))).date().isoformat()
    return {d: round(price, 2)}


# ---- Oando on the Johannesburg Stock Exchange (secondary listing, code OAO). Prices are in South African cents.
JSE_DIR = os.path.join(ROOT, "data", "intraday", "jse")


def yahoo_chart(sym, query):
    last = None
    for host in ("query1", "query2"):
        try:
            return jget("https://%s.finance.yahoo.com/v8/finance/chart/%s?%s" % (host, urllib.parse.quote(sym), query))["chart"]["result"][0]
        except Exception as e:
            last = e
    raise last


def src_jse(span="5Y"):
    """Daily rows {date: [open, high, low, close, volume]} from stockanalysis, the same source as the NGX history.
    A session with no trade keeps the last price and has volume 0. Yahoo's daily series is not used: on 28 Dec 2026 it
    missed the trades of 23 and 24 December and gave some prices in rand (0.14) instead of cents (14)."""
    out = {}
    for r in jget("https://stockanalysis.com/api/symbol/a/JSE-OAO/history?range=%s&period=Daily" % span)["data"]:
        c = num(r.get("c"))
        if c and c > 0:
            k = 100 if c < 1 else 1   # a price in rand
            out[r["t"][:10]] = [round(v * k, 2) if v else None for v in (num(r.get("o")), num(r.get("h")), num(r.get("l")), c)] + [num(r.get("v")) or 0]
    return out


def jse_trades(cache, span="5d"):
    """Times of the trades from Yahoo's 5 minute chart, one file per session: data/intraday/jse/<date>.json, in Lagos time.
    The file has the same shape as the NGX one. Yahoo does not carry every trade, so the day's close and volume come from
    the daily series: when they show more than the timed trades, one closing point tagged "s": "n" holds the difference
    (at 16:00, the end of the session, or at the time it was first seen on the day itself). No trade: an empty list."""
    res = yahoo_chart("OAO.JO", "interval=5m&range=" + span)
    q, daily, now, days = res["indicators"]["quote"][0], cache.get("jse", {}), datetime.now(WAT), {}
    for i, ts in enumerate(res.get("timestamp") or []):
        at = datetime.fromtimestamp(ts - ts % 300, WAT)
        day = days.setdefault(at.date().isoformat(), {})
        c, v = q["close"][i], q["volume"][i] or 0
        if c and v:
            t = at.strftime("%H:%M")
            day[t] = [round(c * 100 if c < 1 else c, 2), day.get(t, [0, 0])[1] + v]
    os.makedirs(JSE_DIR, exist_ok=True)
    n = 0
    for d, x in days.items():
        path = os.path.join(JSE_DIR, d + ".json")
        try:
            with open(path, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = {}
        seen, pts = 0, []
        for t, (c, v) in sorted(x.items()):
            seen += v
            pts.append({"t": t, "p": c, "v": seen})
        row = daily.get(d)
        if row and row[4] and (row[4] > seen or not pts or pts[-1]["p"] != row[3]):
            done = d < now.date().isoformat() or now.hour >= 16
            t = "16:00" if done else (now - timedelta(minutes=now.minute % 5)).strftime("%H:%M")
            was = [p for p in old.get("points", []) if p.get("s") == "n" and p["p"] == row[3] and p["v"] == max(row[4], seen)]
            if was and not done:
                t = was[0]["t"]
            if not pts or t > pts[-1]["t"]:
                pts.append({"t": t, "p": row[3], "v": max(row[4], seen), "s": "n"})
        before = [k for k in daily if k < d]
        out = {"symbol": "OAO", "market": "JSE", "date": d, "source": "JSE trades", "points": pts,
               "prev_close": daily[max(before)][3] if before else None,
               "high": max(p["p"] for p in pts) if pts else None, "low": min(p["p"] for p in pts) if pts else None,
               "updated": "%s %s %d" % (pts[-1]["t"], rd(pts[-1]["p"], 2), pts[-1]["v"]) if pts else "none"}
        if out != old:
            n += 1
            with open(path, "w", encoding="utf-8") as f:
                json.dump(out, f, separators=(",", ":"))
    return {"files": n, "sessions": len(days)}


PEERS = [("GENL.L", "Genel", "LSE", 1), ("SEPL.L", "Seplat LSE", "LSE", 3), ("TLW.L", "Tullow", "LSE", 6), ("OAO.JO", "Oando JSE", "JSE", 7),
         ("ENQ.L", "EnQuest", "LSE", 9), ("KOS", "Kosmos", "NYSE", 10), ("HBR.L", "Harbour", "LSE", 11), ("MER.TO", "Meren", "TSX", 12)]


def src_yahoo_commodity(sym):
    return lambda: yahoo(sym)[0]


def cbn_date(text):
    t = str(text).strip()
    p = t.split("-")
    if len(p) == 3 and p[0] in MONTHS:  # December-02-2024
        return date(int(p[2]), MONTHS.index(p[0]) + 1, int(p[1])).isoformat()
    for fmt, n in (("%Y-%m-%dT%H:%M:%S", 19), ("%Y-%m-%d", 10), ("%m/%d/%Y", None), ("%d/%m/%Y", None), ("%d-%b-%Y", None), ("%d %B %Y", None)):
        try:
            return datetime.strptime(t[:n] if n else t, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError("date " + t)


def src_fx():
    out = {}
    nfem_from = "2024-12-02"
    for r in jget("https://www.cbn.gov.ng/api/GetAllExchangeRates?format=json"):
        if str(r.get("currency", "")).strip().upper() != "US DOLLAR":
            continue
        try:
            d = cbn_date(r["ratedate"])
        except (ValueError, KeyError):
            continue
        v = num(r.get("sellingrate"))
        if v is not None and "2000-01-01" <= d < nfem_from:
            out[d] = [v, None, None]
    for r in jget("https://www.cbn.gov.ng/api/GetAllNFEM_Rates"):
        try:
            d = cbn_date(r["ratedate"])
        except (ValueError, KeyError):
            continue
        v = num(r.get("weightedAvgRate"))
        if v is not None and d >= "2000-01-01":
            out[d] = [v, num(r.get("highestrate")), num(r.get("lowestrate"))]
    return out


def src_reserves():
    out = {}
    for r in jget("https://www.cbn.gov.ng/api/GetAllReserves"):
        m, g = str(r.get("moveDate", "")), num(r.get("gross"))
        try:
            d = date(int(m[-4:]), int(m[3:5]), int(m[:2])).isoformat()
        except ValueError:
            continue
        if g is not None:
            out[d] = g / 1e9
    return out


def src_inflation():
    out = {}
    for r in jget("https://www.cbn.gov.ng/api/GetAllInflationRates"):
        try:
            d = date(int(r["tyear"]), int(r["tmonth"]), 1).isoformat()
        except (ValueError, KeyError, TypeError):
            continue
        h = num(r.get("allItemsYearOn"))
        if h is not None:
            out[d] = [h, num(r.get("foodYearOn"))]
    return out


MPR = [("2023-07-25", 18.75), ("2024-02-27", 22.75), ("2024-03-26", 24.75), ("2024-05-21", 26.25), ("2024-07-23", 26.75),
       ("2024-09-24", 27.25), ("2024-11-26", 27.5), ("2025-09-23", 27.0), ("2026-02-24", 26.5), ("2026-09-22", 23.0)]


def src_mpr():
    """Live policy rate: read the CBN "Key Decisions" page and keep every MPC decision made after the last one in MPR above.
    The rate in each decision is the first rate named in its first bullet (retain / raise / reduce / reset ... to or at X per cent).
    The row key is the last day of the meeting, the same as the dates in MPR."""
    html = get("https://www.cbn.gov.ng/MonetaryPolicy/Decisions.html", accept="text/html")
    last = MPR[-1][0]
    mon = {m.lower(): i + 1 for i, m in enumerate(MONTHS)}
    out = {}
    for blk in re.split(r"Key Decisions of the Central Bank of Nigeria Monetary Policy\s+Committee", html)[1:]:
        head = re.sub(r"<[^>]+>", " ", blk[:200])
        m = re.match(r"\s*([A-Za-z]+)\s+(\d{1,2})(?:\s*(?:-|and)\s*(?:[A-Za-z]+\s+)?(\d{1,2}))?\s*,?\s*(\d{4})", head)
        li = re.search(r"<li>(.*?)</li>", blk, re.S | re.I)
        if not m or not li or m.group(1).lower() not in mon:
            continue
        r = re.search(r"\b(?:to|at)\s+(\d{1,2}(?:\.\d+)?)\s*(?:per\s*cent|%)", re.sub(r"<[^>]+>", " ", li.group(1)), re.I)
        if not r:
            continue
        rate = float(r.group(1))
        d = date(int(m.group(4)), mon[m.group(1).lower()], int(m.group(3) or m.group(2))).isoformat()
        if d > last and 0 < rate < 60:
            out[d] = rate
    return out


# ---------------------------------------------------------------- build the string
def build(cache):
    g = lambda k: cache.get(k, {})
    # Oando Share Price: stockanalysis first, then naijaticker, long history, NGX, live (each only for dates still missing)
    sp = {d: dict(o=v[0], h=v[1], l=v[2], c=v[3], v=v[4]) for d, v in g("sa").items()}
    for d, v in g("naija").items():
        sp.setdefault(d, dict(o=None, h=None, l=None, c=v[0], v=v[1]))
    for d, c in g("sa_hist").items():
        sp.setdefault(d, dict(o=None, h=None, l=None, c=c, v=None))
    for d, c in g("ngx").items():
        sp.setdefault(d, dict(o=None, h=None, l=None, c=c, v=None))
    for d, v in g("live").items():  # the live NGX feed is the freshest, so it wins for the dates it covers
        if not v[4]:   # no shares traded, so it was not a session (1 Jan 2027 was saved this way)
            continue
        sp[d] = dict(o=v[0], h=v[1], l=v[2], c=v[3], v=v[4])
    sp = {d: x for d, x in sp.items() if x["c"] is not None}

    sec0 = [F.join([d, rd(x["h"], 2), rd(x["l"], 2), rd(x["c"], 2), rd(x["v"], 0)]) for d, x in sorted(sp.items()) if d >= "2024-01-01"]
    sec1 = [d + F + rd(p, 2) for d, p in sorted(g("brent").items()) if d >= "2024-01-01"]
    sec2 = [d + F + rd(p, 2) for d, p in sorted(g("wti").items()) if d >= "2024-01-01"]
    fx = g("fx")
    sec3 = [F.join([d, rd(v[0], 2), rd(v[1], 2), rd(v[2], 2)]) for d, v in sorted(fx.items()) if d >= "2023-01-01" and v[0] is not None]
    sec4 = [d + F + rd(v, 3) for d, v in sorted(g("reserves").items()) if d >= "2024-06-01"]
    mpr = dict(MPR)
    mpr.update({d: v for d, v in g("mpr").items() if d > MPR[-1][0]})
    steps, prev_rate = [], None
    for d, v in sorted(mpr.items()):  # a meeting that kept the rate is not a new step
        if v != prev_rate:
            steps.append((d, v))
        prev_rate = v
    sec5 = [d + F + raw(v) for d, v in steps]
    sec6 = [F.join([d, raw(v[0]), raw(v[1])]) for d, v in sorted(g("inflation").items()) if d >= "2023-01-01"]

    def yearly(series, val):
        by = {}
        for d, v in series.items():
            x = val(v)
            if x is not None:
                by.setdefault(int(d[:4]), []).append(x)
        return [str(y) + F + rd(sum(a) / len(a), 3) for y, a in sorted(by.items())]

    sec7 = yearly(g("brent"), lambda v: v)
    sec8 = yearly(fx, lambda v: v[0])

    peers = []  # (peer, venue, currency, isOando, {date: close})
    for sym, name, venue, _ in PEERS:
        p = g("peer_" + name)
        if name == "Oando JSE" and g("jse"):   # same series as the JSE view of the Share Price page
            p = {d: v[3] for d, v in g("jse").items()}
        if p:
            peers.append((name, venue, g("peer_cur_" + name).get("cur", ""), 0, p))
    peers.append(("Seplat NGX", "NGX", "NGN", 0, g("ngx_seplat")))
    peers.append(("Oando NGX", "NGX", "NGN", 1, {d: x["c"] for d, x in sp.items()}))
    peers.append(("NGX Oil & Gas", "NGX index", "pts", 0, g("ngx_index")))
    peers.append(("Aradel", "NGX", "NGN", 0, g("ngx_aradel")))
    peers = [p for p in peers if p[4]]
    peers.sort(key=lambda p: p[0].lower())
    sec9 = [F.join([p[0], p[1], p[2], str(p[3])]) for p in peers]
    sec10 = [F.join([p[0], d, rd(c, 3)]) for p in peers for d, c in sorted(p[4].items()) if d >= "2026-01-01"]
    sh = g("snapshot").get("shares")
    sec11 = rd(sh, 3) if sh else ""
    sections = [R.join(s) for s in (sec0, sec1, sec2, sec3, sec4, sec5, sec6, sec7, sec8, sec9, sec10)] + [sec11]
    # added at the end so the first 12 sections keep their places: Oando on the JSE (cents) and rand per dollar
    sec12 = [F.join([d, rd(v[1], 2), rd(v[2], 2), rd(v[3], 2), rd(v[4], 0)]) for d, v in sorted(g("jse").items()) if d >= "2024-01-01"]
    sec13 = [d + F + rd(v, 4) for d, v in sorted(g("usdzar").items()) if d >= "2024-01-01"]
    sections += [R.join(sec12), R.join(sec13)]
    counts = {"share_price": len(sec0), "brent": len(sec1), "wti": len(sec2), "fx": len(sec3), "reserves": len(sec4), "mpr": len(sec5),
              "inflation": len(sec6), "peers": len(sec9), "jse": len(sec12), "usdzar": len(sec13), "peer_prices": len(sec10)}
    return S.join(sections), counts


def main():
    cache = load_cache()
    if "--live" in sys.argv:  # quick refresh of the latest OANDO price only (used every few minutes in NGX hours)
        run("live", cache, src_live)
        run("snapshot", cache, src_snapshot, merge=False)
        return finish(cache)
    if "--ticks" in sys.argv:  # Brent and WTI latest price (used every few minutes in office hours)
        run("brent", cache, lambda: yahoo_live("BZ=F"))
        run("wti", cache, lambda: yahoo_live("CL=F"))
        run("jse", cache, lambda: src_jse("1M"))
        run("jse_trades", cache, lambda: jse_trades(cache), merge=False)
        return finish(cache)
    if "--fx" in sys.argv:  # official CBN exchange rate (published once a day, so checked every 15 minutes)
        run("fx", cache, src_fx)
        return finish(cache)
    run("sa", cache, src_stockanalysis)
    run("naija", cache, src_naijaticker)
    run("sa_hist", cache, src_sa_history)
    run("ngx", cache, src_ngx)
    run("live", cache, src_live)
    run("snapshot", cache, src_snapshot, merge=False)
    run("ngx_seplat", cache, src_sa_peer("ngx-seplat"))
    run("ngx_aradel", cache, src_sa_peer("ngx-aradel"))
    run("ngx_index", cache, src_ngx_index)
    run("brent", cache, src_yahoo_commodity("BZ=F"))
    run("wti", cache, src_yahoo_commodity("CL=F"))
    run("jse", cache, src_jse)
    run("jse_trades", cache, lambda: jse_trades(cache, "60d" if "--backfill" in sys.argv else "5d"), merge=False)
    run("usdzar", cache, src_yahoo_commodity("ZAR=X"))
    run("fx", cache, src_fx)
    run("reserves", cache, src_reserves)
    run("inflation", cache, src_inflation)
    run("mpr", cache, src_mpr)
    for sym, name, venue, _ in PEERS:
        try:
            rows, cur = yahoo(sym, since="2025-01-01")
            cache.setdefault("peer_" + name, {}).update(rows)
            cache["peer_cur_" + name] = {"cur": cur}
            STATUS["peer_" + name] = "ok (%d rows)" % len(rows)
        except Exception as e:
            STATUS["peer_" + name] = "failed: %s" % e
    return finish(cache)


def finish(cache):
    m, counts = build(cache)
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f, separators=(",", ":"), sort_keys=True)
    prev = {}
    try:
        with open(OUT_PATH, encoding="utf-8") as f:
            prev = json.load(f)
    except (OSError, ValueError):
        pass
    out = {"m": m, "asof": prev.get("asof", ""), "counts": counts, "status": STATUS}
    if prev.get("m") != m:
        out["asof"] = datetime.now(WAT).isoformat(timespec="minutes")
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    for k, v in STATUS.items():
        print("%-22s %s" % (k, v))
    print("counts", counts)
    if all(v.startswith("failed") for v in STATUS.values()):
        sys.exit("every source failed")


if __name__ == "__main__":
    main()
