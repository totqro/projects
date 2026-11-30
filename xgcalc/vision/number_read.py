#!/usr/bin/env python3
"""Read jersey numbers (and names) off players' backs, one answer per track.

    .venv/bin/python number_read.py VIDEO out/<id>/periodN_players.csv out/<id>/periodN_pose.npz \
        BACKUP.json out/<id>/pN_changes.csv out/<id>/numbers_read_pN.csv [--views 6] [--limit TRACKS]

1. Back views from the pose keypoints: shoulders and hips clear, face not
   (nose confidence low), torso at least MIN_TORSO px. Per track piece up to VIEWS of
   the biggest, at least GAP s apart.
2. Each view is cut from a little above the shoulders (the name bar) to the
   hips, enlarged and read with Apple's Vision text recogniser (macOS system
   python, as in scorebug.py).
3. Per track: votes for each 1-2 digit number, weighted by the recogniser's
   confidence; a name that matches the roster adds NAME_W to its number. UofT
   tracks only take roster numbers.
4. Check without hand labels: for UofT, the shift log (tracker changes) says
   who was on the ice at the track's time; the share of read numbers that were
   on is the accuracy estimate. The shift log is also written next to each
   UofT read (on_ice) for later use as a tie-break.

Each tracker id is first split into pieces wherever it vanishes for more than
SPLIT s, and views are picked per piece: ByteTrack sometimes revives an id on a
different player, and one answer per id would mix them.

Output, one row per track piece that has back views: tid, piece, team, sec0, sec1, views,
number, name, score, second (runner-up score), on_ice (1/0/blank), reads
(every raw reading, for checking).
"""
import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict

import cv2
import numpy as np
import pandas as pd

MIN_TORSO, VIEWS, GAP = 45, 6, 0.3
SPLIT = 0.5                  # s missing that splits a tracker id into pieces (ids get revived on other players)
NAME_W = 1.5                 # a roster name read counts for more than a lone number (names misread less)
SHIFT_SLACK = 8.0            # s: taps trail the change, so look a little either side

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
    req.setMinimumTextHeight_(0.05)
    Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(img, None).performRequests_error_([req], None)
    out[p] = [(c.string(), float(c.confidence())) for o in (req.results() or []) for c in o.topCandidates_(3)[:1]]
