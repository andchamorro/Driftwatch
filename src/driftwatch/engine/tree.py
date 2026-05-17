"""Change plan and hierarchical tree.

A ChangePlan is the flat list of file operations rclone would perform.
It can summarize itself (total bytes, counts) and materialize a tree
structure for the UI diff explorer.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from typing import Literal

Op = Literal["add", "modify", "delete", "rename"]


@dataclass
class ChangeEntry:
    path: str
    op: Op
    size: int = 0            # bytes to transfer (0 for deletes)
    old_path: str | None = None  # for renames

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass
class ChangePlan:
    entries: list[ChangeEntry] = field(default_factory=list)

    # ---- summary ----

    @property
    def transfer_bytes(self) -> int:
        return sum(e.size for e in self.entries if e.op in ("add", "modify"))

    @property
    def files_added(self) -> int:
        return sum(1 for e in self.entries if e.op == "add")

    @property
    def files_modified(self) -> int:
        return sum(1 for e in self.entries if e.op == "modify")

    @property
    def files_deleted(self) -> int:
        return sum(1 for e in self.entries if e.op == "delete")

    @property
    def files_renamed(self) -> int:
        return sum(1 for e in self.entries if e.op == "rename")

    def changed_paths(self) -> Iterator[str]:
        for e in self.entries:
            yield e.path

    # ---- queries ----

    def large_entries(self, threshold_bytes: int) -> list[ChangeEntry]:
        return sorted(
            (e for e in self.entries if e.size >= threshold_bytes),
            key=lambda e: e.size,
            reverse=True,
        )

    # ---- hierarchical view ----

    def to_tree(self) -> dict:
        """Return a nested dict: {name, size, op?, children: {...}}."""
        root: dict = {"name": "", "size": 0, "children": {}}
        for entry in self.entries:
            parts = entry.path.split("/")
            node = root
            for part in parts[:-1]:
                child = node["children"].setdefault(
                    part, {"name": part, "size": 0, "children": {}}
                )
                child["size"] += entry.size
                node = child
            leaf = node["children"].setdefault(
                parts[-1],
                {"name": parts[-1], "size": 0, "op": entry.op, "children": {}},
            )
            leaf["size"] += entry.size
            leaf["op"] = entry.op
            root["size"] += entry.size
        return _finalize_tree(root)

    # ---- serialization ----

    def to_json(self) -> str:
        return json.dumps([e.as_dict() for e in self.entries])

    @classmethod
    def from_json(cls, text: str | None) -> ChangePlan:
        if not text:
            return cls()
        data = json.loads(text)
        return cls(entries=[ChangeEntry(**item) for item in data])


def _finalize_tree(node: dict) -> dict:
    """Convert children dict -> sorted list, recursively."""
    children = [_finalize_tree(c) for c in node["children"].values()]
    children.sort(key=lambda n: n["size"], reverse=True)
    node["children"] = children
    return node
