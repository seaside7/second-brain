"""Travelelo flight-ticket sales invoice (invoice jual) generator.

Reproduces the layout of the Batam reference invoice (Letter size, Inter font,
Travelelo logo + stamp) and fills it from one city tab of the
"Perhitungan Tiket.xlsx" workbook in Drive.

Usage:
    python ticket_invoice.py --tab makassar
    python ticket_invoice.py --tab makassar --date 2026-11-29 --seq 1
    python ticket_invoice.py --tab makassar --price-col K --admin-fee 0
    python ticket_invoice.py --tab makassar --xlsx path/to/local.xlsx
    python ticket_invoice.py --all            # every city tab

Source columns per tab (row 3 onward, stops at the "Total" row):
    B Nama  C Rute  F Kelas (airline)  J Original Price (COGS)  K Harga
Rows whose name is "Extend" (no route) are skipped, as in the Batam invoice.
"""
from __future__ import annotations

import argparse
import io
import re
import sys
from datetime import date
from pathlib import Path

from reportlab.lib.colors import Color
from reportlab.lib.pagesizes import letter
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kerning import Kerner  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = SKILL_DIR.parent.parent.parent
ASSETS = SKILL_DIR / 'assets'
OUT_DIR = REPO_ROOT / 'docs' / 'tickets'
TOKEN_FILE = REPO_ROOT / '.agent' / 'workspaces' / 'personal' / 'token_drive.json'
SHEET_FILE_ID = '1acSiXJUcr2eaf60DWrBwIGQfwfFDCnwR'  # Perhitungan Tiket.xlsx

CITY_TABS = ['batam', 'makassar', 'Balikpapan', 'Manado', 'medan', 'denpasar',
             'pontianak', 'kendari', 'kupang', 'Lombok']

BULAN = ['Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli',
         'Agustus', 'September', 'Oktober', 'November', 'Desember']

# Seller bank blocks. BNI for batam..Manado, Seabank from medan onward.
BANK_HOLDER = 'Said Iskandar'
BNI = {'name': 'BNI BANK', 'account': '2017667507', 'branch': 'Cabang Kelapa Gading'}
SEABANK = {'name': 'SEABANK', 'account': '9017 1847 3983', 'branch': None}
SEABANK_TABS = {'medan', 'denpasar', 'pontianak', 'kendari', 'kupang', 'lombok'}


def bank_for(tab: str) -> dict:
    return SEABANK if tab.lower() in SEABANK_TABS else BNI


def block_rows(ws, part: str = 'main'):
    """Row numbers of one block: 'main' = rows above the Total row,
    'tambahan' = additional passengers listed below it."""
    total_row = next((r for r in range(3, ws.max_row + 1)
                      if str(ws[f'I{r}'].value or '').strip().lower() == 'total'), ws.max_row + 1)
    if part == 'tambahan':
        return range(total_row + 1, ws.max_row + 1)
    return range(3, total_row)
PHONE = '+62 812 873 7370'

# Colours (Tailwind slate palette, as rendered in the reference)
INK = Color(15 / 255, 23 / 255, 42 / 255)        # #0f172a
LABEL = Color(39 / 255, 45 / 255, 55 / 255)      # #272d37
BORDER = Color(226 / 255, 232 / 255, 240 / 255)  # #e2e8f0
RULE = Color(248 / 255, 250 / 255, 252 / 255)    # #f8fafc

PAGE_W, PAGE_H = letter  # 612 x 792
LEFT, RIGHT = 40.5, 572.25

# Table geometry (x of each vertical border, 0.75pt wide)
COL_X = [40.5, 70.5, 153.0, 342.75, 376.5, 481.5, 571.5]
BORDER_W = 0.75
HEADER_ROW_H = 23.25
ROW_H = 24.0
PAX_LINE_H = 12.75
PAX_BASE_LINES = 4  # line count in the reference; layout below shifts by the difference


KERN: dict[str, Kerner] = {}


