/* Execute the generated HTML's own inline script in jsdom, without a browser
 * binary or a hand-built DOM. Install the pinned CI test dependency separately:
 *   npm install --prefix /tmp/fct-html-dom --ignore-scripts jsdom@31.3.0
 *   python tests/test_quote_export_v072.py /tmp/fct-html-fixtures.json
 *   NODE_PATH=/tmp/fct-html-dom/node_modules node tests/html_export_smoke.cjs /tmp/fct-html-fixtures.json
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM, VirtualConsole, requestInterceptor } = require('jsdom');

const fixtureFile = process.argv[2];
if (!fixtureFile) throw new Error('Pass the generated HTML fixtures JSON filename.');
const fixtures = JSON.parse(fs.readFileSync(fixtureFile, 'utf8'));
const documents = [];
const scriptErrors = [];
const requestedResources = [];

function openPage(html) {
  const copied = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', error => scriptErrors.push(error.message));
  const dom = new JSDOM(html, {
    url: 'https://offline.example.test/report.html',
    runScripts: 'dangerously',
    resources: {
      interceptors: [requestInterceptor(request => {
        requestedResources.push(request.url);
        return new Response('', { status: 200 });
      })],
    },
    virtualConsole,
    beforeParse(window) {
      Object.defineProperty(window, 'isSecureContext', { value: true });
      Object.defineProperty(window.navigator, 'clipboard', {
        value: { writeText: async value => copied.push(value) },
      });
    },
  });
  documents.push(dom);
  const $ = id => dom.window.document.getElementById(id);
  const input = (id, value) => {
    $(id).value = value;
    $(id).dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  };
  const change = (id, value) => {
    $(id).value = value;
    $(id).dispatchEvent(new dom.window.Event('change', { bubbles: true }));
  };
  const options = () => Array.from($('quote-select').options).map(option => option.textContent.trim());
  const visibleRows = () => Array.from(dom.window.document.querySelectorAll('#main-table tbody tr[data-search]')).filter(row => !row.hidden);
  const chooseContract = code => {
    const option = Array.from($('quote-select').options).find(item => item.textContent.includes(code));
    assert.ok(option, `No option for ${code}`);
    change('quote-select', option.value);
  };
  return { dom, $, input, change, options, visibleRows, chooseContract, copied };
}

async function main() {
  const page = openPage(fixtures.populated);
  const { $ } = page;
  assert.equal(page.options().length, 3);
  assert.equal(page.visibleRows().length, 3);
  assert.equal($('all-section'), null);
  assert.equal($('allbtn'), null);
  assert.equal($('copy-button').disabled, false);
  assert.ok(page.options().every(option => !option.includes('RB2705')));

  page.input('quote-search', '葵花籽油');
  assert.equal($('search').value, '葵花籽油');
  assert.equal(page.options().length, 1);
  assert.match(page.options()[0], /SO2705/);
  assert.equal(page.visibleRows().length, 1);
  assert.match(page.visibleRows()[0].textContent, /SO2705/);
  assert.equal($('quote-open').textContent, '98.49');
  assert.match($('customer-text').textContent, /SO2705/);
  $('copy-button').click();
  await Promise.resolve();
  assert.equal(page.copied.length, 1);
  assert.match(page.copied[0], /SO2705/);

  for (const query of ['sO', 'ＳＯ　２７０５', '葵花籽油   so']) {
    page.input('quote-search', query);
    assert.equal($('search').value, query);
    assert.equal(page.options().length, 1);
    assert.match(page.options()[0], /SO2705/);
    assert.equal($('quote-open').textContent, '98.49');
  }

  page.input('search', ' ｍ ２７０１ ');
  assert.equal($('quote-search').value, ' ｍ ２７０１ ');
  assert.equal(page.options().length, 1);
  assert.match(page.options()[0], /M2701/);
  assert.equal($('quote-open').textContent, '7.50');

  page.input('search', '');
  assert.equal($('quote-search').value, '');
  assert.equal(page.options().length, 3);
  assert.match($('quote-select').selectedOptions[0].textContent, /M2701/);
  page.chooseContract('RB2701');
  assert.equal($('quote-open').textContent, '15.20');
  page.input('quote-search', '螺纹钢 rb');
  assert.equal(page.options().length, 1);
  assert.match($('quote-select').selectedOptions[0].textContent, /RB2701/);

  page.input('search', '不存在的品种 [');
  assert.equal($('quote-search').value, '不存在的品种 [');
  assert.equal($('quote-select').disabled, true);
  assert.equal($('copy-button').disabled, true);
  assert.equal(page.visibleRows().length, 0);
  assert.equal($('filtered-empty').hidden, false);
  for (const identifier of ['quote-open', 'quote-exchange', 'quote-close-y', 'quote-close-t', 'quote-margin', 'quote-price']) {
    assert.equal($(identifier).textContent, '—', `Stale amount in ${identifier}`);
  }
  assert.doesNotMatch($('customer-text').textContent, /RB2701|SO2705|M2701|15\.20/);
  $('copy-button').click();
  await Promise.resolve();
  assert.equal(page.copied.length, 1, 'An empty result must not copy the previous quote.');

  page.input('quote-search', '');
  assert.equal(page.options().length, 3);
  assert.equal($('quote-select').disabled, false);
  assert.equal($('copy-button').disabled, false);
  assert.equal($('filtered-empty').hidden, true);
  assert.match($('quote-select').selectedOptions[0].textContent, /RB2701/);

  page.change('market', 'DCE');
  assert.equal(page.options().length, 1);
  assert.match(page.options()[0], /M2701/);
  assert.equal(page.visibleRows().length, 1);
  page.input('quote-search', 'SO2705');
  assert.equal($('market').value, 'DCE');
  assert.equal($('quote-select').disabled, true);
  assert.equal($('copy-button').disabled, true);
  assert.equal(page.visibleRows().length, 0);
  page.change('market', '');
  assert.match(page.options()[0], /SO2705/);
  assert.equal($('quote-open').textContent, '98.49');

  // Text from a source must never become executable HTML, including when JS
  // rebuilds the contract dropdown after searching or clears the search again.
  const unsafe = openPage(fixtures.unsafe);
  assert.equal(unsafe.dom.window.__exportInjected, undefined);
  assert.equal(unsafe.dom.window.document.querySelector('img'), null);
  unsafe.input('quote-search', 'RB2701');
  assert.equal(unsafe.$('customer-text').textContent, fixtures.injection);
  assert.equal(unsafe.dom.window.__exportInjected, undefined);
  assert.equal(unsafe.dom.window.document.querySelector('img'), null);

  const empty = openPage(fixtures.empty);
  assert.equal(empty.$('quote-select').disabled, true);
  assert.equal(empty.$('copy-button').disabled, true);
  assert.equal(empty.$('quote-open').textContent, '—');
  assert.equal(empty.visibleRows().length, 0);
  empty.input('quote-search', 'RB2701');
  empty.input('search', '');
  assert.equal(empty.$('quote-select').disabled, true);
  assert.equal(empty.$('copy-button').disabled, true);
  assert.equal(empty.visibleRows().length, 0);
  empty.$('copy-button').click();
  assert.equal(empty.copied.length, 0);

  const unknown = openPage(fixtures.unknown);
  assert.equal(unknown.options().length, 3);
  assert.equal(unknown.$('quote-select').disabled, false);
  assert.equal(unknown.$('copy-button').disabled, true);
  unknown.chooseContract('SO2705');
  assert.equal(unknown.$('quote-open').textContent, '—');
  assert.equal(unknown.$('copy-button').disabled, true);

  const boundary = openPage(fixtures.field_boundary);
  boundary.input('quote-search', 'rb');
  assert.deepEqual(boundary.options(), ['螺纹钢 · RB2701']);
  assert.equal(boundary.visibleRows().length, 1);
  assert.match(boundary.visibleRows()[0].textContent, /RB2701/);

  assert.deepEqual(scriptErrors, [], 'The real inline JavaScript raised errors.');
  assert.deepEqual(requestedResources, [], 'The exported HTML attempted network access.');
  console.log(JSON.stringify({
    result: 'PASS',
    generated_pages: documents.length,
    cases: [
      'main-only payload and controls', 'Chinese/code/contract search',
      'NFKC/case/whitespace normalization', 'two-way search synchronization',
      'stable selection and clear recovery', 'empty-results clear and disable copy',
      'market filter', 'empty-main no fallback', 'unquoted fees disable copy',
      'source text remains inert', 'code search respects field boundaries', 'zero external requests',
    ],
  }));
}

main().finally(() => documents.forEach(dom => dom.window.close())).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
