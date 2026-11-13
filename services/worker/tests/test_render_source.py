import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "render_source", Path(__file__).parents[1] / "tasks" / "render_source.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RenderSourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.video = self.touch("episode_video.mp4")

    def tearDown(self):
        self.tmp.cleanup()

    def touch(self, name):
        path = self.root / name
        path.touch()
        return path

    def streams(self, p):
        return [] if Path(p).name.endswith("_video.mp4") else [{"index": 0}]

    def test_regular_input_preserves_optional_embedded_audio(self):
        path = self.touch("ordinary.mp4")
        with patch.object(module, "_audio_streams") as probe:
            inputs, maps = module.render_source_args(path, 12.25)
        probe.assert_not_called()
        self.assertEqual(inputs, ["-ss", "12.250", "-i", str(path)])
        self.assertIn("0:a:0?", maps)

    def test_embedded_curator_audio_does_not_add_sidecars(self):
        self.touch("episode_audio0.mp4")
        with patch.object(module, "_audio_streams", return_value=[{}]):
            inputs, maps = module.render_source_args(self.video, 5)
        self.assertEqual(inputs.count("-i"), 1)

    def test_one_matching_sidecar_is_required_and_synchronized(self):
        sidecar = self.touch("episode_audio0.mp4")
        self.touch("unrelated_audio0.mp4")
        with patch.object(module, "_audio_streams", side_effect=self.streams):
            inputs, maps = module.render_source_args(self.video, 90.123)
        self.assertEqual(inputs.count("-ss"), 2)
        self.assertEqual(inputs.count("90.123"), 2)
        self.assertEqual(inputs[-1], str(sidecar))
        self.assertEqual(maps, ["-map", "0:v:0", "-map", "1:a:0"])

    def test_multiple_sidecars_use_numeric_order_and_all_audio_streams(self):
        for name in ["episode_audio10.mp4", "episode_audio2.m4a"]:
            self.touch(name)
        with patch.object(module, "_audio_streams", side_effect=self.streams):
            inputs, maps = module.render_source_args(self.video, 3)
        self.assertLess(inputs.index(str(self.root/"episode_audio2.m4a")),
                        inputs.index(str(self.root/"episode_audio10.mp4")))
        self.assertIn("[1:a:0][2:a:0]amix=inputs=2:duration=longest:normalize=0[render_audio]", maps)

    def test_missing_audio_fails_instead_of_silent_success(self):
        self.touch("unrelated_audio0.mp4")
        with patch.object(module, "_audio_streams", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "no matching"):
                module.render_source_args(self.video, 0)

    def test_empty_audio_sidecar_fails(self):
        self.touch("episode_audio0.mp4")
        with patch.object(module, "_audio_streams", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "no audio streams"):
                module.render_source_args(self.video, 0)

    def test_video_symlink_resolves_to_archive_identity(self):
        self.touch("episode_audio0.mp4")
        link = self.root / "uuid.mp4"
        link.symlink_to(self.video)
        with patch.object(module, "_audio_streams", side_effect=self.streams):
            inputs, maps = module.render_source_args(link, 0)
        self.assertEqual(inputs.count("-i"), 2)
        self.assertEqual(inputs[3], str(self.video))

    def test_probe_errors_are_not_silent_fallbacks(self):
        with patch.object(module, "_audio_streams", side_effect=RuntimeError("probe failed")):
            with self.assertRaisesRegex(RuntimeError, "probe failed"):
                module.render_source_args(self.video, 0)


if __name__ == "__main__":
    unittest.main()
