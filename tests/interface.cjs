// Bridge real browser requests into FastAPI TestClient without a listening port.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');

async function check(browser, bridge, width, height) {
  const page = await browser.newPage({viewport:{width,height}, reducedMotion:'reduce'});
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const at = selector => page.locator(selector);
  const done = () => at('#message:not([readonly])').waitFor();
  async function ask(text) {
    await at('#message').fill(text);
    await at('#message').press('Enter');
    await done();
  }
  async function click(selector) {
    await at(selector).click();
    await done();
  }
  let connections = 0;
  await page.addInitScript(() => {
    window.SpeechRecognition = class {
      start() {
        if (window.allowVoice) this.onresult({results:[[{transcript:'yes'}]]});
        else this.onerror({error:'not-allowed'});
        this.onend();
      }
    };
    window.speechSynthesis.speak = utterance => { window.spoken = utterance.text; };
  });
  await page.route('https://testserver/**', async route => {
    const request = route.request();
    if (request.url().includes('/api/genie/status?')) {
      assert(request.headers().authorization.startsWith('Bearer '));
      if (++connections === 1) return route.abort();
      return route.fulfill({contentType:'text/event-stream',
        body:'data: {"status":"DELIVERED","minutes":0}\n\n'});
    }
    if (request.url().endsWith('favicon.ico')) return route.fulfill({status:204});
    const result = await bridge({method:request.method(), path:new URL(request.url()).pathname,
      headers:request.headers(), body:request.postData()});
    await route.fulfill(result);
  });
  await page.goto('https://testserver/genie',{timeout:60000});
  await page.evaluate(() => {
    window.shifts = 0;
    new PerformanceObserver(entries => {
      for (const item of entries.getEntries()) if (!item.hadRecentInput) window.shifts += item.value;
    }).observe({type:'layout-shift', buffered:true});
  });
  if (process.env.UI_CAPTURE) await page.screenshot({path:process.env.UI_CAPTURE + width + '.png'});
  await page.keyboard.press('Tab');
  assert(await at('#settings:focus').count());
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');
  assert(await at('#settings:focus').count());
  await at('#mic').click();
  assert.match(await at('#audio').textContent(), /unavailable/);
  await at('#speaker').click();
  if (width === 360) {
    await ask('dosa 500 ke andar bina moongfali');
    await click('[data-ask="show alternatives"]');
    assert.equal(await at('#amount').textContent(), '₹0');
    await click('[data-ask="choose 1"]');
  } else {
    await ask('rice 500 ke andar bina moongfali');
  }
  assert.match(await page.evaluate(() => window.spoken), /Reply yes/);
  await page.evaluate(() => {window.allowVoice = true;});
  await at('#mic').click();
  assert.equal(await at('#message').inputValue(), 'yes');
  assert.equal(await at('[data-ask="yes"]').count(), 1);
  await at('#message').fill('');
  assert.equal(await at('#amount').textContent(), '₹150');
  assert(await at('#message:focus').count());
  const plus = '[aria-label="Increase quantity"]';
  await click(plus);
  assert.equal(await at('#amount').textContent(), '₹300');
  await click(plus);
  await click(plus);
  assert.match(await at('#log').textContent(), /above/);
  assert.equal(await at('#amount').textContent(), '₹450');
  assert.equal(await at('[data-ask="yes"]').count(), 0);
  await at('#cart strong').first().evaluate(node => {node.textContent = 'Dosa'.repeat(55);});
  assert(await page.evaluate(() => [document.documentElement, ...document.querySelectorAll('#cart, #thread, #chat')]
    .every(node => node.scrollWidth <= node.clientWidth + 1)));
  await click('#preview');
  await click('[data-ask="no"]');
  await click('#preview');
  assert.equal(await at('[data-ask="yes"]').count(), 1);
  await at('#settings').click();
  await at('[name="city"]').selectOption('Mumbai');
  assert.equal(await at('[name="lat"]').inputValue(), '19.05897');
  assert.equal(await at('[name="lon"]').inputValue(), '72.87822');
  await click('#profile .primary');
  assert.equal(await at('#city').textContent(), 'Mumbai');
  assert.match(await at('#prefs').textContent(), /Vegetarian.*500.*peanut/);
  assert.equal(await at('#amount').textContent(), '₹0');
  assert.equal(await at('[data-ask="yes"]').count(), 0);
  await ask('yes');
  assert.equal(await at('.tool').getByText('place order').count(), 0);
  await at('#settings').click();
  await at('[name="city"]').selectOption('Bengaluru');
  await at('[name="budget"]').fill('5000');
  await click('#profile .primary');
  await ask('order 15 rice');
  const yes = '[data-ask="yes"]';
  await click(yes);
  assert.match(await at(yes).textContent(), /Confirm again/);
  assert.equal(await at('#amount').textContent(), '₹2,250');
  await click(yes);
  assert.equal(await at('#amount').textContent(), '₹0');
  assert.match(await at('#log').textContent(), /placed for/);
  await at('#delivery').getByText(/delivered/).waitFor();
  assert.equal(connections, 2);
  assert.equal(await at('.tool').getByText('place order').count(), 2);
  assert.deepEqual(errors, []);
  console.log(width, 'passed, observed CLS', await page.evaluate(() => window.shifts));
  await page.close();
}

(async () => {
  const browser = await chromium.launch({executablePath:process.env.CHROME_PATH});
  const child = spawn('python',['-m','tests.browser_fixture'],{stdio:['pipe','pipe','inherit']});
  const exit = once(child, 'exit');
  const lines = createInterface({input:child.stdout})[Symbol.asyncIterator]();
  async function bridge(data) {
    child.stdin.write(JSON.stringify(data) + '\n');
    return JSON.parse((await lines.next()).value);
  }
  try {
    for (const size of [[1366,768],[768,1024],[360,740],[320,568]]) await check(browser,bridge,...size);
  } finally {
    child.stdin.end();
    await browser.close();
    assert.equal((await exit)[0], 0);
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
