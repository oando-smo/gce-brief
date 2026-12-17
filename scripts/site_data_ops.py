"""Builds the Operations and Finance data strings for the site from the Excel JSON files.

They do the same job as the GM Data Ops and GM Data Fin measures of the GCE DAILY Power BI model.
Fields are separated by U+00A6, rows by U+00B6 and sections by U+00A7, exactly as in Power BI.

Usage: python3 -I scripts/site_data_ops.py
Only the standard library is used.
"""
import calendar, json, os, re, sys
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXCEL = os.path.join(ROOT, "data", "excel")
F, R, S = "¦", "¶", "§"
CONV = 6000.0  # Gas to BOE Conversion (scf per boe), a fixed measure in the model


# ---------- reading and formatting helpers ----------

def load(name):
    with open(os.path.join(EXCEL, name + ".json"), encoding="utf-8") as f:
        d = json.load(f)
    h = [str(x).strip() for x in d["header"]]
    return [{h[i]: (r[i] if i < len(r) else "") for i in range(len(h))} for r in d["rows"]]


def blank(v):
    return v is None or (isinstance(v, str) and v == "")


def num(v, digits=15):
    """DAX text of a number (15 significant digits, no trailing zeros); blank gives an empty string."""
    if blank(v):
        return ""
    if isinstance(v, str):
        try:
            v = float(v.replace(",", ""))
        except ValueError:
            return v
    v = float(v)
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    return ("%." + str(digits) + "g") % v


def to_num(v):
    if blank(v):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip().replace(",", ""))
    except ValueError:
        return None


def whole(v):
    """Int64 column in Power Query: rounds half to even."""
    n = to_num(v)
    return None if n is None else int(round(n))


def txt(v):
    return "" if blank(v) else str(v)


def iso(v):
    return "" if blank(v) else str(v)[:10]


def rnd(v, nd):
    """DAX ROUND: a blank counts as 0."""
    n = to_num(v)
    return num(round(n if n is not None else 0.0, nd))


def dmy(v):
    """The Budget - Actual test date is text dd/mm/yyyy in the model."""
    s = iso(v)
    return "%s/%s/%s" % (s[8:10], s[5:7], s[0:4]) if re.match(r"^\d{4}-\d{2}-\d{2}$", s) else txt(v)


def key_text(s):
    return str(s).casefold()


# ---------- Operations ----------

STOP = {"secure", "facilitate", "support", "that", "with", "into", "from", "could", "would", "while", "their", "ahead",
        "also", "this", "these", "those", "been", "have", "will", "more", "than", "then", "they", "each", "such",
        "only", "over", "when", "which", "where", "after", "before"}


def words(update):
    t = txt(update).lower()
    for ch in ["/", "-", ".", ",", ";", ":", "(", ")", "'", "’", "&", "$", "%", "+"]:
        t = t.replace(ch, " ")
    return t.split(" ")[:60]


def stems_of(update):
    ws = [w for w in words(update) if len(w) >= 4 and w not in STOP]
    return sorted({w[:6] for w in ws}, key=key_text)


def overlap(stems_a, stems_b):
    return sum(1 for s in stems_a if s in set(stems_b))


