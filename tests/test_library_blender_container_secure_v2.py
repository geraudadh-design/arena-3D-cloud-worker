"""Tests for immutable local-image and registry-digest command references."""
import hashlib
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_blender_container_secure_v2 import (
    BlenderContainerConfigError,
    build_secure_blender_command,
)


class SecureBlenderCommandV2Tests(unittest.TestCase):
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
            image_ref="sha256:" + "c" * 64,
            uid=self.uid,
            gid=self.gid,
        )
        args.update(overrides)
        return build_secure_blender_command(**args)

    def test_accepts_local_immutable_image_id(self):
        argv = self.build()
        self.assertIn("sha256:" + "c" * 64, argv)
        self.assertIn("--pull=never", argv)
        self.assertIn("--network", argv)
        self.assertIn("--factory-startup", argv)
        self.assertIn("--disable-autoexec", argv)
        self.assertIn("/opt/arena/blender_inspect_secure.py", argv)

    def test_accepts_registry_digest_reference(self):
        ref = "registry.example/arena/inspector@sha256:" + "d" * 64
        self.assertIn(ref, self.build(image_ref=ref))

    def test_rejects_mutable_tag(self):
        with self.assertRaises(BlenderContainerConfigError):
            self.build(image_ref="arena/inspector:latest")

    def test_rejects_hash_mismatch_and_nonempty_output(self):
        with self.assertRaises(BlenderContainerConfigError):
            self.build(expected_sha256="0" * 64)
        (self.output / "existing").write_text("keep")
        with self.assertRaises(BlenderContainerConfigError):
            self.build()

    def test_rejects_wrong_owner_and_symlink(self):
        with self.assertRaises(BlenderContainerConfigError):
            self.build(uid=self.uid + 1)
        link = self.root / "link.blend"
        link.symlink_to(self.source)
        with self.assertRaises(BlenderContainerConfigError):
            self.build(input_path=link)


if __name__ == "__main__":
    unittest.main()
