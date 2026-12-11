"""Reglas de texto, selección y deduplicación. No realizan peticiones de red."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Sequence
from html.parser import HTMLParser
from urllib.parse import unquote_plus, urlsplit, urlunsplit


MAX_KEYWORDS = 20
MAX_KEYWORD_LENGTH = 60
_TRACKING_PARAMETERS = frozenset({
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "igshid",
    "yclid", "_ga", "_gl",
})
_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "br", "caption", "dd",
    "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer",
    "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li",
    "main", "nav", "ol", "p", "pre", "section", "table", "tbody", "td",
    "tfoot", "th", "thead", "tr", "ul",
})


def _require_text(value: str, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} debe ser texto")
    return value


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in {"script", "style"}:
            self.hidden_depth += 1
            self.parts.append(" ")
        elif tag in _BLOCK_TAGS and not self.hidden_depth:
            self.parts.append(" ")

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        if tag in _BLOCK_TAGS and not self.hidden_depth:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.hidden_depth = max(0, self.hidden_depth - 1)
            self.parts.append(" ")
        elif tag in _BLOCK_TAGS and not self.hidden_depth:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.hidden_depth:
            self.parts.append(data)


def plain_text(html: str) -> str:
    """Extrae el texto visible y elimina etiquetas, comentarios, scripts y estilos."""
    parser = _TextExtractor()
    parser.feed(_require_text(html, "html"))
    parser.close()
    return " ".join("".join(parser.parts).split())


def _validated_keywords(values: Sequence[str], name: str) -> list[str]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"{name} debe ser una lista de textos")
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        term = " ".join(_require_text(value, name).strip().split())
        if not term:
            continue
        if len(term) > MAX_KEYWORD_LENGTH:
            raise ValueError(f"Cada palabra clave admite hasta {MAX_KEYWORD_LENGTH} caracteres")
        key = _normalized(term)
        if key not in seen:
            result.append(term)
            seen.add(key)
    if len(result) > MAX_KEYWORDS:
        raise ValueError(f"Como máximo {MAX_KEYWORDS} palabras clave distintas")
    return result


def parse_keywords(text: str) -> list[str]:
    """Lee una lista separada por comas. clear elimina el filtro."""
    text = _require_text(text, "text")
    if _normalized(text) == "clear":
        return []
    return _validated_keywords(re.split(r"[,\uff0c]", text), "keywords")


def _is_cjk(character: str) -> bool:
    code = ord(character)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x2FA1F
        or 0x3040 <= code <= 0x30FF
        or 0xAC00 <= code <= 0xD7AF
    )


def _is_word_character(character: str) -> bool:
    return (character.isalnum() or character == "_") and not _is_cjk(character)


def _contains(text: str, keyword: str) -> bool:
    needs_left_boundary = _is_word_character(keyword[0])
    needs_right_boundary = _is_word_character(keyword[-1])
    for match in re.finditer(re.escape(keyword), text):
        start, end = match.span()
        if needs_left_boundary and start and _is_word_character(text[start - 1]):
            continue
        if needs_right_boundary and end < len(text) and _is_word_character(text[end]):
            continue
        return True
    return False


def score_article(
    title: str,
    summary: str,
    keywords: Sequence[str],
    excluded: Sequence[str],
) -> dict:
    """Prioriza exclusiones. Cada interés suma 3 puntos en el título o 1 en el resumen."""
    title_text = _normalized(plain_text(_require_text(title, "title")))
    summary_text = _normalized(plain_text(_require_text(summary, "summary")))
    interests = _validated_keywords(keywords, "keywords")
    exclusions = _validated_keywords(excluded, "excluded")

    blocked = [
        term for term in exclusions
        if _contains(title_text, _normalized(term))
        or _contains(summary_text, _normalized(term))
    ]
    if blocked:
        return {
            "accepted": False,
            "score": 0,
            "matched": [],
            "reasons": [f"excluded: {term}" for term in blocked],
        }
    if not interests:
        return {
            "accepted": True,
            "score": 0,
            "matched": [],
            "reasons": ["no interest filter"],
        }

    score = 0
    matched: list[str] = []
    reasons: list[str] = []
    for term in interests:
        key = _normalized(term)
        if _contains(title_text, key):
            score += 3
            matched.append(term)
            reasons.append(f"title: {term} (+3)")
        elif _contains(summary_text, key):
            score += 1
            matched.append(term)
            reasons.append(f"summary: {term} (+1)")
    return {
        "accepted": bool(matched),
        "score": score,
        "matched": matched,
        "reasons": reasons or ["no interest keyword matched"],
    }


def canonical_url(url: str) -> str:
    """Elimina parámetros de seguimiento; conserva los que pueden identificar la noticia."""
    url = _require_text(url, "url").strip()
    if not url or any(character.isspace() for character in url):
        raise ValueError("Se requiere una URL HTTP(S) absoluta sin espacios")
    try:
        parts = urlsplit(url)
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            raise ValueError("Se requiere una URL HTTP(S) con servidor")
        _ = parts.port
    except ValueError as exc:
        raise ValueError("URL HTTP(S) no válida") from exc

    userinfo, separator, hostport = parts.netloc.rpartition("@")
    if not separator:
        hostport = parts.netloc
    if hostport.startswith("["):
        end = hostport.index("]") + 1
        hostport = hostport[:end].lower() + hostport[end:]
    elif ":" in hostport:
        host, port = hostport.rsplit(":", 1)
        hostport = host.lower() + ":" + port
    else:
        hostport = hostport.lower()
    netloc = userinfo + separator + hostport

    kept: list[str] = []
    for parameter in parts.query.split("&"):
        name = unquote_plus(parameter.partition("=")[0]).casefold()
        if name.startswith("utm_") or name in _TRACKING_PARAMETERS:
            continue
        kept.append(parameter)
    return urlunsplit((parts.scheme.lower(), netloc, parts.path, "&".join(kept), parts.fragment))


def article_key(url: str, title: str, source: str, guid: str = "") -> str:
    """Identifica una noticia por URL; en su ausencia, por fuente y GUID o título."""
    for value, name in ((url, "url"), (title, "title"), (source, "source"), (guid, "guid")):
        _require_text(value, name)
    try:
        identity = ["url", canonical_url(url)]
    except ValueError:
        if guid.strip():
            identity = ["guid", source.strip(), guid.strip()]
        else:
            normalized_title = _normalized(plain_text(title))
            if not normalized_title:
                raise ValueError("La noticia necesita URL, GUID o título visible")
            identity = ["title", source.strip(), normalized_title]
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
