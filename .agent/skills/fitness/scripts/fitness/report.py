"""Downloadable A4 PDF fitness report (reportlab). No AI text, no images of text.

Every table and label is real PDF text (selectable / machine readable) and charts
are vector drawings. Missing data is printed as "n/a", never as zero. Values
derived by arithmetic are labelled "(calc)"; everything else is recorded data.
"""
from __future__ import annotations

import io
import json
from datetime import date, datetime, timedelta
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import (BaseDocTemplate, Frame, KeepTogether, PageBreak, PageTemplate, Paragraph,
                                Spacer, Table, TableStyle)

from . import catalog, db, progression, schedule, stats

PAGE_W, PAGE_H = A4
MARGIN = 14 * mm
CONTENT_W = PAGE_W - 2 * MARGIN

INK = colors.HexColor('#18181B')
MUTED = colors.HexColor('#52525B')
ACCENT = colors.HexColor('#4C57B6')
GRID = colors.HexColor('#D4D4D8')
HEAD_BG = colors.HexColor('#EEF0FB')
ZEBRA = colors.HexColor('#FAFAFA')
GOOD = colors.HexColor('#DCFCE7')

_base = dict(fontName='Helvetica', textColor=INK, alignment=TA_LEFT)
S = {
    'title': ParagraphStyle('title', fontName='Helvetica-Bold', fontSize=22, leading=26, textColor=INK, spaceAfter=2),
    'sub': ParagraphStyle('sub', fontSize=10, leading=13, textColor=MUTED, **{k: v for k, v in _base.items() if k not in ('textColor',)}),
    'H1': ParagraphStyle('H1', keepWithNext=1, fontName='Helvetica-Bold', fontSize=14, leading=17, textColor=ACCENT, spaceBefore=4, spaceAfter=5),
    'H2': ParagraphStyle('H2', keepWithNext=1, fontName='Helvetica-Bold', fontSize=10.5, leading=13, textColor=INK, spaceBefore=8, spaceAfter=3),
    'H3': ParagraphStyle('H3', keepWithNext=1, fontName='Helvetica-Bold', fontSize=8.5, leading=11, textColor=INK, spaceBefore=6, spaceAfter=2),
    'body': ParagraphStyle('body', fontSize=8.5, leading=11.5, **_base),
    'note': ParagraphStyle('note', fontSize=7.5, leading=10, textColor=MUTED, fontName='Helvetica'),
    'cell': ParagraphStyle('cell', fontSize=7, leading=8.6, **_base),
    'cellb': ParagraphStyle('cellb', fontName='Helvetica-Bold', fontSize=7, leading=8.6, textColor=INK),
    'cellh': ParagraphStyle('cellh', fontName='Helvetica-Bold', fontSize=7, leading=8.6, textColor=INK),
}


# ── text helpers ─────────────────────────────────────────────────────────
def t(x) -> str:
    """Printable in the base-14 Helvetica (cp1252) and XML-safe for Paragraph."""
    s = '' if x is None else str(x)
    return escape(s.encode('cp1252', 'replace').decode('cp1252'))


def P(x, style='cell') -> Paragraph:
    return Paragraph(t(x), S[style])


def PB(x, style='cellb') -> Paragraph:
    return Paragraph(t(x), S[style])


def num(v, dec=1) -> str:
    return 'n/a' if v is None else f'{v:.{dec}f}'


def sgn(v, dec=1) -> str:
    return 'n/a' if v is None else f'{v:+.{dec}f}'


def kg(v) -> str:
    return 'n/a' if v is None else f'{v:g}'


def dt(s: str | None) -> str:
    if not s:
        return 'n/a'
    return s.replace('T', ' ')[:16]


def dow(s: str) -> str:
    d = date.fromisoformat(s)
    return f'{s} {schedule.WEEKDAYS[d.weekday()]}'


# ── tables ───────────────────────────────────────────────────────────────
def table(rows: list[list], widths: list[float], header: bool = True, align_right: set | None = None,
          zebra: bool = True, span_rows: list[int] | None = None, bold_rows: list[int] | None = None) -> Table:
    scale = CONTENT_W / sum(widths)
    cw = [w * scale for w in widths]
    data = []
    for i, row in enumerate(rows):
        cells = []
        for c in row:
            if isinstance(c, Paragraph) or c is None:
                cells.append(c if c is not None else '')
            else:
                cells.append(Paragraph(t(c), S['cellh'] if (header and i == 0) else S['cell']))
        data.append(cells)
    tb = Table(data, colWidths=cw, repeatRows=1 if header else 0)
    st = [('GRID', (0, 0), (-1, -1), 0.35, GRID), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
          ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3),
          ('TOPPADDING', (0, 0), (-1, -1), 2), ('BOTTOMPADDING', (0, 0), (-1, -1), 2)]
    if header:
        st.append(('BACKGROUND', (0, 0), (-1, 0), HEAD_BG))
    if zebra:
        for i in range(2 if header else 1, len(rows), 2):
            st.append(('BACKGROUND', (0, i), (-1, i), ZEBRA))
    for i in (span_rows or []):
        st += [('SPAN', (0, i), (-1, i)), ('BACKGROUND', (0, i), (-1, i), colors.HexColor('#F4F4F5'))]
    tb.setStyle(TableStyle(st))
    return tb


def kv(rows: list[tuple], w1=60, w2=122) -> Table:
    return table([[PB(a), P(b)] for a, b in rows], [w1, w2], header=False, zebra=False)


