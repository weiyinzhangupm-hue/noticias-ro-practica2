"""Deterministic, standard-library-only rules for personalized RSS news.

These helpers do not import the bot runtime, connect to Telegram, or access the
network. URL normalization is used for identity; retain the original article
URL when displaying or opening a link.
"""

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
        raise ValueError(f"{name} must be a string")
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
    """Decode HTML text and omit markup, comments, scripts, and styles."""
    parser = _TextExtractor()
    parser.feed(_require_text(html, "html"))
    parser.close()
    return " ".join("".join(parser.parts).split())


def _validated_keywords(values: Sequence[str], name: str) -> list[str]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"{name} must be a sequence of strings")
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        term = " ".join(_require_text(value, name).strip().split())
        if not term:
            continue
        if len(term) > MAX_KEYWORD_LENGTH:
            raise ValueError(f"Each keyword must contain at most {MAX_KEYWORD_LENGTH} characters")
        key = _normalized(term)
        if key not in seen:
            result.append(term)
            seen.add(key)
    if len(result) > MAX_KEYWORDS:
        raise ValueError(f"At most {MAX_KEYWORDS} distinct keywords are allowed")
    return result


def parse_keywords(text: str) -> list[str]:
    """Parse comma-separated terms; a standalone ``clear`` removes the filter.

    ASCII and Chinese commas are supported. Terms retain their first spelling
    while duplicates are detected using Unicode normalization and case folding.
    Limits apply to nonempty distinct terms, after surrounding whitespace is
    removed; an overlong term is always rejected.
    """
    text = _require_text(text, "text")
    if _normalized(text) == "clear":
        return []
    return _validated_keywords(re.split(r"[,，]", text), "keywords")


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
    # CJK scripts commonly have no separating spaces. Latin terms can sit next
    # to CJK text, while "AI" must not match "mail", "training", or "BrainAI".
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
    """Select an article using explainable keyword rules.

    Exclusion wins over every interest match. Each distinct interest term adds
    three points when present in the title, otherwise one in the summary,
    regardless of how often it occurs. With no interests, every nonexcluded
    article is accepted with score zero. CJK terms use substring matching;
    other word characters require boundaries, with literal phrase matching.
    """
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
    """Return a conservative HTTP(S) identity URL or raise ``ValueError``.

    Only explicit tracking keys are removed. Semantic query parameters (even
    ``ref`` or ``source``), their order, duplicates and original encoding are
    retained. Fragments are retained because a site may use hash routing.
    Schemes/hostnames are case insensitive; paths and user information are not.
    """
    url = _require_text(url, "url").strip()
    if not url or any(character.isspace() for character in url):
        raise ValueError("An absolute HTTP(S) URL without whitespace is required")
    try:
        parts = urlsplit(url)
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            raise ValueError("An absolute HTTP(S) URL with a hostname is required")
        # Accessing port also rejects malformed or out-of-range values.
        _ = parts.port
    except ValueError as exc:
        raise ValueError("Invalid HTTP(S) URL") from exc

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
    """Build a stable SHA-256 identity from URL or source-scoped RSS identity.

    A valid article URL takes precedence over GUID and title. Without one,
    source plus a nonempty GUID is used; otherwise source plus normalized title
    is used. Missing all of URL, GUID and visible title is an error.
    """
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
                raise ValueError("An article needs a valid URL, a GUID, or a visible title")
            identity = ["title", source.strip(), normalized_title]
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
