// Optional deterministic implementation of router.Router's two grid searches.
// Coordinates are packed row-major cell numbers. States include arrival
// direction and whether an underground exit forces a straight continuation.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <queue>
#include <utility>
#include <vector>
#ifdef _WIN32
#define EXPORTED extern "C" __declspec(dllexport)
#else
#define EXPORTED extern "C" __attribute__((visibility("default")))
#endif

namespace {
constexpr unsigned CLOSED = 1, PIPE_BAN = 2, VERTICAL = 4, HORIZONTAL = 8;
constexpr int INF = 100000000;
struct Event {
    double score, cost;
    int ordinal, state, from, tag;
    bool operator<(const Event& other) const {
        // std::priority_queue is a max heap. Preserve insertion order on ties.
        return score != other.score ? score > other.score : ordinal > other.ordinal;
    }
};

struct Trail {
    int from = -2;
    std::uint64_t used = 0;
};
std::uint64_t bit(int cell) {
    return std::uint64_t(1) << ((std::uint32_t(cell) * 2654435761U) >> 26);
}
int steps(int from, int w, int h, int d) {
    switch(d) {
    case 0: return from/w;
    case 1: return w-1-from%w;
    case 2: return h-1-from/w;
    default: return from%w;
    }
}
} // namespace

// mode 0 belts, 1 pipes with earliest exit, 2 exact tap routes.
// Return -1 for unsupported requests, 0 for no route, otherwise a path
// length. out[0] identifies the winning start, followed by packed states.
EXPORTED int solve_grid(int w, int h, int mode, int max_jump,
                        const unsigned char* grid, int n_start, const int* starts,
                        const double* costs, int n_goal, const int* goals,
                        int capacity, int* out) noexcept try {
    if (w<=0 || h<=0 || w>300000/h || mode<0 || mode>2 ||
        n_start<1 || n_start>1200000 || n_goal<1 || n_goal>300000 ||
        max_jump<0 || max_jump>32 || !grid || !starts || !goals || !costs || !out)
        return -1;
    const int cells=w*h, delta[]={-w,1,w,-1};
    const bool pipe=mode!=0;
    std::vector<int> goal(cells,-1), dist(cells,INF);
    for (int i=0; i<n_goal; ++i) {
        int t=goals[i]/4;
        if (goals[i]<0 || t>=cells) return -1;
        goal[t]=goals[i]%4;
        dist[t]=0;
    }
    // Exact distance to the closest goal on an empty grid (Manhattan).
    for (int i=0; i<cells; ++i) {
        if (i>=w) dist[i]=std::min(dist[i],dist[i-w]+1);
        if (i%w) dist[i]=std::min(dist[i],dist[i-1]+1);
    }
    for (int i=cells-1; i>=0; --i) {
        if (i+w<cells) dist[i]=std::min(dist[i],dist[i+w]+1);
        if ((i+1)%w) dist[i]=std::min(dist[i],dist[i+1]+1);
    }
    std::vector<Trail> closed(cells*8);
    std::vector<double> best(cells*8,std::numeric_limits<double>::infinity());
    std::priority_queue<Event> queue;
    int next=0;
    auto push=[&](int key, double cost, int prev, int tag) {
        if (closed[key].from!=-2 || cost>=best[key]) return;
        best[key]=cost;
        queue.push(Event{cost+dist[key/8],cost,next++,key,prev,tag});
    };
    for(int i=0;i<n_start;++i) {
        if(starts[i]<0 || starts[i]>=cells*4 || !std::isfinite(costs[i]))return -1;
        push(starts[i]*2,costs[i],-1,i);
    }
    auto visited=[&](int key,int tile) {
        const auto mask=bit(tile);
        while(key>=0 && (closed[key].used & mask)) {
            int t=key/8, prev=closed[key].from;
            if(t==tile)return true;
            if(key&1) {
                int step=delta[key/2%4];
                if(t-step==tile || prev/8+step==tile)return true;
            }
            key=prev;
        }
        return false;
    };
    while(!queue.empty()) {
        Event e=queue.top();
        queue.pop();
        int key=e.state, t=key/8, arrive=key/2%4;
        bool forced=(key&1)!=0;
        Trail& tail=closed[key];
        if(tail.from!=-2)continue;
        tail.from=e.from;
        tail.used=bit(t) | (e.from<0 ? 0 : closed[e.from].used);
        if(forced)tail.used |= bit(t-delta[arrive]) | bit(e.from/8+delta[arrive]);
        if(!forced && goal[t]!=-1 && (pipe || arrive!=(goal[t]+2)%4)) {
            if(capacity<=1)return -1;
            int count=0;
            out[0]=e.tag;
            for(int pos=key;pos>=0;pos=closed[pos].from) {
                if(++count>=capacity)return -1;
                out[count]=pos;
            }
            std::reverse(out+1,out+1+count);
            return count;
        }
        for(int d=0;d<4;++d) {
            if((forced && d!=arrive) || (!pipe && d==(arrive+2)%4))continue;
            int reach=steps(t,w,h,d);
            if(!reach)continue;
            int step=delta[d], n=t+step;
            if((grid[n]&CLOSED) || visited(key,n))continue;
            if(!pipe || !(grid[n]&PIPE_BAN)) {
                push(n*8+2*d, e.cost+1+((!pipe && d!=arrive)?0.2:0.0),key,e.tag);
            }
            if(!max_jump || (pipe && forced))continue;
            int limit=std::min(max_jump,reach-2);
            for(int k=1;k<=limit;++k) {
                // Distance k+1 from entrance. Same-axis undergrounds of
                // this type between entrance and exit prevent the link.
                if(grid[n+k*step] & ((d&1)?HORIZONTAL:VERTICAL))break;
                int x=n+(k+1)*step;
                if((grid[x]&CLOSED) || visited(key,x))continue;
                push(x*8+2*d+1,e.cost+(pipe?4:6)+k,key,e.tag);
                if(mode!=2)break;
            }
        }
    }
    return 0;
} catch (...) {
    // Any allocation failure returns control to the Python router.
    return -1;
}
