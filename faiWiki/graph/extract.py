"""Build graph objects from a local read-only Wiki archive."""
import collections, json, re, sqlite3
from pathlib import Path
from .enemies import add_enemies
from .asteroids import add_asteroids
from .locations import add_locations
from .recipe_references import add_recipe_references,enrich_recipe_tables
from .variants import add_variants
from .reference_groups import load_reference_groups,expand_references
# Fallback groups for Infobox pages whose category field is empty.
PROTOTYPE_GROUPS={'fluid':'流体','assembling-machine':'生产设备与工具','furnace':'生产设备与工具','mining-drill':'生产设备与工具','lab':'生产设备与工具','boiler':'生产设备与工具','generator':'生产设备与工具','reactor':'生产设备与工具','solar-panel':'生产设备与工具','accumulator':'生产设备与工具','beacon':'生产设备与工具','module':'生产设备与工具','offshore-pump':'生产设备与工具','heat-pipe':'生产设备与工具','lightning-attractor':'生产设备与工具','agricultural-tower':'生产设备与工具','pump':'物流与运输','display-panel':'物流与运输','selector-combinator':'物流与运输','arithmetic-combinator':'物流与运输','decider-combinator':'物流与运输','constant-combinator':'物流与运输','power-switch':'物流与运输','programmable-speaker':'物流与运输','ammo':'战斗与防御','gun':'战斗与防御','armor':'战斗与防御','projectile':'战斗与防御','inventory-bonus-equipment':'战斗与防御','space-platform-hub':'太空设施','space-platform-starter-pack':'太空设施','thruster':'太空设施','cargo-bay':'太空设施','item':'材料与中间产物','capsule':'材料与中间产物','tile':'材料与中间产物'}

