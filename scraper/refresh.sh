#!/usr/bin/env bash
# Refresh the dashboard with current Kane County public records.
#   1. Recorder filings (lis pendens, judgments, liens, mechanics liens, tax liens, death notices)
#   2. Sheriff sale list + owner lookup for each sale address
#   3. Build dist/index.html with the leads embedded
# Collected data stays in data/ and dist/, which git ignores (it names real homeowners).
set -euo pipefail
cd "$(dirname "$0")/.."
DAYS="${1:-90}"
mkdir -p data
node scraper/collect_recorder.js data/recorder.json "$DAYS"
python3 scraper/build_leads.py --no-geocode      # writes data/leads.json with the sheriff list
node scraper/enrich_sheriff_owners.js data/leads.json data/sheriff_owners.json
python3 scraper/build_leads.py                    # final build with owners + map coordinates
echo "Done: dist/index.html"
