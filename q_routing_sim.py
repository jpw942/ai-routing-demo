"""
q_routing_sim.py  -  AI-Assisted Routing demo (CSE 3461, Group Project 2)

Compares two routing algorithms on the 6-router lecture graph (L20 Dijkstra
Example-I / L21_a), with all traffic from u, v, w, x headed to server z:

  1. Dijkstra / link-state (L20): fixed link costs, so routes never react to congestion.
  2. Q-routing (Boyan & Littman, 1994): a learned version of distance-vector routing.

        Bellman-Ford (class):  Dx(y) = min_v { c(x,v) + Dv(y) }
        Q-routing:             Qx(d,v) <- Qx(d,v) + eta * ( q + s + min_w Qv(d,w) - Qx(d,v) )

     q = queueing delay at x (FCFS, L19), s = transmission + propagation on (x,v),
     min_w Qv(d,w) = v's own time-to-destination estimate. The "cost" is MEASURED, not fixed.

Network model (discrete-event): every directed link has a finite FCFS drop-tail queue,
transmission = TX_MS per packet (1 pkt/ms), propagation = lecture link cost in ms,
Poisson arrivals at each source.

Outputs (./results): load_sweep.png, congestion.png, link_usage.png, results.csv
Run:  python q_routing_sim.py           (needs: pip install matplotlib)
"""

import csv
import heapq
import os
import random
from collections import defaultdict, deque

# Lecture graph (L20 slide 8): link costs c(a,b)
LINKS = {
    ("u", "v"): 2, ("u", "x"): 1, ("u", "w"): 5, ("v", "x"): 2, ("v", "w"): 3,
    ("x", "w"): 3, ("x", "y"): 1, ("w", "y"): 1, ("w", "z"): 5, ("y", "z"): 2,
}
NODES = ["u", "v", "w", "x", "y", "z"]
SOURCES = ["u", "v", "w", "x"]  # everyone talks to the "server" at z
DEST = "z"

TX_MS = 1.0          # transmission time per packet per link (ms) -> 1 pkt/ms capacity
BUFFER = 60          # packets per output queue (drop-tail when full)
TTL = 16             # max hops before a packet is dropped
ETA = 0.5            # Q-routing learning rate
EPSILON = 0.03       # exploration probability

NEIGHBORS = defaultdict(dict)
for (a, b), c in LINKS.items():
    NEIGHBORS[a][b] = NEIGHBORS[b][a] = c


def dijkstra(source):
    """L20 Dijkstra: returns D (cost) and p (predecessor) dicts."""
    D = {n: float("inf") for n in NODES}
    p = {n: None for n in NODES}
    D[source] = 0
    Nprime = set()
    while len(Nprime) < len(NODES):
        w = min((n for n in NODES if n not in Nprime), key=lambda n: D[n])
        Nprime.add(w)
        for v, c in NEIGHBORS[w].items():
            if v not in Nprime and D[w] + c < D[v]:
                D[v], p[v] = D[w] + c, w
    return D, p


# All-pairs shortest paths, computed once: DIST[s][d] and forwarding table NEXT_HOP[s][d]
DIST, NEXT_HOP = {}, defaultdict(dict)
for s in NODES:
    DIST[s], p = dijkstra(s)
    for d in NODES:
        if d != s:
            hop = d
            while p[hop] != s:
                hop = p[hop]
            NEXT_HOP[s][d] = hop


