from __future__ import annotations

import unittest
from unittest.mock import patch

from studio_core.services import project_factory_engine as factory
from studio_core.services import production_pipeline_service as pipeline


class ProjectFactoryVideoSequenceTests(unittest.TestCase):
    def _project(self):
        return {
            "id": "project-1",
            "title": "A floresta dos Baribudos",
            "language": "pt-PT",
            "cover_image": "/private/cover.png",
            "outputs": {
                "audiobook": {"pt-PT": {"file_path": "/private/audiobook.wav"}}
            },
        }

    def _story(self):
        return {
            "title": "A floresta dos Baribudos",
            "language": "pt-PT",
            "pages": [{"pageNumber": 1, "text": "Texto literal aprovado."}],
        }

    def _script(self):
        return {
            "script_sha256": "a" * 64,
            "scenes": [{"scene_id": "scene-1", "scene_number": 1}],
        }

    def test_factory_uses_shared_scene_package_and_attaches_script(self):
        captured = {}

        def fake_render(project, story, language, script, **kwargs):
            captured.update({
                "project": project,
                "story": story,
                "language": language,
                "script": script,
                "kwargs": kwargs,
            })
            return {"type": "video", "file_path": "/private/episode.mp4", "adaptation_script": script}

        with patch.object(factory, "prepare_miniseries_adaptation", return_value=self._script()), patch.object(
            factory, "render_miniseries_package", side_effect=fake_render
        ):
            result = factory._build_video_outputs(
                project=self._project(),
                story_variants={"pt-PT": self._story()},
                cover_output=None,
            )

        self.assertEqual(captured["script"], self._script())
        self.assertEqual(captured["language"], "pt-PT")
        self.assertEqual(captured["kwargs"]["cover_path"], "/private/cover.png")
        self.assertEqual(result["pt-PT"]["storyboard_frames_count"], 1)
        self.assertIn("adaptation_script", result["pt-PT"])
        self.assertNotIn("audiobook", captured["kwargs"])

    def test_manual_pipeline_uses_same_scene_package_and_attaches_script(self):
        captured = {}

        def fake_render(project, story, language, script, **kwargs):
            captured.update({
                "project": project,
                "story": story,
                "language": language,
                "script": script,
                "kwargs": kwargs,
            })
            return {"type": "video", "file_path": "/private/manual.mp4", "adaptation_script": script}

        with patch.object(pipeline, "prepare_miniseries_adaptation", return_value=self._script()), patch.object(
            pipeline, "render_miniseries_package", side_effect=fake_render
        ):
            result = pipeline._run_manual_outputs(
                runtime={"metadata": {}},
                project=self._project(),
                story_variants={"pt-PT": self._story()},
                payload={"createSeries": True},
                logs=[],
            )

        self.assertEqual(captured["script"], self._script())
        self.assertEqual(captured["language"], "pt-PT")
        self.assertEqual(captured["kwargs"]["cover_path"], "/private/cover.png")
        self.assertIn("adaptation_script", result["video"]["pt-PT"])
        self.assertNotIn("series_audio_path", captured["kwargs"])
        self.assertNotIn("audio_path", captured["kwargs"])


if __name__ == "__main__":
    unittest.main()
