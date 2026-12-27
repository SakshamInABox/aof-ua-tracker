// Tests for the page itself, run against _site/ in a real browser.
// Run: python3 scripts/build.py --site _site && node --test tests/page.test.js
// Needs playwright (or playwright-core) and Chrome. Every expectation is worked out from the data, so new entries never break it.
const { test, before, after } = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const http = require('http');
const path = require('path');

let pw, bundled = true;
try { pw = require('playwright'); } catch { pw = require('playwright-core'); bundled = false; }
const SITE = path.join(__dirname, '..', '_site');
const PAGE = 100;
const { meta, user_agents: all } = JSON.parse(fs.readFileSync(path.join(SITE, 'data/user-agents.json'), 'utf8'));
const main = all.filter((u) => !u.heuristic);
let server, browser, context, base;

before(async () => {
  server = http.createServer((req, res) => {
    const file = path.join(SITE, path.normalize(new URL(req.url, 'http://x').pathname).replace(/\/$/, '/index.html'));
    fs.readFile(file, (e, body) => { res.writeHead(e ? 404 : 200, { 'content-type': file.endsWith('.html') ? 'text/html' : 'text/plain' }); res.end(body); });
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  base = `http://127.0.0.1:${server.address().port}/`;
  browser = await pw.chromium.launch(bundled ? {} : { channel: 'chrome' });
  context = await browser.newContext({ permissions: ['clipboard-read', 'clipboard-write'] });
});
after(async () => { await browser?.close(); server?.close(); });

async function open(query = '') {
  const page = await context.newPage();
  page.errors = [];
  page.on('pageerror', (e) => page.errors.push(String(e)));
  await page.goto(base + query);
  await page.waitForSelector('#rows tr.row button, .no-logs.in-logs #rows', { state: 'attached' });
  return page;
}
const visible = (page) => page.locator('#rows tr.row:visible').count();
async function copied(page, kind) {
  await page.click('#copy-menu summary');
  await page.click(`[data-copy=${kind}]`);
  return (await page.evaluate(() => navigator.clipboard.readText())).split('\n');
}
async function exported(page, kind) {
  await page.click('#export-menu summary');
  const [d] = await Promise.all([page.waitForEvent('download'), page.click(`[data-export=${kind}]`)]);
  return fs.readFileSync(await d.path(), 'utf8');
}

test('shows the first entries, then more, then all', async () => {
  const page = await open();
  assert.equal(await visible(page), Math.min(PAGE, main.length));
  assert.equal(await page.locator('#rows tr.row').count(), main.length, 'every entry stays in the page');
  await page.click('#more-next');
  assert.equal(await visible(page), Math.min(PAGE * 2, main.length));
  await page.click('#rows tr.row >> nth=150');
  assert.equal(await visible(page), Math.min(PAGE * 2, main.length), 'opening an entry keeps the rows shown');
  assert.equal(await page.textContent('#more-count'), `Showing ${Math.min(PAGE * 2, main.length)} of ${main.length}`);
  await page.click('#more-menu summary');
  await page.click('#more-all');
  assert.equal(await visible(page), main.length);
  assert.equal(await page.isVisible('#more'), false);
  assert.deepEqual(page.errors, []);
  await page.close();
});

test('the last row stays usable under the fade, and Show all goes away when one click shows the rest', async () => {
  const page = await open();
  const last = page.locator('#rows tr.row').nth(PAGE - 1);
  await last.getByRole('button', { name: 'Copy UA' }).click();
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), main[PAGE - 1].ua);
  await last.locator('td.ua').click();
  assert.ok(await page.locator('#more.flat').count(), 'an opened last row is not faded');
  while (await page.isVisible('#more-menu')) await page.click('#more-next');
  assert.ok(main.length - await visible(page) <= PAGE);
  await page.click('#more-next');
  assert.equal(await visible(page), main.length);
  await page.close();
});

