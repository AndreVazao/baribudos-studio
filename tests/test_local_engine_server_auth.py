from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from studio_core.services.local_audio_installer_service import _coqui_server_py, _xtts_server_py


class LocalEngineServerAuthTests(unittest.TestCase):
    def _load_app(self, source: str, root: Path, token: str):
        namespace = {"__name__": "baribudos_test_engine"}
        environment = {
            "BARIBUDOS_ENGINE_BEARER_TOKEN": token,
            "BARIBUDOS_AUDIO_OUTPUTS_ROOT": str(root / "outputs"),
            "BARIBUDOS_AUDIO_MODELS_ROOT": str(root / "models"),
            "BARIBUDOS_AUDIO_VOICES_ROOT": str(root / "voices"),
        }
        with patch.dict(os.environ, environment, clear=False):
            exec(source, namespace)
        return namespace, TestClient(namespace["app"])

    def _exercise_server(self, source: str, root: Path, token: str):
        namespace, client = self._load_app(source, root, token)
        self.assertEqual(client.get("/docs").status_code, 401)
        self.assertEqual(client.post("/synthesize", json={"text": "test"}).status_code, 401)

        class FakeEngine:
            def tts_to_file(self, *, text: str, file_path: str, **kwargs):
                Path(file_path).write_bytes(b"synthetic-audio")

        namespace["TTS"] = lambda **kwargs: FakeEngine()
        response = client.post(
            "/synthesize",
            headers={"Authorization": f"Bearer {token}"},
            json={"text": "synthetic", "output_path": str(root / "outside.wav")},
        )
        self.assertEqual(response.status_code, 200)
        result_path = Path(response.json()["file_path"]).resolve()
        output_root = (root / "outputs").resolve()
        self.assertEqual(result_path.parent, output_root)
        self.assertTrue(result_path.is_file())
        self.assertFalse((root / "outside.wav").exists())
        return namespace, client

    def test_coqui_requires_bearer_and_chooses_its_own_output_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            self._exercise_server(_coqui_server_py(), Path(temporary), "coqui-test-token")

    def test_xtts_requires_bearer_and_chooses_its_own_output_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            namespace, _ = self._exercise_server(_xtts_server_py(), Path(temporary), "xtts-test-token")
            with self.assertRaises(HTTPException):
                namespace["safe_voice_path"]("/etc/passwd")

    def test_xtts_rejects_symlinked_voice_sample(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            namespace, _ = self._load_app(_xtts_server_py(), root, "xtts-test-token")
            outside = root / "outside.wav"
            outside.write_bytes(b"voice")
            link = root / "voices" / "outside.wav"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("Symlink creation is not permitted in this environment.")
            with self.assertRaises(HTTPException):
                namespace["safe_voice_path"](str(link))


if __name__ == "__main__":
    unittest.main()
