#!/bin/zsh
# Finish the processing for 2026-11-13 at Lakehead after an interruption.
#   cd ~/Desktop/projects/xgcalc/vision && caffeinate -i ./resume_lakehead.sh > out/resume.log 2>&1 &
# Each step is skipped if its output already exists, so it is safe to rerun.
set -e
cd "$(dirname "$0")"
PY=.venv/bin/python
V1="$HOME/Desktop/toronto_varsity_blues_-_1st_period_0_0_-_0_0.mp4"
V2="$HOME/Desktop/toronto_varsity_blues_4_5_lakehead_thunderwolves_-_11.13_-_2nd_period_0_0_-_0_0.mp4"
V3="$HOME/Desktop/toronto_varsity_blues_4_5_lakehead_thunderwolves_-_11.13_-_3rd_period_0_0_-_0_0.mp4"
B="$HOME/Desktop/uoft hockey/11:13 @ Lakehead/2026-11-13_UofT_vs_Lakehead_backup.json"
A=arenas/lakehead_2026-11-13_p1.json

echo "== $(date) start"
# period 3 detection: resume unless it already reached the end of the video
if ! grep -q "^done" out/period3_det.log 2>/dev/null; then
  $PY detect_period.py "$V3" out/period3_det.csv --resume 2>&1 | grep --line-buffered -v -i -E "warning|notice" | tee -a out/period3_det.log
fi
# period 3 teams + tracker alignment
[ -f out/period3_feat.csv ]    || $PY box_features.py "$V3" out/period3_det.csv out/period3_feat.csv
[ -f out/period3_players.csv ] || $PY assign_teams.py out/period3_det.csv out/period3_feat.csv out/period3_players.csv
[ -f out/p3_align.csv ]        || $PY align_tracker.py "$B" 3 out/period3_players.csv out/p3_align.csv
[ -f out/p3_shots.csv ]        || $PY tracker_truth.py "$B" 3 out/p3 --align out/p3_align.csv
# period 3 rink map (~30 min)
[ -f out/period3_H.npz ]       || $PY rink_map.py "$V3" out/period3_det.csv "$A" out/period3_H.npz
echo "== $(date) done"
