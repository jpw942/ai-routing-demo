# AI-Assisted Routing Demo Guide (CSE 3461 Group Project 2)

**Idea in one line:** Dijkstra (L20) picks the least-cost path once and keeps using it even when that path gets congested. Q-routing is distance vector (Bellman-Ford, L20/L21_a) where routers **learn** link costs from measured delays, so traffic moves around congestion on its own.

Everything runs on the **exact graph from lecture**: L20 slide 8, the Dijkstra Example-I graph, which is also the graph on the L21_a traffic-engineering slides.

```
N = {u, v, w, x, y, z}
c(u,v)=2  c(u,x)=1  c(u,w)=5  c(v,x)=2  c(v,w)=3
c(x,w)=3  c(x,y)=1  c(w,y)=1  c(w,z)=5  c(y,z)=2
```

Dijkstra sends **all** traffic headed to z through the y→z link (u→x→y→z, cost 4, the answer from Example-I). The w→z link sits unused. That's the L21_a slide 25–26 question: *"what if the operator wants u-to-z traffic on uvwz, or split across both paths?"* The slide's answer is *"need a new routing algorithm."* **This demo is that new routing algorithm.**

---

## Files

| File | What it is |
|---|---|
| `live_demo.py` | **Live demo.** 6 routers as real UDP sockets on your laptop. Type chat messages and watch them route. Standard library only. |
| `q_routing_sim.py` | **Results.** Simulation that produces the graphs for slide 3. Needs `pip install matplotlib`. |
| `results/load_sweep.png` | Delay and loss vs. load (main results figure) |
| `results/congestion.png` | y→z link congests mid-run: Dijkstra vs Q-routing over time |
| `results/link_usage.png` | % of traffic Q-routing moves onto the "unused" w→z link |
| `results/results.csv` | Raw numbers |

---

## Setup (do this before Dec 3!)

1. Python 3.8+. Run `python live_demo.py` and type `demo`. It runs the whole thing automatically (~1 min). If that works, you're good.
2. Wireshark on the **loopback** interface:
   - **Mac:** `Loopback: lo0`
   - **Windows:** install Npcap with "loopback support" checked, then pick `Adapter for loopback traffic capture`
   - **Linux:** `lo`
3. Display filter: `udp.port >= 5001 && udp.port <= 5006`

**Port = router:** u=5001, v=5002, w=5003, x=5004, y=5005, z=5006. Put this on the slide or say it out loud.

Useful Wireshark filters during the demo:
- `udp contains "DATA"` shows only the chat messages hopping
- `udp contains "FEEDBACK"` shows only the learning packets
- `udp.port == 5006`: shows everything arriving at z. Under congestion, the packets into z come **from 5003 (w)** instead of **5005 (y)**. This is the clearest visual.
- **Statistics → Conversations → UDP** shows how many packets each link carried. Great for a before/after screenshot.

Payloads are plain JSON, so clicking a packet shows `"path": ["u","x","y"]` growing hop by hop, plus feedback like `{"from":"x","hop_time_ms":30.9,"my_estimate_ms":70.0}`.

---

## How it works (what to explain)

**Each router** has a FCFS output queue per link (L19 scheduling) with a finite buffer, so it drops packets when full (L15). Per hop: 20 ms transmission, plus 10 ms of propagation per unit of lecture link cost.

**Dijkstra mode:** a fixed forwarding table from the L20 algorithm. It never changes.

**Q-routing mode:** router x keeps `Q[x][d][n]` = "estimated time to reach destination d if I forward to neighbor n." After every hop, the receiving neighbor sends back one small FEEDBACK packet. x then updates:

```
Bellman-Ford (class):  Dx(d)  = min over n of { c(x,n) + Dn(d) }
Q-routing:             Q[x][d][n] ← Q + η·( measured_hop_time + n's_estimate − Q )
                       next hop    = argmin over n of Q[x][d][n]
```

It's the **same equation as distance vector**, but `c(x,n)` is **measured** (queueing + transmission + propagation, i.e. the delay types from class) instead of set by the operator. L20 slide 8 even says link cost *"could be inversely related to congestion."* Q-routing is one way to actually do that.

Three details you might get asked about:
- **Starting point:** Q-tables start at the Dijkstra answer, so with no congestion both algorithms route identically (u→x→y→z).
- **Exploration (5%):** sometimes a router tries a non-best neighbor so it can discover better paths. That's why you'll see the occasional odd path marked *(exploring at …)*. That's the "learning" part.
- **Estimate aging:** a route the router stopped using never gets feedback, so its bad estimate would stay bad forever. Estimates that haven't been refreshed for 1 s drift back toward normal, so the router re-tests the route. This idea comes from Predictive Q-routing (Choi & Yeung 1996), which fixed this exact weakness in the original algorithm.

---

## Demo script (~3.5 min)

Start `python live_demo.py` and the Wireshark capture **before** you present.

| Time | Do | Say |
|---|---|---|
| 0:00 | Show the graph on the slide | "This is the Dijkstra example graph from L20. Six routers, each one a real UDP socket on this laptop." |
| 0:20 | `mode dijkstra` then `stream u z 10` | "Least-cost path is u-x-y-z, cost 4, same answer as the Example-I table. About 100 ms per message." Point at Wireshark: 5001→5004→5005→5006. |
| 0:50 | `congest y z` then `load on` | "Now link y–z gets 10× slower and other users are sending to z too." |
| 1:00 | `stream u z 15` | Delays climb into **seconds**, and DROP lines appear. "Dijkstra doesn't care. Its forwarding table never changes, so the queue at y fills up (FCFS, finite buffer) and packets drop." |
| 1:40 | `mode q`, wait ~3 s, then `table y` | "Switch to Q-routing. Router y's estimate for going via z jumped from about 50 ms to over a second, because it *measured* it. Now it prefers w." |
| 2:00 | `stream u z 15` | Paths change to **u→w→z / u→x→w→z** at ~150 ms. Wireshark filter `udp.port == 5006`: packets into z now come from 5003 (w). Click a FEEDBACK packet: "this is the learning signal." |
| 2:40 | `clear`, wait ~6 s, `stream u z 15` | "Congestion is gone. Old estimates age out, the routers re-test y–z, and traffic goes back to u-x-y-z." `table y` shows via z is best again. |
| 3:10 | Wrap up | "Same Bellman-Ford idea from DV, but the costs are learned. Delay under congestion: about 4 seconds → about 170 ms." |

