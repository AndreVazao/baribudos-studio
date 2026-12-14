from __future__ import annotations

import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_core.services import local_engine_auth
from studio_core.services.local_audio_installer_service import _coqui_server_py, _xtts_server_py
from studio_core.services.local_engine_manager_service import _A1111_AUTH_LAUNCHER, _COMFY_AUTH_LAUNCHER
from studio_core.services.illustration_provider_service import _validated_engine_url


class LocalEngineAuthTests(unittest.TestCase):
    def test_engine_tokens_are_persisted_privately_and_reused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(local_engine_auth, "_private_root", return_value=root), patch.object(
                local_engine_auth, "_harden_private_root"
            ):
                first = local_engine_auth.get_engine_token("coqui_tts")
                second = local_engine_auth.get_engine_token("coqui_tts")
                self.assertEqual(first, second)
                self.assertGreaterEqual(len(first), 40)
                if os.name == "posix":
                    self.assertEqual((root / "local-engine-tokens.json").stat().st_mode & 0o777, 0o600)
                else:
                    self.assertTrue((root / "local-engine-tokens.json").is_file())

    def test_bearer_and_basic_headers_are_engine_specific(self):
        with patch.object(local_engine_auth, "get_engine_token", side_effect=lambda provider: f"{provider}-secret-token"):
            bearer = local_engine_auth.bearer_auth_headers("comfyui")
            basic = local_engine_auth.basic_auth_headers("automatic1111")
        self.assertEqual(bearer["Authorization"], "Bearer comfyui-secret-token")
        decoded = base64.b64decode(basic["Authorization"].split(" ", 1)[1]).decode("utf-8")
        self.assertEqual(decoded, "baribudos:automatic1111-secret-token")

    def test_engine_launchers_enforce_http_authentication(self):
        self.assertIn("hmac.compare_digest", _COMFY_AUTH_LAUNCHER)
        self.assertIn("Bearer {token}", _COMFY_AUTH_LAUNCHER)
        self.assertIn("parser.set_defaults(api_auth=credential, gradio_auth=credential)", _A1111_AUTH_LAUNCHER)
        self.assertIn("hmac.compare_digest", _coqui_server_py())
        self.assertIn("hmac.compare_digest", _xtts_server_py())
        self.assertIn("safe_voice_path", _xtts_server_py())
        self.assertNotIn("Path(payload.output_path)", _coqui_server_py())
        self.assertNotIn("Path(payload.output_path)", _xtts_server_py())

    def test_engine_urls_must_be_loopback_and_use_fixed_ports(self):
        self.assertEqual(_validated_engine_url("http://127.0.0.1:8188", 8188), "http://127.0.0.1:8188")
        with self.assertRaises(RuntimeError):
            _validated_engine_url("http://10.0.0.8:8188", 8188)
        with self.assertRaises(RuntimeError):
            _validated_engine_url("http://127.0.0.1:9999", 8188)


if __name__ == "__main__":
    unittest.main()
