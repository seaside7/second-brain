"""Google Chirp 3 HD free-quota reservations.

Two different facts are kept apart:
- PROVIDER-VERIFIED: Google Cloud Billing shows the actual cost for the Chirp 3 HD SKU (provider_billing, kind
  'invoice_usd', provider 'google-tts'). A zero figure means nothing has been charged. It must be recent: a check
  older than MAX_BILLING_AGE_DAYS no longer allows free reservations, so monitoring must be refreshed.
- ESTIMATED: remaining free characters = monthly free tier minus every Google TTS character in the local ledger for
  this month minus characters reserved by calls still in flight. Google does not expose an exact remaining figure
  here, so this number is never shown as verified.

A call reserves Rp0 only when the billing check is current AND the estimated remaining covers the call. Otherwise the
applicable paid rate is reserved as before. Nothing is assumed free.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import config

GOOGLE_PROVIDER = 'google-tts'
SKU = 'F977-2280-6F1B'                    # Chirp 3 HD SKU named in the Google Cloud Billing check
MAX_BILLING_AGE_DAYS = 7


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def _month_start(now: datetime | None = None) -> str:
    return _now(now).strftime('%Y-%m-01')


def free_tier_chars() -> int:
    return config.get_int('GOOGLE_TTS_FREE_CHARS_MONTH')


def billing_confirmed_zero(conn, now: datetime | None = None) -> tuple[bool, str | None]:
    """True when the latest Google Cloud Billing check this month shows Rp0 actual cost and is recent."""
    n = _now(now)
    row = conn.execute("SELECT amount_usd, as_of FROM provider_billing WHERE provider=? AND kind='invoice_usd' "
                       "AND as_of >= ? ORDER BY as_of DESC, id DESC LIMIT 1", (GOOGLE_PROVIDER, _month_start(n))).fetchone()
    if not row or float(row[0]) != 0.0:
        return False, None
    as_of = datetime.fromisoformat(row[1] + 'T00:00:00+00:00')
    if n - as_of > timedelta(days=MAX_BILLING_AGE_DAYS):
        return False, row[1]
    return True, row[1]


def month_chars(conn, now: datetime | None = None) -> int:
    """Every Google TTS character in the local ledger this month (free or billable: all count against the tier)."""
    import json
    total = 0
    for (units_json,) in conn.execute("SELECT units_json FROM usage_event WHERE provider=? AND created_at >= ?",
                                      (GOOGLE_PROVIDER, _month_start(now))):
        try:
            total += int(json.loads(units_json or '{}').get('characters', 0) or 0)
        except ValueError:
            continue
    return total


def in_flight(conn) -> int:
    row = conn.execute("SELECT COALESCE(SUM(chars), 0) FROM tts_free_reservation WHERE status='reserved'").fetchone()
    return int(row[0] or 0)


def estimated_remaining(conn, now: datetime | None = None) -> int:
    """ESTIMATE: free-tier characters left this month by the local ledger. Not provider-verified."""
    return max(0, free_tier_chars() - month_chars(conn, now) - in_flight(conn))


def available(conn, now: datetime | None = None) -> int:
    """Characters that may be reserved at Rp0 now: 0 unless the billing check is current and confirms Rp0."""
    ok, _ = billing_confirmed_zero(conn, now)
    return estimated_remaining(conn, now) if ok else 0


def summary(conn, now: datetime | None = None) -> dict:
    ok, as_of = billing_confirmed_zero(conn, now)
    return {'billing_confirmed_zero': ok, 'billing_as_of': as_of, 'sku': SKU,
            'estimated_remaining_chars': estimated_remaining(conn, now) if ok else None,
            'month_chars_ledger': month_chars(conn, now), 'in_flight_chars': in_flight(conn),
            'basis': 'estimate from the local character ledger; not provider-verified'}


def reserve(conn, job_id: int, chars: int, now: datetime | None = None) -> int | None:
    """Reserve free characters for one call. Returns the reservation id, or None when the free quota cannot cover it."""
    if chars <= 0 or available(conn, now) < chars:
        return None
    stamp = _now(now).isoformat(timespec='seconds')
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
