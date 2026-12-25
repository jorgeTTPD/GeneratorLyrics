#!/usr/bin/env python3
"""Render a Style-1 lyric video (vertical/square glass pill) at any size.

Pipeline: ffmpeg extracts audio + blurred background -> headless Chrome renders
transparent UI frames via CDP -> ffmpeg overlays UI over background + audio.
"""

import argparse, asyncio, base64, copy, glob, json, os, random, shutil, subprocess, sys, tempfile, urllib.request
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


def run(cmd, quiet=True):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-3000:] + "\n")
        raise RuntimeError(f"command failed: {' '.join(map(str, cmd))[:300]}")
    return r


def build_data(project, lang):
    timing = json.loads((project / "timing.json").read_text())
    analysis = json.loads((project / "analysis.json").read_text())
    clip_start = float(timing["meta"].get("clipStart", 0.0))
    rel = copy.deepcopy(timing)
    for sec in rel["sections"]:
        for ln in sec["lines"]:
            ln["start"] = round(ln["start"] - clip_start, 3)
            ln["end"] = round(ln["end"] - clip_start, 3)
            for w in ln.get("words", []):
                w["start"] = round(w["start"] - clip_start, 3)
                w["end"] = round(w["end"] - clip_start, 3)
    if lang != "en":
        for sec in rel["sections"]:
            for ln in sec["lines"]:
                txt = ln.get("translation")
                if not txt:
                    raise RuntimeError(f"line {ln.get('id')} has no translation")
                toks = txt.split()
                ln["text"] = txt
                ln["display_text"] = txt
                weights = [max(1, len(t.strip("¿?¡!,."))) for t in toks]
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
    cover = base64.b64encode((project / "cover.jpg").read_bytes()).decode()
    return {
        "timing": rel,
        "analysis": analysis,
        "coverDataUrl": "data:image/jpeg;base64," + cover,
        "accent1": "#8D899B",
        "accent2": "#8D899B",
    }


def build_html(project, lang, size, work):
    data = build_data(project, lang)
    tpl = (ROOT / "scripts" / "templates" / "style1.html").read_text()
    scale = size / 1080.0
    html = (
        tpl.replace("__DATA__", json.dumps(data, ensure_ascii=False))
        .replace("__SIZE__", str(size))
        .replace("__SCALE__", f"{scale:.6g}")
    )
    # transparent UI variant (background + audio are composited by ffmpeg)
    html = html.replace(
        "background:#000;isolation:isolate;border-radius:0;clip-path:inset(0 0 0 0)",
        "background:transparent;isolation:isolate;border-radius:0;clip-path:inset(0 0 0 0)",
    )
    html = html.replace(
        "html,body{width:%dpx;height:%dpx;overflow:hidden;background:#000}"
        % (size, size),
        "html,body{width:%dpx;height:%dpx;overflow:hidden;background:transparent}"
        % (size, size),
    )
    for s in [
        '<div class="bg" id="bg"></div>',
        '<div class="overlay"></div>',
        '<div class="vignette"></div>',
        '<div class="grain" id="grain"></div>',
    ]:
        assert s in html, s
        html = html.replace(s, s.replace("></div>", ' style="display:none"></div>'))
    path = work / "render.html"
    path.write_text(html)
    return path


