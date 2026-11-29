"""Compare model identity and properties independently of source provenance."""

from collections import defaultdict
from collections.abc import Iterator
from typing import Any


def _property_changes(before: Any, after: Any, pointer: str = "") -> Iterator[dict]:
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            escaped_key = key.replace("~", "~0").replace("/", "~1")
            path = f"{pointer}/{escaped_key}"
            if key not in before:
                yield {"property": path, "change": "added", "after": after[key]}
            elif key not in after:
                yield {"property": path, "change": "removed", "before": before[key]}
            else:
                yield from _property_changes(before[key], after[key], path)
    elif type(before) is not type(after) or before != after:
        yield {"property": pointer, "change": "modified", "before": before, "after": after}


def _indexed(model: dict) -> dict[str, dict]:
    try:
        if model["irVersion"] != "1" or not isinstance(model["elements"], list):
            raise ValueError("expected Architecture IR version 1")
        elements = model["elements"]
        index = {element["id"]: element for element in elements}
        if len(index) != len(elements) or not all(isinstance(key, str) for key in index):
            raise ValueError("invalid or duplicate IDs in Architecture IR")
        return index
    except (TypeError, KeyError) as exc:
        raise ValueError("expected Architecture IR version 1") from exc


def _impacted_elements(before: dict, after: dict, changed_ids: set[str]) -> list[str]:
    dependents: dict[str, set[str]] = defaultdict(set)
    for model in (before, after):
        relationships = model.get("relationships", [])
        if not isinstance(relationships, list):
            raise ValueError("expected a list of Architecture IR relationships")
        for relationship in relationships:
            if not isinstance(relationship, dict):
                raise ValueError("expected an Architecture IR relationship object")
            source, target = relationship.get("source"), relationship.get("target")
            if not isinstance(source, str) or not isinstance(target, str):
                raise ValueError("expected string source and target IDs in Architecture IR relationship")
            dependents[target].add(source)

    visited = changed_ids.copy()
    pending = list(changed_ids)
    while pending:
        affected = dependents[pending.pop()] - visited
        visited.update(affected)
        pending.extend(affected)
    return sorted(visited - changed_ids)


def semantic_diff(before: dict, after: dict) -> dict:
    old, new = _indexed(before), _indexed(after)
    changes = []
    for element_id in sorted(old.keys() | new.keys()):
        if element_id not in old:
            changes.append({"id": element_id, "change": "added", "after": new[element_id]})
        elif element_id not in new:
            changes.append({"id": element_id, "change": "removed", "before": old[element_id]})
        else:
            properties = list(_property_changes(old[element_id], new[element_id]))
            if properties:
                changes.append({"id": element_id, "change": "modified", "properties": properties})
    context = list(_property_changes(
        {key: before.get(key) for key in ("vehicle", "variant")},
        {key: after.get(key) for key in ("vehicle", "variant")},
    ))
    changed_ids = {change["id"] for change in changes}
    return {
        "diffVersion": "1",
        "context": context,
        "changes": changes,
        "impact": {"potentiallyAffectedIds": _impacted_elements(before, after, changed_ids)},
    }