# ── charts (vector) ──────────────────────────────────────────────────────
def line_chart(title: str, points: list[tuple[str, float | None]], unit: str, w: float, h: float = 38 * mm,
               baseline: float | None = None, band: tuple | None = None, dec: int = 1) -> Drawing:
    d = Drawing(w, h)
    pts = [(date.fromisoformat(a), v) for a, v in points if v is not None]
    pad_l, pad_r, pad_t, pad_b = 30, 8, 14, 16
    pw, ph = w - pad_l - pad_r, h - pad_t - pad_b
    d.add(String(0, h - 9, t(f'{title} ({unit})'), fontName='Helvetica-Bold', fontSize=7.5, fillColor=INK))
    d.add(Rect(pad_l, pad_b, pw, ph, strokeColor=GRID, strokeWidth=0.5, fillColor=None))
    if not pts:
        d.add(String(pad_l + 6, pad_b + ph / 2, 'No recorded data', fontName='Helvetica-Oblique', fontSize=7, fillColor=MUTED))
        return d
    vals = [v for _, v in pts] + ([baseline] if baseline is not None else [])
    if band:
        vals += [x for x in band if x is not None]
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-9:
        lo, hi = lo - 1, hi + 1
    m = (hi - lo) * 0.12
    lo, hi = lo - m, hi + m
    d0, d1 = pts[0][0], pts[-1][0]
    span = max((d1 - d0).days, 1)

    def X(day: date) -> float:
        return pad_l + (pw / 2 if d1 == d0 else pw * (day - d0).days / span)

    def Y(v: float) -> float:
        return pad_b + ph * (v - lo) / (hi - lo)

    if band and (band[0] is not None or band[1] is not None):
        b0 = Y(band[0]) if band[0] is not None else pad_b
        b1 = Y(band[1]) if band[1] is not None else pad_b + ph
        b0, b1 = max(pad_b, min(b0, pad_b + ph)), max(pad_b, min(b1, pad_b + ph))
        d.add(Rect(pad_l, min(b0, b1), pw, abs(b1 - b0), fillColor=GOOD, strokeColor=None))
    for i in range(5):
        v = lo + (hi - lo) * i / 4
        y = Y(v)
        d.add(Line(pad_l, y, pad_l + pw, y, strokeColor=colors.HexColor('#E4E4E7'), strokeWidth=0.3))
        d.add(String(pad_l - 3, y - 2.5, f'{v:.{dec}f}', fontName='Helvetica', fontSize=6, fillColor=MUTED, textAnchor='end'))
    if baseline is not None:
        d.add(Line(pad_l, Y(baseline), pad_l + pw, Y(baseline), strokeColor=colors.HexColor('#A1A1AA'),
                   strokeWidth=0.7, strokeDashArray=[3, 2]))
    flat = []
    for day, v in pts:
        flat += [X(day), Y(v)]
    if len(pts) > 1:
        d.add(PolyLine(flat, strokeColor=ACCENT, strokeWidth=1.2))
    for day, v in pts:
        d.add(Circle(X(day), Y(v), 1.8, fillColor=ACCENT, strokeColor=colors.white, strokeWidth=0.4))
    d.add(String(pad_l, 4, d0.isoformat(), fontName='Helvetica', fontSize=6, fillColor=MUTED))
    if d1 != d0:
        d.add(String(pad_l + pw, 4, d1.isoformat(), fontName='Helvetica', fontSize=6, fillColor=MUTED, textAnchor='end'))
    d.add(String(pad_l + pw, h - 9, f'latest {pts[-1][1]:.{dec}f}', fontName='Helvetica-Bold', fontSize=6.5,
                 fillColor=INK, textAnchor='end'))
    return d