async def render_frames(html_path, chrome, width, height, fps, duration, frames_dir):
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
            page["webSocketDebuggerUrl"], max_size=128 * 1024 * 1024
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
                {"color": {"r": 0, "g": 0, "b": 0, "a": 0}},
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
            for i in range(total):
                t = i / fps
                await send(
                    "Runtime.evaluate", {"expression": f"window.__setTime({t:.4f})"}
                )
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
                (frames_dir / f"frame_{i:05d}.png").write_bytes(
                    base64.b64decode(shot["data"])
                )
                if i % 30 == 0 or i == total - 1:
                    print(f"frame {i}/{total}", flush=True)
            return total
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--lang", default="en", choices=["en", "es"])
    ap.add_argument("--size", type=int, default=2160)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--duration", type=float, default=None)
    ap.add_argument("--crf", type=int, default=18)
    ap.add_argument("--preset", default="slow")
    ap.add_argument("--audio-bitrate", default="192k")
    ap.add_argument("--out", required=True)
    ap.add_argument("--chrome", default=None)
    ap.add_argument("--bg", default="square", choices=["square", "video"])
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    project = Path(args.project)
    if not project.is_absolute():
        project = ROOT / project
    timing = json.loads((project / "timing.json").read_text())
    meta = timing["meta"]
    clip_start = float(meta.get("clipStart", 0.0))
    duration = args.duration or float(meta.get("duration", 30.0))
    fade_in = float(meta.get("fadeIn", 0.0) or 0.0)
    fade_out = float(meta.get("fadeOut", 0.0) or 0.0)
    source = project / meta.get("source", "source.webm")
    if not source.exists():
        source = project / "source.webm"
    chrome = find_chrome(args.chrome)

    work = Path(tempfile.mkdtemp(prefix="lyric-render-"))
    print(f"workdir {work}", flush=True)
    html_path = build_html(project, args.lang, args.size, work)
    frames_dir = work / "frames"
    frames_dir.mkdir()

    # audio clip (pcm wav) from source video
    audio_wav = work / "audio.wav"
    run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{clip_start}",
            "-t",
            f"{duration}",
            "-i",
            str(source),
            "-vn",
            "-c:a",
            "pcm_s16le",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(audio_wav),
        ]
    )

    # background: blurred square (square) or the source video at its own aspect (video)
    bg = work / "bg_blur.mp4"
    if args.bg == "video":
        pr = run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=p=0",
                str(source),
            ]
        )
        sw, sh = [int(x) for x in pr.stdout.strip().splitlines()[0].split(",")[:2]]
        out_w = args.size - (args.size % 2)
        out_h = int(round(out_w * sh / sw))
        out_h -= out_h % 2
        S = out_h
        overlay_xy = "(W-w)/2:0"
        vf = f"scale={out_w}:{out_h}:flags=bicubic,setsar=1,format=yuv420p"
    else:
        S = args.size
        out_w = out_h = S
        overlay_xy = "0:0"
        vf = (
            "scale=540:540:force_original_aspect_ratio=increase,"
            "crop=540:540:(in_w-540)/2:(in_h-540)/2,"
            "gblur=sigma=2.5,"
            f"scale={S}:{S}:flags=bicubic,"
            "eq=brightness=-0.12:saturation=0.85,vignette=PI/4,setsar=1,format=yuv420p"
        )
    run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{clip_start}",
            "-t",
            f"{duration}",
            "-i",
            str(source),
            "-vf",
            vf,
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-preset",
            "veryfast",
            str(bg),
        ]
    )

    total = asyncio.run(
        render_frames(html_path, chrome, S, S, args.fps, duration, frames_dir)
    )

    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    vfade = ""
    if fade_in > 0:
        vfade += f",fade=t=in:st=0:d={fade_in:.3f}"
    if fade_out > 0:
        vfade += f",fade=t=out:st={max(0, duration - fade_out):.3f}:d={fade_out:.3f}"
    afade = []
    if fade_in > 0:
        afade.append(f"afade=t=in:st=0:d={fade_in:.3f}")
    if fade_out > 0:
        afade.append(
            f"afade=t=out:st={max(0, duration - fade_out):.3f}:d={fade_out:.3f}"
        )
    cmd = [
        "ffmpeg",
        "-y",
        "-framerate",
        str(args.fps),
        "-i",
        str(frames_dir / "frame_%05d.png"),
        "-i",
        str(bg),
        "-i",
        str(audio_wav),
        "-filter_complex",
        f"[1:v]fps={args.fps},setsar=1[bg];"
        "[0:v]setsar=1[fg];"
        f"[bg][fg]overlay={overlay_xy}:format=auto,format=yuv420p{vfade}[v]",
        "-map",
        "[v]",
        "-map",
        "2:a",
        "-t",
        f"{duration}",
        "-c:v",
        "libx264",
        "-crf",
        str(args.crf),
        "-preset",
        args.preset,
        "-profile:v",
        "high",
        "-c:a",
        "aac",
        "-b:a",
        args.audio_bitrate,
        "-movflags",
        "+faststart",
        str(out),
    ]
    if afade:
        # insert -af before output
        cmd.insert(-1, "-af")
        cmd.insert(-1, ",".join(afade))
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-3000:] + "\n")
        sys.exit(r.returncode)
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
    print(
        f"OK {out} ({total} frames, {out_w}x{out_h}, {args.fps}fps, crf {args.crf})",
        flush=True,
    )


if __name__ == "__main__":
    main()
