# AI-Assisted Routing: Dijkstra vs. Q-Routing

Compares two routing algorithms on the 6-router Dijkstra example graph from CSE 3461 lecture (L20), with all traffic headed to router z:

- **Dijkstra (link-state):** forwards on a fixed least-cost path and never changes it, even when that path gets congested.
- **Q-routing** (Boyan & Littman, 1994): a reinforcement-learning version of distance-vector routing (Bellman-Ford). Routers learn link costs from measured delays, so traffic moves around congestion on its own.

Built for CSE 3461 (Computer Networking), Group Project 2.

## The network

```
N = {u, v, w, x, y, z}
c(u,v)=2  c(u,x)=1  c(u,w)=5  c(v,x)=2  c(v,w)=3
c(x,w)=3  c(x,y)=1  c(w,y)=1  c(w,z)=5  c(y,z)=2
```

Dijkstra sends all traffic for z over the y→z link (u→x→y→z, cost 4), and the w→z link goes unused. The L21_a traffic-engineering slides ask how to split that traffic across both paths and answer "need a new routing algorithm". Q-routing is one such algorithm.

## How Q-routing works

Router x keeps `Q[x][d][n]`, its estimate of the time to reach destination d through neighbor n. After each hop, the neighbor reports back how long the hop took and its own estimate, and x updates:

```
Bellman-Ford:  Dx(d) = min over n of { c(x,n) + Dn(d) }
Q-routing:     Q[x][d][n] ← Q + η · (measured_hop_time + n's_estimate − Q)
               next hop = argmin over n of Q[x][d][n]
```

It's the same equation as distance vector, except the cost `c(x,n)` is measured (queueing + transmission + propagation delay) instead of set by an operator.

- **Starting point:** Q-tables start at the Dijkstra answer, so with no congestion both algorithms route the same way.
- **Exploration:** a small fraction of packets (3% in the simulator, 5% in the live demo) try a non-best neighbor, so routers can discover better paths.
- **Estimate aging (live demo):** a route that stops being used gets no feedback, so its estimate could stay bad forever. Estimates not refreshed for 1 s drift back toward normal, so routers re-test the route. The idea comes from Predictive Q-routing (Choi & Yeung, 1996).

## Files

| File | What it is |
|---|---|
| `q_routing_sim.py` | Discrete-event simulator that produces the results below. Needs `matplotlib`. |
| `live_demo.py` | Live demo: the 6 routers as real UDP sockets on one machine. Standard library only. |
| `results/` | Plots (`load_sweep.png`, `congestion.png`, `link_usage.png`) and raw numbers (`results.csv`) |

## Results (simulator)

Every link has a 60-packet FCFS output queue and carries 1 packet/ms. Poisson traffic flows from u, v, w and x to z, and each result is the average of 3 random seeds.

![Delay and loss vs. load](results/load_sweep.png)

| Load (pkts/ms) | Dijkstra delay | Q-routing delay | Dijkstra loss | Q-routing loss | Q-routing traffic via w→z |
|---|---|---|---|---|---|
| 0.4 | 6.6 ms | 6.9 ms | 0% | 0% | 6.7% |
| 0.8 | 8.2 ms | 7.6 ms | 0% | 0% | 30.3% |
| 1.0 | 37.2 ms | 8.4 ms | 0.7% | 0% | 37.1% |
| 1.2 | 68.6 ms | 10.0 ms | 16.6% | 0% | 42.4% |
| 1.6 | 114.4 ms | 29.5 ms | 37.3% | 0.1% | 46.2% |

- At low load, Q-routing is slightly slower, because exploration sometimes takes a longer path.
- Once load passes the y→z link's capacity (1 pkt/ms), Dijkstra's queue fills and packet loss climbs. Q-routing spreads traffic onto w→z, which roughly doubles the capacity into z.
- **Congestion event:** when y→z slows to 1/3 speed for 15 s at load 0.7, Dijkstra averages 187 ms of delay and drops 5,469 packets. Q-routing averages 11 ms and drops none ([plot](results/congestion.png)).

## Running it

```bash
pip install matplotlib
python q_routing_sim.py   # runs the experiments, writes plots + CSV to results/
python live_demo.py       # live demo; type "demo" for a scripted ~1 min run, or "help"
```

**Quickest way to see it:** run `python live_demo.py` and type `demo`. It runs the whole comparison automatically in about a minute.

### Live demo commands

| Command | What it does |
|---|---|
| `send <src> <dst> <msg>` | Send one message, e.g. `send u z hello` |
| `stream <src> <dst> [n] [rate]` | Send n messages (default 15 at 5/s), then print a summary |
| `congest <a> <b> [factor]` | Slow link a↔b down (default 10×); `clear` undoes it |
| `load on` / `load off` | Turn background traffic from u, v, w, x to z on or off |
| `mode q` / `mode dijkstra` | Switch routing algorithm |
| `table <node>` | Show a router's learned estimates |
| `stats` | Show packet drops per link |

A typical run: `mode dijkstra`, `congest y z`, `load on`, `stream u z`. Delays climb into seconds and packets drop. Then `mode q`, wait a few seconds, and `stream u z` again: traffic reroutes through w and delay falls to about 150–180 ms.

### Watching it in Wireshark

Each router listens on its own port: **u=5001, v=5002, w=5003, x=5004, y=5005, z=5006**. Capture on the loopback interface (`lo0` on Mac, `lo` on Linux, Npcap loopback adapter on Windows) with filter `udp.port >= 5001 && udp.port <= 5006`.

- `udp contains "DATA"`: messages hopping between routers
- `udp contains "FEEDBACK"`: the learning packets
- `udp.port == 5006`: traffic into z. Under congestion with Q-routing, it arrives from 5003 (w) instead of 5005 (y).

Payloads are plain JSON, so you can watch a packet's `"path"` grow one hop at a time.

## Limitations

- All routers run on one machine, link delays are emulated with timers, and hop times use a shared clock (real routers would timestamp locally).
- Packets carry their path so routers can avoid loops, plus a hop-count TTL. Real Q-routing doesn't carry the path.
- Feedback costs one small extra packet per hop.

## References

- J. Boyan & M. Littman, "Packet Routing in Dynamically Changing Networks: A Reinforcement Learning Approach," *NIPS 6*, 1994.
- S. Choi & D. Yeung, "Predictive Q-Routing: A Memory-based Reinforcement Learning Approach to Adaptive Traffic Control," *NIPS 8*, 1996.
- Kurose & Ross, *Computer Networking*, 9th ed., Ch. 4–5.
