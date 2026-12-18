"""Refuse any change that would make a day's intraday chart lose recorded trades.

Run by scripts/tick_loop.sh just before each commit. For every changed data/intraday/<date>.json it compares the
working file with the last committed copy. If the new file cannot be read, or holds fewer main feed points than the
committed one (NGN Market fallback points, tagged "s": "n", may be replaced), the committed copy is put back.
Added after 18 Dec 2026, when a feed switch cut the day to a single 16:00 point.
"""
import json, subprocess, sys


def main_points(day):
    return [p for p in day.get("points", []) if p.get("s") != "n"]


changed = subprocess.run(["git", "status", "--porcelain", "--", "data/intraday"], capture_output=True, text=True).stdout
for line in changed.splitlines():
    path = line[3:].strip()
    if not path.endswith(".json"):
        continue
    old = subprocess.run(["git", "show", "HEAD:" + path], capture_output=True, text=True)
    if old.returncode != 0:
        continue  # a new day: nothing to protect yet
    try:
        old_pts = main_points(json.loads(old.stdout))
    except ValueError:
        continue
    reason = None
    try:
        with open(path, encoding="utf-8") as f:
            new_pts = main_points(json.load(f))
        kept = {(p["t"], p["p"]) for p in new_pts}
        lost = [p for p in old_pts if (p["t"], p["p"]) not in kept and not any(q["t"] == p["t"] for q in new_pts)]
        if len(new_pts) < len(old_pts) or lost:
            reason = "%d points before, %d now, %d missing" % (len(old_pts), len(new_pts), len(lost))
    except (OSError, ValueError, KeyError, TypeError) as e:
        reason = "unreadable (%s)" % e
    if reason:
        subprocess.run(["git", "checkout", "HEAD", "--", path], check=True)
        print("intraday_guard: kept the committed", path, "because the new copy would lose trades:", reason, file=sys.stderr)
