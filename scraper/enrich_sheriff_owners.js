// Finds the owner of each upcoming sheriff-sale property by running a Property
// Address search on the public Kane County Recorder website and reading the
// results list (no documents opened). The owner is taken from the most recent
// lis pendens on that address (the borrower named in the foreclosure), or else
// from the most recent deed into the property.
//
// Usage: node scraper/enrich_sheriff_owners.js [data/leads.json] [data/sheriff_owners.json]
const { chromium } = require('playwright');
const fs = require('fs');

const LEADS = process.argv[2] || 'data/leads.json';
const OUT = process.argv[3] || 'data/sheriff_owners.json';
const PAUSE_MS = 1500;
const DEEDS = /^(WD|QCD|TD|D|DEED|SWD|TRD|ED|ADMD|JDGD|SHD|SPWD|WDJT)$/;
const ENTITY = /\b(LLC|INC|CORP|BANK|MORTGAGE|LOAN|SERVICING|FINANCIAL|ASSOCIATION|TRUST COMPANY|FEDERAL|UNITED STATES|STATE OF|DEPARTMENT|AUTHORITY|COUNTY|CITY OF|VILLAGE OF|SECRETARY|UNKNOWN|CLAIMANTS|PC|LP|LTD)\b/i;

(async () => {
  const leads = JSON.parse(fs.readFileSync(LEADS, 'utf8')).leads.filter(r => r.type === 'SHERIFF' && r.street);
  const out = fs.existsSync(OUT) ? JSON.parse(fs.readFileSync(OUT, 'utf8')) : {};
  const browser = await chromium.launch(process.env.HTTPS_PROXY ? { proxy: { server: process.env.HTTPS_PROXY } } : {});
  const page = await (await browser.newContext()).newPage();
  let results = null;
  page.on('response', async r => { if (/\/api\/search\/advanced$/.test(r.url())) { try { results = await r.json(); } catch (e) {} } });

  for (const lead of leads) {
    const key = `${lead.street}|${lead.city}`;
    if (out[key]) continue;
    // "333 GRANT PL" -> search "333 GRANT" so suffix spellings (PL/PLACE) don't matter
    const words = lead.street.replace(/[.#,]/g, ' ').split(/\s+/).filter(Boolean);
    const num = words[0];
    const name = words.slice(1).find(w => !/^(N|S|E|W|NORTH|SOUTH|EAST|WEST)$/.test(w)) || words[1] || '';
    // Try "333 GRANT" first, then with the direction kept ("105 S ALDINE"), then without the town.
    const tries = [[`${num} ${name}`, lead.city], [words.slice(0, 3).join(' '), lead.city], [`${num} ${name}`, '']];
    for (const [street, city] of tries) {
      await page.goto('https://lrs.kanecountyrecorder.net/search/criteria/Address', { waitUntil: 'networkidle', timeout: 90000 });
      await page.fill('#streetAddress1', street);
      if (city) await page.fill('#city', city.replace('St. ', 'ST ').toUpperCase());
      results = null;
      await page.click('button:has-text("SEARCH") >> nth=-1');
      for (let i = 0; i < 40 && !results; i++) await page.waitForTimeout(500);
      if (results && results.length) break;
      await page.waitForTimeout(PAUSE_MS);
    }
    const docs = (results || []).sort((a, b) => (b.DateFiledDnt || '').localeCompare(a.DateFiledDnt || ''));
    const lp = docs.find(d => (d.InstrumentCode || '').trim() === 'LP');
    const deed = docs.find(d => DEEDS.test((d.InstrumentCode || '').trim()));
    const pickPerson = s => (s || '').split(/\s*[;,]\s*|\s{2,}/).map(x => x.trim()).filter(Boolean).find(x => !ENTITY.test(x)) || '';
    out[key] = {
      found: docs.length,
      owner: pickPerson(lp?.GranteeName) || pickPerson(deed?.GranteeName) || '',
      ownerFrom: lp && pickPerson(lp.GranteeName) ? 'lis pendens' : deed ? 'last deed' : '',
      lender: lp?.GrantorName?.trim() || '',
      lpDoc: lp?.DocumentNumber || '', lpFiled: (lp?.DateFiledDnt || '').slice(0, 10),
      deedDoc: deed?.DocumentNumber || '', deedFiled: (deed?.DateFiledDnt || '').slice(0, 10),
    };
    console.log(`${lead.street}, ${lead.city}: ${docs.length} docs -> ${out[key].owner || '(no owner found)'}`);
    fs.writeFileSync(OUT, JSON.stringify(out, null, 1));
    await page.waitForTimeout(PAUSE_MS);
  }
  await browser.close();
  console.log('saved', Object.keys(out).length, 'addresses to', OUT);
})();
