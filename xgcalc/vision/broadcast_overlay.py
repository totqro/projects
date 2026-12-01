import os, sys, json, cv2, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import camera, rink, broadcast_fit as bf
SP = os.environ.get("FRAMES", os.path.join(os.path.dirname(os.path.abspath(__file__)), "arenas", "varsity_oua_frames"))
a = json.load(open(sys.argv[1])); pos = a["camera"]["pos"]
ims = []
for an in a["anchors"]:
    im = cv2.imread(f"{SP}/f{an['frame']}_raw.png")
    pan, tilt, roll, lf = an["camera"]
    bf.K1[0], bf.END[0] = a["camera"].get("k1", 0.0), a["camera"].get("end", 1.0)
    for _, pts in rink.polylines():
        xy = bf.project(pts, pos, pan, tilt, roll, np.exp(lf))
        ok = np.isfinite(xy).all(1) & (np.abs(xy) < 5000).all(1)
        if ok.sum() > 1:
            cv2.polylines(im, [xy[ok].astype(np.int32)], False, (0, 255, 0), 2, cv2.LINE_AA)
    for (x, y) in an["img"]:
        cv2.circle(im, (int(x), int(y)), 9, (0, 0, 255), 2)
    ims.append(cv2.resize(im, (960, 540)))
cv2.imwrite(sys.argv[2], np.vstack(ims))
