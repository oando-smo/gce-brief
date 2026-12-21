"""Build data/site/news.txt, the News string (GM Data News) for the site, the same way the Power BI model builds it.

Sources: Google News searches (Oando, Brent crude, naira FX), the Nairametrics and BusinessDay WordPress search
(headlines naming Oando), and monthly Google News archive searches for FX and Brent since the cut date.
Fields are joined with U+00A6, rows with U+00B6. Network errors on one source leave that source empty.
"""
import concurrent.futures, email.utils, hashlib, html, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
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
# Publishers that Google News has shown old articles from ("source:" lines). Their Google headlines are shown only
# after their article has been read and its own date confirmed (see read_check). Publishers caught re-dating by the
# reading step are added to this list by themselves (news_links.json, _watch).
WATCH = {l.split(":", 1)[1].strip().lower() for l in _bl if l.lower().startswith("source:")}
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


def load_links():
    try:
        c = json.load(open(LINKS, encoding="utf-8"))
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


def direct_links(rows, cache, budget=80):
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
    print("news links: looked up %d, matched %d, old %d" % (tried, found, old), file=sys.stderr)


SPECIAL = ("_nowp", "_nofeed", "_wpdate", "_read", "_seen", "_watch")


def save_links(cache, rows, pool):
    """Write news_links.json: the direct links of the rows shown, and the reading step's records."""
    now = time.time()
    keys = {hkey(r["h"], r.get("b")) for r in pool}
    cache["_read"] = {k: v for k, v in cache.get("_read", {}).items() if k in keys or v[4] > now - 45 * 86400}
    old = (TODAY - timedelta(days=200)).strftime("%y%m%d")
    cache["_seen"] = {k: v for k, v in cache.get("_seen", {}).items() if v[:6] >= old}
    yr = (TODAY - timedelta(days=365)).isoformat()
    cache["_watch"] = {k: v for k, v in cache.get("_watch", {}).items() if v >= yr}
    for s in ("_nowp", "_nofeed"):
        cache[s] = {k: v for k, v in cache.get(s, {}).items() if v > now - 7 * 86400}
    live = {r.get("u") for _, r in rows}
    out = {k: v for k, v in cache.items() if k in SPECIAL or k in live}
    with open(LINKS, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))


def link_for(r):
    u = r.get("u") or ""
    if u.startswith("https://news.google.com/"):
        return r.get("direct") or ddg(r["h"], r.get("su"))
    return good_link(u, r["h"])


# ---------------------------------------------------------------------------------------------------------------------
# Reading each article before its headline is shown
# ---------------------------------------------------------------------------------------------------------------------
# Google News sometimes gives an old article a new date: the publisher lists it at a second address or updates it, and
# Google shows the newer date (Proshare's 8 Dec 2026 rights issue article came back dated 20 Dec 2026). So a Google
# headline dated in the last READ_DAYS days is shown only after its article has been read:
#   1. The article is found on the publisher's own site: its WordPress search (which gives the publisher's own date),
#      its search feed, or Bing News, which links straight to the article.
#   2. The article page is opened and the publication date printed on it is read: the page's structured data, its
#      published time tags, the date printed beside the headline, or a date in the article's address.
#   3. A headline whose article is more than a day older than Google's date is moved to the article's own date, and a
#      publisher caught doing this by 3 days or more is watched from then on. An article older than the site's history
#      (D0) is dropped.
#   4. A headline that has not been read yet is held back until it is; the next hourly run tries again.
#   5. An article that cannot be read (the publisher refuses automated reading, or the page carries no date) is shown
#      only when its publisher is not watched and, for Oando headlines, Google's own records hold no earlier copy of
#      the same headline. A watched publisher's headline is shown only once its article has been read.
# Results are kept in data/site/news_links.json (_read: one entry per headline and publisher, [result, date, how,
# tries, time]; _seen: the first date each Oando headline was seen; _watch: publishers caught re-dating), so each
# article is read only once. Environment settings for a one off backfill: NEWS_READ_DAYS, NEWS_READ_DAYS_OANDO,
# NEWS_READ_SECONDS and NEWS_GCHECK_MAX.
READ_DAYS = int(os.environ.get("NEWS_READ_DAYS", "14"))
READ_DAYS_OANDO = int(os.environ.get("NEWS_READ_DAYS_OANDO", "45"))
READ_SECONDS = float(os.environ.get("NEWS_READ_SECONDS", "110"))
GCHECK_MAX = int(os.environ.get("NEWS_GCHECK_MAX", "8"))
TRIES = 2   # runs that try a headline whose article was not found or did not answer, before it counts as unreadable
ADDRESS = {"proshare.co": "https://proshare.co/articles/{slug}"}
HDRS = dict(UA, **{"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Accept-Language": "en"})


