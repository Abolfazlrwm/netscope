"""
netscope.core.tls

Certificate-expiry policy for the TLS check (v0.24).

The TLS probe records the verified certificate's expiry as evidence
(`extra["cert_not_after"]`, `extra["cert_days_left"]`). Whether that is
worth a warning is policy, and policy lives in core, pure and testable
without a socket: a certificate that expires within
CERT_EXPIRY_WARNING_DAYS is "expiring", one already past it "expired"
(a verifying handshake cannot succeed with an expired certificate, but a
reading taken minutes before expiry and shown later can be).

Standard library only -- `core` imports nothing else (adr-001).
"""

from __future__ import annotations

#: Two weeks: long enough to renew by hand, short enough not to cry wolf
#: about 90-day ACME certificates (renewed around 30 days before expiry).
CERT_EXPIRY_WARNING_DAYS = 14

CERT_OK = "ok"
CERT_EXPIRING = "expiring"
CERT_EXPIRED = "expired"


def certificate_status(days_left: int) -> str:
    """ "expired", "expiring" or "ok" for a certificate with `days_left`
    whole days of validity remaining."""
    if days_left < 0:
        return CERT_EXPIRED
    if days_left <= CERT_EXPIRY_WARNING_DAYS:
        return CERT_EXPIRING
    return CERT_OK


def certificate_note(days_left: int) -> str:
    """The human sentence for a certificate's remaining validity."""
    status = certificate_status(days_left)
    if status == CERT_EXPIRED:
        return f"certificate EXPIRED {-days_left} day(s) ago"
    if status == CERT_EXPIRING:
        return f"certificate expires in {days_left} day(s) -- renew soon"
    return f"certificate valid for {days_left} more days"
