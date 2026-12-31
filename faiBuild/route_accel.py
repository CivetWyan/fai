"""Optional compiled A* for router.py. Build explicitly with python route_accel.py --build.

The Python search remains available without a toolchain, on changed terrain
implementations, and for unusually large or non-integral routing grids.
"""
from array import array
import ctypes as ct
from functools import lru_cache
import hashlib
import itertools
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import geo


SOURCE=Path(__file__).with_name("route_kernel.cpp")
enabled=os.environ.get("FAIBUILD_NATIVE_ROUTES","1")!="0"


def binary():
    suffix=".dll" if os.name=="nt" else ".so"
    # A source edit invalidates the cached library. Each build has a new
    # path so an open Windows server can finish using its previous version.
    token=hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:20]
    return SOURCE.parent/"__pycache__"/("route_kernel_"+token+suffix)


@lru_cache(maxsize=1)
def _load():
    try:
        obj=binary()
        if not obj.is_file():return None
        dll=ct.CDLL(str(obj.resolve()))
        solve=dll.solve_grid
        i=ct.c_int
        solve.argtypes=(i,i,i,i,ct.POINTER(ct.c_ubyte),i,ct.POINTER(i),
                        ct.POINTER(ct.c_double),i,ct.POINTER(i),i,ct.POINTER(i))
        solve.restype=i
        return solve
    except (OSError,AttributeError):return None


def available():
    return enabled and _load() is not None


def build():
    target=binary()
    target.parent.mkdir(exist_ok=True)
    if target.exists() and available():
        print("Using",target)
        return
    with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
        tmp=Path(scratch)/target.name
        args=["g++","-std=c++17","-O3","-shared","-Wall","-Wextra","-Werror"]
        if os.name=="nt":args+=["-static","-static-libgcc","-static-libstdc++"]
        else:args+=["-fPIC"]
        subprocess.run([*args,str(SOURCE),"-o",str(tmp)],check=True,cwd=scratch,
                       env=dict(os.environ,TEMP=scratch,TMP=scratch,TMPDIR=scratch))
        # The temporary build directory is owner-only on Windows. Files
        # renamed directly from it may be unreadable by the console account.
        with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as staging:
            staging.write(tmp.read_bytes())
        os.replace(staging.name,target)
    _load.cache_clear()
    if not _load():raise RuntimeError("Could not load "+str(target))
    print("Built",target)


def solve(router,starts,goals,max_jump,*,allowed=None,exact=False):
    """Return (tag, path) including (None,None) on a valid failed search.

    A result of None asks the caller to use its regular Python algorithm.
    A pipe may tunnel through tiles that cannot accept a surface junction.
    """
    if not available() or not starts or not goals:return
    left,top,right,bottom=router.box
    if any(type(v)!=int for v in router.box):return
    w,h=right-left+1,bottom-top+1
    cells=w*h
    if w<1 or h<1 or cells>300000:return

    def packed(points):
        for (x,y),d in points:
            if (type(x)!=int or type(y)!=int or not left<=x<=right or not top<=y<=bottom
                    or d not in geo.VEC):raise ValueError("non-grid terminal")
            yield ((y-top)*w+x-left)*4+d//4
    try:
        src=array("i",packed((t,d) for t,d,*_ in starts))
        costs=array("d",(row[2] for row in starts))
        dst=array("i",packed(goals.items()))
    except (ValueError,TypeError,OverflowError):return
    if src.itemsize!=ct.sizeof(ct.c_int):return

    pipe=allowed is not None
    kind="pipe-to-ground" if pipe else "underground-belt"
    if not pipe and geo.etype(router.ug)!=kind:return
    entities=router.b.ents
    cache=router._occupied_grids
    key=kind,bool(max_jump)
    if cache is not None and key in cache:
        offset,grid=cache[key]
    else:
        offset,grid=0,bytearray(cells)
    for (x,y),i in itertools.islice(router.b.occ.items(),offset,None):
        if left<=x<=right and top<=y<=bottom:
            flag=1
            if max_jump and i is not None:
                e=entities[i]
                if geo.etype(e["name"])==kind:
                    flag|=4 if e["d"] in (0,8) else 8
            grid[(y-top)*w+x-left]=flag
    if cache is not None:
        cache[key]=len(router.b.occ),grid
        grid=grid.copy()
    groups=(router.forbid,router.reserved) if pipe else (
        router.forbid,router.reserved,router.block,router.fed,router.arm)
    for group in groups:
        for x,y in group:
            if left<=x<=right and top<=y<=bottom:
                grid[(y-top)*w+x-left]|=1
    if pipe:
        for x,y in router.block:
            if left<=x<=right and top<=y<=bottom:
                grid[(y-top)*w+x-left]|=2
        other={pt for pt,i in router.fluid.items() if i not in allowed}
        for x,y in other | router.fluid_feed:
            for dx,dy in geo.VEC.values():
                u,v=x+dx,y+dy
                if left<=u<=right and top<=v<=bottom:
                    grid[(v-top)*w+u-left]|=2

    src_data=(ct.c_int*len(src)).from_buffer(src)
    cost_data=(ct.c_double*len(costs)).from_buffer(costs)
    dst_data=(ct.c_int*len(dst)).from_buffer(dst)
    terrain=(ct.c_ubyte*cells).from_buffer(grid)
    # No route can contain more states than visited cells.
    path=(ct.c_int*(cells+1))()
    result=_load()(w,h,2 if exact else int(pipe),max_jump,terrain,len(src),
                   src_data,cost_data,len(dst),dst_data,len(path),path)
    if result<0:return
    if result==0:return None,None
    steps=[((t//8%w+left,t//8//w+top),(t//2%4)*4,bool(t&1)) for t in path[1:result+1]]
    return starts[path[0]][3],steps


if __name__=="__main__":
    if sys.argv[1:]==["--build"]:build()
    else:print("Route accelerator", "enabled" if available() else "inactive")