class Sim:
    """Discrete-event simulator.
    algo: "dijkstra" or "q";  load: total offered load (pkts/ms) into z, split over SOURCES
    congestion: (t_start, t_end, (a,b), tx_multiplier) or None
    """

    def __init__(self, algo, load, duration, seed=1, congestion=None, warmup=2000.0):
        self.algo, self.load, self.duration, self.warmup = algo, load, duration, warmup
        self.congestion = congestion
        self.rng = random.Random(seed)
        self.now, self.events, self.seq = 0.0, [], 0
        self.queues = defaultdict(deque)      # (a,b) -> packets waiting
        self.busy = defaultdict(bool)         # (a,b) -> transmitting?
        # Q-table starts at the Dijkstra cost estimate (prop + tx per hop),
        # so Q-routing STARTS where link-state routing is, then adapts.
        self.Q = {x: {d: {v: c + DIST[v][d] + (1 if v == d else 3) * TX_MS
                          for v, c in NEIGHBORS[x].items()}
                      for d in NODES if d != x}
                  for x in NODES}
        self.delivered = []        # (t_arrive, delay, path)
        self.dropped = self.generated = 0
        self.into_z = defaultdict(int)

    def schedule(self, t, kind, data):
        self.seq += 1
        heapq.heappush(self.events, (t, self.seq, kind, data))

    def tx_time(self, link):
        if self.congestion:
            t0, t1, slow_link, mult = self.congestion
            if t0 <= self.now < t1 and link == slow_link:
                return TX_MS * mult
        return TX_MS

    def choose_next_hop(self, node, pkt):
        d = pkt["dst"]
        if self.algo == "dijkstra":
            return NEXT_HOP[node][d]
        options = [n for n in NEIGHBORS[node] if n not in pkt["path"]] or list(NEIGHBORS[node])
        if self.rng.random() < EPSILON:
            return self.rng.choice(options)
        return min(options, key=lambda n: self.Q[node][d][n])

    def arrive(self, node, pkt, from_node=None):
        d = pkt["dst"]
        if from_node is not None and self.algo == "q":
            # Q-routing update at the PREVIOUS hop, using feedback from `node`
            elapsed = self.now - pkt["enq_time"]          # queueing + tx + propagation
            t_est = 0.0 if node == d else min(self.Q[node][d].values())
            old = self.Q[from_node][d][node]
            self.Q[from_node][d][node] = old + ETA * (elapsed + t_est - old)
        if node == d:
            self.into_z[(from_node, node)] += 1
            if pkt["born"] >= self.warmup:
                self.delivered.append((self.now, self.now - pkt["born"], pkt["path"]))
            return
        if len(pkt["path"]) <= TTL:
            link = (node, self.choose_next_hop(node, pkt))
            if len(self.queues[link]) < BUFFER:
                pkt["enq_time"] = self.now
                self.queues[link].append(pkt)
                if not self.busy[link]:
                    self.start_tx(link)
                return
        self.dropped += pkt["born"] >= self.warmup     # TTL expired or buffer full

    def start_tx(self, link):
        self.busy[link] = bool(self.queues[link])
        if not self.busy[link]:
            return
        pkt = self.queues[link].popleft()
        a, b = link
        done = self.now + self.tx_time(link)
        self.schedule(done, "tx_done", link)
        self.schedule(done + NEIGHBORS[a][b], "arrive", (b, pkt, a))

    def run(self):
        rate_each = self.load / len(SOURCES)
        for s in SOURCES:
            self.schedule(self.rng.expovariate(rate_each), "gen", s)
        while self.events:
            t, _, kind, data = heapq.heappop(self.events)
            if t > self.duration:
                break
            self.now = t
            if kind == "gen":
                self.generated += t >= self.warmup
                self.arrive(data, {"src": data, "dst": DEST, "born": t, "path": [data], "enq_time": t})
                self.schedule(t + self.rng.expovariate(rate_each), "gen", data)
            elif kind == "tx_done":
                self.start_tx(data)
            else:  # "arrive"
                node, pkt, frm = data
                pkt["path"] = pkt["path"] + [node]
                self.arrive(node, pkt, frm)
        return self

    def avg_delay(self):
        return sum(d for _, d, _ in self.delivered) / max(1, len(self.delivered))

    def loss_pct(self):
        return 100.0 * self.dropped / max(1, self.generated)

    def pct_via_w_to_z(self):
        wz = self.into_z[("w", "z")]
        return 100.0 * wz / max(1, wz + self.into_z[("y", "z")])


# ----------------------------------------------------------------------------
# Experiments
# ----------------------------------------------------------------------------
def load_sweep(loads, duration=30000, seeds=(1, 2, 3)):
    rows = []
    for load in loads:
        for algo in ("dijkstra", "q"):
            sims = [Sim(algo, load, duration, seed=sd).run() for sd in seeds]
            mean = lambda f: sum(f(s) for s in sims) / len(sims)
            r = {"load_pkts_per_ms": load, "algo": algo, "avg_delay_ms": mean(Sim.avg_delay),
                 "loss_pct": mean(Sim.loss_pct), "pct_via_w_to_z": mean(Sim.pct_via_w_to_z)}
            rows.append(r)
            print(f"load={load:4.2f}  {algo:8s}  delay={r['avg_delay_ms']:7.1f} ms  "
                  f"loss={r['loss_pct']:5.1f}%  via w->z={r['pct_via_w_to_z']:5.1f}%")
    return rows


