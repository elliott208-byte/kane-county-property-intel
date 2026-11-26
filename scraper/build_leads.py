#!/usr/bin/env python3
"""Turn collected Kane County public records into dashboard leads and build the page.

Sources
  * data/recorder.json   - written by scraper/collect_recorder.js (Recorder filings)
  * Sheriff "Foreclosure Sales Properties List" PDF (downloaded here)

Steps
  1. Parse the sheriff's upcoming-sale list.
  2. Turn Recorder documents into leads (owner, lender/creditor, address, PIN, case #).
  3. Link records that point at the same property (PIN, street address or
     foreclosure case number) and mark them "stacked"; sheriff-sale rows borrow
     the owner name and PIN from the matching lis pendens.
  4. Add latitude/longitude with the U.S. Census batch geocoder.
  5. Write data/leads.json and dist/index.html (index.html with the leads embedded).

Usage: python3 scraper/build_leads.py [--no-geocode]
"""
import csv, io, json, re, subprocess, sys, tempfile, datetime as dt
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DIST = ROOT / "dist"
SHERIFF_URL = "https://applications.kanecountyil.gov/foreclosures/foreclosures.pdf"
GEOCODER = "https://geocoding.geo.census.gov/geocoder/locations/addressbatch"

TOWNS = ["North Aurora", "South Elgin", "West Dundee", "East Dundee", "Sleepy Hollow", "Pingree Grove",
         "Campton Hills", "Sugar Grove", "Maple Park", "Big Rock", "Lily Lake", "St Charles", "St. Charles",
         "Carpentersville", "Algonquin", "Hampshire", "Huntley", "Gilberts", "Elburn", "Burlington",
         "Kaneville", "Virgil", "Wayne", "Montgomery", "Batavia", "Geneva", "Aurora", "Elgin", "Dundee"]

TYPE_MAP = {"LP": "LP", "JGMT": "JUDGMENT", "LIEN": "LIEN", "SANL": "LIEN", "FTL": "LIEN", "STAX": "LIEN",
            "MECH": "MECH", "NOD": "PROBATE"}
DOC_LABEL = {"LP": "L/P", "JGMT": "JDG", "LIEN": "LIEN", "SANL": "SAN LIEN", "FTL": "FED TAX LIEN",
             "STAX": "ST TAX LIEN", "MECH": "MECH", "NOD": "DEATH AFFDT"}

ENTITY = re.compile(r"\b(LLC|L\.L\.C|INC|CORP|CORPORATION|COMPANY|CO|BANK|N\.?A|TRUST COMPANY|ASSOCIATION|ASSN|"
                    r"MORTGAGE|LOAN|SERVICING|FINANCIAL|CREDIT UNION|FEDERAL|UNITED STATES|STATE OF|DEPARTMENT|"
                    r"DEPARMENT|AUTHORITY|COUNTY|CITY OF|VILLAGE OF|TOWNSHIP|DISTRICT|PC|P\.C|LTD|LP|LLP|"
                    r"HOMEOWNERS|CONDOMINIUM|CONDO|HOA|UNKNOWN|NON-RECORD|CLAIMANTS|SECRETARY|INTERNAL REVENUE|"
                    r"ILLINOIS|HOUSING|SERVICES|FUND|CAPITAL|PARTNERS|HOLDINGS|GROUP|SOCIETY|INSURANCE)\b")


def is_entity(name):
    return bool(ENTITY.search(name.upper()))


def norm_case(s):
    """'2026FC000641' / '26FC641' / '19CH676' -> '26FC641'."""
    m = re.search(r"(?:20)?(\d{2})\s*-?\s*(FC|CH)\s*-?\s*0*(\d+)", s or "", re.I)
    return f"{m.group(1)}{m.group(2).upper()}{int(m.group(3))}" if m else None


def norm_addr(street, city):
    s = re.sub(r"[^A-Z0-9 ]", " ", (street or "").upper())
    s = re.sub(r"\b(UNIT|APT|STE|#)\b.*", "", s)
    words = s.split()
    if len(words) < 2:
        return None
    num, rest = words[0], [w for w in words[1:] if w not in ("N", "S", "E", "W", "NORTH", "SOUTH", "EAST", "WEST")]
    if not rest:
        return None
    # house number + first street word + town, e.g. "333 GRANT|AURORA"
    return f"{num} {rest[0]}|{(city or '').upper().replace('.', '').replace('SAINT', 'ST').strip()}"


def split_town(addr):
    """'333 GRANT PL Aurora' -> ('333 GRANT PL', 'Aurora')."""
    for t in TOWNS:
        if addr.lower().rstrip(". ").endswith(t.lower()):
            street = addr[: len(addr.rstrip(". ")) - len(t)].strip(" ,")
            town = "St. Charles" if t.startswith("St") else ("West Dundee" if t == "Dundee" else t)
            return street, town
    return addr, ""


