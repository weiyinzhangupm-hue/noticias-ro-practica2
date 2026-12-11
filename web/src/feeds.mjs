/** Public Spanish RSS only: no arbitrary URLs, credentials or article-page fetches. */
import { XMLParser, XMLValidator } from 'fast-xml-parser';
import { plainText } from './rules.mjs';

export const CATALOG = Object.freeze([
  { id: 'rtve-politica', name: 'RTVE Noticias', url: 'https://www.rtve.es/api/tematicas/1161/noticias.rss', category: 'Política', default: true },
  { id: 'elpais', name: 'EL PAÍS', url: 'https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/portada', category: 'Actualidad', default: true },
  { id: 'xataka', name: 'Xataka', url: 'https://www.xataka.com/feedburner.xml', category: 'Tecnología', default: true },
  { id: 'bbc-mundo', name: 'BBC News Mundo', url: 'https://feeds.bbci.co.uk/mundo/rss.xml', category: 'Internacional', default: true },
].map(Object.freeze));

const BY_ID = new Map(CATALOG.map(source => [source.id, source]));
const TTL_MS = 5 * 60 * 1000;
const COOLDOWN_MS = 30 * 1000;
const TIMEOUT_MS = 12 * 1000;
const MAX_BYTES = 2 * 1024 * 1024;
const MAX_ITEMS = 40;
const MAX_REDIRECTS = 3;
const REDIRECTS = new Set([301, 302, 303, 307, 308]);
const CACHE_VERSION = 1;

class FeedError extends Error {}

function validateIds(sourceIds) {
  if (!Array.isArray(sourceIds) || sourceIds.length < 1 || sourceIds.length > CATALOG.length) {
    throw new TypeError(`Selecciona entre 1 y ${CATALOG.length} medios de la lista.`);
  }
  for (const id of sourceIds) {
    if (typeof id !== 'string' || !BY_ID.has(id)) {
      throw new TypeError('Hay un medio desconocido. Solo se permiten las fuentes de la lista.');
    }
  }
  return [...new Set(sourceIds)];
}

function asArray(value) {
  return value == null ? [] : Array.isArray(value) ? value : [value];
}

function text(value) {
  if (value == null) return '';
  if (typeof value !== 'object') return String(value);
  if (Array.isArray(value)) return value.map(text).join(' ');
  return Object.entries(value).filter(([key]) => !key.startsWith('@_')).map(([, item]) => text(item)).join(' ');
}

function safeLink(value, base) {
  const raw = plainText(text(value)).trim();
  if (!raw || /\s/.test(raw) || raw.length > 4096) return '';
  try {
    const url = new URL(raw, base);
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : '';
  } catch { return ''; }
}

function publicationDate(item) {
  const raw = text(item.pubDate || item.published || item.updated || item.date).trim();
  const milliseconds = Date.parse(raw);
  return Number.isFinite(milliseconds) ? new Date(milliseconds).toISOString() : null;
}

function normalizeEntry(item, source, atom) {
  let link = item.link;
  if (atom) {
    const links = asArray(item.link);
    link = links.find(value => value && typeof value === 'object'
      && (!value['@_rel'] || value['@_rel'] === 'alternate'))?.['@_href'] || '';
  }
  const guid = plainText(text(item.guid || item.id)).trim().slice(0, 2048);
  const url = safeLink(link, source.url) || (/^https?:\/\//i.test(guid) ? safeLink(guid, source.url) : '');
  return {
    title: plainText(text(item.title)).trim().slice(0, 1000) || 'Sin título',
    summary: plainText(text(item.description || item.summary || item.content || item.encoded)).trim().slice(0, 12000),
    url, guid, published_at: publicationDate(item), source: source.name,
    source_id: source.id, feed_url: source.url,
  };
}

function parseFeed(xml, source) {
  if (/<!\s*(?:DOCTYPE|ENTITY)\b/i.test(xml)) {
    throw new FeedError('El RSS contiene declaraciones XML no permitidas.');
  }
  if (XMLValidator.validate(xml) !== true) {
    throw new FeedError('El medio no devolvió un RSS o Atom válido.');
  }
  const parser = new XMLParser({
    ignoreAttributes: false, attributeNamePrefix: '@_', textNodeName: '#text',
    parseTagValue: false, parseAttributeValue: false, trimValues: false,
    // XML escaping is decoded before stripping embedded HTML. DTD/entity
    // declarations are rejected above, so only built-in escapes are available.
    removeNSPrefix: true, processEntities: true,
  });
  let parsed;
  try { parsed = parser.parse(xml); }
  catch { throw new FeedError('No se pudo interpretar el RSS de este medio.'); }
  let entries, atom = false;
  if (parsed.rss && typeof parsed.rss === 'object' && Object.hasOwn(parsed.rss, 'channel')) {
    entries = asArray(asArray(parsed.rss.channel)[0]?.item);
  } else if (Object.hasOwn(parsed, 'feed')) {
    entries = asArray(parsed.feed?.entry);
    atom = true;
  } else {
    throw new FeedError('La respuesta del medio no es un canal RSS o Atom.');
  }
  return entries.filter(item => item && typeof item === 'object').slice(0, MAX_ITEMS)
    .map(item => normalizeEntry(item, source, atom));
}

async function cancelBody(response) {
  try { await response.body?.cancel(); } catch { /* Already closed or aborted. */ }
}

async function readLimited(response) {
  const declared = Number(response.headers.get('content-length'));
  if (Number.isFinite(declared) && declared > MAX_BYTES) {
    await cancelBody(response);
    throw new FeedError('El RSS supera el límite de 2 MiB.');
  }
  if (!response.body) return '';
  const reader = response.body.getReader();
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > MAX_BYTES) {
        await reader.cancel();
        throw new FeedError('El RSS supera el límite de 2 MiB.');
      }
      chunks.push(value);
    }
  } finally { reader.releaseLock(); }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
  return new TextDecoder('utf-8').decode(bytes);
}

