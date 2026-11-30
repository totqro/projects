#!/usr/bin/env python3
"""Work out, for every processed frame, where the picture sits on the rink.

    .venv/bin/python rink_map.py VIDEO out/period1_det.csv arenas/ARENA.json out/period1_H.npz [--start S --length S]

The camera stands in one place and only turns and zooms, so any two frames
are related by one 3x3 transform. Each frame is tied to the rink two ways:
  direct  matched against a hand-marked wide frame (an "anchor") whose rink
          position is known
  chain   carried from the nearest directly matched frame through the
          frame-to-frame motion
Matching uses painted logos, lines and board ads; boxes around people are
masked out. Every direct fix is checked against the calibrated camera
(camera_solve.py): if no real pan / tilt / zoom reproduces it within
FIX_MAX_PX it is thrown away, and only very clean fixes (KEY_MAX_PX) may become
references, so one bad match cannot seed a run of wrong maps. A frame that
matches a reference strongly and looks at a part of
the rink no reference covers yet becomes a reference itself, so coverage
grows from the three hand-marked frames as the video plays. Output: frames, H (image -> rink feet), src (2 direct, 1 chain,
0 none), inl (matches behind a direct fix), hops (chain length).
"""
import argparse
import json
import os

import cv2
import numpy as np
import pandas as pd

import camera
import camera_solve

DIRECT_EVERY, MIN_DIRECT, MIN_F2F, MAX_HOPS = 3, 40, 12, 150
KEY_MIN, KEY_FAR_FT, KEY_MAX, KEY_TRY = 100, 12.0, 400, 4
FIX_MAX_PX, KEY_MAX_PX = 22.0, 15.0     # a fix must be a real pan/tilt/zoom of the calibrated camera      # growing set of reference frames
CENTRE = np.float64([[[camera.W / 2, camera.H / 2]]])
RATIO = 0.75


SCALE = 0.5        # features are found on a half-size picture, positions scaled back


def features(sift, frame, boxes):
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    m = np.full(g.shape, 255, np.uint8)
    for x1, y1, x2, y2 in boxes:
        m[max(0, y1 - 5):y2 + 5, max(0, x1 - 5):x2 + 5] = 0
    g = cv2.resize(g, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)
    m = cv2.resize(m, (g.shape[1], g.shape[0]), interpolation=cv2.INTER_NEAREST)
    k, d = sift.detectAndCompute(g, m)
    for p in k:
        p.pt = (p.pt[0] / SCALE, p.pt[1] / SCALE)
    return k, d


def homography(bf, a, b):
    """Transform taking points in a to points in b, and its inlier count."""
    (ka, da), (kb, db) = a, b
    if da is None or db is None or len(da) < 8 or len(db) < 8:
        return None, 0
    good = [p[0] for p in bf.knnMatch(da, db, k=2) if len(p) == 2 and p[0].distance < RATIO * p[1].distance]
    if len(good) < 8:
        return None, 0
    src = np.float32([ka[m.queryIdx].pt for m in good])
    dst = np.float32([kb[m.trainIdx].pt for m in good])
    H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 3.0)
    return (H, int(mask.sum())) if H is not None else (None, 0)