def register_fonts():
    for name, file in [('Inter', 'Inter-Regular.ttf'),
                       ('Inter-SemiBold', 'Inter-SemiBold.ttf'),
                       ('Inter-Bold', 'Inter-Bold.ttf')]:
        if name in KERN:
            continue
        pdfmetrics.registerFont(TTFont(name, str(ASSETS / 'fonts' / file)))
        KERN[name] = Kerner(str(ASSETS / 'fonts' / file))


def text_width(s: str, font: str, size: float, tracking: float = 0.0, tnum: bool = False) -> float:
    return KERN[font].positions(s, size, tracking, tnum)[1]


def rupiah(n: float) -> str:
    return 'Rp ' + f'{int(round(n)):,}'.replace(',', '.')


def tanggal(d: date) -> str:
    return f'{d.day} {BULAN[d.month - 1]} {d.year}'


def normalize_name(raw: str) -> str:
    """'Peny Novarina, Mrs' -> 'Mrs. Peny Novarina'; 'Mrs.Cahyarini' -> 'Mrs. Cahyarini'."""
    s = ' '.join(str(raw).split())
    m = re.match(r'^(.*?),\s*(Mrs|Mstr|Miss|Ms|Mr)\.?$', s, re.I)
    if m:
        s = f'{m.group(2).capitalize()}. {m.group(1).strip()}'
    s = re.sub(r'^(Mrs|Mstr|Miss|Ms|Mr)\b\.?\s*', lambda t: t.group(1).capitalize() + '. ', s, flags=re.I)
    return s


# ---------------------------------------------------------------- data source

def load_workbook(xlsx: str | None):
    import openpyxl
    if xlsx:
        return openpyxl.load_workbook(xlsx, data_only=True)
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseDownload
    creds = Credentials.from_authorized_user_file(str(TOKEN_FILE))
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        TOKEN_FILE.write_text(creds.to_json(), encoding='utf-8')
    drive = build('drive', 'v3', credentials=creds, cache_discovery=False)
    buf = io.BytesIO()
    dl = MediaIoBaseDownload(buf, drive.files().get_media(fileId=SHEET_FILE_ID))
    done = False
    while not done:
        _, done = dl.next_chunk()
    buf.seek(0)
    return openpyxl.load_workbook(buf, data_only=True)


def read_tab(wb, tab: str, price_col: str, part: str = 'main'):
    ws = next((w for w in wb.worksheets if w.title.lower() == tab.lower()), None)
    if ws is None:
        sys.exit(f'Tab "{tab}" not found. Tabs: {[w.title for w in wb.worksheets]}')
    pax, route, airline, prices = [], None, None, []
    for r in block_rows(ws, part):
        name = ws[f'B{r}'].value
        rute = ws[f'C{r}'].value
        if not name or not rute:
            continue  # blank / Extend rows
        pax.append(normalize_name(name))
        route = route or str(rute).strip()
        airline = airline or re.sub(r'\s*\(.*?\)', '', str(ws[f'F{r}'].value or '')).strip()
        prices.append(float(ws[f'{price_col}{r}'].value or 0))
    if not pax:
        sys.exit(f'No passengers found in tab "{ws.title}" ({part}).')
    unit = max(set(prices), key=prices.count)
    if len(set(prices)) > 1:
        print(f'  ! {ws.title}: mixed unit prices {sorted(set(prices))}, using most common {unit:,.0f}')
    return {'tab': ws.title, 'passengers': pax, 'route': route,
            'airline': airline or 'Garuda', 'unit_price': unit}


# ---------------------------------------------------------------- rendering

