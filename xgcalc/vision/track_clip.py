#!/usr/bin/env python3
"""Detect and track people in a stretch of video and draw them on a copy.

    .venv/bin/python track_clip.py VIDEO START_S LENGTH_S out/clip.mp4

Uses a pretrained general-purpose detector (no hockey training) with
ByteTrack. Each box is coloured by jersey: dark, light, or striped (officials),
guessed from the torso pixels. Prints how many skaters it holds per frame and
how long tracks survive, which is what tells us whether a hockey-specific
model is needed.
"""
import sys
from collections import Counter, defaultdict

import cv2
import numpy as np
from ultralytics import YOLO

COLOURS = {"dark": (160, 60, 20), "light": (0, 200, 255), "ref": (0, 0, 255), "off": (128, 128, 128)}


def jersey(frame, box, ice_y):
    x1, y1, x2, y2 = box
    if y2 < ice_y:                       # feet above the ice: crowd or bench
        return "off"
    h, w = y2 - y1, x2 - x1
    torso = frame[int(y1 + 0.2 * h):int(y1 + 0.5 * h), int(x1 + 0.25 * w):int(x2 - 0.25 * w)]
    if torso.size == 0:
        return "off"
    g = cv2.cvtColor(torso, cv2.COLOR_BGR2GRAY)
    dark, light = (g < 90).mean(), (g > 170).mean()
    if dark > 0.25 and light > 0.25:
        return "ref"
    return "dark" if dark > light else "light"


def ice_top(frame):
    """Row where the ice starts: first row that is mostly ice-coloured."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    ice = ((hsv[..., 1] < 45) & (hsv[..., 2] > 165)).mean(axis=1)
    rows = np.where(ice > 0.5)[0]
    return int(rows[0]) if len(rows) else frame.shape[0]


def main(video, start, length, out):
    model = YOLO("yolo11m.pt")
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS)
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    w, h = int(cap.get(3)), int(cap.get(4))
    vw = cv2.VideoWriter(out, cv2.VideoWriter_fourcc(*"avc1"), fps, (w, h))
    per_frame, life, votes = [], Counter(), defaultdict(Counter)
    for _ in range(int(length * fps)):
        ok, frame = cap.read()
        if not ok:
            break
        r = model.track(frame, persist=True, classes=[0], conf=0.25, imgsz=1280,
                        tracker="bytetrack.yaml", device="mps", verbose=False)[0]
        top = ice_top(frame)
        n = 0
        if r.boxes.id is not None:
            for box, tid in zip(r.boxes.xyxy.cpu().numpy(), r.boxes.id.int().tolist()):
                kind = jersey(frame, box, top)
                if kind == "off":
                    continue
                votes[tid][kind] += 1
                kind = votes[tid].most_common(1)[0][0]
                life[tid] += 1
                n += kind != "ref"
                x1, y1, x2, y2 = map(int, box)
                cv2.rectangle(frame, (x1, y1), (x2, y2), COLOURS[kind], 2)
                cv2.putText(frame, str(tid), (x1, y1 - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.5, COLOURS[kind], 2)
        per_frame.append(n)
        vw.write(frame)
    vw.release()
    a = np.array(per_frame)
    lives = np.array(sorted(life.values())) / fps
    print(f"frames {len(a)}  skaters/frame mean {a.mean():.1f} median {np.median(a):.0f} "
          f"p10 {np.percentile(a, 10):.0f} p90 {np.percentile(a, 90):.0f}")
    print(f"tracks {len(lives)}  median life {np.median(lives):.1f}s  >10s: {(lives > 10).sum()}  longest {lives.max():.1f}s")
    print("teams:", Counter(v.most_common(1)[0][0] for v in votes.values()))


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), sys.argv[4])
