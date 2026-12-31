#!/usr/bin/env python3
"""Build a reproducible, provenance-preserving knowledge store from Wiki API files.

Only the Python standard library is needed. The raw archive is the source of
truth: this module never executes wiki Lua or silently evaluates wiki templates.
Unknown infobox values and recipe grammars remain available verbatim.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sqlite3
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

LANGUAGES = frozenset({
    "cs", "da", "de", "en", "es", "fr", "hu", "it", "ja", "ko", "ms", "nl",
    "pl", "pt-br", "pt-pt", "ru", "sv", "tr", "uk", "vi", "zh", "zh-tw",
})
TARGET_LANGUAGES = frozenset({"en", "zh", "zh-tw"})
READER_NAMESPACES = frozenset({0, 4, 12, 3000, 3004})
SITE = "https://wiki.factorio.com/"
SCHEMA_VERSION = 1


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def load_json(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def language_title(title):
    """Use the Wiki's explicit suffix convention, not text-language guesses."""
    head, sep, tail = title.rpartition("/")
    if sep and tail.lower() in LANGUAGES:
        return tail.lower(), head
    return "en", title


def page_url(title):
    return SITE + quote(title.replace(" ", "_"), safe="/:()")


def revision_url(revision_id):
    return SITE + "index.php?oldid=" + str(revision_id) if revision_id else None


def source_content(page):
    revisions = page.get("revisions", [])
    revision = revisions[0] if revisions else {}
    slot = revision.get("slots", {}).get("main", revision)
    content = slot.get("content", slot.get("*"))
    return revision, slot, content


_PROTECTED = re.compile(
    r"<!--.*?-->|<(nowiki|pre|source|syntaxhighlight|math|ref)\b[^>]*>.*?</\1\s*>|"
    r"<(?:nowiki|ref)\b[^>]*/\s*>", re.I | re.S,
)


def protected_end(text, index):
    if text[index] == "<":
        match = _PROTECTED.match(text, index)
        if match:
            return match.end()
    return None


def split_top_level(text, separator="|", maxsplit=-1):
    """Split outside templates, parameters, wikilinks and protected wiki tags.

    Keeping lexical nesting is essential: Quality templates and translated values
    frequently contain their own pipes and equals signs.
    """
    result, stack = [], []
    start = index = 0
    while index < len(text):
        end = protected_end(text, index)
        if end:
            index = end
            continue
        if stack and text.startswith(stack[-1], index):
            index += len(stack.pop())
            continue
        if text.startswith("{{{", index):
            stack.append("}}}")
            index += 3
            continue
        if text.startswith("{{", index):
            stack.append("}}")
            index += 2
            continue
        if text.startswith("[[", index):
            stack.append("]]")
            index += 2
            continue
        if not stack and text.startswith(separator, index) and (maxsplit < 0 or len(result) < maxsplit):
            result.append(text[start:index])
            index += len(separator)
            start = index
            continue
        index += 1
    result.append(text[start:])
    return result


def template_spans(text):
    """Yield every balanced {{template}} span, including nested invocations."""
    stack, spans = [], []
    index = 0
    while index < len(text):
        end = protected_end(text, index)
        if end:
            index = end
            continue
        if stack and text.startswith(stack[-1][0], index):
            closing, begin, is_template = stack.pop()
            index += len(closing)
            if is_template:
                spans.append((begin, index))
            continue
        if text.startswith("{{{", index):
            stack.append(("}}}", index, False))
            index += 3
        elif text.startswith("{{", index):
            stack.append(("}}", index, True))
            index += 2
        else:
            index += 1
    yield from sorted(spans)


def parse_template(raw):
    inner = raw[2:-2] if raw.startswith("{{") and raw.endswith("}}") else raw
    parts = split_top_level(inner)
    name = parts[0].strip()
    parameters = []
    positional = 0
    for ordinal, part in enumerate(parts[1:]):
        pair = split_top_level(part, "=", 1)
        if len(pair) == 2:
            key, value = pair[0].strip(), pair[1].strip()
            named = True
        else:
            positional += 1
            key, value, named = str(positional), part.strip(), False
        parameters.append({"ordinal": ordinal, "key": key, "value": value, "named": named})
    return {"name": name, "parameters": parameters}


def templates(text):
    for begin, end in template_spans(text):
        yield parse_template(text[begin:end])


def infobox_fields(text):
    for template in templates(text):
        if template["name"].strip().replace("_", " ").lower() in {"infobox", "template:infobox"}:
            return template["parameters"]
    return []


