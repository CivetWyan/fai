"""Live test harness for input-action encoders (TEST servers only).

usage: python acttest.py <script.py> [--port 34210] [--container fai-do-test]
                         [--rcon 27110] [--rconpw ../server_test/data/config/rconpw]
                         [--name Claude] [--secs N]

Joins the server with fnet.Client, then exec()s the script with these names:
  c      the fnet.Client             A   actions_core module
  P      protoids.ProtoIDs of the downloaded map (P.item['iron-plate'], P.recipe[...], ...)
  act(a, wait=0.3)   queue one action tuple (type, data) and sleep
  rcon(cmd)          TEST-ONLY admin RCON (setup / effect verification), returns text
  lua(code)          rcon('/sc ' + code) with `p` = our LuaPlayer predefined
  q(expr)            evaluate a Lua expression -> Python value (via helpers.table_to_json)
  me()               our player index (1-based, as Lua game.players[i])
  check(name, cond, info='')   record a test result
  log(msg)
At the end it prints the server's "Action performed" lines for our player during the run,
any disconnect/desync lines, and the check results.  Requires /toggle-action-logging on."""
import argparse, os, subprocess, sys, threading, time, re
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fnet, protoids, rcon_admin
import actions_core as A

ap = argparse.ArgumentParser()
ap.add_argument('script')
ap.add_argument('--port', type=int, default=34210)
ap.add_argument('--container', default='fai-do-test')
ap.add_argument('--rcon', type=int, default=27110)
ap.add_argument('--rconpw', default=os.path.join(HERE, '..', 'server_test', 'data', 'config', 'rconpw'))
ap.add_argument('--name', default='Claude')
ap.add_argument('--secs', type=float, default=600)
args = ap.parse_args()

t0 = time.time()
def log(m): print(f'[{time.time() - t0:6.2f}] {m}', flush=True)
def docker_logs(since=None):
    cmd = ['docker', 'logs', args.container] + (['--since', since] if since else [])
    r = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
    return r.stdout + r.stderr
PW = open(args.rconpw).read().strip()
def rcon(cmd): return rcon_admin.cmd(cmd, port=args.rcon, pw=PW)
def me(): return (c.player_index or 0) + 1
def lua(code): return rcon('/sc local p = game.players[%d] ' % me() + code)
def q(expr, pre=''):
    """TEST-ONLY: evaluate a Lua expression (p = our player) and return it as Python."""
    import json
    r = lua(pre + ' local ok, v = pcall(function() return {v = (%s)} end) '
            'rcon.print(ok and helpers.table_to_json(v) or ("ERR " .. tostring(v)))' % expr)
    if r.startswith('ERR') or not r.strip(): raise RuntimeError('lua: ' + r)
    return json.loads(r).get('v')

# /toggle-action-logging toggles: make sure it ends up enabled
if 'enabled' not in rcon('/toggle-action-logging').lower():
    rcon('/toggle-action-logging')
start_iso = time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(time.time() - 1))
cs = fnet.local_checksums(docker_logs())
c = fnet.Client('127.0.0.1', args.port, username=args.name, checksums=cs, log=log)
c.connect()
th = threading.Thread(target=c.run, kwargs={'seconds': args.secs}, daemon=True); th.start()
while not (c.state >= fnet.ST_INGAME and c.closure_tick):
    if not th.is_alive(): sys.exit('client stopped before in-game')
    time.sleep(0.2)
time.sleep(1.5)
P = protoids.ProtoIDs(c.map_bytes())
log(f'in game, player index {c.player_index} (lua {me()})')
results = []
def check(name, cond, info=''):
    results.append((name, bool(cond), info)); log(('PASS ' if cond else 'FAIL ') + name + (' ' + str(info) if info else ''))
def act(a, wait=0.1):
    """Queue an action, wait until the server has executed the tick it is scheduled for
    (our closures run ~latency ticks ahead of the server), then sleep `wait`."""
    target = (c.closure_tick or 0) + 2
    log(f'queue type {a[0]} {a[1].hex()} for ~tick {target}')
    c.queue_action(*a)
    t_end = time.time() + 5
    while (c.server_tick or 0) < target + 1 and time.time() < t_end: time.sleep(0.01)
    time.sleep(wait)
g = dict(c=c, A=A, P=P, act=act, rcon=rcon, lua=lua, q=q, me=me, check=check, log=log, time=time, struct=__import__('struct'))
try:
    exec(compile(open(args.script, encoding='utf-8').read(), args.script, 'exec'), g)
finally:
    time.sleep(1.0)
    alive = th.is_alive()
    c.stop_flag = True; th.join(3)
    c.leave()
    time.sleep(1.0)
    txt = docker_logs(start_iso)
    pi = c.player_index
    print('---- server: actions by our player (%s)' % pi)
    for l in txt.splitlines():
        m = re.search(r'Action performed \[(\d+) (\d+) (\w+)\]', l)
        if m and int(m[2]) == pi and m[3] not in ('CheckCRCHeuristic',):
            print('  ', l.strip()[:160])
    print('---- server: problems')
    for l in txt.splitlines():
        if re.search(r'(?i)desync|dropped|disconnect|kicked|Error|Exception|refus|not allowed|invalid', l):
            print('  ', l.strip()[:200])
    print('---- client was %s at the end' % ('CONNECTED' if alive else 'STOPPED'))
    print('---- checks: %d/%d passed' % (sum(r[1] for r in results), len(results)))
    for n, ok, info in results: print('  ', 'PASS' if ok else 'FAIL', n, info)