function publicError(error) {
  if (error instanceof FeedError) return error.message;
  if (error?.name === 'AbortError' || error?.name === 'TimeoutError') {
    return 'El medio tardó más de 12 segundos en responder.';
  }
  return 'No se pudo conectar con este medio. Inténtalo de nuevo más tarde.';
}

function cloneArticles(articles) { return articles.map(article => ({ ...article })); }

/** Cache entries contain public RSS data only. Reuse an instance per Worker isolate. */
export class FeedLibrary {
  constructor({ fetchImpl = globalThis.fetch, now = () => Date.now(), sharedCache = null } = {}) {
    if (typeof fetchImpl !== 'function' || typeof now !== 'function') {
      throw new TypeError('La configuración de la biblioteca RSS no es válida.');
    }
    // Workers binds fetch to its global scope; calling an unbound reference as
    // this.fetchImpl would use FeedLibrary as the receiver and throw there.
    this.fetchImpl = fetchImpl.bind(globalThis);
    this.now = now;
    this.sharedCache = sharedCache;
    this.cache = new Map();
    this.inflight = new Map();
    this.active = 0;
    this.waiters = [];
  }

  async load(sourceIds, { force = false } = {}) {
    const ids = validateIds(sourceIds);
    if (typeof force !== 'boolean') throw new TypeError('La opción de actualizar debe ser true o false.');
    const results = await Promise.all(ids.map(id => this._loadSource(BY_ID.get(id), force)));
    return {
      fetched_at: new Date(this.now()).toISOString(),
      sources: results.map(result => ({ ...result.source })),
      articles: results.flatMap(result => cloneArticles(result.articles)),
    };
  }

  _loadSource(source, force) {
    if (this.inflight.has(source.id)) return this.inflight.get(source.id);
    const pending = this._loadWithCache(source, force).finally(() => this.inflight.delete(source.id));
    this.inflight.set(source.id, pending);
    return pending;
  }

  async _loadWithCache(source, force) {
    let cached = this.cache.get(source.id);
    if (!cached) {
      cached = await this._readShared(source);
      if (cached) this.cache.set(source.id, cached);
    }
    const now = this.now();
    const cooling = cached && now - cached.checkedAt < COOLDOWN_MS;
    const fresh = cached && cached.fetchedAt !== null && !cached.error && now - cached.fetchedAt < TTL_MS;
    if (cooling || (!force && fresh)) return this._result(source, cached, 'cached');
    return this._withPermit(async () => {
      let next;
      try {
        const articles = await this._fetchArticles(source);
        const checkedAt = this.now();
        next = { articles, fetchedAt: checkedAt, checkedAt, error: null };
      } catch (error) {
        console.warn('RSS source failed', source.id, error?.name, error?.message);
        next = { articles: cached?.articles || [], fetchedAt: cached?.fetchedAt ?? null,
          checkedAt: this.now(), error: publicError(error) };
      }
      this.cache.set(source.id, next);
      await this._writeShared(source, next);
      return this._result(source, next, 'ok');
    });
  }