def hkey(h, b=""):
    return hashlib.sha1((norm_key(h) + "|" + (b or "").strip().lower()).encode("utf-8")).hexdigest()[:12]


def pub(r):
    return (r.get("b") or "").strip().lower()


def is_google(r):
    return (r.get("u") or "").startswith("https://news.google.com/")


def title_match(a, b, need=0.9):
    """True when headline a and title b name the same article (b may also carry the site's name). The headline's
    first word must be there too, so "Oando Plc Q1 2026 Unaudited Financial Statement" never matches another
    company's statement with the same wording."""
    la = words(a)
    wa, wb = set(la), set(words(b))
    if not wa or not wb or la[0] not in wb:
        return False
    c = len(wa & wb)
    return c >= need * len(wa) and c >= 0.6 * len(wb)


def fetch(url, timeout=15, limit=2500000):
    """One plain request. Returns (status, final address, body); status 0 means no answer."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=HDRS), timeout=timeout) as r:
            return r.status, r.geturl(), r.read(limit)
    except urllib.error.HTTPError as e:
        return e.code, url, b""
    except Exception:
        return 0, url, b""


def iso_dt(s):
    """A date, or date and time, written in a page's data, as UTC without a zone (noon when no time is given)."""
    m = re.match(r"\s*(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::\d{2})?(?:\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?)?", s or "")
    if not m:
        return None
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if not m.group(4):
            return datetime(y, mo, d, 12, 0)
        tz = m.group(6)
        off = timedelta(hours=1) if not tz else timedelta(0) if tz == "Z" else \
            (1 if tz[0] == "+" else -1) * timedelta(hours=int(tz[1:3]), minutes=int(tz[-2:]))
        return datetime(y, mo, d, int(m.group(4)), int(m.group(5))) - off
    except ValueError:
        return None


MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
VIS = [re.compile(r"\b" + MON + r" (\d{1,2})(?:st|nd|rd|th)? (20\d{2})\b"),        # dec 07 2026, december 7th 2026
       re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)? (?:of )?" + MON + r" (20\d{2})\b"),   # 7 december 2026
       re.compile(r"\b(20\d{2}) (\d{2}) (\d{2})\b")]                                    # 2026 12 07, from 2026-12-07


def flat(s):
    """Lower case words only, the same way on a page and in a headline, so a headline can be found on its page."""
    return " ".join(re.sub(r"[^a-z0-9₦$% ]+", " ", html.unescape(s).lower().replace("’", "'")).split())


def page_text(s):
    s = re.sub(r"(?is)<head\b.*?</head>", " ", s)
    s = re.sub(r"(?is)<(script|style|noscript|svg|template)\b.*?</\1>", " ", s)
    return flat(re.sub(r"(?s)<[^>]+>", " ", s))


def date_in(z, last=False):
    hits = []
    for k, rx in enumerate(VIS):
        for m in rx.finditer(z):
            g = m.groups()
            try:
                d = date(int(g[2]), MONTHS[g[0][:3]], int(g[1])) if k == 0 else \
                    date(int(g[2]), MONTHS[g[1][:3]], int(g[0])) if k == 1 else date(int(g[0]), int(g[1]), int(g[2]))
            except (ValueError, KeyError):
                continue
            if date(2000, 1, 1) <= d <= TODAY + timedelta(days=1):
                hits.append((m.start(), d))
    hits.sort()
    return (hits[-1] if last else hits[0])[1] if hits else None


def printed_date(text, h):
    """The date printed beside the headline on its page: just after it (where the byline is), else just before it."""
    nh = flat(h)
    toks = nh.split()
    if len(toks) < 3:
        return None
    probe = " ".join(toks[:6])
    i = text.find(probe)
    while i >= 0:
        d = date_in(text[i + len(nh): i + len(nh) + 240]) or date_in(text[max(0, i - 160): i], last=True)
        if d:
            return d
        i = text.find(probe, i + 1)
    return None


