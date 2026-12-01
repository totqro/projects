#!/usr/bin/env python3
"""Rink map for a broadcast's main camera, frame by frame, from the paint and the boards.

    FRAME_W=1920 FRAME_H=1080 .venv/bin/python broadcast_track.py VIDEO out/<id>/periodN_det.csv \
        arenas/varsity_oua.json out/<id>/periodN_cam.npz [--start S --length S --every 6]

rink_map.py matches each frame against reference frames by their features. On
the OUA broadcast that fails: both end boards say VARSITY BLUES, so one end is
taken for the other, and the close-ups of other cameras get maps too.

Here the camera position is the arena's (broadcast_fit.py), and each frame's
pan / tilt / roll / zoom is fitted to what is painted on the ice and where
the boards are (broadcast_fit.evidence: blue lines, red centre line, neutral
dots, the top edge of the white boards), starting from the previous frame.
After a frame without a fit (a cut, a close-up) a coarse search over pan and
zoom starts it again, preferring pans near the last good one, since from
centre ice the two ends look almost the same.

A frame is kept (ok) when enough of the model is in view and lies on its
paint: at least MIN_VIS points visible and their median distance MAX_MED px.
Output as rink_fit.py's: frames, H (image -> rink feet), params (pan, tilt,
roll, log f), ok, fit_err (median px).
"""
import argparse
import itertools
import json
import os
import time

import cv2
import numpy as np
import pandas as pd
from scipy.optimize import least_squares

import broadcast_fit as bf
import camera

MIN_VIS, MAX_MED = 60, 3.0
OUT_PEN = 2.0
PAN_PRIOR = 3.0          # px-equivalent cost per 0.1 rad away from the last good pan, on a fresh start
GRID = (np.arange(-1.5, 1.501, 0.05), np.arange(0.15, 0.56, 0.05), np.log(np.linspace(900, 3200, 12)))


def capped(c):
    class _C:
        def __enter__(self):
            self.old, bf.CAP = bf.CAP, c
        def __exit__(self, *x):
            bf.CAP = self.old
    return _C()


def quality(E, pos, p):
    vals = []
    for pts, dt in ((bf.BLUE, E[0]), (bf.RED, E[1]), (bf.BOARDS, E[2])):
        v, ok = bf.sample(dt, bf.project(pts, pos, *p[:3], np.exp(p[3])))
        vals.append(v[ok])
    v = np.concatenate(vals)
    return (float(np.median(v)) if len(v) else bf.CAP), len(v)


def refine(E, pos, p, caps=(12.0,)):
    for c in caps:              # wide first, so a camera that moved since the last fit is still caught
        with capped(c):
            p = least_squares(lambda q: bf.frame_res(E, pos, q), p, diff_step=1e-4, loss="soft_l1",
                              f_scale=min(3.0, c / 4), max_nfev=40).x
    return p


def coarse(E, pos, last_pan):
    with capped(60.0):
        return _coarse(E, pos, last_pan)


def inlier_score(E, pos, p, thr):
    """-(model points on paint within thr px) + 0.5 x (visible ones that are not): looking away
    scores 0, a zoomed-out view where nothing lines up scores badly."""
    f, sc = np.exp(p[3]), 0.0
    for pts, dt, w in ((bf.BLUE, E[0], 1.0), (bf.RED, E[1], 0.7), (bf.BOARDS, E[2], 1.0)):
        v, ok = bf.sample(dt, bf.project(pts, pos, *p[:3], f))
        v = v[ok]
        sc += w * (-(v < thr).sum() + OUT_PEN * (v >= thr).sum())
    return sc


def _coarse(E, pos, last_pan, thr=35.0):
    best = (np.inf, None)
    for pan, tilt, lf in itertools.product(*GRID):
        q = np.array([pan, tilt, 0.0, lf])
        c = inlier_score(E, pos, q, thr)
        if last_pan is not None:
            c += PAN_PRIOR * abs(pan - last_pan) / 0.1
        if c < best[0]:
            best = (c, q)
    return best[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("det")
    ap.add_argument("arena")
    ap.add_argument("out")
    ap.add_argument("--start", type=float, default=0)
    ap.add_argument("--length", type=float)
    ap.add_argument("--every", type=int, default=6, help="frames between fits (6 = 5 a second)")
    a = ap.parse_args()
    arena = json.load(open(a.arena))
    pos = np.array(arena["camera"]["pos"], float)
    bf.K1[0] = arena["camera"].get("k1", 0.0)
    d = pd.read_csv(a.det)
    boxes = {f: g[["x1", "y1", "x2", "y2"]].astype(int).values for f, g in d.groupby("frame")}
    dframes = np.array(sorted(boxes))
    cap = cv2.VideoCapture(a.video)
    fps = cap.get(cv2.CAP_PROP_FPS)
    n_all = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    f0 = int(a.start * fps)
    f1 = min(n_all, int((a.start + a.length) * fps)) if a.length else n_all
    frames = np.arange(f0, f1, a.every)
    P = np.full((len(frames), 4), np.nan)
    ok = np.zeros(len(frames), bool)
    err = np.full(len(frames), np.nan)
    prev, last_pan, t = None, None, time.time()
    cap.set(cv2.CAP_PROP_POS_FRAMES, f0)
    pos_v = f0 - 1
    for i, f in enumerate(frames):
        while pos_v < f - 1:
            cap.grab()
            pos_v += 1
        good, im = cap.read()
        pos_v += 1
        if not good:
            break
        j = np.searchsorted(dframes, f)
        near = dframes[min(j, len(dframes) - 1)] if len(dframes) else None
        E = bf.evidence(im, boxes.get(near, []) if near is not None and abs(near - f) <= a.every else [])[0]
        cand = []
        if prev is not None:
            cand.append(refine(E, pos, prev, (40.0, 15.0, 6.0)))
        if not cand or quality(E, pos, cand[0])[0] > MAX_MED:
            cand.append(refine(E, pos, coarse(E, pos, last_pan), (60.0, 25.0, 10.0, 5.0)))
        with capped(12.0):
            scored = [(quality(E, pos, q), q) for q in cand]
        (med, vis), q = min(scored, key=lambda s: s[0][0] if s[0][1] >= MIN_VIS else bf.CAP + 1)
        P[i], err[i] = q, med
        ok[i] = vis >= MIN_VIS and med <= MAX_MED
        prev = q if ok[i] else None
        if ok[i]:
            last_pan = q[0]
        if i % 250 == 0:
            print(f"{f / fps:7.1f}s  {i}/{len(frames)}  ok so far {ok[:i + 1].mean():.0%}  {time.time() - t:.0f}s", flush=True)
    H = np.full((len(frames), 3, 3), np.nan)
    for i in np.where(ok)[0]:
        H[i] = np.linalg.inv(camera.rink_to_image(pos, *P[i, :3], np.exp(P[i, 3])))
    np.savez(a.out, frames=frames, H=H, params=P, ok=ok, fit_err=err)
    print(f"{len(frames)} frames: mapped {ok.mean():.0%}; fit px median {np.nanmedian(err[ok]) if ok.any() else np.nan:.1f}; "
          f"{time.time() - t:.0f}s", flush=True)


if __name__ == "__main__":
    main()
