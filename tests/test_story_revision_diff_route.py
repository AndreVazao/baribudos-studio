from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from studio_core.services.auth_principal import AuthenticatedPrincipal
from studio_core.services.story_revision_ledger_service import append_story_revision
from studio_core.api.routes import story_source


class StoryRevisionDiffRouteTests(unittest.TestCase):
    def test_diff_compares_immutable_original_with_current_working_revision(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            working_story = {
                "title": "A semente",
                "language": "pt-PT",
                "raw_text": "Roko encontrou uma semente.\n\nLuma ajudou a cuidar dela.",
                "pages": [{"pageNumber": 1, "text": "Roko encontrou uma semente. Luma ajudou a cuidar dela."}],
                "generation_rework_mode": "light_revision",
            }
            revision = append_story_revision(
                root,
                story=working_story,
                project_id="project-1",
                saga_id="baribudos",
                story_id="project-1:pt-PT",
                language="pt-PT",
                prompt_version="story-contract-v1:light_revision",
                provider="test",
                model="test",
            )
            project = {
                "id": "project-1",
                "saga_slug": "baribudos",
                "story_source": {
                    "story_source_text": "Roko achou uma semente.",
                    "extracted_text_sha256": "a" * 64,
                },
                "story_revisions": {
                    "pt-PT": {
                        "revision_id": revision["revision_id"],
                        "content_sha256": revision["content_sha256"],
                        "status": "needs_review",
                    }
                },
            }
            principal = AuthenticatedPrincipal(user_id="owner-1", name="Owner", role="owner")
            with patch.object(story_source, "APP_CONFIG", SimpleNamespace(storage_root=root)), patch.object(
                story_source, "read_json", return_value=[project]
            ):
                result = story_source.get_story_revision_diff("project-1", "pt-PT", principal)
            self.assertTrue(result["ok"])
            self.assertIn("original-importado", result["diff"])
            self.assertIn("edicao-de-trabalho", result["diff"])
            self.assertGreater(result["added_lines"], 0)
            self.assertTrue(result["approval_required"])

    def test_diff_rejects_project_without_revision(self) -> None:
        project = {"id": "project-1", "saga_slug": "baribudos", "story_revisions": {}}
        principal = AuthenticatedPrincipal(user_id="owner-1", name="Owner", role="owner")
        with patch.object(story_source, "read_json", return_value=[project]):
            with self.assertRaises(HTTPException) as raised:
                story_source.get_story_revision_diff("project-1", "pt-PT", principal)
        self.assertEqual(raised.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
