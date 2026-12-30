"""AI Content Studio - import an owner-written bilingual episode (.docx).

Understands the Episode 001 layout: a header, then per language a section
"<Language> - <Channel>" with "YouTube title:", "Full narration" and
"Ending direction", then "Shared scene plan", "Evidence and QA notes" and
"Production and delivery". Output is the canonical script dict the pipeline
uses (same shape the writer produces).
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

DASHES = '\u2014\u2013-'


def docx_paragraphs(path: str | Path) -> list[str]:
    with zipfile.ZipFile(path) as z:
        xml = z.read('word/document.xml').decode('utf-8')
    out = []
    for p in re.findall(r'<w:p[ >].*?</w:p>', xml, flags=re.S):
        t = ''.join(re.findall(r'<w:t[^>]*>(.*?)</w:t>', p, flags=re.S))
        t = (t.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>')
              .replace('&quot;', '"').replace('&apos;', "'")).strip()
        if t:
            out.append(t)
    return out


def _lang_header(line: str):
    m = re.match(rf'^(Indonesian|English)\s*[{DASHES}]\s*(.+)$', line)
    if not m:
        return None
    return ('id' if m.group(1) == 'Indonesian' else 'en'), m.group(2).strip()


def parse(paragraphs: list[str]) -> dict:
    title_line = paragraphs[0] if paragraphs else ''
    m = re.match(rf'^Episode\s+(\d+)\s*[{DASHES}]\s*(.+)$', title_line)
    m2 = re.match(rf'^(EP\d{{3,}})\s*[{DASHES}]\s*(.+)$', title_line)      # Google Doc: "EP001 - Title"
    code = f'EP{int(m.group(1)):03d}' if m else (m2.group(1) if m2 else None)
    for line in paragraphs[:20]:
        mi = re.match(r'^Episode ID:\s*(EP\d{3,})', line)
        if mi:
            code = mi.group(1)
    status = next((re.sub(r'^Editorial status:\s*', '', l).strip() for l in paragraphs[:30]
                   if l.lower().startswith('editorial status:')), None)
    script = {'episode_code': code, 'editorial_status': status,
              'working_title': m.group(2).strip() if m else (m2.group(2).strip() if m2 else title_line),
              'meta': paragraphs[1] if len(paragraphs) > 1 else '',
              'languages': {}, 'scene_plan': [], 'scene_plan_notes': [],
              'evidence_notes': [], 'production_notes': []}
    section, lang, sub = None, None, None
    for line in paragraphs[2:]:
        lh = _lang_header(line)
        if lh:
            lang, channel = lh
            script['languages'][lang] = {'channel': channel, 'title': '', 'narration': [], 'ending_direction': ''}
            section, sub = 'lang', None
            continue
        low = line.lower()
        if low.startswith('shared scene plan') or low.startswith('production instructions and shared scene plan'):
            section, lang = 'scene', None
            continue
        if low.startswith('evidence and qa notes') or low.startswith('references and evidence notes'):
            section, lang = 'evidence', None
            continue
        if low.startswith('production and delivery'):
            section, lang = 'production', None
            continue
        if section == 'lang' and lang:
            L = script['languages'][lang]
            if low.startswith('youtube title:'):
                L['title'] = line.split(':', 1)[1].strip()
            elif low == 'full narration':
                sub = 'narration'
            elif low == 'ending direction':
                sub = 'ending'
            elif sub == 'narration':
                L['narration'].append(line)
            elif sub == 'ending':
                L['ending_direction'] = (L['ending_direction'] + ' ' + line).strip()
        elif section == 'scene':
            sm = re.match(r'^(\d{2}:\d{2})\s*[\u2013\-]\s*(\d{2}:\d{2})(?:\s*maximum)?\s*\|\s*(.+)$', line)
            if sm:
                script['scene_plan'].append({'start': sm.group(1), 'end': sm.group(2), 'description': sm.group(3)})
            else:
                script['scene_plan_notes'].append(line)
        elif section == 'evidence':
            script['evidence_notes'].append(line)
        elif section == 'production':
            script['production_notes'].append(line)
    for L in script['languages'].values():
        L['word_count'] = sum(len(x.split()) for x in L['narration'])
    return script


def parse_text(text: str) -> dict:
    """Google Doc exported as text/plain (same layout as the .docx)."""
    return parse([l.strip().lstrip('*').strip() for l in text.splitlines() if l.strip()])


def import_docx(path: str | Path) -> dict:
    s = parse(docx_paragraphs(path))
    s['source_file'] = Path(path).name
    s['origin'] = 'owner_draft'
    return s


def narration_text(script: dict, lang: str) -> str:
    L = script.get('languages', {}).get(lang) or {}
    return '\n'.join(L.get('narration', []))
