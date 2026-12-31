"""Test-server-only metered deliveries. No tick handler or changes to a game save script."""
import json
import math


def accrue(limit, ticks, remainder, fluid=False):
    available = limit * ticks / 3600 + remainder
    if fluid:
        return available, 0
    units = math.floor(available)
    return units, available - units


class Deliveries:
    """An item shares one budget across all its stations, including separate belt ends.
    Whole-item rounding carries over. A full station forfeits the missed delivery.
    """
    def __init__(self, ctx, start):
        self.ports = ctx.get("metered", {})
        self.limits = ctx["pl"].get("supply_limits", {})
        self.previous = start
        self.fraction = {}
        self.sent = dict.fromkeys(self.ports, 0)
        self.stations={}
        self.offset={}
        self.branch_totals={}
        for name,port in self.ports.items():
            rows=port.get("stations")or []
            if (len(rows)<2 or not all(s.get("share") is not None and s["share"]>0 for s in rows)
                    or abs(sum(s["share"] for s in rows)-1)>.00001):
                rows=[dict(positions=port["positions"],share=1)]
            scale=sum(s["share"]for s in rows)
            for j,s in enumerate(rows):
                self.stations[name,j]=dict(s,fluid=port["fluid"],rate=self.limits[name]*s['share']/scale)
                self.offset[name,j]=0
                self.branch_totals[name,j]=0

    def step(self, tick, sc):
        elapsed = tick - self.previous
        if elapsed <= 0 or not self.ports:
            return
        self.previous = tick
        requests = []
        keys=[]
        for key,port in self.stations.items():
            name=key[0]
            qty, rem = accrue(port["rate"], elapsed, self.fraction.get(key, 0), port["fluid"])
            self.fraction[key] = rem
            if qty:
                # Limit stock in chests so that fresh fruit does not sit there for minutes.
                requests.append([name, port["positions"], qty, self.offset[key], port["fluid"],
                                 max(1, math.ceil(port["rate"] / 6 / len(port["positions"])))])
                keys.append(key)
        if not requests:
            return
        result = json.loads(sc(_REFILL % json.dumps(requests)))
        for key,(item,count,offset)in zip(keys,result,strict=True):
            if item!=key[0]:raise ValueError("补料回执与请求顺序不匹配。")
            self.sent[item] += count
            self.branch_totals[key] += count
            self.offset[key] = offset

    def report(self, seconds):
        result={k: dict(limit=self.limits[k], sent=round(v, 4), per_min=round(v * 60 / seconds, 4))
                for k, v in self.sent.items()}
        for key,p in self.stations.items():
            q=result[key[0]]
            q.setdefault("stations",[]).append(dict(consumer=p.get("consumer"),limit=round(p["rate"],6),
                 sent=round(self.branch_totals[key],4),per_min=round(self.branch_totals[key]*60/seconds,4)))
        return result


_REFILL = """local requests=helpers.json_to_table([==[%s]==]) local res={}
for _,r in ipairs(requests) do
  local item,ids,left,offset,fluid,cap=table.unpack(r)
  local next_offset=offset
  for j=0,#ids-1 do
    if left<=0 then break end
    local i=(j+offset)%%#ids+1 local e=game.surfaces[1].find_entity(fluid and 'pipe' or 'infinity-chest',ids[i])
    if not e then error('missing test feed for '..item) end
    local n=0
    if fluid then
      n=e.insert_fluid{name=item,amount=left/(#ids-j)}
    else
      if item~='spoilage' then e.remove_item{name='spoilage',count=10000} end
      local amount=math.min(left,math.ceil(left/(#ids-j)),cap-e.get_item_count(item))
      if amount>0 then n=e.insert{name=item,count=amount} end
    end
    left=left-n
    if n>0 then next_offset=i%%#ids end
  end
  res[#res+1]={item,r[3]-left,next_offset}
end rcon.print(helpers.table_to_json(res))"""


def stability(samples, target, unit="items"):
    """Use deltas of cumulative receipts. Samples are (game tick, counter) pairs."""
    if not samples or target <= 0:
        return None
    seconds = (samples[-1][0] - samples[0][0]) / 60
    if seconds <= 0:
        return None
    total = samples[-1][1] - samples[0][1]
    average = total * 60 / seconds
    # Do not call a short, cold or bursty sample stable on the strength of its mean.
    windows = min(6, int(seconds / 60))
    report = dict(unit=unit, target=target, average=round(average, 2), seconds=round(seconds, 1),
                  windows=[], status="insufficient")
    if any(b[1] < a[1] for a, b in zip(samples, samples[1:])):
        report["status"] = "inventory_decreased"
        return report
    if windows < 2:
        return report
    boundaries = [min(samples, key=lambda s: abs(s[0] - samples[0][0] - i * seconds * 60 / windows))
                  for i in range(windows + 1)]
    ok = True
    for a, b in zip(boundaries, boundaries[1:]):
        minutes = (b[0] - a[0]) / 3600
        if minutes <= 0:
            return report
        count = b[1] - a[1]
        report["windows"].append(round(count / minutes, 2))
        ok &= abs(count - minutes * target) <= max(1, minutes * target * 0.1)
    report["status"] = ("low" if average < target * 0.95 else "high" if average > target * 1.05
                        else "stable" if ok else "variable")
    return report
