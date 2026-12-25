from __future__ import annotations

import unittest
from unittest.mock import patch

from studio_core.services import miniseries_package_service as package_service


class MiniseriesPackageFinalityTests(unittest.TestCase):
    def _script(self):
        return {
            "scenes": [
                {
                    "scene_id": "scene-1",
                    "scene_number": 1,
                    "source_page_number": 1,
                    "narration_text": "Narração sintética aprovada.",
                    "illustration": {
                        "frame_id": "frame-1",
                        "image_path": "/tmp/frame-1.png",
                        "sha256": "a" * 64,
                    },
                }
            ]
        }

    def _project(self):
        return {"id": "project-test", "title": "Minissérie sintética"}

    def test_final_status_requires_all_approved_audio_and_validated_audio_output(self):
        audio_state = {
            "tracks": {"scene-1": {"artifact_id": "audio-1"}},
            "blockers": [],
            "approved_scene_count": 1,
            "scene_count": 1,
            "all_scenes_approved": True,
            "narration_status": "approved_all_scenes",
        }
        rendered = {
            "status": "final",
            "artifact_kind": "final_miniseries_montage",
            "production_status": "final",
            "finalizable": True,
            "audio_included": True,
            "audio_assets_included": True,
        }
        with patch.object(package_service, "resolve_approved_scene_audio", return_value=audio_state), patch.object(
            package_service, "build_series_episode", return_value=rendered
        ):
            result = package_service.render_miniseries_package(
                self._project(), {"language": "pt-PT"}, "pt-PT", self._script()
            )
        self.assertEqual(result["status"], "final")
        self.assertEqual(result["artifact_kind"], "final_miniseries_montage")
        self.assertTrue(result["finalizable"])
        self.assertTrue(result["narration_assets_included"])
        self.assertTrue(result["audio_included"])

    def test_missing_scene_audio_is_an_animatic_without_audio_assets(self):
        audio_state = {
            "tracks": {},
            "blockers": [{"scene_id": "scene-1", "reason": "scene_audio_missing"}],
            "approved_scene_count": 0,
            "scene_count": 1,
            "all_scenes_approved": False,
            "narration_status": "silent_animatic",
        }
        rendered = {
            "status": "animatic_only",
            "artifact_kind": "animatic",
            "production_status": "animatic_only",
            "finalizable": False,
            "audio_included": False,
            "audio_assets_included": False,
        }
        with patch.object(package_service, "resolve_approved_scene_audio", return_value=audio_state), patch.object(
            package_service, "build_series_episode", return_value=rendered
        ):
            result = package_service.render_miniseries_package(
                self._project(), {"language": "pt-PT"}, "pt-PT", self._script()
            )
        self.assertEqual(result["status"], "animatic_only")
        self.assertEqual(result["artifact_kind"], "animatic")
        self.assertFalse(result["finalizable"])
        self.assertFalse(result["narration_assets_included"])
        self.assertFalse(result["audio_included"])

    def test_approved_ledger_without_validated_audio_stream_cannot_claim_final(self):
        audio_state = {
            "tracks": {"scene-1": {"artifact_id": "audio-1"}},
            "blockers": [],
            "approved_scene_count": 1,
            "scene_count": 1,
            "all_scenes_approved": True,
            "narration_status": "approved_all_scenes",
        }
        rendered = {
            "status": "animatic_only",
            "artifact_kind": "animatic",
            "production_status": "animatic_only",
            "finalizable": False,
            "audio_included": False,
            "audio_assets_included": False,
        }
        with patch.object(package_service, "resolve_approved_scene_audio", return_value=audio_state), patch.object(
            package_service, "build_series_episode", return_value=rendered
        ):
            result = package_service.render_miniseries_package(
                self._project(), {"language": "pt-PT"}, "pt-PT", self._script()
            )
        self.assertEqual(result["status"], "animatic_only")
        self.assertFalse(result["finalizable"])
        self.assertEqual(result["blocked_reason"], "approved_narration_missing_or_final_media_validation_failed")


if __name__ == "__main__":
    unittest.main()
