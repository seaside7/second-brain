"""Generate invoice jual (Travelelo) + invoice beli (BIM) for every scheduled city.

Schedule = invoice dates agreed with the owner (2026-11-29). Batam is already
issued and is not regenerated. Balikpapan/Manado have a second "tambahan"
invoice for the passengers listed below the Total row.

Numbering
    jual : #INV<YYYYMMDD><nnnn>        nnnn = order on that date
    beli : IV<MM>-TK-K<DD><MM><n>      n    = order on that date
Due date (beli) = invoice date + 2 days.

Usage:
    python generate_all.py                 # all cities
    python generate_all.py --only medan    # one city (both parts if it has them)
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bim_invoice as bim  # noqa: E402
import ticket_invoice as jual  # noqa: E402

# (tab, part, invoice date)
SCHEDULE = [
    ('makassar', 'main', date(2026, 9, 25)),
    ('Balikpapan', 'main', date(2026, 10, 5)),
    ('Manado', 'main', date(2026, 10, 5)),
    ('Balikpapan', 'tambahan', date(2026, 10, 8)),
    ('Manado', 'tambahan', date(2026, 10, 8)),
    ('medan', 'main', date(2026, 10, 15)),
    ('denpasar', 'main', date(2026, 10, 15)),
    ('pontianak', 'main', date(2026, 10, 22)),
    ('Lombok', 'main', date(2026, 10, 29)),
    ('kendari', 'main', date(2026, 11, 6)),
    ('kupang', 'main', date(2026, 11, 6)),
]
DUE_DAYS = 2


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--only', help='Limit to one tab')
    ap.add_argument('--xlsx', help='Local workbook instead of downloading from Drive')
    ap.add_argument('--out-dir', default=str(jual.OUT_DIR))
    a = ap.parse_args()

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    wb = jual.load_workbook(a.xlsx)

    per_date: dict[date, int] = {}
    for tab, part, d in SCHEDULE:
        per_date[d] = per_date.get(d, 0) + 1
        n = per_date[d]  # numbering counts every invoice of that date, filtered or not
        if a.only and tab.lower() != a.only.lower():
            continue
        suffix = '-tambahan' if part == 'tambahan' else ''

        data = jual.read_tab(wb, tab, 'K', part)  # jual = Harga (with margin)
        jual_no = f'#INV{d:%Y%m%d}{n:04d}'
        jual_out = out_dir / f'invoice-jual-{tab.lower()}{suffix}.pdf'
        _, pay = jual.render(data, jual_no, d, 0, jual_out)

        btab, airline, lines = bim.read_lines(wb, tab, part)
        beli_no = f'IV{d:%m}-TK-K{d:%d}{d:%m}{n}'
        beli_out = out_dir / f'invoice-beli-{tab.lower()}{suffix}.pdf'
        total = bim.render(btab, airline, lines, beli_no, d, d + timedelta(days=DUE_DAYS),
                           bim.DEFAULT_STAMP, beli_out)

        print(f'{tab:<11}{part:<9} {d:%d/%m/%Y}  jual {jual_no} {jual.rupiah(pay):>15}   '
              f'beli {beli_no} {jual.rupiah(total):>15}  ({len(data["passengers"])} pax)')


if __name__ == '__main__':
    main()
