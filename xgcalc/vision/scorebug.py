#!/usr/bin/env python3
"""Read the period and game clock off an OUA broadcast scorebug.

    .venv/bin/python scorebug.py VIDEO out/<id>/scorebug.csv [--every 15] [--box x0,y0,x1,y1]

Step 1 (this venv, OpenCV): decode the video, cut the "PER: n | m:ss" corner
of the scorebug every EVERY frames and save it as a PNG whenever it differs
from the last one saved (a stopped clock gives one image, not hundreds).
Step 2 (macOS system python, which has Apple's Vision text recogniser via
pyobjc): read each PNG. Step 3: parse "PER: 2 13:21" / "52.2" into period and
seconds left, keep only readings that fit, and write one row per sampled
frame: frame, sec (video), period, left (seconds left in the period, NaN where
there is no scorebug: replays, intermissions, ads).
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
import time

import cv2
import numpy as np
import pandas as pd

BOX = (1225, 22, 1462, 88)       # PER box + clock box at 1920x1080
DIFF = 6.0                       # mean grey change that counts as a new image

OCR = r'''
import sys, json, Quartz, Vision
from Foundation import NSURL
out = {}
for p in sys.argv[1:]:
    src = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(p), None)
    img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(0)
    req.setUsesLanguageCorrection_(False)
    Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(img, None).performRequests_error_([req], None)
    out[p] = " ".join(o.topCandidates_(1)[0].string() for o in (req.results() or []))
print(json.dumps(out))
'''


def crops(video, folder, every, box):
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS)
    x0, y0, x1, y1 = box
    rows, last, i, t0 = [], None, 0, time.time()
    while True:
        if not cap.grab():
            break
        if i % every == 0:
            _, im = cap.retrieve()
            c = cv2.cvtColor(im[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
            if last is None or np.abs(c.astype(np.float32) - last).mean() > DIFF:
                last = c.astype(np.float32)
                path = os.path.join(folder, f"{i:07d}.png")
                cv2.imwrite(path, cv2.resize(c, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
            rows.append((i, round(i / fps, 3), path))
        i += 1
        if i % (fps * 600) < 1:
            print(f"{i / fps / 60:5.1f} min  {i / (time.time() - t0):.0f} frames/s", flush=True)
    return pd.DataFrame(rows, columns=["frame", "sec", "png"])


def parse(s):
    """'PER: 2 13:21' -> (2, 801.0); '52.2' clock -> seconds."""
    s = s.replace("O", "0").replace("o", "0").replace(" :", ":").replace(": ", ":")
    m = re.search(r"PER\W*([1-5])\D*?(\d{1,2}):(\d{2})(?!\d)", s) or re.search(r"PER\W*([1-5])\D*?()(\d{1,2}\.\d)", s)
    if not m:
        return np.nan, np.nan
    per = int(m.group(1))
    left = float(m.group(3)) if m.group(2) == "" else int(m.group(2)) * 60 + int(m.group(3))
    if left > 20 * 60:
        return np.nan, np.nan
    return per, left


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("out")
    ap.add_argument("--every", type=int, default=15)
    ap.add_argument("--box", default=",".join(map(str, BOX)))
    a = ap.parse_args()
    box = tuple(int(v) for v in a.box.split(","))
    with tempfile.TemporaryDirectory() as folder:
        d = crops(a.video, folder, a.every, box)
        pngs = sorted(set(d.png))
        print(f"{len(d)} samples, {len(pngs)} distinct scorebug images", flush=True)
        text = {}
        for k in range(0, len(pngs), 400):
            r = subprocess.run(["/usr/bin/python3", "-c", OCR, *pngs[k:k + 400]], capture_output=True, text=True)
            if r.returncode:
                sys.exit(r.stderr)
            import json
            text.update(json.loads(r.stdout))
    d["text"] = d.png.map(text)
    d[["period", "left"]] = [parse(t) for t in d.text]
    # a reading must agree with its neighbours: the clock only runs down, by about real time
    ok = d.left.notna()
    for _ in range(2):
        g = d[ok]
        rate = -(g.left.diff()) / g.sec.diff()
        bad = (g.period.diff().abs() > 0) & False
        jump = (rate < -0.05) | (rate > 1.2)
        jump2 = (-(g.left.diff(-1)) / g.sec.diff(-1) < -0.05) | (-(g.left.diff(-1)) / g.sec.diff(-1) > 1.2)
        same_per = (g.period == g.period.shift()) & (g.period == g.period.shift(-1))
        ok.loc[g.index[(jump & jump2 & same_per) | bad]] = False
    d.loc[~ok, ["period", "left"]] = np.nan
    d[["frame", "sec", "period", "left", "text"]].to_csv(a.out, index=False)
    for p, g in d.dropna(subset=["left"]).groupby("period"):
        print(f"P{p:.0f}: {len(g)} readings, video {g.sec.min() / 60:.1f}-{g.sec.max() / 60:.1f} min, "
              f"clock {g.left.max():.0f}s down to {g.left.min():.1f}s")
    print(f"no scorebug: {d.left.isna().mean():.0%} of samples")


if __name__ == "__main__":
    main()