test('copy and export cover entries that are not shown yet', async () => {
  const page = await open();
  assert.deepEqual(await copied(page, 'all'), main.map((u) => u.ua));
  assert.deepEqual(await copied(page, 'exact'), main.filter((u) => !u.wildcard).map((u) => u.ua));
  assert.deepEqual(await copied(page, 'regex'), main.map((u) => u.regex));
  assert.deepEqual(JSON.parse(await exported(page, 'json')).user_agents, main);
  assert.equal(await exported(page, 'txt'), fs.readFileSync(path.join(SITE, 'data/user-agents.txt'), 'utf8'));
  const columns = (s) => s.split(/\r?\n/)[0];
  assert.equal(columns(await exported(page, 'csv')), columns(fs.readFileSync(path.join(SITE, 'data/user-agents.csv'), 'utf8')));
  await page.close();
});

test('search finds entries beyond the first page, and pasting a user agent matches by regex', async () => {
  const page = await open();
  await page.click('#more-next');
  const last = main[main.length - 1];
  await page.fill('#q', last.ua);
  assert.ok((await page.locator('#rows td.ua:visible').allTextContents()).includes(last.ua));
  const wild = main.find((u) => u.wildcard && u.example && !JSON.stringify([u.ua, u.notes]).includes(u.example));
  await page.fill('#q', wild.example);
  assert.ok((await page.locator('#rows td.ua').allTextContents()).includes(wild.ua));
  await page.fill('#q', '');
  assert.equal(await visible(page), Math.min(PAGE, main.length), 'a new search starts from the first page');
  await page.fill('#q', 'no such user agent anywhere');
  assert.equal(await visible(page), 0);
  assert.equal(await page.isVisible('#more'), false);
  await page.close();
});

test('every filter gives the right entries, limits exports, and survives in the link', async () => {
  const checks = {
    gen: ['hardcoded', 'dynamic', 'unknown'].map((v) => [v, (u) => u.generation === v]),
    kind: [['exact', (u) => !u.wildcard], ['wildcard', (u) => u.wildcard]],
    tool: [[main[0].tool, (u) => u.tool === main[0].tool]],
  };
  const page = await open();
  for (const [id, cases] of Object.entries(checks)) {
    for (const [value, keep] of cases) {
      await page.selectOption('#' + id, value);
      assert.deepEqual(await page.locator('#rows td.ua').allTextContents(), main.filter(keep).map((u) => u.ua), `${id}=${value}`);
    }
    await page.selectOption('#' + id, '');
  }
  await page.selectOption('#tool', main[0].tool);
  const want = await copied(page, 'all');
  const again = await open(new URL(page.url()).search);
  assert.deepEqual(await copied(again, 'all'), want);
  await page.close(); await again.close();
});

test('an opened entry shows its regex with a copy button, and every detail it has', async () => {
  const page = await open();
  const samples = [main.find((u) => u.example), main.find((u) => !u.example), main.find((u) => !u.source_url)].filter(Boolean);
  for (const u of samples) {
    await page.fill('#q', u.ua);
    const row = page.locator('#rows tr.row').nth((await page.locator('#rows td.ua').allTextContents()).indexOf(u.ua));
    await row.locator('td.ua').click();
    const detail = page.locator('#rows tr.detail');
    assert.equal(await detail.locator('.code code').textContent(), u.regex);
    await detail.getByRole('button', { name: 'Copy regex' }).click();
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), u.regex);
    const shown = Object.fromEntries(await detail.locator('dl > div').evaluateAll((d) => d.map((x) => [x.children[0].textContent, x.children[1].textContent])));
    assert.equal(shown.Example, u.example || undefined);
    assert.equal(shown.Notes, u.notes || undefined);
    assert.equal(shown['First reported'], u.first_seen || undefined);
    assert.equal(shown.Confidence?.toLowerCase(), u.confidence || undefined);
    assert.equal(shown['Seen in'], u.seen_in.map((k) => meta.seen_in_values[k]).join(', '));
    assert.equal('Source' in shown, false, 'View source covers it');
    await row.locator('td.ua').click();
  }
  assert.deepEqual(page.errors, []);
  await page.close();
});

