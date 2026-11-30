#!/usr/bin/env python3
"""Body-movement numbers on the clip time grid, from pose_period.py keypoints.

    .venv/bin/python pose_features.py out/periodN_pose.npz out/periodN_players.csv out/periodN_clips.npz out/periodN_posef.npz

For each clip centre (clip_embed.py's 0.5 s grid) and the skaters seen within
WIN s of it, measured in body lengths (shoulder to ankle) so near and far
players compare:
  wrist_v      fastest wrist speed relative to the shoulders (body lengths / s); a shot is a sudden arm whip
  wrist_v2     mean of the two fastest (a second player reacting)
  reach        widest wrist-to-shoulder spread (arms out on a slapper / follow-through)
  raised       most a wrist rises above its shoulder (windup)
  hands_apart  widest gap between a player's wrists (two hands on the stick, loading)
  crouch       deepest knee bend (hip-to-ankle height over body length, low = bent)
  turn_v       fastest change in shoulder angle (body rotation through a shot)
  n            skaters with a usable pose
each also split by team (_us, _them) for the first two, since who shoots matters.
"""
import sys

import numpy as np
import pandas as pd

WIN, MIN_CONF = 0.4, 0.3
NAMES = ["wrist_v", "wrist_v2", "reach", "raised", "hands_apart", "crouch", "turn_v", "n",
         "wrist_v_us", "wrist_v_them", "reach_us", "reach_them"]


def per_box(z, players):
    kp, kc = z["kp"], z["kc"]
    ok = lambda j: kc[:, j] > MIN_CONF
    sh = (kp[:, 5] + kp[:, 6]) / 2
    an = (kp[:, 15] + kp[:, 16]) / 2
    hip = (kp[:, 11] + kp[:, 12]) / 2
    body = np.linalg.norm(sh - an, axis=1)
    good = ok(5) & ok(6) & ok(15) & ok(16) & (body > 5)
    d = pd.DataFrame({"frame": z["frame"], "tid": z["tid"], "body": np.where(good, body, np.nan)})
    for j, name in ((9, "lw"), (10, "rw")):
        v = ok(j)
        d[name + "x"] = np.where(v, kp[:, j, 0], np.nan)
        d[name + "y"] = np.where(v, kp[:, j, 1], np.nan)
    for j, name in ((5, "ls"), (6, "rs")):
        d[name + "x"], d[name + "y"] = kp[:, j, 0], kp[:, j, 1]
    d["hipy"], d["anky"] = hip[:, 1], an[:, 1]
    d["sh_ang"] = np.arctan2(kp[:, 6, 1] - kp[:, 5, 1], kp[:, 6, 0] - kp[:, 5, 0])
    p = players[["frame", "tid", "sec", "team"]]
    d = d.merge(p, on=["frame", "tid"])
    d = d[d.team.isin(["us", "them"]) & d.body.notna()].sort_values(["tid", "frame"])
    B = d.body
    # per-player motion between consecutive poses of the same track
    g = d.groupby("tid")
    dt = g.sec.diff()
    # wrists relative to the shoulders, so skating and camera pans drop out
    d["mx"], d["my"] = (d.lsx + d.rsx) / 2, (d.lsy + d.rsy) / 2
    for w in ("lw", "rw"):
        d[w + "rx"], d[w + "ry"] = d[w + "x"] - d.mx, d[w + "y"] - d.my
    g = d.groupby("tid")
    # left / right keypoints swap now and then: take the pairing of this pose's wrists
    # with the last pose's that moves them least, and treat the shoulder line as undirected
    prev = {c: g[c].shift() for c in ("lwrx", "lwry", "rwrx", "rwry")}
    step = lambda a, b: np.hypot(d[a + "rx"] - prev[b + "rx"], d[a + "ry"] - prev[b + "ry"])
    same = np.fmax(step("lw", "lw"), step("rw", "rw"))
    swap = np.fmax(step("lw", "rw"), step("rw", "lw"))
    d["wrist_v"] = np.fmin(same, swap) / B / dt
    d["turn_v"] = np.abs(np.angle(np.exp(2j * g.sh_ang.diff()))) / 2 / dt
    bad = (dt <= 0) | (dt > 0.25)
    d.loc[bad, ["wrist_v", "turn_v"]] = np.nan
    reach = [np.hypot(d[w + "x"] - d[s + "x"], d[w + "y"] - d[s + "y"]) for w, s in (("lw", "ls"), ("rw", "rs"))]
    d["reach"] = np.fmax(*reach) / B
    d["raised"] = np.fmax(d.lsy - d.lwy, d.rsy - d.rwy) / B      # image y grows downward
    d["hands_apart"] = np.hypot(d.lwx - d.rwx, d.lwy - d.rwy) / B
    d["crouch"] = (d.anky - d.hipy) / B
    return d


def main(pose, players, clips, out):
    d = per_box(np.load(pose), pd.read_csv(players))
    grid = np.load(clips)["sec"]
    s = d.sec.values
    order = np.argsort(s)
    d, s = d.iloc[order], s[order]
    F = np.full((len(grid), len(NAMES)), np.nan, np.float32)
    for i, t in enumerate(grid):
        a, b = np.searchsorted(s, t - WIN), np.searchsorted(s, t + WIN)
        if b <= a:
            continue
        w = d.iloc[a:b]
        top = np.sort(w.wrist_v.dropna().values)[::-1]
        us, th = w[w.team == "us"], w[w.team == "them"]
        F[i] = [top[0] if len(top) else np.nan, top[:2].mean() if len(top) else np.nan,
                w.reach.max(), w.raised.max(), w.hands_apart.max(), w.crouch.min(), w.turn_v.max(),
                w.tid.nunique(), us.wrist_v.max(), th.wrist_v.max(), us.reach.max(), th.reach.max()]
    np.savez(out, sec=grid, feat=F, names=np.array(NAMES))
    print(f"{len(grid)} clip times, {np.isfinite(F[:, 0]).mean():.0%} with a wrist speed; "
          f"wrist_v median {np.nanmedian(F[:, 0]):.2f}, p99 {np.nanpercentile(F[:, 0], 99):.2f} body lengths/s")


if __name__ == "__main__":
    main(*sys.argv[1:])
