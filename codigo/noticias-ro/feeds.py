"""Lectura secuencial de cuatro fuentes RSS públicas."""

import calendar
import re
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

import feedparser

from filters import article_key, plain_text


CATALOG = {
    'rtve-politica': {
        'name': 'RTVE Noticias',
        'url': 'https://www.rtve.es/api/tematicas/1161/noticias.rss',
    },
    'elpais': {
        'name': 'EL PAÍS',
        'url': 'https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/portada',
    },
    'xataka': {'name': 'Xataka', 'url': 'https://www.xataka.com/feedburner.xml'},
    'bbc-mundo': {'name': 'BBC News Mundo', 'url': 'https://feeds.bbci.co.uk/mundo/rss.xml'},
}
MAX_BYTES = 2 * 1024 * 1024
MAX_ITEMS = 40


class LimitedRedirects(HTTPRedirectHandler):
    """Interrumpe las cadenas de redirección demasiado largas."""

    def redirect_request(self, request, response, code, message, headers, new_url):
        redirect_count = getattr(request, 'redirect_count', 0)
        if redirect_count >= 3:
            raise HTTPError(request.full_url, code, 'Demasiadas redirecciones.', headers, response)
        redirected = super().redirect_request(request, response, code, message, headers, new_url)
        if redirected is not None:
            redirected.redirect_count = redirect_count + 1
        return redirected


def read_feed(url):
    """Descarga como máximo 2 MiB y comprueba que la respuesta sea RSS o Atom."""
    request = Request(url, headers={'User-Agent': 'NoticiasRO/2.0 RSS reader'})
    opener = build_opener(LimitedRedirects())
    try:
        with opener.open(request, timeout=20) as response:
            content = response.read(MAX_BYTES + 1)
    except (URLError, OSError, TimeoutError, HTTPException):
        raise ValueError('No se pudo descargar la fuente RSS.') from None
    if len(content) > MAX_BYTES:
        raise ValueError('El RSS supera el límite de tamaño.')
    # También se reconocen declaraciones XML escritas en UTF-16 o UTF-32.
    if re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b', content.replace(b'\x00', b''), re.I):
        raise ValueError('El RSS contiene declaraciones XML no admitidas.')
    parsed = feedparser.parse(content)
    if not parsed.get('version') or (parsed.get('bozo') and not parsed.get('entries')):
        raise ValueError('La respuesta no es un RSS o Atom utilizable.')
    return parsed.entries[:MAX_ITEMS]


def prepare_article(entry, source):
    """Convierte una entrada del RSS en los campos que guarda el programa."""
    title = plain_text(str(entry.get('title') or 'Sin título'))[:1000]
    body = entry.get('summary') or ''
    if not body:
        for content in entry.get('content', []):
            if content.get('value'):
                body = content['value']
                break
    summary = plain_text(str(body))[:12000]
    url = str(entry.get('link') or '')
    publication = None
    date_parts = entry.get('published_parsed') or entry.get('updated_parsed')
    if date_parts:
        try:
            publication = datetime.fromtimestamp(calendar.timegm(date_parts), timezone.utc).isoformat()
        except (ValueError, OverflowError, TypeError, OSError):
            pass
    guid = str(entry.get('id') or entry.get('guid') or '')
    return {
        'key': article_key(url, title, source['url'], guid),
        'title': title,
        'summary': summary,
        'url': url,
        'source': source['name'],
        'published_at': publication,
    }


def fetch_news(source_id):
    """Lee una fuente del catálogo; una entrada defectuosa no descarta las demás."""
    if source_id not in CATALOG:
        raise ValueError('Fuente desconocida.')
    source = CATALOG[source_id]
    articles = []
    for entry in read_feed(source['url']):
        try:
            articles.append(prepare_article(entry, source))
        except (ValueError, TypeError, AttributeError):
            continue
    return articles