def view(to_rink):
    """Rink point the middle of the picture looks at."""
    return cv2.perspectiveTransform(CENTRE, to_rink).ravel()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("det")
    ap.add_argument("arena")
    ap.add_argument("out")
    ap.add_argument("--start", type=float, default=0)
    ap.add_argument("--length", type=float)
    ap.add_argument("--stride", type=int, default=3, help="use every Nth detection frame")
    a = ap.parse_args()

    d = pd.read_csv(a.det)
    allboxes = {f: g[["x1", "y1", "x2", "y2"]].values for f, g in d.groupby("frame")}
    if a.length:
        d = d[(d.sec >= a.start) & (d.sec < a.start + a.length)]
    frames = np.sort(d.frame.unique())
    base = int(np.min(np.diff(frames)))
    frames = frames[(frames - frames[0]) % (base * a.stride) == 0]
    step = base * a.stride

    sift, bf = cv2.SIFT_create(1200), cv2.BFMatcher()
    arena = json.load(open(a.arena))
    pos = np.array(arena["camera"]["pos"], float)
    # the marked frames are frame numbers in the video they were marked on, which
    # need not be the video being mapped (e.g. period 1's frames used for period 2)
    acap = cv2.VideoCapture(os.path.expanduser(arena.get("anchor_video", a.video)))
    anchors = []
    for an in arena["anchors"]:
        acap.set(cv2.CAP_PROP_POS_FRAMES, an["frame"])
        ok, im = acap.read()
        if "camera" in an:          # the calibrated camera's map of this frame
            p = an["camera"]
            to_rink = np.linalg.inv(camera.rink_to_image(pos, p[0], p[1], p[2], np.exp(p[3])))
        else:
            to_rink, _ = cv2.findHomography(np.float32(an["img"]), np.float32(an["rink"]), 0)
        anchors.append((features(sift, im, []), to_rink, view(to_rink)))
    cap = cv2.VideoCapture(a.video)

    n = len(frames)
    H = np.full((n, 3, 3), np.nan)
    src, inl, hops = np.zeros(n, np.int8), np.zeros(n, np.int32), np.zeros(n, np.int32)
    step_H = [None] * n            # step_H[i]: frame i-1 -> frame i, same segment only
    prev, vpos, guess, drift = None, -10, None, []
    for i, f in enumerate(frames):
        if f - vpos > 60 or f < vpos:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(f))
            vpos = f - 1
        while vpos < f - 1:
            cap.grab()
            vpos += 1
        ok, im = cap.read()
        vpos += 1
        if not ok:
            break
        cur = features(sift, im, allboxes.get(f, []))
        linked = False
        if prev is not None and f - frames[i - 1] == step:
            h, k = homography(bf, prev, cur)
            if h is not None and k >= MIN_F2F:
                step_H[i], linked = h, True
        guess = guess @ np.linalg.inv(step_H[i]) if linked and guess is not None else None
        if i % DIRECT_EVERY == 0 or not linked:
            # try the references that look nearest to where this frame should be
            if guess is not None:
                at = view(guess)
                cands = sorted(anchors, key=lambda k: np.hypot(*(k[2] - at)))[:KEY_TRY]
            else:
                cands = anchors[:3] + anchors[3::max(1, (len(anchors) - 3) // 6 or 1)][:6]
            best = (None, 0, None)
            for feats, to_rink, _ in cands:
                h, k = homography(bf, cur, feats)
                if k > best[1]:
                    best = (h, k, to_rink)
            fix_err = np.inf
            if best[1] >= MIN_DIRECT:
                fix_err = camera_solve.solve(best[2] @ best[0], pos)[1]
            if best[1] >= MIN_DIRECT and fix_err <= FIX_MAX_PX:
                fix = best[2] @ best[0]
                if guess is not None:
                    drift.append(float(np.hypot(*(view(fix) - view(guess)))))
                H[i], src[i], inl[i], guess = fix, 2, best[1], fix
                at = view(fix)
                if (best[1] >= KEY_MIN and fix_err <= KEY_MAX_PX and len(anchors) < KEY_MAX and abs(at[0]) < 110 and abs(at[1]) < 60
                        and min(np.hypot(*(k[2] - at)) for k in anchors) > KEY_FAR_FT):
                    anchors.append((cur, fix, at))
        prev = cur
        if i % 300 == 0:
            print(f"{f / 30 / 60:5.1f} min  direct so far {(src[:i + 1] == 2).mean():.0%}  references {len(anchors)}", flush=True)

    # carry direct fixes along the frame-to-frame chain, forward then backward
    fwd, fh = H.copy(), np.where(src == 2, 0, 10**9)
    for i in range(1, n):
        if src[i] != 2 and step_H[i] is not None and fh[i - 1] < MAX_HOPS:
            fwd[i], fh[i] = fwd[i - 1] @ np.linalg.inv(step_H[i]), fh[i - 1] + 1
    bwd, bh = H.copy(), np.where(src == 2, 0, 10**9)
    for i in range(n - 2, -1, -1):
        if src[i] != 2 and step_H[i + 1] is not None and bh[i + 1] < MAX_HOPS:
            bwd[i], bh[i] = bwd[i + 1] @ step_H[i + 1], bh[i + 1] + 1
    for i in range(n):
        if src[i] == 2:
            continue
        if min(fh[i], bh[i]) < 10**9:
            H[i], hops[i], src[i] = (fwd[i], fh[i], 1) if fh[i] <= bh[i] else (bwd[i], bh[i], 1)
    np.savez(a.out, frames=frames, H=H, src=src, inl=inl, hops=hops)
    print(f"{n} frames: direct {(src == 2).mean():.0%}, chain {(src == 1).mean():.0%}, none {(src == 0).mean():.0%}; "
          f"references {len(anchors)}; disagreement between chain and next direct fix: median "
          f"{np.median(drift) if drift else 0:.1f} ft, p90 {np.percentile(drift, 90) if drift else 0:.1f} ft; "
          f"chain hops median {np.median(hops[src == 1]) if (src == 1).any() else 0:.0f}", flush=True)


if __name__ == "__main__":
    main()
