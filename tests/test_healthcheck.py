from __future__ import annotations

import os
import time

from app.healthcheck import main, touch_heartbeat


def test_fresh_heartbeat_is_healthy(tmp_path, monkeypatch):
    path = tmp_path / "heartbeat"
    touch_heartbeat(str(path))
    monkeypatch.setenv("HEARTBEAT_PATH", str(path))
    assert main() == 0


def test_missing_heartbeat_is_unhealthy(tmp_path, monkeypatch):
    monkeypatch.setenv("HEARTBEAT_PATH", str(tmp_path / "never-written"))
    assert main() == 1


def test_stale_heartbeat_is_unhealthy(tmp_path, monkeypatch):
    path = tmp_path / "heartbeat"
    touch_heartbeat(str(path))
    old = time.time() - 600
    os.utime(path, (old, old))
    monkeypatch.setenv("HEARTBEAT_PATH", str(path))
    monkeypatch.setenv("HEARTBEAT_MAX_AGE", "90")
    assert main() == 1


def test_touch_is_atomic_and_leaves_no_temp_files(tmp_path):
    path = tmp_path / "heartbeat"
    for _ in range(5):
        touch_heartbeat(str(path))
    assert [p.name for p in tmp_path.iterdir()] == ["heartbeat"]
