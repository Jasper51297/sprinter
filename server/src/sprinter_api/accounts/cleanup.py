"""Retention (decision D19): the API runs ``run_cleanup`` at start and every ``CLEANUP_EVERY_S``.

It deletes every account whose last use lies more than ``SPRINTER_INACTIVE_DAYS`` days back
(default 548, about 18 months), except the last enabled admin, with all its data, and writes an
``account.deleted-inactive`` audit entry for each. It then deletes ended sessions, expired links
and audit entries older than ``SPRINTER_AUDIT_DAYS`` (default 365). The log line gives counts
only.
"""

from __future__ import annotations

import logging

from ..engine_host import EngineHost
from .store import AccountStore

log = logging.getLogger("sprinter.accounts")
CLEANUP_EVERY_S = 6 * 3600


def run_cleanup(
    accounts: AccountStore, host: EngineHost, now: int, inactive_days: int, audit_days: int
) -> list[str]:
    """The ids of the accounts deleted."""
    deleted = accounts.delete_inactive(now, inactive_days)
    for account_id in deleted:
        host.forget(account_id)
    accounts.purge(now, audit_days)
    if deleted:
        log.info("inactive cleanup: %d account(s) deleted", len(deleted))
    return deleted