LD = re.compile(r"(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>")
META = re.compile(r"(?is)<meta\b[^>]*>")
PUBKEYS = {"article:published_time", "og:article:published_time", "og:published_time", "published_time", "pubdate",
           "publishdate", "publish-date", "publish_date", "datepublished", "dc.date.issued", "dcterms.created",
           "dc.date", "sailthru.date", "parsely-pub-date", "article.published", "original-publish-date"}


def attr(tag, name):
    m = re.search(r"\b" + name + r"\s*=\s*([\"'])(.*?)\1", tag, re.I | re.S)
    return m.group(2) if m else ""


def page_title(s):
    for tag in META.findall(s[:400000]):
        if (attr(tag, "property") or attr(tag, "name")).lower() in ("og:title", "twitter:title"):
            t = html.unescape(attr(tag, "content")).strip()
            if t:
                return t
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", s)
    return html.unescape(m.group(1)).strip() if m else ""


def page_date(s, h, url):
    """The article's publication date as its page gives it, read the way a reader would."""
    for blk in LD.findall(s):
        for v in re.findall(r'"datePublished"\s*:\s*"([^"]+)"', blk):
            d = iso_dt(v)
            if d:
                return d, "page data"
    for tag in META.findall(s[:600000]):
        k = (attr(tag, "property") or attr(tag, "name") or attr(tag, "itemprop")).lower()
        if k in PUBKEYS:
            d = iso_dt(attr(tag, "content"))
            if d:
                return d, "page tags"
    m = re.search(r"(?is)<time\b[^>]*(?:itemprop\s*=\s*[\"']datePublished|\bpubdate\b|class\s*=\s*[\"'][^\"']*(?:publish|entry-date|post-date))[^>]*>", s)
    if m:
        d = iso_dt(attr(m.group(0), "datetime"))
        if d:
            return d, "page tags"
    d = printed_date(page_text(s), h)
    if d:
        return datetime(d.year, d.month, d.day, 12, 0), "printed date"
    m = re.search(r"/(20\d{2})/(\d{2})/(\d{2})/", url)
    if m:
        return iso_dt("%s-%s-%s" % m.groups()), "address"
    return None, ""


def pick(cands, gd):
    """From the articles found with the headline's title [(date, address, how)], the one dated nearest Google's date gd,
    as (date, address, how, sure). sure is False when the title recurs (several articles carry it, or the address has a
    repeat number such as "-34", as daily market reports do) and none of them is within a day of Google's date: then
    the right article cannot be told apart, and its date proves nothing."""
    cands = [c for c in cands if c[0]]
    if not cands:
        return None
    best = min(cands, key=lambda c: (abs((c[0].date() - gd).days), c[0]))
    near = abs((best[0].date() - gd).days) <= 1
    paths = {urllib.parse.urlparse(c[1]).netloc + urllib.parse.urlparse(c[1]).path.rstrip("/") for c in cands}
    recurring = len(paths) > 1 or re.search(r"-\d{1,3}/?$", urllib.parse.urlparse(best[1]).path or "")
    return best[0], best[1], best[2], bool(near or not recurring)


