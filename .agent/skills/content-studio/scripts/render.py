"""AI Content Studio - FFmpeg rendering, audio synthesis, subtitles and technical QA (Windows PC).

All commands run with cwd = the working folder so filter arguments use plain
relative file names (no Windows drive-letter escaping in filter graphs).

Rendering standards (EDITORIAL_RULES 21-25, docs/content-studio/RENDER_STANDARDS.md):
- Motion: every still gets a slow Ken Burns move (push, pull or pan). An animation that ends before its
  beat is followed by a camera move on its last frame, never a frozen clone.
- Transitions: 0.4 s crossfades between beats, synchronised with the narration boundaries (no dip to black).
- Subtitles: one burned-in layer, at most two lines of 24 characters, inside the Shorts safe area.
  Viewer-controlled YouTube CC is handled by the separate SRT file.
- Text: one overlay element at a time (one label or one key fact). No stacked information cards.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import config

W, H, FPS = 1080, 1920, 30
SW, SH = 1350, 2400                 # 1.25x headroom for Ken Burns moves (even sizes for yuv420p)

# Supported frames. 9:16 is the Shorts frame; 16:9 is the long-form frame. Sizes for text scale with the frame.
FORMATS = {
    '9:16': {'w': 1080, 'h': 1920, 'vertical': True, 'sub_font': 60, 'line_chars': 24, 'sub_margin_v': 520,
             'overlay_y': 200, 'thumb': (1080, 1920)},
    '16:9': {'w': 1920, 'h': 1080, 'vertical': False, 'sub_font': 42, 'line_chars': 44, 'sub_margin_v': 90,
             'overlay_y': 90, 'thumb': (1280, 720)},
}


def _apply(fmt: dict) -> None:
    global W, H, SW, SH, SUB_FONT, LINE_CHARS, SUB_MARGIN_V, OVERLAY_Y, ACTIVE
    W, H = fmt['w'], fmt['h']
    SW, SH = int(W * 1.25) // 2 * 2, int(H * 1.25) // 2 * 2
    SUB_FONT, LINE_CHARS, SUB_MARGIN_V = fmt['sub_font'], fmt['line_chars'], fmt['sub_margin_v']
    OVERLAY_Y = fmt['overlay_y']
    ACTIVE = fmt


from contextlib import contextmanager  # noqa: E402


@contextmanager
def frame(aspect: str):
    """Render inside one frame format, then restore the previous one (no leakage between long-form and Shorts)."""
    if aspect not in FORMATS:
        raise RenderError(f'unknown aspect {aspect}; supported: {", ".join(FORMATS)}')
    prev = dict(ACTIVE)
    _apply(FORMATS[aspect])
    try:
        yield FORMATS[aspect]
    finally:
        _apply(prev)


ACTIVE = dict(FORMATS['9:16'])
ZOOM_MAX = 1.10                     # maximum push/pull, kept subtle
ANIM_MAX_SLOWDOWN = 1.25            # an animation may be slowed by at most 25% to fill its beat
XFADE = 0.40                        # crossfade between beats (seconds)
FADE_IN = 0.50                      # from black at the very start
STYLES = ('push', 'pan_lr', 'pull', 'drift_up', 'pan_rl')
LINE_CHARS = 24                     # subtitle line length (characters)
SUB_LINES = 2                       # maximum subtitle lines on screen at once
SUB_FONT = 60
SUB_MARGIN_V = 520                  # clear of the bottom YouTube UI (Shorts safe area)
SUB_MIN_S_RULE = 0.8                # shortest on-screen subtitle event (seconds); QA uses the same value
OVERLAY_Y = 200                     # the single text overlay (label or key fact), below the top UI


class RenderError(Exception):
    pass


def ffmpeg_bin() -> str:
    return config.get('FFMPEG_PATH') or 'ffmpeg'


def ffprobe_bin() -> str:
    ff = Path(ffmpeg_bin())
    cand = ff.with_name(ff.name.replace('ffmpeg', 'ffprobe'))
    return str(cand) if cand.exists() else 'ffprobe'


def run(args: list, cwd: Path, timeout=3600) -> str:
    p = subprocess.run([ffmpeg_bin(), '-hide_banner', '-y', *map(str, args)], cwd=str(cwd),
                       capture_output=True, text=True, timeout=timeout, encoding='utf-8', errors='replace')
    if p.returncode != 0:
        raise RenderError(p.stderr[-1500:])
    return p.stderr


def probe(path: Path) -> dict:
    p = subprocess.run([ffprobe_bin(), '-v', 'error', '-print_format', 'json', '-show_format', '-show_streams', str(path)],
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise RenderError(p.stderr[-500:])
    return json.loads(p.stdout)


def duration(path: Path) -> float:
    return float(probe(path)['format']['duration'])


# ── narration ────────────────────────────────────────────────────────────
def concat_narration(parts: list[Path], out: Path, *, gap=0.30, tail=1.5) -> list[tuple[float, float]]:
    """Join per-paragraph audio with short pauses; returns (start, end) per paragraph."""
    cwd = out.parent
    spans, t, inputs, filt = [], 0.0, [], []
    for i, p in enumerate(parts):
        d = duration(p)
        spans.append((round(t, 3), round(t + d, 3)))
        t += d + gap
        inputs += ['-i', p.name if p.parent == cwd else str(p)]
        filt.append(f'[{i}:a]aresample=48000,aformat=channel_layouts=mono,apad=pad_dur={gap if i < len(parts) - 1 else tail}[a{i}]')
    filt.append(''.join(f'[a{i}]' for i in range(len(parts))) + f'concat=n={len(parts)}:v=0:a=1[out]')
    run([*inputs, '-filter_complex', ';'.join(filt), '-map', '[out]', '-c:a', 'pcm_s16le', out.name], cwd)
    return spans


# ── original synthesized music + SFX (no licence needed) ─────────────────
def synth_music(seconds: float, out: Path) -> None:
    """Low cinematic drone + soft desert wind: generated from oscillators and filtered noise."""
    s = f'{seconds:.2f}'
    graph = (f'sine=f=55:d={s}[a];sine=f=82.41:d={s}[b];sine=f=110:d={s}[c];'
             f'anoisesrc=d={s}:c=pink:a=0.35,lowpass=f=700,highpass=f=120,'
             f'volume=\'0.6+0.4*sin(2*PI*t/7)\':eval=frame[n];'
             f'[a]volume=0.5[a2];[b]volume=0.32,tremolo=f=0.15:d=0.4[b2];[c]volume=0.16,tremolo=f=0.11:d=0.5[c2];'
             f'[a2][b2][c2][n]amix=inputs=4:normalize=0,lowpass=f=2400,'
             f'afade=t=in:d=2,afade=t=out:st={max(0.0, seconds - 2.5):.2f}:d=2.5,volume=0.9[out]')
    run(['-filter_complex', graph, '-map', '[out]', '-ar', '48000', '-ac', '2', out.name], out.parent)


def synth_whoosh(out: Path) -> None:
    graph = ('anoisesrc=d=1.4:c=white:a=0.8,bandpass=f=900:w=1.2,'
             "volume='if(lt(t,0.7),t/0.7,(1.4-t)/0.7)':eval=frame,lowpass=f=3500,afade=t=out:st=1.1:d=0.3[out]")
    run(['-filter_complex', graph, '-map', '[out]', '-ar', '48000', '-ac', '2', out.name], out.parent)


def synth_clang(out: Path) -> None:
    graph = ('sine=f=523:d=1.8[a];sine=f=1318:d=1.8[b];sine=f=2093:d=1.8[c];'
             '[a][b][c]amix=inputs=3:normalize=0,volume=\'exp(-3.2*t)\':eval=frame,'
             'aecho=0.8:0.6:60|130:0.35|0.2,afade=t=out:st=1.4:d=0.4[out]')
    run(['-filter_complex', graph, '-map', '[out]', '-ar', '48000', '-ac', '2', out.name], out.parent)


# ── visuals: motion ──────────────────────────────────────────────────────
def style_for(index: int) -> str:
    """Rotate the Ken Burns moves so neighbouring beats do not repeat the same motion."""
    return STYLES[index % len(STYLES)]


def kenburns_expr(frames: int, style: str) -> str:
    """zoompan expression for one still. Input must be SW x SH. Moves are slow and capped at ZOOM_MAX."""
    n = max(2, frames)
    step = (ZOOM_MAX - 1.0) / n
    center_x, center_y = 'iw/2-(iw/zoom/2)', 'ih/2-(ih/zoom/2)'
    if style == 'push':
        z, x, y = f'min(zoom+{step:.7f},{ZOOM_MAX})', center_x, center_y
    elif style == 'pull':
        z, x, y = f'if(eq(on,1),{ZOOM_MAX},max(zoom-{step:.7f},1.0))', center_x, center_y
    elif style == 'pan_lr':
        z, x, y = '1.08', f'(iw-iw/zoom)*on/{n}', center_y
    elif style == 'pan_rl':
        z, x, y = '1.08', f'(iw-iw/zoom)*(1-on/{n})', center_y
    elif style == 'drift_up':
        z, x, y = '1.08', center_x, f'(ih-ih/zoom)*(1-on/{n})'
    else:
        raise RenderError(f'unknown camera move: {style}')
    return f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps={FPS}"


def still_chain(seconds: float, style: str, overlays: str = '') -> str:
    frames = max(1, round(seconds * FPS))
    return (f'scale={SW}:{SH}:force_original_aspect_ratio=increase,crop={SW}:{SH},'
            f'{kenburns_expr(frames, style)}{overlays},setsar=1,format=yuv420p')


_CODEC = ['-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-an']


def image_clip(img: Path, seconds: float, out: Path, *, style: str = 'push', label=None, card=None) -> None:
    frames = max(1, round(seconds * FPS))
    vf = still_chain(seconds, style, overlay_filters(out.parent, out.stem, label=label, card=card))
    run(['-i', img.name if img.parent == out.parent else str(img), '-vf', vf, '-frames:v', frames, *_CODEC, out.name],
        out.parent)


def video_clip(src: Path, seconds: float, out: Path, *, style: str = 'push', label=None, card=None) -> None:
    """Fit an animation to its beat without freezing it. The animation plays at up to ANIM_MAX_SLOWDOWN
    speed, then (if it ends early) a slow camera move continues on its last frame."""
    d = duration(src)
    k = min(max(seconds / d, 1.0), ANIM_MAX_SLOWDOWN)
    anim = min(seconds, d * k)
    tail = seconds - anim
    ov = overlay_filters(out.parent, out.stem, label=label, card=card)
    src_arg = src.name if src.parent == out.parent else str(src)
    anim_chain = (f'setpts={k:.4f}*PTS,scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={FPS},'
                  f'trim=duration={anim:.3f},setpts=PTS-STARTPTS')
    if tail < 0.05:
        run(['-i', src_arg, '-vf', f'{anim_chain}{ov},setsar=1,format=yuv420p', '-t', f'{seconds:.3f}', *_CODEC, out.name],
            out.parent)
        return
    last = out.parent / f'{out.stem}_last.png'
    run(['-sseof', '-0.2', '-i', src_arg, '-frames:v', '1', last.name], out.parent)
    graph = (f'[0:v]{anim_chain}[a];[1:v]{still_chain(tail, style)}[b];'
             f'[a][b]concat=n=2:v=1:a=0{ov},setsar=1,format=yuv420p[v]')
    run(['-i', src_arg, '-i', last.name, '-filter_complex', graph, '-map', '[v]', '-t', f'{seconds:.3f}', *_CODEC, out.name],
        out.parent)
    last.unlink(missing_ok=True)


# ── overlays: one text element at a time ─────────────────────────────────
def _txt(cwd: Path, name: str, text: str) -> str:
    """Write overlay text to a file (drawtext textfile=) so no escaping of : ' % is needed."""
    f = cwd / name
    f.write_text(text, encoding='utf-8')
    return f.name


