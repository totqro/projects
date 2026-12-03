"""Offline checks for nhl_backfill.final_games (no network). Run: .venv/bin/python tests/test_final_games.py

A fake schedule stands in for nhl_backfill.get: weeks are followed to the end,
other seasons and preseason are dropped, and a game that's over but not yet
official only counts once its play-by-play says so.
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nhl_backfill as nb  # noqa: E402


def game(gid, state, kind=2, season=20242025):
    return {"id": gid, "gameState": state, "gameType": kind, "season": season}


WEEKS = {
    "2024-09-15": ([game(1, "OFF", kind=1), game(2, "OFF", season=20232024)], "2024-10-08"),
    "2024-10-08": ([game(10, "OFF"), game(11, "FINAL"), game(12, "FINAL")], "2025-04-20"),
    "2025-04-20": ([game(20, "OFF", kind=3), game(21, "LIVE", kind=3), game(22, "FUT", kind=3)], None),
}
PBP_STATE = {11: "OFF", 12: "FINAL"}


def fake_get(url, tries=4):
    for day, (games, following) in WEEKS.items():
        if url == nb.SCHEDULE.format(day):
            return {"gameWeek": [{"date": day, "games": games}], "nextStartDate": following}
    for gid, state in PBP_STATE.items():
        if url == nb.PBP.format(gid):
            return {"id": gid, "gameState": state}
    raise AssertionError(f"unexpected request: {url}")


def main():
    real_get, real_cache = nb.get, nb.CACHE
    with tempfile.TemporaryDirectory() as tmp:
        nb.get, nb.CACHE = fake_get, Path(tmp)
        (nb.CACHE / "2024").mkdir()
        try:
            assert nb.final_games(2024) == [10, 11, 20]
            cached = sorted(p.name for p in (nb.CACHE / "2024").iterdir())
            assert cached == ["11.pbp.json.gz"], cached
        finally:
            nb.get, nb.CACHE = real_get, real_cache
    print("final_games: ok")


if __name__ == "__main__":
    main()
