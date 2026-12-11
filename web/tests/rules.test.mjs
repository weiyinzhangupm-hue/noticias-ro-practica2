import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { webcrypto } from 'node:crypto';
import { plainText, parseKeywords, scoreArticle, canonicalUrl, articleKey, evaluateSnapshot } from '../src/rules.mjs';

if (!globalThis.crypto) globalThis.crypto = webcrypto;
const parity = JSON.parse(await readFile(new URL('./fixtures/rules-parity.json', import.meta.url), 'utf8'));

test('reference fixtures were generated from the bundled Python implementation', () => {
  assert.equal(parity.generated, true, 'Ejecutar primero scripts/generate-parity.py con Python.');
  assert.match(parity.reference_sha256 ?? '', /^[a-f0-9]{64}$/u);
});

for (const [name, functionName] of [
  ['plain_text', plainText], ['parse_keywords', parseKeywords], ['scores', scoreArticle], ['canonical_urls', canonicalUrl],
]) {
  test(`Python parity: ${name}`, () => {
    for (const fixture of parity[name]) {
      if (fixture.error) assert.throws(() => functionName(...fixture.input));
      else assert.deepEqual(functionName(...fixture.input), fixture.expected, JSON.stringify(fixture.input));
    }
  });
}

test('Python parity: article SHA-256 identities', async () => {
  for (const fixture of parity.article_keys) {
    if (fixture.error) await assert.rejects(() => articleKey(...fixture.input));
    else assert.equal(await articleKey(...fixture.input), fixture.expected, JSON.stringify(fixture.input));
  }
});

test('every generated Python casefold equivalence deduplicates as one keyword', () => {
  assert.ok(parity.casefold_pairs.length > 1000);
  for (const [character, folded] of parity.casefold_pairs) {
    assert.deepEqual(parseKeywords(`${character},${folded}`), [character], `U+${character.codePointAt(0).toString(16)}`);
  }
});

const settings = { keywords: 'AI, security', excluded: 'sponsored', digest_time: '20:00', timezone: 'Europe/Paris', clock_time: '20:00' };
const item = (id, changes = {}) => ({
  title: `AI noticia ${id}`, summary: 'Una noticia de prueba.', url: `https://example.test/news?id=${id}`,
  guid: id, published_at: '2026-11-30T10:00:00Z', source: 'Fuente A', source_id: 'a',
  feed_url: 'https://example.test/feed/a', ...changes,
});
const snapshot = articles => ({
  fetched_at: '2026-11-30T12:00:00Z', sources: [{ id: 'a', name: 'Fuente A' }, { id: 'b', name: 'Fuente B' }], articles,
});

test('keyword limits, exclusions and repeated matches retain the Python scoring contract', () => {
  assert.equal(scoreArticle('AI AI AI', 'AI security security', ['AI', 'ai', 'security'], []).score, 4);
  assert.equal(scoreArticle('AI patrocinado', '', ['AI'], ['patrocinado']).accepted, false);
  assert.equal(scoreArticle('training and mail', '', ['AI'], []).accepted, false);
  assert.equal(scoreArticle('ニューステスト AIテスト', '', ['ニュース', 'AI'], []).score, 6);
  assert.deepEqual(parseKeywords(' Clear '), []);
  assert.throws(() => parseKeywords('x'.repeat(61)));
  assert.throws(() => parseKeywords(Array.from({ length: 21 }, (_, index) => `palabra${index}`).join(',')));
});

test('semantic query parameters, ordering and fragments are preserved', async () => {
  const original = 'https://EXAMPLE.test/News?id=1&ref=home&tag=a&tag=b&q=a%20b&utm_source=demo#/story';
  assert.equal(canonicalUrl(original), 'https://example.test/News?id=1&ref=home&tag=a&tag=b&q=a%20b#/story');
  assert.notEqual(await articleKey('https://example.test/?id=1', '', ''), await articleKey('https://example.test/?id=2', '', ''));
  assert.notEqual(await articleKey('https://example.test/#/1', '', ''), await articleKey('https://example.test/#/2', '', ''));
});

test('unique news merges source attribution and extra occurrences before filtering and statistics', async () => {
  const data = snapshot([
    item('same', { url: 'https://example.test/story?utm_source=a' }),
    item('duplicate', { url: 'https://example.test/story?fbclid=b', source: 'Fuente B', source_id: 'b' }),
    item('again', { url: 'https://example.test/story?utm_medium=c' }),
    item('blocked', { title: 'AI sponsored item' }),
    item('other', { title: 'Música en el campus' }),
  ]);
  const result = await evaluateSnapshot(settings, data);
  assert.deepEqual(result.stats.totals, { collected: 3, matched: 1, filtered: 2, pending: 1, sent: 0, unknown: 0 });
  assert.equal(result.dataset.duplicate_count, 2);
  assert.equal(result.dataset.raw_count, 5);
  assert.equal(result.dataset.unique_count, 3);
  assert.equal(result.dataset.source_count, 2);
  const accepted = result.articles.find(article => article.accepted);
  assert.deepEqual(accepted.sources, ['Fuente A', 'Fuente B']);
  assert.equal(accepted.duplicate_count, 2);
  assert.equal(accepted.url, 'https://example.test/story?utm_source=a');
  assert.deepEqual(result.stats.by_source, { 'Fuente A': 3, 'Fuente B': 1 });
  assert.deepEqual(result.stats.by_keyword, { AI: 1 });
  assert.match(accepted.reasons[0], /^Título:/u);
  assert.ok(result.articles.find(article => article.title.includes('sponsored')).reasons[0].startsWith('Excluida por:'));
});

