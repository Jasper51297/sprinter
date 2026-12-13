"""Import an outcome file into one account of the server's database.

    python -m sprinter_api.accounts.import_outcomes --username NAME --file FILE [--data-dir DIR]

``FILE`` is an ``OutcomeExport`` (History's export, or what ``make golden-outcomes`` writes).
Records whose id the account already has are skipped, as in ``POST /api/outcomes/import``, and
the account's cap of ``MAX_RECORDS`` holds. The database is ``sprinter.db`` in ``DIR``, by default
``SPRINTER_DATA_DIR`` from the server settings. A running API learns from the imported outcomes
after its restart, or after the account's next change to its outcomes or learning setting.
Prints counts only.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from sprinter_contracts.account import USERNAME_INPUT, SignUpSettings
from sprinter_contracts.outcome import OutcomeExport
from sprinter_data.settings import DataPaths, load_settings

from ..outcomes import LogFull, OutcomeStore
from .store import AccountStore

_UNUSED_CAPS = SignUpSettings(mode="closed", per_address_per_hour=1, per_day=1, max_accounts=1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", required=True)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    if not re.match(USERNAME_INPUT, args.username):
        print("a username is 3-24 characters a-z 0-9 _ -", file=sys.stderr)
        return 2
    export = OutcomeExport.model_validate_json(args.file.read_bytes())
    database = (
        DataPaths(args.data_dir).database if args.data_dir else load_settings().paths.database
    )
    store = OutcomeStore(database)
    try:
        account = AccountStore(store, _UNUSED_CAPS).account_by_username(args.username)
        if account is None:
            print("no account with this username", file=sys.stderr)
            return 1
        try:
            result = store.import_records(account.id, export.records)
        except LogFull:
            print("the account's outcome log would pass its cap; nothing imported", file=sys.stderr)
            return 1
    finally:
        store.close()
    print(f"imported {result.added} outcome(s); {result.skipped} were there already")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