def decision_rows():
    rows = load("decision")
    out = []
    for r in rows:
        if blank(r["Report Date"]) and blank(r["Update"]):
            continue
        out.append({"d": iso(r["Report Date"]), "bu": txt(r["Business Unit"]), "cat": txt(r["Category"]),
                    "co": whole(r["Category Order"]), "item": whole(r["Item No."]), "upd": txt(r["Update"])})
    for r in out:
        r["st"] = stems_of(r["upd"])
    dates = sorted({r["d"] for r in out if r["d"]})
    oldest = dates[0] if dates else ""
    ir = lambda r: r["cat"].lower() == "intervention required"
    ta = lambda r: r["cat"].lower() == "top achievements"
    for r in out:
        r["tier"] = r["closed"] = r["by"] = r["topic"] = ""
        if not ir(r):
            continue
        d, bu, stA = r["d"], r["bu"], r["st"]
        pool = [p for p in out if ir(p) and p["bu"].lower() == bu.lower() and p["d"] < d]
        mold = sum(1 for p in pool if overlap(stA, p["st"]) >= 2 and p["d"] == oldest)
        many = sum(1 for p in pool if overlap(stA, p["st"]) >= 2)
        r["tier"] = "3" if d == oldest else ("1" if mold > 0 else ("2" if many > 0 else "3"))
        later = [p["d"] for p in out if p["d"] > d]
        if not later:
            continue
        nx = min(later)
        inn = [p for p in out if p["d"] == nx and p["bu"].lower() == bu.lower()]
        ova = max([overlap(stA, p["st"]) for p in inn if ir(p)] or [0])
        ovc = max([overlap(stA, p["st"]) for p in inn if ta(p)] or [0])
        r["closed"] = "1" if (ova < 2 and ovc >= 2) else "0"
        if r["closed"] != "1":
            continue
        ach = [(overlap(stA, p["st"]), p) for p in inn if ta(p)]
        ach.sort(key=lambda x: (-x[0], x[1]["item"] if x[1]["item"] is not None else 0))
        r["by"] = ach[0][1]["upd"] if ach else ""
    for r in out:
        if r["closed"] != "1":
            continue
        cands = [p for p in out if p["upd"].lower() == r["by"].lower() and ta(p) and p["bu"].lower() == r["bu"].lower() and p["d"] > r["d"]]
        stc = max([("|".join(p["st"])) for p in cands] or [""], key=key_text)
        stc_set = set(stc.split("|")) if stc else set()
        seen, hits = set(), []
        for w in words(r["upd"]):
            if len(w) >= 4 and w not in STOP and w[:6] in stc_set and w not in seen:
                seen.add(w)
                hits.append(w)
        ph = " ".join(hits[:3])
        r["topic"] = ph[:1].upper() + ph[1:]
    out.sort(key=lambda r: (r["d"], r["co"] if r["co"] is not None else -1, key_text(r["bu"]), r["item"] if r["item"] is not None else -1))
    return [F.join([r["d"], r["bu"], r["cat"], num(r["co"]), num(r["item"]), r["tier"], r["closed"], r["topic"], "|".join(r["st"]), r["upd"]]) for r in out]


def budget_actual():
    return load("budget-actual")


def pick(ba, well, fld, as_of):
    wk = txt(well).strip().lower()
    best, best_key = None, None
    for r in ba:
        if txt(r["Well"]).strip().lower() != wk or not wk:
            continue
        v = to_num(r[fld])
        if v is None:
            continue
        dt = iso(r["Test Date"])
        if as_of is not None and dt and dt > as_of:
            continue
        k = dt or "1900-01-01"
        if best_key is None or k >= best_key:  # stable sort, last one wins
            best, best_key = v, k
    return best


def wells_rows():
    ba = budget_actual()
    rows = [r for r in load("wells") if not blank(r["Report Date"])]
    dates = sorted({iso(r["Report Date"]) for r in rows}, reverse=True)[:45]
    keep = [r for r in rows if iso(r["Report Date"]) in dates]
    keep.sort(key=lambda r: (iso(r["Report Date"]), key_text(txt(r["Well"]))))
    out = []
    for r in keep:
        rd = iso(r["Report Date"])
        po, pg = pick(ba, r["Well"], "Planned Oil (bopd)", None), pick(ba, r["Well"], "Planned Gas (mmscfd)", None)
        ao, ag = pick(ba, r["Well"], "Actual Oil (bopd)", rd), pick(ba, r["Well"], "Actual Gas (mmscfd)", rd)
        po = None if po is None else round(po)
        ao = None if ao is None else round(ao)
        pgb = None if pg is None else pg * 1000000 / CONV
        agb = None if ag is None else ag * 1000000 / CONV
        out.append(F.join([rd, txt(r["Category"]), txt(r["Well"]), txt(r["Display Name"]), txt(r["Row Type"]), txt(r["Rig"]),
                           txt(r["Rig Stage"]), iso(r["Est. Spud Date"]), iso(r["Actual Spud Date"]), iso(r["Week Starting"]),
                           txt(r["Step 1"]), txt(r["Step 1 Status"]), txt(r["Step 2"]), txt(r["Step 2 Status"]),
                           txt(r["Step 3"]), txt(r["Step 3 Status"]), txt(r["Step 4"]), txt(r["Step 4 Status"]),
                           txt(r["Step 5"]), txt(r["Step 5 Status"]), num(po), num(ao), num(pg), num(ag), num(pgb), num(agb),
                           txt(r["Daily Update"]), txt(r["Weekly Highlight"])]))
    return out


