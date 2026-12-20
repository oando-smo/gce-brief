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


GOOGLE = [0, 0]   # Google News searches tried, and how many got no answer


def rss(q, hl, gl, ceid):
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": hl, "gl": gl, "ceid": ceid})
    body = get(url, tries=2)
    GOOGLE[0] += 1
    out = []
    if not body:
        GOOGLE[1] += 1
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
        se = it.find("source")
        su = (se.get("url") or "") if se is not None else ""
        head = ttl[: len(ttl) - len(pub) - 3] if pub and ttl.endswith(" - " + pub) else ttl
        try:
            dt = datetime.strptime(pd[5:25], "%d %b %Y %H:%M:%S")
        except ValueError:
            continue
        if head.strip():
            out.append({"h": head, "b": pub, "u": link, "p": dt, "su": su})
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
# Headlines Google News has given a fresh date although the article is years old. One per line in
# data/site/news_block.txt; matched on the first 70 letters, ignoring case and curly quotes.
def norm_key(h):
    return re.sub(r"\s+", " ", h.replace("\u2019", "'").replace("\u2018", "'").strip().lower())[:70]


BLOCK_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "site", "news_block.txt")
try:
    _bl = [l.strip() for l in open(BLOCK_FILE, encoding="utf-8") if l.strip() and not l.startswith("#")]
except OSError:
    _bl = []
BLOCK = {norm_key(l) for l in _bl if not l.lower().startswith("source:")}
# Publishers that Google News has shown old articles from. Their Google items are kept only when the headline itself
# shows it is current: this year or last year, a half or quarter, or an amount also named by another recent story.
WATCH = {l.split(":", 1)[1].strip().lower() for l in _bl if l.lower().startswith("source:")}


def current_head(h, others):
    hl = " " + h.lower() + " "
    if re.search(r"\b(%d|%d)\b" % (THIS_YEAR, THIS_YEAR - 1), hl) or any(m in hl for m in PERIOD[2:10]):
        return True
    amts = re.findall(r"(?:n|₦|\$)\s?(\d[\d,.]*\s?(?:bn|billion|trn|trillion|m|million)?)", hl)
    amts = [a.replace(" ", "").replace(",", "") for a in amts if len(a.replace(",", "")) >= 3]
    if any(a in o for a in amts for o in others):
        return True
    # a number in the headline (a meeting's 47th, a 203.8, a 1.65bn) that another recent story also gives
    nums = [n.replace(",", "") for n in re.findall(r"\d[\d,.]*\d(?:st|nd|rd|th)?|\d{2,}(?:st|nd|rd|th)", hl)]
    return any(n in o for n in nums for o in others)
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
            rows.append({"tag": kind, "h": h, "b": r["b"], "u": r["u"], "p": r["p"], "d": r["p"].date(), "s": sc, "su": r.get("su", "")})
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


# Google News links send every click through Google, which shows its "We're sorry, automated queries" page to busy
# office networks. Each Google item is looked up once on its publisher's own site (the public WordPress search most
# Nigerian news sites offer) and linked there directly. Results are kept in data/site/news_links.json so a story is
# looked up only once. A story that cannot be matched opens a DuckDuckGo search on the publisher's site instead.
LINKS = os.path.join("data", "site", "news_links.json")


def words(h):
    return [w for w in re.sub(r"[^a-z0-9₦$% ]+", " ", html.unescape(h).lower().replace("’", "'")).split() if len(w) > 2]


def same_story(a, b):
    wa, wb = set(words(a)), set(words(b))
    return bool(wa) and len(wa & wb) / max(1, len(wa)) >= 0.7


def wp_find(site, h, cache):
    dom = urllib.parse.urlparse(site).netloc
    bad = cache.setdefault("_nowp", {})
    if not dom or bad.get(dom, 0) > time.time() - 7 * 86400:
        return ""
    q = " ".join(words(h)[:7])
    url = "%s://%s/wp-json/wp/v2/posts?%s" % (urllib.parse.urlparse(site).scheme or "https", dom, urllib.parse.urlencode({"search": q, "per_page": "10", "_fields": "link,title,date"}))
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=12) as r:
            rows = json.loads(r.read())
    except Exception:
        bad[dom] = time.time()
        return ""
    if not isinstance(rows, list):
        bad[dom] = time.time()
        return ""
    for r in rows:
        try:
            if same_story(h, r["title"]["rendered"]) and str(r["link"]).startswith("http"):
                cache.setdefault("_wpdate", {})[r["link"]] = str(r.get("date") or "")[:10]
                return r["link"]
        except Exception:
            continue
    return ""


def ddg(h, site):
    dom = urllib.parse.urlparse(site or "").netloc
    q = h + (" site:" + dom if dom else "")
    return "https://duckduckgo.com/?" + urllib.parse.urlencode({"q": "\\" + q})


