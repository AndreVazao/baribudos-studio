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

    def test_streams_single_byte_range_from_same_open_descriptor(self):
        if os.name != "posix" or not hasattr(os, "pread"):
            self.skipTest("POSIX pread required")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "video.mp4").write_bytes(b"0123456789")
            response = secure_storage_file_response(
                "video.mp4", storage_root=root, media_type="video/mp4",
                range_header="bytes=3-6",
            )
            self.assertEqual(response.status_code, 206)
            self.assertEqual(response.headers["accept-ranges"], "bytes")
            self.assertEqual(response.headers["content-range"], "bytes 3-6/10")
            self.assertEqual(response.headers["content-length"], "4")
            self.assertEqual(self._consume(response), b"3456")

    def test_streams_suffix_byte_range(self):
        if os.name != "posix" or not hasattr(os, "pread"):
            self.skipTest("POSIX pread required")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "audio.mp3").write_bytes(b"abcdefghij")
            response = secure_storage_file_response(
                "audio.mp3", storage_root=root, range_header="bytes=-3",
            )
            self.assertEqual(response.status_code, 206)
            self.assertEqual(response.headers["content-range"], "bytes 7-9/10")
            self.assertEqual(self._consume(response), b"hij")

    def test_rejects_unsatisfiable_byte_range(self):
        if os.name != "posix" or not hasattr(os, "pread"):
            self.skipTest("POSIX pread required")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "video.mp4").write_bytes(b"short")
            with self.assertRaises(HTTPException) as raised:
                secure_storage_file_response(
                    "video.mp4", storage_root=root, range_header="bytes=99-100",
                )
            self.assertEqual(raised.exception.status_code, 416)
            self.assertEqual(raised.exception.headers["Content-Range"], "bytes */5")

    @unittest.skipUnless(os.name == "nt", "Windows native handle API required")
    def test_windows_streams_from_native_open_handle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "storage"
            root.mkdir()
            (root / "safe.txt").write_bytes(b"WINDOWS-HANDLE-CONTENT")
            response = secure_storage_file_response("safe.txt", storage_root=root)
            self.assertEqual(self._consume(response), b"WINDOWS-HANDLE-CONTENT")

    @unittest.skipUnless(os.name == "nt", "Windows native handle API required")
    def test_windows_streams_original_file_after_path_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "storage"
            root.mkdir()
            target = root / "safe.txt"
            target.write_bytes(b"ORIGINAL-WINDOWS-CONTENT")
            response = secure_storage_file_response("safe.txt", storage_root=root)
            target.rename(root / "old.txt")
            target.write_bytes(b"REPLACEMENT-SECRET")
            body = self._consume(response)
            self.assertEqual(body, b"ORIGINAL-WINDOWS-CONTENT")
            self.assertNotIn(b"REPLACEMENT-SECRET", body)

    @unittest.skipUnless(os.name == "nt", "Windows native handle API required")
    def test_windows_streams_original_file_after_parent_directory_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "storage"
            parent = root / "media"
            parent.mkdir(parents=True)
            target = parent / "clip.mp4"
            target.write_bytes(b"ORIGINAL-WINDOWS-CLIP")
            response = secure_storage_file_response("media/clip.mp4", storage_root=root)
            replacement_succeeded = True
            try:
                parent.rename(root / "media-original")
            except PermissionError:
                # Windows may deny renaming a directory while a file opened
                # beneath it is still live. That is a valid fail-safe outcome:
                # the attacker cannot replace the pinned parent path.
                replacement_succeeded = False
            if replacement_succeeded:
                parent.mkdir()
                (parent / "clip.mp4").write_bytes(b"REPLACEMENT-WINDOWS-SECRET")
            body = self._consume(response)
            self.assertEqual(body, b"ORIGINAL-WINDOWS-CLIP")
            self.assertNotIn(b"REPLACEMENT-WINDOWS-SECRET", body)
            if not replacement_succeeded:
                self.assertTrue(parent.is_dir())
                self.assertEqual((parent / "clip.mp4").read_bytes(), b"ORIGINAL-WINDOWS-CLIP")

    @unittest.skipUnless(os.name == "nt", "Windows native handle API required")
    def test_windows_streams_byte_range_from_same_open_handle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "storage"
            root.mkdir()
            (root / "clip.mp4").write_bytes(b"0123456789")
            response = secure_storage_file_response(
                "clip.mp4", storage_root=root, range_header="bytes=3-6"
            )
            self.assertEqual(response.status_code, 206)
            self.assertEqual(response.headers["content-range"], "bytes 3-6/10")
            self.assertEqual(self._consume(response), b"3456")

    @unittest.skipUnless(os.name == "nt", "Windows native handle API required")
    def test_windows_rejects_directory_reparse_points(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "storage"
            root.mkdir()
            outside = Path(directory) / "outside"
            outside.mkdir()
            (outside / "secret.txt").write_text("secret", encoding="utf-8")
            link = root / "linked-directory"
            try:
                os.symlink(outside, link, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Windows runner does not permit creating directory symlinks")
            with self.assertRaises(HTTPException):
                secure_storage_file_response("linked-directory/secret.txt", storage_root=root)

    @unittest.skipUnless(os.name == "nt", "Windows native handle API required")
    def test_windows_rejects_file_reparse_points(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "storage"
            root.mkdir()
            outside = Path(directory) / "outside.txt"
            outside.write_text("secret", encoding="utf-8")
            link = root / "link.txt"
            try:
                os.symlink(outside, link)
            except (OSError, NotImplementedError):
                self.skipTest("Windows runner does not permit creating file symlinks")
            with self.assertRaises(HTTPException):
                secure_storage_file_response("link.txt", storage_root=root)


if __name__ == "__main__":
    unittest.main()
