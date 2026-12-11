import test from 'node:test';
import assert from 'node:assert/strict';
import { FeedLibrary, CATALOG } from '../src/feeds.mjs';

const START = Date.UTC(2026, 10, 30, 12);
const tick = () => new Promise(resolve => setImmediate(resolve));
const item = (index = 1) => `<item><title>Noticia ${index}</title><link>https://articles.example/noticia/${index}</link>
  <guid>noticia-${index}</guid><description><![CDATA[<p>Resumen español ${index}.</p>]]></description>
  <pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate></item>`;
const rss = (items = item()) => `<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>Noticias</title>${items}</channel></rss>`;
const response = (xml = rss()) => new Response(xml, { headers: { 'Content-Type': 'application/rss+xml; charset=utf-8' } });

test('catalog contains only the four verified fixed HTTPS feeds', () => {
  assert.deepEqual(CATALOG.map(source => source.id), ['rtve-politica', 'elpais', 'xataka', 'bbc-mundo']);
  for (const source of CATALOG) {
    assert.equal(new URL(source.url).protocol, 'https:');
    assert.equal(typeof source.name, 'string');
    assert.equal(typeof source.category, 'string');
    assert.equal(typeof source.default, 'boolean');
    assert.ok(Object.isFrozen(source));
  }
});

test('RSS normalizes visible Spanish text and returns at most forty entries without fetching articles', async () => {
  const calls = [];
  const special = `<item><title>Tecnología &amp; salud</title>
    <link>https://articles.example/noticia?a=1&amp;b=2</link><guid>primera</guid>
    <description><![CDATA[<p>Información <strong>útil</strong>.</p><script>oculto</script>]]></description>
    <pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate></item>`;
  const library = new FeedLibrary({ now: () => START, fetchImpl: async (url, options) => {
    calls.push({ url, options });
    return response(rss(special + Array.from({ length: 44 }, (_, index) => item(index)).join('')));
  } });
  const result = await library.load(['elpais']);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, CATALOG.find(source => source.id === 'elpais').url);
  assert.equal(calls[0].options.redirect, 'manual');
  assert.equal(calls[0].options.credentials, undefined);
  assert.equal(calls[0].options.headers.Authorization, undefined);
  assert.equal(calls[0].options.headers.Cookie, undefined);
  assert.ok(calls[0].options.signal instanceof AbortSignal);
  assert.equal(result.articles.length, 40);
  assert.equal(result.sources[0].count, 40);
  assert.equal(result.sources[0].status, 'ok');
  assert.equal(result.sources[0].error, null);
  assert.equal(result.fetched_at, new Date(START).toISOString());
  assert.deepEqual(result.articles[0], {
    title: 'Tecnología & salud', summary: 'Información útil.', url: 'https://articles.example/noticia?a=1&b=2',
    guid: 'primera', published_at: '2026-11-30T10:00:00.000Z', source: 'EL PAÍS', source_id: 'elpais',
    feed_url: CATALOG.find(source => source.id === 'elpais').url,
  });
});

test('Atom chooses the alternate article link and normalizes dates and invalid URLs', async () => {
  const atom = `<feed xmlns="http://www.w3.org/2005/Atom"><title>Noticias</title><entry>
    <id>urn:noticia:1</id><title>Una noticia</title><summary type="html">&lt;p&gt;Un resumen.&lt;/p&gt;</summary>
    <link rel="self" href="https://api.example/1"/><link rel="alternate" href="/noticia?a=1&amp;b=2"/>
    <updated>2026-11-30T12:15:00+01:00</updated></entry>
    <entry><title>Otra</title><link href="javascript:alert(1)"/><updated>invalid</updated></entry></feed>`;
  const library = new FeedLibrary({ now: () => START, fetchImpl: async () => response(atom) });
  const result = await library.load(['xataka']);
  assert.equal(result.sources[0].status, 'ok');
  assert.equal(result.articles[0].url, 'https://www.xataka.com/noticia?a=1&b=2');
  assert.equal(result.articles[0].summary, 'Un resumen.');
  assert.equal(result.articles[0].guid, 'urn:noticia:1');
  assert.equal(result.articles[0].published_at, '2026-11-30T11:15:00.000Z');
  assert.equal(result.articles[1].url, '');
  assert.equal(result.articles[1].published_at, null);
});

test('all source IDs and force are validated before any request, and duplicate IDs merge', async () => {
  let calls = 0;
  const library = new FeedLibrary({ fetchImpl: async () => { calls += 1; return response(); } });
  for (const ids of [null, undefined, 'elpais', [], [123], ['unknown'], ['https://127.0.0.1/'],
    ['elpais', 'unknown'], Array(5).fill('elpais')]) {
    await assert.rejects(() => library.load(ids), TypeError);
  }
  await assert.rejects(() => library.load(['elpais'], { force: 'true' }), TypeError);
  assert.equal(calls, 0);
  const result = await library.load(['elpais', 'elpais']);
  assert.equal(calls, 1);
  assert.equal(result.sources.length, 1);
});

