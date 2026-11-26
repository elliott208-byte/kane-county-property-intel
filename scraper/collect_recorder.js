// Collects recent Kane County Recorder filings by using the public Land Records
// Search website (https://lrs.kanecountyrecorder.net) the way a visitor does:
// choose a document type and date range, press Search, then open each
// document's details. It reads the data the website loads to display those
// screens, and waits between clicks so it doesn't load the site heavily.
//
// Usage: node scraper/collect_recorder.js <outfile.json> [days=90] [types=LP,JGMT,...] [limitPerType]
const { chromium } = require('playwright');
const fs = require('fs');

const OUT = process.argv[2] || 'data/recorder.json';
const DAYS = +(process.argv[3] || 90);
const TYPES = (process.argv[4] || 'LP,JGMT,LIEN,MECH,FTL,STAX,NOD,SANL').split(',');
const LIMIT = +(process.argv[5] || 0);
const PAUSE_MS = 1200;

const iso = d => d.toISOString().slice(0, 10);
const to = new Date(), from = new Date(Date.now() - DAYS * 864e5);
// Search one week at a time: the site's results table gets slow with hundreds of rows.
const windows = [];
for (let end = new Date(to); end > from; end = new Date(end - 7 * 864e5)) {
  const start = new Date(Math.max(+from, end - 6 * 864e5));
  windows.push([iso(start), iso(end)]);
}

(async () => {
  const browser = await chromium.launch(process.env.HTTPS_PROXY ? { proxy: { server: process.env.HTTPS_PROXY } } : {});
  const page = await (await browser.newContext({ viewport: { width: 1400, height: 900 } })).newPage();
  const out = fs.existsSync(OUT) ? JSON.parse(fs.readFileSync(OUT, 'utf8')) : {};
  let lastDetails = null, lastResults = null;
  page.on('response', async r => {
    const u = r.url();
    try {
      if (/\/api\/search\/detailsModal\//.test(u)) lastDetails = await r.json();
      else if (/\/api\/search\/advanced$/.test(u)) lastResults = await r.json();
    } catch (e) {}
  });

  for (const code of TYPES) for (const [wFrom, wTo] of windows) {
    await page.goto('https://lrs.kanecountyrecorder.net/search/criteria/DocType', { waitUntil: 'networkidle', timeout: 90000 });
    const opt = await page.$$eval('#instrumentCode option', (o, c) => (o.find(x => x.textContent.trim().startsWith(c + ' ')) || {}).value, code);
    if (!opt) { console.log(code, 'not offered'); break; }
    await page.selectOption('#instrumentCode', opt);
    if (!(await page.isVisible('#dateFiledFrom'))) await page.click('text=Display Additional Criteria');
    await page.fill('#dateFiledFrom', wFrom); await page.fill('#dateFiledTo', wTo);
    lastResults = null;
    await page.click('button:has-text("SEARCH") >> nth=-1');
    await page.waitForURL(/list/, { timeout: 90000 }).catch(() => {});
    for (let i = 0; i < 40 && !lastResults; i++) await page.waitForTimeout(500);
    const rows = lastResults || [];
    console.log(`${code} ${wFrom}..${wTo}: ${rows.length} documents`);
    let n = 0;
    const todo = rows.filter(r => !out[r.DocumentNumber]?.details);
    for (const row of todo) {
      if (LIMIT && n >= LIMIT) break;
      n++;
      const filter = page.locator('input[type=search]').first();
      if (await filter.count()) { await filter.fill(row.DocumentNumber); await page.waitForTimeout(300); }
      lastDetails = null;
      const link = page.locator('a', { hasText: row.DocumentNumber }).first();
      if (!(await link.count())) { console.log('  not on page', row.DocumentNumber); continue; }
      await link.click();
      for (let i = 0; i < 30 && !lastDetails; i++) await page.waitForTimeout(300);
      out[row.DocumentNumber] = { code, row, details: lastDetails };
      await page.keyboard.press('Escape');
      const close = page.locator('.modal.show button.close, .modal.show [aria-label=Close], .modal.show button:has-text("Close")').first();
      if (await close.count()) await close.click().catch(() => {});
      await page.waitForTimeout(PAUSE_MS);
      if (n % 20 === 0) { fs.writeFileSync(OUT, JSON.stringify(out)); console.log(`  ${n}/${todo.length}`); }
    }
    fs.writeFileSync(OUT, JSON.stringify(out));
  }
  await browser.close();
  console.log('saved', Object.keys(out).length, 'documents to', OUT);
})();