def read_article(r, nowp, nofeed, t_end):
    """Find r's article on its publisher's site and read its date. Returns (result, date, how, address, notes), result
    being ok, recurring, blocked, nodate, nomatch, nourl, error or late (out of time, try again next run)."""
    h, su, gd = r["h"], r.get("su") or "", r["d"]
    p = urllib.parse.urlparse(su)
    dom = p.netloc.lower()
    base = (p.scheme or "https") + "://" + dom
    bare = dom[4:] if dom.startswith("www.") else dom
    q = " ".join(words(h)[:8])
    notes, urls, found = {}, [], []

    def done(c):
        d, u, how, sure = c
        return ("ok" if sure else "recurring"), d, how, u, notes

    if time.time() > t_end:
        return "late", None, "", "", notes
    if dom and dom not in nowp:   # 1. the publisher's WordPress search, which gives its own dates
        st, _, b = fetch(base + "/wp-json/wp/v2/posts?" + urllib.parse.urlencode({"search": q, "per_page": "20", "_fields": "link,title,date"}), 12)
        try:
            got = json.loads(b) if st == 200 else None
        except ValueError:
            got = None
        if isinstance(got, list):
            for x in got:
                try:
                    if title_match(h, html.unescape(x["title"]["rendered"])) and str(x["link"]).startswith("http"):
                        found.append((iso_dt(x.get("date") or ""), x["link"], "publisher search"))
                except (KeyError, TypeError):
                    continue
        elif st:
            notes["nowp"] = dom
    if dom and dom not in nofeed and not found and time.time() < t_end:   # 2. its search feed
        st, _, b = fetch(base + "/?" + urllib.parse.urlencode({"s": q, "feed": "rss2"}), 12)
        if st == 200 and b.lstrip()[:5] in (b"<?xml", b"<rss "):
            try:
                items = list(ET.fromstring(b).iter("item"))
            except ET.ParseError:
                items = []
            for it in items:
                t, l, pd = it.findtext("title") or "", (it.findtext("link") or "").strip(), it.findtext("pubDate") or ""
                if title_match(h, html.unescape(t)) and l.startswith("http"):
                    try:
                        d = email.utils.parsedate_to_datetime(pd).astimezone(timezone.utc).replace(tzinfo=None)
                    except (TypeError, ValueError):
                        d = None
                    found.append((d, l, "publisher feed"))
        elif st:
            notes["nofeed"] = dom
    c = pick(found, gd)
    if c:
        return done(c)
    urls = [u for d, u, how in found]
    if not urls and time.time() < t_end:   # 3. Bing News, which links straight to the article
        for qq in ['"%s"' % h] + (["%s site:%s" % (q, bare)] if bare else []):
            st, _, b = fetch("https://www.bing.com/news/search?" + urllib.parse.urlencode({"q": qq, "format": "rss"}), 15)
            if st != 200:
                continue
            try:
                items = list(ET.fromstring(b).iter("item"))
            except ET.ParseError:
                continue
            for it in items:
                real = urllib.parse.parse_qs(urllib.parse.urlparse(it.findtext("link") or "").query).get("url", [""])[0]
                host = urllib.parse.urlparse(real).netloc.lower()
                if real and bare and (host == bare or host.endswith("." + bare)) and real not in urls \
                        and title_match(h, html.unescape(it.findtext("title") or "")):
                    urls.append(real)
            if urls:
                break
    if not urls and bare in ADDRESS:   # 4. publishers whose article address is made from the headline
        urls.append(ADDRESS[bare].format(slug=re.sub(r"-+", "-", re.sub(r"[^a-z0-9. -]+", "", html.unescape(h).lower()).strip().replace(" ", "-"))))
    if not urls:
        return ("late" if time.time() > t_end else "nourl"), None, "", "", notes
    res, read = "error", []
    for u in urls[:3]:   # open the article and read its date
        if time.time() > t_end:
            break
        st, final, b = fetch(u, 15)
        s = b.decode("utf-8", "replace") if b else ""
        if st in (401, 403, 429, 451) or "<title>Just a moment" in s[:6000]:
            res = "blocked"
            continue
        if st != 200 or not s:
            continue
        t = page_title(s)
        if t and not title_match(h, t, 0.8):
            res = "nomatch" if res == "error" else res
            continue
        d, how = page_date(s, h, final)
        if d:
            read.append((d, final, how))
        else:
            res = "nodate"
    c = pick(read, gd)
    if c:
        return done(c)
    if time.time() > t_end and res == "error":
        return "late", None, "", "", notes
    return res, None, "", urls[0], notes


def google_copy(r):
    """The earliest date of an earlier copy of r's headline from the same publisher in Google's records, None when
    there is none, or False when Google did not answer."""
    fails, best = GOOGLE[1], None
    for q in ('"%s"' % r["h"], '"%s" before:%s' % (r["h"], (r["d"] - timedelta(days=1)).isoformat())):
        for x in rss(q, "en-NG", "NG", "NG:en"):
            if pub(x) == pub(r) and title_match(r["h"], x["h"]) and (best is None or x["p"] < best):
                best = x["p"]
        time.sleep(1)
    if GOOGLE[1] > fails:
        return False
    return best if best and best.date() < r["d"] - timedelta(days=1) else None


def first_seen(items, cache):
    """The first date each Oando headline was seen. A headline that comes back later with a newer date keeps it."""
    seen = cache.setdefault("_seen", {})
    for r in items:
        if r.get("tag") != "Oando":
            continue
        k, s = hkey(r["h"], r.get("b")), r["p"].strftime("%y%m%d%H%M")
        f = seen.get(k)
        if f is None or s < f:
            seen[k] = s
        elif datetime.strptime(f, "%y%m%d%H%M").date() < r["p"].date() - timedelta(days=1):
            print("first seen earlier:", r.get("b"), "|", r["h"][:80], r["p"].date(), "->", f[:6], file=sys.stderr)
            r["p"] = datetime.strptime(f, "%y%m%d%H%M")


