from __future__ import annotations

import json
import multiprocessing
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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


class AssetRegistryAtomicTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.registry_path = self.root / "assets_registry.json"
        self.lock_path = self.root / "assets_registry.json.lock"
        registry.REGISTRY_PATH = self.registry_path
        registry.LOCK_PATH = self.lock_path

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_missing_registry_is_treated_as_empty(self):
        self.assertEqual(registry._load_registry(), [])

    def test_corrupt_json_fails_closed_and_mutation_preserves_original_bytes(self):
        corrupt = b'[{"asset_id":"preserve-me"},'
        self.registry_path.write_bytes(corrupt)
        with self.assertRaises(registry.AssetRegistryCorruptionError):
            registry._load_registry()
        with self.assertRaises(registry.AssetRegistryCorruptionError):
            registry.register_asset({
                "ip_slug": "must-not-overwrite",
                "asset_type": "test_asset",
                "context": "test",
                "language": "pt",
                "status": "draft",
            })
        self.assertEqual(self.registry_path.read_bytes(), corrupt)

    def test_invalid_registry_structure_fails_closed(self):
        for invalid in ('{"asset_id":"not-a-list"}', '[null]', '["not-an-object"]', '42'):
            with self.subTest(invalid=invalid):
                self.registry_path.write_text(invalid, encoding="utf-8")
                with self.assertRaises(registry.AssetRegistryCorruptionError):
                    registry._load_registry()

    def test_replace_failure_preserves_previous_registry_and_cleans_temp(self):
        previous = [{"asset_id": "previous", "value": "intact"}]
        self.registry_path.write_text(json.dumps(previous), encoding="utf-8")
        with patch.object(registry.os, "replace", side_effect=OSError("simulated replace interruption")):
            with self.assertRaisesRegex(OSError, "simulated replace interruption"):
                registry._save_registry([{"asset_id": "new", "value": "replacement"}])
        self.assertEqual(json.loads(self.registry_path.read_text(encoding="utf-8")), previous)
        self.assertEqual(list(self.root.glob("assets_registry.json.*.tmp")), [])

    def test_repeated_atomic_replacements_are_complete_json(self):
        registry._save_registry([{"sequence": 0, "payload": "x" * 2048}])
        for sequence in range(1, 80):
            registry._save_registry([{"sequence": sequence, "payload": "y" * 4096}])
            parsed = json.loads(self.registry_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed[0]["sequence"], sequence)
            self.assertEqual(len(parsed[0]["payload"]), 4096)

    def test_independent_processes_register_without_lost_updates(self):
        context = multiprocessing.get_context("spawn")
        process_count = 8
        workers = [
            context.Process(target=_register_in_child, args=(str(self.registry_path), str(self.lock_path), index))
            for index in range(process_count)
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=45)
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join()
                self.fail("registry worker hung while acquiring/releasing process lock")
            self.assertEqual(worker.exitcode, 0)
        items = json.loads(self.registry_path.read_text(encoding="utf-8"))
        self.assertEqual(len(items), process_count)
        self.assertEqual(len({item["asset_id"] for item in items}), process_count)
        self.assertEqual(sorted(item["version"] for item in items), list(range(1, process_count + 1)))


if __name__ == "__main__":
    unittest.main()
