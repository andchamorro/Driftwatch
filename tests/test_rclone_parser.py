from driftwatch.engine.rclone import _log_to_entry


def test_add_entry_parsed_from_dryrun_log():
    log = {
        "level": "notice",
        "msg": "Skipped copy as --dry-run is set (size 1.5Mi)",
        "object": "docs/notes.txt",
        "objectType": "*local.Object",
    }
    entry = _log_to_entry(log)
    assert entry is not None
    assert entry.op == "add"
    assert entry.path == "docs/notes.txt"
    assert entry.size == int(1.5 * 1024**2)


def test_modify_entry_parsed():
    log = {"msg": "Skipped update as --dry-run is set (size 200)", "object": "x.txt"}
    entry = _log_to_entry(log)
    assert entry is not None and entry.op == "modify" and entry.size == 200


def test_delete_entry_parsed():
    log = {"msg": "Skipped delete as --dry-run is set", "object": "stale.bin"}
    entry = _log_to_entry(log)
    assert entry is not None and entry.op == "delete" and entry.size == 0


def test_non_dryrun_log_is_ignored():
    log = {"msg": "There was nothing to transfer", "level": "info"}
    assert _log_to_entry(log) is None


def test_size_field_fallback():
    # rclone occasionally emits size as a separate field
    log = {"msg": "Skipped copy as --dry-run is set", "object": "a", "size": 512}
    entry = _log_to_entry(log)
    assert entry is not None and entry.size == 512