def parse_city_state_zip(csz):
    m = re.match(r"\s*(.*?)\s+IL\s+(\d{5})", csz or "", re.I)
    if not m:
        return (csz or "").title().strip(), ""
    return m.group(1).title().strip(), m.group(2)


# ---------------------------------------------------------------- sheriff list
def sheriff_rows():
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "sales.pdf"
        r = requests.get(SHERIFF_URL, timeout=120)
        r.raise_for_status()
        pdf.write_bytes(r.content)
        text = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
    posted = re.search(r"AS POSTED\s+(\d{1,2}/\d{1,2}/\d{4})", text)
    rows = []
    pat = re.compile(r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{2}(?:FC|CH)\d+)\s+(\d{2}SCH\d+)\s+(.+?)\s{2,}([\d,]+\.\d{2})\s*$")
    for line in text.splitlines():
        m = pat.search(line)
        if not m:
            continue
        sale, case, sheriff_no, addr, amt = m.groups()
        street, town = split_town(addr.strip())
        mo, d, y = sale.split("/")
        rows.append({
            "type": "SHERIFF", "doc": sheriff_no, "case": norm_case(case), "caseRaw": case,
            "owner": "", "via": None, "propAddr": f"{street.upper()}, {town}, IL" if town else street.upper(),
            "street": street.upper(), "city": town, "zip": "", "pin": "",
            "amount": float(amt.replace(",", "")), "filed": f"{y}-{int(mo):02d}-{int(d):02d}",
            "saleDate": f"{y}-{int(mo):02d}-{int(d):02d}", "source": "Kane County Sheriff sale list",
        })
    return rows, (posted.group(1) if posted else None)


# ------------------------------------------------------------- recorder filings
def recorder_rows():
    path = DATA / "recorder.json"
    if not path.exists():
        print("no data/recorder.json yet - run scraper/collect_recorder.js first", file=sys.stderr)
        return []
    docs = json.loads(path.read_text())
    rows = []
    for docnum, v in docs.items():
        det, row, code = v.get("details") or {}, v.get("row") or {}, v.get("code", "").strip()
        if not det and not row:
            continue
        grantees = [g["GranteeName"].strip() for g in sorted(det.get("Grantees") or [], key=lambda g: g.get("ItemOrder") or 0)] or ([row["GranteeName"].strip()] if row.get("GranteeName") else [])
        grantors = [g["GrantorName"].strip() for g in sorted(det.get("Grantors") or [], key=lambda g: g.get("ItemOrder") or 0)] or ([row["GrantorName"].strip()] if row.get("GrantorName") else [])
        # The property owner / debtor is normally the grantee; the lender, creditor or
        # agency is the grantor. Prefer a person's name over businesses and agencies.
        people = [n for n in grantees if not is_entity(n)]
        owner = people[0] if people else (grantees[0] if grantees else (grantors[0] if grantors else "UNKNOWN"))
        co_owners = [n for n in people[1:] if n.split()[0] == owner.split()[0]][:2]
        addrs = det.get("Addresses") or []
        street = (addrs[0].get("StreetAddress") or "").strip().upper() if addrs else ""
        city, zip_ = parse_city_state_zip(addrs[0].get("CityStateZip")) if addrs else ("", "")
        pins = [p["PIN"] for p in det.get("PINs") or [] if p.get("PIN")]
        pin = pins[0] if pins else ""
        if len(pin) == 10:
            pin = f"{pin[:2]}-{pin[2:4]}-{pin[4:7]}-{pin[7:]}"
        filed = (det.get("DateFiledDnt") or row.get("DateFiledDnt") or "")[:10]
        rows.append({
            "type": TYPE_MAP.get(code, "LIEN"), "doc": DOC_LABEL.get(code, code), "docNumber": docnum,
            "case": norm_case(det.get("Remarks") or row.get("Remarks") or ""),
            "owner": owner, "coOwners": co_owners, "via": grantors[0] if grantors else None,
            "propAddr": f"{street}, {city}, IL {zip_}".strip() if street else "",
            "street": street, "city": city, "zip": zip_, "pin": pin,
            "amount": float(det.get("Consideration") or 0), "filed": filed,
            "source": "Kane County Recorder",
        })
    return rows


