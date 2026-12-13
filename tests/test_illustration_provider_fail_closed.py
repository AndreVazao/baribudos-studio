from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from studio_core.services import illustration_provider_service as provider
from studio_core.services import editorial_media_pipeline_service as media_pipeline


class IllustrationProviderFailClosedTests(unittest.TestCase):
    def test_local_basic_is_never_reported_as_real_illustration(self) -> None:
        result = provider.generate_illustration("A floresta", provider="local_basic")

        self.assertFalse(result["ok"])
        self.assertFalse(result["fallback_used"])
        self.assertIn("local_basic_is_placeholder", result["error"])
        self.assertNotIn("file_path", result)

    def test_openai_name_does_not_route_to_placeholder(self) -> None:
        result = provider.generate_illustration("Uma aventura", provider="openai")

        self.assertFalse(result["ok"])
        self.assertIn("openai_image_provider_not_implemented", result["error"])
        self.assertNotIn("file_path", result)

    def test_provider_failure_does_not_create_placeholder_fallback(self) -> None:
        with patch.object(provider, "generate_stable_diffusion", side_effect=RuntimeError("ComfyUI offline")), patch.object(
            provider, "generate_local_basic"
        ) as placeholder:
            result = provider.generate_illustration("Uma aventura", provider="stable_diffusion")

        self.assertFalse(result["ok"])
        self.assertFalse(result["fallback_used"])
        self.assertIn("ComfyUI offline", result["error"])
        placeholder.assert_not_called()

    def test_provider_output_must_be_a_decodable_nonempty_image(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            invalid = Path(temp) / "not-an-image.png"
            invalid.write_text("not an image", encoding="utf-8")
            with patch.object(provider, "generate_stable_diffusion", return_value=str(invalid)):
                result = provider.generate_illustration("Uma aventura", provider="stable_diffusion")

        self.assertFalse(result["ok"])
        self.assertIn("cannot identify image file", result["error"].lower())
        self.assertNotIn("file_path", result)

    def test_real_provider_image_is_returned_without_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            image_path = Path(temp) / "real.png"
            Image.new("RGB", (32, 32), (20, 40, 60)).save(image_path)
            with patch.object(provider, "generate_stable_diffusion", return_value=str(image_path)):
                result = provider.generate_illustration("Uma aventura", provider="stable_diffusion")

        self.assertTrue(result["ok"])
        self.assertFalse(result["fallback_used"])
        self.assertEqual(Path(result["file_path"]), image_path)


class EditorialIllustrationPipelineFailClosedTests(unittest.TestCase):
    def test_failed_provider_does_not_persist_placeholder_path(self) -> None:
        project = {
            "id": "project-illustration-1",
            "illustration_pipeline": {
                "frames": [{"page_number": 1, "prompt": "Uma floresta", "image_path": ""}]
            },
        }
        with patch.object(media_pipeline, "_get_project", return_value=project), patch.object(
            media_pipeline, "generate_illustration",
            return_value={"ok": False, "error": "ComfyUI offline", "provider": "stable_diffusion"},
        ), patch.object(media_pipeline, "update_json_item") as persist:
            with self.assertRaisesRegex(RuntimeError, "illustration_generation_failed:ComfyUI offline"):
                media_pipeline.generate_editorial_illustrations("project-illustration-1", "stable_diffusion")

        persist.assert_not_called()

    def test_generated_frame_is_marked_pending_editorial_review(self) -> None:
        project = {
            "id": "project-illustration-2",
            "illustration_pipeline": {
                "frames": [{"page_number": 1, "prompt": "Uma floresta", "image_path": ""}]
            },
        }
        with tempfile.TemporaryDirectory() as temp:
            image_path = Path(temp) / "frame.png"
            Image.new("RGB", (32, 32), (20, 40, 60)).save(image_path)
            with patch.object(media_pipeline, "_get_project", return_value=project), patch.object(
                media_pipeline, "generate_illustration",
                return_value={"ok": True, "file_path": str(image_path), "provider": "stable_diffusion"},
            ), patch.object(
                media_pipeline, "update_json_item",
                side_effect=lambda _path, _project_id, updater: updater(project),
            ):
                result = media_pipeline.generate_editorial_illustrations("project-illustration-2", "stable_diffusion")

        frame = result["pipeline"]["frames"][0]
        self.assertEqual(frame["image_path"], str(image_path))
        self.assertEqual(frame["generation_status"], "generated_needs_review")
        self.assertEqual(frame["approval_state"], "pending")


if __name__ == "__main__":
    unittest.main()
