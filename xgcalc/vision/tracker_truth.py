#!/usr/bin/env python3
"""Put a Rinkside tracker backup on the video's clock, one period at a time.

    .venv/bin/python tracker_truth.py BACKUP.json 1 out/p1 [--align out/p1_align.csv] [--offset 0]

Writes out/p1_shots.csv, out/p1_poss.csv and out/p1_changes.csv with a
`video_s` column. Without --align it is seconds from the period's first clock
start plus --offset. With --align (from align_tracker.py) the video-minus-
tracker offset is interpolated between matched faceoffs, since it drifts by
10 s or more across a period; it is good to about +-5 s.

The taps are a person's, so they trail the play: a shot is logged anywhere
from about 2 to 10 s after it happens. Compare with a window, not a point.
"""
import argparse
import csv
import json


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("backup")
    ap.add_argument("period", type=int)
    ap.add_argument("out")
    ap.add_argument("--offset", type=float, default=0)
    ap.add_argument("--align")
    a = ap.parse_args()
    g = json.load(open(a.backup))["game"]

    # the first "run" after the period's opening "set" is the opening faceoff
    t0, in_p = None, False
    for e in g["clock"]:
        if e["k"] == "set" and not e.get("sync"):
            in_p = e["p"] == a.period
        elif in_p and e["k"] == "run":
            t0 = e["w"]
            break
    if t0 is None:
        raise SystemExit(f"no clock start for period {a.period}")

    anchors = None
    if a.align:
        al = list(csv.DictReader(open(a.align)))
        at = [float(r["tracker_s"]) for r in al]
        ao = [float(r["video_s"]) - float(r["tracker_s"]) for r in al]
        anchors = (at, ao) if at else None      # empty alignment: fall back to the raw clock

    def vs(w):
        t = (w - t0) / 1000
        if anchors:
            import numpy as np
            return round(t + float(np.interp(t, *anchors)), 1)
        return round(t + a.offset, 1)

    def dump(name, rows, cols):
        with open(f"{a.out}_{name}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["video_s", *cols])
            w.writerows(rows)
        print(f"{name}: {len(rows)}")

    mine = lambda k: [r for r in g[k] if r.get("p") == a.period]
    dump("shots", [[vs(s["w"]), s["team"], s["result"], s["type"], s["x"], s["y"], int(s["rush"]), int(s["xi"])]
                   for s in mine("shots")], ["team", "result", "type", "x", "y", "rush", "cross_ice"])
    dump("poss", [[vs(p["w"]), p["side"]] for p in mine("poss")], ["side"])
    dump("changes", [[vs(c["w"]), " ".join(c["off"]), " ".join(c["on"])] for c in mine("changes")], ["off", "on"])


if __name__ == "__main__":
    main()
