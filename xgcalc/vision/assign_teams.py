#!/usr/bin/env python3
"""Keep the boxes that are on the ice and give each track a team.

    .venv/bin/python assign_teams.py out/period1_det.csv out/period1_feat.csv out/period1_players.csv [--us dark|light] [--cam out/period1_cam.npz --arena arenas/X.json]

A box counts as on the ice when its feet land inside the boards on the rink
map (--cam; the nearest mapped frame within NEAR_FRAMES) and, with --arena
(camera position), its height fits a skater standing there (H_LO-H_HI times
the expected height). Without a map for
that frame it falls back to colour: the pixels under its feet are mostly ice.
The colour test alone fails behind the near-side glass, where the ice looks
dark (TMU 2026-10-23: 0-13% of near-board skaters kept), and passes players
sitting on the far bench, so the map decides wherever it can. X, Y (rink
feet, NaN when unmapped) are written for every box.
A track's team comes from its median torso colours over its whole life:
  dark  (navy)               -> us    (UofT wore navy at Lakehead; --us light
  white                      -> them   swaps the two, e.g. at home in white)
  coloured, not mostly white  -> same side as dark, e.g. TMU's royal blue
                                 (colour >= 0.15 and white < 0.35)
  neither (stripes blur grey) -> ref
  dark but torso saturation under --ref-sat -> ref (Varsity's dim stream makes
                                 the stripes read dark; TMU players' torsos sit
                                 at 25-55, the refs' at 6-17)
Thresholds were read off crops from 2026-11-13 at Lakehead; a game with other
jerseys needs its own. Tracks seen fewer than MIN_SEEN times are dropped.
"""
import sys

import json

import cv2
import numpy as np
import pandas as pd

import camera

FEET_ICE, MIN_SEEN = 0.5, 8
NEAR_FRAMES, HALF_X, HALF_Y = 9, 102.0, 44.0     # rink-map frames are every 6th; inside the boards + a little
TALL_FT, H_LO, H_HI = 5.5, 0.65, 1.45           # TMU P1 centre ice: 2-98% of boxes are 0.69-1.29x
FRAME_H, STILL_FT, NEAR_SIDE = camera.H, 0.7, -30.0  # fans just over the near glass sit still: drop near-side tracks that never move


def rink_xy(d, cam, pos=None):
    """Feet of every box in rink feet, through the nearest mapped frame, and (with
    the camera position) how tall a skater standing there would look, in pixels."""
    c = np.load(cam)
    ok = c["ok"].astype(bool)
    fr, H, P = c["frames"][ok], c["H"][ok], c["params"][ok]
    X, Y, E = (np.full(len(d), np.nan) for _ in range(3))
    if not len(fr):
        return X, Y, E
    f = d.frame.values
    j = np.clip(np.searchsorted(fr, f), 1, len(fr) - 1)
    j = np.where(np.abs(fr[j - 1] - f) <= np.abs(fr[j] - f), j - 1, j)
    near = np.abs(fr[j] - f) <= NEAR_FRAMES
    pts = np.c_[(d.x1.values + d.x2.values) / 2, d.y2.values].astype(np.float64)
    for k in np.unique(j[near]):
        m = near & (j == k)
        X[m], Y[m] = cv2.perspectiveTransform(pts[m].reshape(-1, 1, 2), H[k]).reshape(-1, 2).T
        if pos is not None:
            pan, tilt, roll, lf = P[k]
            n = m.sum()
            foot = np.c_[X[m], Y[m], np.zeros(n)]
            head = np.c_[X[m], Y[m], np.full(n, TALL_FT)]
            a = camera.project(foot, pos, pan, tilt, roll, np.exp(lf))
            b = camera.project(head, pos, pan, tilt, roll, np.exp(lf))
            E[m] = np.abs(a[:, 1] - b[:, 1])
    return X, Y, E


def main(det, feat, out, us="dark", cam=None, arena=None, ref_sat=None):
    d = pd.read_csv(det).merge(pd.read_csv(feat), on=["frame", "tid"])
    pos = np.array(json.load(open(arena))["camera"]["pos"], float) if arena else None
    d["X"], d["Y"], d["exp_h"] = rink_xy(d, cam, pos) if cam else (np.nan, np.nan, np.nan)
    mapped = d.X.notna()
    inside = (d.X.abs() <= HALF_X) & (d.Y.abs() <= HALF_Y)
    if pos is not None:     # a fan's head at the bottom of the frame lands on the ice but is far too short
        r = (d.y2 - d.y1) / d.exp_h
        inside &= (r >= H_LO) & (r <= H_HI) & (d.y2 < FRAME_H - 5)   # cut off by the frame bottom: front-row fans
    d = d[(mapped & inside) | (~mapped & (d.feet_ice > FEET_ICE))]
    if pos is not None:
        g = d[d.X.notna()].groupby("tid").agg(y=("Y", "median"), sx=("X", "std"), sy=("Y", "std"))
        still = g[(g.y < NEAR_SIDE) & (np.maximum(g.sx, g.sy) < STILL_FT)].index
        d = d[~d.tid.isin(still)]
    agg = dict(n=("frame", "size"), white=("white", "median"), dark=("dark", "median"))
    if "colour" in d:
        agg["colour"] = ("colour", "median")
    if "sat" in d:
        agg["sat"] = ("sat", "median")
    t = d.groupby("tid").agg(**agg)
    t = t[t.n >= MIN_SEEN]
    light, dark = ("them", "us") if us == "dark" else ("us", "them")
    t["team"] = "ref"
    t.loc[t.white >= 0.2, "team"] = light
    t.loc[t.dark >= 0.55, "team"] = dark
    if "colour" in t:                       # bright jerseys (TMU royal blue) that are not mostly white
        t.loc[(t.colour >= 0.15) & (t.white < 0.35), "team"] = dark
    if ref_sat is not None and "sat" in t:  # dark but colourless: stripes in dim light (Varsity), not a jersey
        t.loc[(t.team == dark) & (t.sat < float(ref_sat)), "team"] = "ref"
    d = d.merge(t[["team"]], left_on="tid", right_index=True)
    d["fx"] = (d.x1 + d.x2) // 2          # feet: bottom centre of the box
    d["fy"] = d.y2
    d[["frame", "sec", "tid", "team", "x1", "y1", "x2", "y2", "fx", "fy", "conf", "ice", "X", "Y"]] \
        .sort_values(["frame", "tid"]).to_csv(out, index=False)
    per = d.groupby(["frame", "team"]).size().unstack(fill_value=0)
    print(f"{len(d)} boxes on ice ({mapped.mean():.0%} of detections placed by the rink map), "
          f"{len(t)} tracks: {t.team.value_counts().to_dict()}")
    print("per frame, median (p10-p90):",
          {k: f"{per[k].median():.0f} ({per[k].quantile(.1):.0f}-{per[k].quantile(.9):.0f})" for k in per})
    life = t.n * 2 / 30
    print(f"track life: median {life.median():.1f}s, p90 {life.quantile(.9):.1f}s, longest {life.max():.0f}s")


if __name__ == "__main__":
    argv, opt = sys.argv[1:], {}
    for k in ("--us", "--cam", "--arena", "--ref-sat"):
        if k in argv:
            i = argv.index(k)
            opt[k[2:]] = argv[i + 1]
            argv = argv[:i] + argv[i + 2:]
    main(*argv, us=opt.get("us", "dark"), cam=opt.get("cam"), arena=opt.get("arena"), ref_sat=opt.get("ref-sat"))