print(json.dumps(out))
'''


def views_for(reads_path, z, players):
    """The back views a reads file was made from: its _views.csv when saved, else re-picked
    with the default settings (reads files from before 2026-11-29)."""
    import os
    side = reads_path[:-4] + "_views.csv"
    if os.path.exists(side):
        return pd.read_csv(side)
    return pick_views(z, players, VIEWS)


def pick_views(z, players, views, gap=GAP, min_torso=MIN_TORSO):
    kp, kc = z["kp"], z["kc"]
    back = (kc[:, 0] < 0.3) & (kc[:, [5, 6, 11, 12]].min(axis=1) > 0.5)
    sh, hip = (kp[:, 5] + kp[:, 6]) / 2, (kp[:, 11] + kp[:, 12]) / 2
    torso = np.linalg.norm(sh - hip, axis=1)
    d = pd.DataFrame({"frame": z["frame"], "tid": z["tid"], "torso": torso, "i": np.arange(len(torso))})
    d = d[back & (torso >= min_torso)]
    pl = players.sort_values(["tid", "frame"])
    pl = pl.assign(piece=(pl.sec.diff() > SPLIT).groupby(pl.tid).cumsum())
    d = d.merge(pl[["frame", "tid", "sec", "team", "piece"]], on=["frame", "tid"])
    d = d[d.team.isin(["us", "them"])].sort_values("torso", ascending=False)
    keep = []
    for _, g in d.groupby(["tid", "piece"], sort=False):
        got = []
        for r in g.itertuples():
            if all(abs(r.sec - s) >= gap for s in got):
                got.append(r.sec)
                keep.append(r.Index)
                if len(got) == views:
                    break
    return d.loc[keep]


def cut(im, k, torso):
    xs, ys = k[[5, 6, 11, 12], 0], k[[5, 6, 11, 12], 1]
    w = max(xs.max() - xs.min(), 0.6 * torso)
    x0, x1 = int(xs.mean() - 0.8 * w), int(xs.mean() + 0.8 * w)
    y0, y1 = int(ys.min() - 0.3 * torso), int(ys.max() + 0.05 * torso)
    H, W = im.shape[:2]
    c = im[max(0, y0):min(H, y1), max(0, x0):min(W, x1)]
    if c.size == 0:
        return None
    s = max(1.0, 220 / c.shape[0])
    return cv2.resize(c, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)


def crops(video, views, folder):
    cap = cv2.VideoCapture(video)
    kp = views.attrs["kp"]
    paths, by = {}, defaultdict(list)
    for r in views.itertuples():
        by[int(r.frame)].append(r)
    pos = -1
    for f in sorted(by):
        if f - pos > 90 or f <= pos:
            cap.set(cv2.CAP_PROP_POS_FRAMES, f)
            pos = f - 1
        while pos < f - 1:
            cap.grab()
            pos += 1
        ok, im = cap.read()
        pos += 1
        if not ok:
            break
        for r in by[f]:
            c = cut(im, kp[r.i], r.torso)
            if c is not None:
                p = os.path.join(folder, f"{r.tid}_{f}.png")
                cv2.imwrite(p, c)
                paths[r.Index] = p
    return paths


def ocr(paths):
    out, ps = {}, list(paths)
    for k in range(0, len(ps), 300):
        r = subprocess.run(["/usr/bin/python3", "-c", OCR, *ps[k:k + 300]], capture_output=True, text=True)
        if r.returncode:
            sys.exit(r.stderr)
        out.update(json.loads(r.stdout))
    return out


def on_ice_at(changes, t):
    """UofT numbers on the ice at video second t (anything on within SHIFT_SLACK of t counts)."""
    on, seen = set(), set()
    for r in changes.itertuples():
        if r.video_s > t + SHIFT_SLACK:
            break
        off = set(str(r.off).split()) if isinstance(r.off, str) else set()
        new = set(str(r.on).split()) if isinstance(r.on, str) else set()
        if r.video_s > t - SHIFT_SLACK:
            seen |= off | new         # a change right around t: both sides plausible
        on = (on - off) | new
    return on | seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("players")
    ap.add_argument("pose")
    ap.add_argument("backup")
    ap.add_argument("changes")
    ap.add_argument("out")
    ap.add_argument("--views", type=int, default=VIEWS)
    ap.add_argument("--gap", type=float, default=GAP, help="s between views of one piece")
    ap.add_argument("--min-torso", type=float, default=MIN_TORSO, help="px, shoulders to hips")
    ap.add_argument("--limit", type=int, help="only the first N tracks (a quick test)")
    a = ap.parse_args()

    roster = {r["num"]: r["name"] for r in json.load(open(a.backup))["setup"]["roster"]}
    names = {re.sub(r"[^A-Z]", "", n.upper()): num for num, n in roster.items()}
    z = np.load(a.pose)
    v = pick_views(z, pd.read_csv(a.players), a.views, a.gap, a.min_torso)
    if a.limit:
        v = v[v.tid.isin(v.tid.drop_duplicates().head(a.limit))]
    v[["tid", "piece", "frame", "sec", "team"]].to_csv(a.out[:-4] + "_views.csv", index=False)
    v.attrs["kp"] = z["kp"]
    print(f"{len(v)} back views from {v.groupby(['tid', 'piece']).ngroups} track pieces", flush=True)
    with tempfile.TemporaryDirectory() as folder:
        paths = crops(a.video, v, folder)
        text = ocr(paths.values())
    changes = pd.read_csv(a.changes).sort_values("video_s")

    rows = []
    for (tid, piece), g in v.groupby(["tid", "piece"]):
        team = g.team.iloc[0]
        votes, name_hit, reads = defaultdict(float), None, []
        for r in g.itertuples():
            for s, conf in text.get(paths.get(r.Index), []):
                reads.append(s)
                # an O only counts as a zero next to a digit ("3O" -> 30): alone it is a logo or a letter
                fixed = re.sub(r"(?<=\d)O|O(?=\d)", "0", s)
                for num in re.findall(r"(?<!\d)\d{1,2}(?!\d)", fixed):
                    num = str(int(num))
                    if num == "0":
                        continue
                    if team == "us" and num not in roster:
                        continue
                    votes[num] += conf
                letters = re.sub(r"[^A-Z]", "", s.upper())
                if team == "us" and len(letters) >= 4:
                    m = difflib.get_close_matches(letters, names, n=1, cutoff=0.75)
                    if m:
                        votes[names[m[0]]] += NAME_W
                        name_hit = roster[names[m[0]]]
        best = sorted(votes.items(), key=lambda kv: -kv[1])
        num, score = best[0] if best else ("", 0.0)
        second = best[1][1] if len(best) > 1 else 0.0
        mid = g.sec.median()
        on = "" if team != "us" or not num else int(num in on_ice_at(changes, mid))
        rows.append((tid, piece, team, round(g.sec.min(), 1), round(g.sec.max(), 1), len(g), num,
                     roster.get(num, "") if team == "us" else "", round(score, 2), round(second, 2), on,
                     " | ".join(reads)))
    d = pd.DataFrame(rows, columns=["tid", "piece", "team", "sec0", "sec1", "views", "number", "name", "score", "second",
                                    "on_ice", "reads"])
    d.to_csv(a.out, index=False)
    for team, g in d.groupby("team"):
        read = g[g.number != ""]
        line = f"{team}: {len(read)}/{len(g)} tracks read"
        if team == "us" and len(read):
            line += f", {read.on_ice.astype(int).mean():.0%} of them on the ice per the shift log"
            line += f" (confident reads: {read[read.score >= 1.5].on_ice.astype(int).mean():.0%} of {(read.score >= 1.5).sum()})"
        print(line)


if __name__ == "__main__":
    main()
