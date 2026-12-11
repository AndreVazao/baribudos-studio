from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from studio_core.services.story_approval_ledger_service import (
    StoryApprovalLedgerError,
    append_story_approval,
    is_story_revision_approved,
    verify_story_approval_ledger,
)
from studio_core.services.story_revision_ledger_service import append_story_revision


class StoryApprovalLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.story = {
            "title": "A semente paciente",
            "language": "pt-PT",
            "raw_text": "Roko encontrou uma semente e esperou.",
            "pages": [{"pageNumber": 1, "title": "A semente", "text": "Roko encontrou uma semente."}],
            "characters": ["Roko", "Luma"],
            "generation_status": "generated_needs_review",
        }
        self.revision = append_story_revision(
            self.root,
            story=self.story,
            project_id="project-1",
            saga_id="baribudos",
            story_id="project-1:pt-PT",
            language="pt-PT",
            prompt_version="story-contract-v1",
            provider="test-provider",
            model="test-model",
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _approve(self, decision: str = "approve", note: str = "") -> dict:
        return append_story_approval(
            self.root,
            revision_id=self.revision["revision_id"],
            project_id="project-1",
            saga_id="baribudos",
            language="pt-PT",
            content_sha256=self.revision["content_sha256"],
            decision=decision,
            actor_id="owner-1",
            actor_role="owner",
            note=note,
        )

    def test_revision_requires_authenticated_decision_and_exact_content(self) -> None:
        self.assertFalse(is_story_revision_approved(
            self.root,
            revision_id=self.revision["revision_id"],
            project_id="project-1",
            saga_id="baribudos",
            language="pt-PT",
            content_sha256=self.revision["content_sha256"],
            current_story=self.story,
        ))
        event = self._approve()
        self.assertEqual(event["decision"], "approve")
        self.assertTrue(is_story_revision_approved(
            self.root,
            revision_id=self.revision["revision_id"],
            project_id="project-1",
            saga_id="baribudos",
            language="pt-PT",
            content_sha256=self.revision["content_sha256"],
            current_story=self.story,
        ))

    def test_mutated_story_does_not_inherit_approval(self) -> None:
        self._approve()
        changed = {**self.story, "raw_text": "Texto alterado depois da aprovação."}
        self.assertFalse(is_story_revision_approved(
            self.root,
            revision_id=self.revision["revision_id"],
            project_id="project-1",
            saga_id="baribudos",
            language="pt-PT",
            content_sha256=self.revision["content_sha256"],
            current_story=changed,
        ))

    def test_rejection_and_revocation_close_gate(self) -> None:
        self._approve()
        self._approve("revoke", "A revisão precisa de nova análise.")
        self.assertFalse(is_story_revision_approved(
            self.root,
            revision_id=self.revision["revision_id"],
            project_id="project-1",
            saga_id="baribudos",
            language="pt-PT",
            content_sha256=self.revision["content_sha256"],
        ))

    def test_scope_mismatch_is_rejected(self) -> None:
        with self.assertRaisesRegex(StoryApprovalLedgerError, "scope_mismatch"):
            append_story_approval(
                self.root,
                revision_id=self.revision["revision_id"],
                project_id="another-project",
                saga_id="baribudos",
                language="pt-PT",
                content_sha256=self.revision["content_sha256"],
                decision="approve",
                actor_id="owner-1",
                actor_role="owner",
            )

    def test_duplicate_identical_decision_is_idempotent(self) -> None:
        first = self._approve()
        second = self._approve()
        self.assertEqual(first["decision_id"], second["decision_id"])
        self.assertEqual(verify_story_approval_ledger(self.root)["record_count"], 1)

    def test_revocation_requires_a_note(self) -> None:
        with self.assertRaisesRegex(StoryApprovalLedgerError, "revocation_note_required"):
            self._approve("revoke")

    def test_approval_ledger_detects_tampering(self) -> None:
        self._approve()
        path = self.root / "story-approvals.jsonl"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["decision"] = "reject"
        path.write_text(json.dumps(record) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(Exception, "record_hash_mismatch"):
            verify_story_approval_ledger(self.root)


if __name__ == "__main__":
    unittest.main()