def strip_simple_wiki(text):
    """A conservative label helper. Complex templates intentionally stay visible."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"\[\[([^\[\]]+)\]\]", lambda m: m.group(1).split("|")[-1], text)
    text = re.sub(r"'{2,5}", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


def translation_entries(content):
    """Extract #switch dictionary branches, retaining aliases and raw values."""
    found = []
    for begin, end in template_spans(content):
        parts = split_top_level(content[begin + 2:end - 2])
        if not parts[0].strip().lower().startswith("#switch:"):
            continue
        aliases = []
        for part in parts[1:]:
            pair = split_top_level(part, "=", 1)
            key = re.sub(r"<!--.*?-->", "", pair[0], flags=re.S).strip()
            if len(pair) == 1:
                if key:
                    aliases.append(key)
                continue
            value = pair[1].strip()
            for branch in aliases + [key]:
                if branch and branch != "#default":
                    found.append({"key": branch, "value_raw": value, "value_text": strip_simple_wiki(value)})
            aliases = []
        # The outer switch is the glossary. Nested switches belong to its values.
        if found:
            break
    return found


@dataclass
class Node:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)


VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})
BLOCK_TAGS = frozenset({"p", "div", "section", "article", "blockquote", "pre", "dl", "dt", "dd", "ul", "ol", "li", "table", "tr", "figure", "figcaption"})


class DocumentParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Node(tag, dict(attrs)))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def walk(node, tag=None):
    if isinstance(node, str):
        return
    if tag is None or node.tag == tag:
        yield node
    for child in node.children:
        yield from walk(child, tag)


def node_text(node, heading_markers=True, translations=None):
    if isinstance(node, str):
        return node
    classes = set((node.attrs.get("class") or "").split())
    if node.tag in {"script", "style", "noscript"} or "mw-editsection" in classes:
        return ""
    if node.tag == "img":
        # Icons carry recipe ingredient names that would otherwise disappear.
        return " " + (node.attrs.get("alt") or "") + " "
    if node.tag == "br":
        return "\n"
    text = "".join(node_text(child, heading_markers, translations) for child in node.children)
    if node.tag == "a" and not text.strip() and any(walk(node, "img")):
        label = node.attrs.get("title", "")
        if label:
            canonical = language_title(label)[1]
            text = (translations or {}).get(canonical, label)
    if re.fullmatch(r"h[1-6]", node.tag) or (node.attrs.get("role") == "heading" and node.attrs.get("aria-level", "") in {"1", "2", "3", "4", "5", "6"}):
        level = int(node.tag[1]) if re.fullmatch(r"h[1-6]", node.tag) else int(node.attrs["aria-level"])
        prefix = "#" * level + " " if heading_markers else ""
        return "\n\n" + prefix + text.strip() + "\n\n"
    if node.tag in {"td", "th"}:
        return text.strip() + "\t"
    if node.tag == "li":
        return "\n• " + text.strip() + "\n"
    if node.attrs.get("_context_label"):
        prefix = "## " if heading_markers else ""
        return "\n\n" + prefix + node.attrs["_context_label"] + "\n\n" + text + "\n"
    if node.tag in BLOCK_TAGS:
        return "\n" + text + "\n"
    return text


