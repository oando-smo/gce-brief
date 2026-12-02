"""Receive Excel sheet data sent by Power Automate through a GitHub repository_dispatch event.

Each event carries one chunk of one sheet in client_payload:
  sheet   sheet name (must be one of SHEETS)
  mode    "replace" (the chunks are the whole sheet) or "window" (the chunks replace only the rows
          dated on or after "since"; older rows already saved are kept)
  since   ISO date, window mode only
  datecol index of the date column in header, window mode only
  run     text that is the same for every chunk of one export
  part    this chunk's number (1 to parts)
  parts   how many chunks the export has
  header  list of column names
  rows    list of rows, each a list of text or number cells

Usage:
  python3 -I scripts/excel_sync.py store      write this chunk to data/excel/_parts
  python3 -I scripts/excel_sync.py assemble   when every chunk of a run is present, build data/excel/<sheet>.json
Only the standard library is used.
"""
import json, os, re, shutil, sys
from datetime import datetime, timedelta, timezone

WAT = timezone(timedelta(hours=1))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "excel")
PARTS = os.path.join(OUT, "_parts")
SHEETS = {
    "JV REPORT": "jv-report", "LAND AND SWAMP": "land-and-swamp", "PRODUCTION SUMMARY": "production-summary",
    "production plan": "production-plan", "Value Realisation": "value-realisation", "Debt Profile": "debt-profile",
    "WELLS": "wells", "DECISION": "decision", "Budget - Actual": "budget-actual", "Value Details": "value-details",
}
RUN_OK = re.compile(r"^[A-Za-z0-9_.:-]{1,40}$")


def payload():
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
        ev = json.load(f)
    return ev.get("client_payload") or {}


def store():
    p = payload()
    sheet, run = p.get("sheet"), str(p.get("run", ""))
    if sheet not in SHEETS:
        sys.exit("unknown sheet: %r" % sheet)
    if not RUN_OK.match(run):
        sys.exit("bad run id")
    part, parts = int(p["part"]), int(p["parts"])
    if not (1 <= part <= parts <= 200):
        sys.exit("bad part numbers")
    mode = p.get("mode", "replace")
    if mode not in ("replace", "window"):
        sys.exit("bad mode")
    header, rows = p.get("header"), p.get("rows")
    if not isinstance(header, list) or not isinstance(rows, list):
        sys.exit("header and rows must be lists")
    meta = {"sheet": sheet, "mode": mode, "since": p.get("since", ""), "datecol": p.get("datecol", 0), "parts": parts, "header": header}
    if parts == 1:  # one chunk holds the whole export, so build the sheet right away
        build(SHEETS[sheet], meta, rows, "one chunk")
        return
    d = os.path.join(PARTS, SHEETS[sheet], run.replace(":", "-"))
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "%03d.json" % part), "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "rows": rows}, f, ensure_ascii=False, separators=(",", ":"))
    print("stored", sheet, run, part, "of", parts, len(rows), "rows")


def build(slug, meta, new_rows, label):
    """Write data/excel/<slug>.json from the new rows, keeping older days in window mode."""
    target = os.path.join(OUT, slug + ".json")
    old = {}
    if os.path.exists(target):
        with open(target, encoding="utf-8") as f:
            old = json.load(f)
    rows = new_rows
    if meta["mode"] == "window" and old.get("header") == meta["header"]:
        dc, since = int(meta["datecol"]), str(meta["since"])
        kept = [r for r in old.get("rows", []) if len(r) > dc and str(r[dc])[:10] and str(r[dc])[:10] < since]
        rows = kept + new_rows
    if old.get("header") != meta["header"] or old.get("rows") != rows:
        os.makedirs(OUT, exist_ok=True)
        out = {"sheet": meta["sheet"], "header": meta["header"], "rows": rows,
               "asof": datetime.now(WAT).isoformat(timespec="minutes")}
        with open(target, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
        print("built", meta["sheet"], len(rows), "rows from", label)
    else:
        print("no change in", meta["sheet"])


def assemble():
    if not os.path.isdir(PARTS):
        return
    for slug in sorted(os.listdir(PARTS)):
        sdir = os.path.join(PARTS, slug)
        runs = sorted(os.listdir(sdir))
        done = None
        for run in runs:  # newest complete run wins
            files = sorted(os.listdir(os.path.join(sdir, run)))
            if not files:
                continue
            with open(os.path.join(sdir, run, files[0]), encoding="utf-8") as f:
                n = json.load(f)["meta"]["parts"]
            if files == ["%03d.json" % i for i in range(1, n + 1)]:
                done = run
        if done is None:
            continue
        chunks = []
        for fn in sorted(os.listdir(os.path.join(sdir, done))):
            with open(os.path.join(sdir, done, fn), encoding="utf-8") as f:
                chunks.append(json.load(f))
        meta = chunks[0]["meta"]
        build(slug, meta, [r for c in chunks for r in c["rows"]], "run " + done)
        shutil.rmtree(sdir)  # this export and any older ones are finished
    if os.path.isdir(PARTS) and not os.listdir(PARTS):
        shutil.rmtree(PARTS)


if __name__ == "__main__":
    {"store": store, "assemble": assemble}[sys.argv[1]]()
