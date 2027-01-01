"""AI Content Studio - visual QA for rendered episodes (permanent checks, EDITORIAL_RULES 21-25).

Measured on the rendered file (FFmpeg filters), not on intent:
- frozen_frames:      no static hold longer than MAX_HOLD_S (freezedetect)
- transitions:        no dip to near-black between beats (signalstats luma per frame)
- brightness:         typical luma in range, few blown-out frames (subject visibility proxy)
- subtitles:          at most SUB_LINES lines per event, line length, event timing, no overlap
- layout:             one text overlay at a time, nothing inside the YouTube UI zones, no overlapping elements
- sync:               crossfade offsets match the narration beat boundaries
- contact sheets:     frame grids written for visual inspection, with and without a simulated YouTube UI
The checks never edit a video. They return a report that production_full merges into the QA result.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import render as R

MAX_HOLD_S = 1.0                    # longest allowed static hold (frozen frame)
DIP_MIN_S = 0.15                    # a near-black run longer than this is a dip
NEAR_BLACK = 12                     # YAVG below this counts as near-black
FADE_GUARD_START = 0.6              # the opening fade-in is allowed to be dark
FADE_GUARD_END = 0.9                # the closing fade-out is allowed to be dark
SUB_MIN_S, SUB_MAX_S = R.SUB_MIN_S_RULE, 7.0
SHORTS_BOTTOM_UI = 1540             # y below this is covered by YouTube's bottom UI (title, buttons)
SHORTS_RIGHT_UI = 960               # x beyond this is covered by the action column...
SHORTS_ACTIONS_TOP = 1000           # ...but only in the lower part of the frame where the action buttons sit
SUB_BAND = (1250, 1400)             # burned-in subtitles (two lines, MarginV 520)
OVERLAY_BAND = (200, 260)           # the single text overlay under the top UI
CTA_BAND = (600, 900)               # centred CTA (visible only after the narration)


def _ffmpeg_stderr(path: Path, vf: str) -> str:
    return subprocess.run([R.ffmpeg_bin(), '-hide_banner', '-i', str(path), '-vf', vf, '-map', '0:v', '-f', 'null', '-'],
                          capture_output=True, text=True, encoding='utf-8', errors='replace').stderr


def freeze_spans(path: Path) -> list[tuple[float, float]]:
    """Static holds as (start, end). A hold that runs to the end of the file is closed at the duration."""
    err = _ffmpeg_stderr(path, 'freezedetect=n=-60dB:d=0.5')
    starts = [float(x) for x in re.findall(r'freeze_start: ([\d.]+)', err)]
    ends = [float(x) for x in re.findall(r'freeze_end: ([\d.]+)', err)]
    total = R.duration(path)
    spans = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else total
        spans.append((s, e))
    return spans


def luma_series(path: Path) -> list[float]:
    """Average luma (YAVG, 0-255) for every frame."""
    err = _ffmpeg_stderr(path, 'signalstats,metadata=mode=print:key=lavfi.signalstats.YAVG')
    return [float(x) for x in re.findall(r'lavfi\.signalstats\.YAVG=([\d.]+)', err)]


def check_frozen(spans: list[tuple[float, float]], total: float) -> dict:
    """The closing fade is not a freeze; any other hold longer than MAX_HOLD_S fails."""
    holds = [(round(s, 2), round(e, 2)) for s, e in spans if (e - s) > MAX_HOLD_S and s < total - FADE_GUARD_END]
    return {'passed': not holds, 'holds_over_limit': holds, 'max_hold_allowed_s': MAX_HOLD_S}


def check_transitions(luma: list[float], fps: float = R.FPS) -> dict:
    """Dips to near-black between beats. The opening and closing fades are excluded."""
    n = len(luma)
    lo_guard = int(FADE_GUARD_START * fps)
    hi_guard = n - int(FADE_GUARD_END * fps)
    dips, run_start = [], None
    for i in range(lo_guard, hi_guard):
        dark = luma[i] < NEAR_BLACK
        if dark and run_start is None:
            run_start = i
        if (not dark or i == hi_guard - 1) and run_start is not None:
            run_end = i if not dark else i + 1
            length = (run_end - run_start) / fps
            if length > DIP_MIN_S:
                dips.append((round(run_start / fps, 2), round(length, 2)))
            run_start = None
    return {'passed': not dips, 'dips_to_black': dips, 'near_black_threshold': NEAR_BLACK}


def check_brightness(luma: list[float]) -> dict:
    if not luma:
        return {'passed': False, 'reason': 'no frames measured'}
    s = sorted(luma)
    median = s[len(s) // 2]
    blown = sum(1 for v in luma if v > 245) / len(luma)
    dark = sum(1 for v in luma if v < 25) / len(luma)
    ok = 35 <= median <= 215 and blown < 0.05 and dark < 0.35
    return {'passed': ok, 'median_luma': round(median, 1), 'blown_out_share': round(blown, 3), 'dark_share': round(dark, 3)}


def check_subtitles(events: list[tuple[float, float, list[str]]]) -> dict:
    problems = []
    prev_end = -1.0
    for i, (t0, t1, lines) in enumerate(events):
        if len(lines) > R.SUB_LINES:
            problems.append({'event': i, 'issue': f'{len(lines)} lines'})
        if any(len(line) > R.LINE_CHARS + 6 for line in lines):
            problems.append({'event': i, 'issue': 'line too long'})
        dur = t1 - t0
        if dur < SUB_MIN_S - 0.01 or dur > SUB_MAX_S:
            problems.append({'event': i, 'issue': f'duration {dur:.2f}s'})
        if t0 < prev_end - 1e-3:
            problems.append({'event': i, 'issue': 'overlaps previous event'})
        prev_end = t1
    return {'passed': not problems, 'events': len(events), 'problems': problems[:20]}


def check_layout(overlays: list[dict], *, vertical: bool = True) -> dict:
    """overlays: {name, t0, t1, x0, y0, x1, y1}. One text element at a time, nothing in the YouTube UI zones."""
    problems = []
    for o in overlays:
        if vertical and o['y1'] > SHORTS_BOTTOM_UI and o['name'] != 'cta':
            problems.append({'element': o['name'], 'issue': 'inside bottom YouTube UI zone'})
        if vertical and o['x1'] > SHORTS_RIGHT_UI and o['y1'] > SHORTS_ACTIONS_TOP:
            problems.append({'element': o['name'], 'issue': 'inside right action column'})
        if o['x0'] < 0 or o['x1'] > 1080:
            problems.append({'element': o['name'], 'issue': 'text runs off the frame'})
    for i, a in enumerate(overlays):
        for b in overlays[i + 1:]:
            time_hit = a['t0'] < b['t1'] and b['t0'] < a['t1']
            box_hit = a['x0'] < b['x1'] and b['x0'] < a['x1'] and a['y0'] < b['y1'] and b['y0'] < a['y1']
            if time_hit and box_hit:
                problems.append({'elements': [a['name'], b['name']], 'issue': 'overlap'})
    return {'passed': not problems, 'problems': problems[:20], 'elements': len(overlays)}


def check_sync(timeline: dict, spans: list[tuple[float, float]]) -> dict:
    """Beat boundaries must sit on the narration paragraph starts (within half a frame)."""
    starts = timeline['beat_starts']
    voice_offsets = [round(a, 3) for a, _ in spans]
    diffs = [abs(s - v) for s, v in zip(starts, voice_offsets)]
    worst = max(diffs) if diffs else 0.0
    return {'passed': worst <= 0.5 / R.FPS + 0.02, 'worst_offset_s': round(worst, 3)}


def contact_sheet(path: Path, out: Path, *, every: float = 2.0, cols: int = 8, rows: int = 4, mobile_ui: bool = False) -> Path:
    """Tiled frame grid. mobile_ui draws a simulated YouTube Shorts overlay (bottom UI, action column, CC line)
    so the safe areas can be inspected by eye."""
    vf = f'fps=1/{every:.3f},scale=180:320'
    if mobile_ui:
        vf += (',drawbox=x=0:y=1540*320/1920:w=180:h=320-1540*320/1920:color=black@0.45:t=fill'
               ',drawbox=x=960*180/1080:y=0:w=180-960*180/1080:h=320:color=black@0.35:t=fill'
               ',drawbox=x=8:y=1480*320/1920:w=164:h=14:color=white@0.55:t=fill')
    vf += f',tile={cols}x{rows}'
    R.run(['-i', str(path), '-vf', vf, '-frames:v', '1', out.name], out.parent)
    return out


def visual_report(path: Path, *, events: list[tuple[float, float, list[str]]], overlays: list[dict],
                  timeline: dict, spans: list[tuple[float, float]], out_dir: Path, stem: str,
                  vertical: bool = True) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    total = R.duration(path)
    luma = luma_series(path)
    frozen = check_frozen(freeze_spans(path), total)
    trans = check_transitions(luma)
    bright = check_brightness(luma)
    subs = check_subtitles(events)
    layout = check_layout(overlays, vertical=vertical)
    sync = check_sync(timeline, spans)
    every = max(0.5, total / 32)                   # 8 x 4 grid across the whole episode
    sheet = contact_sheet(path, out_dir / f'{stem}_contact.png', every=every)
    sheet_ui = contact_sheet(path, out_dir / f'{stem}_contact_mobile_ui.png', every=every, mobile_ui=True)
    checks = {'frozen_frames': frozen['passed'], 'transitions_no_dip': trans['passed'], 'brightness': bright['passed'],
              'subtitles': subs['passed'], 'layout_no_overlap': layout['passed'], 'scene_sync': sync['passed']}
    return {'passed': all(checks.values()), 'checks': checks,
            'details': {'frozen': frozen, 'transitions': trans, 'brightness': bright, 'subtitles': subs,
                        'layout': layout, 'sync': sync},
            'contact_sheets': [str(sheet), str(sheet_ui)], 'duration_s': round(total, 2)}
