"""AI Content Studio - FFmpeg rendering, audio synthesis, subtitles and technical QA (Windows PC).

All commands run with cwd = the working folder so filter arguments use plain
relative file names (no Windows drive-letter escaping in filter graphs).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import config

W, H, FPS = 1080, 1920, 30


class RenderError(Exception):
    pass


def ffmpeg_bin() -> str:
    return config.get('FFMPEG_PATH') or 'ffmpeg'


def ffprobe_bin() -> str:
    ff = Path(ffmpeg_bin())
    cand = ff.with_name(ff.name.replace('ffmpeg', 'ffprobe'))
    return str(cand) if cand.exists() else 'ffprobe'


def run(args: list, cwd: Path, timeout=900) -> str:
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


# ── visuals ──────────────────────────────────────────────────────────────
def image_clip(img: Path, seconds: float, out: Path, *, zoom_in=True) -> None:
    frames = max(1, int(round(seconds * FPS)))
    z = "min(zoom+0.0009,1.14)" if zoom_in else "if(eq(on,1),1.14,max(zoom-0.0009,1.0))"
    vf = (f'scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},'
          f"zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},"
          f'fade=t=in:d=0.25,fade=t=out:st={max(0, seconds - 0.25):.2f}:d=0.25,setsar=1,format=yuv420p')
    run(['-i', img.name if img.parent == out.parent else str(img), '-vf', vf, '-frames:v', frames,
         '-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-an', out.name], out.parent)


def video_clip(src: Path, seconds: float, out: Path) -> None:
    """Fit an animation to the beat: slow it down (max 1.8x) or trim; never loop visibly."""
    d = duration(src)
    k = min(max(seconds / d, 1.0), 1.8)
    vf = (f'setpts={k:.4f}*PTS,scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},'
          f'tpad=stop_mode=clone:stop_duration={max(0.0, seconds - d * k):.2f},'
          f'fade=t=in:d=0.25,fade=t=out:st={max(0, seconds - 0.25):.2f}:d=0.25,setsar=1,format=yuv420p')
    run(['-i', src.name if src.parent == out.parent else str(src), '-vf', vf, '-t', f'{seconds:.3f}',
         '-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-an', out.name], out.parent)


# ── subtitles ────────────────────────────────────────────────────────────
def _ts(t: float) -> str:
    h, rem = divmod(max(0.0, t), 3600)
    m, s = divmod(rem, 60)
    return f'{int(h)}:{int(m):02d}:{s:05.2f}'


def chunks(text: str, max_words=6) -> list[str]:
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


def write_ass(paragraphs: list[str], spans: list[tuple[float, float]], out: Path) -> None:
    """Captions follow each paragraph's real audio span; inside a paragraph, chunks are
    timed by character share (the words themselves are the approved text, unchanged)."""
    head = ('[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n\n'
            '[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, '
            'Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, '
            'Alignment, MarginL, MarginR, MarginV, Encoding\n'
            'Style: Cap,Arial,68,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,5,2,2,90,90,520,1\n\n'
            '[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n')
    lines = []
    for text, (a, b) in zip(paragraphs, spans):
        parts = chunks(text)
        total = sum(len(p) for p in parts) or 1
        t = a
        for p in parts:
            dt = (b - a) * len(p) / total
            safe = p.replace('{', '(').replace('}', ')')
            lines.append(f'Dialogue: 0,{_ts(t)},{_ts(t + dt)},Cap,,0,0,0,,{safe}')
            t += dt
    out.write_text(head + '\n'.join(lines) + '\n', encoding='utf-8')


def _font() -> str:
    f = config.get('LABEL_FONT_FILE') or 'C:/Windows/Fonts/arialbd.ttf'
    return f.replace('\\', '/').replace(':', '\\:')     # filter-graph escaping for drive letters


# ── assembly ─────────────────────────────────────────────────────────────
def assemble(clips: list[Path], narration: Path, music: Path, sfx: list[tuple[Path, float, float]],
             subs: Path, out: Path, *, label: str = 'AI-generated illustration') -> None:
    """clips: ordered video beats; sfx: (file, start_seconds, gain)."""
    cwd = out.parent
    lst = cwd / f'{out.stem}_clips.txt'
    lst.write_text(''.join(f"file '{c.name}'\n" for c in clips), encoding='utf-8')
    total = duration(narration)
    inputs = ['-f', 'concat', '-safe', '0', '-i', lst.name, '-i', narration.name, '-i', music.name]
    for f, _, _ in sfx:
        inputs += ['-i', f.name]
    fx = []
    for i, (_, start, gain) in enumerate(sfx):
        ms = int(start * 1000)
        fx.append(f'[{3 + i}:a]volume={gain},adelay={ms}|{ms}[s{i}]')
    sfx_mix = ''.join(f'[s{i}]' for i in range(len(sfx)))
    audio = (f'[1:a]aresample=48000,aformat=channel_layouts=stereo,asplit=2[nar][key];'
             f'[2:a]volume=0.22[mus];[mus][key]sidechaincompress=threshold=0.04:ratio=8:attack=15:release=350[duck];'
             + (';'.join(fx) + ';' if fx else '') +
             f'[nar][duck]{sfx_mix}amix=inputs={2 + len(sfx)}:normalize=0:duration=first,'
             f'afade=t=out:st={max(0.0, total - 1.2):.2f}:d=1.2,'
             f'loudnorm=I={config.get("TARGET_LOUDNESS_LUFS")}:TP=-1.5:LRA=11[aout]')
    video = (f"[0:v]subtitles={subs.name},"
             f"drawtext=fontfile='{_font()}':text='{label}':fontcolor=white@0.70:fontsize=30:x=40:y=60:"
             f"box=1:boxcolor=black@0.35:boxborderw=10,"
             f'fade=t=out:st={max(0.0, total - 1.0):.2f}:d=1.0,format=yuv420p[vout]')
    run([*inputs, '-filter_complex', audio + ';' + video, '-map', '[vout]', '-map', '[aout]', '-t', f'{total:.3f}',
         '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-r', FPS, '-pix_fmt', 'yuv420p',
         '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags', '+faststart', out.name], cwd, timeout=1800)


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
