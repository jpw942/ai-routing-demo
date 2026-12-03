"""
live_demo.py  -  LIVE AI-assisted routing demo on real UDP sockets
CSE 3461 Group Project 2: AI-Assisted Routing and Network Optimization

Runs the 6 routers from lecture (L20 / L21_a graph: u, v, w, x, y, z) as real
UDP sockets on your laptop. Each router is a thread with its own socket/port:

        u = 5001   v = 5002   w = 5003   x = 5004   y = 5005   z = 5006

Messages hop router-to-router over UDP, so Wireshark (loopback interface)
shows every hop. Each router has an FCFS output queue per link (L19), with
transmission time + propagation delay emulated (prop delay = lecture link cost).

Two routing modes:
  dijkstra : fixed least-cost forwarding table (L20 link state). Never changes.
  q        : Q-routing (reinforcement learning). After each hop the next router
             sends back a small FEEDBACK packet ("it took me T ms, and I think I'm
             E ms from the destination"). The sender updates its estimate:
                 Q[x][d][n] += eta * (T + E - Q[x][d][n])
             This is Bellman-Ford (Dx(d) = min_n c(x,n) + Dn(d)) with MEASURED costs.

Run:   python live_demo.py          (Python 3.8+, standard library only)
Type   help   at the prompt for commands.
"""

import json
import os
import queue
import random
import socket
import sys
import threading
import time
from collections import Counter, defaultdict

# --------------------------------------------------------------------------
# Lecture graph + timing
# --------------------------------------------------------------------------
LINKS = {
    ("u", "v"): 2, ("u", "x"): 1, ("u", "w"): 5,
    ("v", "x"): 2, ("v", "w"): 3,
    ("x", "w"): 3, ("x", "y"): 1,
    ("w", "y"): 1, ("w", "z"): 5,
    ("y", "z"): 2,
}
NODES = ["u", "v", "w", "x", "y", "z"]
PORT = {n: 5001 + i for i, n in enumerate(NODES)}
NAME_OF_PORT = {p: n for n, p in PORT.items()}
HOST = "127.0.0.1"

PROP_PER_COST = 0.010   # 10 ms of propagation delay per unit of link cost
TX_TIME = 0.020         # 20 ms to transmit one packet onto a link (50 pkts/s)
BUFFER = 25             # output queue size (packets) before drop-tail
TTL = 12
ETA = 0.5               # learning rate
EPSILON = 0.05          # exploration: 5% of decisions try a non-best neighbor
AGE_AFTER = 1.0         # estimate not refreshed for 1 s ...
AGE_RATE = 0.25         # ... drifts 25% back toward its normal value every 0.25 s

NEIGHBORS = defaultdict(dict)
for (a, b), c in LINKS.items():
    NEIGHBORS[a][b] = c
    NEIGHBORS[b][a] = c

# ANSI colors (enable on Windows 10+ terminals)
if os.name == "nt":
    os.system("")
C = {"r": "\033[91m", "g": "\033[92m", "y": "\033[93m", "b": "\033[94m",
     "m": "\033[95m", "c": "\033[96m", "dim": "\033[2m", "bold": "\033[1m", "x": "\033[0m"}

print_lock = threading.Lock()


def say(msg):
    with print_lock:
        print(msg, flush=True)


def link_weight(a, b):
    """Expected one-hop time with an empty queue: transmission + propagation."""
    return TX_TIME + NEIGHBORS[a][b] * PROP_PER_COST


def dijkstra(source):
    D = {n: float("inf") for n in NODES}
    p = {n: None for n in NODES}
    D[source] = 0.0
    done = set()
    while len(done) < len(NODES):
        w = min((n for n in NODES if n not in done), key=lambda n: D[n])
        done.add(w)
        for v in NEIGHBORS[w]:
            if v not in done and D[w] + LINKS.get((w, v), LINKS.get((v, w))) < D[v]:
                D[v] = D[w] + LINKS.get((w, v), LINKS.get((v, w)))
                p[v] = w
    return D, p


def static_table():
    table = defaultdict(dict)
    for s in NODES:
        _, p = dijkstra(s)
        for d in NODES:
            if d == s:
                continue
            hop = d
            while p[hop] != s:
                hop = p[hop]
            table[s][d] = hop
    return table


def expected_time_table():
    """Shortest expected time (seconds) between all pairs, using link_weight."""
    T = {}
    for s in NODES:
        D = {n: float("inf") for n in NODES}
        D[s] = 0.0
        done = set()
        while len(done) < len(NODES):
            w = min((n for n in NODES if n not in done), key=lambda n: D[n])
            done.add(w)
            for v in NEIGHBORS[w]:
                D[v] = min(D[v], D[w] + link_weight(w, v))
        T[s] = D
    return T


