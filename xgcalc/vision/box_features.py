#!/usr/bin/env python3
"""Second, fast pass over the video: describe each saved box.

    .venv/bin/python box_features.py VIDEO out/period1_det.csv out/period1_feat.csv [--start S --length S]

No detection here, only pixel counts per box:
  feet_ice   share of ice-coloured pixels just under the box. High for a
             skater, low for the crowd in front of the camera and the benches.
  white, dark, yellow   share of the torso patch in each colour, which is
             what separates UofT (navy), Lakehead (white) and the officials
             (black and white stripes).
  sat        median saturation of the lit torso pixels: jerseys keep their colour
             in shadow (navy, royal blue), the refs' black-and-white stripes do not
  colour     share of strongly coloured pixels (any hue), for bright jerseys
             like TMU's royal blue that are neither dark nor white.
"""
import argparse
import csv

import cv2
import numpy as np
import pandas as pd
import os

# ice = low colour and brighter than this (0-255). Lakehead's ice clears 165; Varsity's
# stream is greyer and needs ~130. run_game.py sets it from the game's "ice_v".
ICE_V = int(os.environ.get("ICE_V", "165"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("det")
    ap.add_argument("out")
    ap.add_argument("--start", type=float, default=0)
    ap.add_argument("--length", type=float)
    a = ap.parse_args()

    d = pd.read_csv(a.det, on_bad_lines="skip")
    if a.length:
        d = d[(d.sec >= a.start) & (d.sec < a.start + a.length)]
    cap = cv2.VideoCapture(a.video)
    H, W = int(cap.get(4)), int(cap.get(3))
    pos = -1
    with open(a.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow("frame tid feet_ice white dark yellow colour sat".split())
        for frame_no, g in d.groupby("frame", sort=True):
            if pos < 0 or frame_no - pos > 60:
                cap.set(cv2.CAP_PROP_POS_FRAMES, frame_no)
                pos = frame_no - 1
            while pos < frame_no - 1:
                cap.grab()
                pos += 1
            ok, frame = cap.read()
            pos += 1
            if not ok:
                break
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            hh, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
            ice = (s < 45) & (v > ICE_V)
            for r in g.itertuples():
                bw, bh = r.x2 - r.x1, r.y2 - r.y1
                fx1, fx2 = max(0, int(r.x1 - 0.2 * bw)), min(W, int(r.x2 + 0.2 * bw))
                fy1, fy2 = min(H - 1, r.y2), min(H, int(r.y2 + max(6, 0.15 * bh)))
                under = ice[fy1:fy2, fx1:fx2]
                ty1, ty2 = int(r.y1 + 0.22 * bh), int(r.y1 + 0.50 * bh)
                tx1, tx2 = int(r.x1 + 0.30 * bw), int(r.x2 - 0.30 * bw)
                ts, tv, th = s[ty1:ty2, tx1:tx2], v[ty1:ty2, tx1:tx2], hh[ty1:ty2, tx1:tx2]
                if ts.size == 0:
                    continue
                w.writerow([r.frame, r.tid,
                            round(float(under.mean()), 2) if under.size else 0,
                            round(float(((ts < 60) & (tv > 140)).mean()), 2),
                            round(float((tv < 95).mean()), 2),
                            round(float(((th > 18) & (th < 36) & (ts > 90) & (tv > 120)).mean()), 2),
                            round(float(((ts > 90) & (tv > 60)).mean()), 2),
                            round(float(np.median(ts[tv > 40])), 1) if (tv > 40).any() else 0])


if __name__ == "__main__":
    main()
