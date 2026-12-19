"""
Time on ice by strength, from the play-by-play and a shift chart.
=================================================================

Counts each player's and each team's seconds at 5v5, on the power play, on
the penalty kill and in all situations. Rates per 60 minutes need the right
denominator: a team's 5v5 xGF/60 is its 5v5 xG over its 5v5 minutes, not
over the whole game.

Which strength a second was played at comes from the play-by-play's
situationCode, the same code that sorts shots into 5v5 / PP / PK, so the
shots counted against a state and the minutes spent in it line up. The shift
chart alone is not good enough for that: it has duplicated rows, missing
shifts and overlaps, and every one of them turns a 5v5 second into something
else. Counting skaters from shifts alone left 5v5 time 2.4% short of
MoneyPuck's over 2025-26 and power-play time 7% long.

The codes are only known at events. Between two events with the same code
the strength is that code. Between two with different codes it changed
somewhere in between (a penalty expired); the shift chart, which sees the
player step out of the box, picks the second. The shift chart still says
which players were on.

A second s of a period belongs to a shift that runs (start, end], the same
convention nhl_events._Shifts uses for events.
"""

import numpy as np

STATES = ("all", "5v5", "pp", "pk")


def _mmss(t):
    m, s = t.split(":")
    return int(m) * 60 + int(s)


def clean_shifts(shifts_doc, teams=None):
    """{period: [(start, end, player_id, team_id)]} with the chart's junk
    removed: rows with no times or no length, and a player's repeated or
    overlapping rows merged into one shift (249 games of 2025-26 repeat at
    least one row, and each repeat puts an extra skater on the ice)."""
    per = {}
    for s in (shifts_doc or {}).get("data", []):
        if s.get("typeCode") != 517 or not s.get("startTime") or not s.get("endTime"):
            continue
        if teams is not None and s["teamId"] not in teams:
            continue
        t0, t1 = _mmss(s["startTime"]), _mmss(s["endTime"])
        if t1 > t0:
            per.setdefault((s["period"], s["playerId"], s["teamId"]), []).append((t0, t1))
    out = {}
    for (p, pid, team), spans in per.items():
        spans.sort()
        cur0, cur1 = spans[0]
        rows = out.setdefault(p, [])
        for t0, t1 in spans[1:]:
            if t0 < cur1:           # repeated or overlapping: one shift
                cur1 = max(cur1, t1)
            else:
                rows.append((cur0, cur1, pid, team))
                cur0, cur1 = t0, t1
        rows.append((cur0, cur1, pid, team))
    return out


def _codes(pbp):
    """{period: [(second, (home_sk, away_sk, home_g, away_g))]} in play order,
    shootouts left out."""
    out = {}
    plays = [x for x in pbp.get("plays", []) if x["periodDescriptor"].get("periodType") != "SO"]
    for x in sorted(plays, key=lambda x: x["sortOrder"]):
        c = x.get("situationCode") or ""
        if len(c) != 4 or not c.isdigit():
            continue
        ag, ask, hsk, hg = (int(ch) for ch in c)
        out.setdefault(x["periodDescriptor"]["number"], []).append(
            (_mmss(x["timeInPeriod"]), (hsk, ask, hg, ag)))
    return out


def period_strength(events, n, shift_counts=None):
    """The strength at each second 1..n of a period, as four arrays
    (home skaters, away skaters, home goalie in, away goalie in), index 0
    being second 1.

    events: [(second, (home_sk, away_sk, home_g, away_g))] in play order.
    shift_counts: the same four arrays counted from the shift chart, used to
    place a change that fell between two events; without it the change is
    put halfway.
    """
    out = np.zeros((4, n), int)
    if not events:
        return shift_counts if shift_counts is not None else out
    # Seconds up to the first event take its code; after the last, its code.
    marks = [(0, events[0][1])] + list(events) + [(n, events[-1][1])]
    for (t0, c0), (t1, c1) in zip(marks, marks[1:]):
        a, b = min(t0, n), min(t1, n)      # seconds a+1 .. b
        if b <= a:
            continue
        k = b - a
        if c0 == c1:
            split = k
        elif shift_counts is None:
            split = k // 2
        else:
            # The first `split` seconds keep c0, the rest take c1: the split
            # the shift chart agrees with most, nearest halfway on a tie.
            seg = shift_counts[:, a:b]
            m0 = (seg == np.array(c0)[:, None]).all(axis=0)
            m1 = (seg == np.array(c1)[:, None]).all(axis=0)
            score = np.concatenate([[0], np.cumsum(m0)]) + (m1.sum() - np.concatenate([[0], np.cumsum(m1)]))
            best = np.flatnonzero(score == score.max())
            split = int(best[np.argmin(np.abs(best - k / 2))])
        out[:, a:a + split] = np.array(c0)[:, None]
        out[:, a + split:b] = np.array(c1)[:, None]
    return out


def game_strength(pbp, shifts_doc):
    """{period: (n, strength arrays, shifts)} for every period with a shift
    chart: n seconds, period_strength's arrays, and the cleaned shifts."""
    goalies = {r["playerId"] for r in pbp.get("rosterSpots", []) if r.get("positionCode") == "G"}
    home_id, away_id = pbp["homeTeam"]["id"], pbp["awayTeam"]["id"]
    shifts = clean_shifts(shifts_doc, (home_id, away_id))
    codes = _codes(pbp)
    out = {}
    for p, ps in sorted(shifts.items()):
        ev = codes.get(p)
        if ev is None and codes:     # a shootout "period", or one the feed has no plays for
            continue
        n = max(max(s[1] for s in ps), max((t for t, _ in ev), default=0) if ev else 0)
        cnt = np.zeros((4, n + 2), int)
        for t0, t1, pid, team in ps:
            row = (0 if team == home_id else 1) + (2 if pid in goalies else 0)
            cnt[row, t0 + 1] += 1      # seconds t0+1 .. t1 inclusive
            cnt[row, t1 + 1] -= 1
        cnt = np.cumsum(cnt, axis=1)[:, 1:n + 1]
        cnt[2:] = cnt[2:] > 0
        out[p] = (n, period_strength(ev or [], n, cnt), ps)
    return out


def states_of(strength, home):
    """The STATES masks for one team from period_strength's arrays."""
    hsk, ask, hg, ag = strength
    s_me, s_op = (hsk, ask) if home else (ask, hsk)
    both_g = (hg > 0) & (ag > 0)
    return {"all": np.ones(len(hsk), bool),
            "5v5": both_g & (s_me == 5) & (s_op == 5),
            "pp": both_g & (s_me > s_op) & (s_op >= 3),
            "pk": both_g & (s_me < s_op) & (s_me >= 3)}


def game_toi(pbp, shifts_doc):
    """Return (players, teams): {id: {state: seconds}} for each.

    Empty dicts when the game has no shift chart.
    """
    home_id, away_id = pbp["homeTeam"]["id"], pbp["awayTeam"]["id"]
    periods = game_strength(pbp, shifts_doc)
    if not periods:
        return {}, {}
    players, teams = {}, {home_id: dict.fromkeys(STATES, 0), away_id: dict.fromkeys(STATES, 0)}
    for n, strength, ps in periods.values():
        state = {team: states_of(strength, team == home_id) for team in (home_id, away_id)}
        for team, st in state.items():
            for k, v in st.items():
                teams[team][k] += int(v.sum())
        for t0, t1, pid, team in ps:
            rec = players.setdefault(pid, dict.fromkeys(STATES, 0))
            for k, v in state[team].items():
                rec[k] += int(v[t0:t1].sum())   # seconds t0+1..t1 are v[t0..t1-1]
    return players, teams