def overlay_lines(label: str | None, card: str | None) -> list[tuple[str, int]]:
    """The single text element: an optional disclosure line (small) above one key fact (large).
    Returns (text, font size) per line, top to bottom. Never more than two lines."""
    out = []
    if label:
        out.append((label, 28))
    if card:
        out.append((card, 40))
    return out


def overlay_block_height(label: str | None, card: str | None) -> int:
    return sum(size + 16 for _, size in overlay_lines(label, card))


def overlay_filters(cwd: Path, stem: str, *, label: str | None = None, card: str | None = None,
                    credit: str | None = None) -> str:
    """Returns drawtext filters that start with a comma (or '' when there is nothing to show)."""
    font = _font()
    parts = []
    y = OVERLAY_Y
    for i, (text, size) in enumerate(overlay_lines(label, card)):
        parts.append(f"drawtext=fontfile='{font}':textfile={_txt(cwd, f'{stem}_overlay{i}.txt', text)}:fontcolor=white:"
                     f"fontsize={size}:x=(w-text_w)/2:y={y}:box=1:boxcolor=black@0.55:boxborderw=14")
        y += size + 16
    if credit:
        parts.append(f"drawtext=fontfile='{font}':textfile={_txt(cwd, f'{stem}_credit.txt', credit)}:fontcolor=white@0.85:"
                     f"fontsize=28:x=(w-text_w)/2:y={OVERLAY_Y + 130}:box=1:boxcolor=black@0.45:boxborderw=10")
    return (',' + ','.join(parts)) if parts else ''


