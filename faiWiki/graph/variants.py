"""Terrain and resource variants and barrel recipes that the Wiki describes inside a parent page.

Rocks, chimney vents and lithium ice formations list several variants per page, each with its own yield,
health and mining time. Some variants are redirects (e.g. "Big volcanic rock" -> "Rock"). Barrel fill and empty
recipes are rows of a table on the Barrel page, with no page of their own.
"""

import json
import re
from urllib.parse import quote

TRANSLATION = re.compile(r'\{\{\s*(?:Translation|翻译)\s*\|([^{}|]+)[^{}]*\}\}', re.I)
ICON = re.compile(r'\{\{\s*Icon\s*\|\s*([^|}]+?)\s*(?:\|\s*([^|}]+?)\s*)?\}\}', re.I)
QUALIFIERS = {'big', 'huge'}


def _plain(text):
    return re.sub(r'<[^>]+>', '', TRANSLATION.sub(lambda m: m.group(1), text)).strip()


def _line_map(value):
    """Map each variant label (casefolded) to the value written for it, e.g. "A, B: 20" or "Big:<br>Ice ...".

    Lines that name variants without a value take the value from the next line (lithium ice formation)."""
    result = {}
    pending = []
    for raw in re.split(r'<br\s*/?>', value or '', flags=re.I):
        line = raw.strip()
        if not line:
            continue
        if ':' in line:
            names_part, value_part = line.split(':', 1)
        else:
            names_part, value_part = line, ''
        names = [_plain(x).casefold() for x in _split_names(names_part)]
        if not value_part.strip():
            pending.extend(names)
            continue
        for name in pending + names:
            result[name] = value_part.strip()
        pending = []
    return result


def _split_names(text):
    # Commas separate names; templates contain no commas in these fields.
    return [x for x in re.split(r',', TRANSLATION.sub(lambda m: m.group(1).replace(',', ' '), text)) if x.strip()]


def _variant_title(name, parent_title):
    """A qualifier such as "Big" forms the title with its parent ("Big lithium ice formation")."""
    if name.casefold() in QUALIFIERS:
        return f'{name.capitalize()} {parent_title[:1].lower()}{parent_title[1:]}'
    return name


def _variant_entries(expected, parent_key):
    """Yield (name, title, products) for each variant named in an Expected resources value."""
    lines = [x.strip() for x in re.split(r'<br\s*/?>', expected, flags=re.I) if x.strip()]
    pending = []
    for line in lines:
        if ':' in line:
            names_part, products = line.split(':', 1)
            products = products.strip()
            names = [n for n in (_plain(x) for x in _split_names(names_part)) if n and n.casefold() != 'time']
        else:
            # A product-only line continues the most recent name-only line.
            names, products = [], line
        if not products:
            pending.extend(names)
            continue
        if not ICON.search(products):
            pending = []
            continue
        for name in pending + names:
            yield (name, _variant_title(name, parent_key), products)
        pending = []


def _inline(text):
    """Icon templates become "Name, amount" pairs, the form the detail panel turns into item icons."""
    pairs = [f'{item.strip()}, {amount}' if amount else item.strip() for item, amount in ICON.findall(text)]
    return ' + '.join(pairs) or _plain(text)


def _icon(media, title):
    return media.get((title + '.png').replace(' ', '_').casefold())


def _curated_terms():
    import json
    from pathlib import Path
    return json.loads((Path(__file__).resolve().parent / 'translations.json').read_text(encoding='utf-8')).get('terms', {})


def _zh(title, terms):
    return terms.get(title, title)


