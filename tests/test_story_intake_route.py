from __future__ import annotations

import asyncio
import io
import unittest
from unittest.mock import patch

from fastapi import HTTPException, UploadFile

from studio_core.services.auth_principal import AuthenticatedPrincipal
from studio_core.api.routes import story_source


class StoryIntakeRouteTests(unittest.TestCase):
    def test_import_route_passes_authenticated_provenance_to_service(self) -> None:
        principal = AuthenticatedPrincipal(user_id="owner-1", name="Owner", role="owner")
        upload = UploadFile(filename="obra.txt", file=io.BytesIO(b"Texto original."))
        expected = {"ok": True, "intake": {"original_sha256": "a" * 64}}
        with patch.object(story_source, "import_story_file", return_value=expected) as importer:
            result = asyncio.run(story_source.import_story_source(
                "project-1",
                upload,
                language="pt-PT",
                origin_type="baribudos_cross_conversation",
                source_platform="ChatGPT",
                rights_basis="",
                notes="",
                principal=principal,
            ))
        self.assertEqual(result, expected)
        self.assertEqual(importer.call_args.kwargs["actor_id"], "owner-1")
        self.assertEqual(importer.call_args.kwargs["origin_type"], "baribudos_cross_conversation")

    def test_import_route_rejects_viewer_before_reading_upload(self) -> None:
        principal = AuthenticatedPrincipal(user_id="viewer-1", name="Viewer", role="viewer")
        upload = UploadFile(filename="obra.txt", file=io.BytesIO(b"Texto original."))
        with self.assertRaises(HTTPException) as raised:
            asyncio.run(story_source.import_story_source(
                "project-1",
                upload,
                principal=principal,
            ))
        self.assertEqual(raised.exception.status_code, 403)

    def test_import_route_enforces_upload_size_while_streaming(self) -> None:
        principal = AuthenticatedPrincipal(user_id="owner-1", name="Owner", role="owner")
        upload = UploadFile(filename="obra.txt", file=io.BytesIO(b"1234"))
        with patch.object(story_source, "MAX_UPLOAD_BYTES", 3), patch.object(
            story_source, "import_story_file"
        ) as importer:
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(story_source.import_story_source(
                    "project-1",
                    upload,
                    principal=principal,
                ))
        self.assertEqual(raised.exception.status_code, 413)
        importer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