def chart_grid(charts: list[Drawing], per_row: int = 2) -> list:
    out = []
    cw = CONTENT_W / per_row
    for i in range(0, len(charts), per_row):
        row = charts[i:i + per_row]
        row += [''] * (per_row - len(row))
        tb = Table([row], colWidths=[cw] * per_row)
        tb.setStyle(TableStyle([('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 4),
                                ('TOPPADDING', (0, 0), (-1, -1), 2), ('BOTTOMPADDING', (0, 0), (-1, -1), 4)]))
        out.append(tb)
    return out


# ── document with page numbers + outline ─────────────────────────────────
class _Doc(BaseDocTemplate):
    def afterFlowable(self, fl):
        # Bookmarks are registered in the canvas' final per-page pass (see _canvas_factory),
        # because the "Page X of Y" canvas defers page output and would point every entry at page 1.
        if isinstance(fl, Paragraph) and fl.style.name == 'H1':
            self.canv._outline_entries.append((fl.getPlainText(), self.canv.getPageNumber()))


def _canvas_factory(footer_left: str):
    class _NC(canvas.Canvas):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self._pages: list[dict] = []
            self._outline_entries: list[tuple] = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            n = len(self._pages)
            for st in self._pages:
                self.__dict__.update(st)
                self.setFont('Helvetica', 7)
                self.setFillColor(MUTED)
                self.drawString(MARGIN, 8 * mm, footer_left)
                self.drawRightString(PAGE_W - MARGIN, 8 * mm, f'Page {self._pageNumber} of {n}')
                for i, (title, pn) in enumerate(self._outline_entries):
                    if pn == self._pageNumber:
                        key = f'sec{i}'
                        self.bookmarkPage(key)
                        self.addOutlineEntry(title, key, 0, 0)
                super().showPage()
            super().save()
    return _NC


# ── report ───────────────────────────────────────────────────────────────
def filename_for(start: str, end: str) -> str:
    return f'Fitness_Report_{start}_to_{end}.pdf'


def build_report(conn, period: str = '30d', start: str | None = None, end: str | None = None,
                 now: datetime | None = None) -> tuple[bytes, str]:
    now = now or db.now_wib()
    per = stats.resolve_period(conn, period, start, end, now)
    s, e = per['start'], per['end']
    buf = io.BytesIO()
    doc = _Doc(buf, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=14 * mm, bottomMargin=16 * mm,
               title=f'Fitness Report {s} to {e}', author='Second Brain', subject='Workout and body composition report')
    doc.addPageTemplates([PageTemplate(id='p', frames=[Frame(MARGIN, 16 * mm, CONTENT_W, PAGE_H - 30 * mm, id='f',
                                                             leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)])])
    story: list = []
    sect = {'cons': stats.consistency(conn, s, e, now), 'body': stats.body_summary(conn, end=e, start=s),
            'ex': stats.exercise_stats(conn, s, e), 'muscles': stats.muscle_summary(conn, s, e)}
    sets_logged = sum(x['sessions'] and x['working_sets'] for x in sect['ex'])

    _cover(story, conn, per, sect, now, sets_logged)
    _section_a(story, conn)
    _section_b(story, conn, per, sect)
    _section_c(story, conn, per, sect)
    _section_d(story, conn, per, sect)
    _section_e(story, sect)
    _section_f(story, conn, per)
    _section_g(story, conn, per, sect)
    _section_h(story, conn, per, sect)
    _appendix(story, conn, per, sect)

    footer = f"Fitness Report {s} to {e}  |  generated {now.strftime('%Y-%m-%d %H:%M')} WIB (Asia/Jakarta)"
    doc.build(story, canvasmaker=_canvas_factory(footer))
    return buf.getvalue(), filename_for(s, e)


def _h1(story, text):
    story.append(Spacer(1, 4))
    story.append(Paragraph(t(text), S['H1']))


def _cover(story, conn, per, sect, now, sets_logged):
    c = sect['cons']
    story.append(Paragraph('Fitness Report', S['title']))
    story.append(Paragraph(t(f"{per['label']}: {per['start']} to {per['end']} ({per['days']} days)"), S['sub']))
    story.append(Paragraph(t(f"Generated {now.strftime('%Y-%m-%d %H:%M')} WIB (Asia/Jakarta). All weights in kg unless stated."), S['sub']))
    story.append(Spacer(1, 6))
    story.append(table([
        ['At a glance (recorded counts)', ''],
        ['Sessions completed / partial', f"{c['completed']} / {c['partial']}"],
        ['Sessions skipped / rescheduled', f"{c['skipped']} / {c['rescheduled']}"],
        ['Working sets recorded', str(sets_logged)],
        ['Body scans in period', str(sum(1 for x in sect['body']['scans'] if per['start'] <= x['scan_date'] <= per['end']))],
    ], [70, 112], zebra=False))
    story.append(Spacer(1, 6))
    story.append(Paragraph('How to read this report', S['H3']))
    for line in (
        'Recorded = entered by the user (sets, reps, weights, scans, notes). Values marked (calc) are plain arithmetic on recorded values '
        '(differences, totals, averages, estimated 1RM = weight x (1 + reps / 30)).',
        'n/a means the value was not recorded or cannot be calculated. It never means zero.',
        'Progression suggestions in section G are produced by fixed double-progression rules, not by an AI. This report contains no AI-written '
        'interpretation or recommendation.',
        'Body composition readings are Evolt scans. Hydration, food, time of day and recent training change them, so short-term movement is '
        'not evidence of muscle gain or fat loss. Measurement conditions are listed with every scan.',
        'Weight recording method differs by exercise (barbell total, weight per dumbbell, plate-loaded per side or total, cable stack, added '
        'bodyweight, assistance). The method is printed with every exercise and listed in Appendix B. Do not compare weights across methods.',
        'Contents: A Profile and goals | B Workout consistency | C Body composition | D Strength progression | E Muscle groups | '
        'F Detailed workout history | G Program and schedule changes | H Recovery and training notes | Appendix.'):
        story.append(Paragraph('- ' + t(line), S['body']))
    story.append(PageBreak())


def _section_a(story, conn):
    _h1(story, 'A. Fitness Profile and Goals')
    base = next((x for x in stats.scans(conn) if x['is_baseline']), None)
    story.append(Paragraph('Initial body composition baseline (recorded)', S['H2']))
    if base:
        rows = [['Metric', 'Baseline', 'Unit']]
        for k, (label, unit, dec, _) in catalog.SCAN_METRICS.items():
            rows.append([label, num(base.get(k), dec), unit])
        story.append(Paragraph(t(f"Evolt scan dated {base['scan_date']} ({base['condition_label']})."), S['note']))
        story.append(table(rows, [90, 50, 42]))
    else:
        story.append(Paragraph('No baseline recorded.', S['body']))

    tg = db.get_setting(conn, 'targets')
    story.append(Paragraph('Current fitness targets (configurable)', S['H2']))
    rows = [['Metric', 'Target min', 'Target max', 'Unit']]
    for k in ('weight_kg', 'smm_kg', 'bf_pct', 'visceral_level'):
        m = catalog.SCAN_METRICS[k]
        r = tg.get(k) or {}
        rows.append([m[0], num(r.get('min'), m[2]), num(r.get('max'), m[2]), m[1]])
    story.append(table(rows, [90, 40, 40, 12]))
    if tg.get('notes'):
        story.append(Paragraph(t('Notes: ' + tg['notes']), S['note']))

    sc = db.get_setting(conn, 'schedule')
    rot = schedule.rotation(conn)
    story.append(Paragraph('Preferred training schedule', S['H2']))
    story.append(kv([
        ('Training days', ', '.join(schedule.WEEKDAYS[i] for i in sc.get('training_days', []))),
        ('Rest days', ', '.join(schedule.WEEKDAYS[i] for i in range(7) if i not in sc.get('training_days', []))),
        ('Preferred window', f"{sc.get('window_start')} - {sc.get('window_end')} ({sc.get('timezone')})"),
        ('Rotation (rolling, not weekday-fixed)', ' > '.join(schedule.tmpl_name(conn, c) for c in rot)),
        ('Rotation rule', 'Advances only when the pending workout is completed. Skipped workouts move to the next training day '
                          'and are never combined.'),
        ('Recovery rule', f"About {sc.get('recovery_hours', 48)} h between direct sessions of the same muscle group."),
        ('Progression method', 'Double progression: hit the top of the rep range on all working sets, then add the smallest weight step.'),
    ]))

    story.append(Paragraph('Current workout program', S['H2']))
    for tp in db.get_setting(conn, 'rotation'):
        tpl = db.template_by_code(conn, tp)
        if not tpl:
            continue
        rows = [['Exercise', 'Equipment', 'Weight recorded as', 'Sets', 'Reps', 'Step kg']]
        for x in tpl['exercises']:
            rows.append([x['name'], x['equipment'], catalog.WEIGHT_MODES.get(x['weight_mode'], x['weight_mode']),
                         str(x['sets']), f"{x['rep_min']}-{x['rep_max']}", kg(x['increment_kg'])])
        story.append(KeepTogether([Paragraph(t(f"{tpl['name']}" + (f" - {tpl['focus']}" if tpl['focus'] else '')), S['H3']),
                                   table(rows, [54, 22, 50, 10, 14, 14])]))


def _section_b(story, conn, per, sect):
    c = sect['cons']
    _h1(story, 'B. Workout Consistency')
    story.append(table([
        ['Measure', 'Value', 'Basis'],
        ['Total scheduled sessions', str(c['total_scheduled']), 'completed + partial + skipped (calc)'],
        ['Completed sessions', str(c['completed']), 'recorded'],
        ['Partially completed sessions', str(c['partial']), 'recorded'],
        ['Skipped sessions', str(c['skipped']), 'recorded (includes sessions missed without activity)'],
        ['Rescheduled (moved to another date)', str(c['rescheduled']), 'recorded, not counted as skipped'],
        ['Open / not yet done', str(c['pending']), 'recorded'],
        ['Completion percentage', f"{num(c['completion_pct'])} %" if c['completion_pct'] is not None else 'n/a', 'completed / scheduled (calc)'],
        ['Attendance (completed + partial)', f"{num(c['attendance_pct'])} %" if c['attendance_pct'] is not None else 'n/a', '(calc)'],
        ['Average workout duration', f"{num(c['avg_duration_min'])} min" if c['avg_duration_min'] is not None else 'n/a',
         f"(calc) from {c['duration_known']} of {c['sessions_done']} sessions with a recorded duration"],
        ['Training frequency per week', f"{num(c['per_week'], 2)} sessions" if c['per_week'] is not None else 'n/a',
         'sessions done / weeks in period (calc); n/a under 7 days'],
        ['Explicit rest days taken', str(c['rest_days_taken']), 'recorded'],
        ['Days in period with no session', str(c['days_without_session']), '(calc)'],
        ['Longest gap between sessions', f"{c['longest_gap_days']} days" if c['longest_gap_days'] else 'none of 5+ days', '(calc)'],
    ], [62, 36, 84], zebra=True))

    story.append(Paragraph('Workout calendar (by week, Monday first)', S['H2']))
    grid = stats.week_grid(conn, per['start'], per['end'])
    rows = [['Week of', *schedule.WEEKDAYS]]
    for g in grid:
        rows.append([g['week_start'], *g['cells']])
    story.append(table(rows, [17, 23, 23, 23, 23, 23, 17, 17]))
    story.append(Paragraph('"-" = training day with no record. Rest = weekend with no session. Moved = rescheduled to another date.', S['note']))

    if c['by_week']:
        story.append(Paragraph('Sessions done per week and month (calc)', S['H2']))
        rows = [['Week starting', 'Sessions']] + [[k, str(v)] for k, v in c['by_week'].items()]
        mrows = [['Month', 'Sessions']] + [[k, str(v)] for k, v in c['by_month'].items()]
        story.append(Table([[table(rows, [30, 20]), table(mrows, [30, 20])]], colWidths=[CONTENT_W / 2, CONTENT_W / 2],
                           style=TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 0)])))
    story.append(Paragraph('Rest days and training gaps', S['H2']))
    if c['gaps']:
        story.append(table([['From last session', 'To next session', 'Days between (calc)']] +
                           [[g['from'], g['to'], str(g['days'])] for g in c['gaps']], [40, 40, 40]))
    else:
        story.append(Paragraph('No gaps of 5 or more days between sessions were recorded in this period.', S['body']))
    story.append(Paragraph('A normal Friday to Monday weekend is a 3-day difference and is not listed.', S['note']))


