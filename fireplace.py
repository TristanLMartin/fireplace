"""fireplace: one always-on Jellyfin Live TV channel that loops a long video (a fireplace, an aquarium, rain...) forever.

ffmpeg plays PLAYLIST (an ffmpeg concat list made by build-loop.sh: your videos joined by short crossfades, so the
loop has no visible seam) or, if there is none, the single file VIDEO, in real time (-re), endlessly
(-stream_loop -1), into a rolling HLS playlist in HLS_DIR (a tmpfs). Tuning in joins the video wherever it is, like
TV. This process restarts ffmpeg if it ever exits and serves, on :PORT:

  /playlist.m3u  the one-channel M3U for Jellyfin's tuner
  /epg.xml       GUIDE_DAYS of 1 h guide blocks
  /live.ts       one continuous MPEG-TS, pushed as each segment completes (what the tuner uses by default)
  /live.m3u8     the same stream as HLS        /logo.jpg  a frame from the video        /healthz
"""
import http.server
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape, quoteattr

env = os.environ.get
VIDEO = env("VIDEO", "/media/fireplace.mp4")
PLAYLIST = env("PLAYLIST", "/media/playlist.txt")
HLS = env("HLS_DIR", "/hls")
PORT = int(env("PORT", "8080"))
NAME = env("CHANNEL_NAME", "Fireplace")
NUMBER = env("CHANNEL_NUMBER", "100")
CID = env("CHANNEL_ID", "fireplace")
GROUP = env("GROUP_TITLE", "Ambience")
CATEGORY = env("CHANNEL_CATEGORY", "Ambience")
DESC = env("CHANNEL_DESC", "A looping fireplace video, streamed around the clock.")
BASE = env("BASE_URL", "http://fireplace:8080").rstrip("/")
TUNER_PATH = env("TUNER_PATH", "live.ts")
GUIDE_DAYS = int(env("GUIDE_DAYS", "14"))
LOGO_AT = env("LOGO_AT", "600,5,0").split(",")
HLS_TIME = env("HLS_TIME", "4")

# ENCODE=copy (default): no re-encode, full quality, almost no CPU. Needs files with regular keyframes (build-loop.sh
# makes one every 2 s) or the HLS segments come out uneven and live players stall at the edge.
# ENCODE=live: re-encode while playing (libx264, a keyframe every 2 s). Works with any file but costs a CPU core
# or more and memory; prefer pre-encoding with build-loop.sh.
if env("ENCODE", "copy") == "live":
    FPS = env("LIVE_FPS", "30")
    CODEC = ["-c:v", "libx264", "-preset", env("LIVE_PRESET", "veryfast"), "-r", FPS, "-g", str(2 * int(FPS)),
             "-keyint_min", str(2 * int(FPS)), "-sc_threshold", "0", "-b:v", env("LIVE_BITRATE", "6M"),
             "-maxrate", env("LIVE_BITRATE", "6M"), "-bufsize", "12M", "-profile:v", "high", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "128k", "-ar", "48000"]
else:
    CODEC = ["-c", "copy"]


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def source():
    return ["-f", "concat", "-safe", "0", "-i", PLAYLIST] if os.path.exists(PLAYLIST) else ["-i", VIDEO]


def run_ffmpeg():
    while True:
        for f in os.listdir(HLS):
            if f.endswith((".ts", ".m3u8", ".tmp")):
                os.remove(os.path.join(HLS, f))
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning", "-re", "-stream_loop", "-1", *source(),
               "-map", "0:v:0", "-map", "0:a:0?", *CODEC, "-f", "hls", "-hls_time", HLS_TIME, "-hls_list_size", "10",
               "-hls_flags", "delete_segments+independent_segments+omit_endlist+temp_file",
               "-hls_segment_filename", f"{HLS}/seg%08d.ts", f"{HLS}/live.m3u8"]
        p = subprocess.run(cmd)
        log(f"ffmpeg exited ({p.returncode}); restarting in 5 s")
        time.sleep(5)


def first_video():
    """VIDEO, or the first file named in the concat PLAYLIST (for the logo)."""
    if os.path.exists(VIDEO) or not os.path.exists(PLAYLIST):
        return VIDEO
    with open(PLAYLIST) as f:
        for line in f:
            m = re.match(r"\s*file\s+'?([^']+?)'?\s*$", line)
            if m:
                p = m.group(1)
                return p if os.path.isabs(p) else os.path.join(os.path.dirname(PLAYLIST), p)
    return VIDEO


