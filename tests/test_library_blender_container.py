"""Tests for safe Docker command construction; Docker is never invoked."""
import hashlib
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_blender_container import (
    BlenderContainerConfigError,
    build_blender_container_command,
)


IMAGE = "registry.example/arena/blender-inspector@sha256:" + "a" * 64


class BlenderContainerCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.input = self.root / "project.blend"
        self.input.write_bytes(b"BLENDER-v500synthetic")
        self.output = self.root / "out"
        self.output.mkdir()
        self.digest = hashlib.sha256(self.input.read_bytes()).hexdigest()

    def tearDown(self):
        self.temp.cleanup()

    def build(self, **overrides):
        values = {
            "input_path": self.input,
            "expected_sha256": self.digest,
            "output_directory": self.output,
            "image_digest": IMAGE,
            "uid": self.input.stat().st_uid,
            "gid": self.input.stat().st_gid,
        }
        values.update(overrides)
        return build_blender_container_command(**values)

    def test_builds_restricted_command_without_running_docker(self):
        argv = self.build()
        self.assertEqual(argv[0:2], ("docker", "run"))
        self.assertIn("--network", argv)
        self.assertEqual(argv[argv.index("--network") + 1], "none")
        self.assertIn("--read-only", argv)
        self.assertIn("--cap-drop", argv)
        self.assertIn("ALL", argv)
        self.assertIn("--disable-autoexec", argv)
        self.assertIn("--entrypoint", argv)
        self.assertTrue(any(item.startswith("registry.example/") for item in argv))

    def test_digest_mismatch_blocks_command(self):
        with self.assertRaises(BlenderContainerConfigError):
            self.build(expected_sha256="0" * 64)

    def test_tag_only_image_is_rejected(self):
        with self.assertRaises(BlenderContainerConfigError):
            self.build(image_digest="blender:5.0.1")

    def test_nonempty_output_directory_is_rejected(self):
        (self.output / "existing.txt").write_text("keep")
        with self.assertRaises(BlenderContainerConfigError):
            self.build()

    def test_output_parent_of_input_is_rejected(self):
        with self.assertRaises(BlenderContainerConfigError):
            self.build(output_directory=self.root)

    def test_symlink_input_is_rejected(self):
        link = self.root / "linked.blend"
        link.symlink_to(self.input)
        with self.assertRaises(BlenderContainerConfigError):
            self.build(input_path=link)

    def test_mount_ownership_must_match_container_identity(self):
        with self.assertRaises(BlenderContainerConfigError):
            self.build(uid=self.input.stat().st_uid + 1)
        with self.assertRaises(BlenderContainerConfigError):
            self.build(gid=self.output.stat().st_gid + 1)

    def test_invalid_identity_and_limits_are_rejected(self):
        for kwargs in (
            {"uid": 0}, {"gid": -1}, {"pids_limit": 1},
            {"memory_limit": "unlimited"}, {"cpu_limit": "0"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(BlenderContainerConfigError):
                    self.build(**kwargs)


if __name__ == "__main__":
    unittest.main()
