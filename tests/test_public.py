"""Public smoke tests for HTTP/3 priority trees."""

from __future__ import annotations

import pytest

from h3prio import batch_build, build_tree, check_cycle, parse_priority


def test_priority_fields_are_case_insensitive() -> None:
    spec = parse_priority({"Dependency": "2", "Weight": "64", "Exclusive": "1"})
    assert spec == {"depends_on": 2, "weight": 64, "exclusive": True}
    assert parse_priority({"dependency": "3", "weight": "8", "exclusive": "0"}) == {
        "depends_on": 3,
        "weight": 8,
        "exclusive": False,
    }


def test_root_element_is_always_present() -> None:
    tree = build_tree([(1, {"dependency": "0", "weight": "16"})])
    assert 0 in tree
    assert tree[0]["parent"] is None
    assert tree[0]["weight"] == 256
    assert tree[0]["children"] == [1]


def test_weight_zero_is_rejected() -> None:
    with pytest.raises(ValueError) as exc:
        parse_priority({"weight": "0"})
    assert str(exc.value) == "h3prio-invalid-weight"


def test_self_dependency_is_a_cycle() -> None:
    assert check_cycle([(7, 7)]) is True
    assert check_cycle([(1, 2), (2, 1)]) is True
    assert check_cycle([(1, 0)]) is False


def test_batch_builds_are_independent() -> None:
    items = [
        [(0, {}), (1, {"dependency": "0"})],
        [(0, {}), (2, {"dependency": "0"})],
    ]
    result = batch_build(items)
    assert result[0][0]["children"] == [1]
    assert result[1][0]["children"] == [2]