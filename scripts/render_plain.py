#!/usr/bin/env python3
"""Render a plain lyric overlay (no glass pill, no blur, no darkening) over a
looping background video, with a trimmed audio segment from the song.

Pipeline: states computed per frame -> headless Chrome renders only unique
transparent overlay states via CDP -> ffmpeg loops the background video and
composites overlay + trimmed audio.
"""

import argparse, asyncio, base64, glob, json, os, random, re, shutil, subprocess, sys, tempfile, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def find_chrome(explicit=None):
    cands = []
    if explicit:
        cands.append(explicit)
    if os.environ.get("CHROME"):
        cands.append(os.environ["CHROME"])
    cands += [
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/home/jorge/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome",
    ]
    cands += sorted(
        glob.glob(
            os.path.expanduser("~/.cache/chrome/**/chrome-headless-shell"),
            recursive=True,
        )
    )
    cands += sorted(
        glob.glob(os.path.expanduser("~/.cache/chrome/**/chrome"), recursive=True)
    )
    for c in cands:
        if c and Path(c).exists():
            return c
    raise RuntimeError("Chrome/Chromium not found (set CHROME env or --chrome)")


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-3000:] + "\n")
        raise RuntimeError(f"command failed: {' '.join(map(str, cmd))[:300]}")
    return r


def font_face_from_style1():
    tpl = (ROOT / "scripts" / "templates" / "style1.html").read_text()
    m = re.search(r"@font-face\{[^}]*\}", tpl)
    if not m:
        raise RuntimeError("@font-face not found in style1.html")
    return m.group(0)


def font_face_from_config(project, timing):
    font = timing.get("meta", {}).get("font")
    if not font:
        return font_face_from_style1()
    faces = []
    for item in font.get("files", []):
        if isinstance(item, str):
            rel, weight, style = item, font.get("weight", "400 700"), "normal"
        else:
            rel, weight = item[0], str(item[1])
            style = item[2] if len(item) > 2 else "normal"
        p = (project / rel).resolve()
        b64 = base64.b64encode(p.read_bytes()).decode()
        faces.append(
            f"@font-face{{font-family:'{font['family']}';font-style:{style};"
            f"font-weight:{weight};src:url(data:font/woff2;base64,{b64}) format('woff2');}}"
        )
    return "\n".join(faces)


def apply_lang(timing, lang):
    if lang == "en":
        return timing
    timing = json.loads(json.dumps(timing))
    for sec in timing.get("sections", []):
        for ln in sec.get("lines", []):
            txt = (ln.get("translation") or "").strip()
            if not txt:
                raise RuntimeError(f"line {ln.get('id')} has no translation")
            toks = txt.split()
            ln["text"] = txt
            weights = [max(1, len(t.lower().strip("¿?¡!,.;:\"'"))) for t in toks]
            total = sum(weights)
            dur = ln["end"] - ln["start"]
            acc = 0.0
            words = []
            for tk, wt in zip(toks, weights):
                s = ln["start"] + dur * acc / total
                acc += wt
                e = ln["start"] + dur * acc / total
                words.append({"t": tk, "start": round(s, 3), "end": round(e, 3)})
            ln["words"] = words
    return timing


def build_html(project, width, height, work, lang="en"):
    timing = apply_lang(json.loads((project / "timing.json").read_text()), lang)
    tpl = (ROOT / "scripts" / "templates" / "plain.html").read_text()
    scale = width / 1080.0
    if abs(scale * 1296 - height) > 1.0:
        raise RuntimeError(
            f"aspect mismatch: width/height must be 1080/1296 (got {width}x{height})"
        )
    font = timing.get("meta", {}).get("font") or {}
    vals = {
        "__FONT_FAMILY__": font.get("family", "Space Grotesk"),
        "__ACT_SIZE__": font.get("activeSize", "52px"),
        "__ACT_WEIGHT__": str(font.get("activeWeight", 700)),
        "__ACT_LS__": font.get("activeLetterSpacing", "-0.4px"),
        "__ACT_LH__": str(font.get("activeLineHeight", 1.16)),
        "__ACT_MIN_H__": font.get("activeMinHeight", "134px"),
        "__SIDE_SIZE__": font.get("sideSize", "30px"),
        "__SIDE_WEIGHT__": str(font.get("sideWeight", 500)),
        "__SIDE_LH__": str(font.get("sideLineHeight", 1.25)),
        "__GAP__": font.get("gap", "20px"),
    }
    data = {"timing": timing}
    html = tpl.replace("__FONT_FACE__", font_face_from_config(project, timing))
    for k, v in vals.items():
        html = html.replace(k, v)
    html = (
        html.replace("__DATA__", json.dumps(data, ensure_ascii=False))
        .replace("__W__", str(width))
        .replace("__H__", str(height))
        .replace("__SCALE__", f"{scale:.6g}")
    )
    path = work / "render.html"
    path.write_text(html)
    return path