// The same user agent as each common log format writes it.
const FORMATS = {
  'a plain list': (ua) => ua,
  'Apache or nginx': (ua) => `198.51.100.7 - - [26/Dec/2026:04:12:03 +0000] "GET /strix HTTP/1.1" 404 153 "https://example.com/ARTEX" "${ua.replace(/["\\]/g, '\\$&')}"`,
  'JSON': (ua) => JSON.stringify({ app: 'strix', request: { path: '/x', userAgent: ua } }),
  'AWS WAF': (ua) => JSON.stringify({ httpRequest: { headers: [{ name: 'Host', value: 'strix' }, { name: 'User-Agent', value: ua }] } }),
  'tab separated': (ua) => ['1766722323.1', '198.51.100.7', 'GET', '/x', ua, '404'].join('\t'),
  'key=value': (ua) => `level=info status=404 user_agent="${ua.replace(/["\\]/g, '\\$&')}" ms=12`,
  'key=value without quotes': (ua) => `status=404 user_agent=${ua} ms=12`,
  'CEF': (ua) => `CEF:0|Vendor|WAF|1|100|Blocked|5|src=198.51.100.7 requestClientApplication=${ua} act=deny`,
  'syslog with JSON': (ua) => `Dec 26 04:12:03 host waf: ${JSON.stringify({ src: '198.51.100.7', user_agent: ua })}`,
  'raw headers': (ua) => `User-Agent: ${ua}`,
};
const ORDINARY = ['Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36', 'curl/8.5.0', 'python-requests/2.32.3', 'kube-probe/1.29', 'Googlebot/2.1 (+http://www.google.com/bot.html)'];
const logCount = async (page, text) => {
  await page.fill('#log', text);
  const total = text.split('\n').filter((l) => l && l[0] !== '#').length;
  await page.waitForFunction((n) => document.querySelector('#count').textContent.includes(` of ${n} line`), total);
  return Number((await page.textContent('#count')).split(' ')[0]);
};

