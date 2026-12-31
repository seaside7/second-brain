"""AI Content Studio - analytics on the VPS (authoritative writer for YouTube analytics and manual YPP entries).

Runs on the server, independent of the Windows PC. Only the read-only analytics tokens are used here
(token_analytics_<channel>.json.enc, encrypted at rest). The publishing tokens never reach the server.

Commands:
  status                      show channels, last runs, last authorization check
  sync-all                    statistics + reports + authorization check + retention (daily 06:00 WIB timer)
  stats                       Data API statistics and channel overview (every 6 hours)
  auth-check                  re-verify each channel's authorization (every 30 days, weekly timer)
  prune                       apply retention
  purge --channel KEY         delete one channel's API-derived data
  import-yt FILE              one-time import of analytics rows exported from the PC (no overwrite; refuses repeats)
  import-registry FILE        replace our video list and channel IDs from the PC production record
  manual-set ...              enter an official Earn-tab figure (same validation as the dashboard)

A lock file prevents overlapping runs (timers and the dashboard's manual refresh share it).
Output never contains tokens or keys; errors are redacted.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import config  # noqa: E402
config.load_env()
import analytics as A  # noqa: E402
import schema  # noqa: E402

try:
    import fcntl
except ImportError:          # Windows: the server is the only intended runner
    fcntl = None

LOCK = Path(os.environ.get('ANALYTICS_LOCK_FILE', '/tmp/second-brain-analytics.lock'))


def db_path() -> Path:
    return Path(config.get('ANALYTICS_DB_PATH') or
                config.REPO / '.agent' / 'workspaces' / 'personal' / 'state' / 'analytics.db')


def log(msg: str) -> None:
    print(f'{datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")} {msg}', flush=True)


class Locked(SystemExit):
    pass


def acquire():
    if fcntl is None:
        return None
    fh = open(LOCK, 'w')
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        raise Locked(3)
    return fh


def run(cmd: str, args) -> int:
    conn = schema.open_db(db_path())
    try:
        if cmd == 'status':
            res = {'db': str(db_path()), 'status': A.status(conn),
                   'last_authorization_check': A.last_authorization_check(conn)}
        elif cmd == 'sync-all':
            res = {'stats': A.sync_stats(conn)}
            res['reports'] = A.sync_reports(conn)
            res['authorization'] = A.authorization_check(conn)
            res['prune'] = A.prune(conn)
        elif cmd == 'stats':
            res = {'stats': A.sync_stats(conn)}
        elif cmd == 'auth-check':
            res = {'authorization': A.authorization_check(conn)}
        elif cmd == 'prune':
            res = A.prune(conn)
        elif cmd == 'purge':
            res = A.purge_channel(conn, args.channel, 'owner request')
        elif cmd == 'import-yt':
            res = A.import_yt(conn, json.loads(Path(args.file).read_text(encoding='utf-8')))
        elif cmd == 'import-registry':
            res = A.import_registry(conn, json.loads(Path(args.file).read_text(encoding='utf-8')))
        elif cmd == 'manual-set':
            A.manual_set(conn, args.channel, args.metric, args.value, args.as_of, args.note)
            res = {'saved': {'channel': args.channel, 'metric': args.metric, 'value': args.value, 'as_of': args.as_of}}
        else:
            raise SystemExit(f'unknown command {cmd}')
        log(json.dumps(res, default=str, ensure_ascii=False)[:4000])
        return 0
    finally:
        conn.close()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    for c in ('status', 'sync-all', 'stats', 'auth-check', 'prune'):
        sub.add_parser(c)
    pu = sub.add_parser('purge')
    pu.add_argument('--channel', required=True, choices=['yt_en', 'yt_id'])
    for c in ('import-yt', 'import-registry'):
        sp = sub.add_parser(c)
        sp.add_argument('file')
    m = sub.add_parser('manual-set')
    m.add_argument('--channel', required=True, choices=['yt_en', 'yt_id'])
    m.add_argument('--metric', required=True, choices=list(A.MANUAL_METRICS))
    m.add_argument('--value', type=float, required=True)
    m.add_argument('--as-of', dest='as_of', required=True)
    m.add_argument('--note')
    args = p.parse_args(argv)
    try:
        lock = acquire()
    except Locked:
        log('another analytics run is in progress; nothing started')
        return 3
    try:
        return run(args.cmd, args)
    except Exception as e:  # noqa: BLE001 - logged, redacted, non-zero exit for systemd
        log(f'FAILED {args.cmd}: {config.redact(f"{type(e).__name__}: {e}")[:300]}')
        return 1
    finally:
        if lock:
            lock.close()


if __name__ == '__main__':
    sys.exit(main())
