from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio_core.api.routes import assets, audiobooks, voice_library
from studio_core.services.auth_principal import AuthenticatedPrincipal, get_current_principal


class MediaUploadAndAudiobookOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(assets.router, prefix="/api")
        self.app.include_router(audiobooks.router, prefix="/api")
        self.app.include_router(voice_library.router, prefix="/api")
        self.client = TestClient(self.app)
        self.app.dependency_overrides[get_current_principal] = lambda: AuthenticatedPrincipal(
            user_id="user-a", name="Test", role="editor"
        )

    def tearDown(self):
        self.app.dependency_overrides.clear()

    def test_asset_upload_rejects_oversized_stream_and_removes_partial_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "asset.bin"
            with patch.object(assets, "MAX_ASSET_UPLOAD_BYTES", 10), patch.object(
                assets, "_assert_asset_access"
            ), patch.object(
                assets, "_build_asset_storage_path", return_value=(destination, "asset.bin")
            ):
                response = self.client.post(
                    "/api/assets/upload",
                    data={"ip_slug": "test", "asset_type": "cover", "context": "story"},
                    files={"file": ("asset.png", b"x" * 11, "image/png")},
                )
            self.assertEqual(response.status_code, 413)
            self.assertFalse(destination.exists())


    def test_asset_upload_without_project_id_succeeds_without_lock_generator_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "asset.png"
            asset = {
                "asset_id": "asset-global-1", "ip_slug": "test", "asset_type": "cover",
                "context": "story", "status": "draft", "storage_path": "editorial/assets/test/cover/asset.png",
            }
            with patch.object(assets, "_assert_asset_access"), \
                 patch.object(assets, "_build_asset_storage_path", return_value=(destination, "editorial/assets/test/cover/asset.png")), \
                 patch.object(assets, "register_asset", return_value=asset), \
                 patch.object(assets, "update_asset", return_value=asset):
                response = self.client.post(
                    "/api/assets/upload",
                    data={"ip_slug": "test", "asset_type": "cover", "context": "story"},
                    files={"file": ("asset.png", b"\\x89PNG\\r\\n\\x1a\\n" + b"payload", "image/png")},
                )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["asset"]["asset_id"], "asset-global-1")
            self.assertTrue(destination.is_file())


    def test_voice_sample_upload_rejects_mismatched_audio_signature(self):
        with patch.object(voice_library, "add_voice_sample") as add_sample:
            response = self.client.post(
                "/api/voice-library/upload",
                data={"name": "Bad sample", "language": "pt-PT"},
                files={"file": ("sample.wav", b"not a wav file", "audio/wav")},
            )
        self.assertEqual(response.status_code, 415)
        add_sample.assert_not_called()

    def test_voice_audio_signature_validator_accepts_allowed_formats(self):
        valid = {
            ".wav": b"RIFF1234WAVE",
            ".mp3": b"ID3header",
            ".m4a": b"0000ftypM4A ",
            ".ogg": b"OggSdata",
            ".flac": b"fLaCdata",
        }
        for extension, signature in valid.items():
            with self.subTest(extension=extension):
                self.assertTrue(voice_library._audio_signature_matches(extension, signature))
                self.assertFalse(voice_library._audio_signature_matches(extension, b"not audio"))
        self.assertFalse(voice_library._audio_signature_matches(".exe", b"RIFF1234WAVE"))

    def test_audiobook_export_rejects_another_users_voice_sample(self):
        project = {"id": "project-1", "created_by": "user-a", "story": {"pages": [{"text": "Olá"}]}}
        sample = {"id": "voice-1", "owner_user_id": "user-b", "file_path": "/private/voice.wav"}
        with patch.object(audiobooks, "_get_project", return_value=project), patch.object(
            audiobooks, "require_project_access"
        ), patch.object(audiobooks, "is_project_story_approved", return_value=True), patch.object(
            audiobooks, "get_voice_sample", return_value=sample
        ), patch.object(
            audiobooks, "build_audiobook"
        ) as build:
            response = self.client.post(
                "/api/audiobooks/export/project-1",
                json={"voice_sample_id": "voice-1"},
            )
        self.assertEqual(response.status_code, 404)
        build.assert_not_called()

    def test_audiobook_response_never_exposes_voice_storage_path(self):
        project = {"id": "project-1", "created_by": "user-a", "story": {"pages": [{"text": "Olá"}]}}
        sample = {
            "id": "voice-1", "owner_user_id": "user-a", "name": "Minha voz",
            "file_path": "/private/voice.wav", "source_path": "/private/source.wav",
        }
        output = {"file_url": "/api/assets/audio-1/file", "file_path": "/private/book.wav"}
        with patch.object(audiobooks, "_get_project", return_value=project), patch.object(
            audiobooks, "require_project_access"
        ), patch.object(audiobooks, "is_project_story_approved", return_value=True), patch.object(
            audiobooks, "get_voice_sample", return_value=sample
        ), patch.object(
            audiobooks, "build_audiobook", return_value={"pt-PT": output}
        ), patch.object(audiobooks, "update_json_item"):
            response = self.client.post(
                "/api/audiobooks/export/project-1",
                json={"voice_sample_id": "voice-1"},
            )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertNotIn("file_path", body["voice_sample"])
        self.assertNotIn("source_path", body["voice_sample"])


class VoicePreviewSilentFallbackTests(unittest.TestCase):
    def test_system_tts_does_not_create_silent_preview_when_engine_is_missing(self) -> None:
        from studio_core.services import voice_preview_service as preview

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "preview.wav"
            with patch.object(preview, "_espeak_command", return_value=""):
                with self.assertRaisesRegex(RuntimeError, "Nenhum motor TTS local"):
                    preview._synthesize_system_tts("Texto de preview", output_path, "pt-PT")
            self.assertFalse(output_path.exists())

    def test_voice_preview_fallback_does_not_report_success_without_audio_engine(self) -> None:
        from studio_core.services import voice_preview_service as preview

        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(preview, "_preview_dir", return_value=Path(temp_dir)):
                with patch.object(preview, "_espeak_command", return_value=""):
                    with self.assertRaisesRegex(RuntimeError, "Nenhum motor TTS local"):
                        preview.generate_voice_preview({"provider": "system_tts", "text": "Texto"}, owner_user_id="user-1")
            self.assertFalse(list(Path(temp_dir).glob("voice_preview_*.wav")))


if __name__ == "__main__":
    unittest.main()
