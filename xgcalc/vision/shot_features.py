#!/usr/bin/env python3
"""Describe each mapped moment of a period with numbers a shot model can use.

    .venv/bin/python shot_features.py out/periodN_players.csv out/periodN_cam.npz out/periodN_scenes.csv out/periodN_feats.csv

One row per mapped frame (5 a second). Rink feet, x along the length, so the
two nets are at x = -89 and x = +89 ("L" and "R").
  cam_x, cam_y, cam_speed, zoom   where the camera aims (it follows the puck)
  us_L, them_L, us_R, them_R      skaters within 35 ft of each net
  near_L, near_R                  closest skater to each net (ft)
  n_us, n_them                    skaters on screen
Then the same over the surrounding 1 s and 3 s (mean / min / max), and the
change from the previous 1 s, since a shot is a pattern in time, not a frame.
"""
import sys

import numpy as np
import pandas as pd

import camera

NET = 89.0
CENTRE = np.array([640.0 * camera.SX, 420.0 * camera.SY, 1.0])


def to_rink(H, xy):
    p = np.c_[xy, np.ones(len(xy))] @ H.T
    return p[:, :2] / p[:, 2:]


def main(players, cam, scenes, out):
    z = np.load(cam)
    frames, H, ok, P = z["frames"], z["H"], z["ok"], z["params"]
    pl = pd.read_csv(players)
    # seconds from the players file's own clock (a 29.97 fps video drifts 2 s a period at f / 30)
    fps = float(np.median(pl.frame[pl.sec > 0] / pl.sec[pl.sec > 0])) if (pl.sec > 0).any() else 30.0
    pl = pl[pl.frame.isin(set(frames[ok]))]
    byf = {f: g for f, g in pl.groupby("frame")}
    ice = pd.read_csv(scenes).set_index("second").ice
    rows = []
    for f, h, good, p in zip(frames, H, ok, P):
        r = {"frame": f, "sec": f / fps, "mapped": int(good)}
        if good:
            c = to_rink(h, CENTRE[None, :2])[0]
            r.update(cam_x=c[0], cam_y=c[1], zoom=p[3])
            g = byf.get(f)
            sk = pd.DataFrame(columns=["team", "x", "y"])
            if g is not None:
                xy = to_rink(h, g[["fx", "fy"]].values.astype(float))
                sk = pd.DataFrame({"team": g.team.values, "x": xy[:, 0], "y": xy[:, 1]})
                sk = sk[(sk.team != "ref") & (sk.x.abs() < 105) & (sk.y.abs() < 48)]
            r["n_us"], r["n_them"] = int((sk.team == "us").sum()), int((sk.team == "them").sum())
            for side, nx in (("L", -NET), ("R", NET)):
                d = np.hypot(sk.x - nx, sk.y)
                r[f"us_{side}"] = int(((d < 35) & (sk.team == "us")).sum())
                r[f"them_{side}"] = int(((d < 35) & (sk.team == "them")).sum())
                r[f"near_{side}"] = float(d.min()) if len(d) else 120.0
        r["ice"] = float(ice.get(int(r["sec"]), np.nan))
        rows.append(r)
    d = pd.DataFrame(rows).sort_values("frame").reset_index(drop=True)
    d["cam_net_dist"] = NET - d.cam_x.abs()
    d["cam_speed"] = np.hypot(d.cam_x.diff(), d.cam_y.diff()) * 5      # ft/s at 5 frames/s
    base = ["cam_x", "cam_y", "cam_net_dist", "cam_speed", "zoom", "n_us", "n_them",
            "us_L", "them_L", "us_R", "them_R", "near_L", "near_R", "ice", "mapped"]
    t = d.set_index(pd.to_timedelta(d.sec, unit="s"))[base].astype(float)
    for w in ("1s", "3s"):
        for how in ("mean", "min", "max"):
            roll = getattr(t.rolling(w, center=True, min_periods=1), how)()
            d[[f"{c}_{how}{w}" for c in base]] = roll.values
    lag = t.rolling("1s", min_periods=1).mean().shift(5)
    d[[f"{c}_d1s" for c in base]] = (t.rolling("1s", min_periods=1).mean() - lag).values
    d.to_csv(out, index=False)
    print(f"{len(d)} rows, {d.mapped.mean():.0%} mapped, {d.shape[1]} columns")


if __name__ == "__main__":
    main(*sys.argv[1:])
