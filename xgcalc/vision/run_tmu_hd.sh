#!/bin/zsh
# TMU 10/23 from the OUA 1080p broadcast (games/2026-10-23_vs_TMU_hd.json), started 2026-11-21.
# Alignment comes from the scorebug clock (align_clock.py), already in out/2026-10-23_vs_TMU_hd/.
cd ~/Desktop/projects/xgcalc/vision
O=out/2026-10-23_vs_TMU_hd
LOG=$O/run.log
PY=.venv/bin/python
echo "== start $(date '+%Y-%m-%d %H:%M')" >> $LOG
caffeinate -i $PY run_game.py games/2026-10-23_vs_TMU_hd.json >> $LOG 2>&1
echo "== shot test, tracker labels (clock-aligned) $(date '+%H:%M')" >> $LOG
$PY -W ignore clip_model.py --game 2026-10-23_vs_TMU_hd --pose --labels tracker > $O/clip_results_pose_tracker.txt 2>&1
cat $O/clip_results_pose_tracker.txt >> $LOG
echo "== done $(date '+%H:%M')" >> $LOG
