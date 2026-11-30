#!/usr/bin/env python3
"""Snap each frame's rink map to the fixed camera and smooth it over time.

    .venv/bin/python rink_fit.py out/periodN_H.npz arenas/ARENA.json out/periodN_cam.npz

rink_map.py gives a free 8-number transform per frame, which can bend in ways
a real camera cannot. Here each one is replaced by the nearest pan / tilt /
roll / zoom of the calibrated camera (camera_solve.py, solved directly per
frame, so one bad frame cannot spoil the next), then each of the four is smoothed over
time within runs of consecutive frames (the camera moves smoothly; cuts break
runs). Output: frames, H (image -> rink feet, same use as before), params
(pan, tilt, roll, log f), ok.
"""
import json
import sys

import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d
from scipy.optimize import least_squares

import camera
import camera_solve

GRID = np.array([[x, y] for x in np.linspace(100, 1180, 6) for y in np.linspace(250, 700, 4)], float) * [camera.SX, camera.SY]
SMOOTH = 7          # frames (each 1/15 s)


def params_from_H(Hi2r, pos, p0):
    """Camera params whose projection best matches where Hi2r puts the grid."""
    pts = np.c_[GRID, np.ones(len(GRID))] @ Hi2r.T
    rk = pts[:, :2] / pts[:, 2:]
    keep = (np.abs(rk[:, 0]) < 130) & (np.abs(rk[:, 1]) < 70)
    if keep.sum() < 6:
        return None, np.inf
    s = least_squares(lambda p: (camera.project(rk[keep], pos, *p[:3], np.exp(p[3])) - GRID[keep]).ravel(),
                      p0, loss="soft_l1", f_scale=5)
    return s.x, float(np.sqrt(np.mean(s.fun.reshape(-1, 2) ** 2) * 2))


def main(hpath, arena, out):
    z = np.load(hpath)
    frames, H, src = z["frames"], z["H"], z["src"]
    pos = np.array(json.load(open(arena))["camera"]["pos"], float)
    n = len(frames)
    P, err = np.full((n, 4), np.nan), np.full(n, np.inf)
    for i in range(n):
        if src[i] == 0 or not np.isfinite(H[i]).all():
            continue
        x, e = camera_solve.solve(H[i], pos)      # direct, no warm start
        if x is not None:
            P[i], err[i] = x, e
    ok = err < 25
    P[~ok] = np.nan
    # smooth within runs of consecutive good frames
    step = np.min(np.diff(frames))
    brk = np.r_[True, (np.diff(frames) != step) | ~ok[1:] | ~ok[:-1]]
    run = np.cumsum(brk)
    S = P.copy()
    for r in np.unique(run[ok]):
        m = (run == r) & ok
        if m.sum() >= 3:
            S[m] = uniform_filter1d(median_filter(P[m], size=(min(SMOOTH, m.sum()), 1), mode="nearest"),
                                    size=min(SMOOTH, m.sum()), axis=0, mode="nearest")
    Hout = np.full((n, 3, 3), np.nan)
    for i in np.where(ok)[0]:
        Hout[i] = np.linalg.inv(camera.rink_to_image(pos, *S[i, :3], np.exp(S[i, 3])))
    np.savez(out, frames=frames, H=Hout, params=S, ok=ok, fit_err=err)
    print(f"{n} frames: camera fit on {ok.mean():.0%}; snap error px median {np.median(err[ok]):.1f}, "
          f"p90 {np.percentile(err[ok], 90):.1f}")


if __name__ == "__main__":
    main(*sys.argv[1:])