def photo_clip(img: Path, seconds: float, out: Path, *, credit: str, card: str | None = None) -> None:
    """Real photo (licensed): fitted whole over a blurred fill of itself, slow push-in, credit line.
    Never labelled as AI. Fades are handled by assemble (crossfades)."""
    frames = max(1, round(seconds * FPS))
    ov = overlay_filters(out.parent, out.stem, card=card, credit=credit)
    graph = (f'[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:4,eq=brightness=-0.12[bg];'
             f'[b]scale={W - 120}:{H - 700}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2-40,'
             f"scale={SW}:{SH},{kenburns_expr(frames, 'push')}"
             f'{ov},setsar=1,format=yuv420p[v]')
    run(['-i', str(img), '-filter_complex', graph, '-map', '[v]', '-frames:v', frames, *_CODEC, out.name], out.parent)


def card_clip(bg: Path, seconds: float, out: Path, *, title: str, lines: list[str] | None = None,
              label: str | None = None) -> None:
    """Title card for an artifact without a rights-cleared photo. Shows the title only: the supporting facts
    belong in the narration and the video description, never as on-screen text blocks."""
    frames = max(1, round(seconds * FPS))
    font = _font()
    t = _txt(out.parent, f'{out.stem}_title.txt', title)
    ov = overlay_filters(out.parent, out.stem, label=label)
    vf = (f'scale={SW}:{SH}:force_original_aspect_ratio=increase,crop={SW}:{SH},'
          f"{kenburns_expr(frames, 'push')},"
          f'eq=brightness=-0.25:saturation=0.7,'
          f"drawtext=fontfile='{font}':textfile={t}:fontcolor=white:fontsize=72:x=(w-text_w)/2:y=h*0.40:borderw=4:"
          f'bordercolor=black@0.6{ov},setsar=1,format=yuv420p')
    run(['-i', str(bg), '-vf', vf, '-frames:v', frames, *_CODEC, out.name], out.parent)


