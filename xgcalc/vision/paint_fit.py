"""Fit the camera's pan / tilt / roll / zoom for one frame to its painted lines.

The rink model's blue lines, red centre line, goal lines and faceoff circles
are sampled as points, projected through the camera, and pulled onto the
nearest blue or red ice pixels (a distance transform, capped at CAP px, so
missing or hidden paint costs a fixed amount instead of dragging the fit).
Paint outside the ice (red seats, board ads) is ignored.
"""
import cv2
import numpy as np
from scipy.ndimage import map_coordinates
from scipy.optimize import least_squares

import camera
import os

# ice = low colour and brighter than this (0-255). Lakehead's ice clears 165; Varsity's
# stream is greyer and needs ~130. run_game.py sets it from the game's "ice_v".
ICE_V = int(os.environ.get("ICE_V", "165"))

CAP = 12.0


def _arc(cx, cy, r, n):
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return np.c_[cx + r * np.cos(a), cy + r * np.sin(a)]


def model_points(end_scale=1.0):
    """(blue Nx2, red Mx2) rink points in feet."""
    def ex(x):
        return np.sign(x) * (25 + (abs(x) - 25) * end_scale) if abs(x) > 25 else x
    ys = np.linspace(-42, 42, 60)
    blue = np.vstack([np.c_[np.full_like(ys, x), ys] for x in (-25, 25)])
    gl = ex(89)
    gys = np.linspace(-36, 36, 40)
    red = [np.c_[np.zeros_like(ys), ys], np.c_[np.full_like(gys, -gl), gys], np.c_[np.full_like(gys, gl), gys]]
    for cx, cy in [(-69, 22), (-69, -22), (69, 22), (69, -22)]:
        red.append(_arc(np.sign(cx) * ex(abs(cx)), cy, 15, 48))
    return blue, np.vstack(red)


def paint_maps(frame, boxes=()):
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    ice = ((s < 45) & (v > ICE_V)).astype(np.uint8)
    ice = cv2.morphologyEx(ice, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    ice = cv2.erode(ice, np.ones((5, 5), np.uint8))
    blue = (h > 100) & (h < 135) & (s > 45) & (v > 100)
    red = ((h < 10) | (h > 165)) & (s > 35) & (v > 110)
    keep = ice.astype(bool)
    for x1, y1, x2, y2 in boxes:                 # players are not paint
        keep[max(0, y1):y2, max(0, x1):x2] = False
    out = []
    for m in (blue & keep, red & keep):
        dt = cv2.distanceTransform((~m).astype(np.uint8), cv2.DIST_L2, 3)
        out.append(np.minimum(dt, CAP))
    return out[0], out[1], keep


def _sample(dt, xy):
    inside = (xy[:, 0] >= 0) & (xy[:, 0] < dt.shape[1] - 1) & (xy[:, 1] >= 0) & (xy[:, 1] < dt.shape[0] - 1)
    vals = np.full(len(xy), CAP)
    if inside.any():
        vals[inside] = map_coordinates(dt, [xy[inside, 1], xy[inside, 0]], order=1)
    return vals, inside


def fit(frame, pos, p0, boxes=(), end_scale=1.0):
    """Returns params, mean distance of visible model paint (px), visible points."""
    dtb, dtr, keep = paint_maps(frame, boxes)
    mb, mr = model_points(end_scale)

    def res(p):
        f = np.exp(p[3])
        pb = camera.project(mb, pos, *p[:3], f)
        pr = camera.project(mr, pos, *p[:3], f)
        vb, ib = _sample(dtb, pb)
        vr, ir = _sample(dtr, pr)
        # points that land off the ice region count as CAP: paint must be on the ice
        return np.r_[vb, 0.7 * vr]

    s = least_squares(res, p0, diff_step=[1e-4, 1e-4, 1e-4, 1e-4], loss="linear", max_nfev=200)
    f = np.exp(s.x[3])
    vis = 0
    dist = []
    for pts, dt in ((mb, dtb), (mr, dtr)):
        xy = camera.project(pts, pos, *s.x[:3], f)
        v, ins = _sample(dt, xy)
        ins &= keep[np.clip(xy[:, 1].astype(int), 0, keep.shape[0] - 1), np.clip(xy[:, 0].astype(int), 0, keep.shape[1] - 1)]
        vis += ins.sum()
        dist.append(v[ins])
    d = np.concatenate(dist)
    return s.x, (float(np.mean(d)) if len(d) else CAP), int(vis)
