"""Asteroid entities and occurrence links from archived Wiki and Wube definitions."""
import json

SOURCE = 'https://github.com/wube/factorio-data/blob/master/space-age/prototypes/planet/asteroid-spawn-definitions.lua'
MATERIALS = {'Metallic': '金属', 'Carbonic': '碳质', 'Oxide': '氧化', 'Promethium': '钷素'}
SIZES = {'Small': ('小型', 100), 'Medium': ('中型', 400), 'Big': ('大型', 2000), 'Huge': ('巨型', 5000)}
# Presence anywhere along the route, not a constant density or a spawn probability.
ROUTES = [
    ('Nauvis', 'Vulcanus', ['Chunk', 'Medium']),
    ('Nauvis', 'Gleba', ['Chunk', 'Medium']),
    ('Nauvis', 'Fulgora', ['Chunk', 'Medium']),
    ('Vulcanus', 'Gleba', ['Chunk', 'Medium']),
    ('Gleba', 'Fulgora', ['Chunk', 'Medium']),
    ('Gleba', 'Aquilo', ['Chunk', 'Medium', 'Big']),
    ('Fulgora', 'Aquilo', ['Chunk', 'Medium', 'Big']),
    ('Aquilo', 'Solar system edge', ['Chunk', 'Big', 'Huge']),
    ('Solar system edge', 'Shattered planet', ['Huge']),
]


def asteroid_id(material, size):
    return f'{material} asteroid chunk' if size == 'Chunk' else f'{size} {material.lower()} asteroid'


def add_asteroids(connection, nodes, names, media):
    revision = connection.execute("SELECT revision_id FROM pages WHERE title='Asteroids'").fetchone()[0]
    wiki = f'https://wiki.factorio.com/index.php?oldid={revision}'
    edges = []

    def relate(source, target, kind, evidence, amount=None):
        assert source in nodes and target in nodes, (source, target)
        edges.append(dict(source=source, target=target, type=kind, variant='space-age',
                          amount=amount, evidence=evidence))

    def references(node, key, targets):
        node['fields'].append({'key': key, 'value': ' + '.join(targets)})

    for material, label in MATERIALS.items():
        for size, (size_label, health) in SIZES.items():
            name = asteroid_id(material, size)
            icon = media[(name + '.png').replace(' ', '_').casefold()]
            nodes[name] = {
                'id': name, 'label': size_label + label + '星岩', 'type': 'asteroid',
                'group': '星岩', 'icon': '/' + icon, 'source': wiki,
                'fields': [
                    {'key': 'health', 'value': str(health * (2 if material == 'Promethium' else 1))},
                    {'key': 'asteroid-size', 'value': size + ' asteroid'},
                    {'key': 'asteroid-material', 'value': material},
                    {'key': 'natural-spawn', 'value': 'No (fragmentation only)' if size == 'Small' else 'See occurrence links'},
                ],
            }
            names[name.casefold()] = name
            names[nodes[name]['label']] = name

    for material in MATERIALS:
        for size, child, amount in [('Small', 'Chunk', 2), ('Medium', 'Small', 3),
                                    ('Big', 'Medium', 3), ('Huge', 'Big', 3)]:
            name, target = asteroid_id(material, size), asteroid_id(material, child)
            relate(name, target, '破碎产生', wiki, amount)
            references(nodes[name], 'fragmentation-results', [f'{target}, {amount}'])
            references(nodes[target], 'fragmentation-sources', [name])

    # Read actual orbit distributions rather than inferring them from route endpoints.
    for planet in ['Nauvis', 'Vulcanus', 'Gleba', 'Fulgora', 'Aquilo']:
        tables = {}
        for caption, raw in connection.execute(
            'SELECT caption,rows_json FROM page_tables JOIN pages USING(page_id) WHERE title=?', (planet,)
        ):
            if caption in ('Asteroid Spawning Types', 'Asteroid Spawning Sizes'):
                tables[caption] = [[cell['text'] for cell in row] for row in json.loads(raw)][1:]
        materials = [(row[0].split()[0], float(row[1])) for row in tables['Asteroid Spawning Types']]
        sizes = [(row[0], float(row[1])) for row in tables['Asteroid Spawning Sizes']]
        targets = []
        for material, weight in materials:
            if weight <= 0:
                continue
            for size, rate in sizes:
                if rate <= 0:
                    continue
                target = asteroid_id(material, size)
                targets.append(target)
                relate(planet, target, '轨道生成', nodes[planet]['source'])
        references(nodes[planet], 'orbit-asteroids', targets)
        nodes[planet]['fields'].append({'key': 'asteroid-ratio', 'value': ' / '.join(str(int(w)) for _, w in materials)})

    # The system edge spawn profile has chunks and huge common asteroids.
    targets = [asteroid_id(m, s) for m in list(MATERIALS)[:3] for s in ['Chunk', 'Huge']]
    references(nodes['Solar system edge'], 'orbit-asteroids', targets)
    for target in targets:
        relate('Solar system edge', target, '轨道生成', SOURCE)

    for origin, destination, sizes in ROUTES:
        name = f'{origin} — {destination} route'
        label = f"{nodes[origin]['label']} — {nodes[destination]['label']}航线"
        route = {'id': name, 'label': label, 'type': 'space-route', 'group': '星际航线',
                 'icon': nodes['Space platform']['icon'], 'source': SOURCE, 'fields': []}
        nodes[name] = route
        names[name.casefold()] = name
        names[label.casefold()] = name
        materials = list(MATERIALS) if destination == 'Shattered planet' else list(MATERIALS)[:3]
        targets = [asteroid_id(m, s) for m in materials for s in sizes]
        references(route, 'route-endpoints', [origin, destination])
        references(route, 'route-asteroids', targets)
        route['fields'].append({'key': 'asteroid-occurrence-note', 'value': 'Natural spawns somewhere along the route; density and composition vary with position.'})
        for endpoint in [origin, destination]:
            relate(endpoint, name, '连接航线', SOURCE)
            references(nodes[endpoint], 'asteroid-routes', [name])
        for target in targets:
            relate(name, target, '沿途生成', SOURCE)
    occurrences = {}
    for edge in edges:
        if edge['type'] in ('轨道生成', '沿途生成'):
            occurrences.setdefault(edge['target'], []).append(edge['source'])
    for target, locations in occurrences.items():
        references(nodes[target], 'asteroid-locations', locations)
    return edges
