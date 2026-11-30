"""Rink model in feet, centre ice at (0, 0), x along the length.

Markings are standard (blue lines at +-25, goal lines at +-89, faceoff dots
at x +-20 / +-69 and y +-22, circles of radius 15). The boards default to a
200 x 85 sheet; set_size() changes them for a short rink, e.g. Fort William
Gardens (Lakehead) is 190 x 85, so its end boards sit 6 ft behind the goal
lines instead of 11.
y is positive toward the side of the rink away from the camera.
"""
import cv2
import numpy as np

L, W, R = 100.0, 42.5, 28.0


def _arc(cx, cy, r, a0, a1, n=24):
    a = np.radians(np.linspace(a0, a1, n))
    return np.column_stack([cx + r * np.cos(a), cy + r * np.sin(a)])


def set_size(length_ft=200, width_ft=85):
    global L, W
    L, W = length_ft / 2, width_ft / 2


def polylines():
    """List of (name, Nx2 array) in rink feet."""
    boards = np.vstack([_arc(L - R, W - R, R, 0, 90), _arc(-L + R, W - R, R, 90, 180),
                        _arc(-L + R, -W + R, R, 180, 270), _arc(L - R, -W + R, R, 270, 360)])
    boards = np.vstack([boards, boards[:1]])
    out = [("boards", boards)]
    for x in (-89, -25, 0, 25, 89):
        yy = W if abs(x) < L - R else W - (R - np.sqrt(max(0.0, R**2 - (abs(x) - (L - R))**2)))
        out.append((f"x{x}", np.array([[x, -yy], [x, yy]], float)))
    for cx, cy in [(0, 0), (-69, 22), (-69, -22), (69, 22), (69, -22)]:
        out.append(("circle", _arc(cx, cy, 15, 0, 360, 48)))
    for cx, cy in [(-20, 22), (-20, -22), (20, 22), (20, -22)]:
        out.append(("dot", _arc(cx, cy, 1, 0, 360, 12)))
    for s in (-1, 1):
        out.append(("crease", np.vstack([[s * 89, -4], _arc(s * 89, 0, 6, 90 + 45 * s, 90 + 45 * s, 1),
                                         _arc(s * 89, 0, 6, -90 if s < 0 else 90, 90 if s < 0 else 270, 16),
                                         [s * 89, 4 * (1 if s < 0 else -1)]])[1:]))
    return out


def draw(img, H_rink_to_img, colour=(0, 255, 0), thick=1):
    for _, pts in polylines():
        p = cv2.perspectiveTransform(pts.reshape(-1, 1, 2).astype(np.float64), H_rink_to_img).reshape(-1, 2)
        ok = np.all(np.isfinite(p), axis=1) & (np.abs(p) < 5000).all(axis=1)
        if ok.sum() > 1:
            cv2.polylines(img, [p[ok].astype(np.int32)], False, colour, thick, cv2.LINE_AA)
    return img
