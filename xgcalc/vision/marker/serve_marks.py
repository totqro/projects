#!/usr/bin/env python3
"""Local server for the shot-marking page.

    cd ~/Desktop/projects/xgcalc/vision && .venv/bin/python marker/serve_marks.py
    .venv/bin/python marker/serve_marks.py --game games/2026-11-14_at_Lakehead.json
    then open http://localhost:8765

Without --game it serves 2026-11-13 at Lakehead (files in out/); with a game
settings file it reads that game's videos and out/<id>/pN_shots.csv and saves
to out/<id>/shot_marks.json.

A game nobody tracked has no shots to mark: --log serves log.html instead, where the shots
are added while watching, and saves them to out/<id>/shot_log.json (clock from
out/<id>/clock_path_pN.csv when there is one). --port N to run beside another game.

Serves the page, the three period videos (with byte ranges, so the browser can
seek), the tracked shots, and saves marks to out/shot_marks.json on every
change. Only listens on 127.0.0.1.
"""
import csv
import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MARKS = ROOT / "out" / "shot_marks.json"
VIDEOS = {
    "1": Path.home() / "Desktop/toronto_varsity_blues_-_1st_period_0_0_-_0_0.mp4",
    "2": Path.home() / "Desktop/toronto_varsity_blues_4_5_lakehead_thunderwolves_-_11.13_-_2nd_period_0_0_-_0_0.mp4",
    "3": Path.home() / "Desktop/toronto_varsity_blues_4_5_lakehead_thunderwolves_-_11.13_-_3rd_period_0_0_-_0_0.mp4",
}
GAME = "2026-11-13 UofT at Lakehead"
OPP = "Lakehead"


SHOTS_DIR = ROOT / "out"
LOG = False
PORT = 8765


def game_info():
    clock = {}
    for p in VIDEOS:
        f = SHOTS_DIR / f"clock_path_p{p}.csv"
        if f.exists():
            clock[p] = [float(r["clock"]) for r in csv.DictReader(open(f))]
    return {"game": GAME, "opp": OPP, "periods": [int(p) for p in sorted(VIDEOS)], "clock": clock}


def shots():
    out = []
    for p in sorted(VIDEOS):
        for i, r in enumerate(csv.DictReader(open(SHOTS_DIR / f"p{p}_shots.csv"))):
            out.append({"key": f"{p}-{i}", "period": int(p), "i": i, "video_s": float(r["video_s"]),
                        "team": r["team"], "result": r["result"], "type": r["type"],
                        "x": float(r["x"]), "y": float(r["y"]), "rush": r["rush"] == "1"})
    return out


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(200, (HERE / ("log.html" if LOG else "marks.html")).read_bytes(), "text/html; charset=utf-8")
        if LOG and self.path == "/game":
            return self._send(200, json.dumps(game_info()).encode(), "application/json")
        if self.path == "/shots":
            return self._send(200, json.dumps({"game": GAME, "opp": OPP, "shots": shots()}).encode(), "application/json")
        if self.path == ("/log" if LOG else "/marks"):
            body = MARKS.read_bytes() if MARKS.exists() else b"{}"
            return self._send(200, body, "application/json")
        m = re.fullmatch(r"/video/(\d)", self.path)
        if m and m.group(1) not in VIDEOS:
            m = None
        if m:
            return self._video(VIDEOS[m.group(1)])
        self._send(404, b"not found", "text/plain")

    def _video(self, path):
        if not path.exists():
            return self._send(404, f"missing {path}".encode(), "text/plain")
        size = path.stat().st_size
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else min(size - 1, start + 8 * 1024 * 1024)
            else:
                start = size - int(m.group(2))
        end = min(end, size - 1)
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_POST(self):
        if self.path != ("/log" if LOG else "/marks"):
            return self._send(404, b"not found", "text/plain")
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        data["_saved"] = time.strftime("%Y-%m-%d %H:%M:%S")
        tmp = MARKS.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        os.replace(tmp, MARKS)                  # never leave a half-written file
        self._send(200, b'{"ok":true}', "application/json")


if __name__ == "__main__":
    import sys
    if "--game" in sys.argv:
        cfg = json.load(open(sys.argv[sys.argv.index("--game") + 1]))
        VIDEOS = {p: Path(os.path.expanduser(v)) for p, v in cfg["videos"].items()}
        SHOTS_DIR = ROOT / "out" / cfg["id"]
        MARKS = SHOTS_DIR / "shot_marks.json"
        GAME = cfg["id"].replace("_", " ")
        words = cfg["id"].split("_")       # e.g. 2026-10-23_vs_TMU_hd -> TMU
        OPP = cfg.get("opp") or next((words[i + 1] for i, w in enumerate(words[:-1]) if w in ("vs", "at")), "them")
    if "--log" in sys.argv:
        LOG, MARKS = True, SHOTS_DIR / "shot_log.json"
    if "--port" in sys.argv:
        PORT = int(sys.argv[sys.argv.index("--port") + 1])
    print("shot marker on http://localhost:%d  (marks -> %s)" % (PORT, MARKS), flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
