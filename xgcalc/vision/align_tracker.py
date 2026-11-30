#!/usr/bin/env python3
"""Line up a Rinkside tracker period with its video, faceoff by faceoff.

    .venv/bin/python align_tracker.py BACKUP.json PERIOD out/periodN_players.csv out/pN_align.csv [out/periodN_cam.npz]

The gap between the tracker's clock and the video is not fixed: it drifts by
10 s or more across a period (stream stalls, a late tap). Faceoffs are sharp
in both: the tracker's clock starts on the drop, and the camera, zoomed in
tight for the draw, pulls back a second or two later. Each tracker faceoff
after a stoppage of 8 s+ is paired with a zoom-out within MAX_LAG seconds,
keeping only pairs whose offset agrees with their neighbours. The output
lists (tracker_s, video_s) anchors; tracker_truth.py interpolates between them.

ZOOM_LAG: the camera pulls back about this long after the drop (read off the
period 2 and 3 openings of 2026-11-13, where the drop is at ~3.5 s).

Not every camera zooms in for the draw (Varsity's doesn't), so with the rink
map (cam.npz) there is a second signal: skater speed in feet per second.
Players stand still for the draw and burst away from it, so a faceoff is a
jump from under PRE_MAX to over POST_MIN ft/s. Where to look for it comes from
lining up the whole pattern of play and stoppages (speed against the
tracker's running clock) in 3-minute windows, which does not trust any one
tracker tap. The burst shows about STEP_LAG s after the drop (2026-11-13 P1,
against the zoom-outs). Both signals' matches go through the same agreement
check; where both match a faceoff the zoom-out wins. If fewer than MIN_ANCHORS
faceoffs match, the pattern lag itself is used every 60 s.
"""
import csv
import json
import sys

import cv2

import numpy as np
import pandas as pd

MAX_LAG, AGREE, ZOOM_LAG = 35, 4.0, 1.5
PRE_MAX, POST_MIN, STEP_LAG, PAT_LAG, MIN_ANCHORS = 6.5, 10.0, 1.7, 5.0, 4
WIN, WIN_STEP, WIN_MAXLAG, WIN_CORR = 180, 30, 60, 0.45
PP_RUN, PEN_S = 0.4, {"minor": 120, "double": 240, "major": 300}   # clock running during a penalty counts this much
TIGHT, WIDE = 130, 110          # median player box height (px) of a tight / wide view


def tracker_faceoffs(backup, period):
    g = json.load(open(backup))["game"]
    ev, inp = [], False
    for e in g["clock"]:
        if e["k"] == "set" and not e.get("sync"):
            inp = e["p"] == period
        if inp:
            ev.append(e)
    t0 = next(e["w"] for e in ev if e["k"] == "run")
    out, last_pause = [], -99.0
    for e in ev:
        t = (e["w"] - t0) / 1000
        if e["k"] == "pause":
            last_pause = t
        elif e["k"] == "run" and t - last_pause > 8:
            out.append(t)
    return np.array(out)


def zoom_outs(players):
    p = pd.read_csv(players)
    z = (p.y2 - p.y1).groupby(p.sec.astype(int)).median()
    z = z.reindex(range(int(p.sec.max()) + 1)).values
    ev = []
    for t in range(3, len(z) - 4):
        a, b = z[t - 3:t], z[t + 1:t + 4]
        if np.isfinite(a).all() and np.isfinite(b).all() and a.min() > TIGHT and b.max() < WIDE:
            if not ev or t - ev[-1] > 2:
                ev.append(t)
    return np.array(ev, float)


def running(backup, period):
    """1 for every tracker second the clock was running, PP_RUN while a penalty runs, else 0."""
    g = json.load(open(backup))["game"]
    ev, inp = [], False
    for e in g["clock"]:
        if e["k"] == "set" and not e.get("sync"):
            inp = e["p"] == period
        if inp:
            ev.append(e)
    t0 = next(e["w"] for e in ev if e["k"] == "run")
    r, st = np.zeros(int((ev[-1]["w"] - t0) / 1000) + 2), None
    for e in ev:
        t = (e["w"] - t0) / 1000
        if e["k"] == "run" and st is None:
            st = t
        elif e["k"] == "pause" and st is not None:
            r[int(st):int(t)], st = 1, None
    if st is not None:
        r[int(st):] = 1
    # special teams play is slow (a set power play moves about half as fast as even
    # strength, nearly stoppage speed), so expect less motion while a penalty runs
    for pen in g.get("pens", []):
        if pen.get("p") != period:
            continue
        t, n, need = int((pen["w"] - t0) / 1000), 0, PEN_S.get(pen.get("kind"), 120)
        while 0 <= t < len(r) and n < need:
            if r[t] == 1:
                r[t], n = PP_RUN, n + 1
            t += 1
    return r


def skater_speed(players, cam):
    """Median skater speed (ft/s on the rink) for each second of video."""
    p = pd.read_csv(players)
    p = p[p.team.isin(["us", "them"])]
    c = np.load(cam)
    idx = {f: i for i, f in enumerate(c["frames"]) if c["ok"][i]}
    q = p[p.frame.isin(idx)].copy()
    q[["X", "Y"]] = np.nan
    for f, g in q.groupby("frame"):
        pts = g[["fx", "fy"]].values.reshape(-1, 1, 2).astype(np.float64)
        q.loc[g.index, ["X", "Y"]] = cv2.perspectiveTransform(pts, c["H"][idx[f]]).reshape(-1, 2)
    q = q.sort_values(["tid", "frame"])
    by = q.groupby("tid")
    dt = by.sec.diff()
    q["v"] = np.hypot(by.X.diff(), by.Y.diff()) / dt
    q = q[(dt > 0) & (dt < 0.5) & (q.v < 40)]
    return q.groupby(q.sec.astype(int)).v.median().reindex(range(int(p.sec.max()) + 1)).values


