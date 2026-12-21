"""The privacy notice's operator texts: from the server's settings to ``GET /api/auth/state``."""

from __future__ import annotations

from pathlib import Path

import pytest

from api_helpers import running_app
from sprinter_data.settings import SettingsError, load_settings
from test_api_accounts import state

NAME = "Stichting Voorbeeld"
CONTACT = "privacy@example.org"


def test_unset_texts_are_null_so_the_app_shows_its_placeholders(tmp_path: Path) -> None:
    with running_app(tmp_path, signed_in=False) as (client, _):
        assert state(client)["operator"] == {
            "name": None,
            "contact": None,
            "backupRetention": None,
            "proxyLogs": None,
        }


def test_each_text_serves_both_languages_and_its_dutch_variant_replaces_it_in_dutch(
    tmp_path: Path,
) -> None:
    with running_app(
        tmp_path,
        signed_in=False,
        sprinter_operator_name=NAME,
        sprinter_operator_contact=CONTACT,
        sprinter_backup_retention="30 days",
        sprinter_backup_retention_nl="30 dagen",
        sprinter_proxy_logs_nl="alleen in het Nederlands",
    ) as (client, _):
        assert state(client)["operator"] == {
            "name": {"en": NAME, "nl": NAME},
            "contact": {"en": CONTACT, "nl": CONTACT},
            "backupRetention": {"en": "30 days", "nl": "30 dagen"},
            # A Dutch variant alone sets nothing: the English text is the one that must be given.
            "proxyLogs": None,
        }


def test_a_text_is_trimmed_and_a_blank_one_counts_as_unset(tmp_path: Path) -> None:
    env = tmp_path / "server.env"
    lines = [
        "SPRINTER_OPERATOR_NAME=",
        'SPRINTER_PROXY_LOGS="   "',
        'SPRINTER_BACKUP_RETENTION=" 30 days "',
    ]
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    texts = load_settings(env).operator_texts()
    assert texts.name is None
    assert texts.proxy_logs is None
    assert texts.backup_retention is not None and texts.backup_retention.en == "30 days"


@pytest.mark.parametrize(
    "line",
    [
        'SPRINTER_OPERATOR_NAME="Name\u200bwith an invisible space"',
        'SPRINTER_OPERATOR_CONTACT="Bell\u0007"',
        f"SPRINTER_PROXY_LOGS={'x' * 201}",
        f"SPRINTER_OPERATOR_NAME_NL={'x' * 121}",
        'SPRINTER_BACKUP_RETENTION="private\ue000use"',
    ],
)
def test_an_invalid_text_stops_the_server_naming_the_setting_not_its_value(
    tmp_path: Path, line: str
) -> None:
    env = tmp_path / "server.env"
    env.write_text(line + "\n", encoding="utf-8")
    variable, _, value = line.partition("=")
    with pytest.raises(SettingsError) as raised:
        load_settings(env)
    message = str(raised.value)
    assert variable in message
    assert value.strip('"').strip() not in message
    assert raised.value.__cause__ is None and raised.value.__suppress_context__
