"""Import an outcome file into one account of the server's database.

    python -m sprinter_api.accounts.import_outcomes --username NAME --file FILE

``FILE`` is an ``OutcomeExport`` (History's export, or what ``make golden-outcomes`` writes).
Records whose id the account already has are skipped, as in ``POST /api/outcomes/import``. The
database is ``sprinter.db`` in ``SPRINTER_DATA_DIR`` (the server settings). A running API learns
from the imported outcomes after its restart, or after the account's next change to its outcomes
or learning setting.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sprinter_contracts.outcome import OutcomeExport
from sprinter_data.settings import load_settings

from ..app import sign_up_defaults
from ..outcomes import OutcomeStore
from .store import AccountStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", required=True)
    parser.add_argument("--file", type=Path, required=True)
    args = parser.parse_args(argv)
    settings = load_settings()
    export = OutcomeExport.model_validate_json(args.file.read_bytes())
    store = OutcomeStore(settings.paths.database)
    try:
        account = AccountStore(store, sign_up_defaults(settings)).account_by_username(args.username)
        if account is None:
            print(f"no account named {args.username!r}", file=sys.stderr)
            return 1
        result = store.import_records(account.id, export.records)
    finally:
        store.close()
    print(f"imported {result.added} outcome(s); {result.skipped} were there already")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
