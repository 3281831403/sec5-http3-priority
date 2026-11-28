"""HTTP/3 priority tree construction and weighted scheduling."""

from __future__ import annotations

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


def _as_int(value, code: str) -> int:
    if isinstance(value, bool):
        raise ValueError(code)
    if isinstance(value, int):
        return value
    return int(str(value).strip())


def parse_priority(fields) -> Dict[str, object]:
    """Parse the priority fields of a single element."""
    if not isinstance(fields, Mapping):
        raise ValueError(ERR_MALFORMED)
    dependency = int(fields.get("dependency", 0))
    weight = int(fields.get("weight", DEFAULT_WEIGHT)) or ROOT_WEIGHT
    exclusive = str(fields.get("exclusive", "0")).strip().lower() in ("1", "true")
    return {"depends_on": dependency, "weight": weight, "exclusive": exclusive}


def check_cycle(edges: Sequence[Tuple[int, int]]) -> bool:
    """Return whether the ``(child, dependency)`` edges contain a cycle."""
    parent: Dict[int, int] = {}
    for pair in edges:
        child, dependency = pair
        if int(child) == int(dependency):
            continue
        parent[int(child)] = int(dependency)
    for start in list(parent):
        seen = set()
        node = start
        while node in parent:
            if node in seen:
                return True
            seen.add(node)
            node = parent[node]
    return False


def build_tree(entries: Sequence[Tuple[int, Mapping]]) -> Dict[int, Dict[str, object]]:
    """Build the priority tree from ``(element, fields)`` entries."""
    tree: Dict[int, Dict[str, object]] = {}
    for entry in entries:
        element, fields = entry
        element = _as_int(element, ERR_MALFORMED)
        spec = parse_priority(fields)
        tree[element] = {
            "parent": int(spec["depends_on"]),
            "weight": int(spec["weight"]),
            "exclusive": bool(spec["exclusive"]),
            "children": [],
        }
    for element in [key for key in tree if key != ROOT_ID]:
        parent = int(tree[element]["parent"])
        if parent not in tree:
            del tree[element]
            continue
        tree[parent]["children"].append(element)
    return tree


def schedule(tree: Mapping) -> List[int]:
    """Return the weighted round-robin service order of the tree leaves."""
    if not isinstance(tree, Mapping):
        raise ValueError(ERR_MALFORMED)

    def order(element: int) -> List[int]:
        node = tree[element]
        children = list(node["children"])
        if not children:
            return [element]
        ordered: List[int] = []
        for child in children:
            ordered.extend(order(child) * int(tree[child]["weight"]))
        return ordered

    return order(ROOT_ID)


def batch_build(items: Sequence[Sequence[Tuple[int, Mapping]]]) -> Dict[int, Dict]:
    """Build several trees, each one independently of the others."""
    results: Dict[int, Dict] = {}
    shared: List[Tuple[int, Mapping]] = []
    for index, entries in enumerate(items):
        shared.extend(entries)
        results[index] = build_tree(shared)
    return results