def day_page(r):
    """True for a page that a publisher rewrites each day under one address, such as "Black Market Dollar to Naira
    Exchange Rate Today, Tuesday, December 15, 2026": the headline names Google's date, so the page's first
    publication date does not make it old."""
    hd = date_in(flat(r["h"]))
    return bool(hd) and abs((hd - r["d"]).days) <= 1


def select(pool):
    """Up to 3 headlines a day for each kind of news, the best scored first."""
    groups = {}
    for r in pool:
        groups.setdefault((r["tag"], r["d"]), []).append(r)
    rows = []
    for (tag, d), lst in groups.items():
        lst.sort(key=lambda x: (-x["s"], -x["p"].timestamp(), x["u"]))
        for r in lst[:3]:
            rows.append((d, r))
    rows.sort(key=lambda x: x[0])
    return rows


def read_check(pool, cache):
    """Read the articles behind the Google headlines that would be shown (see the notes above). Returns the rows to
    show and the headlines held back or moved, which keep_on_outage must not bring back from the last file."""
    rd = cache.setdefault("_read", {})
    learned = cache.setdefault("_watch", {})
    nowp_c, nofeed_c = cache.setdefault("_nowp", {}), cache.setdefault("_nofeed", {})
    nowp = {d for d, t in nowp_c.items() if t > time.time() - 7 * 86400}
    nofeed = {d for d, t in nofeed_c.items() if t > time.time() - 7 * 86400}
    t_end, now = time.time() + READ_SECONDS, int(time.time())
    tried, gtried, stats, gdone = set(), set(), {}, 0

    def key(r):
        return hkey(r["h"], r.get("b"))

    def window(r):
        return is_google(r) and r["d"] >= TODAY - timedelta(days=READ_DAYS_OANDO if r["tag"] == "Oando" else READ_DAYS)

    def decide(r, final):
        """r as it may be shown: unchanged, moved to its article's own date, or None to hold it back."""
        if not is_google(r):
            return r
        e = rd.get(key(r))
        if e and e[0] in ("ok", "na") and e[1] and not day_page(r):
            d = datetime.strptime(e[1], "%Y-%m-%d %H:%M")
            if d.date() < r["d"] - timedelta(days=1):
                return None if d.date() < D0 else dict(r, p=d, d=d.date(), moved=r["d"])
        if e and e[0] == "ok":
            return r
        if e and e[0] == "na":
            if pub(r) in WATCH or pub(r) in learned:
                return None
            if r["tag"] == "Oando" and e[2] != "google":
                return r if not final else None   # waits for the check of Google's records
            return r
        if not window(r):
            return r
        return r if not final else None   # not read yet

    for _ in range(10):
        rows = select([x for x in (decide(r, False) for r in pool) if x])
        todo, gtodo = [], []
        for d, r in rows:
            k = key(r)
            e = rd.get(k)
            if not is_google(r):
                continue
            if (e is None or e[0] == "try") and window(r) and k not in tried:
                todo.append(r)
            elif e and e[0] == "na" and r["tag"] == "Oando" and e[2] != "google" and k not in gtried \
                    and pub(r) not in WATCH and pub(r) not in learned:
                gtodo.append(r)
        if (not todo and not gtodo) or time.time() > t_end:
            break
        with concurrent.futures.ThreadPoolExecutor(6) as ex:
            futs = {}
            for r in todo:
                tried.add(key(r))
                futs[ex.submit(read_article, r, nowp, nofeed, t_end)] = r
            for f in concurrent.futures.as_completed(futs):
                r = futs[f]
                k = key(r)
                try:
                    res, d, how, url, notes = f.result()
                except Exception as ex_err:  # noqa
                    res, d, how, url, notes = "error", None, "", "", {}
                if notes.get("nowp"):
                    nowp_c[notes["nowp"]] = time.time()
                    nowp.add(notes["nowp"])
                if notes.get("nofeed"):
                    nofeed_c[notes["nofeed"]] = time.time()
                    nofeed.add(notes["nofeed"])
                if res == "late":
                    continue
                stats[res] = stats.get(res, 0) + 1
                n = (rd.get(k) or [None, "", "", 0, 0])[3] + 1
                if url and not cache.get(r["u"]):
                    cache[r["u"]] = url   # the article's own address, used as the headline's link
                if res == "ok":
                    rd[k] = ["ok", d.strftime("%Y-%m-%d %H:%M"), how, n, now]
                    if d.date() <= r["d"] - timedelta(days=3) and pub(r) and not day_page(r):
                        learned[pub(r)] = TODAY.isoformat()   # this publisher re-dates: its articles must be read
                elif res in ("blocked", "nodate", "recurring") or n >= TRIES:
                    rd[k] = ["na", "", res, n, now]
                else:
                    rd[k] = ["try", "", res, n, now]
        for r in gtodo:
            if gdone >= GCHECK_MAX or time.time() > t_end:
                break
            gdone += 1
            k = key(r)
            gtried.add(k)
            best = google_copy(r)
            if best is False:
                continue
            rd[k] = ["na", best.strftime("%Y-%m-%d %H:%M") if best else "", "google", rd[k][3], now]

    would = {id(r) for d, r in select([x for x in (decide(r, False) for r in pool) if x])}
    shown, drop, moved, held = [], set(), [], 0
    for r in pool:
        x = decide(r, True)
        if x is None:
            drop.add(r["h"])
            held += id(r) in would
        else:
            if x is not r:
                moved.append((r, x))
                drop.add(r["h"])
            shown.append(x)
    rows = select(shown)
    print("read check: %s; %d moved to the article's own date, %d held back, %d checked in Google's records" % (
        ", ".join("%s %d" % kv for kv in sorted(stats.items())) or "nothing new to read", len(moved), held, gdone), file=sys.stderr)
    for r, x in sorted(moved, key=lambda m: m[0]["d"], reverse=True)[:40]:
        print("  moved:", r.get("b"), "|", r["h"][:80], "|", r["d"], "->", x["d"], file=sys.stderr)
    return rows, drop