test('five-minute cache and thirty-second forced refresh cooldown are enforced', async () => {
  let now = START, calls = 0;
  const library = new FeedLibrary({ now: () => now, fetchImpl: async () => { calls += 1; return response(); } });
  assert.equal((await library.load(['elpais'])).sources[0].status, 'ok');
  now += 29_999;
  assert.equal((await library.load(['elpais'], { force: true })).sources[0].status, 'cached');
  assert.equal(calls, 1);
  now += 1;
  assert.equal((await library.load(['elpais'], { force: true })).sources[0].status, 'ok');
  assert.equal(calls, 2);
  now += 299_999;
  assert.equal((await library.load(['elpais'])).sources[0].status, 'cached');
  now += 1;
  assert.equal((await library.load(['elpais'])).sources[0].status, 'ok');
  assert.equal(calls, 3);
});

test('simultaneous requests merge downloads and returned objects do not mutate the cache', async () => {
  let calls = 0, release;
  const library = new FeedLibrary({ now: () => START, fetchImpl: async () => {
    calls += 1;
    return new Promise(resolve => { release = resolve; });
  } });
  const first = library.load(['elpais']);
  const second = library.load(['elpais'], { force: true });
  await tick();
  assert.equal(calls, 1);
  release(response());
  const [a, b] = await Promise.all([first, second]);
  a.articles[0].title = 'mutated';
  a.sources[0].name = 'mutated';
  assert.equal(b.articles[0].title, 'Noticia 1');
  assert.equal(b.sources[0].name, 'EL PAÍS');
  assert.equal((await library.load(['elpais'])).articles[0].title, 'Noticia 1');
});

test('at most three public feeds download concurrently', async () => {
  const releases = [];
  let active = 0, maximum = 0;
  const library = new FeedLibrary({ fetchImpl: async () => {
    active += 1;
    maximum = Math.max(maximum, active);
    return new Promise(resolve => releases.push(() => { active -= 1; resolve(response()); }));
  } });
  const pending = library.load(CATALOG.map(source => source.id));
  await tick();
  assert.equal(releases.length, 3);
  releases[0]();
  await tick();
  assert.equal(releases.length, 4);
  releases.slice(1).forEach(release => release());
  const result = await pending;
  assert.equal(maximum, 3);
  assert.equal(result.sources.length, 4);
});

test('a failed source does not discard other sources and network details are not exposed', async () => {
  const library = new FeedLibrary({ fetchImpl: async url => {
    if (url.includes('elpais')) throw new Error('private internal diagnostic');
    return response();
  } });
  const result = await library.load(['elpais', 'bbc-mundo']);
  assert.equal(result.sources[0].status, 'error');
  assert.equal(result.sources[0].fetched_at, null);
  assert.equal(result.sources[0].count, 0);
  assert.match(result.sources[0].error, /No se pudo conectar/);
  assert.doesNotMatch(result.sources[0].error, /private internal/);
  assert.equal(result.sources[1].status, 'ok');
  assert.equal(result.articles.length, 1);
});

test('previous successful data is explicitly stale after failure and recovers after cooldown', async () => {
  let now = START, fail = false, calls = 0;
  const library = new FeedLibrary({ now: () => now, fetchImpl: async () => {
    calls += 1;
    return fail ? new Response('unavailable', { status: 503 }) : response();
  } });
  const first = await library.load(['elpais']);
  now += 300_001;
  fail = true;
  const stale = await library.load(['elpais']);
  assert.equal(stale.sources[0].status, 'stale');
  assert.match(stale.sources[0].error, /HTTP 503/);
  assert.equal(stale.sources[0].fetched_at, first.sources[0].fetched_at);
  assert.equal(stale.sources[0].checked_at, new Date(now).toISOString());
  assert.deepEqual(stale.articles, first.articles);
  now += 29_999;
  await library.load(['elpais'], { force: true });
  assert.equal(calls, 2);
  now += 1;
  fail = false;
  assert.equal((await library.load(['elpais'], { force: true })).sources[0].status, 'ok');
  assert.equal(calls, 3);
});

test('same-origin HTTPS redirects work and still identify the catalog feed', async () => {
  const calls = [];
  const library = new FeedLibrary({ fetchImpl: async url => {
    calls.push(url);
    return calls.length === 1 ? new Response('', { status: 301, headers: { Location: '/updated.xml' } }) : response();
  } });
  const result = await library.load(['bbc-mundo']);
  assert.equal(result.sources[0].status, 'ok');
  assert.equal(calls[1], 'https://feeds.bbci.co.uk/updated.xml');
  assert.equal(result.articles[0].feed_url, 'https://feeds.bbci.co.uk/mundo/rss.xml');
});

test('cross-host, HTTP, alternate-port and credential-bearing redirects are rejected without following', async () => {
  for (const location of ['https://127.0.0.1/private', 'http://feeds.bbci.co.uk/new.xml',
    'https://feeds.bbci.co.uk:444/new.xml', 'https://user:pass@feeds.bbci.co.uk/new.xml']) {
    let calls = 0;
    const library = new FeedLibrary({ fetchImpl: async () => {
      calls += 1;
      return new Response('', { status: 302, headers: { Location: location } });
    } });
    const result = await library.load(['bbc-mundo']);
    assert.equal(result.sources[0].status, 'error');
    assert.match(result.sources[0].error, /redirección/);
    assert.equal(calls, 1);
  }
});