def debt_rows():
    rows = [r for r in load("debt-profile") if not blank(r["Report Date"])]
    rows.sort(key=lambda r: (iso(r["Report Date"]), key_text(txt(r["Facility"]))))
    w = lambda v: num(whole(v))
    return [F.join([iso(r["Report Date"]), txt(r["Facility"]), txt(r["Facility Type"]), txt(r["Currency Category"]),
                    w(r["Original Facility Amount (US$)"]), w(r["Outstanding Principal (US$ equiv.)"]),
                    w(r["Past Due Principal (US$)"]), w(r["Past Due Interest (US$)"]), iso(r["Next Due Date"]),
                    w(r["Next Principal Payment (US$)"]), w(r["Next Interest Payment (US$)"]), txt(r["Notes on rollover"]),
                    txt(r["Comments"]), num(r["Next Obligations by Facility"]), txt(r["Past due selector"]),
                    num(r["Principal Paid to Date (US$)"], 10), num(r["Interest Paid to Date (US$)"], 10)]) for r in rows]


def budget_rows():
    return [F.join([txt(r["Well"]), txt(r["Type"]), num(whole(r["Budget ($)"])), num(whole(r["Actual ($)"])),
                    num(to_num(r["Planned Oil (bopd)"])), num(to_num(r["Actual Oil (bopd)"])),
                    num(to_num(r["Planned Gas (mmscfd)"])), num(to_num(r["Actual Gas (mmscfd)"])),
                    dmy(r["Test Date"]), num(whole(r["Est. Timeline"])), num(whole(r["Actual Timeline"]))]) for r in load("budget-actual")]


def activity_rows():
    rows = [r for r in load("production-plan")
            if len(txt(r["Key takeaway"])) + len(txt(r["RESTORED TO PRODUCTION"])) + len(txt(r["NEW / EXTENDED SHUT-INS"]))
            + len(txt(r["INTEGRITY / SECURITY EVENTS"])) > 0]
    rows.sort(key=lambda r: iso(r["DATE"]))
    return [F.join([iso(r["DATE"]), txt(r["Key takeaway"]), txt(r["RESTORED TO PRODUCTION"]), txt(r["NEW / EXTENDED SHUT-INS"]),
                    txt(r["INTEGRITY / SECURITY EVENTS"])]) for r in rows]


def build_ops():
    return S.join([R.join(debt_rows()), R.join(wells_rows()), R.join(budget_rows()), R.join(decision_rows()), R.join(activity_rows())])


# ---------- Finance ----------

CUT = "2026-10-01"
TIER2 = {"Legacy Divestment OML 13", "Marob/Lilium RBL", "Tokenisation"}
DROP = {"Bank", "Recovery", "Upsize", "withdrawal", "Withdrawal", "funding", "Funding", "Agreement", "Programme"}
NAIRA = "₦"


def short_of(d):
    a = d.rstrip("*").strip()
    b = a.split("(")[0].strip() if "(" in a else a
    c = b.replace("Working Capital", "WC")
    toks = [t for t in c.split(" ") if t != "" and not t.startswith("$") and not t.startswith(NAIRA)]
    kept = [t for t in toks if t not in DROP]
    use = kept if kept else toks
    n = len(use)
    num_last = False
    if n > 1:
        try:
            float(use[-1])
            num_last = True
        except ValueError:
            pass
    pick_ = use if n <= 2 else (use[-2:] if num_last else use[:2])
    return a if not pick_ else " ".join(pick_)


