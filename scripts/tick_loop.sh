#!/usr/bin/env bash
# Live data loop, started by .github/workflows/intraday.yml. It runs for about 5 hours 40 minutes, then starts
# the next copy of itself, so the live data does not depend on GitHub's own scheduler (which never fired for this repo).
#
# Every 3 minutes (Mon to Fri, 06:50 to 18:00 UTC = 07:50 to 19:00 Lagos):
#   OANDO trades (scripts/record_intraday.py), latest Brent and WTI (fetch_market.py --ticks)
# Every 15 minutes: the official CBN exchange rate (fetch_market.py --fx)
# Every hour: the full market refresh (share price history, peers, reserves, inflation)
# Every hour, every day and at any time: the news and comments (scripts/site_data_news.py). The Excel job no longer builds them.
# Outside the market hours it only builds the news.
set -u
git config user.name "Daily Situation bot"
git config user.email "actions@users.noreply.github.com"
end=$(( $(date +%s) + 340*60 ))
n=0

sync_main() {
  git pull --rebase -q origin main 2>/dev/null && return 0
  git rebase --abort 2>/dev/null || true
  git fetch -q origin main && git reset -q --hard origin/main
}

save() {  # $1 = commit message
  python3 -I scripts/intraday_guard.py || true   # never commit an intraday day with fewer trades than before
  [ -z "$(git status --porcelain data)" ] && return 0
  git add data/intraday data/market.json data/market data/site/news.txt data/site/news_ts.txt data/site/news_links.json
  git commit -q -m "$1" || return 0
  for i in $(seq 1 12); do
    if git pull --rebase -q origin main && git push -q; then return 0; fi
    git rebase --abort 2>/dev/null || true
    sleep $((RANDOM % 9 + 2))
  done
  # could not push: drop this copy of the data and start again from the latest main
  git fetch -q origin main && git reset -q --hard origin/main
}

handover=0
news() {  # rebuild the news once an hour; the time of the last build is kept in data/site/news_ts.txt
  local last rc; last=$(cat data/site/news_ts.txt 2>/dev/null || echo 0)
  if [ $(( $(date +%s) - last )) -ge 3540 ]; then
    python3 -I scripts/site_data_news.py; rc=$?
    [ "$rc" -eq 0 ] || [ "$rc" -eq 3 ] && date +%s > data/site/news_ts.txt
    # 3: Google News is not answering this machine. Save, then hand over to a fresh copy on another machine
    [ "$rc" -eq 3 ] && handover=1
  fi
  return 0
}

while [ "$(date +%s)" -lt "$end" ]; do
  sync_main
  news
  if [ "$handover" -eq 1 ]; then save "News $(date -u +%H:%M) UTC"; break; fi
  hhmm=$((10#$(date -u +%H%M)))
  dow=$(date -u +%u)
  if [ "$dow" -le 5 ] && [ "$hhmm" -ge 650 ] && [ "$hhmm" -lt 1800 ]; then
    python3 -I scripts/record_intraday.py || true
    if [ -n "$(git status --porcelain data/intraday)" ]; then
      python3 -I scripts/fetch_market.py --live || true   # a new OANDO trade: refresh the share price tile data too
    fi
    python3 -I scripts/fetch_market.py --ticks || true    # Brent and WTI, latest price
    [ $((n % 5)) -eq 0 ] && { python3 -I scripts/fetch_market.py --fx || true; }
    [ $((n % 20)) -eq 0 ] && { python3 -I scripts/fetch_market.py || true; }
    save "Live data $(date -u +%H:%M) UTC"
    n=$((n + 1))
    sleep 180
  else
    n=0
    save "News $(date -u +%H:%M) UTC"
    sleep 600
  fi
done

# start the next copy (needs the actions: write permission in the workflow)
gh workflow run intraday.yml --ref main || true