test('redirect loops stop after three redirects', async () => {
  let calls = 0;
  const library = new FeedLibrary({ fetchImpl: async () => {
    calls += 1;
    return new Response('', { status: 302, headers: { Location: '/again.xml' } });
  } });
  const result = await library.load(['bbc-mundo']);
  assert.equal(calls, 4);
  assert.match(result.sources[0].error, /demasiadas redirecciones/);
});

test('invalid XML, non-feed XML and entity declarations return explicit per-source errors', async () => {
  for (const xml of ['<rss><channel>', '<html><body>Not RSS</body></html>',
    '<!DOCTYPE rss [<!ENTITY example "expanded">]><rss><channel/></rss>', '<!ENTITY example "expanded"><rss/>']) {
    const library = new FeedLibrary({ fetchImpl: async () => response(xml) });
    const result = await library.load(['elpais']);
    assert.equal(result.sources[0].status, 'error');
    assert.equal(result.articles.length, 0);
    assert.ok(result.sources[0].error);
  }
  const empty = await new FeedLibrary({ fetchImpl: async () => response(rss('')) }).load(['elpais']);
  assert.equal(empty.sources[0].status, 'ok');
  assert.equal(empty.sources[0].count, 0);
});

test('decoded response streams exceeding two MiB are cancelled', async () => {
  let chunk = 0, cancelled = false;
  const body = new ReadableStream({
    pull(controller) {
      controller.enqueue(new Uint8Array(chunk++ === 0 ? 2 * 1024 * 1024 : 1));
    },
    cancel() { cancelled = true; },
  });
  const library = new FeedLibrary({ fetchImpl: async () => new Response(body) });
  const result = await library.load(['elpais']);
  assert.match(result.sources[0].error, /2 MiB/);
  assert.equal(cancelled, true);
});

test('a declared oversized body is rejected before parsing', async () => {
  const library = new FeedLibrary({ fetchImpl: async () => new Response(rss(), {
    headers: { 'Content-Length': String(2 * 1024 * 1024 + 1) },
  }) });
  assert.match((await library.load(['elpais'])).sources[0].error, /2 MiB/);
});

test('the twelve-second deadline aborts an unresponsive source', async t => {
  let signal;
  t.mock.method(globalThis, 'setTimeout', (callback, delay) => {
    assert.equal(delay, 12_000);
    queueMicrotask(callback);
    return 0;
  });
  t.mock.method(globalThis, 'clearTimeout', () => {});
  const library = new FeedLibrary({ fetchImpl: async (_url, options) => {
    signal = options.signal;
    return new Promise((_, reject) => signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))));
  } });
  const result = await library.load(['elpais']);
  assert.equal(signal.aborted, true);
  assert.match(result.sources[0].error, /12 segundos/);
});

class MemoryCache {
  entries = new Map();
  async match(request) { return this.entries.get(request.url)?.clone(); }
  async put(request, value) { this.entries.set(request.url, value.clone()); }
}

test('optional shared cache contains public feed data and is reused across instances', async () => {
  const sharedCache = new MemoryCache();
  const first = new FeedLibrary({ now: () => START, sharedCache, fetchImpl: async () => response() });
  await first.load(['elpais']);
  const second = new FeedLibrary({ now: () => START + 10_000, sharedCache, fetchImpl: async () => {
    assert.fail('A fresh shared cache must not trigger a network request');
  } });
  const result = await second.load(['elpais'], { force: true });
  assert.equal(result.sources[0].status, 'cached');
  assert.equal(result.articles.length, 1);
  const stored = await [...sharedCache.entries.values()][0].clone().json();
  assert.equal(stored.sourceId, 'elpais');
  assert.equal(stored.articles.length, 1);
  assert.equal('preferences' in stored, false);
  assert.equal('user_id' in stored, false);
});

test('shared-cache failures fall back to fetching and never discard a successful result', async () => {
  const sharedCache = { async match() { throw new Error('cache unavailable'); }, async put() { throw new Error('cache unavailable'); } };
  const library = new FeedLibrary({ sharedCache, fetchImpl: async () => response() });
  const result = await library.load(['elpais']);
  assert.equal(result.sources[0].status, 'ok');
  assert.equal(result.articles.length, 1);
});
test('fetch uses the global receiver required by the deployed Worker runtime', async () => {
  const library = new FeedLibrary({fetchImpl: function (url, options) {
    assert.equal(this, globalThis);
    assert.equal('credentials' in options, false);
    return Promise.resolve(new Response('<rss version="2.0"><channel><title>Noticias</title><item><title>Ciencia</title><link>https://www.xataka.com/ciencia/prueba</link></item></channel></rss>'));
  }});
  const result = await library.load(['xataka']);
  assert.equal(result.sources[0].status, 'ok');
  assert.equal(result.articles.length, 1);
});