def _section_c(story, conn, per, sect):
    b = sect['body']
    _h1(story, 'C. Body Composition Progress')
    story.append(Paragraph(t(b['note']), S['note']))
    in_period = [x for x in b['scans'] if per['start'] <= x['scan_date'] <= per['end']]
    story.append(Paragraph('Scans in this period (recorded)', S['H2']))
    if in_period:
        rows = [['Date', 'Time', 'Condition', 'Weight kg', 'SMM kg', 'Body fat %', 'Fat kg', 'Visc. lvl', 'Visc. cm2', 'LBM kg', 'TBW L', 'Bio age', 'BWI']]
        for x in in_period:
            rows.append([x['scan_date'], x['scan_time'] or 'n/a', x['condition_label'], num(x['weight_kg']), num(x['smm_kg']),
                         num(x['bf_pct']), num(x['fat_mass_kg']), num(x['visceral_level'], 0), num(x['visceral_area_cm2'], 0),
                         num(x['lbm_kg']), num(x['tbw_l']), num(x['bio_age'], 0), num(x['bwi'])])
        story.append(table(rows, [17, 11, 22, 13, 12, 14, 11, 11, 12, 12, 10, 11, 10]))
        notes = [f"{x['scan_date']}: {x['notes']}" for x in in_period if x.get('notes')]
        for n in notes:
            story.append(Paragraph(t('Scan note - ' + n), S['note']))
    else:
        story.append(Paragraph('No scans were recorded in this period.', S['body']))

    story.append(Paragraph('Baseline, previous period, latest and changes', S['H2']))
    rows = [['Metric', 'Unit', 'Baseline', 'Prev. period', 'Latest', 'vs baseline (calc)', 'vs prev. period (calc)', 'vs prev. scan (calc)']]
    for k in ('weight_kg', 'smm_kg', 'bf_pct', 'fat_mass_kg', 'visceral_level', 'visceral_area_cm2', 'lbm_kg', 'tbw_l', 'bio_age', 'bwi'):
        m = b['metrics'][k]
        d = m['decimals']
        rows.append([m['label'], m['unit'], num(m['baseline'], d), num(m['previous_period'], d), num(m['latest'], d),
                     sgn(m['change_from_baseline'], d), sgn(m['change_from_previous_period'], d), sgn(m['change_from_previous_scan'], d)])
    story.append(table(rows, [38, 10, 15, 17, 15, 22, 24, 22]))
    if b['latest']:
        story.append(Paragraph(t(f"Latest scan: {b['latest']['scan_date']} ({b['latest']['condition_label']}). "
                                 + (f"Baseline scan: {b['baseline']['scan_date']} ({b['baseline']['condition_label']})."
                                    if b['baseline'] else '')), S['note']))
        if b['baseline'] and b['latest'] and b['baseline']['condition'] != b['latest']['condition']:
            story.append(Paragraph('Latest and baseline were measured under different conditions; compare with caution.', S['note']))

    story.append(Paragraph('Segmental lean and fat mass', S['H2']))
    rows = [['Segment', 'Baseline kg', 'Prev. period kg', 'Latest kg', 'vs baseline (calc)', 'vs prev. period (calc)']]
    for k in ('lean_left_arm', 'lean_right_arm', 'lean_left_leg', 'lean_right_leg', 'lean_torso',
              'fat_left_arm', 'fat_right_arm', 'fat_left_leg', 'fat_right_leg', 'fat_torso'):
        m = b['metrics'][k]
        rows.append([m['label'], num(m['baseline'], 2), num(m['previous_period'], 2), num(m['latest'], 2),
                     sgn(m['change_from_baseline'], 2), sgn(m['change_from_previous_period'], 2)])
    story.append(table(rows, [42, 20, 24, 20, 28, 30]))
    if b['latest']:
        L = b['latest']

        def asym(a, c):
            return None if L.get(a) is None or L.get(c) is None else round(L[a] - L[c], 2)
        story.append(Paragraph(t(
            f"Left minus right lean mass in the latest scan (calc): arm {sgn(asym('lean_left_arm', 'lean_right_arm'), 2)} kg, "
            f"leg {sgn(asym('lean_left_leg', 'lean_right_leg'), 2)} kg."), S['note']))

    story.append(Paragraph('Trends (calc)', S['H2']))
    tr = b['trends']
    rows = [['Window', 'Compared scans', 'Same condition', 'Weight', 'SMM', 'Body fat %', 'Fat kg', 'Visc. level']]
    for key, lab in (('weekly', 'Weekly (about 7 days)'), ('monthly', 'Monthly (about 30 days)'), ('three_month', 'Three-month (about 90 days)')):
        x = tr.get(key)
        if not x:
            rows.append([lab, 'no scan near that date', 'n/a', 'n/a', 'n/a', 'n/a', 'n/a', 'n/a'])
            continue
        ch = x['changes']
        rows.append([lab, f"{x['from_date']} to {x['to_date']}", 'yes' if x['same_condition'] else f"no ({x['from_condition']} vs {x['to_condition']})",
                     sgn(ch.get('weight_kg')), sgn(ch.get('smm_kg')), sgn(ch.get('bf_pct')), sgn(ch.get('fat_mass_kg')),
                     sgn(ch.get('visceral_level'), 0)])
    story.append(table(rows, [34, 34, 28, 14, 12, 16, 12, 16]))
    story.append(Paragraph('A window is only shown when a scan exists within a few days of the target date. Changes inside the Evolt noise band '
                           '(weight 1 kg, SMM 0.5 kg, body fat 1 %, fat mass 0.7 kg) are within normal measurement variation.', S['note']))

    story.append(Paragraph('Progress toward targets (calc)', S['H2']))
    rows = [['Metric', 'Baseline', 'Latest', 'Target', 'Position', 'Progress to target min']]
    for x in stats.target_progress(conn):
        d = catalog.SCAN_METRICS[x['key']][2]
        rng = (f"{num(x['min'], d) if x['min'] is not None else 'any'} - {num(x['max'], d) if x['max'] is not None else 'any'}")
        rows.append([f"{x['label']} ({x['unit']})", num(x['baseline'], d), num(x['current'], d), rng,
                     {'below': 'below range', 'within': 'within range', 'above': 'above range'}.get(x['status'], 'n/a'),
                     f"{x['progress_pct']:.0f} %" if x['progress_pct'] is not None else 'n/a'])
    story.append(table(rows, [46, 18, 18, 28, 28, 28]))

    story.append(Paragraph('Charts (all scans up to the end of the period; dashed line = baseline, green band = target range)', S['H2']))
    tg = db.get_setting(conn, 'targets')
    allscans = b['scans']
    cw = CONTENT_W / 2 - 4
    ch = []
    spec = [('weight_kg', 'Body weight', 'kg', 1, tg.get('weight_kg')), ('smm_kg', 'Skeletal muscle mass', 'kg', 1, tg.get('smm_kg')),
            ('bf_pct', 'Body fat percentage', '%', 1, tg.get('bf_pct')), ('fat_mass_kg', 'Total fat mass', 'kg', 1, None),
            ('visceral_level', 'Visceral fat level', 'level', 0, tg.get('visceral_level')),
            ('visceral_area_cm2', 'Visceral fat area', 'cm2', 0, None)]
    for k, title, unit, dec, rng in spec:
        base = b['baseline'].get(k) if b['baseline'] else None
        ch.append(line_chart(title, [(x['scan_date'], x.get(k)) for x in allscans], unit, cw, baseline=base,
                             band=(rng.get('min'), rng.get('max')) if rng else None, dec=dec))
    for k, title in (('lean_left_arm', 'Left arm lean mass'), ('lean_right_arm', 'Right arm lean mass'),
                     ('lean_left_leg', 'Left leg lean mass'), ('lean_right_leg', 'Right leg lean mass'), ('lean_torso', 'Torso lean mass')):
        base = b['baseline'].get(k) if b['baseline'] else None
        ch.append(line_chart(title, [(x['scan_date'], x.get(k)) for x in allscans], 'kg', cw, baseline=base, dec=2))
    for row in chart_grid(ch):
        story.append(row)


