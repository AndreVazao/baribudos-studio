from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_core.core.config import APP_CONFIG
from studio_core.core.storage import read_json, write_json


class AtomicJsonStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_interrupted_atomic_write_preserves_previous_json(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            target = self.root / "data" / "projects.json"
            target.parent.mkdir(parents=True)
            original = b'[\n  {"id": "project-1", "title": "intact"}\n]\n'
            target.write_bytes(original)

            with patch("studio_core.core.storage.os.fsync", side_effect=OSError("simulated_power_loss")):
                with self.assertRaisesRegex(OSError, "simulated_power_loss"):
                    write_json("data/projects.json", [{"id": "project-1", "title": "replacement"}])

            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(read_json("data/projects.json"), [{"id": "project-1", "title": "intact"}])
            self.assertEqual(list(target.parent.glob("projects.json.*.tmp")), [])

    def test_successful_write_replaces_json_with_complete_document(self) -> None:
        with patch.object(APP_CONFIG, "storage_root", self.root):
            value = [{"id": "project-2", "title": "complete"}]
            self.assertEqual(write_json("data/projects.json", value), value)
            self.assertEqual(json.loads((self.root / "data" / "projects.json").read_text(encoding="utf-8")), value)


if __name__ == "__main__":
    unittest.main()
