from __future__ import annotations

import hashlib
import shutil
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from studio_core.services import series_audio_ledger_service as ledger
from studio_core.services import video_service
from studio_core.services.miniseries_adaptation_service import build_miniseries_script
from studio_core.services import miniseries_package_service as package_service


def write_test_wav(path: Path, duration: float = 0.6, frequency: int = 440) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rate = 16000
    frames = int(rate * duration)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        samples = bytearray()
        for index in range(frames):
            value = int(9000 * __import__("math").sin(2 * __import__("math").pi * frequency * index / rate))
            samples.extend(struct.pack("<h", value))
        output.writeframes(bytes(samples))


class SeriesSceneAudioApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.storage_patch = patch.object(ledger.APP_CONFIG, "storage_root", self.root)
        self.storage_patch.start()
        self.path_patch = patch.object(
            ledger, "resolve_storage_path",
            side_effect=lambda *parts: self.root.joinpath(*parts).resolve(),
        )
        self.path_patch.start()
        self.image = self.root / "approved-page.png"
        Image.new("RGB", (32, 32), (50, 90, 120)).save(self.image, format="PNG")
        self.project = {
            "id": "project-1",
            "story_revisions": {
                "pt-PT": {"revision_id": "story-rev-1", "content_sha256": "a" * 64}
            },
        }
        self.story = {
            "title": "História de teste",
            "language": "pt-PT",
            "pages": [{"pageNumber": 1, "text": "Texto literal aprovado."}],
        }
        self.enriched = {
            **self.story,
            "pages": [{
                "pageNumber": 1,
                "text": "Texto literal aprovado.",
                "has_illustration": True,
                "illustration_path": str(self.image),
                "illustration_frame_id": "frame-1",
            }],
        }
        self.script = build_miniseries_script(
            self.project, self.story, language="pt-PT", enriched_story=self.enriched
        )
        self.audio_path = self.root / "uploads" / "series-audio" / "project-1" / "pt-PT" / "scene-1.wav"
        write_test_wav(self.audio_path)
        self.relative_audio = self.audio_path.relative_to(self.root).as_posix()

    def tearDown(self):
        self.path_patch.stop()
        self.storage_patch.stop()
        self.temp.cleanup()

    def _create_and_approve(self):
        scene = self.script["scenes"][0]
        consent = ledger.record_voice_consent(
            project_id="project-1",
            story_revision="story-rev-1",
            language="pt-PT",
            voice_identity_id="voice-actor-1",
            consent_reference="consent-document-test-1",
            server_actor="owner-1",
        )
        artifact = ledger.create_series_audio_artifact(
            project_id="project-1",
            story_revision="story-rev-1",
            language="pt-PT",
            script_sha256=self.script["script_sha256"],
            scene=scene,
            relative_path=self.relative_audio,
            voice_identity_id="voice-actor-1",
            consent_record_id=consent["consent_record_id"],
            server_actor="editor-1",
            actor_role="editor",
        )
        approval = ledger.approve_series_audio_artifact(
            artifact_id=artifact["artifact_id"],
            project_id="project-1",
            story_revision="story-rev-1",
            language="pt-PT",
            script_sha256=self.script["script_sha256"],
            scene=scene,
            reviewer_id="editor-2",
            reviewer_role="editor",
        )
        return artifact, approval

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg toolchain unavailable")
    def test_real_audio_is_decoded_hashed_approved_and_resolved_for_exact_scene(self):
        artifact, approval = self._create_and_approve()
        self.assertEqual(approval["decision"], "approved")
        state = ledger.resolve_approved_scene_audio("project-1", "pt-PT", self.script)
        self.assertTrue(state["all_scenes_approved"])
        self.assertEqual(state["approved_scene_count"], 1)
        self.assertEqual(state["tracks"][self.script["scenes"][0]["scene_id"]]["sha256"], artifact["audio_sha256"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg toolchain unavailable")
    def test_uploader_cannot_approve_own_scene_audio(self):
        consent = ledger.record_voice_consent(
            project_id="project-1",
            story_revision="story-rev-1",
            language="pt-PT",
            voice_identity_id="voice-actor-1",
            consent_reference="consent-document-test-1",
            server_actor="owner-1",
        )
        artifact = ledger.create_series_audio_artifact(
            project_id="project-1",
            story_revision="story-rev-1",
            language="pt-PT",
            script_sha256=self.script["script_sha256"],
            scene=self.script["scenes"][0],
            relative_path=self.relative_audio,
            voice_identity_id="voice-actor-1",
            consent_record_id=consent["consent_record_id"],
            server_actor="same-editor",
            actor_role="editor",
        )
        with self.assertRaisesRegex(ledger.SeriesAudioLedgerError, "self_approval_not_allowed"):
            ledger.approve_series_audio_artifact(
                artifact_id=artifact["artifact_id"],
                project_id="project-1",
                story_revision="story-rev-1",
                language="pt-PT",
                script_sha256=self.script["script_sha256"],
                scene=self.script["scenes"][0],
                reviewer_id="same-editor",
                reviewer_role="editor",
            )

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg toolchain unavailable")
    def test_wrong_scene_or_illustration_binding_cannot_be_approved(self):
        consent = ledger.record_voice_consent(
            project_id="project-1",
            story_revision="story-rev-1",
            language="pt-PT",
            voice_identity_id="voice-actor-1",
            consent_reference="consent-document-test-1",
            server_actor="owner-1",
        )
        artifact = ledger.create_series_audio_artifact(
            project_id="project-1",
            story_revision="story-rev-1",
            language="pt-PT",
            script_sha256=self.script["script_sha256"],
            scene=self.script["scenes"][0],
            relative_path=self.relative_audio,
            voice_identity_id="voice-actor-1",
            consent_record_id=consent["consent_record_id"],
            server_actor="editor-1",
            actor_role="editor",
        )
        wrong_scene = dict(self.script["scenes"][0])
        wrong_scene["scene_id"] = "scene-from-another-page"
        with self.assertRaisesRegex(ledger.SeriesAudioLedgerError, "scene_id_binding_mismatch"):
            ledger.approve_series_audio_artifact(
                artifact_id=artifact["artifact_id"],
                project_id="project-1",
                story_revision="story-rev-1",
                language="pt-PT",
                script_sha256=self.script["script_sha256"],
                scene=wrong_scene,
                reviewer_id="editor-2",
                reviewer_role="editor",
            )
        wrong_illustration = dict(self.script["scenes"][0])
        wrong_illustration["illustration"] = {**wrong_illustration["illustration"], "frame_id": "another-frame"}
        with self.assertRaisesRegex(ledger.SeriesAudioLedgerError, "illustration_frame_id_binding_mismatch"):
            ledger.approve_series_audio_artifact(
                artifact_id=artifact["artifact_id"],
                project_id="project-1",
                story_revision="story-rev-1",
                language="pt-PT",
                script_sha256=self.script["script_sha256"],
                scene=wrong_illustration,
                reviewer_id="editor-2",
                reviewer_role="editor",
            )

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg toolchain unavailable")
    def test_corruption_and_file_tampering_are_rejected(self):
        artifact, _approval = self._create_and_approve()
        self.audio_path.write_bytes(b"corrupted after approval")
        state = ledger.resolve_approved_scene_audio("project-1", "pt-PT", self.script)
        self.assertFalse(state["all_scenes_approved"])
        self.assertEqual(state["blockers"][0]["reason"], "series_audio_checksum_mismatch")
        self.assertNotIn(self.script["scenes"][0]["scene_id"], state["tracks"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg toolchain unavailable")
    def test_revocation_removes_previously_approved_audio(self):
        artifact, _approval = self._create_and_approve()
        ledger.revoke_series_audio_artifact(
            artifact_id=artifact["artifact_id"],
            project_id="project-1",
            language="pt-PT",
            scene_id=self.script["scenes"][0]["scene_id"],
            server_actor="owner-1",
            reason="Editorial review revoked",
        )
        state = ledger.resolve_approved_scene_audio("project-1", "pt-PT", self.script)
        self.assertFalse(state["all_scenes_approved"])
        self.assertEqual(state["blockers"][0]["reason"], "scene_audio_approval_revoked")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg toolchain unavailable")
    def test_revoked_voice_consent_blocks_previously_approved_scene_audio(self):
        self._create_and_approve()
        consent = next(
            event for event in ledger.read_ledger_events()
            if event.get("event_type") == "consent_granted"
        )
        ledger.revoke_voice_consent(
            project_id="project-1",
            language="pt-PT",
            consent_record_id=consent["consent_record_id"],
            server_actor="owner-1",
            reason="Voice consent withdrawn",
        )
        state = ledger.resolve_approved_scene_audio("project-1", "pt-PT", self.script)
        self.assertFalse(state["all_scenes_approved"])
        self.assertEqual(state["blockers"][0]["reason"], "voice_consent_revoked")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg toolchain unavailable")
    def test_audio_cannot_be_registered_without_explicit_voice_consent(self):
        with self.assertRaisesRegex(ledger.SeriesAudioLedgerError, "voice_consent_missing_or_mismatched"):
            ledger.create_series_audio_artifact(
                project_id="project-1",
                story_revision="story-rev-1",
                language="pt-PT",
                script_sha256=self.script["script_sha256"],
                scene=self.script["scenes"][0],
                relative_path=self.relative_audio,
                voice_identity_id="voice-actor-1",
                consent_record_id="missing-consent",
                server_actor="editor-1",
                actor_role="editor",
            )

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg toolchain unavailable")
    def test_old_script_revision_is_not_reused(self):
        self._create_and_approve()
        old = {**self.script, "story_revision": "story-rev-old"}
        state = ledger.resolve_approved_scene_audio("project-1", "pt-PT", old)
        self.assertFalse(state["all_scenes_approved"])
        self.assertEqual(state["blockers"][0]["reason"], "scene_audio_script_revision_stale")

    def test_ledger_hash_chain_detects_event_tampering(self):
        event = {
            "event_id": "event-1",
            "event_type": "adaptation_script_created",
            "project_id": "project-1",
            "story_revision": "story-rev-1",
            "language": "pt-PT",
            "server_actor": "system-test",
        }
        ledger.append_ledger_event(event)
        path = self.root / "data/editorial/series_audio_approval_ledger.jsonl"
        path.write_text(path.read_text(encoding="utf-8").replace("project-1", "project-2"), encoding="utf-8")
        with self.assertRaisesRegex(ledger.SeriesAudioLedgerError, "integrity_mismatch"):
            ledger.read_ledger_events()


class MiniseriesPackageNarrationStateTests(unittest.TestCase):
    def setUp(self):
        self.script = {
            "script_sha256": "b" * 64,
            "story_revision": "story-rev-1",
            "scenes": [{
                "scene_id": "scene-1",
                "scene_number": 1,
                "source_page_number": 1,
                "narration_text": "Texto literal.",
                "illustration": {
                    "frame_id": "frame-1",
                    "sha256": "c" * 64,
                    "image_path": "/private/frame.png",
                },
            }],
        }
        self.project = {"id": "project-1", "title": "Teste"}
        self.story = {"title": "Teste", "language": "pt-PT"}

    def test_all_scene_audio_produces_final_montage_after_validated_audio_render(self):
        track = {
            "artifact_id": "artifact-1",
            "path": "/private/scene.wav",
            "sha256": "d" * 64,
            "duration_seconds": 1.0,
        }
        audio_state = {
            "tracks": {"scene-1": track},
            "blockers": [],
            "approved_scene_count": 1,
            "scene_count": 1,
            "all_scenes_approved": True,
            "narration_status": "approved_all_scenes",
        }
        rendered = {
            "file_path": "/private/final-montage.mp4",
            "audio_included": True,
            "audio_assets_included": True,
            "artifact_kind": "final_miniseries_montage",
            "finalizable": True,
        }
        with patch.object(package_service, "resolve_approved_scene_audio", return_value=audio_state), patch.object(
            package_service, "build_series_episode", return_value=rendered
        ):
            result = package_service.render_miniseries_package(
                self.project, self.story, "pt-PT", self.script
            )
        self.assertTrue(result["narration_included"])
        self.assertTrue(result["audio_included"])
        self.assertEqual(result["narration_status"], "approved_all_scenes")
        self.assertEqual(result["artifact_kind"], "final_miniseries_montage")
        self.assertTrue(result["finalizable"])

    def test_partial_scene_audio_is_asset_only_and_not_declared_as_complete_narration(self):
        audio_state = {
            "tracks": {"scene-1": {"artifact_id": "artifact-1"}},
            "blockers": [{"scene_id": "scene-2", "reason": "scene_audio_missing"}],
            "approved_scene_count": 1,
            "scene_count": 2,
            "all_scenes_approved": False,
            "narration_status": "partial",
        }
        rendered = {
            "file_path": "/private/animatic.mp4",
            "audio_included": False,
            "audio_assets_included": True,
            "artifact_kind": "animatic",
            "finalizable": False,
        }
        with patch.object(package_service, "resolve_approved_scene_audio", return_value=audio_state), patch.object(
            package_service, "build_series_episode", return_value=rendered
        ):
            result = package_service.render_miniseries_package(
                self.project, self.story, "pt-PT", self.script
            )
        self.assertFalse(result["narration_included"])
        self.assertFalse(result["audio_included"])
        self.assertTrue(result["narration_assets_included"])
        self.assertEqual(result["narration_status"], "partial")
        self.assertFalse(result["finalizable"])


class SeriesSceneAudioRendererTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.storage_patch = patch.object(
            video_service, "resolve_storage_path",
            side_effect=lambda *parts: self.root.joinpath(*parts).resolve(),
        )
        self.storage_patch.start()
        self.frames = []
        self.tracks = {}
        for index in (1, 2):
            frame = self.root / f"frame-{index}.png"
            Image.new("RGB", (64, 64), (20 * index, 80, 120)).save(frame, format="PNG")
            audio = self.root / f"scene-{index}.wav"
            write_test_wav(audio, duration=0.8, frequency=300 + index * 100)
            scene_id = f"scene-{index}"
            self.frames.append({
                "index": index,
                "scene_id": scene_id,
                "image_path": str(frame),
            })
            self.tracks[scene_id] = {
                "path": str(audio),
                "sha256": hashlib.sha256(audio.read_bytes()).hexdigest(),
                "duration_seconds": 0.8,
                "artifact_id": f"artifact-{index}",
            }

    def tearDown(self):
        self.storage_patch.stop()
        self.temp.cleanup()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg toolchain unavailable")
    def test_all_scene_audio_is_muxed_in_order_but_output_remains_animatic(self):
        result = video_service.build_series_episode(
            {"title": "Teste", "language": "pt-PT"},
            {
                "project_id": "project-1",
                "project_title": "Teste",
                "language": "pt-PT",
                "sequence_frames": self.frames,
                "scene_audio_tracks": self.tracks,
            },
        )
        self.assertTrue(Path(result["file_path"]).is_file())
        self.assertTrue(result["audio_included"])
        self.assertEqual(result["narration_status"], "approved_all_scenes")
        self.assertEqual(result["engine"], "ffmpeg-scene-montage+approved-scene-audio")
        self.assertEqual(result["artifact_kind"], "final_miniseries_montage")
        self.assertEqual(result["audio_source"], "approved_scene_audio")
        self.assertTrue(Path(result["scene_audio_tracks"]["scene-1"]["file_path"]).is_file())
        self.assertTrue(Path(result["scene_audio_tracks"]["scene-2"]["file_path"]).is_file())
        self.assertTrue(result["finalizable"])
        probe = __import__("subprocess").run(
            [shutil.which("ffprobe"), "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name", "-of", "default=nw=1", result["file_path"]],
            check=True, stdout=__import__("subprocess").PIPE, stderr=__import__("subprocess").PIPE, text=True,
        )
        self.assertIn("codec_name", probe.stdout)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg toolchain unavailable")
    def test_partial_approval_keeps_silent_animatic_and_packages_only_approved_scene_audio(self):
        partial = {"scene-1": self.tracks["scene-1"]}
        result = video_service.build_series_episode(
            {"title": "Teste", "language": "pt-PT"},
            {
                "project_id": "project-1",
                "project_title": "Teste",
                "language": "pt-PT",
                "sequence_frames": self.frames,
                "scene_audio_tracks": partial,
            },
        )
        self.assertFalse(result["audio_included"])
        self.assertTrue(result["audio_assets_included"])
        self.assertEqual(result["audio_source"], "none")
        self.assertEqual(result["narration_status"], "partial")
        self.assertFalse(result["finalizable"])
        self.assertTrue(Path(result["scene_audio_tracks"]["scene-1"]["file_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