def _section_d(story, conn, per, sect):
    ex = sect['ex']
    _h1(story, 'D. Strength Progression')
    story.append(Paragraph('Working sets only (warm-ups excluded). Weight recording method differs per exercise; "top set" is the heaviest '
                           'working set of a session (lightest assistance for assisted exercises). Volume = sum of weight x reps over working '
                           'sets (calc), in the recorded weight unit of that exercise. All-time PR columns use all history up to the end of the period.', S['note']))
    if not ex:
        story.append(Paragraph('No working sets were recorded in this period.', S['body']))
        return
    rows = [['Exercise (equipment, weight method)', 'Sess.', 'Sets', 'First kg', 'Latest kg', 'Highest kg', 'Change kg (calc)',
             'Reps first > latest', 'Reps change (calc)', 'All-time heaviest (kg x reps, date)', 'Best est. 1RM (calc)']]
    for x in ex:
        pr = x['pr']
        rows.append([f"{x['name']} ({x['equipment']}; {x['weight_mode_label']})", str(x['sessions']), str(x['working_sets']),
                     kg(x['first_weight']), kg(x['latest_weight']), kg(x['highest_weight']), sgn(x['weight_change'], 2),
                     f"{x['first_reps']} > {x['latest_reps']}", sgn(x['reps_change'], 0) if x['reps_change'] is not None else 'n/a',
                     (f"{kg(pr.get('max_weight'))} x {pr.get('max_weight_reps')} ({pr.get('max_weight_date')})"
                      if pr.get('max_weight') is not None else 'n/a'),
                     (f"{num(pr.get('best_e1rm'))} ({pr.get('best_e1rm_date')})" if pr.get('best_e1rm') is not None else 'n/a')])
    story.append(table(rows, [44, 9, 10, 11, 11, 12, 13, 15, 13, 28, 19]))
    story.append(Paragraph('Training frequency and personal records', S['H2']))
    rows = [['Exercise', 'Sessions', 'Per week (calc)', 'Total working sets', 'Total volume (calc)', 'Max reps in one set (date)']]
    for x in ex:
        pr = x['pr']
        rows.append([f"{x['name']} ({x['equipment']})", str(x['sessions']), num(x['per_week'], 2), str(x['working_sets']),
                     num(x['total_volume'], 0), f"{pr.get('max_reps')} ({pr.get('max_reps_date')})" if pr.get('max_reps') else 'n/a'])
    story.append(table(rows, [62, 14, 18, 22, 28, 38]))

    freq = [x for x in ex if x['sessions'] >= 3][:8]
    if freq:
        story.append(Paragraph('Charts: top-set weight per session for the most frequent exercises', S['H2']))
        cw = CONTENT_W / 2 - 4
        charts = [line_chart(f"{x['name']}", [(h['date'], h['top_weight']) for h in x['history']], 'kg', cw, dec=1) for x in freq]
        for row in chart_grid(charts):
            story.append(row)
        charts = [line_chart(f"{x['name']} volume", [(h['date'], h['volume']) for h in x['history']], 'kg x reps', cw, dec=0) for x in freq[:4]]
        story.append(Paragraph('Training volume per session (calc)', S['H3']))
        for row in chart_grid(charts):
            story.append(row)

    story.append(Paragraph('Training volume history per exercise (calc)', S['H2']))
    for x in ex:
        rows = [['Date', 'Working sets', 'Top set (kg x reps)', 'Total reps', 'Volume (calc)', 'Est. 1RM (calc)']]
        for h in x['history']:
            rows.append([dow(h['date']), str(h['sets']), f"{kg(h['top_weight'])} x {h['top_reps']}", str(h['total_reps']),
                         num(h['volume'], 0), num(h['e1rm'])])
        head = Paragraph(t(f"{x['name']} - {x['equipment']} - weight recorded as {x['weight_mode_label']}"), S['H3'])
        tb = table(rows, [34, 22, 34, 20, 24, 24])
        if len(rows) < 12:
            story.append(KeepTogether([head, tb]))
        else:
            story.extend([head, tb])


