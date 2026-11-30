"""Pan / tilt / roll / zoom of the fixed camera straight from a rink map.

Given a map H (image -> rink feet) and the camera's position, each pixel's
viewing direction in the world is known (from the camera to where H puts that
pixel on the ice). The camera's rotation is then the one that turns pixel
directions into those world directions: a closed-form fit (Kabsch) for each
trial focal length, keeping the focal length that fits best. No starting
guess is needed, so a bad previous frame cannot throw the next one off.
"""
import numpy as np
from scipy.optimize import least_squares

import camera

GRID = np.array([[x, y] for x in np.linspace(80, 1200, 8) for y in np.linspace(230, 700, 6)], float) * [camera.SX, camera.SY]
FOCALS = np.exp(np.linspace(np.log(500 * camera.SX), np.log(6000 * camera.SX), 60))


def _kabsch(a, b):
    """Rotation R minimising |R a_i - b_i| (rows are unit vectors)."""
    U, _, Vt = np.linalg.svd(a.T @ b)
    d = np.sign(np.linalg.det(Vt.T @ U.T))
    return Vt.T @ np.diag([1, 1, d]) @ U.T


def angles(R, p0=(0.0, 0.4, 0.0)):
    """pan, tilt, roll whose camera.rotation() equals R."""
    best = None
    for pan0 in (p0[0], p0[0] + 0.5, p0[0] - 0.5):
        s = least_squares(lambda a: (camera.rotation(*a) - R).ravel(), [pan0, p0[1], p0[2]])
        if best is None or s.cost < best.cost:
            best = s
    return best.x


def solve(Hi2r, pos):
    """(params [pan, tilt, roll, log f], rms pixel error) or (None, inf)."""
    pts = np.c_[GRID, np.ones(len(GRID))] @ Hi2r.T
    if np.median(pts[:, 2]) < 0:          # H and -H are the same map
        pts = -pts
    ok = pts[:, 2] > 1e-9
    rk = pts[ok, :2] / pts[ok, 2:]
    keep = (np.abs(rk[:, 0]) < 120) & (np.abs(rk[:, 1]) < 60)
    if keep.sum() < 8:
        return None, np.inf
    px, rk = GRID[ok][keep], rk[keep]
    world = np.c_[rk, np.zeros(len(rk))] - pos
    world /= np.linalg.norm(world, axis=1, keepdims=True)
    best = (np.inf, None, None)
    for f in FOCALS:
        cam = np.c_[(px[:, 0] - camera.W / 2) / f, (px[:, 1] - camera.H / 2) / f, np.ones(len(px))]
        cam /= np.linalg.norm(cam, axis=1, keepdims=True)
        R = _kabsch(world, cam)                        # world -> camera
        e = np.linalg.norm(world @ R.T - cam, axis=1).mean()
        if e < best[0]:
            best = (e, f, R)
    _, f, R = best
    p = np.r_[angles(R), np.log(f)]
    # polish all four together on pixel error
    s = least_squares(lambda q: (camera.project(rk, pos, *q[:3], np.exp(q[3])) - px).ravel(), p,
                      loss="soft_l1", f_scale=5)
    err = float(np.sqrt(np.mean(s.fun.reshape(-1, 2) ** 2) * 2))
    return s.x, err
