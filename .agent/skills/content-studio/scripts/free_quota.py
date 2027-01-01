"""Google Chirp 3 HD free-quota reservations.

A Google TTS call reserves Rp0 only when the remaining free characters are VERIFIED. Verification is an owner-entered
figure read from the Google Cloud console (provider_billing, kind 'free_chars_remaining', with its as-of date, same
calendar month). Usage since that date and characters reserved by calls still in flight are subtracted, so concurrent
jobs cannot both claim the same free characters.

If no verified figure exists for this month, or the remaining characters do not cover the call, the call reserves the
applicable paid rate through the normal budget path. Nothing here ever assumes free quota.
"""
from __future__ import annotations

from datetime import datetime, timezone

GOOGLE_PROVIDER = 'google-tts'


def _month_start(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime('%Y-%m-01')


def verified_remaining(conn, now: datetime | None = None) -> tuple[int, str] | None:
    """(remaining characters as verified, as-of date) for the current month, or None when not verified."""
    start = _month_start(now)
    row = conn.execute("SELECT amount_usd, as_of FROM provider_billing WHERE provider=? AND kind='free_chars_remaining' "
                       "AND as_of >= ? ORDER BY as_of DESC, id DESC LIMIT 1", (GOOGLE_PROVIDER, start)).fetchone()
    if not row:
        return None
    return int(row[0]), row[1]


def used_since(conn, as_of: str) -> int:
    """Characters recorded for Google TTS from the verification date onward (settled calls)."""
    import json
    total = 0
    for (units_json,) in conn.execute("SELECT units_json FROM usage_event WHERE provider=? AND created_at >= ?",
                                      (GOOGLE_PROVIDER, as_of)):
        try:
            total += int((json.loads(units_json or '{}')).get('characters', 0) or 0)
        except ValueError:
            continue
    return total


def in_flight(conn) -> int:
    row = conn.execute("SELECT COALESCE(SUM(chars), 0) FROM tts_free_reservation WHERE status='reserved'").fetchone()
    return int(row[0] or 0)


def available(conn, now: datetime | None = None) -> int:
    """Characters that can still be reserved at Rp0 this month. 0 when nothing is verified."""
    v = verified_remaining(conn, now)
    if v is None:
        return 0
    remaining, as_of = v
    return max(0, remaining - used_since(conn, as_of) - in_flight(conn))


def reserve(conn, job_id: int, chars: int, now: datetime | None = None) -> int | None:
    """Reserve free characters for one call. Returns the reservation id, or None when the free quota cannot cover it."""
    if chars <= 0 or available(conn, now) < chars:
        return None
    stamp = (now or datetime.now(timezone.utc)).isoformat(timespec='seconds')
    cur = conn.execute("INSERT INTO tts_free_reservation(job_id, chars, status, created_at, updated_at) "
                       "VALUES (?,?,?,?,?)", (job_id, int(chars), 'reserved', stamp, stamp))
    conn.commit()
    return cur.lastrowid


def settle(conn, rid: int) -> None:
    conn.execute("UPDATE tts_free_reservation SET status='settled', updated_at=? WHERE id=?",
                 (datetime.now(timezone.utc).isoformat(timespec='seconds'), rid))
    conn.commit()


def release(conn, rid: int) -> None:
    conn.execute("UPDATE tts_free_reservation SET status='released', updated_at=? WHERE id=? AND status='reserved'",
                 (datetime.now(timezone.utc).isoformat(timespec='seconds'), rid))
    conn.commit()
