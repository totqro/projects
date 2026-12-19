"""
Who was on the ice together at 5v5, from a shift chart.
=======================================================

The lines, pairs and with-or-without-you (WOWY) tables need time on ice for
groups of players, not just for each player. This walks a game's shifts
period by period, splits each period wherever someone steps on or off, and
returns the stretches spent at 5v5 with each team's five skaters.

Same conventions as nhl_toi.game_toi: a shift covers seconds (start, end],
and a second is 5v5 when the play-by-play's strength code says so. A unit
also needs the shift chart to name exactly five skaters a side, so where the
chart has a hole the seconds count for the team (nhl_toi) but for no unit,
and the units' minutes come out a little under the team's 5v5 minutes.
"""

import numpy as np

from .nhl_toi import game_strength, states_of


def game_units(pbp, shifts_doc):
    """[(team_id, (skater ids, sorted), seconds)] for every 5v5 stretch.

    Empty when the game has no shift chart.
    """
    goalies = {r["playerId"] for r in pbp.get("rosterSpots", []) if r.get("positionCode") == "G"}
    teams = (pbp["homeTeam"]["id"], pbp["awayTeam"]["id"])
    out = []
    for n, strength, shifts in game_strength(pbp, shifts_doc).values():
        ev5 = np.concatenate([[0], np.cumsum(states_of(strength, True)["5v5"])])  # 5v5 seconds up to each second
        cuts = sorted({t for t0, t1, *_ in shifts for t in (t0, t1)})
        for a, b in zip(cuts, cuts[1:]):
            secs = int(ev5[min(b, n)] - ev5[min(a, n)])
            if not secs:
                continue
            # Seconds a+1..b: on for all of them means t0 <= a and t1 >= b.
            on = [(pid, team) for t0, t1, pid, team in shifts if t0 <= a and t1 >= b]
            sk = {t: sorted(p for p, tm in on if tm == t and p not in goalies) for t in teams}
            if all(len(v) == 5 for v in sk.values()):
                out.extend((t, tuple(sk[t]), secs) for t in teams)
    return out