def end_of_month(y, m):
    return date(y, m, calendar.monthrange(y, m)[1])


def to_date(label, snap):
    t = txt(label).strip()
    if t == "" or t.upper() == "TBD":
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}", t):  # Excel sends a real date as 2026-12-08
        return date.fromisoformat(t[:10])
    if re.match(r"^\d{5}(\.0+)?$", t):  # or as a serial number
        return date(1899, 12, 30) + timedelta(days=int(float(t)))
    for fmt in ("%d %b %Y", "%d %B %Y"):  # a full date with its year, such as 30 Jan 2027
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    for fmt in ("%b %Y", "%B %Y"):  # a month with its year, such as Feb 2027: the last day of that month
        try:
            d0 = datetime.strptime(t, fmt)
            return end_of_month(d0.year, d0.month)
        except ValueError:
            pass
    parts = t.split(" ")
    snap_d = date.fromisoformat(snap)

    def yr(s):
        try:
            n = int(float(s))
        except ValueError:
            return None
        return 2000 + n if n < 100 else n

    as_day = None
    try:
        as_day = datetime.strptime("%s %d" % (t, snap_d.year), "%d %b %Y").date()
    except ValueError:
        pass
    six_ago = date(snap_d.year, snap_d.month, 1)
    m = snap_d.month - 6
    y = snap_d.year
    if m < 1:
        m += 12
        y -= 1
    six_ago = date(y, m, min(snap_d.day, calendar.monthrange(y, m)[1]))
    day = as_day
    if as_day is not None and as_day < six_ago:
        day = date(as_day.year + 1, as_day.month, min(as_day.day, calendar.monthrange(as_day.year + 1, as_day.month)[1]))
    qtr = half = None
    if t.upper().startswith("Q") and len(parts) == 2:
        try:
            yy = yr(parts[1])
            qm = (int(parts[0][-1]) - 1) * 3 + 1
            qs = date(yy, qm, 1)
            qtr = end_of_month(yy, qm + 2)
        except (ValueError, TypeError):
            qtr = None
    if t.upper().startswith("H") and len(parts) == 2:
        try:
            yy = yr(parts[1])
            half = end_of_month(yy, 6 if parts[0][-1] == "1" else 12)
        except (ValueError, TypeError):
            half = None
    return qtr or half or day


def finance_initiatives():
    keep = [r for r in load("value-realisation") if not blank(r["DATE"]) and not blank(r["DEAL PIPELINE"]) and txt(r["DEAL PIPELINE"]).strip() != ""]
    out = []
    for i, r in enumerate(keep, 1):
        deal = txt(r["DEAL PIPELINE"]).rstrip("*").strip()
        status = None if blank(r["STATUS"]) else txt(r["STATUS"]).strip()
        cat = txt(r["CATEGORY"]).strip().upper()
        if status == "Completed" or cat == "COMPLETED":
            tier = "COMPLETED"
        elif cat != "":
            tier = cat
        elif deal in TIER2:
            tier = "TIER 2"
        else:
            tier = "TIER 1"
        label = None if blank(r["DATE EXPECTED"]) or txt(r["DATE EXPECTED"]).strip() == "" else txt(r["DATE EXPECTED"]).strip()
        due = to_date(r["DATE EXPECTED"], iso(r["DATE"]))
        if label and due and re.match(r"^(\d{4}-\d{2}-\d{2}|\d{5}(\.0+)?)", label):
            label = "%d %s" % (due.day, due.strftime("%b")) + ("" if due.year == int(iso(r["DATE"])[:4]) else " %d" % due.year)
        rank = {"TIER 1": 1, "TIER 2": 2, "COMPLETED": 9}.get(tier, 5)
        key = "%d|%s|%04d|%s" % (rank, due.strftime("%Y%m%d") if due else "99991231", i, deal)
        out.append({"upd": iso(r["DATE"]), "tier": tier, "sort": i, "key": key, "deal": deal, "short": short_of(deal),
                    "status": txt(status), "due": due.isoformat() if due else "", "label": txt(label),
                    "exp": r["EXPECTED VALUE"], "rec": r["RECEIVED"], "naira": "1" if NAIRA in deal else "0",
                    "cur": txt(r["CURRENT UPDATE"]), "next": txt(r["NEXT MILESTONE"])})
    return out