def thumbnail(img: Path, text: str, out: Path) -> None:
    """Vertical thumbnail: image + large headline (approved thumbnail text)."""
    t = _txt(out.parent, f'{out.stem}_text.txt', text)
    vf = (f'scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},eq=contrast=1.08:saturation=1.1,'
          f"drawtext=fontfile='{_font()}':textfile={t}:fontcolor=#FFD34D:fontsize={min(130, int(960 / (0.66 * max(1, len(text)))))}:x=(w-text_w)/2:y=h*0.12:"
          f'borderw=10:bordercolor=black')
    run(['-i', str(img), '-vf', vf, '-frames:v', '1', '-q:v', '2', out.name], out.parent)


def _balanced_lines(text: str) -> tuple[str, str]:
    words = text.split()
    if len(words) < 2:
        return text, ''
    best = min(range(1, len(words)), key=lambda i: max(len(' '.join(words[:i])), len(' '.join(words[i:]))))
    return ' '.join(words[:best]), ' '.join(words[best:])


def thumbnail_pro(img: Path, text: str, out: Path) -> None:
    """Dedicated thumbnail (EDITORIAL_RULES 1-5): cinematic image, smooth top gradient for contrast (no hard band
    edges), vignette, balanced two-line headline (first line white, second line gold), heavy outline + shadow."""
    l1, l2 = _balanced_lines(text)
    longest = max(len(l1), len(l2))
    fs = min(150, int(1000 / (0.62 * max(1, longest))))
    font = _font()
    t1 = _txt(out.parent, f'_{out.stem}_l1.txt', l1)
    t2 = _txt(out.parent, f'_{out.stem}_l2.txt', l2)
    common = f"fontfile='{font}':fontsize={fs}:borderw=12:bordercolor=black@0.9:shadowx=6:shadowy=8:shadowcolor=black@0.6:x=(w-text_w)/2"
    graph = (f'[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},eq=contrast=1.12:saturation=1.15,'
             f'vignette=angle=PI/4.5,format=rgba[base];'
             f"color=c=black:s={W}x{H},format=rgba,geq=r=0:g=0:b=0:a='255*0.62*pow(max(0\\,1-Y/(H*0.46))\\,1.6)'[grad];"
             f'[base][grad]overlay=0:0,format=rgb24,'
             f"drawtext={common}:textfile={t1}:fontcolor=white:y=h*0.07"
             + (f",drawtext={common}:textfile={t2}:fontcolor=#FFC93C:y=h*0.07+{int(fs * 1.12)}" if l2 else '') + '[v]')
    run(['-i', str(img), '-filter_complex', graph, '-map', '[v]', '-frames:v', '1', '-q:v', '2', out.name], out.parent)
    for t in (t1, t2):
        (out.parent / t).unlink(missing_ok=True)


