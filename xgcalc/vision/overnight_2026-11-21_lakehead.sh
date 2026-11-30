#!/bin/zsh
# Second half of the 2026-11-21 overnight run: after the TMU job ends, the 11-13
# Lakehead game (videos restored) gets the same rebuild (map-based on-ice check,
# new alignment, follow clips, pose, number sheets), then the shot test with and
# without body movement on the user's 78 marked releases. Hard stop 8:55 AM.
cd ~/Desktop/projects/xgcalc/vision
O=out/2026-11-13_at_Lakehead
LOG=$O/overnight.log
PY=.venv/bin/python
while kill -0 89552 2>/dev/null; do sleep 30; done
[ "$(date +%H%M)" -ge 0830 ] && { echo "== too late to start $(date '+%H:%M')" >> $LOG; exit; }
echo "== start $(date '+%Y-%m-%d %H:%M')" >> $LOG
( while [ "$(date +%H%M)" != "0855" ]; do sleep 20; done; echo "== 8:55 stop" >> $LOG
  pkill -f "run_game.py games/2026-11-13_at_Lakehead.json"; pkill -f "clip_embed.py|pose_period.py|clip_model.py" ) &
STOPPER=$!
$PY run_game.py games/2026-11-13_at_Lakehead.json >> $LOG 2>&1
echo "== shot test on the marked releases $(date '+%H:%M')" >> $LOG
$PY -W ignore clip_model.py --game 2026-11-13_at_Lakehead --pose > $O/clip_results_pose.txt 2>&1
cat $O/clip_results_pose.txt >> $LOG
echo "== done $(date '+%H:%M')" >> $LOG
kill $STOPPER 2>/dev/null