def make_logo():
    out = f"{HLS}/logo.jpg"
    for at in LOGO_AT:   # 10 min in by default (the fire is going), or earlier for a short video
        if os.path.exists(out) and os.path.getsize(out) > 0:
            return
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", at.strip(), "-i", first_video(),
                        "-frames:v", "1", "-vf", "scale=640:-2", "-y", out])


def m3u():
    return (f'#EXTM3U\n#EXTINF:-1 tvg-id="{CID}" tvg-chno="{NUMBER}" tvg-name="{NAME}" tvg-logo="{BASE}/logo.jpg" '
            f'group-title="{GROUP}",{NAME}\n{BASE}/{TUNER_PATH}\n')


def epg():
    start = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(hours=2)
    fmt = lambda t: t.strftime("%Y%m%d%H%M%S +0000")
    logo = quoteattr(f"{BASE}/logo.jpg")
    progs = "".join(
        f'<programme start="{fmt(start + timedelta(hours=i))}" stop="{fmt(start + timedelta(hours=i + 1))}" '
        f'channel={quoteattr(CID)}><title lang="en">{escape(NAME)}</title><desc lang="en">{escape(DESC)}</desc>'
        f'<category lang="en">{escape(CATEGORY)}</category><icon src={logo}/></programme>\n'
        for i in range(GUIDE_DAYS * 24))
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="fireplace">\n'
            f'<channel id={quoteattr(CID)}><display-name>{escape(NAME)}</display-name>'
            f'<display-name>{escape(NUMBER)}</display-name><icon src={logo}/></channel>\n{progs}</tv>\n')


def segments():
    """Finished segment numbers in the live playlist, oldest first."""
    try:
        with open(f"{HLS}/live.m3u8") as f:
            t = f.read()
    except OSError:
        return []
    return [int(x) for x in re.findall(r"seg(\d+)\.ts", t)]


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=HLS, **k)

    def log_message(self, *a):
        pass

    def stream_ts(self):
        """One continuous MPEG-TS for a tuner: start two segments back from the live edge (a keyframe, and a little
        lead), then send each next segment the moment ffmpeg finishes it. A tuner polling the HLS playlist instead
        tends to drift behind real time until it falls off the playlist and has to reload."""
        segs, waited = segments(), 0.0
        while not segs:
            if waited > 60:
                return self.send_text("stream not ready\n", "text/plain", 503)
            time.sleep(0.5); waited += 0.5; segs = segments()
        n = segs[max(0, len(segs) - 3)]
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            while True:
                path, waited = f"{HLS}/seg{n:08d}.ts", 0.0
                while n not in segments():          # listed = finished (temp_file flag)
                    if segments() and min(segments()) > n:   # fell off the window (shouldn't happen): rejoin
                        n = segments()[-2]
                        break
                    time.sleep(0.1); waited += 0.1
                    if waited > 60:
                        return
                else:
                    with open(path, "rb") as f:
                        while chunk := f.read(1 << 16):
                            self.wfile.write(chunk)
                    n += 1
        except (BrokenPipeError, ConnectionResetError, FileNotFoundError):
            return

    def send_text(self, body, ctype, code=200):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/playlist.m3u":
            return self.send_text(m3u(), "audio/x-mpegurl")
        if path == "/epg.xml":
            return self.send_text(epg(), "application/xml")
        if path == "/healthz":
            try:
                age = time.time() - os.path.getmtime(f"{HLS}/live.m3u8")
            except OSError:
                age = 1e9
            ok = age < 30
            return self.send_text(f"ok, playlist {age:.0f} s old\n" if ok else "stale\n", "text/plain",
                                  200 if ok else 503)
        if path == "/live.ts":
            return self.stream_ts()
        if path == "/live.m3u8":
            try:
                with open(f"{HLS}/live.m3u8", "rb") as f:
                    b = f.read()
            except OSError:
                return self.send_text("stream not ready\n", "text/plain", 503)
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.apple.mpegurl")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            return self.wfile.write(b)
        if path == "/logo.jpg" or re.fullmatch(r"/seg\d+\.ts", path):
            return super().do_GET()
        self.send_text("not found\n", "text/plain", 404)


if __name__ == "__main__":
    if not (os.path.exists(PLAYLIST) or os.path.exists(VIDEO)):
        raise SystemExit(f"no video: put a file at {VIDEO} or a concat list at {PLAYLIST} (see build-loop.sh)")
    make_logo()
    threading.Thread(target=run_ffmpeg, daemon=True).start()
    log(f"{NAME}: serving channel {NUMBER} on :{PORT} from {PLAYLIST if os.path.exists(PLAYLIST) else VIDEO}")
    http.server.ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