def review_copy(src: Path, out: Path, *, max_mb: float = 48.0) -> Path:
    """720p copy small enough for the Telegram bot upload limit (masters stay full quality on the PC)."""
    for crf in (28, 31, 34):
        run(['-i', str(src), '-vf', 'scale=720:1280', '-c:v', 'libx264', '-preset', 'medium', '-crf', crf,
             '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', out.name], out.parent)
        if out.stat().st_size / 1e6 <= max_mb:
            break
    return out


# ── subtitles (one burned-in layer, max two lines) ───────────────────────
def subtitle_lines(text: str, *, line_chars: int | None = None) -> list[str]:
    """Greedy line breaks at word boundaries, at most line_chars per line (a longer single word stays whole)."""
    limit = line_chars or LINE_CHARS          # follows the active frame
    lines, cur = [], ''
    for w in text.split():
        cand = f'{cur} {w}'.strip()
        if len(cand) <= limit or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def subtitle_events(text: str) -> list[list[str]]:
    """Each on-screen event holds at most SUB_LINES lines. Returns a list of events (each a list of lines)."""
    lines = subtitle_lines(text)
    return [lines[i:i + SUB_LINES] for i in range(0, len(lines), SUB_LINES)]


def _paragraph_timing(lengths: list[int], a: float, b: float) -> list[tuple[float, float]]:
    """Split [a, b] across events in proportion to their length, but never below SUB_MIN_S_RULE per event:
    short events are held for the minimum and the time is taken from the longer ones. Order is kept."""
    n = len(lengths)
    total_len = sum(lengths) or 1
    span = b - a
    durs = [span * l / total_len for l in lengths]
    if span >= n * SUB_MIN_S_RULE:
        for _ in range(n):
            short = [i for i, d in enumerate(durs) if d < SUB_MIN_S_RULE - 1e-9]
            if not short:
                break
            fixed = {i: SUB_MIN_S_RULE for i in short}
            rest = [i for i in range(n) if i not in fixed]
            remaining = span - sum(fixed.values())
            rest_len = sum(lengths[i] for i in rest) or 1
            durs = [fixed[i] if i in fixed else remaining * lengths[i] / rest_len for i in range(n)]
    out, t = [], a
    for d in durs:
        out.append((t, t + d))
        t += d
    return out


def _event_spans(paragraphs: list[str], spans: list[tuple[float, float]]) -> list[tuple[float, float, list[str]]]:
    """(start, end, lines) per on-screen event, following the narration paragraph by paragraph."""
    out = []
    for text, (a, b) in zip(paragraphs, spans):
        evs = subtitle_events(text)
        timing = _paragraph_timing([len(' '.join(e)) for e in evs], a, b)
        out += [(t0, t1, list(e)) for (t0, t1), e in zip(timing, evs)]
    return out


def write_srt(paragraphs: list[str], spans: list[tuple[float, float]], out: Path) -> None:
    def ts(t):
        ms = int(round(t * 1000))
        return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'
    lines = []
    for n, (t0, t1, ev) in enumerate(_event_spans(paragraphs, spans), 1):
        lines += [str(n), f'{ts(t0)} --> {ts(t1)}', '\n'.join(ev), '']
    out.write_text('\n'.join(lines), encoding='utf-8')


def _ts(t: float) -> str:
    h, rem = divmod(max(0.0, t), 3600)
    m, s = divmod(rem, 60)
    return f'{int(h)}:{int(m):02d}:{s:05.2f}'


def chunks(text: str, max_words=6) -> list[str]:
    """Kept for callers that want word groups; burned-in subtitles use subtitle_events."""
    words = text.split()
    out, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= max_words or re.search(r'[.?!,;:]$', w) and len(cur) >= 3:
            out.append(' '.join(cur))
            cur = []
    if cur:
        out.append(' '.join(cur))
    return out


