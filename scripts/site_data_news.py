"""Build data/site/news.txt, the News string (GM Data News) for the site, the same way the Power BI model builds it.

Sources: Google News searches (Oando, Brent crude, naira FX), the Nairametrics and BusinessDay WordPress search
(headlines naming Oando), and monthly Google News archive searches for FX and Brent since the cut date.
Fields are joined with U+00A6, rows with U+00B6. Network errors on one source leave that source empty.
"""
import html, json, os, re, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

F, R = "¦", "¶"
D0 = date(2026, 8, 1)  # the model's cut date
WAT = timezone(timedelta(hours=1))
TODAY = datetime.now(WAT).date()
UA = {"User-Agent": "Mozilla/5.0 (DailySituation/1.0; +https://oando-smo.github.io/gce-brief/)"}
OUT = os.path.join("data", "site", "news.txt")


def get(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                return r.read()
        except Exception as e:  # noqa
            err = e
            time.sleep(2 + i * 3)
    print("fetch failed:", url[:110], err, file=sys.stderr)
    return None


GN_OK = re.compile(r"^https://news\.google\.com/rss/articles/[A-Za-z0-9_-]{20,}(\?[A-Za-z0-9=&_%.-]*)?$")


def good_link(u, h):
    """Return a link that opens. A full Google News article link is kept whole (they run past 300 characters, and a
    cut one gives Google's Error 400). Anything that is not a complete link falls back to a Google News search on the headline."""
    u = (u or "").strip()
    if u.startswith("https://news.google.com/"):
        if GN_OK.match(u):
            return u
        return "https://news.google.com/search?" + urllib.parse.urlencode({"q": h, "hl": "en-NG", "gl": "NG", "ceid": "NG:en"})
    return u if re.match(r"^https?://[^\s\u00a6\u00b6]+$", u) else ""


def rss(q, hl, gl, ceid):
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": hl, "gl": gl, "ceid": ceid})
    body = get(url)
    out = []
    if not body:
        return out
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return out
    for it in root.iter("item"):
        def g(n):
            e = it.find(n)
            return e.text if e is not None and e.text else None
        ttl, pub, link, pd = g("title") or "", g("source"), g("link") or "", g("pubDate") or ""
        head = ttl[: len(ttl) - len(pub) - 3] if pub and ttl.endswith(" - " + pub) else ttl
        try:
            dt = datetime.strptime(pd[5:25], "%d %b %Y %H:%M:%S")
        except ValueError:
            continue
        if head.strip():
            out.append({"h": head, "b": pub, "u": link, "p": dt})
    return out


THIS_YEAR = TODAY.year


def old_head(h):
    ys = []
    for w in re.split(r"[ ,.:;()'\"\-/]", h):
        if len(w) == 4 and w.isdigit() and 1995 <= int(w) <= THIS_YEAR + 1:
            ys.append(int(w))
    return bool(ys) and max(ys) <= THIS_YEAR - 3


def has(h, words):
    h = h.lower()
    return any(w.lower() in h for w in words)


def wp(base, publisher, since):
    out, page = [], 1
    while page <= 40:
        q = urllib.parse.urlencode({"search": "oando", "search_columns": "post_title", "per_page": "100", "page": str(page),
                                    "orderby": "date", "order": "desc", "_fields": "date,link,title"})
        body = get(base + "/wp-json/wp/v2/posts?" + q, tries=2)
        if not body:
            break
        try:
            rows = json.loads(body)
        except ValueError:
            break
        if not rows:
            break
        stop = False
        for r in rows:
            try:
                dt = datetime.fromisoformat(r["date"])
            except Exception:
                continue
            if dt.date() < since:
                stop = True
                continue
            h = html.unescape(r["title"]["rendered"]).strip()
            if h:
                out.append({"tag": "Oando", "h": h, "b": publisher, "u": r["link"], "p": dt, "so": 1 if publisher == "Nairametrics" else 2})
        if stop:
            break
        page += 1
    return out


def clean_words(h):
    s = h
    for ch in ",.:'\"()-;":
        s = s.replace(ch, " ")
    return " " + s.lower() + " "


STOP = set("provides updates update announces nigeria nigerian nigeria's million billion trillion company limited energy shares shareholders oando oando's report reports market markets latest global africa african states despite amidst through between against another official officials revenue revenues profit profits results dividend exchange prices record increase increases growth trading investors investor stocks higher rises posts declares earnings annual general meeting".split())
# words that mark a recurring period (a quarter, a year, a month): a headline with one is a new report, not a repeat.
# Ordinals such as "47th" are not periods: they name one meeting, so a repeat of one is checked like any other headline.
PERIOD = [" 19", " 20", " h1 ", " h2 ", " q1 ", " q2 ", " q3 ", " q4 ", " fy ", " 9m ", " half ", "quarter", " january", " february", " march", " april", " may ", " june", " july", " august", " september", " october", " november", " december"]
# a numbered meeting, such as "47th Annual General Meeting" or "47th AGM"
MEET = re.compile(r"\b(\d{1,3})(?:st|nd|rd|th)\s+(?:annual general meeting|agm|extraordinary general meeting|egm)\b", re.I)
MKT = ["share", "stock", "ngx", "nse", "equit", "investor", "listing", "rights issue", "capital", "market"]


def rank_of(tag, h):
    if tag != "Oando":
        return 3
    return 1 if any(k in h.lower() for k in MKT) else 2


def months(first):
    m = first
    while m <= TODAY:
        n = (m.replace(day=28) + timedelta(days=4)).replace(day=1)
        yield m, n
        m = n


def archive(kind):
    first = D0.replace(day=1)
    rows, seen_u, seen_h = [], set(), set()
    for a, b in months(first):
        if kind == "FXA":
            q, loc = "naira dollar exchange rate after:%s before:%s" % (a, b), ("en-NG", "NG", "NG:en")
        else:
            q, loc = "brent crude oil price after:%s before:%s" % (a, b), ("en-US", "US", "US:en")
        for r in rss(q, *loc):
            if r["p"].date() < D0 or old_head(r["h"]):
                continue
            h = r["h"]
            if kind == "FXA":
                sc = (3 if has(h, ["naira", "N/$"]) else 0) + (2 if has(h, ["dollar", "$", "forex", "FX", "exchange rate"]) else 0) \
                    + (2 if has(h, ["depreciat", "appreciat", "gain", "slump", "slide", "plunge", "fall", "rise", "firm", "weaken", "strengthen", "record", "closes", "ends"]) else 0) \
                    + (2 if has(h, ["CBN", "NFEM", "reserves", "MPC", "interest rate", "inflation", "Cardoso", "FMDQ", "official", "parallel", "black market"]) else 0) \
                    + (2 if r["b"] and has(r["b"], ["Reuters", "Bloomberg", "Nairametrics", "BusinessDay", "Punch", "Premium Times", "The Cable", "TheCable", "Vanguard", "ThisDay", "Channels", "Guardian", "Arise", "Legit", "Financial Times"]) else 0) \
                    - (4 if has(h, ["today’s", "today's", "rate today", "black market rate today", "aboki", "bitcoin", "crypto", "pound", "euro ", "cedi", "rand"]) else 0)
            else:
                sc = (3 if "brent" in h.lower() else 0) + (2 if "$" in h else 0) \
                    + (2 if has(h, ["surge", "slump", "slide", "plunge", "jump", "crash", "tumble", "soar", "spike", "record", "highest", "lowest", "rally", "drop", "fall", "rise", "climb", "gain", "settle"]) else 0) \
                    + (2 if has(h, ["opec", "iran", "hormuz", "russia", "ukraine", "sanction", "tariff", "war", "saudi", "houthi", "israel", "gaza", "strike", "supply", "demand", "inventor", "stockpile", "recession", "china", "goldman", "forecast", "outlook", "trump", "fed "]) else 0) \
                    + (2 if r["b"] and has(r["b"], ["Reuters", "AP News", "Bloomberg", "CNBC", "WSJ", "Financial Times", "BBC", "Barron's", "The Guardian", "Al Jazeera", "OilPrice.com", "S&P Global", "The Economist", "Axios"]) else 0) \
                    - (4 if has(h, ["current price of oil", "average price of gas", "gas price", "gasoline price", "track the average", "price today", "stock market today", "etf", "palm oil"]) else 0)
            rows.append({"tag": kind, "h": h, "b": r["b"], "u": r["u"], "p": r["p"], "d": r["p"].date(), "s": sc})
    rows.sort(key=lambda x: x["p"], reverse=True)
    out = []
    for r in rows:
        if r["u"] in seen_u or r["h"] in seen_h:
            continue
        seen_u.add(r["u"]); seen_h.add(r["h"]); out.append(r)
    return out


def oando_site(since):
    """Press releases and media releases from Oando's own website (oandoplc.com, a Webflow site)."""
    out = []
    for path, kind in (("/media/press-releases", "press-release"), ("/media/mediareleases", "media-releases")):
        url, n = "https://oandoplc.com" + path, 0
        while url and n < 15:
            n += 1
            body = get(url, tries=2)
            if not body:
                break
            s = body.decode("utf-8", "replace")
            older = False
            for m in re.finditer(r'href="(/' + kind + r'/[^"]+)".*?article-date"><div[^>]*>([^<]+)</div>.*?article-title[^>]*>([^<]+)<', s, re.S):
                try:
                    dt = datetime.strptime(m.group(2).strip(), "%B %d, %Y").replace(hour=12)
                except ValueError:
                    continue
                if dt.date() < since:
                    older = True
                    continue
                h = html.unescape(m.group(3)).strip()
                if h:
                    out.append({"tag": "Oando", "h": h, "b": "Oando PLC", "u": "https://oandoplc.com" + m.group(1), "p": dt, "so": 0})
            nxt = re.search(r'href="(\?[0-9a-f]+_page=\d+)"[^>]*>\s*(?:<[^>]+>\s*)*Next', s) or None
            pg = re.findall(r'href="\?([0-9a-f]+)_page=(\d+)"', s)
            cur = int(re.search(r"_page=(\d+)", url).group(1)) if "_page=" in url else 1
            later = sorted({int(b) for a, b in pg if int(b) > cur})
            url = ("https://oandoplc.com" + path + "?" + pg[0][0] + "_page=" + str(later[0])) if later and not older else None
    print("oandoplc.com items:", len(out), file=sys.stderr)
    return out


def main():
    # Google News live feed (Oando News)
    g = []
    for q, tag, loc in (("Oando", "Oando", ("en-NG", "NG", "NG:en")), ("Oando PLC", "Oando", ("en-NG", "NG", "NG:en")), ("Oando shares", "Oando", ("en-NG", "NG", "NG:en")), ("Brent crude oil price", "Crude", ("en-NG", "NG", "NG:en")), ("naira exchange rate CBN", "FX", ("en-NG", "NG", "NG:en"))):
        for r in rss(q, *loc):
            if not old_head(r["h"]):
                g.append(dict(r, tag=tag, so=3))
    g.sort(key=lambda x: x["p"], reverse=True)
    seen, gd = set(), []
    for r in g:
        if r["h"] in seen:
            continue
        seen.add(r["h"]); gd.append(r)
    since = TODAY - timedelta(days=430)
    nb = oando_site(since) + wp("https://nairametrics.com", "Nairametrics", since) + wp("https://businessday.ng", "BusinessDay", since)
    allr = nb + gd
    for r in allr:
        r["d"] = r["p"].date()
        r["key"] = r["h"].strip().lower()[:70]
        r["hc"] = clean_words(r["h"])
    minso = {}
    for r in allr:
        minso[r["key"]] = min(minso.get(r["key"], 9), r["so"])
    D = [r for r in allr if r["so"] == minso[r["key"]]]
    keep = []
    # Google News sometimes gives an old article a fresh date. Its Oando items are dropped when they repeat older news:
    # a numbered meeting already reported a week before, or a headline whose main words match two items 5 or more days older.
    for r in D:
        stale = False
        m = MEET.search(r["h"]) if r["so"] == 3 and r["tag"] == "Oando" else None
        if m:
            for o in D:
                m2 = MEET.search(o["h"])
                if m2 and m2.group(1) == m.group(1) and o["d"] <= r["d"] - timedelta(days=7):
                    stale = True
                    break
        if not stale and r["so"] == 3 and r["tag"] == "Oando" and not any(m in r["hc"] for m in PERIOD):
            toks = [w for w in r["hc"].split() if len(w) >= 6 and w not in STOP]
            nt = len(toks)
            if nt:
                echoes = 0
                for o in D:
                    if r["d"] - timedelta(days=400) <= o["d"] <= r["d"] - timedelta(days=5):
                        hits = sum(1 for w in toks if " " + w in o["hc"])
                        if hits >= 2 and hits / nt >= 0.6:
                            echoes += 1
                            if echoes >= 2:
                                break
                stale = echoes >= 2
        if not stale and r["d"] >= D0:
            r["s"] = 1000 - rank_of(r["tag"], r["h"]) + (5 if r["so"] == 0 else 0)  # Oando's own releases always make the day's list
            keep.append(r)
    pool = keep + archive("FXA") + archive("BRA")
    groups = {}
    for r in pool:
        groups.setdefault((r["tag"], r["d"]), []).append(r)
    rows = []
    for (tag, d), lst in groups.items():
        lst.sort(key=lambda x: (-x["s"], -x["p"].timestamp(), x["u"]))
        for r in lst[:3]:
            rows.append((d, r))
    rows.sort(key=lambda x: x[0])

    def num(v):
        v = round(v, 2)
        return str(int(v)) if v == int(v) else repr(v)
    lines = [F.join([r["tag"], d.isoformat(), r["p"].strftime("%Y-%m-%d %H:%M"), num(r["s"]), r["h"], r["b"] or "", good_link(r["u"], r["h"])]) for d, r in rows]
    text = R.join(lines)
    if not lines:
        sys.exit("no news rows built; leaving the old file")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    print("wrote", OUT, len(text), "chars,", len(lines), "rows")


main()
