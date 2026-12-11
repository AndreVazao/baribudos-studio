from __future__ import annotations

import unittest
from unittest.mock import patch

from starlette.requests import Request

from studio_core.services.auth_principal import AuthenticatedPrincipal
from studio_core.api.routes import assets


class StorySourceAssetDownloadTests(unittest.TestCase):
    def _request(self) -> Request:
        return Request({
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/assets/asset-1/file",
            "raw_path": b"/api/assets/asset-1/file",
            "query_string": b"",
            "headers": [],
            "client": ("test", 1234),
            "server": ("test", 80),
        })

    def test_creator_can_download_private_original_text_and_document_assets(self) -> None:
        principal = AuthenticatedPrincipal(user_id="creator-1", name="Creator", role="creator")
        for extension, mime in ((".txt", "text/plain"), (".md", "text/markdown"), (".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")):
            asset = {
                "asset_id": "asset-1",
                "project_id": "project-1",
                "ip_slug": "baribudos",
                "storage_path": f"story-intake/originals/{extension[1:]}/random{extension}",
                "original_filename": f"historia{extension}",
                "status": "draft",
            }
            with patch.object(assets, "get_asset_by_id", return_value=asset), patch.object(
                assets, "_assert_asset_access"
            ), patch.object(assets, "secure_storage_file_response", return_value="stream") as stream:
                result = assets.get_registered_asset_file("asset-1", self._request(), principal)
            self.assertEqual(result, "stream")
            kwargs = stream.call_args.kwargs
            self.assertEqual(kwargs["media_type"], mime)
            self.assertIn(f'filename="historia{extension}"', kwargs["headers"]["Content-Disposition"])

    def test_private_asset_download_still_rejects_unapproved_extensions(self) -> None:
        principal = AuthenticatedPrincipal(user_id="creator-1", name="Creator", role="creator")
        asset = {
            "asset_id": "asset-1",
            "project_id": "project-1",
            "ip_slug": "baribudos",
            "storage_path": "story-intake/originals/random.html",
            "original_filename": "malware.html",
            "status": "draft",
        }
        with patch.object(assets, "get_asset_by_id", return_value=asset), patch.object(
            assets, "_assert_asset_access"
        ):
            with self.assertRaises(Exception):
                assets.get_registered_asset_file("asset-1", self._request(), principal)


if __name__ == "__main__":
    unittest.main()