def write_ass(paragraphs: list[str], spans: list[tuple[float, float]], out: Path) -> list[tuple[float, float, list[str]]]:
    """Captions follow each paragraph's real audio span. Returns the events written (for layout QA)."""
    head = (f'[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\n\n'
            '[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, '
            'Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, '
            'Alignment, MarginL, MarginR, MarginV, Encoding\n'
            f'Style: Cap,Arial,{SUB_FONT},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,5,2,2,{90 if ACTIVE["vertical"] else 60},{90 if ACTIVE["vertical"] else 60},{SUB_MARGIN_V},1\n\n'
            '[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n')
    events = _event_spans(paragraphs, spans)
    lines = []
    for t0, t1, ev in events:
        safe = '\\N'.join(line.replace('{', '(').replace('}', ')') for line in ev)
        lines.append(f'Dialogue: 0,{_ts(t0)},{_ts(t1)},Cap,,0,0,0,,{safe}')
    out.write_text(head + '\n'.join(lines) + '\n', encoding='utf-8')
    return events


def _font() -> str:
    f = config.get('LABEL_FONT_FILE') or 'C:/Windows/Fonts/arialbd.ttf'
    return f.replace('\\', '/').replace(':', '\\:')     # filter-graph escaping for drive letters


# ── audio stems and master ───────────────────────────────────────────────
VOICE_LUFS = -18.0          # narration stem level before the final master
BG_BASE_GAIN = 0.60         # music bed level when nobody speaks (about -19 dB under the voice)
LEAD_IN = 0.25              # seconds before the first word (video fade-in finishes first)


def measure_lufs(path: Path) -> float | None:
    out = run(['-i', path.name if path.parent else str(path), '-af', 'ebur128', '-f', 'null', '-'], path.parent)
    m = re.findall(r'I:\s+(-?[\d.]+) LUFS', out)
    return float(m[-1]) if m else None


def voice_stem(narration: Path, out: Path, *, lead_in: float = LEAD_IN) -> None:
    """Narration normalised to VOICE_LUFS (fixed gain, no dynamics), delayed by lead_in."""
    lufs = measure_lufs(narration)
    gain = (VOICE_LUFS - lufs) if lufs is not None else 0.0
    ms = int(lead_in * 1000)
    run(['-i', narration.name, '-af', f'aresample=48000,aformat=channel_layouts=stereo,volume={gain:.2f}dB,'
         f'adelay={ms}|{ms},apad=pad_dur=0.1', '-c:a', 'pcm_s16le', out.name], out.parent)


def background_stem(voice: Path, music: Path, sfx: list[tuple[Path, float, float]], out: Path,
                    *, music_until: float | None = None) -> None:
    """Music + SFX on one bus, ducked automatically by the narration (sidechain), so nothing
    competes with speech. sfx: (file, start_seconds, gain)."""
    total = duration(voice)
    inputs = ['-i', voice.name, '-i', music.name]
    for f, _, _ in sfx:
        inputs += ['-i', f.name]
    fx = [f'[{2 + i}:a]aresample=48000,aformat=channel_layouts=stereo,volume={g},adelay={int(t * 1000)}|{int(t * 1000)}[s{i}]'
          for i, (_, t, g) in enumerate(sfx)]
    bus_in = '[mus]' + ''.join(f'[s{i}]' for i in range(len(sfx)))
    stop = (f',atrim=0:{music_until:.3f},afade=t=out:st={max(0.0, music_until - 0.15):.3f}:d=0.15,apad'
            if music_until else '')
    graph = (f'[1:a]aresample=48000,aformat=channel_layouts=stereo,volume={BG_BASE_GAIN}{stop}[mus];' +
             (';'.join(fx) + ';' if fx else '') +
             f'{bus_in}amix=inputs={1 + len(sfx)}:normalize=0:duration=first[bus];'
             f'[0:a]aresample=48000,aformat=channel_layouts=stereo[key];'
             f'[bus][key]sidechaincompress=threshold=0.02:ratio=6:attack=5:release=400:makeup=1[duck];'
             f'[duck]atrim=0:{total:.3f}[out]')
    run([*inputs, '-filter_complex', graph, '-map', '[out]', '-c:a', 'pcm_s16le', out.name], out.parent)