test('the log checker finds every listed user agent in each log format, and no ordinary ones', async () => {
  const samples = main.map((u) => (u.wildcard ? u.example : u.ua)).filter(Boolean);
  const page = await open('?tab=logs');
  assert.equal(await page.isVisible('table'), false, 'nothing listed before a log is pasted');
  for (const [name, line] of Object.entries(FORMATS)) {
    assert.equal(await logCount(page, samples.map(line).join('\n')), samples.length, name);
    assert.equal(await logCount(page, ORDINARY.map(line).concat('x').join('\r\n')), 0, `${name}, ordinary clients`);
  }
  const iis = (list) => ['#Fields: date time cs-uri-stem cs(User-Agent) sc-status', ...list.map((ua) => `2026-12-26 04:12:03 /strix ${ua.replace(/ /g, '+')} 404`)].join('\n');
  assert.equal(await logCount(page, iis(samples.filter((ua) => !ua.includes('+')))), samples.filter((ua) => !ua.includes('+')).length, 'IIS');
  assert.equal(await logCount(page, iis(ORDINARY)), 0, 'IIS, ordinary clients');
  const cloudfront = (list) => ['#Version: 1.0', '#Fields: date time c-ip cs-uri-stem cs(User-Agent) sc-status', ...list.map((ua) => ['2026-12-26', '04:12:03', '198.51.100.7', '/strix', encodeURIComponent(ua), '404'].join('\t'))].join('\n');
  assert.equal(await logCount(page, cloudfront(samples)), samples.length, 'CloudFront');
  assert.equal(await logCount(page, cloudfront(ORDINARY)), 0, 'CloudFront, ordinary clients');
  for (const [name, mark] of [['CSV', ','], ['pipes', '|']]) {
    const plain = samples.filter((ua) => !/[,|"']/.test(ua));      // a comma inside an unquoted value can't be told from a separator
    assert.equal(await logCount(page, plain.map((ua) => ['1', '198.51.100.7', ua, '404'].join(mark)).join('\n')), plain.length, name);
  }
  for (const [name, text] of [['CloudTrail', JSON.stringify({ Records: samples.map((ua) => ({ eventName: 'x', userAgent: ua })) })], ['indented JSON', JSON.stringify(samples.map((ua) => ({ userAgent: ua })), null, 2)]]) {
    await page.fill('#log', text);
    await page.waitForFunction((n) => document.querySelector('#count').textContent.startsWith(`${n} of ${n} line`), samples.length);
  }
  assert.deepEqual(page.errors, []);
  await page.close();
});

test('the supported formats tip opens, fits a phone, and closes', async () => {
  const page = await open('?tab=logs');
  await page.setViewportSize({ width: 390, height: 800 });
  assert.equal(await page.isVisible('.formats .pop'), false);
  await page.click('.formats summary');
  const box = await page.locator('.formats .pop').boundingBox();
  assert.ok(box.x >= 0 && box.x + box.width <= 390);
  await page.keyboard.press('Escape');
  assert.equal(await page.isVisible('.formats .pop'), false);
  await page.close();
});

test('the log checker counts lines per user agent, copies only what matched, and keeps logs out of the link', async () => {
  const page = await open();
  const [a, b] = main.filter((u) => !u.wildcard && u.ua.includes('/'));
  const line = FORMATS['Apache or nginx'];
  await page.click('#tab-logs');
  assert.equal(await logCount(page, [a.ua, b.ua, a.ua, ORDINARY[0]].map(line).join('\n')), 3);
  const rows = Object.fromEntries(await page.$$eval('#rows tr.row', (r) => r.map((x) => [x.querySelector('.ua').textContent, x.querySelector('.lines').textContent])));
  assert.deepEqual(rows, { [a.ua]: '2 lines', [b.ua]: '1 line' });
  assert.deepEqual((await copied(page, 'all')).sort(), [a.ua, b.ua].sort());
  assert.equal(new URL(page.url()).search, '?tab=logs');
  await page.click('#tab-list');
  assert.equal(await page.locator('#rows tr.row').count(), main.length, 'the list is unchanged');
  await page.click('#tab-logs');
  assert.equal(await page.locator('#rows tr.row').count(), 2, 'results are kept when switching tabs');
  await page.close();
});

test('the log checker also finds other versions of a listed user agent, and says so', async () => {
  const page = await open('?tab=logs');
  const listed = new Set(main.map((u) => u.ua));
  const bumped = main.filter((u) => u.regex_any && !u.wildcard && /\/\d+\.\d+/.test(u.ua))
    .map((u) => u.ua.replace(/\/\d+\.\d+(?!.*\/\d+\.\d+)/, '/987.6')).filter((ua) => !listed.has(ua));
  const fits = bumped.filter((ua) => main.some((u) => u.regex_any && new RegExp(u.regex_any.slice(4), 'i').test(ua)));
  assert.ok(fits.length > 50);
  assert.equal(await logCount(page, fits.map(FORMATS['Apache or nginx']).join('\n')), fits.length);
  const u = main.find((x) => x.ua === 'Mozilla/5.0 (compatible; RedAmon/4.7)');
  await logCount(page, [u.ua, u.ua.replace('4.7', '987.6')].join('\n'));
  assert.ok((await page.locator('#rows .lines').allTextContents()).some((t) => /other version/.test(t)));
  await page.close();
});

test('the regex switch shows and copies the any-version regex, and only appears where there is one', async () => {
  const page = await open();
  await page.click('#more-menu summary');
  await page.click('#more-all');
  const has = main.findIndex((u) => u.regex_any), not = main.findIndex((u) => !u.regex_any);
  for (const i of [Math.max(has, not), Math.min(has, not)]) await page.locator('#rows tr.row').nth(i).locator('td.ua').click();
  const block = (i) => page.locator('#rows tr.row').nth(i).locator('xpath=following-sibling::tr[1]').locator('.code');
  assert.equal(await block(has).locator('code').textContent(), main[has].regex, 'exact comes first');
  await block(has).getByRole('button', { name: 'Any version' }).click();
  assert.equal(await block(has).locator('code').textContent(), main[has].regex_any);
  await block(has).getByRole('button', { name: 'Copy regex' }).click();
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), main[has].regex_any);
  assert.equal(await block(not).locator('code').textContent(), main[not].regex);
  assert.equal(await block(not).getByRole('button', { name: 'Any version' }).count(), 0);
  assert.deepEqual(page.errors, []);
  await page.close();
});

