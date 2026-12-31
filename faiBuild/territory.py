"""Conservative placement gates for map-visible Vulcanus territory."""
from collections.abc import Sequence


def _chunks(rows):
    if not rows:return set()
    if not isinstance(rows,list) or len(rows)>25000:
        raise ValueError("请提供区块坐标列表。")
    result=set()
    for rec in rows:
        if (not isinstance(rec,Sequence) or isinstance(rec,str) or len(rec)<2
                or any(type(v)!=int for v in rec[:2])):
            raise ValueError("领地使用整数区块坐标，每块 32 格。")
        result.add(tuple(rec[:2]))
    return result


def verified(view):
    if view.get("surface")!="vulcanus":return True
    if "views" in view:return all(verified(v) for v in view["views"])
    # An empty Lua table is encoded as {} by helpers.table_to_json.
    return view.get("territory_checked",True) is True and (isinstance(view.get("territory"),list) or
           (view.get("territory_checked") is True and view.get("territory")=={}))


def include_chart(view,charted):
    """Use a same-tick chart only when it covers every visible chunk."""
    if view.get("surface")!="vulcanus" or verified(view) or not isinstance(charted,dict):return view
    if "views"in view:
        return dict(view,views=[include_chart(v,charted)for v in view["views"]])
    t=charted.get('tick',charted.get('t'))
    if type(t)!=int or view.get('tick',view.get('t'))!=t:return view
    layer=next((v for v in [charted,*(charted.get("other_surfaces")or [])]if v.get("surface")=="vulcanus"),None)
    if not layer or not (isinstance(layer.get("territory"),list) or layer.get("territory")=={}):return view
    live=_chunks(view.get("chunks"))
    if not live or not live<=_chunks(layer.get("chunks")):return view
    blocked=live&_chunks(layer["territory"])
    return dict(view,territory=[list(pt)for pt in sorted(blocked)],territory_checked=True)


def overlay(rows,left,top,view):
    if view.get("surface")!="vulcanus":return []
    zones=_chunks(view.get("territory"))
    reached=[]
    width,height=len(rows[0]),len(rows)
    for cx,cy in sorted(zones):
        x0=cx*32-left
        y0=cy*32-top
        touched=False
        for v in range(max(y0,0),min(y0+32,height)):
            r=rows[v]
            for u in range(max(x0,0),min(x0+32,width)):
                if r[u] in ('?',' '):continue
                r[u]='!'
                touched=True
        if touched:reached.append([cx,cy])
    return reached