# --------------------------------------------------------------------- linking
def link(rows):
    groups = {}
    for i, r in enumerate(rows):
        keys = set()
        if r.get("pin"):
            keys.add("pin:" + re.sub(r"\D", "", r["pin"]))
        a = norm_addr(r.get("street"), r.get("city"))
        if a:
            keys.add("addr:" + a)
        if r.get("case"):
            keys.add("case:" + r["case"])
        r["_keys"] = keys
        for k in keys:
            groups.setdefault(k, []).append(i)
    for r in rows:
        mates = {j for k in r["_keys"] for j in groups[k]} - {rows.index(r)}
        others = [rows[j] for j in mates]
        r["stacked"] = any(o["type"] != r["type"] or o.get("doc") != r.get("doc") for o in others)
        r["related"] = sorted(set(r.get("related") or []) | {f'{o["type"]} {o.get("docNumber") or o.get("doc")}' for o in others})
        if r["type"] == "SHERIFF":
            lp = next((o for o in others if o["type"] == "LP"), None) or next((o for o in others if o.get("owner")), None)
            if lp:
                r["owner"] = r["owner"] or lp["owner"]
                r["coOwners"] = lp.get("coOwners", [])
                r["pin"] = r["pin"] or lp.get("pin", "")
                r["via"] = r["via"] or lp.get("via")
                if lp.get("zip") and not r["zip"]:
                    r["zip"] = lp["zip"]
        if r["type"] == "LP" and any(o["type"] == "SHERIFF" for o in others):
            r["saleDate"] = next(o["saleDate"] for o in others if o["type"] == "SHERIFF")
    for r in rows:
        del r["_keys"]
        if not r["owner"]:
            r["owner"] = "OWNER NOT LISTED"


# ------------------------------------------------------------------- geocoding
def geocode(rows):
    todo = [(i, r) for i, r in enumerate(rows) if r.get("street")]
    for start in range(0, len(todo), 1000):
        chunk = todo[start:start + 1000]
        buf = io.StringIO()
        w = csv.writer(buf)
        for i, r in chunk:
            w.writerow([i, re.sub(r"\s+", " ", r["street"]), r["city"], "IL", r["zip"]])
        resp = requests.post(GEOCODER, files={"addressFile": ("a.csv", buf.getvalue(), "text/csv")},
                             data={"benchmark": "Public_AR_Current"}, timeout=600)
        resp.raise_for_status()
        hits = 0
        for line in csv.reader(io.StringIO(resp.text)):
            if len(line) >= 6 and line[2] == "Match" and line[5]:
                lng, lat = line[5].split(",")
                r = rows[int(line[0])]
                r["lat"], r["lng"] = round(float(lat), 6), round(float(lng), 6)
                hits += 1
                if not r["zip"]:
                    m = re.search(r"(\d{5})\s*$", line[4])
                    if m:
                        r["zip"] = m.group(1)
        print(f"geocoded {hits}/{len(chunk)} addresses")


def main():
    DATA.mkdir(exist_ok=True)
    sheriff, posted = sheriff_rows()
    owners_path = DATA / "sheriff_owners.json"   # written by scraper/enrich_sheriff_owners.js
    owners = json.loads(owners_path.read_text()) if owners_path.exists() else {}
    for r in sheriff:
        o = owners.get(f'{r["street"]}|{r["city"]}')
        if o and o.get("owner"):
            r["owner"] = o["owner"]
            r["via"] = o.get("lender") or None
            r["ownerFrom"] = o.get("ownerFrom")
            if o.get("lpDoc"):
                r["related"] = [f'LP {o["lpDoc"]} ({o["lpFiled"]})']
    recorder = recorder_rows()
    print(f"sheriff upcoming sales: {len(sheriff)} | recorder filings: {len(recorder)}")
    rows = sheriff + recorder
    link(rows)
    if "--no-geocode" not in sys.argv:
        try:
            geocode(rows)
        except Exception as e:  # map still places leads by town/ZIP without coordinates
            print("geocoding skipped:", e, file=sys.stderr)
    for n, r in enumerate(rows):
        r["id"] = 5_000_000 + n
        r["absentee"] = None   # mailing addresses aren't in these sources
        r["equity"] = ""       # unknown without valuation data
    dates = sorted(r["filed"] for r in recorder if r["filed"])
    meta = {
        "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "sheriffPosted": posted,
        "recorderFrom": dates[0] if dates else None, "recorderTo": dates[-1] if dates else None,
        "counts": {t: sum(1 for r in rows if r["type"] == t) for t in sorted({r["type"] for r in rows})},
    }
    (DATA / "leads.json").write_text(json.dumps({"meta": meta, "leads": rows}, indent=1))

    template = (ROOT / "index.html").read_text(encoding="utf-8")
    payload = json.dumps({"meta": meta, "leads": rows}, separators=(",", ":")).replace("</", "<\\/")
    marker = '<script id="lead-data" type="application/json">{"meta":null,"leads":[]}</script>'
    assert marker in template, "lead-data placeholder missing from index.html"
    DIST.mkdir(exist_ok=True)
    (DIST / "index.html").write_text(template.replace(marker, f'<script id="lead-data" type="application/json">{payload}</script>'), encoding="utf-8")
    print(f"wrote {len(rows)} leads -> data/leads.json and dist/index.html")
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
