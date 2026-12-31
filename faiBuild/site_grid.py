"""Exact scored translations of a footprint in a surveyed area.

Optional NumPy accelerates the same integer score used by the pure Python
path. A cell must be available for the actual rotated entity, not its centre.
"""


class Grid:
    def __init__(self, mask, avoid=(), occupied=(), margin=0):
        if not mask:
            raise ValueError("找不到可建造地块")
        self.mask=mask
        self.near=set(avoid)
        self.blocked={(x+u,y+v) for x,y in occupied for u in range(-margin,margin+1)
                      for v in range(-margin,margin+1)}
        xs,ys=zip(*mask)
        self.left,self.top=min(xs),min(ys)
        self.right,self.bottom=max(xs),max(ys)
        self.width=self.right-self.left+1
        self.height=self.bottom-self.top+1
        self.np=None
        if 800<=self.width*self.height<=4000000:
            try:
                import numpy as np
            except ImportError:
                return
            self.np=np
            base=np.zeros((self.height,self.width),dtype=np.bool_)
            def paint(a,points,v):
                if not points:
                    return
                pairs=np.asarray(list(points))
                a[pairs[:,1]-self.top,pairs[:,0]-self.left]=v
            paint(base,mask,True)
            pad=np.pad(base.astype(np.int32),1)
            self.border=4-pad[:-2,1:-1]-pad[2:,1:-1]-pad[1:-1,:-2]-pad[1:-1,2:]
            self.free=base
            paint(self.free,self.near&mask,False)
            self.open=base.copy()
            paint(self.open,self.blocked&mask,False)

    def best(self,tiles,need,links=None,*,step=1):
        """Return (score, origin). For modules, links are [(local_port,[world_targets])]."""
        if not tiles or len(need)>len(self.mask):
            return None
        x,y=zip(*need)
        a,b=min(x),min(y)
        w,h=max(x)-a+1,max(y)-b+1
        nc,nr=self.width-w+1,self.height-h+1
        if nc<=0 or nr<=0:
            return None
        x0,y0=self.left-a,self.top-b
        np=self.np
        if np is None:
            answer=None
            for ox in range(x0+(-x0)%step,x0+nc,step):
                for oy in range(y0+(-y0)%step,y0+nr,step):
                    if any((ox+i,oy+j) not in self.mask or (ox+i,oy+j) in self.near for i,j in need):
                        continue
                    if any((ox+i,oy+j) in self.blocked for i,j in tiles):
                        continue
                    edge=sum((ox+i+u,oy+j+v) not in self.mask for i,j in tiles
                             for u,v in ((1,0),(-1,0),(0,1),(0,-1)))
                    if links is None:
                        score=(-edge,abs(ox)+abs(oy))
                    else:
                        cost=sum(min(abs(ox+i-m)+abs(oy+j-n) for m,n in targets)
                                 for (i,j),targets in links if targets)
                        score=(4*cost-edge,abs(ox-self.left)+abs(oy-self.top))
                    trial=(score,(ox,oy))
                    if answer is None or trial<answer:
                        answer=trial
            return answer
        # Intersect translated legal cells. All operations preserve integer
        # coordinates, so thin coasts and holes cannot disappear in rounding.
        legal=np.ones((nr,nc),dtype=bool)
        if step>1:
            legal[:,(np.arange(nc)+x0)%step!=0]=False
            legal[(np.arange(nr)+y0)%step!=0,:]=False
        edge=np.zeros((nr,nc),dtype=np.int32)
        for i,j in need:
            sl=(slice(j-b,j-b+nr),slice(i-a,i-a+nc))
            if (i,j) in tiles:
                legal &= self.open[sl]
                edge += self.border[sl]
            else:
                legal &= self.free[sl]
        ix,iy=np.nonzero(legal.T)
        if not len(ix):
            return None
        ox,oy=ix+x0,iy+y0
        score=-edge[iy,ix].astype(np.int64)
        if links is None:
            tie=abs(ox)+abs(oy)
        else:
            tie=abs(ox-self.left)+abs(oy-self.top)
            for (i,j),targets in links:
                if not targets:
                    continue
                shortest=None
                for m,n in targets:
                    cost=abs(ox+i-m)+abs(oy+j-n)
                    shortest=cost if shortest is None else np.minimum(shortest,cost)
                score+=4*shortest
        values=np.flatnonzero(score==score.min())
        k=values[tie[values].argmin()]
        return ((int(score[k]),int(tie[k])),(int(ox[k]),int(oy[k])))