def binned(delivered, bin_ms=500, duration=40000):
    nb = int(duration // bin_ms)
    sums, counts = [0.0] * nb, [0] * nb
    for t, d, _ in delivered:
        i = int(t // bin_ms)
        if i < nb:
            sums[i] += d
            counts[i] += 1
    xs = [(i + 0.5) * bin_ms / 1000 for i in range(nb)]
    ys = [sums[i] / counts[i] if counts[i] else None for i in range(nb)]
    return xs, ys


# (algo, color, marker, legend label)
STYLES = [("dijkstra", "#2a6fdb", "o-", "Dijkstra (link state)"),
          ("q", "#e8590c", "s-", "Q-routing (learned)")]


def style_axes(ax, xlabel, ylabel, title, **legend_kw):
    ax.set(xlabel=xlabel, ylabel=ylabel, title=title)
    ax.grid(alpha=0.3)
    ax.legend(**legend_kw)


def main():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
    os.makedirs(out, exist_ok=True)
    save = lambda fig, name: (fig.tight_layout(), fig.savefig(os.path.join(out, name), dpi=200))

    print("Forwarding table toward z (Dijkstra):", {n: NEXT_HOP[n]["z"] for n in SOURCES + ["y"]})
    print("\n=== Load sweep ===")
    loads = [0.2, 0.4, 0.6, 0.8, 0.9, 1.0, 1.1, 1.2, 1.4, 1.6]
    rows = load_sweep(loads)

    with open(os.path.join(out, "results.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    def plot_vs_load(ax, key):
        for algo, color, marker, label in STYLES:
            ax.plot(loads, [r[key] for r in rows if r["algo"] == algo], marker, color=color, label=label)

    xlabel = "Offered load into z (packets/ms)"

    # --- Plot 1: delay + loss vs load ---------------------------------------
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.2))
    plot_vs_load(ax1, "avg_delay_ms")
    ax1.axvline(1.0, color="gray", ls=":", lw=1)
    ax1.text(1.02, ax1.get_ylim()[1] * 0.9, "y→z link\ncapacity", fontsize=8, color="gray")
    style_axes(ax1, xlabel, "Average end-to-end delay (ms)", "Delay vs. load")
    plot_vs_load(ax2, "loss_pct")
    style_axes(ax2, xlabel, "Packet loss (%)", "Loss (buffer overflow) vs. load")
    fig.suptitle("Lecture graph (u,v,w,x,y,z): all traffic to z", fontsize=11)
    save(fig, "load_sweep.png")

    # --- Plot 2: link usage --------------------------------------------------
    fig, ax = plt.subplots(figsize=(6, 4))
    plot_vs_load(ax, "pct_via_w_to_z")
    ax.set_ylim(-3, 60)
    style_axes(ax, xlabel, "% of packets entering z over link w→z",
               "Does the router use the 'unused' w→z link?")
    save(fig, "link_usage.png")

    # --- Plot 3: congestion event (y->z at 1/3 speed from t=10s to t=25s) ----
    print("\n=== Congestion event (y->z slows to 1/3 speed from t=10s to t=25s) ===")
    fig, ax = plt.subplots(figsize=(9, 4))
    for algo, color, _, label in STYLES:
        s = Sim(algo, 0.7, 40000, seed=7, congestion=(10000, 25000, ("y", "z"), 3.0), warmup=0).run()
        ax.plot(*binned(s.delivered), color=color, label=label, lw=1.8)
        during = [d for t, d, _ in s.delivered if 12000 <= t < 25000]
        print(f"{algo:8s}: avg delay during congestion = {sum(during)/max(1,len(during)):.1f} ms, "
              f"total drops = {s.dropped}")
    ax.axvspan(10, 25, color="red", alpha=0.08)
    ax.text(11.0, ax.get_ylim()[1] * 0.62, "y→z link congested\n(Dijkstra keeps using it;\nqueue fills, packets dropped)",
            color="firebrick", fontsize=9)
    style_axes(ax, "Time (s)", "Avg delay of delivered packets (ms)",
               "Load 0.7 pkt/ms; link y→z slows to 1/3 speed at t=10s, recovers at t=25s", loc="upper right")
    save(fig, "congestion.png")
    print(f"\nPlots + results.csv saved to {out}")


if __name__ == "__main__":
    main()
