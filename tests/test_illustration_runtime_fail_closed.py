from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from studio_core.core.config import APP_CONFIG

from studio_core.services import illustration_generation_runtime_service as runtime
from studio_core.services import illustration_asset_service as assets
from studio_core.services import local_ai_installer_service as installer


class IllustrationRuntimeFailClosedTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = {"id": "p1", "saga_slug": "baribudos", "illustration_pipeline": {
            "frames": [
                {"id": "f1", "frame_type": "book_page", "approved": False},
                {"id": "f2", "frame_type": "book_page", "approved": False},
            ]
        }}
        self.jobs = [
            {"id": "j1", "project_id": "p1", "frame_id": "f1", "prompt": "forest", "state": "queued"},
            {"id": "j2", "project_id": "p1", "frame_id": "f2", "prompt": "river", "state": "queued"},
        ]

    def _runtime_patches(self, jobs=None):
        return (
            patch.object(runtime, "_get_project", return_value=self.project),
            patch.object(runtime, "list_illustration_jobs", return_value=jobs or self.jobs),
            patch.object(runtime, "load_saga_runtime", return_value={}),
            patch.object(runtime, "ensure_provider_running"),
        )

    def test_provider_failure_marks_job_failed_without_attaching_or_approving(self) -> None:
        patches = self._runtime_patches()
        with patches[0], patches[1], patches[2], patches[3], \
             patch.object(runtime, "generate_illustration", return_value={
                 "ok": False, "error": "comfyui_offline", "provider": "automatic1111"
             }), patch.object(runtime, "attach_generated_frame_images") as attach, \
             patch.object(runtime, "write_json") as write_jobs, \
             patch.object(runtime, "update_json_item", side_effect=lambda _path, _id, updater: updater(self.project)):
            result = runtime.run_local_illustration_generation("p1", {"auto_start": False})

        self.assertFalse(result["ok"])
        self.assertEqual(result["generated_count"], 0)
        self.assertEqual(result["failed_count"], 2)
        attach.assert_not_called()
        persisted = write_jobs.call_args.args[1]
        self.assertTrue(all(job["state"] == "failed" for job in persisted))
        self.assertTrue(all(not job.get("approved", False) for job in persisted))
        self.assertEqual(result["project"]["illustration_generation"]["state"], "failed")

    def test_success_flag_with_missing_file_is_rejected_before_attach(self) -> None:
        patches = self._runtime_patches(jobs=self.jobs[:1])
        with patches[0], patches[1], patches[2], patches[3], \
             patch.object(runtime, "generate_illustration", return_value={
                 "ok": True, "file_path": "/tmp/does-not-exist-baribudos.png", "provider": "automatic1111"
             }), patch.object(runtime, "attach_generated_frame_images") as attach, \
             patch.object(runtime, "write_json") as write_jobs, \
             patch.object(runtime, "update_json_item", side_effect=lambda _path, _id, updater: updater(self.project)):
            result = runtime.run_local_illustration_generation("p1", {"auto_start": False})

        self.assertFalse(result["ok"])
        self.assertEqual(result["generated_count"], 0)
        attach.assert_not_called()
        self.assertEqual(write_jobs.call_args.args[1][0]["state"], "failed")

    def test_partial_batch_failure_attaches_nothing_and_marks_whole_batch_failed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            first_image = Path(temp) / "generated-one.png"
            first_image.write_bytes(b"valid-nonempty-test-image")
            results = [
                {"ok": True, "file_path": str(first_image), "provider": "automatic1111"},
                {"ok": False, "error": "second_image_failed", "provider": "automatic1111"},
            ]
            patches = self._runtime_patches()
            with patches[0], patches[1], patches[2], patches[3], \
                 patch.object(runtime, "generate_illustration", side_effect=results), \
                 patch.object(runtime, "attach_generated_frame_images") as attach, \
                 patch.object(runtime, "write_json") as write_jobs, \
                 patch.object(runtime, "update_json_item", side_effect=lambda _path, _id, updater: updater(self.project)):
                result = runtime.run_local_illustration_generation("p1", {"auto_start": False})

        self.assertFalse(result["ok"])
        self.assertEqual(result["generated_count"], 0)
        self.assertEqual(result["failed_count"], 2)
        attach.assert_not_called()
        persisted = write_jobs.call_args.args[1]
        self.assertEqual([job["state"] for job in persisted], ["failed", "failed"])
        self.assertIn("batch_aborted_due_to_job_failure:j2", persisted[0]["error"])

    def test_real_generated_image_job_remains_generated_not_approved(self) -> None:
        patches = self._runtime_patches(jobs=self.jobs[:1])
        with tempfile.TemporaryDirectory() as temp:
            image_path = Path(temp) / "generated.png"
            image_path.write_bytes(b"test-image")
            with patches[0], patches[1], patches[2], patches[3], \
                 patch.object(runtime, "generate_illustration", return_value={
                     "ok": True, "file_path": str(image_path), "provider": "automatic1111"
                 }), patch.object(runtime, "attach_generated_frame_images") as attach, \
                 patch.object(runtime, "write_json") as write_jobs, \
                 patch.object(runtime, "update_json_item", side_effect=lambda _path, _id, updater: updater(self.project)):
                result = runtime.run_local_illustration_generation("p1", {"auto_start": False})

        self.assertTrue(result["ok"])
        self.assertEqual(result["generated_count"], 1)
        self.assertEqual(write_jobs.call_args.args[1][0]["state"], "generated")
        self.assertFalse(write_jobs.call_args.args[1][0].get("approved", False))
        attach.assert_called_once()
        self.assertEqual(result["project"]["illustration_generation"]["state"], "generated")

    def test_generated_asset_is_pending_and_not_manual_or_approved(self) -> None:
        project = {"id": "p1", "illustration_pipeline": {"frames": [
            {"id": "f1", "frame_type": "book_page", "approved": False}
        ]}}
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.png"
            source.write_bytes(b"image-bytes")
            def update(_path, _project_id, updater):
                return updater(project)
            with patch.object(assets, "get_project_illustration_pipeline", return_value=project["illustration_pipeline"]), \
                 patch.object(assets, "_frame_output_dir", return_value=Path(temp) / "out"), \
                 patch.object(assets, "update_json_item", side_effect=update):
                result = assets.attach_generated_frame_images(project_id="p1", images=[{
                    "frame_id": "f1", "source_path": str(source), "original_filename": "generated.png"
                }])
        frame = result["project"]["illustration_pipeline"]["frames"][0]
        self.assertEqual(frame["generation_status"], "generated_needs_review")
        self.assertEqual(frame["approval_state"], "pending")
        self.assertFalse(frame["approved"])
        self.assertFalse(frame["uploaded_manually"])

    def test_manual_upload_keeps_explicit_manual_approval_semantics(self) -> None:
        project = {"id": "p1", "illustration_pipeline": {"frames": [
            {"id": "f1", "frame_type": "book_page", "approved": False}
        ]}}
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "manual.png"
            Image.new("RGB", (32, 32), "white").save(source)
            def update(_path, _project_id, updater):
                return updater(project)
            with patch.object(APP_CONFIG, "storage_root", Path(temp)), \
                 patch.object(assets, "get_project_illustration_pipeline", return_value=project["illustration_pipeline"]), \
                 patch.object(assets, "_frame_output_dir", return_value=Path(temp) / "manual-out"), \
                 patch.object(assets, "update_json_item", side_effect=update):
                result = assets.attach_uploaded_frame_image(
                    project_id="p1", frame_id="f1", source_path=str(source), original_filename="manual.png"
                )
        frame = result["project"]["illustration_pipeline"]["frames"][0]
        self.assertFalse(frame["approved"])
        self.assertEqual(frame["status"], "uploaded_needs_review")
        self.assertEqual(frame["approval_state"], "pending")
        self.assertTrue(frame["uploaded_manually"])


class InstallerNoPlaceholderFallbackTests(unittest.TestCase):
    def test_installer_does_not_advertise_placeholder_fallback(self) -> None:
        status = installer._initial_status({
            "comfyui_root": "/tmp/comfy", "automatic1111_root": "/tmp/a1111"
        }, "linux")
        self.assertNotIn("fallback_provider", status)
        self.assertEqual(status["default_provider"], "automatic1111")

    def test_placeholder_cannot_be_selected_as_installer_default(self) -> None:
        with patch.object(installer, "read_json", return_value={"default_provider": "automatic1111"}), \
             patch.object(installer, "write_json") as write_status:
            with self.assertRaisesRegex(ValueError, "Provider inválido"):
                installer.set_local_ai_default_provider("local_basic")
        write_status.assert_not_called()


if __name__ == "__main__":
    unittest.main()
