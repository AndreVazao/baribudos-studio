from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import HTTPException

from studio_core.api.routes import videos
from studio_core.services.auth_principal import AuthenticatedPrincipal
from studio_core.services.miniseries_adaptation_service import (
    MiniseriesAdaptationError,
    build_miniseries_script,
)


class MiniseriesAdaptationServiceTests(unittest.TestCase):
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
                "illustration_path": "/private/page-1.png",
                "illustration_frame_id": "frame-1",
            },
            {
                **story["pages"][1],
                "has_illustration": True,
                "illustration_path": "/private/page-2.png",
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
            ["/private/page-1.png", "/private/page-2.png"],
        )
        self.assertEqual(
            [scene["source_page_number"] for scene in script["scenes"]],
            [1, 2],
        )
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


class MiniseriesVideoRouteTests(unittest.TestCase):
    def setUp(self):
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

    def test_approved_story_exports_page_bound_silent_animatic(self):
        enriched = {
            **self.project["language_variants"]["pt-PT"],
            "pages": [
                {
                    "pageNumber": 1,
                    "text": "Texto literal da página um.",
                    "has_illustration": True,
                    "illustration_path": "/private/one.png",
                    "illustration_frame_id": "frame-one",
                },
                {
                    "pageNumber": 2,
                    "text": "Texto literal da página dois.",
                    "has_illustration": True,
                    "illustration_path": "/private/two.png",
                    "illustration_frame_id": "frame-two",
                },
            ],
        }
        captured = {}

        def fake_build(_story, payload):
            captured["payload"] = payload
            return {
                "file_path": "/private/animatic.mp4",
                "frames_used": len(payload["sequence_frames"]),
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
            patch.object(videos, "resolve_approved_series_audio", return_value=None),
            patch.object(videos, "build_series_episode", side_effect=fake_build),
            patch.object(videos, "update_json_item"),
        ):
            response = videos.export_video("project-1", {"language": "pt-PT"}, self.principal)

        result = response["result"]
        self.assertEqual(
            [item["page_number"] for item in captured["payload"]["sequence_frames"]],
            [1, 2],
        )
        self.assertEqual(
            [item["image_path"] for item in captured["payload"]["sequence_frames"]],
            ["/private/one.png", "/private/two.png"],
        )
        self.assertEqual(
            [scene["narration_text"] for scene in result["scenes"]],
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
        self.assertIn("ilustrações", str(raised.exception.detail).lower())


if __name__ == "__main__":
    unittest.main()
