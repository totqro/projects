#!/usr/bin/env python3
"""Players on the rink: every box's feet in rink feet, through the broadcast rink map.

    FRAME_W=1920 FRAME_H=1080 .venv/bin/python rink_players.py out/<id>/periodN_players_fixed2.csv \
        out/<id>/periodN_bcam.npz arenas/ARENA.json out/<id>/periodN_rink.csv

Feet are the bottom middle of each box, mapped by the nearest mapped frame
(assign_teams.rink_xy, within NEAR_FRAMES). A box is kept (on_ice) when its
feet are inside the boards and its height fits a 5.5 ft skater standing there
(H_LO-H_HI times the expected height). The height test also catches the odd
close-up that got a wrong map: its players are far too big for it.
Output: the players file plus X, Y (rink feet), exp_h (px) and on_ice.
"""
import argparse
import json

import numpy as np
import pandas as pd

from assign_teams import H_HI, H_LO, HALF_X, HALF_Y, rink_xy


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("players")
    ap.add_argument("cam")
    ap.add_argument("arena")
    ap.add_argument("out")
    a = ap.parse_args()
    d = pd.read_csv(a.players)
    pos = np.array(json.load(open(a.arena))["camera"]["pos"], float)
    X, Y, E = rink_xy(d, a.cam, pos)
    d["X"], d["Y"], d["exp_h"] = X.round(2), Y.round(2), E.round(1)
    ratio = (d.y2 - d.y1) / d.exp_h
    d["on_ice"] = (np.abs(d.X) <= HALF_X) & (np.abs(d.Y) <= HALF_Y) & ratio.between(H_LO, H_HI)
    d.to_csv(a.out, index=False)
    m = d.X.notna()
    print(f"{m.mean():.0%} of boxes mapped, {d.on_ice.mean():.0%} on the ice; frames with 6+ skaters on the ice: "
          f"{(d[d.on_ice & d.team.isin(['us', 'them'])].groupby('frame').size() >= 6).mean():.0%} of mapped frames")


if __name__ == "__main__":
    main()
