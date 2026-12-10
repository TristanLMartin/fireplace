# fireplace: a 24/7 ambience channel for Jellyfin Live TV

Loops a long video (a crackling fireplace, a yule log, rain on a window, an
aquarium) forever as a live channel in [Jellyfin](https://jellyfin.org) Live TV,
with its own guide entry and logo. Tuning in joins the video wherever it is, like
real TV. Playback is a stream copy, so it is full quality and uses almost no CPU.

**No video is included.** You supply the footage, and it must be footage you have
the rights to use (your own recording, a licensed or public-domain clip, or a file
whose license allows this). Don't download other people's videos from streaming
sites to run this.

```
your video(s) ──build-loop.sh──> part1.mp4, xfade1.mp4, part2.mp4, … + playlist.txt
                                         │
            ffmpeg -re -stream_loop -1 (concat, -c copy) ──> rolling HLS in tmpfs
                                         │
fireplace :8080  /playlist.m3u ──> Jellyfin M3U tuner     /epg.xml ──> Jellyfin XMLTV guide
                 /live.ts      ──> the stream the tuner plays (continuous MPEG-TS)
                 /live.m3u8, /logo.jpg, /healthz
```

## How it works

- **Seamless loop.** Long ambience videos usually fade in from black and look
  different at the end than at the start, so a plain loop jumps. `build-loop.sh`
  re-encodes each input once and makes a short crossfade from the end of each video
  into the start of the next (and from the last back to the first). The result is
  an ffmpeg concat list (`playlist.txt`) with keyframe-aligned in/out points, so the
  player only ever copies streams. With several videos it alternates between them
  (e.g. one long video, then another) before anything repeats.
- **Steady segments.** Live players stall at the live edge when HLS segments are
  uneven. `build-loop.sh` puts a keyframe every 2 s, so every segment is a steady
  4 s.
- **A continuous stream for the tuner.** When Jellyfin polls an HLS playlist for a
  live channel, its reader can drift a few percent behind real time until it falls
  off the playlist and the client reloads. The tuner therefore plays `/live.ts`:
  one continuous MPEG-TS that starts two segments behind the live edge and pushes
  each new segment as soon as ffmpeg finishes it.
- **Self-healing.** ffmpeg is restarted if it ever exits, `/healthz` returns 503
  when the playlist is older than 30 s, and the HLS window lives in a 256 MB tmpfs.
  The container runs read-only with no capabilities.

## Quick start

Requires Docker with Compose v2.24+ and a Jellyfin server (10.9+).

```sh
cp .env.example .env              # set JELLYFIN_NETWORK, and MEDIA_DIR if your footage is elsewhere
mkdir -p media
docker compose build

# Prepare your footage once (here: two videos, alternating; one video works too).
docker compose run --rm --no-deps -v "$PWD/my-videos:/in:ro" -v "$PWD/media:/out" \
  -u "$(id -u):$(id -g)" --entrypoint /app/build-loop.sh fireplace /out /in/fire-a.mp4 /in/fire-b.mp4

docker compose up -d
curl -s http://127.0.0.1:8925/healthz      # "ok, playlist 2 s old"
```

`build-loop.sh` options (environment variables): `ENCODER` (`libx264`, or
`h264_nvenc` / `h264_qsv` with the GPU passed into the container: `--gpus all` or
`--device /dev/dri`), `RESOLUTION` (`1920x1080`), `FPS` (`30`), `BITRATE` (`6M`),
`XFADE` (crossfade seconds, even, `8`), `TRIM_HEAD` / `TRIM_TAIL` (seconds to cut
from every input, e.g. a fade-in from black), `FFMPEG` / `FFPROBE` (the binaries to
use, `ffmpeg` / `ffprobe`; e.g. an ffmpeg built with QSV or NVENC). Run it without
arguments for the full help. Encoding hours of footage takes a while; a GPU encoder is much faster.

Already have a single file with regular keyframes? Skip the build step: put it at
`media/fireplace.mp4`. Any other file also works with `ENCODE=live` (re-encodes
while playing; give the container more CPU and expect a visible jump at the loop
point).

Then add it to Jellyfin, by hand (below) or with the helper:

```sh
JELLYFIN_URL=http://localhost:8096 JELLYFIN_API_KEY=<key from Dashboard -> API Keys> ./add-to-jellyfin.sh
```

If Jellyfin is not on the same Docker network, remove the `networks:` block from
`compose.yaml`, publish the port on an address Jellyfin can reach and set
`BASE_URL` (e.g. `http://docker-host.example:8925`) and the URLs below to match.

### Wiring it into Jellyfin Live TV by hand

1. Dashboard → **Live TV** → Tuner Devices → **+** → **M3U Tuner**. File or URL:
   `http://fireplace:8080/playlist.m3u`. Simultaneous stream limit above 0 (e.g. 4),
   stream sharing on. Save.
2. Dashboard → **Live TV** → TV Guide Data Providers → **+** → **XMLTV**. File or
   URL: `http://fireplace:8080/epg.xml`. Enable it for this tuner only. Save.
3. Dashboard → Scheduled Tasks → **Refresh Guide** → run. The channel appears in
   Live TV under its number with the logo and hourly guide blocks.

## Configuration

Environment variables (in `.env`):

| Variable | Default | Purpose |
|---|---|---|
| `MEDIA_DIR` | `./media` | Host folder mounted read-only at `/media` (compose only) |
| `PLAYLIST` | `/media/playlist.txt` | Concat list from `build-loop.sh`; used when it exists |
| `VIDEO` | `/media/fireplace.mp4` | Single file to loop when there is no playlist |
| `BASE_URL` | `http://fireplace:8080` | How Jellyfin reaches this container |
| `JELLYFIN_NETWORK` | `jellyfin_default` | Existing Docker network that Jellyfin is on (compose only) |
| `HOST_PORT` | `8925` | Port published on `127.0.0.1` (compose only) |
| `CHANNEL_NAME` | `Fireplace` | Channel and guide title |
| `CHANNEL_NUMBER` | `100` | Channel number |
| `CHANNEL_ID` | `fireplace` | XMLTV channel id |
| `GROUP_TITLE` | `Ambience` | M3U group |
| `CHANNEL_CATEGORY` | `Ambience` | XMLTV category |
| `CHANNEL_DESC` | (a fireplace description) | Guide description |
| `ENCODE` | `copy` | `copy` (pre-encoded files) or `live` (libx264 while playing) |
| `LIVE_BITRATE` / `LIVE_FPS` / `LIVE_PRESET` | `6M` / `30` / `veryfast` | `ENCODE=live` settings |
| `TUNER_PATH` | `live.ts` | What the M3U points at: `live.ts` or `live.m3u8` |
| `HLS_TIME` | `4` | Segment length, seconds |
| `GUIDE_DAYS` | `14` | Guide length in days (1 h blocks) |
| `LOGO_AT` | `600,5,0` | Seconds into the video to grab the logo frame (first that works) |
| `PORT` / `HLS_DIR` | `8080` / `/hls` | Listen port and segment directory inside the container |

## Tests

```sh
python3 -m unittest test_fireplace     # offline, no ffmpeg needed
```

## License

MIT, see [LICENSE](LICENSE). The license covers this code only, not any footage you
play with it.