def add_variants(connection, nodes, names, media):
    """Create variant nodes for resource pages and barrel recipe placeholders. Returns extra edges."""
    edges = []
    # Display terms: the curated dictionary first, then the Wiki's own Chinese translations.
    article_terms = {k: v for k, v in connection.execute("SELECT key,value_text FROM translations WHERE locale='zh' ORDER BY ordinal")}
    article_terms.update(_curated_terms())
    referenced = set()
    for node in nodes.values():
        for field in node['fields']:
            for part in re.split(r'\s+\+\s+|\s*=\s*|,\s*|:\s+', TRANSLATION.sub(lambda m: m.group(1), field.get('display_value', field['value']))):
                referenced.add(re.sub(r',\s*[0-9.]+$', '', part.strip()))

    # 1. Variants listed per line on a parent resource page. A name line may hold its product on the next line.
    for parent_key, parent in list(nodes.items()):
        if parent.get('group') != '资源' or not parent.get('icon'):
            continue
        fields = {f['key']: f.get('display_value', f['value']) for f in parent['fields']}
        expected = fields.get('expected-resources')
        if not expected or '{{' not in expected:
            continue
        health = _line_map(fields.get('health', ''))
        mining = _line_map(fields.get('mining-time', ''))
        for plain, title, products in _variant_entries(expected, parent_key):
            key = plain.casefold()
            if title in nodes or title.casefold() in names:
                continue
            icon = _icon(media, title)
            node = {'id': title, 'label': _zh(title, article_terms), 'type': 'resource', 'group': '资源',
                    'icon': '/' + icon if icon else parent['icon'], 'source': parent['source'],
                    'fields': [{'key': 'expected-resources', 'value': products}],
                    'variant_of': parent_key}
            if key in health:
                node['fields'].append({'key': 'health', 'value': health[key]})
            if key in mining:
                node['fields'].append({'key': 'mining-time', 'value': mining[key]})
            nodes[title] = node
            names[title.casefold()] = title
            edges.append({'source': title, 'target': parent_key, 'type': '变体', 'variant': 'base-or-unspecified', 'amount': None, 'evidence': parent['source']})
            for item, amount in ICON.findall(products):
                product = names.get(item.strip().casefold())
                if product and product != title:
                    edges.append({'source': title, 'target': product, 'type': '产出', 'variant': 'base-or-unspecified', 'amount': amount or None, 'evidence': parent['source']})
        # Parent page: list each variant once with its own yield, so the detail panel reads per variant.
        rows = []
        for plain, title, products in _variant_entries(expected, parent_key):
            rows.append(f'{title}: {_inline(products)}')
        if rows:
            # Display-only copy: the raw expected-resources field stays intact for the yield edges built later.
            parent['fields'].append({'key': 'variant-yields', 'value': '\n'.join(rows), 'ordinal': -2, 'named': False})
            health_rows = [f'{title}: {health[plain.casefold()]}' for plain, title, _ in _variant_entries(expected, parent_key) if plain.casefold() in health]
            if health_rows:
                parent['fields'] = [f for f in parent['fields'] if f['key'] != 'health' or 'variant' in f]
                parent['fields'].append({'key': 'health', 'value': '\n'.join(health_rows), 'ordinal': -2, 'named': False, 'variant': True})
            mining_rows = [f'{title}: {mining[plain.casefold()]}' for plain, title, _ in _variant_entries(expected, parent_key) if plain.casefold() in mining]
            if mining_rows:
                parent['fields'] = [f for f in parent['fields'] if f['key'] != 'mining-time' or 'variant' in f]
                parent['fields'].append({'key': 'mining-time', 'value': '\n'.join(mining_rows), 'ordinal': -2, 'named': False, 'variant': True})

    # 2. Redirects that are referenced in the data and point at a resource (e.g. Big volcanic rock -> Rock).
    for title, target in connection.execute("SELECT title,redirect_target FROM pages WHERE namespace=0 AND language='en' AND is_redirect=1"):
        if title not in referenced or title in nodes or title.casefold() in names or not target:
            continue
        parent = names.get(target.replace('_', ' ').casefold())
        if not parent or nodes[parent].get('group') != '资源':
            continue
        icon = _icon(media, title)
        if not icon:
            continue
        nodes[title] = {'id': title, 'label': title, 'type': 'resource', 'group': '资源', 'icon': '/' + icon,
                        'source': 'https://wiki.factorio.com/' + quote(title.replace(' ', '_'), safe='/#:'),
                        'fields': [{'key': 'reference-page', 'value': target.replace('_', ' ')}], 'variant_of': parent, 'reference_only': True}
        names[title.casefold()] = title
        edges.append({'source': title, 'target': parent, 'type': '变体', 'variant': 'base-or-unspecified', 'amount': None, 'evidence': nodes[parent]['source']})

    # 3. Barrel and similar process rows without a page: placeholder recipes, filled by enrich_recipe_tables.
    for raw, in connection.execute("SELECT t.rows_json FROM page_tables t JOIN pages p ON p.page_id=t.page_id WHERE p.namespace=0 AND p.language='en'"):
        rows = json.loads(raw)
        if not rows:
            continue
        headers = [x['text'].strip().lower() for x in rows[0]]
        if 'process' not in headers or 'output' not in headers:
            continue
        for row in rows[1:]:
            if len(row) != len(headers):
                continue
            process = row[headers.index('process')]
            name = next((x.strip() for x in process['text'].splitlines() if x.strip()), '')
            # Only barrel fill/empty rows; other tables also have a Process column.
            if not re.match(r'(?:Fill|Empty) .+ barrel$', name) or name.casefold() in names:
                continue
            icon = _icon(media, name)
            if not icon:
                continue
            nodes[name] = {'id': name, 'label': name, 'type': 'recipe', 'group': '配方', 'icon': '/' + icon,
                           'fields': [], 'source': 'https://wiki.factorio.com/' + quote(name.replace(' ', '_'), safe='/#:'),
                           'reference_only': True, 'reference_target': 'Barrel'}
            names[name.casefold()] = name
    return edges


def barrel_recipe(cell_text):
    """Parse a barrel table cell into "Name, amount" pairs.

    Cells read "1 / Fluoroketone (hot) / 50 / Time / 0.2": a leading bare number is the barrel count for the row,
    and a name followed by a bare number is that ingredient's amount. "Time" is crafting time, not an ingredient.
    """
    lines = [x.strip() for x in cell_text.splitlines() if x.strip()]
    items = []
    for i, line in enumerate(lines):
        if re.fullmatch(r'[0-9.]+', line) or line in ('+', '=') or line.casefold() == 'time':
            continue
        if i + 1 < len(lines) and re.fullmatch(r'[0-9.]+', lines[i + 1]):
            items.append(f'{line}, {lines[i + 1]}')
        else:
            items.append(f'{line}, 1')
    return ' + '.join(items)