test('the log checker offers heuristic matches separately', async () => {
  const page = await open('?tab=logs');
  assert.equal(await logCount(page, 'my-authorized-check/9\nx'), 0);
  assert.match(await page.textContent('#count'), /1 more by heuristic/);
  await page.click('#count button');
  assert.equal(await page.locator('#rows tr.row').count(), 1);
  await page.close();
});

test('heuristics stay out until they are switched on', async () => {
  const page = await open();
  await page.check('#heur');
  assert.equal(await page.locator('#rows tr.row').count(), all.length);
  await page.close();
});

test('everything fits the width of a phone', async () => {
  const page = await open();
  await page.setViewportSize({ width: 390, height: 800 });
  await page.click('#more-menu summary');
  await page.click('#more-all');
  await page.click('#rows tr.row td.ua');
  const wide = await page.evaluate(() => {
    const edge = document.querySelector('main').getBoundingClientRect().right - 24 + 1;
    return [...document.querySelectorAll('#rows tr, #rows td, footer *')].filter((e) => e.getBoundingClientRect().right > edge).map((e) => e.textContent.slice(0, 60));
  });
  assert.deepEqual(wide, []);
  await page.close();
});

test('the full list is readable without JavaScript', async () => {
  const c = await browser.newContext({ javaScriptEnabled: false });
  const page = await c.newPage();
  await page.goto(base);
  assert.equal(await visible(page), main.length);
  await c.close();
});

test('every link to a local file works', async () => {
  const page = await open();
  for (const href of await page.$$eval('footer a, link[rel=alternate]', (a) => a.map((x) => x.href))) {
    if (href.startsWith(base)) assert.equal((await page.request.get(href)).status(), 200, href);
  }
  await page.close();
});

test('a tool name opens its page, and a row still opens in place', async () => {
  const page = await open();
  await page.click('#rows tr.row td.ua');
  assert.equal(new URL(page.url()).pathname, '/');
  assert.equal(await page.locator('tr.detail').count(), 1);
  const { tool } = main[0];
  await page.click('#rows td.tool a');
  await page.waitForURL(`${base}tools/${tool}/`);
  const own = main.filter((u) => u.tool === tool);
  await page.waitForSelector('#rows tr.row button');
  assert.equal(await page.locator('#rows tr.row').count(), own.length);
  assert.equal(await page.locator('tr.detail:visible').count(), 0);
  assert.equal(await page.locator('tr.detail').count(), own.length, 'details stay in the page while closed');
  await page.click('#rows tr.row td.ua');
  assert.equal(await page.locator('tr.detail:visible').count(), 1);
  assert.deepEqual(await copied(page, 'all'), own.slice().map((u) => u.ua));
  await page.click('.crumb a');
  await page.waitForURL(base);
  assert.deepEqual(page.errors, []);
  await page.close();
});

test('every tool page fits a phone, and its links work', async () => {
  const page = await context.newPage();
  await page.setViewportSize({ width: 390, height: 800 });
  const links = new Set();
  for (const tool of new Set(main.map((u) => u.tool))) {
    await page.goto(`${base}tools/${tool}/`);
    await page.waitForSelector('#rows tr.row button');
    await page.click('#rows tr.row td.ua');
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${tool} is too wide`);
    for (const href of await page.$$eval('.crumb a, footer a', (a) => a.map((x) => x.href))) if (href.startsWith(base)) links.add(href);
  }
  for (const href of links) assert.equal((await page.request.get(href)).status(), 200, href);
  await page.close();
});

test('a tool page is readable without JavaScript', async () => {
  const c = await browser.newContext({ javaScriptEnabled: false });
  const page = await c.newPage();
  const { tool } = main.find((u) => u.notes);
  await page.goto(`${base}tools/${tool}/`);
  assert.equal(await page.locator('tr.detail:visible').count(), main.filter((u) => u.tool === tool).length);
  await c.close();
});
