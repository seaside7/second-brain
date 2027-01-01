"""Verified provider billing figures for the Content Tracker (manual entry or CSV import).

Only figures read from a provider account or invoice belong here. Usage is never copied into this table.
Each (provider, kind, as_of) is stored once: a repeated import is reported and skipped, never duplicated.

  python billing_import.py add --provider higgsfield --kind net_usage_usd --amount 12.84 --as-of 2027-01-01 --source "Higgsfield account"
  python billing_import.py csv path/to/file.csv        # columns: provider,kind,amount_usd,as_of,source,note
  python billing_import.py list
"""
from __future__ import annotations

import argparse
import csv
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import schema  # noqa: E402

PROVIDERS = {'higgsfield', 'google-tts', 'elevenlabs'}
KINDS = {'gross_usage_usd', 'discount_usd', 'net_usage_usd', 'balance_usd', 'top_up_usd', 'reported_usage_usd', 'invoice_usd',
         'free_chars_remaining'}   # free_chars_remaining: characters left in this month's free tier, read from the Google console
NOT_EXPENSES = {'balance_usd', 'top_up_usd'}          # prepaid balances are stored, never counted as production cost


def add(conn, provider: str, kind: str, amount: float, as_of: str, source: str, note: str = '') -> str:
    if provider not in PROVIDERS:
        raise ValueError(f'unknown provider {provider!r}')
    if kind not in KINDS:
        raise ValueError(f'unknown kind {kind!r}')
    datetime.strptime(as_of, '%Y-%m-%d')
    if not source.strip():
        raise ValueError('source is required: say where the figure was read')
    cur = conn.execute('INSERT OR IGNORE INTO provider_billing(provider, kind, amount_usd, as_of, source, note, created_at) '
                       'VALUES (?,?,?,?,?,?,?)',
                       (provider, kind, float(amount), as_of, source.strip(), note.strip(),
                        datetime.now(timezone.utc).isoformat(timespec='seconds')))
    conn.commit()
    return 'added' if cur.rowcount else 'already recorded (skipped)'


def import_csv(conn, path: Path) -> dict:
    res = {'added': 0, 'skipped': 0, 'errors': []}
    with path.open(encoding='utf-8', newline='') as f:
        for n, row in enumerate(csv.DictReader(f), start=2):
            try:
                out = add(conn, row['provider'].strip(), row['kind'].strip(), float(row['amount_usd']),
                          row['as_of'].strip(), row['source'], row.get('note') or '')
                res['added' if out == 'added' else 'skipped'] += 1
            except (KeyError, ValueError) as e:
                res['errors'].append(f'line {n}: {e}')
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('add')
    a.add_argument('--provider', required=True)
    a.add_argument('--kind', required=True)
    a.add_argument('--amount', type=float, required=True)
    a.add_argument('--as-of', required=True)
    a.add_argument('--source', required=True)
    a.add_argument('--note', default='')
    c = sub.add_parser('csv')
    c.add_argument('path', type=Path)
    sub.add_parser('list')
    args = ap.parse_args(argv)
    conn = schema.open_db()
    if args.cmd == 'add':
        print(add(conn, args.provider, args.kind, args.amount, args.as_of, args.source, args.note))
    elif args.cmd == 'csv':
        print(import_csv(conn, args.path))
    else:
        for r in conn.execute('SELECT provider, kind, amount_usd, as_of, source FROM provider_billing ORDER BY id'):
            print(dict(zip(('provider', 'kind', 'amount_usd', 'as_of', 'source'), r)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
