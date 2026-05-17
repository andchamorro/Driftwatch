from driftwatch.engine.tree import ChangeEntry, ChangePlan


def _plan():
    return ChangePlan(entries=[
        ChangeEntry(path="docs/a.txt", op="add", size=100),
        ChangeEntry(path="docs/b.txt", op="modify", size=200),
        ChangeEntry(path="media/video.mp4", op="add", size=5_000_000),
        ChangeEntry(path="old.log", op="delete"),
    ])


def test_summary():
    p = _plan()
    assert p.transfer_bytes == 100 + 200 + 5_000_000
    assert p.files_added == 2
    assert p.files_modified == 1
    assert p.files_deleted == 1


def test_large_entries():
    p = _plan()
    large = p.large_entries(1_000_000)
    assert len(large) == 1
    assert large[0].path == "media/video.mp4"


def test_tree_hierarchy():
    tree = _plan().to_tree()
    assert tree["size"] == 5_000_300
    names = {c["name"] for c in tree["children"]}
    assert names == {"docs", "media", "old.log"}
    docs = next(c for c in tree["children"] if c["name"] == "docs")
    assert docs["size"] == 300
    assert {c["name"] for c in docs["children"]} == {"a.txt", "b.txt"}


def test_json_roundtrip():
    p = _plan()
    round = ChangePlan.from_json(p.to_json())
    assert [e.as_dict() for e in round.entries] == [e.as_dict() for e in p.entries]
    assert ChangePlan.from_json(None).entries == []
