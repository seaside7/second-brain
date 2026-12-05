"""PT. Buana Indah Mulia (BIM Travel) ticket invoice (invoice beli) generator.

Same layout as the Batam BIM invoice (A4, Helvetica, navy table). Amounts come
from column J (Original Price / COGS) of the city tab in "Perhitungan Tiket.xlsx",
one line per passenger plus any "Extend" rows.

Usage:
    python bim_invoice.py --tab makassar --no IV10-TK-K00477
    python bim_invoice.py --tab makassar --no IV10-TK-K00477 --date 2026-10-10 --due-days 7
    python bim_invoice.py --tab makassar --xlsx local.xlsx --stamp docs/bimstamp.png

--no is BIM's real invoice number; when omitted the field is left blank.
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib.colors import Color, white, black
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ticket_invoice import REPO_ROOT, OUT_DIR, load_workbook, rupiah, normalize_name, block_rows  # noqa: E402

DEFAULT_STAMP = REPO_ROOT / 'docs' / 'bimstamp.png'

NAVY = Color(11 / 255, 61 / 255, 110 / 255)
GREY = Color(68 / 255, 68 / 255, 68 / 255)
GRID = Color(208 / 255, 213 / 255, 221 / 255)
STRIPE = Color(242 / 255, 244 / 255, 247 / 255)

PAGE_W, PAGE_H = A4
TBL_X0, TBL_X1 = 51.0, 544.3
COL_NO, COL_AMT = 79.4, 425.2
HEAD_H, ROW_H = 20.0, 30.0
P1_TABLE_TOP, PN_TABLE_TOP = 248.6, 45.7
PAGE_BOTTOM = 778.6  # last row must end here or above
FOOTER_H = 205.0     # total + bank + stamp block

BULAN = ['januari', 'februari', 'maret', 'april', 'mei', 'juni', 'juli',
         'agustus', 'september', 'oktober', 'november', 'desember']
BLN = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des']

CUSTOMER = {
    'to': 'SAID ISKANDAR MR',
    'address': ['KL ABDUL JABAR NO 117 KEDONDONG JAGAKARSA', 'JAKARTA'],
    'phone': '081287373770',
    'customer_no': '10C-S00013',
    'res': '-',
    'attn': 'MR SAID',
}


def parse_tgl(v) -> date | None:
    m = re.search(r'(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})', str(v or ''))
    if not m or m.group(2).lower() not in BULAN:
        return None
    return date(int(m.group(3)), BULAN.index(m.group(2).lower()) + 1, int(m.group(1)))


def trip_range(d1: date, d2: date) -> str:
    if (d1.month, d1.year) == (d2.month, d2.year):
        return f'{d1.day}-{d2.day} {BLN[d1.month - 1]} {d1.year}'
    if d1.year == d2.year:
        return f'{d1.day} {BLN[d1.month - 1]}-{d2.day} {BLN[d2.month - 1]} {d1.year}'
    return f'{d1.day} {BLN[d1.month - 1]} {d1.year}-{d2.day} {BLN[d2.month - 1]} {d2.year}'


def display_name(raw: str) -> str:
    return normalize_name(raw)  # "Name, Mrs" -> "Mrs. Name"


def read_lines(wb, tab: str, part: str = 'main'):
    ws = next((w for w in wb.worksheets if w.title.lower() == tab.lower()), None)
    if ws is None:
        sys.exit(f'Tab "{tab}" not found. Tabs: {[w.title for w in wb.worksheets]}')
    go = back = None
    route = airline = None
    lines, last_pax_row = [], None
    for r in block_rows(ws, part):
        name, rute, cogs = ws[f'B{r}'].value, ws[f'C{r}'].value, ws[f'J{r}'].value
        if not name or cogs in (None, ''):
            continue
        go = go or parse_tgl(ws[f'D{r}'].value)
        back = back or parse_tgl(ws[f'G{r}'].value)
        if rute:
            route = route or str(rute).strip()
            airline = airline or re.sub(r'\s*\(.*?\)', '', str(ws[f'F{r}'].value or '')).strip()
            lines.append({'row': r, 'name': display_name(name), 'amount': float(cogs)})
            last_pax_row = r
        elif str(name).strip().lower() == 'extend' and last_pax_row:
            who = normalize_name(ws[f'B{last_pax_row}'].value)
            ret = parse_tgl(ws[f'G{last_pax_row}'].value)
            desc = f'Perubahan tanggal kembali a.n. {who}'
            if ret:
                desc += f' (kembali {ret.day} {BLN[ret.month - 1]} {ret.year})'
            lines.append({'row': r, 'name': 'Extend', 'desc': desc, 'amount': float(cogs)})
    if not lines:
        sys.exit(f'No rows found in tab "{ws.title}" ({part}).')
    airline = airline or 'Garuda'
    when = f', {trip_range(go, back)}' if go and back else ''
    for ln in lines:
        ln.setdefault('desc', f'Tiket PP {route} ({airline}){when}')
    return ws.title, airline, lines


def render(tab, airline, lines, inv_no, inv_date, due, stamp: Path | None, out: Path):
    c = canvas.Canvas(str(out), pagesize=A4)
    Y = lambda top: PAGE_H - top  # noqa: E731

    def txt(x, base, s, font, size, color=black, align='left'):
        c.setFont(font, size)
        c.setFillColor(color)
        (c.drawRightString if align == 'right' else c.drawString)(x, Y(base), s)

    def hline(x0, x1, top, color, w):
        c.setStrokeColor(color)
        c.setLineWidth(w)
        c.line(x0, Y(top), x1, Y(top))

    def vline(x, top, bottom, color, w):
        c.setStrokeColor(color)
        c.setLineWidth(w)
        c.line(x, Y(top), x, Y(bottom))

    # ---- page 1 header
    txt(59.86, 58.69, 'PT. BUANA INDAH MULIA', 'Helvetica-Bold', 13, NAVY)
    txt(535.42, 61.69, 'INVOICE', 'Helvetica-Bold', 16, NAVY, 'right')
    txt(59.86, 72.19, '(BIM Travel)', 'Helvetica-Bold', 9.5, GREY)
    txt(59.86, 84.19, 'Mangga Dua Square, Ground Floor Blok A 102-103', 'Helvetica', 8.5, GREY)
    txt(59.86, 95.69, 'Jl. Gunung Sahari Raya No. 1, Jakarta Pusat', 'Helvetica', 8.5, GREY)
    hline(51.4, 543.9, 108.0, NAVY, 1.3)

    no_w = stringWidth(inv_no, 'Helvetica-Bold', 10)
    txt(543.92 - no_w, 126.99, 'No. ', 'Helvetica', 10, black, 'right')
    if inv_no:
        txt(543.92, 126.99, inv_no, 'Helvetica-Bold', 10, black, 'right')

    left = [('Date', inv_date.strftime('%d/%m/%Y')), ('Due Date', due.strftime('%d/%m/%Y')),
            ('Customer#', CUSTOMER['customer_no']), ('Res#', CUSTOMER['res']),
            ('Page', '1'), ('Attn', CUSTOMER['attn'])]
    for i, (k, v) in enumerate(left):
        b = 147.49 + i * 14.5
        txt(63.02, b, k, 'Helvetica', 8.5)
        txt(125.4, b, f': {v}', 'Helvetica', 8.5)
    txt(261.45, 147.49, 'TO', 'Helvetica', 8.5)
    txt(301.13, 147.49, f": {CUSTOMER['to']}", 'Helvetica', 8.5)
    txt(301.13, 161.99, CUSTOMER['address'][0], 'Helvetica', 8.5)
    txt(301.13, 174.49, CUSTOMER['address'][1], 'Helvetica', 8.5)
    txt(301.13, 188.99, CUSTOMER['phone'], 'Helvetica', 8.5)
    txt(261.45, 203.49, 'Rem', 'Helvetica', 8.5)
    txt(301.13, 203.49, f': {airline.upper()}', 'Helvetica', 8.5)
    hline(51.4, 543.9, 239.6, GRID, 0.6)

    # ---- table, split across pages like the reference
    def draw_rows(top, rows, start_no, header):
        y = top
        if header:
            c.setFillColor(NAVY)
            c.rect(TBL_X0, Y(y + HEAD_H), TBL_X1 - TBL_X0, HEAD_H, stroke=0, fill=1)
            txt(56.02, y + 12.29, 'No', 'Helvetica-Bold', 8.3, white)
            txt(84.37, y + 12.29, 'Nama / Keterangan', 'Helvetica-Bold', 8.3, white)
            txt(430.2, y + 12.29, 'Jumlah', 'Helvetica-Bold', 8.3, white)
            y += HEAD_H
        for i, ln in enumerate(rows):
            c.setFillColor(STRIPE if i % 2 else white)
            c.rect(TBL_X0, Y(y + ROW_H), TBL_X1 - TBL_X0, ROW_H, stroke=0, fill=1)
            txt(56.02, y + 12.29, str(start_no + i), 'Helvetica', 8.3)
            txt(84.37, y + 12.29, ln['name'], 'Helvetica-Bold', 8.3)
            txt(84.37, y + 23.29, ln['desc'], 'Helvetica', 8.3)
            txt(538.25, y + 12.29, rupiah(ln['amount']), 'Helvetica', 8.3, black, 'right')
            y += ROW_H
        bottom = y
        hline(TBL_X0, TBL_X1, top, GRID, 0.4)
        yy = top + (HEAD_H if header else 0)
        while yy <= bottom + 0.01:
            hline(TBL_X0, TBL_X1, yy, GRID, 0.4)
            yy += ROW_H
        for x in (TBL_X0, COL_NO, COL_AMT, TBL_X1):
            vline(x, top, bottom, GRID, 0.4)
        return bottom

    remaining, no, top, first = list(lines), 1, P1_TABLE_TOP, True
    while True:
        avail = PAGE_BOTTOM - top - (HEAD_H if first else 0)
        fit = int(avail // ROW_H)
        chunk, remaining = remaining[:fit], remaining[fit:]
        bottom = draw_rows(top, chunk, no, first)
        no += len(chunk)
        if not remaining:
            break
        c.showPage()
        top, first = PN_TABLE_TOP, False

    if bottom + FOOTER_H > PAGE_H - 40:
        c.showPage()
        bottom = PN_TABLE_TOP - 4

    # ---- total, bank, stamp
    total = sum(ln['amount'] for ln in lines)
    hline(TBL_X0, TBL_X1, bottom + 4.0, NAVY, 1.0)
    txt(419.2, bottom + 20.49, 'TOTAL INVOICE', 'Helvetica-Bold', 10.5, black, 'right')
    txt(538.25, bottom + 21.49, rupiah(total), 'Helvetica-Bold', 11.5, NAVY, 'right')
    txt(51.35, bottom + 47.29, 'Pembayaran dapat ditransfer ke rekening:', 'Helvetica-Bold', 8.3)
    for i, (k, v) in enumerate([('Bank BCA', '5910301065'), ('Bank Mandiri', '1200007263879'),
                                ('a.n.', 'PT. Buana Indah Mulia')]):
        txt(122.22, bottom + 62.29 + i * 13, k, 'Helvetica-Bold', 8.3)
        txt(201.59, bottom + 61.99 + i * 13, v, 'Helvetica', 8.0, GREY)
    if stamp and stamp.exists():
        c.drawImage(str(stamp), 215.0, Y(bottom + 201.3), 165.0, 83.0,
                    mask='auto', preserveAspectRatio=True, anchor='sw')
    elif stamp:
        print(f'  ! stamp not found at {stamp}, left blank')

    c.showPage()
    c.save()
    return total


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tab', required=True)
    ap.add_argument('--no', default='', help="BIM's invoice number (blank if omitted)")
    ap.add_argument('--date', help='Invoice date YYYY-MM-DD (default today)')
    ap.add_argument('--due-days', type=int, default=7)
    ap.add_argument('--stamp', default=str(DEFAULT_STAMP))
    ap.add_argument('--xlsx')
    ap.add_argument('--out-dir', default=str(OUT_DIR))
    a = ap.parse_args()

    inv_date = date.fromisoformat(a.date) if a.date else date.today()
    wb = load_workbook(a.xlsx)
    tab, airline, lines = read_lines(wb, a.tab)
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f'invoice-beli-{tab.lower()}.pdf'
    total = render(tab, airline, lines, a.no, inv_date, inv_date + timedelta(days=a.due_days),
                   Path(a.stamp) if a.stamp else None, out)
    print(f'{tab}: No. {a.no or "(blank)"} | {len(lines)} lines | {rupiah(total)} -> {out}')


if __name__ == '__main__':
    main()
