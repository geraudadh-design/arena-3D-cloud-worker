"""Tests for secure Blender container command construction."""
import hashlib
import unittest
import tempfile
from pathlib import Path

from arena_worker.library_blender_container_secure import (
    BlenderContainerConfigError,
    build_secure_blender_command,
)


IMAGE = "registry.example/arena/blender-inspector@sha256:" + "b" * 64


class SecureBlenderCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "input.blend"
        self.source.write_bytes(b"BLENDER-v500-fixture")
        self.output = self.root / "output"
        self.output.mkdir()
        self.digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.uid = self.source.stat().st_uid
        self.gid = self.source.stat().st_gid

    def tearDown(self):
        self.temp.cleanup()

    def build(self, **overrides):
        args = dict(
            input_path=self.source,
            expected_sha256=self.digest,
            output_directory=self.output,
            image_digest=IMAGE,
            uid=self.uid,
            gid=self.gid,
        )
        args.update(overrides)
        return build_secure_blender_command(**args)

    def test_command_has_required_isolation_flags(self):
        argv = self.build()
        self.assertEqual(argv[:2], ("docker", "run"))
        for flag in ("--pull=never", "--network", "--read-only", "--cap-drop",
                     "--security-opt", "--pids-limit", "--memory", "--cpus",
                     "--factory-startup", "--disable-autoexec", "--python-exit-code"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--network") + 1], "none")
        self.assertEqual(argv[argv.index("--cap-drop") + 1], "ALL")
        self.assertIn("/opt/arena/blender_inspect_secure.py", argv)

    def test_rejects_hash_mismatch(self):
        with self.assertRaises(BlenderContainerConfigError):
            self.build(expected_sha256="0" * 64)

    def test_rejects_tag_without_digest(self):
        with self.assertRaises(BlenderContainerConfigError):
            self.build(image_digest="blender:5.0.1")

    def test_rejects_nonempty_output(self):
        (self.output / "do-not-overwrite").write_text("keep")
        with self.assertRaises(BlenderContainerConfigError):
            self.build()

    def test_rejects_wrong_mount_owner(self):
        with self.assertRaises(BlenderContainerConfigError):
            self.build(uid=self.uid + 1)

    def test_rejects_symlink_input(self):
        link = self.root / "link.blend"
        link.symlink_to(self.source)
        with self.assertRaises(BlenderContainerConfigError):
            self.build(input_path=link)

    def test_rejects_invalid_limits(self):
        for kwargs in ({"memory_limit": "unlimited"}, {"cpu_limit": "0"}, {"pids_limit": 1}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(BlenderContainerConfigError):
                    self.build(**kwargs)


if __name__ == "__main__":
    unittest.main()