def clean_text(text):
    text = text.replace("\xa0", " ").replace("\u200b", "")
    lines = [re.sub(r"[^\S\n\t]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def parse_html(text, translations=None):
    parser = DocumentParser()
    parser.feed(text)
    parser.close()
    # The Wiki places all tab labels before both tables. Repeat each label at
    # its table so text chunks do not confuse vanilla and Space Age values.
    for parent in walk(parser.root):
        tab_labels = {}
        for child in parent.children:
            if isinstance(child, str):
                continue
            classes = (child.attrs.get("class") or "").split()
            if "tabber" in classes:
                for label in walk(child, "li"):
                    for class_name in (label.attrs.get("class") or "").split():
                        if re.fullmatch(r"tab-head-\d+", class_name):
                            tab_labels[class_name.replace("tab-head-", "tab-")] = label.attrs.get("data-name") or clean_text(node_text(label, False, translations))
            for class_name in classes:
                if class_name in tab_labels:
                    child.attrs["_context_label"] = tab_labels[class_name]
    tables = []
    for table in walk(parser.root, "table"):
        rows = []

        def own_rows(node):
            for child in node.children:
                if isinstance(child, str) or child.tag == "table":
                    continue
                if child.tag == "tr":
                    yield child
                else:
                    yield from own_rows(child)

        for row in own_rows(table):
            cells = []
            for cell in row.children:
                if isinstance(cell, str) or cell.tag not in {"td", "th"}:
                    continue
                cells.append({
                    "text": clean_text(node_text(cell, False, translations)),
                    "header": cell.tag == "th",
                    "rowspan": cell.attrs.get("rowspan", "1"),
                    "colspan": cell.attrs.get("colspan", "1"),
                    "links": [{"href": a.attrs.get("href"), "title": a.attrs.get("title")} for a in walk(cell, "a") if a.attrs.get("href")],
                    "images": [{"src": i.attrs.get("src"), "alt": i.attrs.get("alt")} for i in walk(cell, "img")],
                })
            if cells:
                rows.append(cells)
        if rows:
            captions = [clean_text(node_text(c, False, translations)) for c in table.children if isinstance(c, Node) and c.tag == "caption"]
            tables.append({"caption": " ".join(captions), "class": table.attrs.get("class", ""), "context": table.attrs.get("_context_label"), "rows": rows})
    return clean_text(node_text(parser.root, translations=translations)), tables


def chunk_text(text, max_chars=2000, overlap=160):
    """Chunk at paragraph/line boundaries; long lines are bounded explicitly."""
    if max_chars <= overlap or overlap < 0:
        raise ValueError("max_chars must exceed nonnegative overlap")
    section = []
    current = ""
    current_section = ""
    unseen = False
    for line in text.splitlines(keepends=True):
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if heading:
            if current.strip() and unseen:
                yield current_section, current.strip()
            current = ""
            unseen = False
            depth = len(heading.group(1))
            section = section[:depth - 1]
            while len(section) < depth - 1:
                section.append("")
            section.append(heading.group(2))
            current_section = " / ".join(x for x in section if x)
        while line:
            available = max_chars - len(current)
            if len(line) <= available:
                current += line
                unseen = True
                break
            if current.strip() and unseen and len(line) <= max_chars:
                yield current_section, current.strip()
                current = current[-overlap:] if overlap else ""
                unseen = False
                if len(line) <= max_chars - len(current):
                    continue
            take = max_chars - len(current)
            current += line[:take]
            unseen = True
            line = line[take:]
            if len(current) >= max_chars:
                yield current_section, current.strip()
                current = current[-overlap:] if overlap else ""
                unseen = False
    if current.strip() and unseen:
        yield current_section, current.strip()


def parse_recipe(raw, source_field):
    """Lexically expose explicit item/quantity pairs without inventing semantics.

    Factorio's Infobox parsing module ultimately defines recipe behavior. Until
    every grammar is interpreted, an omitted output is *not* silently made 1.
    The raw expression remains the authoritative field.
    """
    result = {"raw": raw, "source_field": source_field, "parse_status": "unparsed", "components": []}
    if not raw.strip():
        result["parse_status"] = "empty"
        return result
    if "{{" in raw or "[[" in raw or "<" in raw:
        result["reason"] = "contains template/link/markup requiring wiki evaluation"
        return result
    sides = split_top_level(raw, "=")
    if len(sides) > 2:
        result["reason"] = "multiple equation separators"
        return result
    parsed_sides = []
    for side in sides:
        components = []
        for token in split_top_level(side, "+"):
            pair = split_top_level(token, ",")
            if len(pair) != 2 or not pair[0].strip() or not re.fullmatch(r"\d+(?:\.\d+)?", pair[1].strip()):
                result["reason"] = "not an additive list of explicit numeric quantities"
                return result
            amount = pair[1].strip()
            components.append({"name": pair[0].strip(), "amount": float(amount) if "." in amount else int(amount), "amount_raw": amount})
        parsed_sides.append(components)
    if len(parsed_sides) == 2:
        result.update({"parse_status": "explicit_equation", "inputs": parsed_sides[0], "outputs": parsed_sides[1]})
    else:
        result.update({"parse_status": "components_only", "components": parsed_sides[0]})
    result["semantics"] = "Explicit pairs only; Time is preserved as named, omitted outputs/defaults are not inferred."
    return result


def redirect_target(content):
    match = re.match(r"\s*#(?:redirect|重定向|重新導向)\s*:?[ \t]*\[\[([^\]|]+)", content or "", re.I)
    return match.group(1).strip() if match else None


def fallback_relations(content):
    stripped = _PROTECTED.sub("", content or "")
    for match in re.finditer(r"\[\[([^\[\]]+)\]\]", stripped):
        target = match.group(1).split("|", 1)[0].strip()
        if not target:
            continue
        if target.lower().startswith("category:"):
            yield "category", target, {}
        elif target.lower().startswith(("file:", "image:")):
            yield "image", "File:" + target.split(":", 1)[1], {}
        else:
            yield "link", target.lstrip(":"), {}
    for template in templates(content or ""):
        name = template["name"].strip().replace("_", " ")
        if not name or name.startswith("#") or "{{" in name:
            continue
        if name.lower() == "c":
            for param in template["parameters"]:
                if not param["named"] and param["value"]:
                    yield "category", "Category:" + param["value"], {"via_template": "C"}
        target = name.lstrip(":") if name.startswith(":") else name if ":" in name else "Template:" + name
        yield "template", target, {}


def rendered_relations(parsed):
    for kind, key in (("category", "categories"), ("link", "links"), ("template", "templates")):
        for entry in parsed.get(key, []):
            target = entry.get("title", entry.get("category", entry.get("*", ""))) if isinstance(entry, dict) else str(entry)
            if not target:
                continue
            if kind == "category" and not target.startswith("Category:"):
                target = "Category:" + target
            yield kind, target, entry if isinstance(entry, dict) else {}
    for name in parsed.get("images", []):
        yield "image", name if name.startswith("File:") else "File:" + name.replace("_", " "), {}


SCHEMA = """
CREATE TABLE metadata(key TEXT PRIMARY KEY, value_json TEXT NOT NULL);
CREATE TABLE pages(
 page_id INTEGER PRIMARY KEY, title TEXT NOT NULL UNIQUE, namespace INTEGER NOT NULL,
 language TEXT NOT NULL, canonical_title TEXT NOT NULL, display_title TEXT,
 revision_id INTEGER, revision_timestamp TEXT, source_url TEXT NOT NULL,
 license TEXT, content_model TEXT, is_redirect INTEGER NOT NULL,
 redirect_target TEXT, is_archive INTEGER NOT NULL, is_target INTEGER NOT NULL,
 wikitext TEXT, text TEXT, text_source TEXT, sha1 TEXT, raw_path TEXT,
 html_path TEXT, render_revision_id INTEGER, translation_base_revision_id TEXT
);
CREATE INDEX pages_language ON pages(language,namespace);
CREATE INDEX pages_canonical ON pages(canonical_title);
CREATE TABLE relations(
 source_page_id INTEGER NOT NULL, source_revision_id INTEGER, relation_type TEXT NOT NULL,
 target TEXT NOT NULL, target_page_id INTEGER, extraction_source TEXT NOT NULL, details_json TEXT
);
CREATE INDEX relations_source ON relations(source_page_id,relation_type);
CREATE INDEX relations_target ON relations(target);
CREATE TABLE entities(
 entity_id TEXT PRIMARY KEY, source_page_id INTEGER NOT NULL, source_revision_id INTEGER,
 canonical_title TEXT NOT NULL, internal_name TEXT, prototype_type TEXT, category TEXT,
 name_en TEXT, name_zh TEXT, name_zh_tw TEXT, is_archive INTEGER NOT NULL,
 fields_json TEXT NOT NULL, recipes_json TEXT NOT NULL
);
CREATE INDEX entities_name ON entities(internal_name);
CREATE TABLE entity_attributes(
 entity_id TEXT NOT NULL, ordinal INTEGER NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
 source_page_id INTEGER NOT NULL, source_revision_id INTEGER,
 PRIMARY KEY(entity_id,ordinal)
);
CREATE INDEX attributes_key ON entity_attributes(key);
CREATE TABLE recipes(
 recipe_id TEXT PRIMARY KEY, entity_id TEXT NOT NULL, source_field TEXT NOT NULL,
 variant TEXT NOT NULL, parse_status TEXT NOT NULL, raw TEXT NOT NULL,
 details_json TEXT NOT NULL, source_page_id INTEGER NOT NULL, source_revision_id INTEGER
);
CREATE TABLE translations(
 locale TEXT NOT NULL, key TEXT NOT NULL, value_raw TEXT NOT NULL, value_text TEXT NOT NULL,
 source_page_id INTEGER NOT NULL, source_revision_id INTEGER, ordinal INTEGER NOT NULL
);
CREATE INDEX translations_key ON translations(key,locale);
CREATE TABLE media(
 name TEXT PRIMARY KEY, title TEXT, source_url TEXT, sha1 TEXT, size INTEGER, mime TEXT,
 local_path TEXT, metadata_json TEXT NOT NULL
);
CREATE TABLE page_tables(
 page_id INTEGER NOT NULL, revision_id INTEGER, ordinal INTEGER NOT NULL,
 caption TEXT, rows_json TEXT NOT NULL, class TEXT, context TEXT,
 PRIMARY KEY(page_id,ordinal)
);
CREATE TABLE chunks(
 chunk_id TEXT PRIMARY KEY, page_id INTEGER NOT NULL, revision_id INTEGER,
 ordinal INTEGER NOT NULL, language TEXT NOT NULL, section TEXT, text TEXT NOT NULL,
 source_url TEXT NOT NULL, text_source TEXT NOT NULL
);
CREATE INDEX chunks_page ON chunks(page_id);
"""


def build(data_dir):
    data_dir = Path(data_dir)
    raw_dir = data_dir / "raw" / "pages"
    exports_dir = data_dir / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    db_temp = data_dir / "wiki.sqlite.building"
    if db_temp.exists():
        db_temp.unlink()
    db = sqlite3.connect(db_temp)
    db.execute("PRAGMA journal_mode=OFF")
    db.execute("PRAGMA synchronous=OFF")
    db.executescript(SCHEMA)
    siteinfo = load_json(data_dir / "raw" / "meta" / "siteinfo.json", {})
    rights = siteinfo.get("query", {}).get("rightsinfo", {})
    license_text = rights.get("text", "see source Wiki copyright page")
    report = {
        "schema_version": SCHEMA_VERSION,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "source_site": SITE,
        "license": rights,
        "scope": {"reader_namespaces": sorted(READER_NAMESPACES), "reader_languages": sorted(TARGET_LANGUAGES), "raw_scope": "all downloaded pages, all namespaces and languages"},
        "counts": Counter(), "languages": Counter(), "target_languages": Counter(),
        "warnings": [], "missing_source_content": [], "target_missing_render": [],
        "render_revision_mismatches": [], "infobox_without_fields": [],
        "recipe_parse_status": Counter(), "stale_source_revisions": [], "render_warnings": [],
        "auxiliary_infobox_records": [],
    }
    translation_maps = {locale: {} for locale in ("zh", "zh-tw")}
    inventory = load_json(data_dir / "raw" / "meta" / "inventory.json", [])
    if isinstance(inventory, dict):
        inventory = inventory.get("pages", [])
    inventory_map = {p["pageid"]: p for p in inventory}
    all_page_files = sorted(raw_dir.glob("*.json"), key=lambda path: (not path.stem.isdigit(), int(path.stem) if path.stem.isdigit() else path.stem))
    page_files = [p for p in all_page_files if not inventory_map or (p.stem.isdigit() and int(p.stem) in inventory_map)]
    report["counts"]["retained_raw_files_outside_inventory"] = len(all_page_files) - len(page_files)
    if not page_files:
        raise RuntimeError(f"No source pages found in {raw_dir}; run the downloader first")
    # First pass establishes a title map and the dictionaries needed for display names.
    titles = {}
    title_redirects = {}
    translation_records = []
    active_files = []
    for path in page_files:
        page = load_json(path)
        revision, _, page_content = source_content(page)
        expected_revision = inventory_map.get(page["pageid"], {}).get("lastrevid")
        if expected_revision and revision.get("revid") != expected_revision:
            report["stale_source_revisions"].append({"page_id": page["pageid"], "expected_revision_id": expected_revision, "downloaded_revision_id": revision.get("revid")})
            continue
        active_files.append(path)
        titles[page["title"].replace("_", " ")] = page["pageid"]
        target = redirect_target(page_content)
        if target:
            title_redirects[page["title"].replace("_", " ")] = target.replace("_", " ")
        if page["title"] in {"Template:Translation/zh", "Template:Translation/zh-tw"}:
            revision, _, content = source_content(page)
            locale = language_title(page["title"])[0]
            for ordinal, entry in enumerate(translation_entries(content or "")):
                record = {"locale": locale, **entry, "source_page_id": page["pageid"], "source_revision_id": revision.get("revid"), "ordinal": ordinal}
                translation_records.append(record)
                # MediaWiki #switch selects the first matching duplicate key.
                translation_maps[locale].setdefault(entry["key"].replace("_", " "), entry["value_text"])

    namespace_names = {}
    for item in siteinfo.get("query", {}).get("namespaces", {}).values():
        name = item.get("name", item.get("*", ""))
        if name:
            namespace_names[name.lower()] = name
            namespace_names[item.get("canonical", name).lower()] = name
    namespace_names.update({name.lower(): name for name in ("Template", "Infobox", "Module", "Archive", "Category", "File", "Tutorial", "Help", "Factorio", "User", "Talk") if name.lower() not in namespace_names})

    def resolve_target(title):
        if title in titles:
            return titles[title]
        if ":" in title:
            prefix, suffix = title.split(":", 1)
            if prefix.lower() in namespace_names and suffix:
                title = namespace_names[prefix.lower()] + ":" + suffix[0].upper() + suffix[1:]
        elif title:
            title = title[0].upper() + title[1:]
        return titles.get(title)

    def archived_entity(entity_title):
        if "Archive:" + entity_title in titles and entity_title not in titles:
            return True
        visited = set()
        while entity_title in title_redirects and entity_title not in visited:
            visited.add(entity_title)
            entity_title = title_redirects[entity_title].split("#", 1)[0]
            if entity_title.startswith("Archive:"):
                return True
        return False
    export_names = ("pages", "entities", "relations", "chunks", "translations")
    export_files = {name: (exports_dir / (name + ".jsonl.building")).open("w", encoding="utf-8") for name in export_names}

    def emit(name, record):
        export_files[name].write(dumps(record) + "\n")

    for record in translation_records:
        db.execute("INSERT INTO translations VALUES(?,?,?,?,?,?,?)", tuple(record[key] for key in ("locale", "key", "value_raw", "value_text", "source_page_id", "source_revision_id", "ordinal")))
        emit("translations", record)
    report["counts"]["translations"] = len(translation_records)

    try:
        for index, path in enumerate(active_files):
            page = load_json(path)
            page_id, title, namespace = page["pageid"], page["title"], page["ns"]
            revision, slot, content = source_content(page)
            rev_id = revision.get("revid")
            language, canonical = language_title(title)
            is_target = namespace in READER_NAMESPACES and language in TARGET_LANGUAGES
            is_archive = namespace == 3004 or canonical.startswith("Archive:") or "(archived)" in canonical.lower()
            redirect = redirect_target(content)
            is_redirect = bool(redirect or page.get("redirect"))
            url = page_url(title)
            rendered_path = data_dir / "raw" / "rendered" / f"{page_id}.json"
            render_wrapper = load_json(rendered_path, {})
            parsed = render_wrapper.get("parse", {})
            rendered = parsed.get("text", "")
            if isinstance(rendered, dict):
                rendered = rendered.get("*", "")
            render_rev = parsed.get("revid")
            if parsed and render_rev and rev_id and render_rev != rev_id:
                report["render_revision_mismatches"].append({"page_id": page_id, "source_revision_id": rev_id, "render_revision_id": render_rev})
                parsed, rendered = {}, ""
            if parsed.get("parsewarnings"):
                report["render_warnings"].append({"page_id": page_id, "revision_id": render_rev, "warnings": parsed["parsewarnings"]})
            if content is None:
                report["missing_source_content"].append(page_id)
            if rendered:
                plain, page_tables = parse_html(rendered, translation_maps.get(language))
                text_source = "rendered_html"
                report["counts"]["rendered_pages"] += 1
            else:
                plain, page_tables = content or "", []
                text_source = "wikitext_fallback"
                if is_target and not is_redirect:
                    report["target_missing_render"].append(page_id)
            display_title = parsed.get("displaytitle", "")
            if display_title:
                display_title = parse_html(display_title)[0]
            else:
                display_title = translation_maps.get(language, {}).get(canonical, canonical if language in {"zh", "zh-tw"} else title)
            translation_base = None
            if language in {"zh", "zh-tw"}:
                for template in templates(content or ""):
                    if template["name"].lower().replace("_", " ") == "translation verification":
                        translation_base = next((p["value"] for p in template["parameters"] if p["key"].lower() == "revisionid"), None)
                        break
            row = (page_id, title, namespace, language, canonical, display_title, rev_id, revision.get("timestamp"), url, license_text, slot.get("contentmodel", page.get("contentmodel")), int(is_redirect), redirect, int(is_archive), int(is_target), content, plain, text_source, revision.get("sha1"), str(path.relative_to(data_dir)), str(rendered_path.relative_to(data_dir)) if rendered_path.exists() else None, render_rev, translation_base)
            db.execute("INSERT INTO pages VALUES(" + ",".join("?" for _ in row) + ")", row)
            report["counts"]["pages"] += 1
            report["languages"][language] += 1
            report["counts"]["redirects"] += int(is_redirect)
            report["counts"]["archived_pages"] += int(is_archive)
            if is_target:
                report["counts"]["target_pages"] += 1
                report["target_languages"][language] += 1

            relation_records = []
            seen_relations = set()
            rel_source = "rendered_html" if parsed else "wikitext"
            incoming = list(rendered_relations(parsed)) if parsed else list(fallback_relations(content or ""))
            if redirect:
                incoming.append(("redirect", redirect, {}))
            if language != "en":
                incoming.append(("translation_of", canonical, {"language": language}))
            for kind, target, details in incoming:
                target = target.replace("_", " ")
                key = kind, target
                if key in seen_relations:
                    continue
                seen_relations.add(key)
                lookup = target.split("#", 1)[0]
                target_id = resolve_target(lookup)
                record = {"source_page_id": page_id, "source_revision_id": rev_id, "relation_type": kind, "target": target, "target_page_id": target_id, "extraction_source": rel_source, "details": details}
                db.execute("INSERT INTO relations VALUES(?,?,?,?,?,?,?)", (page_id, rev_id, kind, target, target_id, rel_source, dumps(details)))
                emit("relations", record)
                relation_records.append(record)
                report["counts"]["relations"] += 1
            for ordinal, table in enumerate(page_tables):
                db.execute("INSERT INTO page_tables VALUES(?,?,?,?,?,?,?)", (page_id, render_rev or rev_id, ordinal, table["caption"], dumps(table["rows"]), table["class"], table["context"]))
                report["counts"]["tables"] += 1

            if is_target:
                page_record = {
                    "page_id": page_id, "title": title, "display_title": display_title,
                    "namespace": namespace, "language": language, "canonical_title": canonical,
                    "revision_id": rev_id, "revision_timestamp": revision.get("timestamp"),
                    "source_url": url, "revision_url": revision_url(rev_id), "license": license_text, "is_redirect": is_redirect,
                    "redirect_target": redirect, "is_archive": is_archive,
                    "text": plain, "text_source": text_source, "wikitext": content,
                    "raw_path": str(path.relative_to(data_dir)),
                    "render_revision_id": render_rev, "translation_base_revision_id": translation_base,
                    "categories": [r["target"] for r in relation_records if r["relation_type"] == "category"],
                    "sections": parsed.get("sections", []), "tables": page_tables,
                    "properties": parsed.get("properties", []), "parsewarnings": parsed.get("parsewarnings", []),
                }
                emit("pages", page_record)
                if not is_redirect:
                    for ordinal, (section, chunk) in enumerate(chunk_text(plain)):
                        digest = hashlib.sha256(chunk.encode()).hexdigest()[:12]
                        chunk_id = f"{page_id}:{rev_id}:{ordinal}:{digest}"
                        record = {"chunk_id": chunk_id, "page_id": page_id, "revision_id": rev_id, "ordinal": ordinal, "language": language, "section": section, "text": chunk, "source_url": url, "revision_url": revision_url(rev_id), "text_source": text_source, "title": title, "display_title": display_title, "is_archive": is_archive, "canonical_title": canonical}
                        db.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?,?)", tuple(record[k] for k in ("chunk_id", "page_id", "revision_id", "ordinal", "language", "section", "text", "source_url", "text_source")))
                        emit("chunks", record)
                        report["counts"]["chunks"] += 1

            if namespace == 3002 and not is_redirect:
                entity_title = title.split(":", 1)[-1]
                if entity_title not in titles and "Archive:" + entity_title not in titles:
                    report["auxiliary_infobox_records"].append({"page_id": page_id, "title": title, "reason": "No matching article or Archive article; preserved in raw/pages but excluded from game entities."})
                    continue
                fields = infobox_fields(content or "")
                if not fields:
                    report["infobox_without_fields"].append({"page_id": page_id, "title": title})
                values = {p["key"]: p["value"] for p in fields}
                # Preserve archived subpage naming separately, never coalesce it.
                entity_archive = is_archive or archived_entity(entity_title) or bool(re.search(r"(?:^|/)(?:archive|archived)(?:/|$)|\(archived\)|/\d+\.\d+(?:\.\d+)?$", entity_title, re.I))
                entity_id = f"wiki-infobox:{page_id}"
                recipes = []
                for parameter in fields:
                    key = parameter["key"]
                    if key == "recipe" or key.endswith("-recipe") or key in {"recycling-results", "space-age-recycling-results"}:
                        recipe = parse_recipe(parameter["value"], key)
                        recipe.update({"recipe_id": f"{entity_id}:{parameter['ordinal']}", "variant": "space-age" if key.startswith("space-age-") else "expensive" if "expensive" in key else "base-or-unspecified", "source_page_id": page_id, "source_revision_id": rev_id})
                        recipes.append(recipe)
                        db.execute("INSERT INTO recipes VALUES(?,?,?,?,?,?,?,?,?)", (recipe["recipe_id"], entity_id, key, recipe["variant"], recipe["parse_status"], recipe["raw"], dumps(recipe), page_id, rev_id))
                        report["recipe_parse_status"][recipe["parse_status"]] += 1
                        report["counts"]["recipes"] += 1
                    db.execute("INSERT INTO entity_attributes VALUES(?,?,?,?,?,?)", (entity_id, parameter["ordinal"], key, parameter["value"], page_id, rev_id))
                entity = {
                    "entity_id": entity_id, "canonical_title": entity_title,
                    "source_page_id": page_id, "source_revision_id": rev_id, "source_url": url, "revision_url": revision_url(rev_id),
                    "internal_name": values.get("internal-name"), "prototype_type": values.get("prototype-type"),
                    "category": values.get("category"), "name_en": entity_title,
                    "name_zh": translation_maps["zh"].get(entity_title),
                    "name_zh_tw": translation_maps["zh-tw"].get(entity_title),
                    "is_archive": entity_archive, "fields": fields, "recipes": recipes,
                    "field_values": values, "extraction_note": "Raw Infobox parameters; templates and conditional overrides are preserved, not evaluated.",
                }
                db.execute("INSERT INTO entities VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (entity_id, page_id, rev_id, entity_title, values.get("internal-name"), values.get("prototype-type"), values.get("category"), entity_title, entity["name_zh"], entity["name_zh_tw"], int(entity_archive), dumps(fields), dumps(recipes)))
                emit("entities", entity)
                report["counts"]["entities"] += 1
                report["counts"]["entity_attributes"] += len(fields)
            if (index + 1) % 1000 == 0:
                print(dumps({"stage": "structure", "processed": index + 1, "total": len(active_files)}), flush=True)
        media = load_json(data_dir / "raw" / "meta" / "media_inventory.json", [])
        if isinstance(media, dict):
            media = media.get("files", media.get("images", media.get("query", {}).get("allimages", [])))
        for record in media:
            db.execute("INSERT OR REPLACE INTO media VALUES(?,?,?,?,?,?,?,?)", (record["name"], record.get("title"), record.get("url"), record.get("sha1"), record.get("size"), record.get("mime"), record.get("local_path"), dumps(record)))
        report["counts"]["media"] = len(media)
        try:
            db.execute("CREATE VIRTUAL TABLE pages_fts USING fts5(title,display_title,text,content='pages',content_rowid='page_id')")
            db.execute("INSERT INTO pages_fts(pages_fts) VALUES('rebuild')")
            report["search"] = "SQLite FTS5 plus substring fallback for Chinese and short phrases"
        except sqlite3.OperationalError as error:
            report["warnings"].append(f"FTS5 unavailable: {error}; query uses substring search")
        for name in ("missing_source_content", "target_missing_render", "render_revision_mismatches", "infobox_without_fields", "stale_source_revisions", "render_warnings", "auxiliary_infobox_records"):
            report["counts"][name] = len(report[name])
        if inventory:
            downloaded_ids = {row[0] for row in db.execute("SELECT page_id FROM pages")}
            report["inventory_missing_page_ids"] = [p["pageid"] for p in inventory if p["pageid"] not in downloaded_ids]
            report["counts"]["inventory_pages"] = len(inventory)
            report["counts"]["inventory_missing_page_ids"] = len(report["inventory_missing_page_ids"])
        for key, value in (("schema_version", SCHEMA_VERSION), ("build_report", report), ("siteinfo", siteinfo)):
            db.execute("INSERT INTO metadata VALUES(?,?)", (key, dumps(value)))
        db.commit()
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"SQLite integrity_check failed: {integrity}")
        db.close()
        db_temp.replace(data_dir / "wiki.sqlite")
        for name, file in export_files.items():
            file.close()
            (exports_dir / (name + ".jsonl.building")).replace(exports_dir / (name + ".jsonl"))
        (data_dir / "structure_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(dumps({"database": str(data_dir / "wiki.sqlite"), "counts": report["counts"], "target_languages": report["target_languages"], "warnings": report["warnings"]}), flush=True)
        return report
    finally:
        for file in export_files.values():
            if not file.closed:
                file.close()
        try:
            db.close()
        except sqlite3.Error:
            pass


def query(data_dir, text, language=None, limit=10, include_archive=False):
    path = Path(data_dir) / "wiki.sqlite"
    if not path.exists():
        raise RuntimeError(f"Database not found: {path}")
    db = sqlite3.connect(f"file:{quote(str(path.resolve()))}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    where = "is_target=1 AND is_redirect=0"
    if not include_archive:
        where += " AND is_archive=0"
    params = []
    if language:
        where += " AND language=?"
        params.append(language)
    # SQL LIKE fallback is intentional: two-character Chinese entity names are
    # not word-tokenized usefully by default FTS5 tokenizers.
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = "%" + escaped + "%"
    rows = db.execute(
        f"SELECT page_id,title,display_title,language,revision_id,source_url,is_archive,text_source,"
        f"substr(text,1,800) AS excerpt FROM pages WHERE {where} AND "
        "(title LIKE ? ESCAPE '\\' OR display_title LIKE ? ESCAPE '\\' OR text LIKE ? ESCAPE '\\') "
        "ORDER BY CASE WHEN display_title=? OR title=? THEN 0 WHEN display_title LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' THEN 1 ELSE 2 END,is_archive,page_id LIMIT ?",
        params + [pattern, pattern, pattern, text, text, pattern, pattern, max(1, limit)],
    ).fetchall()
    db.close()
    print(json.dumps([dict(row) for row in rows], ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    builder = sub.add_parser("build", help="Build SQLite and JSONL exports from the raw archive")
    builder.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parents[1] / "data")
    search = sub.add_parser("query", help="Search the local text store; works with short Chinese names")
    search.add_argument("text")
    search.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parents[1] / "data")
    search.add_argument("--language", choices=sorted(TARGET_LANGUAGES))
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--include-archive", action="store_true", help="Include historical pages in search results")
    args = parser.parse_args()
    if args.command == "build":
        build(args.data_dir)
    else:
        query(args.data_dir, args.text, args.language, args.limit, args.include_archive)


if __name__ == "__main__":
    main()
