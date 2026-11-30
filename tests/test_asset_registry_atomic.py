from __future__ import annotations

import json
import multiprocessing
import os
from pathlib import Path

import pytest

from studio_core.services import asset_registry_service as registry


def _register_in_child(registry_path: str, lock_path: str, index: int) -> None:
    registry.REGISTRY_PATH = Path(registry_path)
    registry.LOCK_PATH = Path(lock_path)
    registry.register_asset({
        "ip_slug": "concurrency-test",
        "asset_type": "test_asset",
        "context": "test",
        "language": "pt",
        "url": f"file-{index}",
        "storage_path": f"test/{index}",
        "status": "draft",
    })


def _set_registry_paths(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    path = tmp_path / "assets_registry.json"
    lock = tmp_path / "assets_registry.json.lock"
    monkeypatch.setattr(registry, "REGISTRY_PATH", path)
    monkeypatch.setattr(registry, "LOCK_PATH", lock)
    return path, lock


def test_atomic_replace_failure_preserves_previous_registry(tmp_path, monkeypatch):
    path, _ = _set_registry_paths(tmp_path, monkeypatch)
    original = [{"asset_id": "previous", "value": "intact"}]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(original), encoding="utf-8")

    def fail_replace(_src, _dst):
        raise OSError("simulated replace interruption")

    monkeypatch.setattr(registry.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace interruption"):
        registry._save_registry([{"asset_id": "new", "value": "replacement"}])

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert not list(tmp_path.glob("assets_registry.json.*.tmp"))


def test_registry_readers_never_observe_partial_json(tmp_path, monkeypatch):
    path, _ = _set_registry_paths(tmp_path, monkeypatch)
    registry._save_registry([{"sequence": 0, "payload": "x" * 2048}])

    for sequence in range(1, 80):
        registry._save_registry([{"sequence": sequence, "payload": "y" * 4096}])
        parsed = json.loads(path.read_text(encoding="utf-8"))
        assert parsed[0]["sequence"] == sequence
        assert len(parsed[0]["payload"]) == 4096


def test_multiprocess_register_does_not_lose_updates(tmp_path):
    registry_path = tmp_path / "assets_registry.json"
    lock_path = tmp_path / "assets_registry.json.lock"
    registry_path.parent.mkdir(parents=True, exist_ok=True)

    # Spawn gives each worker an independent interpreter, exercising the OS lock
    # rather than relying on a shared in-process mutex.
    context = multiprocessing.get_context("spawn")
    count = 8
    processes = [
        context.Process(target=_register_in_child, args=(str(registry_path), str(lock_path), i))
        for i in range(count)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=45)

    for process in processes:
        if process.is_alive():
            process.terminate()
            process.join()
            pytest.fail("registry worker hung while acquiring/releasing process lock")
        assert process.exitcode == 0

    items = json.loads(registry_path.read_text(encoding="utf-8"))
    assert len(items) == count
    assert len({item["asset_id"] for item in items}) == count
    assert sorted(item["version"] for item in items) == list(range(1, count + 1))