def window_levels(path: Path, seconds: float, step: float = 0.5) -> list[float]:
    """Mean level (dBFS) per window; -91 for digital silence."""
    vals, t = [], 0.0
    while t < seconds - 1e-6:
        p = subprocess.run([ffmpeg_bin(), '-hide_banner', '-ss', f'{t}', '-t', f'{step}', '-i', str(path),
                            '-af', 'volumedetect', '-f', 'null', '-'], capture_output=True, text=True)
        m = re.search(r'mean_volume:\s*(-?[\d.]+|-inf)', p.stderr)
        vals.append(-91.0 if not m or m.group(1) == '-inf' else float(m.group(1)))
        t += step
    return vals


def opening_intelligibility(voice: Path, background: Path, *, seconds: float = 3.0, min_margin_db: float = 15.0) -> dict:
    """Voice-to-background margin in the opening seconds, from the stems (same master gain applies
    to both, so the margin holds in the final mix). Also checks the first word starts promptly."""
    v, b = window_levels(voice, seconds), window_levels(background, seconds)
    speech = [(i, vv - bb) for i, (vv, bb) in enumerate(zip(v, b)) if vv > -40]
    worst = min((m for _, m in speech), default=None)
    first = next((i * 0.5 for i, vv in enumerate(v) if vv > -40), None)
    return {'margin_db_by_window': [round(m, 1) for _, m in speech], 'worst_margin_db': None if worst is None else round(worst, 1),
            'first_speech_s': first, 'passed': worst is not None and worst >= min_margin_db and first is not None and first <= 1.0}


def master(voice: Path, background: Path, out: Path) -> None:
    """Two-pass loudnorm (linear): measure first, then apply one constant gain. No gain ramp at the start."""
    mix = f'[0:a][1:a]amix=inputs=2:normalize=0:duration=first'
    target = config.get('TARGET_LOUDNESS_LUFS')
    stats = run(['-i', voice.name, '-i', background.name, '-filter_complex',
                 f'{mix},loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json', '-f', 'null', '-'], out.parent)
    js = json.loads(stats[stats.rindex('{'):stats.rindex('}') + 1])
    run(['-i', voice.name, '-i', background.name, '-filter_complex',
         f'{mix},loudnorm=I={target}:TP=-1.5:LRA=11:linear=true:measured_I={js["input_i"]}:measured_TP={js["input_tp"]}:'
         f'measured_LRA={js["input_lra"]}:measured_thresh={js["input_thresh"]}:offset={js["target_offset"]}', '-c:a', 'pcm_s16le',
         out.name], out.parent)


# ── assembly: crossfades between beats, aligned to narration ─────────────
def xfade_plan(beat_durs: list[float], x: float = XFADE) -> tuple[list[float], list[float]]:
    """Clip lengths and crossfade offsets. Each clip except the last is extended by the crossfade length,
    so the crossfade begins exactly on the narration boundary and the total stays the sum of the beats."""
    n = len(beat_durs)
    lens = [d + x for d in beat_durs[:-1]] + [beat_durs[-1]]
    offsets = [sum(beat_durs[:k + 1]) for k in range(n - 1)]
    return lens, offsets