STATIC = static_table()
EXPECTED = expected_time_table()


# --------------------------------------------------------------------------
# Shared demo state
# --------------------------------------------------------------------------
class Network:
    def __init__(self):
        self.mode = "q"
        self.tx_mult = defaultdict(lambda: 1.0)     # (a,b) -> slowdown factor
        self.deliveries = {}                        # pkt id -> (delay, path)
        self.drops = Counter()                      # (a,b) -> count
        self.routers = {}
        self.next_id = 0
        self.id_lock = threading.Lock()
        self.bg_on = False

    def new_id(self):
        with self.id_lock:
            self.next_id += 1
            return self.next_id


NET = Network()


# --------------------------------------------------------------------------
# Router
# --------------------------------------------------------------------------
class Router:
    def __init__(self, name):
        self.name = name
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((HOST, PORT[name]))
        self.rng = random.Random(hash(name))
        # Q[d][n] = estimated seconds to reach d if we forward to neighbor n.
        # Initialized to the empty-network shortest time (same answer Dijkstra gives).
        self.Q = {d: {n: link_weight(name, n) + EXPECTED[n][d] for n in NEIGHBORS[name]}
                  for d in NODES if d != name}
        self.baseline = {d: dict(v) for d, v in self.Q.items()}   # "normal" (uncongested) values
        self.last_update = {d: {n: 0.0 for n in v} for d, v in self.Q.items()}
        self.out = {n: queue.Queue() for n in NEIGHBORS[name]}
        for n in NEIGHBORS[name]:
            threading.Thread(target=self.link_worker, args=(n,), daemon=True).start()
        threading.Thread(target=self.rx_loop, daemon=True).start()
        threading.Thread(target=self.aging_loop, daemon=True).start()

    # ---- estimate aging (idea from Predictive Q-routing, Choi & Yeung 1996):
    # a route we stopped using never gets feedback, so its bad estimate would
    # stay bad forever. Unrefreshed estimates slowly drift back to normal, so
    # the router re-tests that route; if it's still congested, feedback pushes
    # the estimate right back up.
    def aging_loop(self):
        while True:
            time.sleep(0.25)
            if NET.mode != "q":
                continue
            now = time.time()
            for d in self.Q:
                for n in self.Q[d]:
                    if now - self.last_update[d][n] > AGE_AFTER:
                        self.Q[d][n] += AGE_RATE * (self.baseline[d][n] - self.Q[d][n])

    # ---- best estimate to a destination (like Dx(d) in distance vector)
    def estimate(self, d):
        return 0.0 if d == self.name else min(self.Q[d].values())

    # ---- routing decision
    def choose(self, pkt):
        d = pkt["dst"]
        if NET.mode == "dijkstra":
            return STATIC[self.name][d], False
        options = [n for n in NEIGHBORS[self.name] if n not in pkt["path"]] or list(NEIGHBORS[self.name])
        best = min(options, key=lambda n: self.Q[d][n])
        if len(options) > 1 and self.rng.random() < EPSILON:
            return self.rng.choice([n for n in options if n != best]), True
        return best, False

    # ---- forward a packet (enqueue on the outgoing link)
    def forward(self, pkt):
        if len(pkt["path"]) > TTL:
            return
        nxt, explored = self.choose(pkt)
        if explored:
            pkt["explored"] = pkt.get("explored", []) + [self.name]
        q = self.out[nxt]
        if q.qsize() >= BUFFER:
            NET.drops[(self.name, nxt)] += 1
            if not pkt.get("bg"):
                say(f"{C['r']}  [{self.name}] DROP msg #{pkt['id']}: queue {self.name}->{nxt} full{C['x']}")
            return
        pkt["t_enq"] = time.time()
        q.put(pkt)

    # ---- one thread per outgoing link: FCFS transmission, then propagation
    def link_worker(self, nbr):
        q = self.out[nbr]
        prop = NEIGHBORS[self.name][nbr] * PROP_PER_COST
        while True:
            pkt = q.get()
            time.sleep(TX_TIME * NET.tx_mult[(self.name, nbr)])   # transmission
            data = json.dumps(pkt).encode()
            t = threading.Timer(prop, self.sock.sendto, args=(data, (HOST, PORT[nbr])))  # propagation
            t.daemon = True
            t.start()

    # ---- receive loop
    def rx_loop(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(65535)
            except OSError:
                return
            pkt = json.loads(data.decode())
            frm = NAME_OF_PORT.get(addr[1])
            if pkt["type"] == "DATA":
                self.on_data(pkt, frm)
            elif pkt["type"] == "FEEDBACK":
                self.on_feedback(pkt)

    def on_data(self, pkt, frm):
        now = time.time()
        pkt["path"].append(self.name)
        if NET.mode == "q" and frm:
            # Tell the previous hop how long that hop took + my own estimate.
            fb = {"type": "FEEDBACK", "dst": pkt["dst"], "from": self.name,
                  "hop_time_ms": round((now - pkt["t_enq"]) * 1000, 2),
                  "my_estimate_ms": round(self.estimate(pkt["dst"]) * 1000, 2)}
            self.sock.sendto(json.dumps(fb).encode(), (HOST, PORT[frm]))
        if pkt["dst"] == self.name:
            delay = now - pkt["born"]
            NET.deliveries[pkt["id"]] = (delay, pkt["path"])
            if not pkt.get("bg"):
                path = "→".join(pkt["path"])
                tag = f" {C['m']}(exploring at {','.join(pkt['explored'])}){C['x']}" if pkt.get("explored") else ""
                color = C["g"] if "y→z" in path else C["c"]   # green = uses y→z, cyan = detour
                say(f"  [{self.name}] msg #{pkt['id']} from {pkt['src']}: \"{pkt['msg']}\"  "
                    f"path {color}{path}{C['x']}  {C['bold']}{delay*1000:6.0f} ms{C['x']}{tag}")
            return
        self.forward(pkt)

    def on_feedback(self, fb):
        d, n = fb["dst"], fb["from"]
        sample = (fb["hop_time_ms"] + fb["my_estimate_ms"]) / 1000.0
        self.Q[d][n] += ETA * (sample - self.Q[d][n])
        self.last_update[d][n] = time.time()

    # ---- originate a message
    def originate(self, dst, msg, bg=False):
        pkt = {"type": "DATA", "id": NET.new_id(), "src": self.name, "dst": dst,
               "msg": msg, "born": time.time(), "path": [self.name]}
        if bg:
            pkt["bg"] = True
        self.forward(pkt)
        return pkt["id"]


# --------------------------------------------------------------------------
# Background traffic (other users also talking to server z)
# --------------------------------------------------------------------------
def background_traffic():
    srcs = ["u", "v", "w", "x"]
    while True:
        if NET.bg_on:
            NET.routers[random.choice(srcs)].originate("z", "bg", bg=True)
            time.sleep(1 / 12)   # ~12 packets/s total
        else:
            time.sleep(0.2)


# --------------------------------------------------------------------------
# Console commands
# --------------------------------------------------------------------------
HELP = f"""
{C['bold']}Commands{C['x']}
  send <src> <dst> <message>     send one chat message, e.g.  send u z hello
  stream <src> <dst> [n] [rate]  send n messages at rate/s (default 15 @ 5/s) + summary
  congest <a> <b> [factor]       slow link a<->b by factor (default 10x)
  clear                          remove all congestion
  load on|off                    background traffic u,v,w,x -> z (~12 pkt/s, not printed)
  mode q|dijkstra                switch routing algorithm
  table <node> [dst]             show node's learned estimates (its 'forwarding table')
  stats                          drops per link
  demo                           run the whole scripted demo automatically
  quit
Ports: {', '.join(f'{n}={p}' for n, p in PORT.items())}
"""


def cmd_table(node, dst="z"):
    r = NET.routers[node]
    if dst == node:
        say("  (that's the node itself)")
        return
    best = min(r.Q[dst], key=r.Q[dst].get)
    say(f"  {C['bold']}{node}'s estimates to reach {dst}{C['x']}   (Dijkstra table says: via {STATIC[node][dst]})")
    for n, v in sorted(r.Q[dst].items(), key=lambda kv: kv[1]):
        mark = f"{C['g']}  <- Q-routing picks this{C['x']}" if n == best else ""
        say(f"    via {n}: {v*1000:7.1f} ms{mark}")


def cmd_stream(src, dst, n=15, rate=5.0, quiet_label=None):
    ids = []
    for i in range(n):
        ids.append(NET.routers[src].originate(dst, f"chat {i+1}"))
        time.sleep(1.0 / rate)
    deadline = time.time() + 6
    while time.time() < deadline and not all(i in NET.deliveries for i in ids):
        time.sleep(0.1)
    got = [NET.deliveries[i] for i in ids if i in NET.deliveries]
    if not got:
        say(f"  {C['r']}nothing delivered{C['x']}")
        return None
    avg = sum(d for d, _ in got) / len(got) * 1000
    paths = Counter("→".join(p) for _, p in got)
    say(f"\n  {C['bold']}SUMMARY [{NET.mode}]{C['x']} delivered {len(got)}/{n}, "
        f"avg delay {C['bold']}{avg:.0f} ms{C['x']}, max {max(d for d, _ in got)*1000:.0f} ms")
    for p, c in paths.most_common():
        say(f"     {c:3d} x  {p}")
    return avg


def run_demo():
    step = lambda t: say(f"\n{C['y']}{C['bold']}=== {t} ==={C['x']}")
    step("1) Normal network, Dijkstra: everything u->z goes u→x→y→z (least cost = 4)")
    NET.mode = "dijkstra"
    cmd_stream("u", "z", 10, 5)
    step("2) Congest link y-z (10x slower) + background traffic, still Dijkstra")
    NET.tx_mult[("y", "z")] = NET.tx_mult[("z", "y")] = 10
    NET.bg_on = True
    time.sleep(1)
    d_avg = cmd_stream("u", "z", 15, 5)
    NET.bg_on = False
    time.sleep(4)   # let queues drain
    step("3) Same congestion, switch to Q-routing (learning)")
    NET.mode = "q"
    NET.bg_on = True
    time.sleep(3)   # background traffic teaches the routers
    cmd_table("y")
    q_avg = cmd_stream("u", "z", 15, 5)
    NET.bg_on = False
    cmd_table("y")
    step("4) Congestion clears - does Q-routing find y→z again?")
    NET.tx_mult.clear()
    NET.bg_on = True
    time.sleep(6)   # old estimates age out; routers re-test y→z
    cmd_stream("u", "z", 15, 5)
    NET.bg_on = False
    cmd_table("y")
    if d_avg and q_avg:
        say(f"\n{C['bold']}RESULT under congestion: Dijkstra avg {d_avg:.0f} ms vs Q-routing avg {q_avg:.0f} ms{C['x']}")


def main():
    for n in NODES:
        NET.routers[n] = Router(n)
    threading.Thread(target=background_traffic, daemon=True).start()
    say(f"{C['bold']}AI-assisted routing demo{C['x']} - 6 routers up on {HOST}, mode = {NET.mode}")
    say(HELP)
    while True:
        try:
            line = input(f"{C['b']}[{NET.mode}]> {C['x']}").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        parts = line.split()
        cmd, args = parts[0].lower(), parts[1:]
        try:
            if cmd == "help":
                say(HELP)
            elif cmd == "send":
                NET.routers[args[0]].originate(args[1], " ".join(args[2:]) or "hi")
            elif cmd == "stream":
                n = int(args[2]) if len(args) > 2 else 15
                rate = float(args[3]) if len(args) > 3 else 5.0
                cmd_stream(args[0], args[1], n, rate)
            elif cmd == "congest":
                a, b = args[0], args[1]
                if b not in NEIGHBORS[a]:
                    say(f"  {a}-{b} is not a link")
                    continue
                f = float(args[2]) if len(args) > 2 else 10.0
                NET.tx_mult[(a, b)] = NET.tx_mult[(b, a)] = f
                say(f"  {C['r']}link {a}<->{b} now {f:g}x slower ({TX_TIME*f*1000:.0f} ms per packet){C['x']}")
            elif cmd == "clear":
                NET.tx_mult.clear()
                say("  all links back to normal")
            elif cmd == "load":
                NET.bg_on = args[0] == "on"
                say(f"  background traffic {'ON' if NET.bg_on else 'OFF'}")
            elif cmd == "mode":
                NET.mode = "dijkstra" if args[0].startswith("d") else "q"
                say(f"  routing mode = {NET.mode}")
            elif cmd == "table":
                cmd_table(args[0], args[1] if len(args) > 1 else "z")
            elif cmd == "stats":
                if not NET.drops:
                    say("  no drops")
                for (a, b), c in NET.drops.most_common():
                    say(f"  {a}->{b}: {c} dropped")
            elif cmd == "demo":
                run_demo()
            elif cmd in ("quit", "exit"):
                break
            else:
                say("  unknown command (type help)")
        except (IndexError, KeyError, ValueError):
            say("  bad arguments (type help)")
    for r in NET.routers.values():
        r.sock.close()


if __name__ == "__main__":
    main()
