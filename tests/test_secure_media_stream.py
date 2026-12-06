from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from studio_core.services.secure_media_stream import secure_storage_file_response


class SecureMediaStreamTests(unittest.TestCase):
    def _consume(self, response) -> bytes:
        async def collect() -> bytes:
            chunks = []
            async for chunk in response.body_iterator:
                chunks.append(chunk)
            return b"".join(chunks)

        return asyncio.run(collect())

    def test_streams_from_open_descriptor_after_file_symlink_swap(self):
        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
            self.skipTest("POSIX openat/O_NOFOLLOW required")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "storage"
            root.mkdir()
            outside = Path(directory) / "outside-secret.bin"
            outside.write_bytes(b"OUTSIDE-SECRET")
            target = root / "cover.png"
            target.write_bytes(b"ORIGINAL-IN-ROOT")

            response = secure_storage_file_response(
                "cover.png", storage_root=root, media_type="image/png"
            )
            target.unlink()
            target.symlink_to(outside)

            body = self._consume(response)
            self.assertEqual(body, b"ORIGINAL-IN-ROOT")
            self.assertNotIn(b"OUTSIDE-SECRET", body)

    def test_streams_from_open_descriptor_after_parent_directory_replacement(self):
        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
            self.skipTest("POSIX openat/O_NOFOLLOW required")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "storage"
            original_parent = root / "media"
            original_parent.mkdir(parents=True)
            (original_parent / "clip.mp4").write_bytes(b"ORIGINAL-CLIP")
            outside = Path(directory) / "outside"
            outside.mkdir()
            (outside / "clip.mp4").write_bytes(b"OUTSIDE-CLIP")

            response = secure_storage_file_response(
                "media/clip.mp4", storage_root=root, media_type="video/mp4"
            )
            original_parent.rename(root / "media-original")
            original_parent.symlink_to(outside, target_is_directory=True)

            body = self._consume(response)
            self.assertEqual(body, b"ORIGINAL-CLIP")
            self.assertNotIn(b"OUTSIDE-CLIP", body)

    def test_rejects_symlink_components_before_open(self):
        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
            self.skipTest("POSIX openat/O_NOFOLLOW required")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "storage"
            root.mkdir()
            outside = Path(directory) / "outside"
            outside.mkdir()
            (outside / "secret.png").write_bytes(b"secret")
            (root / "media").symlink_to(outside, target_is_directory=True)

            with self.assertRaises(HTTPException):
                secure_storage_file_response(
                    "media/secret.png", storage_root=root
                )

    def test_rejects_non_regular_files_and_traversal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "storage"
            root.mkdir()
            (root / "directory").mkdir()

            with self.assertRaises(HTTPException):
                secure_storage_file_response("directory", storage_root=root)
            for unsafe in ("../secret", "/etc/passwd", "C:\\Windows\\win.ini", "a//b", "a/../b"):
                with self.subTest(path=unsafe):
                    with self.assertRaises(HTTPException):
                        secure_storage_file_response(unsafe, storage_root=root)

    def test_fails_closed_on_windows_until_native_handle_traversal_exists(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "safe.txt").write_text("safe", encoding="utf-8")
            with patch("studio_core.services.secure_media_stream.os.name", "nt"):
                with self.assertRaises(HTTPException):
                    secure_storage_file_response("safe.txt", storage_root=root)


if __name__ == "__main__":
    unittest.main()
