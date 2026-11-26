# kane-county-property-intel
Motivated-seller lead dashboard for Kane County, IL (`index.html`).

## Real data

`scraper/` collects leads from Kane County public records:

| Source | What it gives |
| --- | --- |
| Recorder — Land Records Search (lrs.kanecountyrecorder.net) | Lis pendens, judgments, liens, mechanics liens, federal/state tax liens, death notices: owner, lender/creditor, property address, PIN, court case # |
| Sheriff foreclosure sale list (PDF) | Upcoming sale date, case #, address, judgment amount |
| Recorder property-address search | Owner and lender for each sheriff-sale address |
| U.S. Census geocoder | Map coordinates |

Run `scraper/refresh.sh [days]` (needs Node with Playwright, Python 3 with `requests`, and `pdftotext`).
It writes `dist/index.html`, the dashboard with the leads built in. Collected data is kept out of git
(`data/`, `dist/`) because it names real people.

Not covered: mailing addresses and tax-delinquent status (Kane wEdge uses a CAPTCHA), court
dockets (the Circuit Clerk portal blocks automated access), and the Treasurer's delinquent list
(sold for a fee). Add those with **Import Data**.
