#!/usr/bin/env python3
"""End-neutral position features: shot_features.py's per-net counts turned into attacker / defender
at the net the camera is looking at.

    .venv/bin/python attack_feats.py out/<id>/periodN_feats.csv L|R N out/<id>/periodN_feats_att.csv

L|R: the end UofT shoots at in period 1, in the video's rink coordinates (x < 0 is L).

shot_features.py counts skaters at the left and the right net. Teams switch
ends every period, so a model trained on two periods learns "left" for one
team and is wrong on the third. Here, every frame: the net is the one on the
side the camera aims at; the attacking team there is UofT when that is the
end UofT shoots at this period (the given P1 end, swapped in P2), else TMU.
Not the backup's setup.usRightP1: on 2026-10-23 that says True while the
tracked UofT shots in P1 sit at x ~ -60 in the video's coordinates.
  att_n, def_n     attackers / defenders within 35 ft of that net
  near             closest skater to it (ft); cam_absx = |cam_x|
plus the same rolled over 1 s and 3 s (mean / min / max) and the 1 s change.
"""
import sys

import numpy as np
import pandas as pd

BASE = ["cam_absx", "cam_y", "cam_net_dist", "cam_speed", "zoom", "att_n", "def_n", "near", "n_us", "n_them",
        "ice", "mapped"]


def us_right(p1_end, period):
    r = p1_end.upper() == "R"
    return r if period % 2 == 1 else not r


def main(feats, p1_end, period, out):
    d = pd.read_csv(feats)
    right = d.cam_x > 0
    us_att = right == us_right(p1_end, int(period))
    d["cam_absx"] = d.cam_x.abs()
    us_n = np.where(right, d.us_R, d.us_L)
    them_n = np.where(right, d.them_R, d.them_L)
    d["att_n"] = np.where(us_att, us_n, them_n)
    d["def_n"] = np.where(us_att, them_n, us_n)
    d["near"] = np.where(right, d.near_R, d.near_L)
    d.loc[d.cam_x.isna(), ["att_n", "def_n", "near"]] = np.nan
    t = d.set_index(pd.to_timedelta(d.sec, unit="s"))[BASE].astype(float)
    cols = {}
    for w in ("1s", "3s"):
        for how in ("mean", "min", "max"):
            roll = getattr(t.rolling(w, center=True, min_periods=1), how)()
            for c in BASE:
                cols[f"{c}_{how}{w}"] = roll[c].values
    lag = t.rolling("1s", min_periods=1).mean().shift(5)
    dd = t.rolling("1s", min_periods=1).mean() - lag
    for c in BASE:
        cols[f"{c}_d1s"] = dd[c].values
    o = pd.concat([d[["frame", "sec"] + BASE].reset_index(drop=True), pd.DataFrame(cols)], axis=1)
    o.to_csv(out, index=False)
    print(f"{len(o)} rows, {o.shape[1]} columns")


if __name__ == "__main__":
    main(*sys.argv[1:])
