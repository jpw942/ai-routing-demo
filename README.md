# AI-Assisted Routing: Dijkstra vs. Q-Routing

A small network simulator comparing two routing algorithms on a 6-router graph (u, v, w, x, y, z), with all traffic headed to z:

- **Dijkstra (link-state):** always forwards on the fixed least-cost path, even when that path gets congested.
- **Q-routing** (Boyan & Littman, 1994): a reinforcement-learning version of distance-vector routing (Bellman-Ford). Routers learn link costs from measured delays, so they shift traffic away from congestion on their own.

Built for CSE 3461 (Computer Networking), Group Project 2.

## Results

![Delay and loss vs. load](results/load_sweep.png)

| Offered load (pkts/ms) | Dijkstra delay / loss | Q-routing delay / loss |
|---|---|---|
| 0.2 | 6.4 ms / 0% | 6.6 ms / 0% |
| 1.0 | 37.2 ms / 0.7% | 8.4 ms / 0% |
| 1.4 | 110.7 ms / 28.5% | 15.6 ms / 0% |

At low load, Dijkstra is slightly faster, because Q-routing spends a little traffic exploring other paths. Once the shortest path's link saturates, Q-routing spreads traffic onto the unused w→z link and stays far ahead.

When link y→z slows to 1/3 speed for 15 seconds, Dijkstra's average delay jumps to 187 ms and it drops 5,469 packets. Q-routing reroutes, averages 10.7 ms and drops none ([plot](results/congestion.png)).

## Running it

```bash
pip install matplotlib
python q_routing_sim.py   # runs the experiments, writes plots + CSV to results/
python live_demo.py       # live version on real UDP sockets (standard library only); type "help"
```

`live_demo.py` runs each router as a thread with its own UDP port (5001–5006), so you can watch every hop in Wireshark on the loopback interface. See [DEMO_GUIDE.md](DEMO_GUIDE.md) for a walkthrough.