def line_state(timing, t):
    lines = []
    for sec in timing.get("sections", []):
        lines.extend(sec.get("lines", []))
    if not lines:
        return (-1, "", "", "")
    idx = -1
    for i, l in enumerate(lines):
        if l["start"] <= t <= l["end"]:
            idx = i
            break
    if idx == -1:
        for i, l in enumerate(lines):
            if t >= l["start"]:
                idx = i
    if idx == -1 and t < lines[0]["start"]:
        idx = 0
    line = lines[idx]
    in_window = t >= (line["start"] - 0.05) and t <= (line["end"] + 0.5)
    if in_window:
        words = line.get("words") or [
            {"t": w, "start": line["start"], "end": line["end"]}
            for w in line["text"].split()
        ]
        done = []
        for w in words:
            if t >= w["end"]:
                done.append(1)
            elif t >= w["start"]:
                p = (t - w["start"]) / max(0.001, w["end"] - w["start"])
                done.append(1 if p > 0.15 else 0)
            else:
                done.append(0)
        prev = lines[idx - 1]["text"] if idx > 0 else ""
        nxt = lines[idx + 1]["text"] if idx < len(lines) - 1 else ""
        return (idx, prev, nxt, "".join(str(d) for d in done))
    upcoming = next((l["text"] for l in lines if l["start"] > t), "")
    prev = line["text"] if t > line["end"] else ""
    return (-1, prev, upcoming, "")


