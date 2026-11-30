#!/usr/bin/env python3
"""Process one game from its settings file, every step, skipping what is done.

    .venv/bin/python run_game.py games/2026-11-14_at_Lakehead.json
    (long: run it in the background with caffeinate -i ... > out/<id>/run.log 2>&1 &)

Settings file:
  {"id": "2026-11-14_at_Lakehead",
   "backup": "~/Desktop/uoft hockey/11:14 @ Lakehead/2026-11-14_UofT_vs_Lakehead_backup.json",
   "videos": {"1": "...p1.mp4", "2": "...", "3": "..."},
   "us_jersey": "dark",                      # or "light"
   "ice_v": 165,                             # ice brightness threshold; Varsity's stream needs 130
   "arena": "arenas/lakehead_2026-11-13_p1.json"}   # omit until the arena is calibrated
A p{N}_align.csv already in out/<id>/ (e.g. from align_clock.py's scorebug clock) is used as is.
Steps read the frame size from FRAME_W / FRAME_H, set here from each video.

Outputs go to out/<id>/. Per period: scenes, detection, the rink map and camera snap (if an arena is
given), teams (on-ice decided on the rink map), tracker alignment, clip
summaries (whole frame and following the skaters), body pose and its
movement numbers, jersey-number contact sheets, shot features (with an arena).
"ref_sat" in the settings turns on assign_teams.py --ref-sat (Varsity: 18). A step whose
output exists is skipped, so an interrupted run picks up where it stopped
(an interrupted detection resumes from its last saved frame).
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = str(HERE / ".venv/bin/python")


def run(cmd, out=None, log=None):
    if out and Path(out).exists():
        print(f"  skip   {Path(out).name}", flush=True)
        return
    t = time.time()
    print(f"  run    {' '.join(Path(c).name if '/' in c else c for c in cmd[1:3])} ...", flush=True)
    with open(log, "a") if log else open(os.devnull, "w") as lf:
        r = subprocess.run(cmd, cwd=HERE, stdout=lf if log else None, stderr=subprocess.STDOUT if log else None)
    if r.returncode:
        sys.exit(f"step failed ({r.returncode}): {' '.join(cmd)}" + (f"; see {log}" if log else ""))
    print(f"  done   in {time.time() - t:.0f}s", flush=True)


def main(cfg_path):
    cfg = json.load(open(cfg_path))
    gid = cfg["id"]
    o = HERE / "out" / gid
    o.mkdir(parents=True, exist_ok=True)
    backup = os.path.expanduser(cfg["backup"])
    os.environ["ICE_V"] = str(cfg.get("ice_v", 165))       # ice brightness threshold, read by every step
    arena = cfg.get("arena")
    print(f"== {gid}  {time.strftime('%Y-%m-%d %H:%M')}  (ice threshold {os.environ['ICE_V']})", flush=True)
    for p, v in sorted(cfg["videos"].items()):
        v = os.path.expanduser(v)
        if not Path(v).exists():
            sys.exit(f"missing video for period {p}: {v}")
        import cv2
        cap = cv2.VideoCapture(v)
        os.environ["FRAME_W"], os.environ["FRAME_H"] = (str(int(cap.get(c))) for c in (3, 4))
        cap.release()
        print(f"-- period {p}  ({os.environ['FRAME_W']}x{os.environ['FRAME_H']})", flush=True)
        P = lambda name: str(o / f"period{p}_{name}")
        run([PY, "scan_scenes.py", v, P("scenes.csv")], P("scenes.csv"))
        det_log = P("det.log")
        done = Path(det_log).exists() and "done" in Path(det_log).read_text()
        if not done:
            cmd = [PY, "-W", "ignore", "detect_period.py", v, P("det.csv")]
            if Path(P("det.csv")).exists():
                cmd.append("--resume")
            run(cmd, log=det_log)
        run([PY, "box_features.py", v, P("det.csv"), P("feat.csv")], P("feat.csv"))
        if arena:      # the rink map first: the on-ice check and the alignment both use it
            run([PY, "rink_map.py", v, P("det.csv"), arena, P("H.npz")], P("H.npz"), P("H.log"))
            run([PY, "rink_fit.py", P("H.npz"), arena, P("cam.npz")], P("cam.npz"), P("H.log"))
        teams = [PY, "assign_teams.py", P("det.csv"), P("feat.csv"), P("players.csv"), "--us", cfg.get("us_jersey", "dark")]
        if arena:
            teams += ["--cam", P("cam.npz"), "--arena", arena]
        if cfg.get("ref_sat") is not None:
            teams += ["--ref-sat", str(cfg["ref_sat"])]
        run(teams, P("players.csv"))
        run([PY, "align_tracker.py", backup, p, P("players.csv"), str(o / f"p{p}_align.csv")] + ([P("cam.npz")] if arena else []),
            str(o / f"p{p}_align.csv"))
        run([PY, "tracker_truth.py", backup, p, str(o / f"p{p}"), "--align", str(o / f"p{p}_align.csv")],
            str(o / f"p{p}_shots.csv"))
        run([PY, "-W", "ignore", "clip_embed.py", v, P("clips.npz")], P("clips.npz"), P("clips.log"))
        run([PY, "-W", "ignore", "clip_embed.py", v, P("clipsF.npz"), "--follow", P("players.csv")],
            P("clipsF.npz"), P("clipsF.log"))
        run([PY, "-W", "ignore", "pose_period.py", v, P("players.csv"), P("pose.npz")], P("pose.npz"), P("pose.log"))
        run([PY, "-W", "ignore", "pose_features.py", P("pose.npz"), P("players.csv"), P("clips.npz"), P("posef.npz")],
            P("posef.npz"))
        run([PY, "number_sheets.py", v, P("players.csv"), P("pose.npz"), str(o / f"numbers_p{p}")],
            str(o / f"numbers_p{p}.csv"))
        if arena:
            run([PY, "-W", "ignore", "shot_features.py", P("players.csv"), P("cam.npz"), P("scenes.csv"),
                 P("feats.csv")], P("feats.csv"))
    if not arena:
        print("no arena calibrated yet: rink map and shot features skipped", flush=True)
    print(f"== finished {time.strftime('%H:%M')}. Next: mark releases with "
          f"marker/serve_marks.py --game {cfg_path}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
