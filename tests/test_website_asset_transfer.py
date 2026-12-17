from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_core.services import website_publisher_service as publisher


class FakeResponse:
    status = 201
    def __init__(self, body=b'{"ok":true}'):
        self.body = body
    def __enter__(self):
        return self
    def __exit__(self, *_args):
        return False
    def read(self):
        return self.body


class WebsiteAssetTransferTests(unittest.TestCase):
    def test_manifest_contains_cover_and_paid_epub_without_local_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            cover = Path(directory) / "cover.png"
            epub = Path(directory) / "book.epub"
            cover.write_bytes(b"cover-bytes")
            epub.write_bytes(b"epub-bytes")
            def validated(path, kind):
                data = Path(path).read_bytes()
                return {"ok": True, "path": str(path), "sha256": hashlib.sha256(data).hexdigest(),
                        "size_bytes": len(data), "kind": kind}
            package = {
                "website_payload": {"language": "pt-PT"},
                "checks": {"output_presence": {"artifact_validation": {
                    "covers": {"ok": True, "path": str(cover)},
                    "epub": {"pt-PT": {"ok": True, "path": str(epub)}},
                }}},
            }
            with patch("studio_core.services.publication_package_service._validate_artifact", side_effect=validated):
                transfer = publisher._collect_transfer_assets("project-1", package, "variant-pt")
            manifest = [item["manifest"] for item in transfer]
            self.assertEqual({item["role"] for item in manifest}, {"PUBLIC_COVER", "PAID_EBOOK"})
            self.assertTrue(all(item["asset_id"] and item["sha256"] and item["size"] for item in manifest))
            self.assertNotIn(str(directory), json.dumps(manifest))
            self.assertEqual({Path(item["source_path"]).name for item in transfer}, {"cover.png", "book.epub"})

    def test_upload_sends_exact_bytes_and_integrity_headers_without_local_path(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "paid.epub"
            content = b"epub bytes"
            source.write_bytes(content)
            digest = hashlib.sha256(content).hexdigest()
            transfer = [{"source_path": str(source), "manifest": {
                "asset_id": "a" * 64, "role": "PAID_EBOOK", "sha256": digest,
                "content_type": "application/epub+zip", "size": len(content),
            }}]
            captured = []
            def fake_urlopen(req, timeout):
                captured.append(req)
                self.assertEqual(timeout, 120)
                return FakeResponse()
            with patch.object(publisher.request, "urlopen", side_effect=fake_urlopen):
                publisher._upload_transfer_assets("https://website.example/api/studio/publish", "secret", transfer)
            self.assertEqual(len(captured), 1)
            req = captured[0]
            self.assertEqual(req.full_url, f"https://website.example/api/studio/assets/{'a' * 64}")
            self.assertEqual(req.data, content)
            self.assertEqual(req.get_header("X-asset-sha256"), digest)
            self.assertEqual(req.get_header("X-asset-size"), str(len(content)))
            self.assertEqual(req.get_header("X-studio-api-key"), "secret")

    def test_changed_source_is_rejected_before_upload(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "paid.epub"
            source.write_bytes(b"original")
            transfer = [{"source_path": str(source), "manifest": {
                "asset_id": "b" * 64, "role": "PAID_EBOOK", "sha256": hashlib.sha256(b"original").hexdigest(),
                "content_type": "application/epub+zip", "size": 8,
            }}]
            source.write_bytes(b"tampered")
            with patch.object(publisher.request, "urlopen") as upload:
                with self.assertRaisesRegex(ValueError, "changed_before_transfer"):
                    publisher._upload_transfer_assets("https://website.example/api/studio/publish", "secret", transfer)
            upload.assert_not_called()


    def test_asset_ids_are_variant_scoped_for_shared_cover_and_epub(self):
        with tempfile.TemporaryDirectory() as directory:
            cover = Path(directory) / "cover.png"
            epub = Path(directory) / "book.epub"
            cover.write_bytes(b"cover-bytes")
            epub.write_bytes(b"epub-bytes")
            def validated(path, kind):
                data = Path(path).read_bytes()
                return {"ok": True, "path": str(path), "sha256": hashlib.sha256(data).hexdigest(),
                        "size_bytes": len(data), "kind": kind}
            package = {
                "website_payload": {"language": "pt-PT"},
                "checks": {"output_presence": {"artifact_validation": {
                    "covers": {"ok": True, "path": str(cover)},
                    "epub": {"pt-PT": {"ok": True, "path": str(epub)}},
                }}},
            }
            with patch("studio_core.services.publication_package_service._validate_artifact", side_effect=validated):
                first = publisher._collect_transfer_assets("project-1", package, "variant-pt")
                second = publisher._collect_transfer_assets("project-1", package, "variant-en")
            first_by_role = {item["manifest"]["role"]: item["manifest"] for item in first}
            second_by_role = {item["manifest"]["role"]: item["manifest"] for item in second}
            self.assertEqual(set(first_by_role), {"PUBLIC_COVER", "PAID_EBOOK"})
            self.assertEqual(set(second_by_role), {"PUBLIC_COVER", "PAID_EBOOK"})
            for role in first_by_role:
                self.assertEqual(first_by_role[role]["sha256"], second_by_role[role]["sha256"])
                self.assertNotEqual(first_by_role[role]["asset_id"], second_by_role[role]["asset_id"])

    def test_remote_http_upload_endpoint_is_rejected_before_upload(self):
        with patch.object(publisher.request, "urlopen") as upload:
            with self.assertRaisesRegex(ValueError, "website_publish_https_required"):
                publisher._upload_transfer_assets("http://website.example/api/studio/publish", "secret", [])
        upload.assert_not_called()

    def test_loopback_http_upload_endpoint_is_allowed(self):
        with patch.object(publisher.request, "urlopen") as upload:
            publisher._upload_transfer_assets("http://127.0.0.1:3000/api/studio/publish", "secret", [])
        upload.assert_not_called()


if __name__ == "__main__":
    unittest.main()
