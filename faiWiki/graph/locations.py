"""Location facts from pinned pages, route tables and explicit surface constraints."""
import json
LOCATIONS=['Nauvis','Vulcanus','Gleba','Fulgora','Aquilo','Space platform','Solar system edge','Shattered planet']
# Direct natural sources documented in these pages, not all obtainable products.
RESOURCES={'Nauvis':['Iron ore','Copper ore','Coal','Stone','Uranium ore','Crude oil','Water','Wood','Raw fish'],
'Vulcanus':['Tungsten ore','Calcite','Coal','Lava','Sulfuric acid'],
'Gleba':['Yumako','Jellynut','Stone'],
'Fulgora':['Scrap','Heavy oil'],
'Aquilo':['Ammoniacal solution','Lithium brine','Fluorine','Crude oil']}

def add_locations(c,nodes,names,media):
    terms={}
    for k,v in c.execute("SELECT key,value_text FROM translations WHERE locale='zh' ORDER BY ordinal"):terms.setdefault(k,v)
    result=[]
    def edge(a,b,kind,evidence,amount=None):
        if a in nodes and b in nodes:
            result.append({'source':a,'target':b,'type':kind,'variant':'space-age','amount':amount,'evidence':evidence})
    for name in LOCATIONS:
        row=c.execute('SELECT page_id,revision_id FROM pages WHERE title=?',(name,)).fetchone()
        if not row:continue
        source=f'https://wiki.factorio.com/index.php?oldid={row[1]}'
        n={'id':name,'label':terms.get(name,name),'type':'planet' if name in LOCATIONS[:5] else 'space-location','group':'星球与地点','icon':'/'+media[(name+'.png').replace(' ','_').casefold()],'source':source,'fields':[]}
        for raw,caption in c.execute('SELECT rows_json,caption FROM page_tables WHERE page_id=?',(row[0],)):
            if 'surface properties' in (caption or '').lower():
                for cells in json.loads(raw)[1:]:
                    if len(cells)==2:n['fields'].append({'key':'surface-'+cells[0]['text'].strip().lower().replace(' ','-'),'value':cells[1]['text']})
        nodes[name]=n
        for alias in [name,n['label']]:names[alias.casefold()]=name
    lookup={name.casefold():name for name in nodes}
    for name in LOCATIONS:
        n=nodes[name]
        for resource in RESOURCES.get(name,[]):edge(name,resource,'天然资源',n['source'])
        if RESOURCES.get(name):n['fields'].append({'key':'natural-resources','value':' + '.join(RESOURCES[name])})
        tech='Planet discovery '+name+' (research)'
        if name=='Solar system edge':tech='Stellar discovery solar system edge (research)'
        if name=='Shattered planet':tech='Promethium science pack (research)'
        tech=lookup.get(tech.casefold())
        if tech:
            edge(name,tech,'前置科技',n['source']);n['fields'].append({'key':'required-technologies','value':tech})
        routes=[]
        for raw in c.execute('SELECT t.rows_json FROM page_tables t JOIN pages p ON p.page_id=t.page_id WHERE p.title=?',(name,)):
            rows=json.loads(raw[0]);head=[x['text'].lower() for x in rows[0]] if rows else []
            if len(head)!=2 or 'distance' not in head[1] or head[0] not in ['planet','location']:continue
            for cells in rows[1:]:
                if len(cells)!=2:continue
                target=next((lookup.get((l.get('title') or '').casefold()) for l in cells[0]['links'] if lookup.get((l.get('title') or '').casefold()) in LOCATIONS),None)
                if target:
                    distance=cells[1]['text'].strip();edge(name,target,'航线连接',n['source'],distance+' km');routes.append(target)
        if routes:n['fields'].append({'key':'space-routes','value':' + '.join(dict.fromkeys(routes))})
    for name,n in list(nodes.items()):
        for field in list(n['fields']):
            base=field['key'].removeprefix('space-age-')
            if base not in ['buildable-on','crafted-on']:continue
            for token in field['value'].split('+'):
                target=lookup.get(token.strip().casefold())
                if target in LOCATIONS:
                    kind='可建造于' if base=='buildable-on' else '限定制造于'
                    edge(name,target,kind,n['source'])
                    reverse='buildable-entities' if base=='buildable-on' else 'local-recipes'
                    f=next((f for f in nodes[target]['fields'] if f['key']==reverse),None)
                    if f:f['value']+=' + '+name
                    else:nodes[target]['fields'].append({'key':reverse,'value':name})
    for target in ['Metallic asteroid chunk','Carbonic asteroid chunk','Oxide asteroid chunk']:
        edge('Space platform',target,'可收集星岩',nodes['Space platform']['source'])
    edge('Shattered planet','Promethium asteroid chunk','可收集星岩',nodes['Shattered planet']['source'])
    nodes['Space platform']['fields'].append({'key':'collectible-asteroids','value':'Metallic asteroid chunk + Carbonic asteroid chunk + Oxide asteroid chunk'})
    nodes['Shattered planet']['fields'].append({'key':'collectible-asteroids','value':'Promethium asteroid chunk'})
    return result
