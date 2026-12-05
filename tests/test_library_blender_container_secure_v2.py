"""Tests for immutable local-image and registry-digest command references."""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path

IMAGE = "sha256:" + "c" * 64


from arena_worker.library_blender_limits import MAX_BLEND_INPUT_BYTES
from arena_worker.library_blender_container_secure_v2 import (
    BlenderContainerConfigError,
    build_secure_blender_command,
    validate_secure_blender_command_argv,
)


class SecureBlenderCommandV2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "input.blend"
        self.source.write_bytes(b"BLENDER-v500-fixture")
        self.source.chmod(0o444)
        self.output = self.root / "output"
        self.output.mkdir(mode=0o755)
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

    def test_rejects_oversized_input_before_hashing(self):
        self.source.chmod(0o644)
        with self.source.open("wb") as stream:
            stream.truncate(MAX_BLEND_INPUT_BYTES + 1)
        self.source.chmod(0o444)
        with self.assertRaisesRegex(BlenderContainerConfigError, "size limit"):
            self.build()

    def test_rejects_writable_input(self):
        self.source.chmod(0o644)
        with self.assertRaises(BlenderContainerConfigError):
            self.build()
        self.source.chmod(0o444)

    def test_rejects_hard_linked_input(self):
        hard_link = self.root / "hard-link.blend"
        os.link(self.source, hard_link)
        with self.assertRaises(BlenderContainerConfigError):
            self.build(input_path=hard_link)

    def test_rejects_group_or_world_writable_output(self):
        self.output.chmod(0o777)
        with self.assertRaises(BlenderContainerConfigError):
            self.build()
        self.output.chmod(0o755)

    def test_validates_and_fingerprints_exact_secure_argv(self):
        argv = self.build()
        digest = validate_secure_blender_command_argv(
            argv,
            input_path=self.source,
            output_directory=self.output,
            image_ref=IMAGE,
        )
        self.assertEqual(len(digest), 64)

    def test_accepts_fractional_cpu_limit_in_exact_command_fingerprint(self):
        argv = self.build(cpu_limit="1.5")
        digest = validate_secure_blender_command_argv(
            argv,
            input_path=self.source,
            output_directory=self.output,
            image_ref=IMAGE,
        )
        self.assertEqual(len(digest), 64)

    def test_rejects_command_with_network_enabled(self):
        argv = list(self.build())
        index = argv.index("--network")
        argv[index + 1] = "bridge"
        with self.assertRaises(BlenderContainerConfigError):
            validate_secure_blender_command_argv(
                argv,
                input_path=self.source,
                output_directory=self.output,
                image_ref=IMAGE,
            )

    def test_rejects_extra_privileged_flag(self):
        argv = list(self.build()) + ["--privileged"]
        with self.assertRaises(BlenderContainerConfigError):
            validate_secure_blender_command_argv(
                argv,
                input_path=self.source,
                output_directory=self.output,
                image_ref=IMAGE,
            )

    def test_rejects_unbounded_resource_limits(self):
        for kwargs in (
            {"memory_limit": "64m"},
            {"memory_limit": "17g"},
            {"cpu_limit": "0.1"},
            {"cpu_limit": "9"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(BlenderContainerConfigError):
                    self.build(**kwargs)

    def test_rejects_control_characters_in_mount_paths(self):
        comma_output = self.root / "output,unsafe"
        comma_output.mkdir()
        comma_output.chmod(0o755)
        with self.assertRaises(BlenderContainerConfigError):
            self.build(output_directory=comma_output)
        comma_output.rmdir()


    def test_rejects_missing_input_and_output_paths(self):
        missing_input = self.root / "missing.blend"
        with self.assertRaises(BlenderContainerConfigError):
            self.build(input_path=missing_input)
        missing_output = self.root / "missing-output"
        with self.assertRaises(BlenderContainerConfigError):
            self.build(output_directory=missing_output)

    def test_rejects_symlink_output_directory(self):
        external = self.root / "external-output"
        external.mkdir(mode=0o755)
        link = self.root / "output-link"
        link.symlink_to(external, target_is_directory=True)
        with self.assertRaises(BlenderContainerConfigError):
            self.build(output_directory=link)

    def test_rejects_wrong_owner_and_symlink(self):
        with self.assertRaises(BlenderContainerConfigError):
            self.build(uid=self.uid + 1)
        link = self.root / "link.blend"
        link.symlink_to(self.source)
        with self.assertRaises(BlenderContainerConfigError):
            self.build(input_path=link)


if __name__ == "__main__":
    unittest.main()