async def render_states(html_path, chrome, width, height, fps, duration, states_dir):
    import websockets

    port = 9300 + random.randint(0, 500)
    proc = subprocess.Popen(
        [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            f"--remote-debugging-port={port}",
            f"--window-size={width},{height}",
            "--hide-scrollbars",
            "--force-device-scale-factor=1",
            "--allow-file-access-from-files",
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/json/version", timeout=1
                ).read()
                break
            except Exception:
                await asyncio.sleep(0.2)
        else:
            raise RuntimeError("Chrome devtools not ready")
        targets = json.loads(
            urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2).read()
        )
        page = next(t for t in targets if t.get("type") == "page")
        async with websockets.connect(
            page["webSocketDebuggerUrl"], max_size=256 * 1024 * 1024
        ) as ws:
            msg_id = 0

            async def send(method, params=None):
                nonlocal msg_id
                msg_id += 1
                mid = msg_id
                payload = {"id": mid, "method": method}
                if params is not None:
                    payload["params"] = params
                await ws.send(json.dumps(payload))
                while True:
                    msg = json.loads(await ws.recv())
                    if msg.get("id") == mid:
                        if "error" in msg:
                            raise RuntimeError(f"{method}: {msg['error']}")
                        return msg.get("result", {})

            await send("Page.enable")
            await send("Runtime.enable")
            await send(
                "Emulation.setDeviceMetricsOverride",
                {
                    "width": width,
                    "height": height,
                    "deviceScaleFactor": 1,
                    "mobile": False,
                },
            )
            await send(
                "Emulation.setDefaultBackgroundColorOverride",
                {
                    "color": {"r": 0, "g": 0, "b": 0, "a": 0},
                },
            )
            await send("Page.navigate", {"url": html_path.as_uri()})
            for _ in range(150):
                r = await send(
                    "Runtime.evaluate",
                    {"expression": "window.__ready === true", "returnByValue": True},
                )
                if r.get("result", {}).get("value") is True:
                    break
                await asyncio.sleep(0.1)
            else:
                raise RuntimeError("page not ready")

            total = int(round(duration * fps))
            state_to_file = {}
            frame_states = []
            for i in range(total):
                t = i / fps
                r = await send(
                    "Runtime.evaluate",
                    {
                        "expression": f"JSON.stringify((()=>{{window.__setTime({t:.4f});return [document.getElementById('prevLine').textContent,document.getElementById('activeLine').innerHTML,document.getElementById('nextLine').textContent];}})())",
                        "returnByValue": True,
                    },
                )
                key = r["result"]["value"]
                frame_states.append(key)
                if key in state_to_file:
                    continue
                await send(
                    "Runtime.evaluate",
                    {
                        "expression": "new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))",
                        "awaitPromise": True,
                    },
                )
                shot = await send(
                    "Page.captureScreenshot",
                    {
                        "format": "png",
                        "fromSurface": True,
                        "captureBeyondViewport": False,
                        "optimizeForSpeed": True,
                    },
                )
                fn = states_dir / f"state_{len(state_to_file):04d}.png"
                fn.write_bytes(base64.b64decode(shot["data"]))
                state_to_file[key] = fn
                if len(state_to_file) % 20 == 0 or len(state_to_file) == 1:
                    print(f"state {len(state_to_file)} rendered", flush=True)
            for i, key in enumerate(frame_states):
                dst = states_dir / f"frame_{i:05d}.png"
                if dst.exists() or dst.is_symlink():
                    dst.unlink()
                dst.symlink_to(state_to_file[key])
            print(f"frames {total}, unique states {len(state_to_file)}", flush=True)
            return total, len(state_to_file)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--width", type=int, default=3780)
    ap.add_argument("--height", type=int, default=4536)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--duration", type=float, default=None)
    ap.add_argument("--crf", type=int, default=17)
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--audio-bitrate", default="256k")
    ap.add_argument("--chunk-seconds", type=float, default=6.0)
    ap.add_argument("--lang", default="en", choices=["en", "es"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--chrome", default=None)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    project = Path(args.project)
    if not project.is_absolute():
        project = ROOT / project
    timing = json.loads((project / "timing.json").read_text())
    meta = timing["meta"]
    clip_start = float(meta.get("clipStart", 0.0))
    duration = args.duration or float(meta.get("duration", 30.0))
    fade_in = float(meta.get("fadeIn", 0.04))
    fade_out = float(meta.get("fadeOut", 0.35))
    bg_src = Path(meta.get("background", ""))
    if not bg_src.is_absolute():
        bg_src = project / bg_src
    if not bg_src.exists():
        raise RuntimeError(f"background not found: {bg_src}")
    audio_src = Path(meta.get("audioSource", ""))
    if not audio_src.is_absolute():
        audio_src = project / audio_src
    if not audio_src.exists():
        raise RuntimeError(f"audio source not found: {audio_src}")

    chrome = find_chrome(args.chrome)
    work = Path(tempfile.mkdtemp(prefix="lyric-plain-"))
    print(f"workdir {work}", flush=True)
    html_path = build_html(project, args.width, args.height, work, args.lang)
    states_dir = work / "states"
    states_dir.mkdir()

    total, nstates = asyncio.run(
        render_states(
            html_path, chrome, args.width, args.height, args.fps, duration, states_dir
        )
    )

    audio_wav = work / "audio.wav"
    af = f"afade=t=in:st=0:d={fade_in},afade=t=out:st={max(0.0, duration - fade_out):.3f}:d={fade_out}"
    run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{clip_start}",
            "-t",
            f"{duration}",
            "-i",
            str(audio_src),
            "-vn",
            "-af",
            af,
            "-c:a",
            "pcm_s16le",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(audio_wav),
        ]
    )

    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    W, H = args.width, args.height
    chunk_frames = int(args.chunk_seconds * args.fps)
    chunks = []
    for c, start_frame in enumerate(range(0, total, chunk_frames)):
        nframes = min(chunk_frames, total - start_frame)
        start_t = start_frame / args.fps
        chunk_out = work / f"chunk_{c:03d}.mp4"
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-ss",
            f"{start_t:.4f}",
            "-stream_loop",
            "-1",
            "-i",
            str(bg_src),
            "-framerate",
            str(args.fps),
            "-start_number",
            str(start_frame),
            "-i",
            str(states_dir / "frame_%05d.png"),
            "-filter_complex_threads",
            "1",
            "-filter_complex",
            f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={args.fps},setsar=1[bg];"
            "[1:v]format=rgba[fg];"
            "[bg][fg]overlay=0:0:format=auto,format=yuv420p[v]",
            "-map",
            "[v]",
            "-frames:v",
            str(nframes),
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            str(args.crf),
            "-preset",
            args.preset,
            "-threads",
            "3",
            "-x264-params",
            "rc-lookahead=12:sync-lookahead=0",
            "-profile:v",
            "high",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(args.fps),
            "-video_track_timescale",
            "30000",
            str(chunk_out),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            sys.stderr.write(r.stderr[-3000:] + "\n")
            sys.exit(r.returncode)
        chunks.append(chunk_out)
        print(
            f"chunk {c + 1}/{(total + chunk_frames - 1) // chunk_frames} done",
            flush=True,
        )

    list_file = work / "chunks.txt"
    list_file.write_text("".join(f"file '{p}'\n" for p in chunks))
    video_only = work / "video_only.mp4"
    run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-c",
            "copy",
            str(video_only),
        ]
    )

    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(video_only),
            "-i",
            str(audio_wav),
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            args.audio_bitrate,
            "-t",
            f"{duration}",
            "-movflags",
            "+faststart",
            str(out),
        ]
    )
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
    print(
        f"OK {out} ({total} frames, {nstates} states, {W}x{H}, {args.fps}fps, crf {args.crf})",
        flush=True,
    )


if __name__ == "__main__":
    main()
