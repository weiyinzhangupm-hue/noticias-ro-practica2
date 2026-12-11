import { CATALOG, FeedLibrary } from './feeds.mjs';
import { html, css, app, logic, sourceArchive } from 'virtual:assets';

const HEADERS = {
  'Cache-Control': 'no-store',
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'",
};
const json = (value, status = 200) => new Response(JSON.stringify(value), {
  status, headers: { ...HEADERS, 'Content-Type': 'application/json; charset=utf-8' },
});

export function createWorker({ library = null } = {}) {
  let feedLibrary = library;
  return {
    async fetch(request, env, ctx) {
      const url = new URL(request.url);
      if (!['GET', 'HEAD', 'POST'].includes(request.method)) return json({error: 'Método no permitido.'}, 405);
      if (request.method === 'POST') {
        const origin = request.headers.get('Origin');
        if ((origin && origin !== url.origin) || request.headers.get('Sec-Fetch-Site') === 'cross-site') {
          return json({error: 'Abre esta página para consultar las fuentes RSS.'}, 403);
        }
        if (url.pathname !== '/api/feeds') return json({error: 'Ruta no encontrada.'}, 404);
        if (!request.headers.get('Content-Type')?.toLowerCase().startsWith('application/json')) {
          return json({error: 'La solicitud debe estar en formato JSON.'}, 415);
        }
        if (Number(request.headers.get('Content-Length') || 0) > 8192) return json({error: 'Solicitud demasiado grande.'}, 413);
        let body;
        try {
          const reader = request.body?.getReader();
          if (!reader) throw new Error('empty');
          const parts = []; let size = 0;
          while (true) {
            const {done, value} = await reader.read();
            if (done) break;
            size += value.byteLength;
            if (size > 8192) { await reader.cancel(); return json({error: 'Solicitud demasiado grande.'}, 413); }
            parts.push(value);
          }
          const bytes = new Uint8Array(size); let offset = 0;
          for (const part of parts) { bytes.set(part, offset); offset += part.length; }
          body = JSON.parse(new TextDecoder('utf-8', {fatal:true}).decode(bytes));
        } catch { return json({error: 'No se pudo leer la selección de fuentes.'}, 400); }
        if (!body || Array.isArray(body) || typeof body !== 'object'
          || Object.keys(body).some(key => !['sources', 'refresh'].includes(key))
          || (body.refresh !== undefined && typeof body.refresh !== 'boolean')) {
          return json({error: 'Envía únicamente las fuentes y la opción de actualización.'}, 400);
        }
        try {
          feedLibrary ??= new FeedLibrary({sharedCache: typeof caches !== 'undefined' ? caches.default : null});
          return json(await feedLibrary.load(body.sources, {force: Boolean(body.refresh)}));
        } catch (error) {
          if (error instanceof TypeError || error instanceof RangeError || error?.name === 'ValidationError') {
            return json({error: error.message}, 400);
          }
          console.error('Error al consultar RSS:', error?.message);
          return json({error: 'No se pudieron consultar las fuentes. Vuelve a intentarlo.'}, 502);
        }
      }
      if (url.pathname === '/api/info') {
        const clock = new Intl.DateTimeFormat('en-GB', {timeZone:'Europe/Paris', hour:'2-digit', minute:'2-digit', hourCycle:'h23'}).format(new Date());
        const defaults = { keywords:'inteligencia artificial, IA, tecnología, ciencia', excluded:'patrocinado, publicidad', digest_time:'20:00', timezone:'Europe/Paris', clock_time:clock, sources: CATALOG.filter(s => s.default).map(s => s.id) };
        return json({ mode:'live-rss', date:new Date().toISOString(), defaults, sources:CATALOG, presets:[
          {id:'ai', label:'Tecnología e IA', keywords:defaults.keywords, excluded:defaults.excluded},
          {id:'security', label:'Ciberseguridad', keywords:'ciberseguridad, seguridad, malware, ransomware, privacidad', excluded:defaults.excluded},
          {id:'all', label:'Todos los temas', keywords:'', excluded:''},
        ] });
      }
      if (url.pathname === '/api/health') return json({application:'ro-news-lab', version:2, mode:'live-rss', telegram:false});
      if (url.pathname === '/codigo.tar.gz') {
        const bytes = Uint8Array.from(atob(sourceArchive), c => c.charCodeAt(0));
        return new Response(request.method === 'HEAD' ? null : bytes, {headers:{...HEADERS,'Content-Type':'application/gzip','Content-Disposition':'attachment; filename="laboratorio-noticias-codigo.tar.gz"'}});
      }
      const asset = {
        '/':[html,'text/html'], '/app.css':[css,'text/css'],
        '/app.js':[app,'text/javascript'], '/logic.js':[logic,'text/javascript'],
        '/favicon.svg':['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="16" fill="#183044"/><path d="M17 43V31m15 12V21m15 22V12" stroke="#b4e2d7" stroke-width="6" stroke-linecap="round"/></svg>','image/svg+xml'],
      }[url.pathname];
      if (!asset) return json({error:'Página no encontrada.'}, 404);
      return new Response(request.method === 'HEAD' ? null : asset[0], {headers:{...HEADERS,'Content-Type':asset[1]+'; charset=utf-8'}});
    },
  };
}
export default createWorker();
