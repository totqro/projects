#!/bin/zsh
# 2026-11-26 from 2:00 AM ET: re-read jersey numbers per track piece (number_read.py), then spread
# the IDs along linked pieces (id_propagate.py). Writes numbers_read2_pN.csv and ids_pN.csv.
# Needs the OUA broadcast back on the Desktop; the period cuts are re-made from
# out/2026-10-23_vs_TMU_hd/cuts.csv (same frames as the pose run). Hard stop 11:55.
cd ~/Desktop/projects/xgcalc/vision
O=out/2026-10-23_vs_TMU_hd; LOG=$O/numbers.log; PY=.venv/bin/python
SRC=~/Desktop/torontovstmu-hockey-m-20261023-24-M6wBg_1792804695.mp4
D=~/Movies/uoft/2026-10-23_vs_TMU_hd
BK="$HOME/Desktop/uoft hockey/10:23 vs TMU/2026-10-23_UofT_vs_TMU_backup.json"
wait_until() { while [ "$(date +%H%M)" != "$1" ]; do sleep 20; done; }
wait_until 0200
echo "== start $(date '+%Y-%m-%d %H:%M')" >> $LOG
( wait_until 1155; echo "== 11:55 stop" >> $LOG; pkill -f "number_read.py|id_propagate.py|ffmpeg-macos" ) &
STOPPER=$!
if [ ! -e "$SRC" ]; then
  # also accept it in Downloads
  ALT=$(ls ~/Downloads/torontovstmu-hockey-m-20261023*.mp4 2>/dev/null | head -1)
  [ -n "$ALT" ] && SRC="$ALT"
fi
if [ ! -e "$SRC" ] && ! { [ -s $D/p1.mp4 ] && [ -s $D/p2.mp4 ] && [ -s $D/p3.mp4 ]; }; then echo "== broadcast not found and cuts missing; nothing run" >> $LOG; kill $STOPPER; exit 0; fi
FF=$($PY -c "import imageio_ffmpeg as i;print(i.get_ffmpeg_exe())")
mkdir -p $D
tail -n +2 $O/cuts.csv | while IFS=, read p s e; do
  [ -s $D/p$p.mp4 ] && continue
  t=$(python3 -c "print($e-$s)")
  caffeinate -i $FF -hide_banner -loglevel error -y -ss $s -i "$SRC" -t $t -map 0:v:0 -c:v h264_videotoolbox -b:v 14M -an $D/p$p.mp4 < /dev/null \
    && echo "cut p$p $(date +%H:%M)" >> $LOG
done
for p in 1 2 3; do
  echo "-- P$p $(date +%H:%M)" >> $LOG
  caffeinate -i $PY number_read.py $D/p$p.mp4 $O/period${p}_players.csv $O/period${p}_pose.npz "$BK" $O/p${p}_changes.csv \
    $O/numbers_read2_p$p.csv >> $LOG 2>&1
  $PY id_propagate.py $O/period${p}_players.csv $O/numbers_read2_p$p.csv $O/period${p}_pose.npz $O/p${p}_changes.csv \
    $O/ids_p$p.csv >> $LOG 2>&1
done
echo "== done $(date +%H:%M)" >> $LOG
kill $STOPPER 2>/dev/null