def direct_links(rows, budget=80):
    try:
        cache = json.load(open(LINKS, encoding="utf-8"))
    except Exception:
        cache = {}
    found = tried = 0
    for d, r in sorted(rows, key=lambda x: x[0], reverse=True):   # newest first, so new stories are looked up first
        u = r.get("u") or ""
        if not u.startswith("https://news.google.com/"):
            continue
        if u in cache:
            r["direct"] = cache[u]
            continue
        if tried >= budget:
            continue
        tried += 1
        hit = wp_find(r.get("su") or "", r["h"], cache) if r.get("su") else ""
        cache[u] = hit
        r["direct"] = hit
        found += bool(hit)
    live = {r.get("u") for _, r in rows}
    # a story the publisher's own site dates more than 30 days before Google's date is an old article given a new date
    wpd = cache.get("_wpdate", {})
    old = 0
    for d, r in rows:
        pd = wpd.get(r.get("direct") or "", "")
        if re.match(r"\d{4}-\d{2}-\d{2}$", pd) and date.fromisoformat(pd) < d - timedelta(days=30):
            r["old"] = 1
            old += 1
            print("old article given a new date:", r["h"][:80], pd, file=sys.stderr)
    rows[:] = [x for x in rows if not x[1].get("old")]
    keepd = {r.get("direct") for _, r in rows}
    cache["_wpdate"] = {k: v for k, v in wpd.items() if k in keepd}
    cache = {k: v for k, v in cache.items() if k in ("_nowp", "_wpdate") or k in live}
    with open(LINKS, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))
    print("news links: looked up %d, matched %d, cached %d, old %d" % (tried, found, len(cache) - 2, old), file=sys.stderr)


def link_for(r):
    u = r.get("u") or ""
    if u.startswith("https://news.google.com/"):
        return r.get("direct") or ddg(r["h"], r.get("su"))
    return good_link(u, r["h"])


def keep_on_outage(lines):
    """A refresh where a news source did not answer (Google News refusing the runner for a while, a site down) must not
    empty the site's news. For each kind of news (Oando, FX, Crude and the two archives), if this run found less than
    half of the rows the last good file had, the last file's rows of that kind are kept, with any new rows added."""
    try:
        old = [l for l in open(OUT, encoding="utf-8").read().split(R) if l.strip()]
    except OSError:
        return lines
    def by_tag(ls):
        g = {}
        for l in ls:
            g.setdefault(l.split(F, 1)[0], []).append(l)
        return g
    og, ng = by_tag(old), by_tag(lines)
    out = []
    for tag in sorted(set(og) | set(ng)):
        o, n = og.get(tag, []), ng.get(tag, [])
        if len(o) >= 10 and len(n) < 0.5 * len(o):
            heads = {l.split(F)[4] for l in n}
            merged = n + [l for l in o if l.split(F)[4] not in heads]
            print("news outage for %s: this run found %d rows, last file had %d; kept the last rows" % (tag, len(n), len(o)), file=sys.stderr)
            out += merged
        else:
            out += n
    out.sort(key=lambda l: (l.split(F)[1], l.split(F)[2]))
    return out


def main():
    # Google News live feed (Oando News)
    g = []
    for q, tag, loc in (("Oando", "Oando", ("en-NG", "NG", "NG:en")), ("Oando PLC", "Oando", ("en-NG", "NG", "NG:en")), ("Oando shares", "Oando", ("en-NG", "NG", "NG:en")), ("Brent crude oil price", "Crude", ("en-NG", "NG", "NG:en")), ("naira exchange rate CBN", "FX", ("en-NG", "NG", "NG:en"))):
        for r in rss(q, *loc):
            if not old_head(r["h"]) and norm_key(r["h"]) not in BLOCK:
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
        if not stale and r["so"] == 3 and r["tag"] == "Oando" and (r.get("b") or "").strip().lower() in WATCH:
            others = [o["h"].lower().replace(" ", "").replace(",", "") for o in D
                      if o is not r and (o.get("b") or "").strip().lower() not in WATCH and r["d"] - timedelta(days=60) <= o["d"] <= r["d"]]
            stale = not current_head(r["h"], others)
            if stale:
                print("watched publisher, headline not shown to be current:", r["b"], "|", r["h"][:80], file=sys.stderr)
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

    direct_links(rows)

    def num(v):
        v = round(v, 2)
        return str(int(v)) if v == int(v) else repr(v)
    lines = [F.join([r["tag"], d.isoformat(), r["p"].strftime("%Y-%m-%d %H:%M"), num(r["s"]), r["h"], r["b"] or "", link_for(r)]) for d, r in rows]
    lines = keep_on_outage(lines)
    text = R.join(lines)
    if not lines:
        sys.exit("no news rows built; leaving the old file")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    print("wrote", OUT, len(text), "chars,", len(lines), "rows")
    # Google News sometimes stops answering one GitHub machine for hours. Exit code 3 tells the live data loop to hand
    # over to a fresh copy of itself, which runs on another machine.
    if GOOGLE[0] >= 5 and GOOGLE[1] >= 0.8 * GOOGLE[0]:
        print("Google News did not answer %d of %d searches" % (GOOGLE[1], GOOGLE[0]), file=sys.stderr)
        sys.exit(3)


main()