def assemble(clips: list[Path], beat_durs: list[float], narration: Path, music: Path,
             sfx: list[tuple[Path, float, float]], subs: Path, out: Path, *, label: str | None = None,
             lead_in: float = LEAD_IN, music_until: float | None = None, fade_out: float = 1.0,
             cta: tuple[str, float, float] | None = None) -> dict:
    """clips: one video per beat, each already rendered to xfade_plan(beat_durs)[0] seconds.
    beat_durs: the narration-aligned duration of each beat (sums to the voice length).
    sfx: (file, start_seconds, gain) on the voice timeline (lead_in is added here).
    cta: (text, start_seconds on the final timeline, duration). Two centred lines inside the Shorts safe area.
    Returns the opening-intelligibility report and the timeline used."""
    if len(clips) != len(beat_durs):
        raise RenderError('one clip per beat is required')
    cwd = out.parent
    voice = cwd / f'{out.stem}_voice.wav'
    bg = cwd / f'{out.stem}_bg.wav'
    mixed = cwd / f'{out.stem}_mix.wav'
    voice_stem(narration, voice, lead_in=lead_in)
    background_stem(voice, music, [(f, t + lead_in, g) for f, t, g in sfx], bg,
                    music_until=(music_until + lead_in) if music_until else None)
    intel = opening_intelligibility(voice, bg)
    master(voice, bg, mixed)
    total = duration(voice)
    n = len(clips)
    lens, offsets = xfade_plan(beat_durs)
    # every clip is normalised to square pixels first: xfade rejects inputs whose sample aspect ratio differs
    parts = [f'[0:v]setsar=1,fade=t=in:d={FADE_IN}[x0]']
    for k in range(n - 1):
        parts.append(f'[{k + 1}:v]setsar=1[s{k + 1}]')
        parts.append(f'[x{k}][s{k + 1}]xfade=transition=fade:duration={XFADE}:offset={offsets[k]:.3f}[x{k + 1}]')
    tag = (f"drawtext=fontfile='{_font()}':text='{label}':fontcolor=white@0.70:fontsize=30:x=40:y=60:"
           f"box=1:boxcolor=black@0.35:boxborderw=10," if label else '')
    cta_f = ''
    if cta:
        text, t0, dur = cta
        words = text.split()
        mid = max(1, len(words) // 2 + (1 if len(words) % 2 else 0))
        lines = ' '.join(words[:mid]) + '\n' + ' '.join(words[mid:])
        longest = max(len(x) for x in lines.split('\n'))
        fs = min(92, int(960 / (0.6 * max(1, longest))))
        tf = _txt(cwd, f'{out.stem}_cta.txt', lines)
        cta_f = (f"drawtext=fontfile='{_font()}':textfile={tf}:fontcolor=#FFD34D:fontsize={fs}:line_spacing=6:text_align=C:"
                 f"borderw=7:bordercolor=black@0.85:box=1:boxcolor=black@0.35:boxborderw=34:"
                 f"x=(w-text_w)/2:y=h*0.40-text_h/2+40*max(0\\,1-(t-{t0:.3f})/0.5):"
                 f"alpha='min(1\\,max(0\\,(t-{t0:.3f})/0.5))':enable='between(t\\,{t0:.3f}\\,{t0 + dur:.3f})',")
    last = f'x{n - 1}'
    parts.append(f"[{last}]subtitles={subs.name},{tag}{cta_f}"
                 f'fade=t=out:st={max(0.0, total - fade_out):.2f}:d={fade_out},format=yuv420p[vout]')
    audio = (f';[{n}:a]afade=t=out:st={max(0.0, total - 1.2):.2f}:d=1.2[aout]' if not music_until
             else f';[{n}:a]anull[aout]')
    inputs = []
    for c in clips:
        inputs += ['-i', c.name if c.parent == cwd else str(c)]
    run([*inputs, '-i', mixed.name, '-filter_complex', ';'.join(parts) + audio,
         '-map', '[vout]', '-map', '[aout]', '-t', f'{total:.3f}',
         '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-r', FPS, '-pix_fmt', 'yuv420p',
         '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags', '+faststart', out.name], cwd, timeout=1800)
    return {**intel, 'timeline': {'beat_starts': [round(sum(beat_durs[:i]), 3) for i in range(n)],
                                  'beat_durations': [round(d, 3) for d in beat_durs], 'voice_s': round(total, 3),
                                  'crossfade_s': XFADE, 'crossfade_offsets': [round(o, 3) for o in offsets]}}


# ── technical QA ─────────────────────────────────────────────────────────
def qa(path: Path, *, max_seconds: float, target_lufs: float) -> dict:
    info = probe(path)
    v = next((s for s in info['streams'] if s['codec_type'] == 'video'), {})
    a = next((s for s in info['streams'] if s['codec_type'] == 'audio'), {})
    dur = float(info['format']['duration'])
    stats = run(['-i', path.name, '-af', 'ebur128=peak=true', '-f', 'null', '-'], path.parent)
    m_i = re.findall(r'I:\s+(-?[\d.]+) LUFS', stats)
    m_p = re.findall(r'Peak:\s+(-?[\d.]+) dBFS', stats)
    lufs = float(m_i[-1]) if m_i else None
    peak = float(m_p[-1]) if m_p else None
    checks = {
        'resolution_1080x1920': (v.get('width'), v.get('height')) == (W, H),
        'has_audio': bool(a),
        'duration_ok': 0 < dur <= max_seconds,
        'loudness_ok': lufs is not None and abs(lufs - target_lufs) <= 2.0,
        'no_clipping': peak is not None and peak <= -0.5,
    }
    return {'passed': all(checks.values()), 'checks': checks, 'duration_s': round(dur, 2),
            'integrated_lufs': lufs, 'true_peak_dbfs': peak, 'size_mb': round(path.stat().st_size / 1e6, 2),
            'video_codec': v.get('codec_name'), 'fps': v.get('r_frame_rate')}
