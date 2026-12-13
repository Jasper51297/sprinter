"""Accounts (decisions D17–D20): who may use the API, and whose data a request touches.

- ``store.py``: the account tables in ``sprinter.db`` (accounts, passkeys, sessions, recovery
  codes, links, audit, profiles, server settings) and every operation on them.
- ``passkeys.py``: WebAuthn ceremonies through the ``webauthn`` package: signed challenges for
  ceremonies without a session, server-side ones for signed-in ceremonies.
- ``tokens.py``: session and link tokens, ids and recovery codes, and how they are stored.
- ``routes.py``: sign-up, sign-in, recovery, the claim of the first admin account, step-up, the
  account's own passkeys, sessions, recovery codes, export and deletion, and its profiles.
- ``admin.py``: the admin routes.
- ``cleanup.py``: deletion of inactive accounts, ended sessions, expired links and old audit
  entries.
- ``import_outcomes.py``: imports an outcome file into one account (``make golden-outcomes
  USERNAME=…``).

``guard.py`` resolves the session cookie before any route runs; ``deps.py`` gives it to the
routes.
"""