def wrap(text: str, font: str, size: float, max_w: float):
    lines, cur = [], ''
    for word in text.split(' '):
        trial = f'{cur} {word}' if cur else word
        if text_width(trial, font, size) <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def render(data: dict, inv_no: str, inv_date: date, admin_fee: float, out: Path):
    register_fonts()
    c = canvas.Canvas(str(out), pagesize=letter)
    c.setTitle('Invoice')
    Y = lambda top: PAGE_H - top  # noqa: E731  (layout measured top-down)

    def text(x, base, s, font, size, color=INK, align='left', tracking=0.0, tnum=False):
        """Glyph-positioned text: GPOS kerning, letter-spacing and tabular digits
        applied so spacing matches the browser-rendered reference."""
        xs, w = KERN[font].positions(s, size, tracking, tnum)
        if align == 'right':
            x -= w - tracking  # browsers don't count trailing letter-spacing at the edge
        t = c.beginText()
        t.setFont(font, size)
        t.setFillColor(color)
        for ch, dx in zip(s, xs):
            t.setTextOrigin(x + dx, Y(base))
            t.textOut(ch)
        c.drawText(t)

    def hrect(x0, top, x1, bottom, color):
        c.setFillColor(color)
        c.rect(x0, Y(bottom), x1 - x0, bottom - top, stroke=0, fill=1)

    # Header
    text(LEFT, 51.75, 'Invoice', 'Inter-Bold', 13.2, tracking=-0.02 * 13.2)
    text(LEFT, 77.25, inv_no, 'Inter-Bold', 9.6)
    text(LEFT, 91.5, 'Tanggal: ', 'Inter', 9.6, LABEL)
    text(LEFT + text_width('Tanggal: ', 'Inter', 9.6), 91.5,
         tanggal(inv_date), 'Inter-Bold', 9.6)
    c.drawImage(str(ASSETS / 'travelelo-logo.png'), 462.75, Y(64.5), 109.5, 27.0, mask='auto')
    hrect(LEFT, 111.0, RIGHT, 112.5, RULE)

    # Passenger list
    text(LEFT, 132.75, 'Flight Ticket', 'Inter-SemiBold', 11.4)
    text(LEFT, 153.0, 'DAFTAR PENUMPANG', 'Inter-Bold', 8.4, LABEL, tracking=0.04 * 8.4)
    pax_lines = wrap(', '.join(data['passengers']), 'Inter', 9.6, 564.75 - 47.85)
    box_top = 159.4
    box_bottom = 223.1 + (len(pax_lines) - PAX_BASE_LINES) * PAX_LINE_H
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.75)
    c.roundRect(40.9, Y(box_bottom), 571.9 - 40.9, box_bottom - box_top, 6, stroke=1, fill=0)
    for i, ln in enumerate(pax_lines):
        text(47.85, 175.5 + i * PAX_LINE_H, ln, 'Inter', 9.6)
    dy = box_bottom - 223.1  # everything below shifts with the passenger box

    # Payment table
    text(LEFT, 239.25 + dy, 'DETAIL PEMBAYARAN', 'Inter-Bold', 8.4, LABEL, tracking=0.04 * 8.4)
    qty = len(data['passengers'])
    items = [('1', 'Flight Ticket',
              f"{data['airline']} (Adult), {data['route']}",
              str(qty), data['unit_price'], data['unit_price'] * qty)]
    t_top = 246.0 + dy
    rows_bottom = t_top + HEADER_ROW_H + len(items) * ROW_H
    row_lines = [t_top] + [t_top + HEADER_ROW_H + i * ROW_H for i in range(len(items) + 1)]
    for yl in row_lines:
        hrect(COL_X[0], yl, COL_X[-1] + BORDER_W, yl + BORDER_W, BORDER)
    for xl in COL_X:
        hrect(xl, t_top, xl + BORDER_W, rows_bottom + BORDER_W, BORDER)

    head_base = 261.0 + dy
    for x, label in zip([46.64, 76.64, 159.2, 348.8, 382.9, 487.4],
                        ['No', 'Type of Item', 'Item Description', 'Qty',
                         'Price per unit Rp', 'Total Rp']):
        text(x, head_base, label, 'Inter-SemiBold', 9.0)
    for i, (no, typ, desc, q, unit, tot) in enumerate(items):
        b = 284.25 + dy + i * ROW_H
        text(46.64, b, no, 'Inter', 9.0)
        text(76.64, b, typ, 'Inter', 9.0)
        text(159.2, b, desc, 'Inter', 9.0)
        text(348.8, b, q, 'Inter', 9.0)
        text(475.8, b, rupiah(unit), 'Inter', 9.0, align='right')
        text(566.1, b, rupiah(tot), 'Inter', 9.0, align='right')
    dy += (len(items) - 1) * ROW_H

    # Totals
    subtotal = sum(it[5] for it in items)
    payment = subtotal + admin_fee
    text(407.25, 307.5 + dy, 'TOTAL', 'Inter-SemiBold', 8.16, LABEL)
    text(RIGHT, 309.0 + dy, rupiah(subtotal), 'Inter', 9.0, align='right', tnum=True)
    text(407.25, 320.25 + dy, 'ADMINISTRATION FEE', 'Inter-SemiBold', 8.16, LABEL)
    text(RIGHT, 321.75 + dy, rupiah(admin_fee), 'Inter', 9.0, align='right', tnum=True)
    hrect(407.25, 324.0 + dy, RIGHT, 324.75 + dy, BORDER)
    text(407.25, 337.5 + dy, 'PAYMENT', 'Inter-Bold', 9.84)
    text(407.25, 349.5 + dy, 'AMOUNT', 'Inter-Bold', 9.84)
    text(RIGHT, 337.5 + dy, rupiah(payment), 'Inter-Bold', 9.84, align='right', tnum=True)

    # Dashed divider
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.75)
    c.setDash(2.25, 1.5)
    c.line(LEFT, Y(358.875 + dy), RIGHT, Y(358.875 + dy))
    c.setDash()

    # Bank details
    text(LEFT, 374.25 + dy, 'Silahkan Melakukan Pembayaran Ke Rekening:', 'Inter-Bold', 9.36)
    bank = bank_for(data['tab'])
    text(LEFT, 389.25 + dy, bank['name'], 'Inter-Bold', 8.64, LABEL)
    text(LEFT, 401.25 + dy, f"No. Rekening: {bank['account']}", 'Inter', 8.64, LABEL)
    if bank['branch']:
        text(LEFT, 412.5 + dy, bank['branch'], 'Inter', 8.64, LABEL)
    else:
        dy -= 11.25  # no branch line: close the gap
    text(LEFT, 424.5 + dy, f'a.n. {BANK_HOLDER}', 'Inter', 8.64, LABEL)

    # Stamp + phone
    c.drawImage(str(ASSETS / 'travelelo-stamp.png'), 40.5, Y(552.0 + dy), 123.0, 116.25, mask='auto')
    text(RIGHT, 539.25 + dy, f'Phone: {PHONE}', 'Inter', 8.64, LABEL, align='right')

    c.showPage()
    c.save()
    return subtotal, payment


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--tab', help='City tab name, e.g. makassar')
    g.add_argument('--all', action='store_true', help='Generate every city tab')
    ap.add_argument('--date', help='Invoice date YYYY-MM-DD (default: today)')
    ap.add_argument('--seq', type=int, default=1, help='Sequence for #INV<YYYYMMDD><seq> (default 1)')
    ap.add_argument('--price-col', default='K', choices=['J', 'K'],
                    help='K = Harga with margin (default, selling price), J = Original Price (COGS)')
    ap.add_argument('--admin-fee', type=float, default=0)
    ap.add_argument('--xlsx', help='Local workbook instead of downloading from Drive')
    ap.add_argument('--out-dir', default=str(OUT_DIR))
    a = ap.parse_args()

    inv_date = date.fromisoformat(a.date) if a.date else date.today()
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    wb = load_workbook(a.xlsx)
    tabs = CITY_TABS if a.all else [a.tab]
    for i, tab in enumerate(tabs):
        data = read_tab(wb, tab, a.price_col)
        inv_no = f'#INV{inv_date:%Y%m%d}{a.seq + i:04d}'
        out = out_dir / f'invoice-jual-{data["tab"].lower()}.pdf'
        sub, pay = render(data, inv_no, inv_date, a.admin_fee, out)
        print(f'{data["tab"]}: {inv_no} | {len(data["passengers"])} pax x {rupiah(data["unit_price"])} '
              f'= {rupiah(pay)} -> {out}')


if __name__ == '__main__':
    main()
