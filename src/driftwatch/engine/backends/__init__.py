"""Sync backend implementations (rclone, rsync).

Each backend implements the SyncBackend protocol defined in base.py.
The Executor holds a registry of instantiated backends keyed by name.
"""