  _result(source, cached, successStatus) {
    const status = cached.error ? (cached.fetchedAt === null ? 'error' : 'stale') : successStatus;
    return {
      source: { id: source.id, name: source.name, url: source.url, category: source.category, status,
        fetched_at: cached.fetchedAt === null ? null : new Date(cached.fetchedAt).toISOString(),
        checked_at: new Date(cached.checkedAt).toISOString(), error: cached.error, count: cached.articles.length },
      articles: cached.articles,
    };
  }

  async _withPermit(callback) {
    if (this.active >= 3) await new Promise(resolve => this.waiters.push(resolve));
    else this.active += 1;
    try { return await callback(); }
    finally {
      const next = this.waiters.shift();
      if (next) next();
      else this.active -= 1;
    }
  }

  async _fetchArticles(source) {
    const controller = new AbortController();
    let timer;
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => {
        controller.abort();
        reject(new FeedError('El medio tardó más de 12 segundos en responder.'));
      }, TIMEOUT_MS);
    });
    try { return await Promise.race([this._download(source, controller.signal), timeout]); }
    finally { clearTimeout(timer); }
  }

  async _download(source, signal) {
    let url = new URL(source.url);
    const origin = url.origin;
    for (let redirects = 0; redirects <= MAX_REDIRECTS; redirects += 1) {
      const response = await this.fetchImpl(url.href, {
        // Server-side fetch has no browser cookie jar. Workers does not
        // implement the browser-only credentials RequestInit property.
        signal, redirect: 'manual',
        headers: {
          Accept: 'application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9',
          'User-Agent': 'Noticias-Lab/1.0 (lector educativo de RSS)',
        },
      });
      if (REDIRECTS.has(response.status)) {
        const location = response.headers.get('location');
        await cancelBody(response);
        let target;
        try { target = new URL(location || '', url); }
        catch { throw new FeedError('El medio devolvió una redirección no válida.'); }
        if (!location || target.protocol !== 'https:' || target.origin !== origin || target.username || target.password) {
          throw new FeedError('Se rechazó una redirección fuera del dominio HTTPS autorizado.');
        }
        if (redirects === MAX_REDIRECTS) throw new FeedError('El medio devolvió demasiadas redirecciones.');
        url = target;
        continue;
      }
      if (!response.ok) {
        await cancelBody(response);
        throw new FeedError(`El medio respondió con un error HTTP ${response.status}.`);
      }
      return parseFeed(await readLimited(response), source);
    }
    throw new FeedError('El medio devolvió demasiadas redirecciones.');
  }

  _sharedKey(source) {
    // This reserved hostname is a cache key only; it is never passed to fetch.
    return new Request(`https://public-rss-cache.invalid/noticias-lab/v${CACHE_VERSION}/${source.id}`);
  }

  async _readShared(source) {
    if (!this.sharedCache) return null;
    try {
      const response = await this.sharedCache.match(this._sharedKey(source));
      if (!response) return null;
      const entry = await response.json();
      const validArticle = article => article && ['title', 'summary', 'url', 'guid', 'source', 'source_id', 'feed_url']
        .every(field => typeof article[field] === 'string')
        && article.source_id === source.id && article.feed_url === source.url
        && article.title.length <= 1000 && article.summary.length <= 12000
        && (article.published_at === null || (typeof article.published_at === 'string' && Number.isFinite(Date.parse(article.published_at))));
      if (entry.version !== CACHE_VERSION || entry.sourceId !== source.id
        || !Number.isFinite(entry.checkedAt) || entry.checkedAt > this.now() + 60_000
        || (entry.fetchedAt !== null && (!Number.isFinite(entry.fetchedAt) || entry.fetchedAt > entry.checkedAt))
        || !(entry.error === null || typeof entry.error === 'string')
        || !Array.isArray(entry.articles) || entry.articles.length > MAX_ITEMS || !entry.articles.every(validArticle)) return null;
      if (this.now() - entry.checkedAt >= 86_400_000) return null;
      return { articles: cloneArticles(entry.articles), fetchedAt: entry.fetchedAt, checkedAt: entry.checkedAt, error: entry.error };
    } catch { return null; }
  }

  async _writeShared(source, entry) {
    if (!this.sharedCache) return;
    try {
      await this.sharedCache.put(this._sharedKey(source), new Response(JSON.stringify({
        version: CACHE_VERSION, sourceId: source.id, ...entry,
      }), { headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'public, max-age=86400' } }));
    } catch { /* The in-memory cache and feed result remain available. */ }
  }
}