def load(database):
 c=sqlite3.connect(Path(database).resolve().as_uri()+'?mode=ro',uri=True); c.row_factory=sqlite3.Row
 nodes={}; edges=[]; names={}
 media={r['name'].replace(' ','_').casefold():r['local_path'] for r in c.execute('select name,local_path from media')}
 conversion_source=c.execute("SELECT wikitext FROM pages WHERE title='Template:ConvertName'").fetchone()[0]
 conversions={a.strip().casefold():b.strip() for a,b in re.findall(r'^\|\s*([^|=\n]+)\s*=\s*([^{}\n]+)$',conversion_source,re.M)}
 for row in c.execute('select * from entities where is_archive=0'):
  r=dict(row); k=r['canonical_title']; nodes[k]={'id':k,'label':r['name_zh'] or k,'type':r['prototype_type'] or {'Resources':'resource','Technology':'technology'}.get(r['category'],'unknown'),'fields':json.loads(r['fields_json']),'source':f"https://wiki.factorio.com/index.php?oldid={r['source_revision_id']}"}
  fields={f['key']:f['value'] for f in nodes[k]['fields']}
  candidates=[conversions.get(fields.get('icon',k).casefold(),fields.get('icon',k))+'.png',fields.get('icon',k)+'.png',k+'.png',k.replace(' (research)','')+' (research).png',re.sub(r' \d+(?= \(research\))','',k)+'.png']
  icon=next((media[x.removeprefix('File:').replace(' ','_').casefold()] for x in candidates if x.removeprefix('File:').replace(' ','_').casefold() in media),None)
  nodes[k]['icon']='/'+icon if icon else None
  typ=r['prototype_type']; category=r['category']
  nodes[k]['group']='科技' if typ=='technology' else '流体' if typ=='fluid' else '资源' if typ=='resource' or category=='Resources' else '配方' if typ=='recipe' else {'Production':'生产设备与工具','Logistics':'物流与运输','Combat':'战斗与防御','Space':'太空设施','Intermediate products':'材料与中间产物','Technology':'科技'}.get(category) or PROTOTYPE_GROUPS.get(typ,'其他')
  for name in [k,r['name_zh'],r['internal_name']]:
   if name:names[name.casefold()]=k
 # Technology pages are titled "X (research)", while Infobox prerequisites and unlocks use "X".
 # Exact titles win; the bare alias only fills gaps so that no existing entity is shadowed.
 for k in nodes:
  if k.endswith(' (research)'):names.setdefault(k.removesuffix(' (research)').casefold(),k)
 # Canonical titles are identities: an internal name such as "yumako" on a technology must not shadow the item.
 for k in nodes:names[k.casefold()]=k
 # Articles that other entities reference and that have an icon but no Infobox (e.g. Barrel) become plain item nodes.
 referenced=set()
 for node in nodes.values():
  for field in node['fields']:
   for part in re.split(r'\s+\+\s+|\s*=\s*|,\s*|:\s+',field.get('display_value',field['value'])):referenced.add(re.sub(r',\s*[0-9.]+$','',part.strip()))
 article_terms={r[0]:r[1] for r in c.execute("SELECT key,value_text FROM translations WHERE locale='zh' ORDER BY ordinal")}
 for (title,) in c.execute("SELECT title FROM pages WHERE namespace=0 AND language='en' AND is_redirect=0 AND is_archive=0"):
  if title not in referenced or title in nodes or title.casefold() in names or title.casefold() in ('time',):continue
  icon=media.get((title+'.png').replace(' ','_').casefold())
  if not icon:continue
  nodes[title]={'id':title,'label':article_terms.get(title,title),'type':'item','group':'材料与中间产物','icon':'/'+icon,'fields':[],'source':'https://wiki.factorio.com/'+title.replace(' ','_')}
  names[title.casefold()]=title
 add_recipe_references(c,nodes,names,media)
 variant_edges=add_variants(c,nodes,names,media)
 enrich_recipe_tables(c,nodes)
 location_edges=add_locations(c,nodes,names,media)
 groups=load_reference_groups(c)
 for node in nodes.values():expand_references(node['fields'],groups,nodes)
 def clean(name):return re.sub(r',\s*[0-9.]+$','',name.strip())
 def resolve(name,technology=False):
  name=clean(name)
  return (names.get((name+' (research)').casefold()) if technology else None) or names.get(name.casefold())
 def relate(a,b,kind,source,variant='base-or-unspecified',technology_a=False,technology_b=False):
  x=resolve(a,technology_a); y=resolve(b,technology_b)
  if x in nodes and y in nodes and x!=y:edges.append({'source':x,'target':y,'type':kind,'variant':variant,'amount':None,'evidence':nodes[source]['source']})
 def add(a,b,kind,source,variant='base-or-unspecified',amount=None):
  # Technology fields must reach the research page; a same-named item (e.g. module) must not shadow it.
  target=resolve(b,kind in ('前置科技','解锁科技'))
  if a in nodes and target and a!=target:edges.append({'source':a,'target':target,'type':kind,'variant':variant,'amount':amount,'evidence':nodes[source]['source']})
 for k,n in nodes.items():
  for f in n['fields']:
   key=f['key']; value=f.get('display_value',f['value']); variant='space-age' if key.startswith('space-age-') else n.get('recipe_variant','base-or-unspecified')
   kind={'producers':'生产设备','consumers':'用于制造','required-technologies':'前置科技','allows':'解锁科技'}.get(key.removeprefix('space-age-'))
   if kind and '{{' not in value:
    for part in value.split('+'):add(k,part,kind,k,variant)
 for key,node in nodes.items():
  for target,kind in node.get('recipe_edges',[]):add(key,target,kind,key,node.get('recipe_variant','base-or-unspecified'))
 for r in c.execute('select e.canonical_title,r.details_json from recipes r join entities e using(entity_id) where e.is_archive=0'):
  k=r[0]; d=json.loads(r[1]); field=d['source_field']
  if 'recycling' in field:continue
  for item in d.get('inputs',d.get('components',[])):
   if item['name'].casefold()!='time':add(k,item['name'],'需要原料',k,d['variant'],item['amount'])
  for item in d.get('outputs',[]):
   if item['name'].casefold()!='time':add(k,item['name'],'产出',k,d['variant'],item['amount'])
 edges.extend(location_edges)
 edges.extend(add_asteroids(c,nodes,names,media))
 edges.extend(add_enemies(c,nodes,names,media))
 # Gatherable resources list their yields as {{Icon|Name|amount}} in expected-resources.
 for k,n in nodes.items():
  for f in n['fields']:
   if f['key']=='expected-resources':
    for item,amount in re.findall(r'\{\{\s*Icon\s*\|\s*([^|}]+?)\s*(?:\|\s*([^|}]+?)\s*)?\}\}',f['value'],re.I):add(k,item,'产出',k,'base-or-unspecified',amount or None)
 # Relations written on one page only: make both endpoints show them.
 for k,n in nodes.items():
  for f in n['fields']:
   key=f['key'].removeprefix('space-age-'); value=f.get('display_value',f['value'])
   variant='space-age' if f['key'].startswith('space-age-') else 'base-or-unspecified'
   # Storage and similar bonuses name their technology inside {{L|...}}; the technology boosts this entity.
   for tech in re.findall(r'\{\{\s*L\s*\|\s*([^|}]+?)\s*\}\}',value):relate(tech,k,'加成',k,variant,technology_a=True)
   if key=='fluid-consumption':
    consumed=re.sub(r'\{\{[^{}]*\}\}','',value).strip()
    if consumed:relate(k,consumed,'需要原料',k,variant)
   if '{{' in value or not value.strip():continue
   parts=[p for p in value.split(' + ') if p.strip()]
   if key=='spoil-result':
    for p in parts:relate(k,p,'变质为',k,variant)
   elif key=='recycling-results':
    for p in parts:relate(k,p,'回收产物',k,variant)
   elif key=='used-as-fuel-by':
    for p in parts:relate(k,p,'作为燃料',k,variant)
   elif key=='valid-fuel':
    for p in parts:relate(p,k,'作为燃料',k,variant)
   elif key=='used-as-ammo-by':
    for p in parts:relate(k,p,'作为弹药',k,variant)
   elif key=='ammunition':
    for p in parts:relate(p,k,'作为弹药',k,variant)
   elif key=='equipment':
    for p in parts:relate(p,k,'装备于',k,variant)
   elif key=='equipped-in':
    for p in parts:relate(k,p,'装备于',k,variant)
   elif key=='boosting-technologies':
    for p in parts:relate(p,k,'加成',k,variant,technology_a=True)
   elif key=='effects':
    for p in parts:relate(k,p,'解锁配方',k,variant,technology_a=True)
   elif key=='requirements':
    for p in parts:relate(k,p,'前置科技',k,variant,technology_a=True,technology_b=True)
   elif key=='cost':
    for p in parts:
     if clean(p).casefold()!='time':relate(p,k,'研究消耗',k,variant,technology_b=True)
   elif key=='technology-trigger':
    for p in parts:
     m=re.match(r'\s*[\w-]+:\s*(.+)$',p)
     if m:relate(m.group(1),k,'触发条件',k,variant,technology_b=True)
 # Spawners: each spawnable unit shows its pollution cost to join an attack, and the absorption rule (Pollution article).
 POLLUTION_RULE='If a chunk\'s pollution is greater than 20, each enemy spawner absorbs 20 + 0.01 * [chunk\'s pollution] every 64 ticks, otherwise it absorbs 3 times the amount of pollution needed for the most expensive unit it can spawn for the current evolution.'
 attack_cost={n['id']:m.group(1) for n in nodes.values() for m in [re.search(r'Pollution to join attack:\s*([0-9.]+)',next((f['value'] for f in n['fields'] if f['key']=='enemy-details'),''))] if m}
 for n in nodes.values():
  if n.get('type')!='enemy-spawner':continue
  for f in n['fields']:
   if f['key']=='spawns-enemies':
    units=[p.strip() for p in f['value'].split(' + ') if p.strip()]
    f['display_value']=' + '.join(u+(f', {attack_cost[u]}' if u in attack_cost else '') for u in units)
  if any(f['key']=='native-planet' and f['value']=='Nauvis' for f in n['fields']):n['fields'].append({'key':'pollution-absorption','value':POLLUTION_RULE,'ordinal':-1,'named':False})
 edges.extend(variant_edges)
 unique={json.dumps(e,sort_keys=True):e for e in edges}; edges=list(unique.values()); c.close()
 return nodes,edges,names