def _section_e(story, sect):
    _h1(story, 'E. Muscle Group Training Summary')
    story.append(Paragraph('Direct sets = working sets of exercises where the muscle is a primary target. Indirect sets = working sets where it is '
                           'a secondary target. A session counts for a muscle when it had at least one direct working set. Recovery interval = hours '
                           'between consecutive direct sessions in the period (calc).', S['note']))
    rows = [['Muscle group', 'Direct sessions', 'Direct sets', 'Indirect sets', 'Last trained (direct)', 'Avg frequency / week (calc)',
             'Recovery avg h', 'Min h', 'Max h']]
    for m in sect['muscles']:
        rows.append([m['label'], str(m['sessions']), str(m['direct_sets']), str(m['indirect_sets']), m['last_trained'] or 'n/a',
                     num(m['per_week'], 2), num(m['recovery_avg_h']), num(m['recovery_min_h']), num(m['recovery_max_h'])])
    story.append(table(rows, [38, 16, 14, 16, 26, 26, 18, 12, 12]))


def _section_f(story, conn, per):
    _h1(story, 'F. Detailed Workout History')
    story.append(Paragraph('Every recorded set of every completed or partially completed session in the period. Only sets that were confirmed '
                           'are listed. "Weight" is in kg using the weight method shown for the exercise.', S['note']))
    rows = stats.load_sets(conn, per['start'], per['end'])
    if not rows:
        story.append(Paragraph('No sessions were recorded in this period.', S['body']))
        return
    wmeta = {r['id']: dict(r) for r in conn.execute('SELECT * FROM workouts WHERE date BETWEEN ? AND ?', (per['start'], per['end']))}
    by_w: dict = {}
    for r in rows:
        by_w.setdefault(r['wid'], {}).setdefault(r['weid'], []).append(r)
    for wid, exs in by_w.items():
        w = wmeta[wid]
        bits = [f"{dow(w['date'])} - {w['name']} - {catalog.STATUSES.get(w['status'], w['status'])}",
                f"start {dt(w['started_at'])}, end {dt(w['ended_at'])}, duration {num(w['duration_min'])} min" if w['started_at']
                else 'times not recorded']
        if w['fatigue']:
            bits.append(f"fatigue {w['fatigue']}/5")
        head = [Paragraph(t(' | '.join(bits)), S['H3'])]
        extra = []
        for label, key in (('Soreness', 'soreness'), ('Pain / discomfort', 'pain_notes'), ('Notes', 'notes')):
            if w.get(key):
                extra.append(f'{label}: {w[key]}')
        if extra:
            head.append(Paragraph(t(' | '.join(extra)), S['note']))
        data = [['Exercise / set', 'Set', 'Type', 'Side', 'Weight kg', 'Reps', 'RIR', 'Status', 'Notes']]
        spans = []
        for weid, rs in exs.items():
            r0 = rs[0]
            tech = {1: 'technique good', 0: 'technique poor', None: 'technique not recorded'}[r0['technique_ok']]
            info = (f"{r0['name']} ({r0['equipment']}; {catalog.WEIGHT_MODES.get(r0['weight_mode'], r0['weight_mode'])}) - "
                    f"target {r0['target_sets']} x {r0['rep_min']}-{r0['rep_max']} - exercise {r0['westatus']} - {tech}"
                    + (' - PAIN FLAGGED' if r0['pain'] else '') + (f" - {r0['wenotes']}" if r0['wenotes'] else ''))
            data.append([PB(info)] + [''] * 8)
            spans.append(len(data) - 1)
            got = [r for r in rs if r['sid'] and r['completed']]
            if not got:
                data.append(['', 'n/a', 'n/a', 'n/a', 'n/a', 'n/a', 'n/a', 'No sets recorded', ''])
            for r in got:
                data.append(['', str(r['set_no']), 'Warm-up' if r['is_warmup'] else 'Working', r['side'], kg(r['weight_kg']),
                             str(r['reps']) if r['reps'] is not None else 'n/a', kg(r['rir']), 'Completed', r['snotes'] or ''])
        story.extend(head)
        story.append(table(data, [60, 9, 14, 11, 16, 11, 9, 20, 40], span_rows=spans, zebra=False))
        story.append(Spacer(1, 4))


