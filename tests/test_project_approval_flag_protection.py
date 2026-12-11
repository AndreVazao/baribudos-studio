from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import HTTPException

from studio_core.core.models import ProjectPatch
from studio_core.services.auth_principal import AuthenticatedPrincipal
from studio_core.api.routes import projects


class ProjectApprovalFlagProtectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.principal = AuthenticatedPrincipal(user_id="owner-1", name="Owner", role="owner")

    def test_project_patch_cannot_set_editorial_approval(self) -> None:
        payload = ProjectPatch(editorial_status="approved")
        with self.assertRaises(HTTPException) as raised:
            projects.patch_project("project-1", payload, self.principal)
        self.assertEqual(raised.exception.status_code, 403)

    def test_story_patch_cannot_smuggle_approval_flags(self) -> None:
        payload = ProjectPatch(story={"raw_text": "Texto", "approved": True})
        with self.assertRaises(HTTPException) as raised:
            projects.patch_project("project-1", payload, self.principal)
        self.assertEqual(raised.exception.status_code, 403)

    def test_story_edit_invalidates_current_revision_reference(self) -> None:
        project = {
            "id": "project-1",
            "created_by": "owner-1",
            "story": {"raw_text": "Texto anterior"},
            "story_revisions": {
                "pt-PT": {"revision_id": "revision-1", "content_sha256": "a" * 64}
            },
        }
        payload = ProjectPatch(story={"raw_text": "Texto alterado"})
        with patch.object(
            projects, "update_json_item", side_effect=lambda _path, _id, updater: updater(project)
        ):
            updated = projects.patch_project("project-1", payload, self.principal)["project"]
        self.assertEqual(updated["story"]["raw_text"], "Texto alterado")
        self.assertEqual(updated["story_revisions"], {})


if __name__ == "__main__":
    unittest.main()
