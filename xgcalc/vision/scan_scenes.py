#!/usr/bin/env python3
"""Sample one frame per second and measure how much of it is ice.

    .venv/bin/python scan_scenes.py VIDEO out.csv

Wide shots of live play are mostly ice; the scoreboard, crowd and bench
shots are not. The CSV (second, ice share) is used to pick stretches of play.
"""
import csv
import sys

import cv2
import numpy as np
import os

# ice = low colour and brighter than this (0-255). Lakehead's ice clears 165; Varsity's
# stream is greyer and needs ~130. run_game.py sets it from the game's "ice_v".
ICE_V = int(os.environ.get("ICE_V", "165"))


def ice_share(frame):
    hsv = cv2.cvtColor(cv2.resize(frame, (320, 180)), cv2.COLOR_BGR2HSV)
    ice = (hsv[..., 1] < 45) & (hsv[..., 2] > ICE_V)
    return float(ice.mean())


def main(video, out):
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS)
    step = int(round(fps))
    rows, i = [], 0
    while True:
        if not cap.grab():
            break
        if i % step == 0:
            ok, frame = cap.retrieve()
            if ok:
                rows.append((i // step, round(ice_share(frame), 3)))
        i += 1
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["second", "ice"])
        w.writerows(rows)
    a = np.array([r[1] for r in rows])
    print(f"{len(rows)} s sampled, ice>0.45 in {(a > 0.45).mean():.0%} of them")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