test('no match and empty captures return an honest empty result', async () => {
  for (const data of [snapshot([item('unmatched')]), snapshot([])]) {
    const result = await evaluateSnapshot({ ...settings, keywords: 'astronomía' }, data, { simulate: true });
    assert.equal(result.stats.totals.matched, 0);
    assert.equal(result.schedule.status, 'empty');
    assert.equal(result.schedule.delivery_count, 0);
    assert.equal(result.schedule.duplicate_prevented, null);
    assert.deepEqual(result.messages, []);
    assert.match(result.preview_html, /No hay noticias/u);
  }
});

test('sort evaluates all articles before choosing at most ten and respects score then publication date', async () => {
  const articles = Array.from({ length: 14 }, (_, index) => item(String(index), { title: `AI breve ${index}`, summary: '' }));
  articles.push(item('best', { title: 'AI security noticia destacada', published_at: '2026-11-29T10:00:00Z', summary: '' }));
  articles.push(item('recent', { title: 'AI noticia reciente', published_at: '2026-11-30T11:00:00Z', summary: '' }));
  const result = await evaluateSnapshot(settings, snapshot(articles), { simulate: true });
  assert.equal(result.stats.totals.collected, 16);
  assert.equal(result.stats.totals.matched, 16);
  assert.equal(result.articles[0].guid, 'best');
  assert.equal(result.articles[1].guid, 'recent');
  assert.ok(result.stats.totals.sent > 0 && result.stats.totals.sent <= 10);
  assert.equal(result.stats.totals.pending, 16 - result.stats.totals.sent);
  assert.equal(result.messages.length, 1);
  assert.ok(result.messages[0].html.length <= 3700);
  assert.match(result.messages[0].html, /Simulación en el navegador/u);
});

test('HTML is escaped and emoji never exceed the UTF-16 message budget', async () => {
  const articles = Array.from({ length: 12 }, (_, index) => item(String(index), {
    title: `AI &lt;img src=x&gt; ${'😀'.repeat(200)}`,
    summary: '&lt;script&gt;contenido&lt;/script&gt;' + '😀'.repeat(200),
    source: `<span>Fuente &amp; ${'😀'.repeat(80)}</span>`,
  }));
  const result = await evaluateSnapshot(settings, snapshot(articles), { simulate: true });
  assert.ok(result.preview_html.length <= 3700);
  assert.ok(result.messages[0].html.length <= 3700);
  assert.ok(!result.messages[0].html.includes('<img'));
  assert.ok(!result.messages[0].html.includes('<script>'));
  assert.equal(plainText('<script>AI</script><p>Contenido visible</p>'), 'Contenido visible');
});

test('each call is independent, a future time waits, and simulation never claims persistent deduplication', async () => {
  const data = snapshot([item('one')]);
  const waiting = await evaluateSnapshot({ ...settings, clock_time: '19:59' }, data, { simulate: true });
  assert.equal(waiting.schedule.status, 'waiting');
  assert.equal(waiting.schedule.minutes_until, 1);
  assert.equal(waiting.stats.totals.sent, 0);
  const first = await evaluateSnapshot(settings, data, { simulate: true });
  const preview = await evaluateSnapshot(settings, data);
  const second = await evaluateSnapshot(settings, data, { simulate: true });
  assert.deepEqual(first, second);
  assert.equal(preview.stats.totals.sent, 0);
  assert.equal(preview.stats.totals.pending, 1);
  assert.equal(first.schedule.duplicate_prevented, null);
  assert.match(first.simulation_note, /No se guarda una cola persistente/u);
});

test('the date is localized from the capture timestamp and only supported time zones are accepted', async () => {
  const data = { ...snapshot([]), fetched_at: '2026-11-30T23:30:00Z' };
  const paris = await evaluateSnapshot(settings, data);
  const madrid = await evaluateSnapshot({ ...settings, timezone: 'Europe/Madrid' }, data);
  const utc = await evaluateSnapshot({ ...settings, timezone: 'UTC' }, data);
  assert.equal(paris.dataset.date, '2026-12-01');
  assert.equal(madrid.dataset.date, '2026-12-01');
  assert.equal(utc.dataset.date, '2026-11-30');
  for (const change of [{ timezone: 'America/New_York' }, { digest_time: '25:00' }, { simulate: 'true' }, { keywords: [] }]) {
    await assert.rejects(() => evaluateSnapshot({ ...settings, ...change }, data));
  }
});
