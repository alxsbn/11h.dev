#!/usr/bin/env python3
"""Translate a work's app (apps/<slug>/index.html) into a second language.

The app stays the single source of layout; only its text changes. The script cuts the
page into numbered segments (each text block with its inline markup, plus the textual
attributes: alt, title, aria-label, data-chapter, meta descriptions), and rebuilds the
translated page from an id -> translation JSON file.

  python3 scripts/work-i18n.py extract apps/<slug>/index.html > segments.json
  # write apps/<slug>/i18n.en.json : {"<id>": "...", ...}, ids as printed by extract
  python3 scripts/work-i18n.py apply apps/<slug>/index.html apps/<slug>/i18n.en.json apps/<slug>/en.html

`apply` also sets <html lang>, points "/fr/travaux/" links to "/en/work/", maps links to
French posts onto their English twin (same `ref`), and fails when a segment is missing.
Code blocks (<pre>) and inline scripts are left as is: translate their strings by hand
with `--replace` pairs in the JSON under the key "_replace": [["fr", "en"], ...], which
apply to the serialized output.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, Comment

INLINE = {"a", "em", "strong", "b", "i", "span", "code", "sup", "sub", "abbr", "small",
          "mark", "q", "br", "cite", "kbd", "s", "u", "time", "dfn", "var", "wbr", "img"}
SKIP = {"script", "style", "noscript", "pre", "template"}
ATTRS = ["alt", "title", "aria-label", "placeholder", "data-chapter", "data-caption",
         "data-title", "data-label"]
META = re.compile(r"^(description|og:title|og:description|twitter:title|twitter:description)$")
# A segment holds a letter, or a figure written the French way (decimal comma,
# space as thousands separator, "12 %"), which English writes differently.
LETTER = re.compile(r"[A-Za-zÀ-ÿ]|\d[   ,]\d|\d[   ]?%")
ROOT = Path(__file__).resolve().parent.parent


def parse(path):
    return BeautifulSoup(Path(path).read_text(), "html.parser")


def inline_only(tag):
    return all(d.name in INLINE for d in tag.find_all(True))


def blocks(soup):
    found = []
    for text in soup.find_all(string=True):
        if isinstance(text, Comment) or not LETTER.search(text):
            continue
        if any(p.name in SKIP for p in text.parents):
            continue
        el = text.parent
        if el is None or el.name in ("[document]", "html", "head", "body"):
            continue
        while (el.name in INLINE and el.parent is not None
               and el.parent.name not in ("[document]", "html", "head", "body")
               and inline_only(el.parent)):
            el = el.parent
        if not any(el is f for f in found):  # bs4 tags compare by content, not identity
            found.append(el)
    ids = {id(b) for b in found}
    return [b for b in found if not any(id(p) in ids for p in b.parents)]


def segments(soup):
    """Yields (kind, target, source text) in document order, deduplicated by text."""
    out = []
    for b in blocks(soup):
        out.append(("html", b, b.decode_contents().strip()))
    for tag in soup.find_all(True):
        if any(p.name in SKIP for p in tag.parents) or tag.name in SKIP:
            continue
        for a in ATTRS:
            v = tag.get(a)
            if isinstance(v, str) and LETTER.search(v):
                out.append((a, tag, v))
        if tag.name == "meta" and META.match(tag.get("name") or tag.get("property") or ""):
            out.append(("content", tag, tag.get("content", "")))
    keys, table = {}, []
    for kind, tag, src in out:
        if src not in keys:
            keys[src] = key(src)
            table.append((keys[src], src))
    return out, keys, table


def automatic(src, lang):
    """Segments that need no translator: code identifiers stay, bare figures change format."""
    if re.fullmatch(r"[A-Za-z0-9]*[_.][A-Za-z0-9_.]*|[A-Z]{1,3}", src):
        return src
    if lang == "en" and not re.search(r"[A-Za-zÀ-ÿ]", re.sub(r"<[^>]+>", "", src)):
        s = re.sub(r"(\d)[   ](?=\d{3}\b)", r"\1,", src)
        s = re.sub(r"(\d),(\d)", r"\1.\2", s) if not re.search(r"\d,\d{3}\b", s) else s
        return re.sub(r"(\d)[   ]%", r"\1%", s)
    return None


def key(src):
    """Stable id of a French segment: editing one segment only invalidates that one."""
    return hashlib.sha1(src.encode()).hexdigest()[:7]


def post_links(lang):
    """Maps French post URLs to their twin in `lang`, through the `ref` field."""
    by_ref = {}
    for f in (ROOT / "_posts").rglob("*.md"):
        head = f.read_text(errors="ignore").split("---")[1] if f.read_text(errors="ignore").startswith("---") else ""
        ref = re.search(r"^ref:\s*['\"]?([^'\"\n]+)", head, re.M)
        if not ref:
            continue
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})-(.+)\.md$", f.name)
        if not m:
            continue
        y, mo, d, slug = m.groups()
        l = f.parent.name
        by_ref.setdefault(ref.group(1).strip(), {})[l] = f"/{l}/{y}/{mo}/{d}/{slug}/"
    return {v["fr"]: v[lang] for v in by_ref.values() if "fr" in v and lang in v}


def extract(src):
    soup = parse(src)
    _, _, table = segments(soup)
    json.dump({k: v for k, v in table}, sys.stdout, ensure_ascii=False, indent=1)
    print()


def apply(src, dict_path, dest, lang="en"):
    soup = parse(src)
    out, keys, _ = segments(soup)
    tr = json.loads(Path(dict_path).read_text())
    for _, _, s in out:
        if not tr.get(keys[s]):
            auto = automatic(s, lang)
            if auto is not None:
                tr[keys[s]] = auto
    missing = sorted({keys[s] for _, _, s in out if not tr.get(keys[s])})
    if missing:
        sys.exit(f"work-i18n: {len(missing)} missing segment(s): {', '.join(missing[:40])}")
    for kind, tag, s in out:
        new = s if tr[keys[s]] == "=" else tr[keys[s]]
        if kind == "html":
            tag.clear()
            for node in list(BeautifulSoup(new, "html.parser").contents):
                tag.append(node)
        else:
            tag[kind] = new
    if soup.html is not None:
        soup.html["lang"] = lang
    html = str(soup)
    if lang == "en":
        html = html.replace('"/fr/travaux/"', '"/en/work/"')
        for fr, en in post_links(lang).items():
            html = html.replace(f'"{fr}"', f'"{en}"').replace(f'"https://11h.dev{fr}"', f'"https://11h.dev{en}"')
    for fr, en in tr.get("_replace", []):
        if fr.startswith("re:"):  # regex source, for strings holding invisible spaces
            html, n = re.subn(fr[3:], lambda m: en, html)
        else:
            n = html.count(fr)
            html = html.replace(fr, en)
        if not n:
            sys.exit(f"work-i18n: _replace source not found: {fr[:80]!r}")
    if html.startswith("---\n") and "\npermalink:" not in html.split("\n---", 1)[0]:
        # Jekyll front matter: without a permalink, pretty URLs would publish
        # en.html as en/index.html and the frame's iframe would 404.
        root = Path(__file__).resolve().parent.parent
        url = "/" + Path(dest).resolve().relative_to(root).as_posix()
        html = f"---\npermalink: {url}\n" + html[4:]
    if "—" in html:
        print("work-i18n: warning, em dash in output", file=sys.stderr)
    Path(dest).write_text(html)
    print(f"work-i18n: {dest} written ({len(keys)} segments)")


# JSON content (talk decks): every string value is text, except under these keys.
JSON_SKIP = {"bgVideo", "byId", "chart", "color", "deltaDir", "dir", "format", "generated",
             "id", "ids", "image", "images", "img", "into", "key", "kind", "lang", "mark",
             "media", "op", "poster", "rot", "type", "unit", "video", "frames",
             "in", "link", "logo", "spillDir", "usage", "source", "accent"}
MEASURE = re.compile(r"-?[\d.]+(%|px|vw|vh|deg)?")  # x / y hold positions or axis labels


def json_strings(node, parent=None):
    """Yields (container, index, text) for every translatable string, in order."""
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else []
    for k, v in items:
        name = k if isinstance(node, dict) else parent
        if isinstance(v, str):
            if name not in JSON_SKIP and LETTER.search(v) and not MEASURE.fullmatch(v):
                yield node, k, v
        else:
            yield from json_strings(v, name)


def extract_json(src):
    data = json.loads(Path(src).read_text())
    table = {}
    for _, _, s in json_strings(data):
        table.setdefault(key(s), s)
    json.dump(table, sys.stdout, ensure_ascii=False, indent=1)
    print()


def apply_json(src, dict_path, dest, lang="en"):
    data = json.loads(Path(src).read_text())
    tr = json.loads(Path(dict_path).read_text())
    found = list(json_strings(data))
    for _, _, s in found:
        if not tr.get(key(s)):
            auto = automatic(s, lang)
            if auto is not None:
                tr[key(s)] = auto
    missing = sorted({key(s) for _, _, s in found if not tr.get(key(s))})
    if missing:
        sys.exit(f"work-i18n: {len(missing)} missing segment(s): {', '.join(missing[:40])}")
    for node, k, s in found:
        node[k] = s if tr[key(s)] == "=" else tr[key(s)]
    if isinstance(data, dict) and isinstance(data.get("meta"), dict):
        data["meta"]["lang"] = lang
    out = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if "—" in out:
        print("work-i18n: warning, em dash in output", file=sys.stderr)
    Path(dest).write_text(out)
    print(f"work-i18n: {dest} written ({len(found)} strings)")


if __name__ == "__main__":
    cmd, *args = sys.argv[1:] or ["-h"]
    if cmd == "extract" and len(args) == 1:
        extract(*args)
    elif cmd == "apply" and len(args) in (3, 4):
        apply(*args)
    elif cmd == "extract-json" and len(args) == 1:
        extract_json(*args)
    elif cmd == "apply-json" and len(args) in (3, 4):
        apply_json(*args)
    else:
        sys.exit(__doc__)
