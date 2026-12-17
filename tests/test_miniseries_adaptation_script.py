from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from PIL import Image

from studio_core.api.routes import videos
from studio_core.services.auth_principal import AuthenticatedPrincipal
from studio_core.services.miniseries_adaptation_service import (
    MiniseriesAdaptationError,
    build_miniseries_script,
)


class MiniseriesAdaptationServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.storage_patch = patch('studio_core.services.book_media_service.APP_CONFIG.storage_root', self.root)
        self.storage_patch.start()
        self.images = []
        for name in ("page-1.png", "page-2.png"):
            path = self.root / name
            Image.new("RGB", (16, 16), (20, 80, 120)).save(path, format="PNG")
            self.images.append(str(path))

    def tearDown(self):
        self.storage_patch.stop()
        self.temp.cleanup()

    def _project(self):
        return {
            "id": "project-1",
            "story_revisions": {
                "pt-PT": {
                    "revision_id": "story-rev-1",
                    "content_sha256": "a" * 64,
                }
            },
        }

    def _story(self):
        return {
            "title": "História aprovada",
            "language": "pt-PT",
            "pages": [
                {"pageNumber": 1, "text": "A Luma entrou na floresta."},
                {"pageNumber": 2, "text": "O Roko encontrou uma pegada."},
            ],
        }

    def _enriched(self):
        story = self._story()
        story["pages"] = [
            {
                **story["pages"][0],
                "has_illustration": True,
                "illustration_path": self.images[0],
                "illustration_frame_id": "frame-1",
            },
            {
                **story["pages"][1],
                "has_illustration": True,
                "illustration_path": self.images[1],
                "illustration_frame_id": "frame-2",
            },
        ]
        return story

    def test_script_uses_exact_approved_page_text_and_matching_illustrations(self):
        script = build_miniseries_script(
            self._project(),
            self._story(),
            language="pt-PT",
            enriched_story=self._enriched(),
        )
        self.assertEqual(len(script["scenes"]), 2)
        self.assertEqual(
            [scene["narration_text"] for scene in script["scenes"]],
            ["A Luma entrou na floresta.", "O Roko encontrou uma pegada."],
        )
        self.assertEqual(
            [scene["illustration"]["image_path"] for scene in script["scenes"]],
            self.images,
        )
        self.assertEqual(
            [scene["source_page_number"] for scene in script["scenes"]],
            [1, 2],
        )
        self.assertTrue(all(len(scene["illustration"]["sha256"]) == 64 for scene in script["scenes"]))
        self.assertEqual(script["narration_policy"], "exact_approved_page_text_only")

    def test_template_source_blocked_even_if_story_text_is_present(self):
        project = {**self._project(), "template_id": "template-1"}
        with self.assertRaisesRegex(MiniseriesAdaptationError, "template_source_blocked"):
            build_miniseries_script(
                project,
                self._story(),
                language="pt-PT",
                enriched_story=self._enriched(),
            )

    def test_missing_illustration_blocks_scene_creation(self):
        enriched = self._enriched()
        enriched["pages"][1]["has_illustration"] = False
        with self.assertRaisesRegex(MiniseriesAdaptationError, "approved_page_illustration_missing:2"):
            build_miniseries_script(
                self._project(),
                self._story(),
                language="pt-PT",
                enriched_story=enriched,
            )

    def test_corrupt_illustration_is_rejected(self):
        corrupt = self.root / "corrupt.png"
        corrupt.write_bytes(b"not an image")
        enriched = self._enriched()
        enriched["pages"][0]["illustration_path"] = str(corrupt)
        with self.assertRaisesRegex(MiniseriesAdaptationError, "approved_page_illustration_invalid:1"):
            build_miniseries_script(
                self._project(),
                self._story(),
                language="pt-PT",
                enriched_story=enriched,
            )


class MiniseriesVideoRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.storage_patch = patch('studio_core.services.book_media_service.APP_CONFIG.storage_root', self.root)
        self.storage_patch.start()
        self.images = []
        for name in ("one.png", "two.png"):
            path = self.root / name
            Image.new("RGB", (16, 16), (20, 80, 120)).save(path, format="PNG")
            self.images.append(str(path))
        self.project = {
            "id": "project-1",
            "title": "História aprovada",
            "language": "pt-PT",
            "story_revisions": {
                "pt-PT": {
                    "revision_id": "story-rev-1",
                    "content_sha256": "a" * 64,
                }
            },
            "language_variants": {
                "pt-PT": {
                    "title": "História aprovada",
                    "language": "pt-PT",
                    "pages": [
                        {"pageNumber": 1, "text": "Texto literal da página um."},
                        {"pageNumber": 2, "text": "Texto literal da página dois."},
                    ],
                }
            },
            "outputs": {},
        }
        self.principal = AuthenticatedPrincipal(
            user_id="editor-test",
            name="Editor Test",
            role="editor",
        )

    def tearDown(self):
        self.storage_patch.stop()
        self.temp.cleanup()

    def test_approved_story_exports_page_bound_silent_animatic(self):
        enriched = {
            **self.project["language_variants"]["pt-PT"],
            "pages": [
                {
                    "pageNumber": 1,
                    "text": "Texto literal da página um.",
                    "has_illustration": True,
                    "illustration_path": self.images[0],
                    "illustration_frame_id": "frame-one",
                },
                {
                    "pageNumber": 2,
                    "text": "Texto literal da página dois.",
                    "has_illustration": True,
                    "illustration_path": self.images[1],
                    "illustration_frame_id": "frame-two",
                },
            ],
        }
        captured = {}

        def fake_package(project, story, language, script, **kwargs):
            captured["script"] = script
            return {
                "file_path": "/private/animatic.mp4",
                "frames_used": len(script["scenes"]),
                "scenes": [
                    {"scene_id": scene["scene_id"], "narration_text": scene["narration_text"]}
                    for scene in script["scenes"]
                ],
                "narration_status": "silent_animatic",
                "audio_included": False,
                "status": "animatic_only",
                "artifact_kind": "animatic",
                "production_status": "animatic_only",
                "finalizable": False,
            }

        with (
            patch.object(videos, "_get_project", return_value=self.project),
            patch.object(videos, "require_project_access"),
            patch.object(videos, "is_project_story_approved", return_value=True),
            patch.object(videos, "approved_page_illustrations", return_value=(enriched, {"ok": True})),
            patch.object(videos, "render_miniseries_package", side_effect=fake_package),
            patch.object(videos, "update_json_item"),
        ):
            response = videos.export_video("project-1", {"language": "pt-PT"}, self.principal)

        result = response["result"]
        self.assertEqual(
            [scene["narration_text"] for scene in captured["script"]["scenes"]],
            ["Texto literal da página um.", "Texto literal da página dois."],
        )
        self.assertEqual(result["narration_status"], "silent_animatic")
        self.assertFalse(result["audio_included"])
        self.assertEqual(result["artifact_kind"], "animatic")
        self.assertFalse(result["finalizable"])

    def test_unapproved_story_is_blocked(self):
        with (
            patch.object(videos, "_get_project", return_value=self.project),
            patch.object(videos, "require_project_access"),
            patch.object(videos, "is_project_story_approved", return_value=False),
        ):
            with self.assertRaises(HTTPException) as raised:
                videos.export_video("project-1", {"language": "pt-PT"}, self.principal)
        self.assertEqual(raised.exception.status_code, 409)

    def test_template_is_blocked_even_when_approval_resolver_claims_true(self):
        project = {**self.project, "is_template": True}
        with (
            patch.object(videos, "_get_project", return_value=project),
            patch.object(videos, "require_project_access"),
            patch.object(videos, "is_project_story_approved", return_value=True),
        ):
            with self.assertRaises(HTTPException) as raised:
                videos.export_video("project-1", {"language": "pt-PT"}, self.principal)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("template", str(raised.exception.detail).lower())

    def test_missing_approved_illustration_blocks_animatic(self):
        enriched = self.project["language_variants"]["pt-PT"]
        with (
            patch.object(videos, "_get_project", return_value=self.project),
            patch.object(videos, "require_project_access"),
            patch.object(videos, "is_project_story_approved", return_value=True),
            patch.object(videos, "approved_page_illustrations", return_value=(enriched, {
                "ok": False,
                "missing": [{"page_number": 2, "reason": "illustration_missing_or_ambiguous"}],
            })),
        ):
            with self.assertRaises(HTTPException) as raised:
                videos.export_video("project-1", {"language": "pt-PT"}, self.principal)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIsInstance(raised.exception.detail, dict)
        self.assertEqual(raised.exception.detail["message"], "Ilustrações aprovadas obrigatórias.")
        missing = raised.exception.detail["illustrations"]["missing"]
        self.assertEqual(missing, [{"page_number": 2, "reason": "illustration_missing_or_ambiguous"}])


if __name__ == "__main__":
    unittest.main()
