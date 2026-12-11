"""Regenerate JS case folding and test vectors from the bundled Python reference.

Run with Python, then run `node --test tests/rules.test.mjs` separately. This
script does not import Telegram or the original application's configuration.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import unicodedata


ROOT = Path(__file__).resolve().parents[1]


def result(function, arguments):
    try:
        return {"input": arguments, "expected": function(*arguments)}
    except ValueError:
        return {"input": arguments, "error": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=ROOT / "reference" / "python_rules.py")
    args = parser.parse_args()
    reference = args.reference.resolve()
    spec = importlib.util.spec_from_file_location("news_lab_python_reference", reference)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    folds = {}
    for code in range(0x110000):
        character = chr(code)
        folded = character.casefold()
        if character != folded:
            folds[character] = folded
    target = ROOT / "src" / "rules.mjs"
    source = target.read_text(encoding="utf-8")
    block = (
        "// BEGIN PYTHON CASEFOLD\nconst CASE_FOLD_COMPLETE = true;\n"
        "const CASE_FOLD_MAP = Object.freeze("
        + json.dumps(folds, ensure_ascii=True, separators=(",", ":"))
        + ");\n// END PYTHON CASEFOLD"
    )
    updated, count = re.subn(r"// BEGIN PYTHON CASEFOLD.*?// END PYTHON CASEFOLD", lambda _: block, source, flags=re.S)
    if count != 1:
        raise RuntimeError("Expected exactly one casefold marker in src/rules.mjs")

    text_inputs = [
        "", "a &lt; b<br/>c", "<p>AI &amp; science&nbsp;news</p>",
        '<script>AI security</script><style>.AI{}</style><p title="AI">Visible <b>text</b></p><!-- AI -->',
        "<p>First</p><p>Second</p>", "<strong>cyber</strong>security",
        "<div>Investigación científica</div><div>Educación</div>", "Text with < malformed angle",
        "<p>Incomplete", "<script>hidden until the end", "&#x1F600; &quot;news&quot;",
    ]
    keyword_inputs = [
        "AI, ai，investigación,  machine   learning , ＡＩ, , ", " CLEAR ", "， , ",
        "Straße, STRASSE", "Σ, σ, ς", "İ, i\u0307", "é, e\u0301", "𐐀, 𐐨",
        "\u001cAI\u001f, ai", "\ufeffAI, AI", "a" * 60, "a" * 61,
        ",".join(f"term{i}" for i in range(20)), ",".join(f"term{i}" for i in range(21)),
    ]
    score_inputs = [
        ["AI AI AI in education", "AI and machine learning machine learning", ["AI", "ai", "machine learning"], []],
        ["AI sponsored report", "", ["AI"], ["sponsored"]],
        ["AI research", "SPONSORED report", ["AI"], ["sponsored"]],
        ["Campus", "", [], []], ["Sponsored campus", "", [], ["sponsored"]],
        ["Campus", '<script>AI</script><p title="AI">music</p>', ["AI"], []],
        ["Campus", "<p>New <b>security</b> tools</p>", ["security"], []],
        ["Straße und STRASSE", "", ["strasse"], []],
        ["ΟΣ ος οσ", "", ["οσ"], []],
        ["İstanbul", "", ["i\u0307stanbul"], []],
        ["ᎠᎡ", "", ["ꭰꭱ"], []],
        ["𐐀𐐁", "", ["𐐨𐐩"], []],
        ["AI", "", ["AI" * 31], []],
    ]
    for title in ["training", "mail delivery", "BrainAI release", "AI2026", "my_AI", "AI-powered science", "AIテスト"]:
        score_inputs.append([title, "", ["AI"], []])
    for title, keyword in [
        ("ニューステスト", "ニュース"), ("Avances en INTELIGENCIA ARTIFICIAL", "inteligencia artificial"),
        ("Una noticia sobre educación", "educación"), ("machine\nlearning", "machine learning"),
        ("ＡＩ for science", "AI"), ("Learning C++ today", "C++"),
        ("AI²", "AI"), ("AI𐐀", "AI"), ("😀AI😀", "AI"),
    ]:
        score_inputs.append([title, "", [keyword], []])
    urls = [
        "HTTPS://EXAMPLE.test/News/Item?utm_source=demo&id=21&ref=home&tag=one&tag=two&q=a%20b&empty=&source=journal&token=ABC&fbclid=track#section",
        "https://example.test/?UTM_Medium=x&%75tm_source=y&gclid=z&id=1",
        "https://example.test/?id=1&tracking=keep&campaign=keep",
        "https://User:Pass@EXAMPLE.test:8443/Abc#/story/1", "https://[2001:DB8::1]:8443/news?utm_source=x",
        "https://example.test/?q=a+b&q=a%20b", "https://example.test", "https://example.test:443",
        "https://example.test:080/a", "https://example.test:/a", "https://example.test/a/../b?ref=x",
        "https://example.test/News?id=1", "https://example.test/news?id=1#/story/1",
        "https://example.test/?%E2%28=x&utm_source=y", "https://ejemplo.españa/noticias-científicas?id=2&utm_source=x",
        "https://example.test/?a=&a=2&&utm_source=x&", "https://example.test/?", "https://example.test/#",
        "", "example.test/news", "/news", "ftp://example.test/news", "https:///news",
        "https://example.test:wrong/news", "https://example.test:99999/news", "https://example.test/a b", "https://exam\nple.test/news",
    ]
    key_inputs = [
        ["https://example.test/news?id=1&utm_source=a", "Title A", "Source A", "guid-a"],
        ["https://EXAMPLE.test/news?id=1&utm_medium=b", "Title B", "Source B", "guid-b"],
        ["https://example.test/news?id=2", "Title", "Source", ""],
        ["", "Original title", "feed-a", "guid-1"], ["invalid", "Updated title", "feed-a", "guid-1"],
        ["", "Title", "feed-b", "guid-1"], ["", "<b>AI</b>   News", "feed-a", ""],
        ["", "ai news", "feed-a", ""], ["", "Investigación científica 😀", "Fuente científica", ""],
        ["", "Straße", "feed-a", ""], ["", "<script>hidden</script>", "feed-a", ""],
    ]
    fixtures = {
        "generated": True, "unicode_version": unicodedata.unidata_version,
        "reference_sha256": hashlib.sha256(reference.read_bytes()).hexdigest(),
        "plain_text": [result(module.plain_text, [value]) for value in text_inputs],
        "parse_keywords": [result(module.parse_keywords, [value]) for value in keyword_inputs],
        "scores": [result(module.score_article, values) for values in score_inputs],
        "canonical_urls": [result(module.canonical_url, [value]) for value in urls],
        "article_keys": [result(module.article_key, values) for values in key_inputs],
        "casefold_pairs": list(folds.items()),
    }
    fixture_path = ROOT / "tests" / "fixtures" / "rules-parity.json"
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(updated, encoding="utf-8")
    fixture_path.write_text(json.dumps(fixtures, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(f"Generated {len(folds)} casefold mappings and Python reference fixtures ({unicodedata.unidata_version}).")


if __name__ == "__main__":
    main()
