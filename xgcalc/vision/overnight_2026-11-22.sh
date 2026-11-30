#!/bin/zsh
# Overnight 2026-11-22, 2:00 AM - noon ET: resume the HD TMU run (run_tmu_hd.sh; detection
# resumes from its last saved frame, finished steps are skipped). Hard stop at 11:55.
cd ~/Desktop/projects/xgcalc/vision
LOG=out/2026-10-23_vs_TMU_hd/run.log
wait_until() { while [ "$(date +%H%M)" != "$1" ]; do sleep 20; done; }
wait_until 0200
echo "== overnight resume $(date '+%Y-%m-%d %H:%M')" >> $LOG
( wait_until 1155; echo "== 11:55 stop $(date '+%H:%M')" >> $LOG; pkill -f run_tmu_hd.sh; \
  pkill -f "run_game.py games/2026-10-23_vs_TMU_hd.json"; \
  pkill -f "detect_period.py|clip_embed.py|pose_period.py|clip_model.py" ) &
STOPPER=$!
./run_tmu_hd.sh
kill $STOPPER 2>/dev/null