`load off` when you're done. **Backup:** the `demo` command runs the whole sequence by itself. Screen-record one run (with Wireshark visible) as your required backup recording.

**Typical live numbers** (they vary a little each run):
- Normal network: ~103 ms
- Congested + Dijkstra: **~3,200–4,200 ms avg, 2–7 of 15 messages dropped**
- Congested + Q-routing: **~150–180 ms, 0 drops**
- After recovery: ~105–130 ms, back on u→x→y→z

---

## Results for slide 3 (from `q_routing_sim.py`)

Simulation on the same graph. FCFS queues of 60 packets, link rate 1 packet/ms, Poisson traffic from u, v, w, x all to z, 3 seeds averaged.

| Load (pkt/ms) | Dijkstra delay | Q-routing delay | Dijkstra loss | Q-routing loss | Q-routing traffic via w→z |
|---|---|---|---|---|---|
| 0.4 | 6.6 ms | 6.9 ms | 0% | 0% | 6.7% |
| 0.8 | 8.2 ms | 7.6 ms | 0% | 0% | 30.3% |
| 1.0 | 37.2 ms | 8.4 ms | 0.7% | 0% | 37.1% |
| 1.2 | 68.6 ms | 10.0 ms | 16.6% | 0% | 42.4% |
| 1.6 | 114.4 ms | 29.5 ms | 37.3% | 0.1% | 46.2% |

**Congestion event** (y→z slows to 1/3 speed for 15 s at load 0.7): Dijkstra avg delay **187 ms** with **5,469 drops**. Q-routing **11 ms** with **0 drops**.

**Key observations to state:**
1. At low load the two are basically the same. Q-routing is slightly *worse* (~0.3 ms) because exploration sometimes takes a longer path. Be honest about this, since it's a real tradeoff.
2. Once load passes the y→z link's capacity (1 pkt/ms), Dijkstra's queue fills and loss shoots up. Q-routing spreads traffic onto w→z, which effectively doubles the capacity into z.
3. Q-routing does the **load balancing from the L21_a slides** (split u-to-z across both paths) with no operator re-tuning link weights.

### Suggested slide 3 bullets
- **Goal:** compare fixed least-cost routing vs. learned routing under congestion
- **Setup:** L20 6-router graph; Python UDP routers (live) + discrete-event sim (results)
- **Q-routing:** Bellman-Ford with measured costs: Q ← Q + η(hop time + neighbor estimate − Q)
- **Result:** congested y→z: Dijkstra ~3.9 s avg + drops vs. Q-routing ~170 ms, 0 drops (live)
- **Result:** at 1.2× link capacity: 16.6% loss vs. 0% (sim), ~42% of traffic shifted to w→z
- **Tradeoff:** feedback overhead (1 small packet per hop), slightly worse at low load
- Figure: `load_sweep.png` or `congestion.png`

---

## Q&A prep

**"Is this really AI?"** Yes, it's reinforcement learning (Q-learning): an agent (each router) takes actions (picks the next hop), gets a reward signal (measured delay), and updates its value estimates. It's small, but it's the same core method studied in ML-based routing research. Say up front that you're showing the core idea, not a production system.

**"Why not just run Dijkstra with congestion-based link costs?"** If every router recomputes at once from load-based costs, all the traffic jumps to the newly cheap path, which then congests, then everything jumps back. The routes oscillate (Kurose & Ross Ch. 5 discusses this). Q-routing updates gradually (η = 0.5), one router and one packet at a time, so traffic spreads out instead of flipping back and forth.

**"What's the overhead?"** One small FEEDBACK packet per hop, which you can see in Wireshark. Compare to DV, which sends whole distance vectors to neighbors (L20/L21_a message complexity).

**"Couldn't packets loop?"** Possibly with bad estimates, so routers avoid neighbors already in the packet's path when they can, plus a TTL of 12 hops.

**"Where would this be used for real?"** Mostly *inside* one network (intra-domain, L21_b), not across ISPs where BGP policy rules. SDN (L21_a) is what makes it deployable: a controller can compute learned routes and install them as match+action rules (L19 OpenFlow).

**"What did you simplify?"** All routers run on one laptop, link delays are emulated with timers, and hop time is measured with a shared clock (real routers would timestamp locally).

---

## References / acknowledgments (put on slides)
- J. Boyan & M. Littman, "Packet Routing in Dynamically Changing Networks: A Reinforcement Learning Approach," *Advances in Neural Information Processing Systems 6*, 1994.
- S. Choi & D. Yeung, "Predictive Q-Routing: A Memory-based Reinforcement Learning Approach to Adaptive Traffic Control," *Advances in Neural Information Processing Systems 8*, 1996.
- Kurose & Ross, *Computer Networking*, 9th ed., Ch. 4–5 (and CSE 3461 lectures L15, L19, L20, L21_a/b).
- Demo code written with AI assistance (Claude); the project PDF asks you to acknowledge resources used.
