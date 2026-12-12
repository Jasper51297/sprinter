"""The parity comparison: exact for discrete values, a ulp-sized tolerance for other numbers."""

from __future__ import annotations

from sprinter_data.parity.compare import differences


def test_compares_texts_flags_nulls_keys_and_order_exactly() -> None:
    assert differences({"a": "x", "b": [1, 2]}, {"a": "x", "b": [1, 2]}) == []
    assert differences({"a": "x"}, {"a": "y"}) == ["$.a: 'x' vs 'y'"]
    assert differences({"a": True}, {"a": 1}) == ["$.a: True vs 1"]
    assert differences({"a": None}, {"a": 0}) == ["$.a: None vs 0"]
    assert differences({"a": 1}, {}) == ["$.a: only in TypeScript"]
    assert differences([1, 2], [2, 1]) == ["$[0]: 1 vs 2", "$[1]: 2 vs 1"]
    assert differences([1], [1, 1]) == ["$: 1 items in TypeScript, 2 in Python"]


def test_compares_numbers_that_are_whole_on_either_side_exactly() -> None:
    assert differences({"t": 1_780_000_000}, {"t": 1_780_000_001}) != []
    assert differences({"t": 120}, {"t": 120.00000000000003}) != []
    assert differences({"t": 119.99999999999999}, {"t": 120}) != []
    assert differences({"t": 120}, {"t": 120.0}) == []


def test_allows_a_relative_1e_12_on_other_numbers() -> None:
    assert differences({"x": 481.54279090353225}, {"x": 481.5427909035326}) == []
    assert differences({"x": -18449.152930857996}, {"x": -18449.15293085799}) == []
    assert differences({"x": 481.5427909}, {"x": 481.5427910}) != []
    assert differences({"x": 1e-13}, {"x": -1e-13}) == []
    assert differences({"x": 1e-10}, {"x": 2e-10}) != []


def test_allows_1e_9_on_pmake_only() -> None:
    assert differences({"pMake": 0.5}, {"pMake": 0.5 + 5e-10}) == []
    assert differences({"pMake": 0.5}, {"pMake": 0.5 + 2e-9}) != []
    assert differences({"pMiss": 0.5}, {"pMiss": 0.5 + 5e-10}) != []