def keep_on_outage(lines, drop=()):
    """A refresh where a news source did not answer (Google News refusing the runner for a while, a site down) must not
    empty the site's news. For each kind of news (Oando, FX, Crude and the two archives), if this run found less than
    half of the rows the last good file had, the last file's rows of that kind are kept, with any new rows added.
    Headlines the reading step held back or moved (drop) are never brought back from the last file."""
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
            merged = n + [l for l in o if l.split(F)[4] not in heads and l.split(F)[4] not in drop]
            print("news outage for %s: this run found %d rows, last file had %d; kept the last rows" % (tag, len(n), len(o)), file=sys.stderr)
            out += merged
        else:
            out += n
    out.sort(key=lambda l: (l.split(F)[1], l.split(F)[2]))
    return out


def main():
    cache = load_links()
    # Google News live feed (Oando News)
    g = []
    for q, tag, loc in (("Oando", "Oando", ("en-NG", "NG", "NG:en")), ("Oando PLC", "Oando", ("en-NG", "NG", "NG:en")), ("Oando shares", "Oando", ("en-NG", "NG", "NG:en")), ("Brent crude oil price", "Crude", ("en-NG", "NG", "NG:en")), ("naira exchange rate CBN", "FX", ("en-NG", "NG", "NG:en"))):
        for r in rss(q, *loc):
            if not old_head(r["h"]) and norm_key(r["h"]) not in BLOCK:
                g.append(dict(r, tag=tag, so=3))
    # The same headline can come back from two searches with two dates, when Google lists the article at two addresses
    # (the 8 Dec 2026 Proshare rights issue article came back from "Oando PLC" dated 20 Dec). Keep the earliest date.
    g.sort(key=lambda x: x["p"])
    seen, gd = set(), []
    for r in g:
        if r["h"] in seen:
            continue
        seen.add(r["h"]); gd.append(r)
    first_seen(gd, cache)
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
    rows, drop = read_check(pool, cache)   # read each article before its headline is shown

    direct_links(rows, cache)
    save_links(cache, rows, pool)

    def num(v):
        v = round(v, 2)
        return str(int(v)) if v == int(v) else repr(v)
    lines = [F.join([r["tag"], d.isoformat(), r["p"].strftime("%Y-%m-%d %H:%M"), num(r["s"]), r["h"], r["b"] or "", link_for(r)]) for d, r in rows]
    lines = keep_on_outage(lines, drop)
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


if __name__ == "__main__":
    main()
