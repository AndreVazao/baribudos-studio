from __future__ import annotations

import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from PIL import Image

from studio_core.services import book_media_service, ebook_service, illustration_asset_service, illustration_pipeline_service, illustration_generation_service


class ApprovedBookMediaPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="baribudos-approved-book-media-")
        self.root = Path(self.temp.name).resolve()
        self.storage_patch = patch.object(book_media_service.APP_CONFIG, "storage_root", str(self.root))
        self.storage_patch.start()
        self.output_patch = patch.object(
            ebook_service,
            "resolve_storage_path",
            side_effect=lambda *parts: self.root.joinpath(*parts),
        )
        self.output_patch.start()
        self.runtime_patch = patch.object(
            ebook_service,
            "load_ip_runtime",
            return_value={"metadata": {"author_default": "Baribudos", "series_name": "Baribudos"}},
        )
        self.runtime_patch.start()
        self.cover = self.root / "cover.png"
        Image.new("RGB", (160, 240), "white").save(self.cover)
        self.page_images = []
        for index in range(1, 3):
            path = self.root / f"page-{index}.png"
            Image.new("RGB", (120, 160), "white").save(path)
            self.page_images.append(path)

    def tearDown(self) -> None:
        self.runtime_patch.stop()
        self.output_patch.stop()
        self.storage_patch.stop()
        self.temp.cleanup()

    @staticmethod
    def _sha(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _project(self) -> tuple[dict, dict]:
        pages = [
            {"pageNumber": 1, "title": "Página 1", "text": "Texto um."},
            {"pageNumber": 2, "title": "Página 2", "text": "Texto dois."},
        ]
        frames = []
        for number, path in enumerate(self.page_images, start=1):
            frames.append({
                "id": f"frame-{number}",
                "page_number": number,
                "frame_type": "book_page",
                "status": "approved",
                "approval_state": "approved",
                "approved": True,
                "approved_image_sha256": self._sha(path),
                "approved_by": "editor-test",
                "approved_role": "editor",
                "image_path": str(path),
            })
        story = {"language": "pt-PT", "pages": pages}
        project = {
            "id": "project-media-test",
            "language": "pt-PT",
            "story": story,
            "illustration_pipeline": {"language": "pt-PT", "frames": frames},
            "cover_image": str(self.cover),
            "outputs": {
                "covers": {
                    "file_path": str(self.cover),
                    "editorial_approval": {
                        "status": "approved", "sha256": self._sha(self.cover),
                        "approved_by": "editor-test", "approved_role": "editor",
                    },
                }
            },
        }
        return project, story

    def test_complete_epub_contains_approved_cover_and_one_image_per_page(self) -> None:
        project, story = self._project()
        cover = book_media_service.approved_cover(project)
        illustrated, readiness = book_media_service.approved_page_illustrations(project, story, "pt-PT")
        self.assertTrue(cover["ok"], cover)
        self.assertTrue(readiness["ok"], readiness)
        output = ebook_service.build_epub(
            illustrated,
            project_id=project["id"],
            project_title="História de teste",
            language="pt-PT",
            author="Baribudos",
            cover_path=cover["path"],
            require_approved_media=True,
        )
        epub_path = Path(output["file_path"])
        self.assertTrue(epub_path.is_file())
        with zipfile.ZipFile(epub_path) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("mimetype"), b"application/epub+zip")
            container = ET.fromstring(archive.read("META-INF/container.xml"))
            opf_path = next(node.attrib["full-path"] for node in container.iter() if node.tag.endswith("rootfile"))
            opf = ET.fromstring(archive.read(opf_path))
            items = [node for node in opf.iter() if node.tag.endswith("item")]
            covers = [node for node in items if "cover-image" in node.attrib.get("properties", "").split()]
            page_images = [node for node in items if node.attrib.get("id", "").startswith("pageimg")]
            self.assertEqual(len(covers), 1)
            self.assertEqual(len(page_images), 2)
            for item in covers + page_images:
                image_path = "OEBPS/" + item.attrib["href"]
                with Image.open(__import__("io").BytesIO(archive.read(image_path))) as image:
                    image.verify()
            for index in range(1, 3):
                page_path = f"OEBPS/text/page_{index:03d}.xhtml"
                page = ET.fromstring(archive.read(page_path))
                image_nodes = [node for node in page.iter() if node.tag.endswith("img")]
                self.assertEqual(len(image_nodes), 1)
                self.assertEqual(image_nodes[0].attrib["src"], f"../images/page_{index:03d}.png")

    def test_corrupt_image_is_rejected_before_export(self) -> None:
        project, story = self._project()
        self.page_images[0].write_bytes(b"not an image")
        _illustrated, readiness = book_media_service.approved_page_illustrations(project, story, "pt-PT")
        self.assertFalse(readiness["ok"])
        self.assertTrue(any(item["reason"] in {"image_decode_failed", "image_dimensions_or_format_invalid"} for item in readiness["rejected"]))

    def test_pending_or_unapproved_frame_blocks_readiness(self) -> None:
        project, story = self._project()
        frame = project["illustration_pipeline"]["frames"][0]
        frame.update({"status": "uploaded_needs_review", "approval_state": "pending", "approved": False})
        _illustrated, readiness = book_media_service.approved_page_illustrations(project, story, "pt-PT")
        self.assertFalse(readiness["ok"])
        self.assertTrue(any(item["page_number"] == 1 for item in readiness["missing"]))

    def test_missing_page_illustration_blocks_readiness(self) -> None:
        project, story = self._project()
        project["illustration_pipeline"]["frames"].pop()
        _illustrated, readiness = book_media_service.approved_page_illustrations(project, story, "pt-PT")
        self.assertFalse(readiness["ok"])
        self.assertEqual(readiness["missing"][0]["page_number"], 2)

    def test_cover_requires_current_explicit_editorial_approval(self) -> None:
        project, _story = self._project()
        project["outputs"]["covers"]["editorial_approval"]["sha256"] = "stale"
        result = book_media_service.approved_cover(project)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "cover_approval_stale")

    def test_cover_without_approval_is_rejected(self) -> None:
        project, _story = self._project()
        project["outputs"]["covers"].pop("editorial_approval")
        result = book_media_service.approved_cover(project)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "cover_not_editorially_approved")



    def test_manual_upload_is_not_implicitly_editorially_approved(self) -> None:
        source = self.root / "manual-upload.png"
        Image.new("RGB", (80, 80), "white").save(source)
        frame = {"id": "manual-frame", "page_number": 1, "frame_type": "book_page", "approved": False}
        with patch.object(illustration_asset_service, "get_project_illustration_pipeline", return_value={"frames": [frame]}), \
             patch.object(illustration_asset_service, "_frame_output_dir", return_value=self.root / "uploads"), \
             patch.object(illustration_asset_service, "update_json_item", side_effect=lambda _path, _id, updater: updater({
                 "id": "manual-project", "illustration_pipeline": {"frames": [frame]}, "visuals": {}
             })):
            result = illustration_asset_service.attach_uploaded_frame_image(
                project_id="manual-project",
                frame_id="manual-frame",
                source_path=str(source),
                original_filename="manual-upload.png",
            )
        saved = result["project"]["illustration_pipeline"]["frames"][0]
        self.assertEqual(saved["status"], "uploaded_needs_review")
        self.assertEqual(saved["approval_state"], "pending")
        self.assertFalse(saved["approved"])


    def test_explicit_frame_approval_records_verified_image_hash(self) -> None:
        frame_path = self.root / "approval-frame.png"
        Image.new("RGB", (64, 64), "white").save(frame_path)
        frame = {"id": "approval-frame", "page_number": 1, "frame_type": "book_page", "image_path": str(frame_path)}
        project = {"id": "approval-project", "illustration_pipeline": {"frames": [frame]}}
        with patch.object(illustration_pipeline_service, "_get_project", return_value=project), \
             patch.object(illustration_pipeline_service, "update_json_item", side_effect=lambda _path, _id, updater: updater(project)):
            result = illustration_pipeline_service.update_illustration_frame_status(
                "approval-project", "approval-frame", approved=True, approved_by="editor-test", approved_role="editor"
            )
        saved = result["illustration_pipeline"]["frames"][0]
        self.assertEqual(saved["status"], "approved")
        self.assertTrue(saved["approved"])
        self.assertEqual(saved["approved_image_sha256"], self._sha(frame_path))

    def test_corrupt_image_cannot_be_editorially_approved(self) -> None:
        frame_path = self.root / "corrupt-frame.png"
        frame_path.write_bytes(b"corrupt")
        frame = {"id": "corrupt-frame", "page_number": 1, "frame_type": "book_page", "image_path": str(frame_path)}
        project = {"id": "corrupt-project", "illustration_pipeline": {"frames": [frame]}}
        with patch.object(illustration_pipeline_service, "_get_project", return_value=project):
            with self.assertRaisesRegex(ValueError, "image_decode_failed"):
                illustration_pipeline_service.update_illustration_frame_status(
                    "corrupt-project", "corrupt-frame", approved=True,
                    approved_by="editor-test", approved_role="editor",
                )


    def test_cover_path_change_invalidates_prior_approval(self) -> None:
        project, _story = self._project()
        project["cover_image"] = str(self.root / "different-cover.png")
        result = book_media_service.approved_cover(project)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "cover_asset_reference_mismatch")


    def test_generated_import_approval_is_bound_to_editor_identity(self) -> None:
        project = {"id": "generated-project"}
        with patch.object(illustration_generation_service, "attach_uploaded_frame_image", return_value={"ok": True}), \
             patch.object(illustration_pipeline_service, "update_illustration_frame_status") as approve_frame, \
             patch.object(illustration_generation_service, "_get_project", return_value=project), \
             patch.object(illustration_generation_service, "read_json", return_value=[{"project_id": "generated-project", "frame_id": "frame-1"}]), \
             patch("studio_core.core.storage.write_json"), \
             patch.object(illustration_generation_service, "update_json_item", side_effect=lambda _path, _id, updater: updater(project)):
            result = illustration_generation_service.import_generated_frame_image(
                project_id="generated-project",
                frame_id="frame-1",
                source_path=str(self.page_images[0]),
                original_filename="generated.png",
                approve=True,
                approved_by="editor-test",
                approved_role="editor",
            )
        approve_frame.assert_called_once_with(
            "generated-project", "frame-1", approved=True,
            approved_by="editor-test", approved_role="editor",
        )
        self.assertTrue(result["ok"])

if __name__ == "__main__":
    unittest.main()
