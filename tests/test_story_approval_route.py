from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio_core.services.auth_principal import AuthenticatedPrincipal
from studio_core.services.story_revision_ledger_service import append_story_revision
from studio_core.api.routes import story_approvals


class StoryApprovalRouteTests(unittest.TestCase):
    def test_owner_decision_is_bound_to_current_project_revision(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            story = {
                "title": "A semente",
                "language": "pt-PT",
                "raw_text": "Roko cuida da semente.",
                "pages": [{"pageNumber": 1, "text": "Roko cuida da semente."}],
            }
            revision = append_story_revision(
                root,
                story=story,
                project_id="project-1",
                saga_id="baribudos",
                story_id="project-1:pt-PT",
                language="pt-PT",
                prompt_version="story-contract-v1",
                provider="test",
                model="test",
            )
            project = {
                "id": "project-1",
                "saga_slug": "baribudos",
                "created_by": "owner-1",
                "story_revisions": {
                    "pt-PT": {
                        "revision_id": revision["revision_id"],
                        "content_sha256": revision["content_sha256"],
                        "status": "needs_review",
                    }
                },
            }
            principal = AuthenticatedPrincipal(user_id="owner-1", name="Owner", role="owner")
            updated = {}

            def fake_update(_path, _project_id, updater):
                updated.update(updater(project))
                return updated

            with patch.object(story_approvals, "APP_CONFIG", SimpleNamespace(storage_root=root)), patch.object(
                story_approvals, "_get_project", return_value=project
            ), patch.object(story_approvals, "update_json_item", side_effect=fake_update):
                result = story_approvals.decide_story_revision(
                    "project-1",
                    "pt-PT",
                    {"revision_id": revision["revision_id"], "decision": "approve"},
                    principal,
                )

            self.assertTrue(result["ok"])
            self.assertTrue(result["approval"]["approved"])
            self.assertEqual(updated["story_revisions"]["pt-PT"]["status"], "approve")

    def test_stale_revision_cannot_be_approved(self) -> None:
        project = {
            "id": "project-1",
            "saga_slug": "baribudos",
            "created_by": "owner-1",
            "story_revisions": {"pt-PT": {"revision_id": "new-revision", "content_sha256": "0" * 64}},
        }
        principal = AuthenticatedPrincipal(user_id="owner-1", name="Owner", role="owner")
        with patch.object(story_approvals, "_get_project", return_value=project):
            with self.assertRaisesRegex(Exception, "já não é a versão de trabalho atual"):
                story_approvals.decide_story_revision(
                    "project-1",
                    "pt-PT",
                    {"revision_id": "old-revision", "decision": "approve"},
                    principal,
                )


if __name__ == "__main__":
    unittest.main()
