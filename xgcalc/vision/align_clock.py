#!/usr/bin/env python3
"""Put the tracker on a broadcast's clock using the scorebug, and pick period cuts.

    .venv/bin/python align_clock.py BACKUP.json out/<id>/hd/scorebug.csv out/<id>/hd/ [--pad 20]

The tracker stamps every tap with wall time, and a broadcast is one unbroken
recording, so video time = wall time - E0 for one constant E0. Each tracker
"run" (clock started, i.e. a puck drop) happens at a known game-clock value;
the scorebug says at which video second the clock started running from that
value. E0 is the median over all of them; the spread shows how late the taps
are. Writes:
  clock_events.csv   one row per tracker run: period, clock value, wall, video start, offset
  cuts.csv           period, start, end (video seconds of the full broadcast, padded)
  p{N}_align.csv     tracker_s,video_s pairs for tracker_truth.py, on the cut period's clock
"""
import argparse
import json

import numpy as np
import pandas as pd


def tracker_runs(g):
    """(period, clock seconds left, wall seconds, first run of period?) for every 'run'."""
    out, p, s, run_w, first = [], None, None, None, False
    for e in g["clock"]:
        w = e["w"] / 1000
        if e["k"] == "set":
            if not e.get("sync"):
                first = True
            p, s = e["p"], float(e["s"])
            if run_w is not None:          # a sync while running restarts the count from here
                run_w = w
        elif e["k"] == "run":
            out.append((p, s, w, first))
            first, run_w = False, w
        elif e["k"] == "pause" and run_w is not None:
            s -= w - run_w
            run_w = None
    return out


def clock_start(sb, p, value):
    """Video second at which period p's clock starts running down from `value`."""
    g = sb[(sb.period == p)]
    if g.empty:
        return np.nan
    # samples showing the value (the clock waiting at it), then the first one below it
    at = g[(g.left - value).abs() <= 1.0]
    below = g[g.left < value - 1.0]
    best = np.nan
    for t in at.sec.values[::-1]:
        nxt = below[(below.sec > t) & (below.sec < t + 8)]
        if len(nxt):
            # the clock was at `value` until about (first lower reading - how far below it is)
            r = nxt.iloc[0]
            best = r.sec - (value - r.left)
            break
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("backup")
    ap.add_argument("scorebug")
    ap.add_argument("out")
    ap.add_argument("--pad", type=float, default=20)
    a = ap.parse_args()
    g = json.load(open(a.backup))["game"]
    sb = pd.read_csv(a.scorebug).dropna(subset=["left"])
    rows = []
    for p, s, w, first in tracker_runs(g):
        if p is None or p > 3:
            continue
        v = clock_start(sb, p, s)
        rows.append((p, s, w, first, v, w - v))
    ev = pd.DataFrame(rows, columns=["period", "clock", "wall", "first", "video_s", "E0"])
    ev.to_csv(f"{a.out}/clock_events.csv", index=False)
    ok = ev.dropna()
    E0 = ok.E0.median()
    dev = ok.E0 - E0
    print(f"{len(ok)}/{len(ev)} clock starts found on the scorebug; E0 = {E0:.2f} "
          f"(video s = wall - E0); spread: median |dev| {dev.abs().median():.2f}s, "
          f"p90 {dev.abs().quantile(.9):.2f}s, max {dev.abs().max():.1f}s")
    for p, d in ok.groupby("period"):
        print(f"  P{p}: {len(d)} starts, offset median {d.E0.median() - E0:+.2f}s, "
              f"range {d.E0.min() - E0:+.1f} to {d.E0.max() - E0:+.1f}s")
    cuts = []
    for p in (1, 2, 3):
        d = sb[sb.period == p]
        # the period runs from its opening drop to the clock reaching zero
        t0 = ev[(ev.period == p) & ev["first"]].wall.min()      # tracker_truth's period zero
        start = t0 - E0                                          # the opening drop, by the one offset
        # the end: the first of several readings in a row at 0.0, after the start (one misread is not enough)
        nxt = ev[(ev.period == p + 1) & ev["first"]].wall.min() - E0   # the next period's drop (scorebug period can lag)
        d = d[(d.sec > start + 60) & ~(d.sec > nxt - 30)]
        # (graphics can show a stray countdown to 0:00 mid-period, so it must also stay ended:
        #  almost no later reading of this period may show time left)
        zero = ((d.left <= 0.5).astype(int).rolling(4).sum() >= 4).values
        later_left = (d.left > 5).values[::-1].cumsum()[::-1]
        n_later = np.arange(len(d))[::-1] + 1
        ended = zero & (later_left < 0.1 * n_later)
        end = d.sec.values[ended.argmax()] - 1.5 if ended.any() else d.sec.max()
        cuts.append((p, round(max(0, start - a.pad), 2), round(end + a.pad, 2)))
        c0 = cuts[-1][1]
        pd.DataFrame({"tracker_s": [0.0, 3600.0],
                      "video_s": [round(t0 - E0 - c0, 2), round(t0 - E0 - c0 + 3600, 2)]}).to_csv(
            f"{a.out}/p{p}_align.csv", index=False)
    pd.DataFrame(cuts, columns=["period", "start", "end"]).to_csv(f"{a.out}/cuts.csv", index=False)
    for p, s, e in cuts:
        print(f"  cut P{p}: {s / 60:.2f} - {e / 60:.2f} min ({(e - s) / 60:.1f} min)")


if __name__ == "__main__":
    main()
