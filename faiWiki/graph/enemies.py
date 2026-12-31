"""Build enemy and nest nodes from bilingual archived Enemies tables."""
import json
from urllib.parse import unquote


def table_rows(connection, title, name_header):
    for raw, in connection.execute(
        'SELECT rows_json FROM page_tables JOIN pages USING(page_id) WHERE title=? ORDER BY ordinal', (title,)
    ):
        rows = json.loads(raw)
        if not rows or len(rows[0]) < 2 or rows[0][1]['text'] != name_header:
            continue
        headers = [cell['text'] for cell in rows[0]]
        for row in rows[1:]:
            if len(row) != len(headers):
                continue
            files = [link['href'].split('/File:', 1)[1] for link in row[0]['links'] if '/File:' in link.get('href', '')]
            if files:
                yield unquote(files[0]).casefold(), headers, row


def add_enemies(connection, nodes, names, media):
    revisions = dict(connection.execute(
        "SELECT title,revision_id FROM pages WHERE title IN ('Enemies','Enemies/zh')"
    ))
    source = f"https://wiki.factorio.com/index.php?oldid={revisions['Enemies']}"
    source_zh = f"https://wiki.factorio.com/index.php?oldid={revisions['Enemies/zh']}"
    chinese = {icon: row for icon, _, row in table_rows(connection, 'Enemies/zh', '名称')}
    added = []
    edges = []
    official_base = 'https://github.com/wube/factorio-data/blob/master/base/prototypes/entity/enemies.lua'
    official_space = 'https://github.com/wube/factorio-data/blob/master/space-age/prototypes/entity/enemies.lua'

    def field(node_id, key, value):
        existing = next((f for f in nodes[node_id]['fields'] if f['key'] == key), None)
        if existing:
            parts = existing['value'].split(' + ')
            if value not in parts:
                existing['value'] += ' + ' + value
        else:
            nodes[node_id]['fields'].append({'key': key, 'value': value})

    def relation(origin, target, kind, forward, reverse, amount=None, evidence=None):
        assert origin in nodes and target in nodes, (origin, target)
        edges.append({'source': origin, 'target': target, 'type': kind,
                      'variant': 'space-age' if nodes[origin].get('enemy_planet') in ('Gleba', 'Vulcanus') or nodes[target].get('enemy_planet') in ('Gleba', 'Vulcanus') or origin in ('Pentapod egg', 'Capture bot rocket') else 'base-or-unspecified',
                      'amount': amount, 'evidence': evidence or source})
        field(origin, forward, target + (f', {amount}' if amount is not None else ''))
        field(target, reverse, origin)

    for icon, headers, row in table_rows(connection, 'Enemies', 'Name'):
        name = row[1]['text'].strip()
        zh = chinese.get(icon)
        label = zh[1]['text'].strip() if zh else name
        nest = 'spawner' in name.lower() or 'egg raft' in name.lower()
        planet = 'Gleba' if any(word in name.lower() for word in ('wriggler', 'strafer', 'stomper', 'egg raft')) else 'Vulcanus' if 'demolisher' in name.lower() else 'Nauvis'
        description = '\n\n'.join(f"{header}\n{cell['text']}" for header, cell in zip(headers[2:], row[2:]))
        nodes[name] = {
            'id': name, 'label': label, 'type': 'enemy-spawner' if nest else 'enemy',
            'group': '虫巢' if nest else '异虫', 'icon': '/' + media[icon],
            'source': source, 'source_zh': source_zh, 'enemy_planet': planet,
            'fields': [{'key': 'enemy-details', 'value': description,
                        'value_en': description, 'value_zh': zh[2]['text'] if zh else description}],
        }
        names[name.casefold()] = name
        names[label.casefold()] = name
        added.append(name)

    # The egg's spoil result is a premature wriggler, distinct from a normal adult.
    name = 'Big premature wriggler pentapod'
    nodes[name] = {
        'id': name, 'label': '大型早衰蠕动五足虫', 'type': 'enemy', 'group': '异虫',
        'icon': '/' + media['big_premature_wriggler_pentapod.png'], 'source': source,
        'enemy_planet': 'Gleba',
        'fields': [{'key': 'enemy-details',
                    'value': 'Hatches from spoiled pentapod eggs; loses health over time.',
                    'value_en': 'Hatches from spoiled pentapod eggs; loses health over time.',
                    'value_zh': '五足虫卵变质后孵化产生，生命值随时间流失。'}],
    }
    names[name.casefold()] = name
    names[nodes[name]['label']] = name
    # Use native habitat, not a restriction on where carried eggs can hatch.
    for name in added + ['Big premature wriggler pentapod']:
        relation(nodes[name]['enemy_planet'], name, '原生生物', 'native-enemies', 'native-planet')
    for size in ['Small', 'Medium', 'Big', 'Behemoth']:
        relation('Biter spawner', f'{size} biter', '巢穴生成', 'spawns-enemies', 'spawned-by', evidence=official_base)
        relation('Spitter spawner', f'{size} spitter', '巢穴生成', 'spawns-enemies', 'spawned-by', evidence=official_base)
    relation('Spitter spawner', 'Small biter', '巢穴生成', 'spawns-enemies', 'spawned-by', evidence=official_base)
    for nest in ['Egg raft', 'Small egg raft']:
        for name in added:
            species_list = ['wriggler'] if nest == 'Small egg raft' else ['wriggler', 'strafer', 'stomper']
            if any(name.endswith(' ' + species) for species in species_list):
                relation(nest, name, '巢穴生成', 'spawns-enemies', 'spawned-by', evidence=official_space)
        relation(nest, 'Pentapod egg', '摧毁掉落', 'destruction-drops', 'dropped-by',
                 '9' if nest == 'Egg raft' else '1–3')
    relation('Biter egg', 'Big biter', '变质孵化', 'hatches-into', 'hatched-from')
    relation('Pentapod egg', 'Big premature wriggler pentapod', '变质孵化', 'hatches-into', 'hatched-from')
    for nest in ['Biter spawner', 'Spitter spawner']:
        relation(nest, 'Captive biter spawner', '捕获转化', 'capture-result', 'captured-from')
        relation('Capture bot rocket', nest, '可捕获', 'capture-targets', 'captured-with')
    relation('Captive biter spawner', 'Biter egg', '产出', 'output', 'produced-by')
    return edges
