"""Keep independently illustrated Wiki recipe/variant redirects distinct from products."""
from urllib.parse import quote
try:
    from .variants import barrel_recipe
except ImportError:
    from variants import barrel_recipe

def add_recipe_references(connection,nodes,names,media):
    terms={}
    for key,value in connection.execute("SELECT key,value_text FROM translations WHERE locale='zh' ORDER BY ordinal"):
        terms.setdefault(key,value)
    references=set()
    for node in nodes.values():
        for field in node['fields']:
            if field['key'].removeprefix('space-age-') in {'consumers','producers','effects','recycling-results'}:
                references.update(p.strip().split(',')[0].strip() for p in field['value'].split('+'))
    for title,target,revision in connection.execute("SELECT title,redirect_target,revision_id FROM pages WHERE namespace=0 AND language='en' AND is_redirect=1"):
        icon=media.get((title+'.png').replace(' ','_').casefold())
        if title not in references or title in nodes or not icon or not target:
            continue
        # This is a reference entry, not a copy of the destination's default recipe.
        node={'id':title,'label':terms.get(title,title),'type':'item' if title.endswith(' barrel') and not title.startswith(('Fill ','Empty ')) else 'recipe',
              'group':'材料与中间产物' if title.endswith(' barrel') and not title.startswith(('Fill ','Empty ')) else '配方',
              'icon':'/'+icon,'fields':[{'key':'reference-page','value':target.replace('_',' ')}],
              'source':'https://wiki.factorio.com/'+quote(target.replace(' ','_'),safe='/#:'),
              'reference_revision_url':f'https://wiki.factorio.com/index.php?oldid={revision}',
              'reference_target':target,'reference_only':True}
        nodes[title]=node
        for name in (title,node['label']):names[name.casefold()]=title

def enrich_recipe_tables(connection,nodes):
    import json,re
    lookup={k.casefold():k for k in nodes}
    def expression(cell):
        text=cell['text']
        return ' + '.join(re.sub(r'\s+',' ',part).strip() for part in re.sub(r'([^\n]+)\n\s*(\d+(?:\.\d+)?)',r'\1, \2',text).split('+'))
    for raw,page,revision in connection.execute("SELECT t.rows_json,p.title,p.revision_id FROM page_tables t JOIN pages p ON p.page_id=t.page_id WHERE p.namespace=0 AND p.language='en' ORDER BY p.page_id,t.ordinal"):
        rows=json.loads(raw)
        if not rows:continue
        headers=[x['text'].strip().lower() for x in rows[0]]
        if not {'process','input','output'}.issubset(headers) or not {'made in','machine'}&set(headers):continue
        ix={v:headers.index(v) for v in headers}
        if 'made in' not in ix:ix['made in']=ix['machine']  # Barrel tables name the column Machine
        for row in rows[1:]:
            if len(row)!=len(headers) or any(x.get('rowspan','1')!='1' or x.get('colspan','1')!='1' for x in row):continue
            process=row[ix['process']]
            candidates=[x.get('title','') for x in process.get('links',[])]+process['text'].splitlines()
            key=next((lookup[x.strip().casefold()] for x in candidates if x.strip().casefold() in lookup),None)
            if not key or not nodes[key].get('reference_only'):continue
            n=nodes[key]
            if n.get('recipe_table'):continue
            inp,out=row[ix['input']],row[ix['output']]
            # A barrel row is either Fill (fluid in, filled barrel out) or Empty (barrel in, fluid out); the barrel is named by the row.
            if key.casefold().startswith('empty '):
                inputs_text=f'{key}, 1'; outputs_text=barrel_recipe(out['text'])
            else:
                inputs_text=barrel_recipe(inp['text']); outputs_text=f'{key}, 1'
            fields=[{'key':'recipe','value':inputs_text+' = '+outputs_text}, {'key':'output','value':outputs_text.split(' = ')[-1]}]
            for header,field in [('made in','producers'),('required technology','required-technologies')]:
                if header in ix:
                    cell=row[ix[header]]; titles=list(dict.fromkeys(x.get('title') for x in cell['links'] if x.get('title') and x.get('title')!='Space Age'))
                    fields.append({'key':field,'value':' + '.join(titles) or cell['text']})
            n['recipe_variant']='space-age' if any('Space_age_icon' in i.get('src','') for i in process.get('images',[])) else 'base-or-unspecified'
            n['fields']=fields;n['reference_only']=False;n['recipe_table']={'page':page,'revision':revision,'row':row}
            n['source']=f'https://wiki.factorio.com/index.php?oldid={revision}'
            n['recipe_edges']=[]
            for cell,kind in [(inp,'需要原料'),(out,'产出')]:
                for link in cell['links']:
                    if (link.get('title') or '').casefold()=='time':continue  # crafting time is not an ingredient
                    target=lookup.get((link.get('title') or '').casefold())
                    if target:n['recipe_edges'].append((target,kind))