def _events(conn, kinds, start, end):
    ph = ','.join('?' * len(kinds))
    return [dict(r) for r in conn.execute(
        f'SELECT * FROM events WHERE kind IN ({ph}) AND substr(ts,1,10) BETWEEN ? AND ? ORDER BY id', [*kinds, start, end])]


def _section_g(story, conn, per, sect):
    s, e = per['start'], per['end']
    _h1(story, 'G. Program and Schedule Changes')
    story.append(Paragraph('Workout template changes', S['H2']))
    ev = _events(conn, ['template', 'exercise_created', 'exercise_edit', 'settings'], s, e)
    story.append(table([['Date', 'Change']] + [[x['ts'][:16].replace('T', ' '), x['summary']] for x in ev], [28, 154]) if ev
                 else Paragraph('No template or settings changes were recorded in this period.', S['body']))

    story.append(Paragraph('Exercise substitutions and in-session changes', S['H2']))
    ev = _events(conn, ['substitution', 'exercise_added', 'exercise_removed'], s, e)
    story.append(table([['Date', 'Change']] + [[x['ts'][:16].replace('T', ' '), x['summary']] for x in ev], [28, 154]) if ev
                 else Paragraph('No substitutions, additions or removals during sessions in this period.', S['body']))

    rows = sect['cons']['rows']
    sk = [r for r in rows if r['status'] == 'skipped' and not r['rescheduled_to']]
    story.append(Paragraph('Skipped sessions', S['H2']))
    story.append(table([['Date', 'Planned workout', 'Reason']] + [[dow(r['date']), r['name'] or 'n/a', r['skip_reason'] or 'n/a'] for r in sk],
                       [38, 50, 94]) if sk else Paragraph('No skipped sessions in this period.', S['body']))

    rs = [r for r in rows if r['rescheduled_to'] or r['rescheduled_from']]
    story.append(Paragraph('Rescheduled sessions', S['H2']))
    story.append(table([['Date', 'Workout', 'Moved']] + [[dow(r['date']), r['name'] or 'n/a',
                                                         f"moved to {r['rescheduled_to']}" if r['rescheduled_to'] else f"moved from {r['rescheduled_from']}"]
                                                        for r in rs], [38, 50, 94]) if rs else
                 Paragraph('No rescheduled sessions in this period.', S['body']))

    story.append(Paragraph('Manual overrides and schedule explanations', S['H2']))
    ev = _events(conn, ['override', 'manual_add', 'rest', 'restore', 'skip', 'reschedule', 'auto_skip'], s, e)
    story.append(table([['Date', 'Event (rule-based explanation shown at the time)']] +
                       [[x['ts'][:16].replace('T', ' '), x['summary']] for x in ev], [28, 154]) if ev
                 else Paragraph('No manual overrides or schedule changes were recorded in this period.', S['body']))

    story.append(Paragraph('Weight progression suggestions and what was actually used', S['H2']))
    story.append(Paragraph('Suggestion = output of the fixed double-progression rules at the start of each session (calc). "Actual" = heaviest '
                           'recorded working set. Suggestions that needed confirmation (RIR or technique not recorded) are marked.', S['note']))
    q = conn.execute(
        "SELECT w.date, we.id AS weid, we.name, we.equipment, we.suggestion, we.weight_mode FROM workout_exercises we "
        "JOIN workouts w ON w.id = we.workout_id WHERE w.status IN ('completed','partial') AND we.status!='removed' "
        "AND w.date BETWEEN ? AND ? AND we.suggestion IS NOT NULL ORDER BY w.date, we.position", (s, e)).fetchall()
    rows_s = [['Date', 'Exercise', 'Last kg', 'Rule outcome', 'Sugg. kg', 'Confirm', 'Actual kg', 'Reason']]
    for r in q:
        sg = json.loads(r['suggestion'])
        top = conn.execute('SELECT weight_kg, weight_kg IS NULL AS nul FROM sets WHERE workout_exercise_id=? AND completed=1 AND is_warmup=0 '
                           'ORDER BY weight_kg ' + ('ASC' if r['weight_mode'] == 'assisted' else 'DESC') + ' LIMIT 1', (r['weid'],)).fetchone()
        rows_s.append([r['date'], f"{r['name']} ({r['equipment']})", kg(sg.get('last_weight')), sg.get('label', 'n/a'),
                       kg(sg.get('suggested_weight')), 'yes' if sg.get('needs_confirmation') else 'no',
                       kg(top['weight_kg']) if top else 'n/a', sg.get('reason') or ''])
    story.append(table(rows_s, [17, 36, 11, 20, 13, 13, 13, 58]) if len(rows_s) > 1 else
                 Paragraph('No suggestions were generated in this period.', S['body']))

    story.append(Paragraph('Actual weight adjustments between sessions (calc)', S['H2']))
    rows_a = [['Exercise', 'Date', 'Previous top kg', 'New top kg', 'Change kg']]
    for x in sect['ex']:
        for a, b in zip(x['history'], x['history'][1:]):
            if a['top_weight'] is not None and b['top_weight'] is not None and a['top_weight'] != b['top_weight']:
                rows_a.append([f"{x['name']} ({x['equipment']})", b['date'], kg(a['top_weight']), kg(b['top_weight']),
                               sgn(b['top_weight'] - a['top_weight'], 2)])
    story.append(table(rows_a, [64, 22, 28, 24, 24]) if len(rows_a) > 1 else
                 Paragraph('No change in top working weight between consecutive sessions in this period.', S['body']))


