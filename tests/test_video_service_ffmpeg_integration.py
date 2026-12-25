from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from studio_core.services import video_service


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "FFmpeg and FFprobe are required for the real video integration test",
)
class VideoServiceFFmpegIntegrationTests(unittest.TestCase):
    def test_legacy_global_audio_is_ignored_and_silent_animatic_renders_ordered_frames(self) -> None:
        configured_output = os.environ.get("BARIBUDOS_FFMPEG_TEST_OUTPUT_DIR")
        temporary = None
        if configured_output:
            root = Path(configured_output).resolve()
            if root.exists():
                shutil.rmtree(root)
            root.mkdir(parents=True)
        else:
            temporary = tempfile.TemporaryDirectory(prefix="baribudos-ffmpeg-")
            root = Path(temporary.name)

        try:
            source_dir = root / "source"
            source_dir.mkdir(parents=True, exist_ok=True)
            red_frame = source_dir / "frame-001-red.png"
            blue_frame = source_dir / "frame-002-blue.png"
            audio_path = source_dir / "voice-test.wav"

            Image.new("RGB", (640, 360), (230, 24, 24)).save(red_frame)
            Image.new("RGB", (640, 360), (24, 24, 230)).save(blue_frame)

            subprocess.run(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=3",
                    "-c:a",
                    "pcm_s16le",
                    str(audio_path),
                ],
                check=True,
                timeout=60,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            storage_root = root / "storage"
            with patch.object(
                video_service,
                "resolve_storage_path",
                side_effect=lambda *parts: storage_root.joinpath(*parts),
            ):
                result = video_service.build_series_episode(
                    {
                        "title": "Cloud FFmpeg integration",
                        "language": "pt-PT",
                        "pages": [],
                    },
                    {
                        "project_id": "cloud-ffmpeg-integration",
                        "project_title": "Cloud FFmpeg integration",
                        "language": "pt-PT",
                        "series_audio_path": str(audio_path),
                        "sequence_frames": [
                            {"index": 1, "image_path": str(red_frame)},
                            {"index": 2, "image_path": str(blue_frame)},
                        ],
                    },
                )

            output_path = Path(result["file_path"])
            self.assertTrue(output_path.is_file(), "The video service did not create an MP4")
            self.assertGreater(output_path.stat().st_size, 0, "The MP4 must be non-empty; stream, codec, frame-count, duration and pixel checks below prove its media content")
            self.assertEqual(result["format"], "mp4")
            self.assertEqual(result["engine"], "ffmpeg-scene-animatic-silent")
            self.assertEqual(result["production_status"], "animatic_only")
            self.assertEqual(result["audio_source"], "none")
            self.assertFalse(result["audio_included"])
            self.assertEqual(result["narration_status"], "silent_animatic")
            self.assertFalse(result["finalizable"])
            self.assertEqual(result["frames_used"], 2)

            probe = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-count_frames",
                    "-show_entries",
                    "format=duration,size:stream=codec_type,codec_name,width,height,nb_read_frames",
                    "-of",
                    "json",
                    str(output_path),
                ],
                check=True,
                timeout=30,
                capture_output=True,
                text=True,
            )
            metadata = json.loads(probe.stdout)
            streams = metadata.get("streams", [])
            video_stream = next((item for item in streams if item.get("codec_type") == "video"), None)
            audio_stream = next((item for item in streams if item.get("codec_type") == "audio"), None)

            self.assertIsNotNone(video_stream, "MP4 is missing its video stream")
            self.assertIsNone(audio_stream, "An incomplete animatic must not contain synthetic silence")
            self.assertEqual(video_stream["codec_name"], "h264")
            self.assertEqual((video_stream["width"], video_stream["height"]), (1600, 900))
            self.assertGreaterEqual(int(video_stream.get("nb_read_frames", 0)), 2, "The encoded slideshow must contain both storyboard images; FFmpeg concat may add a final duration frame")

            duration = float(metadata["format"]["duration"])
            self.assertGreaterEqual(duration, 5.5)
            self.assertLessEqual(duration, 7.0)

            extracted_red = root / "sample-red.png"
            extracted_blue = root / "sample-blue.png"
            for frame_index, destination in ((0, extracted_red), (1, extracted_blue)):
                subprocess.run(
                    [
                        "ffmpeg",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-y",
                        "-i",
                        str(output_path),
                        "-vf",
                        f"select=eq(n\\,{frame_index})",
                        "-fps_mode",
                        "passthrough",
                        "-frames:v",
                        "1",
                        str(destination),
                    ],
                    check=True,
                    timeout=30,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )

            red_pixel = Image.open(extracted_red).convert("RGB").getpixel((800, 450))
            blue_pixel = Image.open(extracted_blue).convert("RGB").getpixel((800, 450))
            self.assertGreater(red_pixel[0], red_pixel[2] + 80, "First storyboard frame is not the red frame")
            self.assertGreater(blue_pixel[2], blue_pixel[0] + 80, "Second storyboard frame is not the blue frame")

            report = {
                "status": "passed",
                "engine": result["engine"],
                "frames_used": result["frames_used"],
                "output": str(output_path.relative_to(root)),
                "output_size_bytes": output_path.stat().st_size,
                "duration_seconds": duration,
                "video_stream": video_stream,
                "audio_stream": audio_stream,
                "sampled_frame_center_rgb": {
                    "first": red_pixel,
                    "second": blue_pixel,
                },
            }
            (root / "validation-report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(json.dumps(report, ensure_ascii=False, indent=2))
        finally:
            if temporary is not None:
                temporary.cleanup()


    def test_all_approved_scene_narrations_produce_final_montage_with_exact_duration(self) -> None:
        with tempfile.TemporaryDirectory(prefix="baribudos-final-scenes-") as temp:
            root = Path(temp)
            frames = []
            tracks = {}
            durations = (1.25, 2.25)
            for index, duration in enumerate(durations, start=1):
                frame = root / f"scene-{index}.png"
                audio = root / f"scene-{index}.wav"
                Image.new("RGB", (320, 180), (index * 70, 30, 180)).save(frame)
                subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                     "-f", "lavfi", "-i", f"sine=frequency={400 + index * 100}:duration={duration}",
                     "-c:a", "pcm_s16le", str(audio)],
                    check=True, timeout=30, capture_output=True,
                )
                scene_id = f"scene-{index}"
                frames.append({"index": index, "scene_id": scene_id, "image_path": str(frame)})
                tracks[scene_id] = {
                    "path": str(audio),
                    "sha256": hashlib.sha256(audio.read_bytes()).hexdigest(),
                    "duration_seconds": duration,
                    "artifact_id": f"approved-{index}",
                }

            storage_root = root / "storage"
            with patch.object(
                video_service, "resolve_storage_path",
                side_effect=lambda *parts: storage_root.joinpath(*parts),
            ):
                result = video_service.build_series_episode(
                    {"title": "Synthetic approved series", "language": "pt-PT", "pages": []},
                    {
                        "project_id": "synthetic-final-series",
                        "project_title": "Synthetic approved series",
                        "language": "pt-PT",
                        "sequence_frames": frames,
                        "scene_audio_tracks": tracks,
                    },
                )

            output = Path(result["file_path"])
            self.assertTrue(output.is_file())
            self.assertEqual(result["production_status"], "final")
            self.assertEqual(result["artifact_kind"], "final_miniseries_montage")
            self.assertTrue(result["finalizable"])
            self.assertTrue(result["audio_included"])
            self.assertEqual(result["audio_source"], "approved_scene_audio")
            self.assertEqual(result["narration_status"], "approved_all_scenes")
            self.assertAlmostEqual(result["duration_seconds"], sum(durations), delta=0.10)
            probe = video_service._probe_media(output)
            self.assertIn("audio", probe["stream_types"])
            self.assertAlmostEqual(probe["duration_seconds"], sum(durations), delta=0.20)

    def test_adulterated_approved_scene_audio_is_rejected_before_render(self) -> None:
        with tempfile.TemporaryDirectory(prefix="baribudos-tampered-scenes-") as temp:
            root = Path(temp)
            frame = root / "scene.png"
            audio = root / "scene.wav"
            Image.new("RGB", (320, 180), (20, 80, 120)).save(frame)
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5",
                 "-c:a", "pcm_s16le", str(audio)],
                check=True, timeout=30, capture_output=True,
            )
            with patch.object(
                video_service, "resolve_storage_path",
                side_effect=lambda *parts: root.joinpath("storage", *parts),
            ):
                with self.assertRaisesRegex(RuntimeError, "checksum_changed_before_package"):
                    video_service.build_series_episode(
                        {"title": "Tampered", "language": "pt-PT", "pages": []},
                        {
                            "project_id": "tampered-series",
                            "project_title": "Tampered",
                            "language": "pt-PT",
                            "sequence_frames": [{"index": 1, "scene_id": "scene-1", "image_path": str(frame)}],
                            "scene_audio_tracks": {
                                "scene-1": {
                                    "path": str(audio), "sha256": "0" * 64,
                                    "duration_seconds": 1.5, "artifact_id": "approved-but-tampered",
                                }
                            },
                        },
                    )


    def test_missing_scene_narration_stays_silent_animatic_without_audio_mux(self) -> None:
        with tempfile.TemporaryDirectory(prefix="baribudos-partial-scenes-") as temp:
            root = Path(temp)
            frames = []
            tracks = {}
            for index in (1, 2):
                frame = root / f"scene-{index}.png"
                Image.new("RGB", (320, 180), (20 * index, 80, 120)).save(frame)
                frames.append({"index": index, "scene_id": f"scene-{index}", "image_path": str(frame)})
            audio = root / "scene-1.wav"
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5",
                 "-c:a", "pcm_s16le", str(audio)],
                check=True, timeout=30, capture_output=True,
            )
            tracks["scene-1"] = {
                "path": str(audio),
                "sha256": hashlib.sha256(audio.read_bytes()).hexdigest(),
                "duration_seconds": 1.5,
                "artifact_id": "approved-scene-1",
            }
            storage_root = root / "storage"
            with patch.object(
                video_service, "resolve_storage_path",
                side_effect=lambda *parts: storage_root.joinpath(*parts),
            ):
                result = video_service.build_series_episode(
                    {"title": "Partial narration", "language": "pt-PT", "pages": []},
                    {
                        "project_id": "partial-series",
                        "project_title": "Partial narration",
                        "language": "pt-PT",
                        "sequence_frames": frames,
                        "scene_audio_tracks": tracks,
                    },
                )
            self.assertEqual(result["production_status"], "animatic_only")
            self.assertFalse(result["finalizable"])
            self.assertFalse(result["audio_included"])
            self.assertTrue(result["audio_assets_included"])
            self.assertEqual(result["audio_source"], "none")
            self.assertEqual(set(result["scene_audio_tracks"]), {"scene-1"})
            probe = video_service._probe_media(Path(result["file_path"]))
            self.assertNotIn("audio", probe["stream_types"])


    def test_ffmpeg_vfr_detection_prefers_fps_mode_when_supported(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["ffmpeg"], returncode=0, stdout="Output options: -fps_mode <mode>\n"
        )
        with patch.object(video_service.shutil, "which", return_value="ffmpeg"), patch.object(
            video_service.subprocess, "run", return_value=completed
        ) as probe:
            self.assertEqual(video_service._ffmpeg_vfr_args(), ["-fps_mode", "vfr"])
        self.assertEqual(probe.call_args.args[0], ["ffmpeg", "-hide_banner", "-h", "full"])

    def test_ffmpeg_vfr_detection_falls_back_only_when_legacy_option_exists(self) -> None:
        completed = subprocess.CompletedProcess(
            args=["ffmpeg"], returncode=0, stdout="Output options: -vsync <mode>\n"
        )
        with patch.object(video_service.shutil, "which", return_value="ffmpeg"), patch.object(
            video_service.subprocess, "run", return_value=completed
        ):
            self.assertEqual(video_service._ffmpeg_vfr_args(), ["-vsync", "vfr"])

    def test_ffmpeg_vfr_detection_fails_closed_when_no_supported_option_exists(self) -> None:
        completed = subprocess.CompletedProcess(args=["ffmpeg"], returncode=0, stdout="No VFR option")
        with patch.object(video_service.shutil, "which", return_value="ffmpeg"), patch.object(
            video_service.subprocess, "run", return_value=completed
        ):
            with self.assertRaisesRegex(RuntimeError, "ffmpeg_variable_frame_rate_mode_unavailable"):
                video_service._ffmpeg_vfr_args()


if __name__ == "__main__":
    unittest.main()
