#!/usr/bin/env python3
import argparse, asyncio, base64, json, os, subprocess, sys, tempfile, time, wave
from pathlib import Path

HTML_TEMPLATE = r"""<!doctype html>
<html><head><meta charset="utf-8"/>
<style>
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:__W__px;height:__H__px;overflow:hidden;background:#000}
body{font-family:Inter,"Noto Sans",system-ui,-apple-system,sans-serif;color:#fff;width:__W__px;height:__H__px}
.frame{position:relative;width:1080px;height:1080px;background:#000;overflow:hidden;transform:scale(__SCALE__);transform-origin:top left}
.glow{display:none}
.content{position:relative;z-index:2;display:grid;grid-template-columns:360px 1fr;grid-template-rows:1fr auto;gap:28px;height:100%;padding:56px 56px 0 56px}
.meta{display:flex;flex-direction:column;justify-content:flex-start;padding-top:40px;gap:26px}
.cover{width:300px;height:300px;border-radius:18px;background:linear-gradient(135deg,#3a1c71 0%,#d76d77 50%,#ffaf7b 100%);box-shadow:0 18px 50px rgba(0,0,0,.55);display:flex;align-items:flex-end;justify-content:flex-start;padding:22px;position:relative;overflow:hidden;background-size:cover;background-position:center}
.cover::after{content:"";position:absolute;inset:0;background:radial-gradient(circle at 30% 30%,rgba(255,255,255,.25),transparent 55%)}
.cover-label{position:relative;z-index:1;font-size:14px;font-weight:700;letter-spacing:2px;opacity:.9}
.track-info{padding-left:4px}
.track-title{font-size:34px;font-weight:800;line-height:1.15;letter-spacing:-.5px;margin-bottom:10px}
.track-artist{font-size:20px;font-weight:500;color:rgba(255,255,255,.72);margin-bottom:6px}
.track-album{font-size:14px;font-weight:500;color:rgba(255,255,255,.42);letter-spacing:.5px;text-transform:uppercase}
.badge{display:inline-flex;align-items:center;gap:8px;margin-top:28px;padding:8px 14px;border-radius:999px;background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.08);font-size:12px;font-weight:600;color:rgba(255,255,255,.7);width:fit-content}
.dot{width:7px;height:7px;border-radius:50%;background:#1ed760;box-shadow:0 0 10px #1ed760}
.lyrics-wrap{display:flex;align-items:center;justify-content:center;padding:10px 0 10px 10px}
.glass{width:100%;min-height:620px;padding:52px 48px;border-radius:28px;background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.14);box-shadow:0 20px 70px rgba(0,0,0,.35),inset 0 1px 0 rgba(255,255,255,.18);backdrop-filter:blur(18px) saturate(120%);-webkit-backdrop-filter:blur(18px) saturate(120%);display:flex;flex-direction:column;justify-content:center;gap:28px}
.line.prev,.line.next{font-size:28px;font-weight:700;color:rgba(255,255,255,.26);line-height:1.25;min-height:1.2em}
.line.active .original{font-size:50px;font-weight:800;line-height:1.18;letter-spacing:-.5px;margin-bottom:14px;min-height:1.2em}
.word{transition:color .06s linear}
.word.done{color:#ffffff}
.word.todo{color:rgba(255,255,255,.32)}
.line.active .translation{font-size:24px;font-weight:500;color:rgba(255,255,255,.58);line-height:1.35;font-style:italic;min-height:1.2em}
.bottom{grid-column:1/-1;display:flex;flex-direction:column;gap:14px;padding-bottom:0}
.spectrum{height:86px;display:flex;align-items:flex-end;gap:5px;padding:0 4px;opacity:.95}
.bar{flex:1;min-width:6px;border-radius:6px 6px 2px 2px;background:linear-gradient(180deg,#c7a6ff 0%,#7c4dff 45%,#3dd6ff 100%);box-shadow:0 0 14px rgba(124,77,255,.35);height:4px;transition:height .05s linear}
.progress-track{width:100%;height:4px;background:rgba(255,255,255,.12);border-radius:999px;overflow:hidden}
.progress-fill{width:0%;height:100%;background:linear-gradient(90deg,#7c4dff,#3dd6ff);border-radius:999px}
.time{display:flex;justify-content:space-between;font-size:12px;color:rgba(255,255,255,.4);font-variant-numeric:tabular-nums;padding-bottom:18px;margin-top:-6px}
</style></head>
<body>
<div class="frame">
  <div class="glow a" id="ga"></div>
  <div class="glow b" id="gb"></div>
  <div class="glow c" id="gc"></div>
  <div class="content">
    <div class="meta">
      <div class="cover" id="cover"><div class="cover-label" id="coverLabel">COVER</div></div>
      <div class="track-info">
        <div class="track-title" id="title"></div>
        <div class="track-artist" id="artist"></div>
        <div class="track-album" id="album"></div>
        <div class="badge"><span class="dot"></span>LYRIC VIDEO</div>
      </div>
    </div>
    <div class="lyrics-wrap"><div class="glass">
      <div class="line prev" id="prevLine"></div>
      <div class="line active">
        <div class="original" id="activeLine"></div>
        <div class="translation" id="translation"></div>
      </div>
      <div class="line next" id="nextLine"></div>
    </div></div>
    <div class="bottom">
      <div class="spectrum" id="spectrum"></div>
      <div class="progress-track"><div class="progress-fill" id="pfill"></div></div>
      <div class="time"><span id="tcur">0:00</span><span id="tdur">0:00</span></div>
    </div>
  </div>
</div>
<script>
const DATA = __DATA__;
const timing = DATA.timing;
const analysis = DATA.analysis || {energy:[], bands:[], fps:30};
const meta = timing.meta || {};
const lines = [];
(timing.sections||[]).forEach(s => (s.lines||[]).forEach(l => lines.push(l)));

document.getElementById('title').textContent = meta.title || '';
document.getElementById('artist').textContent = meta.artist || '';
document.getElementById('album').textContent = meta.album || '';
document.getElementById('tdur').textContent = fmt(meta.duration||0);
if (DATA.coverDataUrl) {
  const c = document.getElementById('cover');
  c.style.backgroundImage = `url(${DATA.coverDataUrl})`;
  document.getElementById('coverLabel').style.display='none';
}
const spec = document.getElementById('spectrum');
const barCount = (DATA.theme && DATA.theme.bars) || 48;
const barEls = [];
for(let i=0;i<barCount;i++){const b=document.createElement('div');b.className='bar';spec.appendChild(b);barEls.push(b);}

function fmt(s){s=Math.max(0,Math.floor(s));const m=Math.floor(s/60);const ss=String(s%60).padStart(2,'0');return m+':'+ss;}
function findLineIndex(t){
  let idx = -1;
  for(let i=0;i<lines.length;i++){ if(t >= lines[i].start && t <= lines[i].end){ idx=i; break; } }
  if(idx===-1){ for(let i=0;i<lines.length;i++){ if(t >= lines[i].start) idx=i; } }
  // if before first line
  if(idx===-1 && lines.length && t < lines[0].start) idx = 0;
  return idx;
}
function renderWords(line, t){
  const el = document.getElementById('activeLine');
  el.innerHTML = '';
  if(!line){ el.textContent=''; return; }
  const words = line.words && line.words.length ? line.words : (line.text||'').split(/\s+/).map(w=>({t:w,start:line.start,end:line.end}));
  words.forEach((w,i)=>{
    const span=document.createElement('span');
    span.className='word ' + (t >= (w.end||w.start) ? 'done' : 'todo');
    // partial fill feel: if inside word, make it done when past midpoint
    if(t >= (w.start||0) && t < (w.end||0)){
      const p = ((t - w.start) / Math.max(0.001,(w.end-w.start)));
      span.className='word ' + (p>0.15 ? 'done':'todo');
    }
    span.textContent = (w.t || w.text || '');
    el.appendChild(span);
    if(i<words.length-1) el.appendChild(document.createTextNode(' '));
  });
}
function setBars(t){
  const fps = analysis.fps || 30;
  const idx = Math.min((analysis.bands||[]).length-1, Math.max(0, Math.floor(t*fps)));
  const frameBands = (analysis.bands||[])[idx] || [];
  for(let i=0;i<barEls.length;i++){
    const v = frameBands[i] !== undefined ? frameBands[i] : 0;
    const h = Math.max(4, Math.round(v * 86));
    barEls[i].style.height = h+'px';
    barEls[i].style.opacity = String(0.45 + v*0.55);
  }
  // reactive glow
  const eIdx = Math.min((analysis.energy||[]).length-1, Math.max(0, Math.floor(t*fps)));
  const e = (analysis.energy||[])[eIdx] || 0;
  const s = 0.9 + e*0.25;
  document.getElementById('ga').style.opacity = String(0.25 + e*0.35);
  document.getElementById('gb').style.opacity = String(0.15 + e*0.25);
  document.getElementById('gc').style.opacity = String(0.12 + e*0.22);
  document.getElementById('ga').style.transform = `scale(${s})`;
  document.getElementById('gb').style.transform = `scale(${0.95 + e*0.2})`;
}

window.__setTime = function(t){
  const dur = meta.duration || 30;
  const idx = findLineIndex(t);
  const line = idx>=0 ? lines[idx] : null;
  const prev = (idx>0) ? lines[idx-1] : null;
  const next = (idx>=0 && idx < lines.length-1) ? lines[idx+1] : null;
  // show current line only when within its window (or a bit before)
  const inWindow = line && t >= (line.start - 0.3) && t <= (line.end + 0.4);
  document.getElementById('prevLine').textContent = (inWindow && prev) ? prev.text : (!inWindow && line && t < line.start ? '' : (prev?prev.text:''));
  if(inWindow){
    renderWords(line, t);
    document.getElementById('translation').textContent = line.translation || '';
    document.getElementById('nextLine').textContent = next ? next.text : '';
  } else {
    // between lines: show next as upcoming
    document.getElementById('activeLine').innerHTML = '';
    document.getElementById('translation').textContent = '';
    const upcoming = lines.find(l => l.start > t);
    document.getElementById('prevLine').textContent = (line && t > line.end) ? line.text : '';
    document.getElementById('nextLine').textContent = upcoming ? upcoming.text : '';
  }
  const prog = Math.max(0, Math.min(1, t / Math.max(0.001,dur)));
  document.getElementById('pfill').style.width = (prog*100)+'%';
  document.getElementById('tcur').textContent = fmt(t);
  setBars(t);
  return true;
};
window.__setTime(0);
window.__ready = true;
</script>
</body></html>
"""

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--timing', required=True)
    ap.add_argument('--analysis')
    ap.add_argument('--audio')
    ap.add_argument('--cover')
    ap.add_argument('--out', required=True)
    ap.add_argument('--fps', type=int, default=15)
    ap.add_argument('--width', type=int, default=1080)
    ap.add_argument('--height', type=int, default=1080)
    ap.add_argument('--duration', type=float, default=None)
    ap.add_argument('--chrome', default='/home/jorge/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome')
    ap.add_argument('--crf', type=int, default=28)
    ap.add_argument('--preset', default='veryfast')
    args = ap.parse_args()

    timing = json.loads(Path(args.timing).read_text())
    analysis = json.loads(Path(args.analysis).read_text()) if args.analysis and Path(args.analysis).exists() else {"fps":30,"energy":[],"bands":[]}
    cover_data_url = ''
    if args.cover and Path(args.cover).exists():
        import mimetypes
        mime = mimetypes.guess_type(args.cover)[0] or 'image/jpeg'
        b = base64.b64encode(Path(args.cover).read_bytes()).decode()
        cover_data_url = f'data:{mime};base64,{b}'

    duration = args.duration or float(timing.get('meta',{}).get('duration', 30))
    data = {"timing": timing, "analysis": analysis, "coverDataUrl": cover_data_url, "theme": {"bars": 48}}
    scale = args.width / 1080
    html = HTML_TEMPLATE.replace('__DATA__', json.dumps(data, ensure_ascii=False)).replace('__W__', str(args.width)).replace('__H__', str(args.height)).replace('__SCALE__', str(scale))

    work = Path(tempfile.mkdtemp(prefix='lyric-render-'))
    html_path = work / 'render.html'
    html_path.write_text(html, encoding='utf-8')
    frames_dir = work / 'frames'
    frames_dir.mkdir()

    # launch chrome
    port = 9224
    proc = subprocess.Popen([
        args.chrome, '--headless=new', '--disable-gpu', '--no-sandbox',
        f'--remote-debugging-port={port}', f'--window-size={args.width},{args.height}',
        '--hide-scrollbars', '--run-all-compositor-stages-before-draw',
        '--disable-background-timer-throttling', '--disable-backgrounding-occluded-windows',
        'about:blank'
    ], stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    async def run():
        import websockets, urllib.request
        # wait for devtools
        for _ in range(50):
            try:
                urllib.request.urlopen(f'http://127.0.0.1:{port}/json/version', timeout=1).read()
                break
            except Exception:
                await asyncio.sleep(0.2)
        else:
            raise RuntimeError('Chrome devtools not ready')

        targets = json.loads(urllib.request.urlopen(f'http://127.0.0.1:{port}/json', timeout=2).read())
        ws_url = targets[0]['webSocketDebuggerUrl']
        async with websockets.connect(ws_url, max_size=50*1024*1024) as ws:
            msg_id = 0
            async def send(method, params=None, sessionId=None):
                nonlocal msg_id
                msg_id += 1
                payload = {'id': msg_id, 'method': method}
                if params is not None: payload['params'] = params
                if sessionId is not None: payload['sessionId'] = sessionId
                await ws.send(json.dumps(payload))
                while True:
                    raw = await ws.recv()
                    msg = json.loads(raw)
                    if msg.get('id') == msg_id:
                        return msg
            await send('Page.enable')
            await send('Page.navigate', {'url': html_path.as_uri()})
            await asyncio.sleep(1.0)
            await send('Emulation.setDeviceMetricsOverride', {
                'width': args.width, 'height': args.height, 'deviceScaleFactor': 1, 'mobile': False
            })

            total = int(duration * args.fps)
            for i in range(total):
                t = i / args.fps
                await send('Runtime.evaluate', {'expression': f'window.__setTime({t:.4f})', 'awaitPromise': False})
                shot = await send('Page.captureScreenshot', {'format': 'png'})
                data = shot['result']['data']
                (frames_dir / f'frame_{i:05d}.png').write_bytes(base64.b64decode(data))
                if i % 30 == 0:
                    print(f'frame {i}/{total} t={t:.2f}s', flush=True)
            return total

    try:
        total = asyncio.run(run())
    finally:
        proc.terminate()
        try: proc.wait(timeout=3)
        except: proc.kill()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ['ffmpeg','-y','-framerate',str(args.fps),'-i',str(frames_dir/'frame_%05d.png')]
    if args.audio and Path(args.audio).exists():
        cmd += ['-i', args.audio, '-t', str(duration)]
    vf = f"scale={args.width}:{args.height}:flags=lanczos,format=yuv420p"
    cmd += ['-vf', vf, '-c:v','libx264','-crf',str(args.crf),'-preset',args.preset]
    if args.audio and Path(args.audio).exists():
        cmd += ['-c:a','aac','-b:a','128k','-shortest']
    cmd += ['-movflags','+faststart', str(out)]
    print('running ffmpeg...', flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stderr[-2000:])
        sys.exit(r.returncode)
    print(f'OK {out} ({total} frames)')

if __name__ == '__main__':
    main()
