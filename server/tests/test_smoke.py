"""Smoke test: every top-level package imports."""

import importlib

import pytest


@pytest.mark.parametrize(
    "module", ["sprinter_contracts", "sprinter_api", "sprinter_worker", "sprinter_data"]
)
def test_package_imports(module: str) -> None:
    assert importlib.import_module(module).__doc__
