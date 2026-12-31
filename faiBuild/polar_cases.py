"""Local Aquilo wells and ammonia shore. All values are illustrative scenarios."""
import outpost_cases


def shore_works(item,rate,*,kind="line",mode=None,anchor=(28,28),tall=False,wells=None):
    height=137 if tall else 99
    a=outpost_cases.field("aquilo",width=98,height=height,shore=("ammoniacal-solution",42,2,40,12))
    if wells is None:
        wells={"lithium-brine":[[64,41,301211],[73,37,215728],[71,51,107725]],
               "crude-oil":[[79,77,301211],[72,86,211029]],"fluorine-vent":[[16,65,305432]]}
    a["resources"]=[dict(name=k,tiles=v)for k,v in wells.items()]
    plant=dict(kind=kind,item=item,per_min=rate)
    if mode:plant["mode"]=mode
    return dict(kind="outpost",planet="aquilo",plant=plant,area=a,anchor=list(anchor),productivity_pct=20)


def melt_power(mode):
    if mode not in ("tower","fission"):raise ValueError("请选择供热塔或裂变电站。")
    cfg=polar_cases()[mode]
    cfg["plant"]["local_water"]=True
    return cfg


def polar_cases():
    return dict(
        ammonia=shore_works("ammonia",240),
        ice=shore_works("ice",20),
        water=shore_works("water",300),
        lithium=shore_works("lithium",12),
        plate=shore_works("lithium-plate",15),
        light=shore_works("light-oil",120),
        fuel=shore_works("rocket-fuel",6),
        fluor=shore_works("fluoroketone-cold",120,tall=True),
        tower=shore_works("lithium",12,kind="powered",mode="tower",anchor=(17,24)),
        fission=shore_works("lithium",12,kind="powered",mode="fission",anchor=(17,24)))
