"""Builds the Production data string for the site from the Excel JSON files.

It does the same job as the GM Data Prod measure in the GCE DAILY Power BI model: one row per report date
(yyyy-mm-dd), then index:value pairs (value averaged when a date repeats a figure), rounded to 2 decimals.
Fields are separated by the character U+00A6, rows by U+00B6, the same as the Power BI measure.

Usage: python3 -I scripts/site_data_prod.py [out_file]
Only the standard library is used.
"""
import json, os, sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXCEL = os.path.join(ROOT, "data", "excel")
SEP_F, SEP_R = "¦", "¶"

JV = ["OER Total (Boepd)", "OER Oil (Bopd)", "OER Gas (Boepd)", "OER NGL (Bpd)", "OANDO Gross (Boepd)",
      "OANDO Gas (MMscfd)", "OANDO Net (Boepd)", "OANDO Net Gas (MMscfd)", "ENERGIA Net (Boepd)",
      "QUA Net (Boepd)", "OANDO Oil (Bopd)", "OANDO NGL (Bpd)"]  # indexes 0 to 11
LS = ["Land Gross (Boepd)", "Land Oil (Bopd)", "Land Gas (MMscfd)", "Land NGL (Bpd)", "Land Net (Boepd)",
      "Swamp Gross (Boepd)", "Swamp Oil (Bopd)", "Swamp Gas (MMscfd)", "Swamp NGL (Bpd)", "Swamp Net (Boepd)"]  # 12 to 21
PS = ["100% Production (bopd)", "JV Production (bopd)", "Oando Equity (bopd)", "Gas Produced (MMscfd)",
      "Sales gas (MMscfd)", "NGL (bpd)"]  # 22 to 27
PLAN_INDEX = 28


def load(name):
    with open(os.path.join(EXCEL, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def number(v):
    if isinstance(v, bool) or v in ("", None):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return None


def fmt(x):
    """Number text the way DAX writes ROUND(x, 2): no trailing zeros."""
    x = round(x + 0.0, 2)
    if x == int(x):
        return str(int(x))
    return ("%.2f" % x).rstrip("0").rstrip(".")


def collect(acc, sheet, names, first_index, label_col):
    header = sheet["header"]
    di, qi = header.index("DATE"), header.index("QTY")
    for r in sheet["rows"]:
        if len(r) <= max(di, qi, label_col):
            continue
        q = number(r[qi])
        label = str(r[label_col]).strip()
        if q is None or label not in names:
            continue
        acc.setdefault(str(r[di])[:10], {}).setdefault(first_index + names.index(label), []).append(q)


def build(today=None):
    acc = {}
    jv, ls, ps, plan = load("jv-report"), load("land-and-swamp"), load("production-summary"), load("production-plan")
    collect(acc, jv, JV, 0, jv["header"].index("UNITS"))
    collect(acc, ls, LS, 12, ls["header"].index("UNITS"))
    collect(acc, ps, PS, 22, 2)  # PRODUCTION SUMMARY keeps its label in the third column
    today = today or (datetime.now(timezone(timedelta(hours=1))).date())
    limit = (today + timedelta(days=31)).isoformat()
    di, qi = plan["header"].index("DATE"), plan["header"].index("QTY")
    for r in plan["rows"]:
        q = number(r[qi])
        if q is None or str(r[di])[:10] > limit:
            continue
        acc.setdefault(str(r[di])[:10], {}).setdefault(PLAN_INDEX, []).append(q)
    rows = []
    for d in sorted(acc):
        pairs = ",".join("%d:%s" % (i, fmt(sum(v) / len(v))) for i, v in sorted(acc[d].items()))
        rows.append(d + SEP_F + pairs)
    return SEP_R.join(rows)


if __name__ == "__main__":
    text = build()
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "data", "site", "prod.txt")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    print("wrote", out, len(text), "characters,", text.count(SEP_R) + 1, "dates")