def _section_h(story, conn, per, sect):
    s, e = per['start'], per['end']
    _h1(story, 'H. Recovery and Training Notes')
    ws = [dict(r) for r in conn.execute("SELECT * FROM workouts WHERE date BETWEEN ? AND ? AND (fatigue IS NOT NULL OR soreness IS NOT NULL "
                                        "OR pain_notes IS NOT NULL OR notes IS NOT NULL) ORDER BY date", (s, e))]
    story.append(Paragraph('Session notes: fatigue, soreness, pain or discomfort (recorded)', S['H2']))
    if ws:
        story.append(table([['Date', 'Workout', 'Fatigue (1-5)', 'Soreness', 'Pain / discomfort', 'Notes']] +
                           [[dow(w['date']), w['name'] or 'n/a', str(w['fatigue']) if w['fatigue'] else 'n/a', w['soreness'] or 'n/a',
                             w['pain_notes'] or 'n/a', w['notes'] or 'n/a'] for w in ws], [30, 24, 14, 32, 40, 42]))
    else:
        story.append(Paragraph('No session notes were recorded in this period.', S['body']))

    pains = [dict(r) for r in conn.execute(
        "SELECT w.date, we.name, we.equipment, we.notes FROM workout_exercises we JOIN workouts w ON w.id=we.workout_id "
        "WHERE we.pain=1 AND w.date BETWEEN ? AND ? ORDER BY w.date", (s, e))]
    story.append(Paragraph('Exercises flagged for pain or discomfort (recorded)', S['H2']))
    story.append(table([['Date', 'Exercise', 'Note']] + [[dow(p['date']), f"{p['name']} ({p['equipment']})", p['notes'] or 'n/a'] for p in pains],
                       [34, 70, 78]) if pains else Paragraph('No exercise was flagged for pain in this period.', S['body']))

    poor = [dict(r) for r in conn.execute(
        "SELECT w.date, we.name, we.equipment FROM workout_exercises we JOIN workouts w ON w.id=we.workout_id "
        "WHERE we.technique_ok=0 AND w.date BETWEEN ? AND ? ORDER BY w.date", (s, e))]
    if poor:
        story.append(Paragraph('Exercises marked with poor technique (recorded)', S['H2']))
        story.append(table([['Date', 'Exercise']] + [[dow(p['date']), f"{p['name']} ({p['equipment']})"] for p in poor], [34, 148]))

    story.append(Paragraph('Reduced performance (calc)', S['H2']))
    dec = stats.decreases(conn, s, e)
    story.append(table([['Exercise', 'From', 'To', 'Est. 1RM before', 'Est. 1RM after']] +
                       [[f"{d['name']} ({d['equipment']})", d['from_date'], d['to_date'], num(d['from']), num(d['to'])] for d in dec],
                       [70, 24, 24, 32, 32]) if dec else
                 Paragraph('No exercise showed a drop of more than 3 % in estimated 1RM between consecutive sessions.', S['body']))

    story.append(Paragraph('Extended training breaks (calc)', S['H2']))
    gaps = sect['cons']['gaps']
    story.append(table([['After session on', 'Next session on', 'Days between']] + [[g['from'], g['to'], str(g['days'])] for g in gaps], [50, 50, 40])
                 if gaps else Paragraph('No break of 5 or more days between sessions in this period.', S['body']))


def _appendix(story, conn, per, sect):
    _h1(story, 'Appendix A. Complete Body Scan Records')
    scans = [x for x in sect['body']['scans'] if per['start'] <= x['scan_date'] <= per['end']]
    base = sect['body']['baseline']
    if base and base not in scans:
        scans = [base] + scans
    if not scans:
        story.append(Paragraph('No scans to list.', S['body']))
    for i in range(0, len(scans), 5):
        chunk = scans[i:i + 5]
        rows = [['Metric'] + [x['scan_date'] + (' (baseline)' if x['is_baseline'] else '') for x in chunk]]
        rows.append(['Time / condition'] + [f"{x['scan_time'] or 'n/a'} / {x['condition_label']}" for x in chunk])
        for k, (label, unit, dec, _) in catalog.SCAN_METRICS.items():
            rows.append([f'{label} ({unit})'] + [num(x.get(k), dec) for x in chunk])
        story.append(table(rows, [50] + [26] * len(chunk)))
        story.append(Spacer(1, 6))
    _h1(story, 'Appendix B. Definitions')
    rows = [['Term', 'Meaning']]
    for k, v in catalog.WEIGHT_MODES.items():
        rows.append([v, {
            'barbell_total': 'Total load on the bar including the bar itself.',
            'dumbbell_each': 'Weight of ONE dumbbell (a pair is twice this number).',
            'plate_per_side': 'Plates loaded on ONE side of the machine (total is about double, plus sled).',
            'plate_total': 'Total plate load on a plate-loaded machine.',
            'stack': 'Selected weight on a cable or selectorised machine stack.',
            'bodyweight_added': 'Extra load added to bodyweight; n/a or 0 means bodyweight only.',
            'assisted': 'Counter-weight assistance; LESS assistance is progress.'}[k]])
    rows += [['Working set', 'A confirmed set that is not marked warm-up. Only these count for volume, PRs and progression.'],
             ['RIR', 'Reps in reserve: how many more reps could have been done. Optional; n/a if not recorded.'],
             ['Volume (calc)', 'Sum of recorded weight x reps over working sets. Uses the exercise\'s own weight method, so it is not comparable across methods.'],
             ['Estimated 1RM (calc)', 'Epley: weight x (1 + reps / 30). Not calculated for assisted or zero-load sets.'],
             ['Completion percentage', 'Completed sessions divided by completed + partial + skipped sessions. Rescheduled sessions are excluded.'],
             ['Partial session', 'Some exercises incomplete. Counts as done for the rotation when at least 50 % of target working sets were completed.'],
             ['Double progression', 'Keep the weight until every working set reaches the top of the rep range (with about 1-2 RIR and good technique), then add the smallest practical increment.']]
    story.append(table(rows, [46, 136]))
