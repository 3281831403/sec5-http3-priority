"""HTTP/3 priority tree construction and weighted scheduling."""

from __future__ import annotations

from math import gcd
from typing import Dict, List, Mapping, Sequence, Tuple

ROOT_ID = 0
ROOT_WEIGHT = 256
DEFAULT_WEIGHT = 16

ERR_MALFORMED = "h3prio-malformed"
ERR_INVALID_WEIGHT = "h3prio-invalid-weight"
ERR_UNKNOWN_DEPENDENCY = "h3prio-unknown-dependency"
ERR_CYCLE = "h3prio-cycle"
ERR_DUPLICATE = "h3prio-duplicate-element"
ERR_INVALID_ROOT = "h3prio-invalid-root"


def _parse_decimal(value, code: str) -> int:
    """Parse a non-negative decimal integer, or raise ``code``.

    The accepted spelling is strictly ASCII decimal digits (an optional
    surrounding whitespace is tolerated).  ``bool`` is rejected even though
    it is a subclass of ``int``: a priority field is never a boolean.
    """
    if isinstance(value, bool):
        raise ValueError(code)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text and all("0" <= char <= "9" for char in text):
            return int(text)
    raise ValueError(code)


def _parse_exclusive(value) -> bool:
    """Parse a priority ``exclusive`` value (defaults to false)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value == 1
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true"):
            return True
        if text in ("0", "false"):
            return False
    return False


def _normalise_fields(fields: Mapping) -> Dict[str, object]:
    normalised: Dict[str, object] = {}
    for key, value in fields.items():
        if isinstance(key, str):
            normalised[key.lower()] = value
    return normalised


def parse_priority(fields) -> Dict[str, object]:
    """Parse the priority fields of a single element.

    Field names are case insensitive and unknown fields are ignored.  The
    returned mapping always has the keys ``depends_on``, ``weight`` and
    ``exclusive``.
    """
    if not isinstance(fields, Mapping):
        raise ValueError(ERR_MALFORMED)

    normalised = _normalise_fields(fields)

    dependency = _parse_decimal(normalised.get("dependency", 0), ERR_MALFORMED)
    if dependency < 0:
        raise ValueError(ERR_MALFORMED)

    weight = _parse_decimal(
        normalised.get("weight", DEFAULT_WEIGHT), ERR_INVALID_WEIGHT
    )
    if weight < 1 or weight > ROOT_WEIGHT:
        raise ValueError(ERR_INVALID_WEIGHT)

    exclusive = _parse_exclusive(normalised.get("exclusive", False))
    return {"depends_on": dependency, "weight": weight, "exclusive": exclusive}


def check_cycle(edges: Sequence[Tuple[int, int]]) -> bool:
    """Return whether the ``(child, dependency)`` edges contain a cycle.

    A self dependency (``child == dependency``) is a cycle.
    """
    parent: Dict[int, int] = {}
    for pair in edges:
        child, dependency = pair
        parent[_parse_decimal(child, ERR_MALFORMED)] = _parse_decimal(
            dependency, ERR_MALFORMED
        )

    # 0 = unvisited, 1 = on the current walk, 2 = known acyclic.
    state: Dict[int, int] = {}
    for start in parent:
        if state.get(start) == 2:
            continue
        path: List[int] = []
        node = start
        while node in parent:
            status = state.get(node, 0)
            if status == 1:
                return True
            if status == 2:
                break
            state[node] = 1
            path.append(node)
            node = parent[node]
        for visited in path:
            state[visited] = 2
    return False


def _parse_element(value) -> int:
    element = _parse_decimal(value, ERR_MALFORMED)
    if element < 0:
        raise ValueError(ERR_MALFORMED)
    return element


def _new_node(parent, weight: int, exclusive: bool) -> Dict[str, object]:
    return {
        "parent": parent,
        "weight": weight,
        "exclusive": exclusive,
        "children": [],
    }


def build_tree(entries: Sequence[Tuple[int, Mapping]]) -> Dict[int, Dict[str, object]]:
    """Build the priority tree from ``(element, fields)`` entries.

    Validation (field ranges and duplicate elements) happens before any tree
    is assembled.  The root element is always present with a ``None`` parent,
    weight ``256`` and ``exclusive`` false.  Children are always kept sorted
    by element id, independently of the entry order.
    """
    parsed: List[Tuple[int, Dict[str, object]]] = []
    seen = set()
    for entry in entries:
        try:
            element, fields = entry
        except (TypeError, ValueError):
            raise ValueError(ERR_MALFORMED) from None
        element = _parse_element(element)
        if element in seen:
            raise ValueError(ERR_DUPLICATE)
        seen.add(element)
        parsed.append((element, parse_priority(fields)))

    # The root entry may only declare dependency 0.
    for element, spec in parsed:
        if element == ROOT_ID and int(spec["depends_on"]) != 0:
            raise ValueError(ERR_INVALID_ROOT)

    tree: Dict[int, Dict[str, object]] = {}
    for element, spec in parsed:
        if element == ROOT_ID:
            tree[ROOT_ID] = _new_node(None, ROOT_WEIGHT, False)
        else:
            tree[element] = _new_node(
                int(spec["depends_on"]),
                int(spec["weight"]),
                bool(spec["exclusive"]),
            )
    if ROOT_ID not in tree:
        tree[ROOT_ID] = _new_node(None, ROOT_WEIGHT, False)

    # Every dependency must name an element present in the tree.
    for element, node in tree.items():
        if element == ROOT_ID:
            continue
        if node["parent"] not in tree:
            raise ValueError(ERR_UNKNOWN_DEPENDENCY)

    edges = [
        (element, int(node["parent"]))
        for element, node in tree.items()
        if element != ROOT_ID
    ]
    if check_cycle(edges):
        raise ValueError(ERR_CYCLE)

    # Initial adjacency: each element is attached to its declared parent.
    for element in sorted(tree):
        if element == ROOT_ID:
            continue
        tree[int(tree[element]["parent"])]["children"].append(element)
    for node in tree.values():
        node["children"].sort()

    # Apply exclusive declarations in canonical (ascending id) order so the
    # result does not depend on the order the entries were written in.
    for element in sorted(tree):
        if element == ROOT_ID or not tree[element]["exclusive"]:
            continue
        parent = int(tree[element]["parent"])
        siblings = [child for child in tree[parent]["children"] if child != element]
        tree[parent]["children"] = [element]
        for sibling in siblings:
            tree[sibling]["parent"] = element
        tree[element]["children"].extend(siblings)

    for node in tree.values():
        node["children"].sort()
    return tree


def schedule(tree: Mapping) -> List[int]:
    """Return the hierarchical weighted round-robin service order.

    For every parent the greatest common divisor of its children's weights is
    computed first; a child is then served ``weight // gcd`` times over the
    rounds.  Rounds are interleaved in ascending element id, and an internal
    node expands to the schedule of its own subtree.  A childless node emits
    itself.
    """
    if not isinstance(tree, Mapping):
        raise ValueError(ERR_MALFORMED)
    if ROOT_ID not in tree:
        raise ValueError(ERR_MALFORMED)

    memo: Dict[int, List[int]] = {}
    state: Dict[int, int] = {}
    stack: List[Tuple[int, bool]] = [(ROOT_ID, False)]

    while stack:
        element, expanded = stack.pop()
        if state.get(element) == 2:
            continue
        node = tree[element]
        try:
            children = sorted({int(child) for child in node["children"]})
        except (KeyError, TypeError, ValueError):
            raise ValueError(ERR_MALFORMED) from None
        for child in children:
            if child not in tree:
                raise ValueError(ERR_MALFORMED)

        if not children:
            memo[element] = [int(element)]
            state[element] = 2
            continue

        if not expanded:
            state[element] = 1
            stack.append((element, True))
            for child in reversed(children):
                if state.get(child) == 1:
                    raise ValueError(ERR_CYCLE)
                if state.get(child) != 2:
                    stack.append((child, False))
            continue

        divisor = 0
        for child in children:
            divisor = gcd(divisor, int(tree[child]["weight"]))
        counts = {child: int(tree[child]["weight"]) // divisor for child in children}
        order: List[int] = []
        for round_number in range(1, max(counts.values()) + 1):
            for child in children:
                if counts[child] >= round_number:
                    order.extend(memo[child])
        memo[element] = order
        state[element] = 2

    return list(memo[ROOT_ID])


def batch_build(items: Sequence[Sequence[Tuple[int, Mapping]]]) -> Dict[int, Dict]:
    """Build several trees, each one independently of the others."""
    return {index: build_tree(entries) for index, entries in enumerate(items)}