def pattern_lag(v, r):
    """(video_s, lag) where speed best lines up with the tracker's run / stop pattern, lag = video - tracker."""
    z = pd.Series(v).rolling(5, center=True, min_periods=2).mean().values
    z = (z - np.nanmean(z)) / np.nanstd(z)
    rows = []
    for c in range(WIN // 2, len(z) - WIN // 2, WIN_STEP):
        seg, ts = z[c - WIN // 2:c + WIN // 2], np.arange(c - WIN // 2, c + WIN // 2)
        best = (np.nan, -1.0)
        for L in range(-WIN_MAXLAG, WIN_MAXLAG + 1):
            t = ts - L
            m = (t >= 0) & (t < len(r)) & np.isfinite(seg)
            if m.sum() < WIN * 0.6 or r[t[m]].std() == 0:
                continue
            k = np.corrcoef(seg[m], r[t[m]])[0, 1]
            if k > best[1]:
                best = (L, k)
        if best[1] >= WIN_CORR:
            rows.append((c, best[0]))
    s = pd.DataFrame(rows, columns=["video_s", "lag"])
    med = s.lag.rolling(5, center=True, min_periods=2).median()
    return s[(s.lag - med).abs() <= 6]


def speed_steps(v, tf, pat):
    """Per tracker faceoff, the video - tracker offset of the burst near where the pattern puts it."""
    off = []
    for t in tf:
        c, best = t + np.interp(t, pat.video_s - pat.lag, pat.lag), (np.nan, -1.0)
        for s in range(int(c - 16), int(c + 6) + 1):
            if s < 5 or s + 4 > len(v):
                continue
            pre, post = v[s - 5:s], v[s:s + 4]
            if np.isfinite(pre).sum() < 2 or np.isfinite(post).sum() < 3:
                continue
            a, b = np.nanmean(pre), np.nanmean(post)
            if a < PRE_MAX and b > POST_MIN and b - a > best[1]:
                best = (s - t, b - a)
        off.append(best[0])
    return np.array(off, float)


def agree(off, cands=None):
    """Drop picks that disagree with their neighbours; with candidate lists, re-pick toward the consensus."""
    for _ in range(4 if cands else 1):
        smooth = pd.Series(off).rolling(7, center=True, min_periods=3).median().bfill().ffill().values
        if cands:
            off = np.array([c[np.abs(c - s).argmin()] if len(c) else np.nan for c, s in zip(cands, smooth)])
        off = np.where(np.abs(off - smooth) > AGREE, np.nan, off)
    return off


def main(backup, period, players, out, cam=None):
    tf, zo = tracker_faceoffs(backup, int(period)), zoom_outs(players)
    cands = [zo[np.abs(zo - t) <= MAX_LAG] - t for t in tf]
    off = np.array([c[np.abs(c).argmin()] if len(c) else np.nan for c in cands])
    off = agree(off, cands) - ZOOM_LAG       # pull each pick toward its neighbours' consensus
    nz, ns, pat = int(np.isfinite(off).sum()), 0, None
    if cam:
        v = skater_speed(players, cam)
        pat = pattern_lag(v, running(backup, int(period)))
        if len(pat):
            step = speed_steps(v, tf, pat) - STEP_LAG
            ns = int(np.isfinite(agree(step)).sum())
            off = agree(np.where(np.isfinite(off), off, step))
    keep = np.isfinite(off)
    extra = []
    if keep.sum() < MIN_ANCHORS and pat is not None and len(pat):
        # too few faceoffs: fall back on the play / stoppage pattern, once a minute
        for vs in np.arange(pat.video_s.min(), pat.video_s.max() + 1, 60):
            lag = np.interp(vs, pat.video_s, pat.lag) - PAT_LAG
            extra.append((round(vs - lag, 1), round(vs, 1)))
    if not keep.any() and not extra:                       # nothing to match: keep going without a drift correction
        with open(out, "w", newline="") as f:
            csv.writer(f).writerow(["tracker_s", "video_s"])
        print(f"P{period}: WARNING no faceoffs matched ({len(tf)} tracker faceoffs, {len(zo)} camera "
              f"zoom-outs); no alignment written, shot times will use the raw tracker clock")
        return
    rows = sorted([(round(t, 1), round(t + o, 1)) for t, o in zip(tf[keep], off[keep])] + extra)
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["tracker_s", "video_s"])
        w.writerows(rows)
    o = np.array([b - a for a, b in rows])
    how = f"zoom-outs {nz}" + (f", speed bursts {ns}" if cam else "") + (f"; play/stoppage pattern used ({len(extra)} points)" if extra else "")
    print(f"P{period}: {keep.sum()}/{len(tf)} faceoffs matched ({how}); offset (video - tracker) "
          f"start {o[0]:+.1f}s, end {o[-1]:+.1f}s, range {o.min():+.1f} to {o.max():+.1f}")
    print("  ", " ".join(f"{t:.0f}:{x:+.0f}" for (t, _), x in zip(rows, o)))


if __name__ == "__main__":
    main(*sys.argv[1:])
