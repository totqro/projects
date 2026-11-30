"""A fixed camera that only pans, tilts and zooms, looking at the rink plane.

World: rink feet, centre ice at (0, 0, 0), z up. Image: FRAME_W x FRAME_H pixels (env, default 1280x720),
principal point at the centre, square pixels, no lens distortion.
Per frame: pan, tilt, roll (radians) and focal length f (pixels).
Per game:  camera position (cx, cy, cz) in rink feet.
"""
import os

import numpy as np

W, H = int(os.environ.get("FRAME_W", 1280)), int(os.environ.get("FRAME_H", 720))
SX, SY = W / 1280, H / 720      # other modules' pixel constants are written for 1280x720


def rotation(pan, tilt, roll):
    """World -> camera. pan about world z, then tilt about camera x, then roll."""
    cp, sp, ct, st, cr, sr = np.cos(pan), np.sin(pan), np.cos(tilt), np.sin(tilt), np.cos(roll), np.sin(roll)
    # camera looks along +y_world at pan=0, tilt=0, with image x = world x, image y = -world z
    base = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float)
    Rz = np.array([[cp, sp, 0], [-sp, cp, 0], [0, 0, 1]])
    Rx = np.array([[1, 0, 0], [0, ct, -st], [0, st, ct]])
    Rr = np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]])
    return Rr @ Rx @ base @ Rz


def project(pts, pos, pan, tilt, roll, f):
    """Rink points (N,2) on the ice, or (N,3) with height in feet -> image pixels (N,2)."""
    pts = np.asarray(pts, float)
    P = (pts if pts.shape[1] == 3 else np.column_stack([pts, np.zeros(len(pts))])) - pos
    c = P @ rotation(pan, tilt, roll).T
    return np.column_stack([f * c[:, 0] / c[:, 2] + W / 2, f * c[:, 1] / c[:, 2] + H / 2])


def rink_to_image(pos, pan, tilt, roll, f):
    """3x3 homography taking rink (x, y, 1) on the ice to image pixels."""
    K = np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]])
    R = rotation(pan, tilt, roll)
    t = -R @ np.asarray(pos, float)
    return K @ np.column_stack([R[:, 0], R[:, 1], t])
