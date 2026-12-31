"""Expand the archived Wiki's Icon/special aliases without guessing capabilities."""
import re

REFERENCE_FIELDS = {'producers', 'consumers', 'equipment', 'equipped-in',
                    'used-as-ammo-by', 'used-as-fuel-by', 'valid-fuel', 'effects'}

def load_reference_groups(connection):
    row = connection.execute("SELECT wikitext,revision_id FROM pages WHERE title='Template:Icon/special'").fetchone()
    if not row:
        return {}
    source = f'https://wiki.factorio.com/index.php?oldid={row[1]}'
    groups = {}
    for branch in re.finditer(r'^\|\s*([^=\n]+)=\s*([\s\S]*?)(?=^\|\s|\Z)', row[0], re.M):
        targets = list(dict.fromkeys(re.findall(r'\{\{Icon\|([^|{}\n]+)\|', branch[2])))
        if not targets:
            continue
        for alias in branch[1].split('|'):
            alias = alias.strip().casefold()
            if alias and alias != '#default':
                groups[alias] = {'targets': targets, 'source': source}
    return groups

def expand_references(fields, groups, entity_names):
    """Preserve raw value; expose a separate display_value, shared with graph edges.

    Space Age entries remain explicit source entries: a Big mining drill or
    Foundry is never added merely because it resembles a base-game machine.
    """
    for field in fields:
        if field['key'].removeprefix('space-age-') not in REFERENCE_FIELDS:
            continue
        parts, evidence = [], []
        for token in field['value'].split('+'):
            token = token.strip()
            group = groups.get(token.casefold())
            if group and all(t in entity_names for t in group['targets']):
                parts.extend(group['targets'])
                evidence.append({'alias': token, **group})
            else:
                parts.append(token)
        if evidence:
            field['display_value'] = ' + '.join(dict.fromkeys(parts))
            field['reference_expansions'] = evidence