def fin_rows():
    fi = finance_initiatives()
    older = [r["upd"] for r in fi if r["upd"] < CUT]
    latest = max(older) if older else None
    sel = [r for r in fi if r["upd"] >= CUT or r["upd"] == latest]
    sel.sort(key=lambda r: (r["upd"], r["sort"]))
    return [F.join([r["upd"], r["tier"], num(r["sort"]), r["key"], r["deal"], r["short"], r["status"], r["due"], r["label"],
                    rnd(r["exp"], 3), rnd(r["rec"], 3), r["naira"], r["cur"], r["next"]]) for r in sel]


def serial_date(v):
    """Excel date serial to an ISO date (Power Query converts a number to a date this way)."""
    return (date(1899, 12, 30) + timedelta(days=int(float(v)))).isoformat()


def as_date(v):
    """(ok, iso text): blank is fine and empty, a number is a serial date, ISO text is a date, other text is an error."""
    if blank(v):
        return True, ""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return False, ""  # a stray number in a date column counts as an error in Power Query
    t = str(v).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", t):
        return True, t[:10]
    return False, ""


def date_or_text(v):
    ok, d = as_date(v)
    if ok:
        return d
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return None
    return txt(v)


def detail_rows():
    rows = []
    for r in load("value-details"):
        # A milestone whose Planned or Revised Date holds text (such as "Completed" or "May 2027")
        # is kept and the text is shown as typed. Only a stray number is still dropped.
        r["_p"] = date_or_text(r["Planned Date"])
        if r["_p"] is None:
            continue
        r["_r"] = date_or_text(r["Revised Date"]) or ""
        r["_d"] = iso(r["Date"]) or "1900-01-01"
        rows.append(r)
    latest = {}
    for r in rows:
        if r["_d"] < CUT:
            k = txt(r["Deal"])
            latest[k] = max(latest.get(k, ""), r["_d"])
    sel = [r for r in rows if r["_d"] >= CUT or r["_d"] == latest.get(txt(r["Deal"]))]
    sel.sort(key=lambda r: (key_text(txt(r["Deal"])), r["_d"], whole(r["Step No"]) or 0))
    return [F.join([txt(r["Deal"]), r["_d"], num(whole(r["Step No"])), txt(r["Milestone"]), r["_p"],
                    txt(r["Planned Status"]), r["_r"], txt(r["Revised Status"]), txt(r["Comments"])]) for r in sel]


def realisation_rows():
    rows = [r for r in load("value-realisation") if not blank(r["DATE"]) and iso(r["DATE"]) >= CUT]
    rows.sort(key=lambda r: iso(r["DATE"]))
    return [F.join([iso(r["DATE"]), txt(r["CATEGORY"]), txt(r["DEAL PIPELINE"]), txt(r["TYPE"]), rnd(r["EXPECTED VALUE"], 3),
                    rnd(r["RECEIVED"], 3), rnd(r["PENDING"], 3), txt(r["DATE EXPECTED"]), txt(r["STATUS"])]) for r in rows]


def build_fin():
    return S.join([R.join(fin_rows()), R.join(detail_rows()), R.join(realisation_rows())])


if __name__ == "__main__":
    out = os.path.join(ROOT, "data", "site")
    os.makedirs(out, exist_ok=True)
    for name, fn in (("ops.txt", build_ops), ("fin.txt", build_fin)):
        text = fn()
        with open(os.path.join(out, name), "w", encoding="utf-8") as f:
            f.write(text)
        print("wrote", name, len(text), "characters")
