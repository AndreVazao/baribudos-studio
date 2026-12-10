from __future__ import annotations

import mimetypes
import os
import stat
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Iterator

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

_STORAGE_CHUNK_BYTES = 1024 * 1024


def _validated_parts(relative_path: str) -> tuple[str, ...]:
    raw = str(relative_path or "").strip()
    if not raw or "\x00" in raw or "\\" in raw:
        raise HTTPException(status_code=404, detail="Ficheiro não encontrado.")
    posix = PurePosixPath(raw)
    windows = PureWindowsPath(raw)
    if posix.is_absolute() or windows.is_absolute() or windows.drive or windows.root:
        raise HTTPException(status_code=404, detail="Ficheiro não encontrado.")
    parts = tuple(raw.split("/"))
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise HTTPException(status_code=404, detail="Ficheiro não encontrado.")
    if any(any(ord(character) < 32 for character in part) for part in parts):
        raise HTTPException(status_code=404, detail="Ficheiro não encontrado.")
    return parts


def _open_beneath_posix(storage_root: Path, parts: tuple[str, ...]) -> tuple[int, os.stat_result]:
    """Open a regular file beneath a pinned root directory without following symlinks.

    Every path component is opened relative to the already-open parent directory.
    The returned descriptor is the exact object that will be streamed; no pathname
    is reopened after authorization. Windows deliberately fails closed until an
    equivalent handle-relative/reparse-point-safe implementation is available.
    """
    if os.name != "posix":
        raise HTTPException(status_code=404, detail="Entrega segura indisponível nesta plataforma.")
    required = ("O_DIRECTORY", "O_NOFOLLOW", "O_CLOEXEC")
    if any(not hasattr(os, flag) for flag in required) or not hasattr(os, "pread") or os.open not in os.supports_dir_fd:
        raise HTTPException(status_code=404, detail="Entrega segura indisponível nesta plataforma.")

    flags_dir = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    flags_file = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | getattr(os, "O_NONBLOCK", 0)
    current_fd: int | None = None
    try:
        # The configured root is trusted configuration. Resolve it once, then pin
        # its final directory inode with O_NOFOLLOW before traversing user data.
        root = Path(storage_root).expanduser().resolve(strict=True)
        current_fd = os.open(str(root), flags_dir)
        for component in parts[:-1]:
            next_fd = os.open(component, flags_dir, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = next_fd

        file_fd = os.open(parts[-1], flags_file, dir_fd=current_fd)
        os.close(current_fd)
        current_fd = None

        metadata = os.fstat(file_fd)
        if not stat.S_ISREG(metadata.st_mode):
            os.close(file_fd)
            raise HTTPException(status_code=404, detail="Ficheiro não encontrado.")
        return file_fd, metadata
    except HTTPException:
        raise
    except (OSError, ValueError, TypeError):
        raise HTTPException(status_code=404, detail="Ficheiro não encontrado.") from None
    finally:
        if current_fd is not None:
            os.close(current_fd)



def _open_beneath_windows(storage_root: Path, parts: tuple[str, ...]) -> tuple[int, os.stat_result]:
    """Open beneath a pinned Windows directory handle using NtCreateFile.

    Each component is opened relative to its already-open parent handle. Both
    OBJ_DONT_REPARSE and FILE_OPEN_REPARSE_POINT are used, then the returned
    handle's attributes are checked before it can become the next parent.
    The final CRT descriptor owns the exact native file handle being streamed.
    """
    if os.name != "nt":
        raise HTTPException(status_code=404, detail="Entrega segura indisponível nesta plataforma.")

    import ctypes
    import msvcrt
    from ctypes import wintypes

    class UNICODE_STRING(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.USHORT),
            ("MaximumLength", wintypes.USHORT),
            ("Buffer", wintypes.LPWSTR),
        ]

    class OBJECT_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.ULONG),
            ("RootDirectory", wintypes.HANDLE),
            ("ObjectName", ctypes.POINTER(UNICODE_STRING)),
            ("Attributes", wintypes.ULONG),
            ("SecurityDescriptor", wintypes.LPVOID),
            ("SecurityQualityOfService", wintypes.LPVOID),
        ]

    class IO_STATUS_BLOCK(ctypes.Structure):
        _fields_ = [("Status", ctypes.c_void_p), ("Information", ctypes.c_size_t)]

    class FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
        _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    create_file = kernel32.CreateFileW
    create_file.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    create_file.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL
    get_info = kernel32.GetFileInformationByHandleEx
    get_info.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    get_info.restype = wintypes.BOOL
    get_file_type = kernel32.GetFileType
    get_file_type.argtypes = [wintypes.HANDLE]
    get_file_type.restype = wintypes.DWORD

    nt_create_file = ntdll.NtCreateFile
    nt_create_file.argtypes = [
        ctypes.POINTER(wintypes.HANDLE), wintypes.ULONG,
        ctypes.POINTER(OBJECT_ATTRIBUTES), ctypes.POINTER(IO_STATUS_BLOCK),
        ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG, wintypes.ULONG,
        wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
    ]
    nt_create_file.restype = ctypes.c_long

    FILE_LIST_DIRECTORY = 0x0001
    FILE_READ_DATA = 0x0001
    FILE_READ_ATTRIBUTES = 0x0080
    SYNCHRONIZE = 0x00100000
    FILE_SHARE_ALL = 0x00000007
    OPEN_EXISTING = 3
    FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
    FILE_OPEN = 1
    FILE_DIRECTORY_FILE = 0x00000001
    FILE_NON_DIRECTORY_FILE = 0x00000040
    FILE_SYNCHRONOUS_IO_NONALERT = 0x00000020
    FILE_OPEN_REPARSE_POINT = 0x00200000
    OBJ_CASE_INSENSITIVE = 0x00000040
    OBJ_DONT_REPARSE = 0x00001000
    FILE_ATTRIBUTE_DIRECTORY = 0x00000010
    FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
    FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
    FILE_TYPE_DISK = 1
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    def handle_value(handle) -> int:
        return int(handle if isinstance(handle, int) else handle.value)

    def attributes(handle: wintypes.HANDLE) -> int:
        info = FILE_ATTRIBUTE_TAG_INFO()
        if not get_info(handle, FILE_ATTRIBUTE_TAG_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)):
            raise OSError(ctypes.get_last_error(), "GetFileInformationByHandleEx failed")
        if info.FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError("Reparse points are not permitted")
        return int(info.FileAttributes)

    def open_relative(parent: wintypes.HANDLE, name: str, *, directory: bool) -> wintypes.HANDLE:
        encoded = ctypes.create_unicode_buffer(name)
        name_bytes = len(name.encode("utf-16-le"))
        unicode_name = UNICODE_STRING(name_bytes, name_bytes + 2, ctypes.cast(encoded, wintypes.LPWSTR))
        object_attributes = OBJECT_ATTRIBUTES(
            ctypes.sizeof(OBJECT_ATTRIBUTES), parent, ctypes.pointer(unicode_name),
            OBJ_CASE_INSENSITIVE | OBJ_DONT_REPARSE, None, None,
        )
        io_status = IO_STATUS_BLOCK()
        result = wintypes.HANDLE()
        access = (FILE_LIST_DIRECTORY if directory else FILE_READ_DATA) | FILE_READ_ATTRIBUTES | SYNCHRONIZE
        options = FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT
        options |= FILE_DIRECTORY_FILE if directory else FILE_NON_DIRECTORY_FILE
        status = nt_create_file(
            ctypes.byref(result), access, ctypes.byref(object_attributes),
            ctypes.byref(io_status), None, 0, FILE_SHARE_ALL, FILE_OPEN,
            options, None, 0,
        )
        if status < 0:
            raise OSError(f"NtCreateFile failed with NTSTATUS 0x{status & 0xffffffff:08x}")
        return result

    current = None
    final_handle = None
    try:
        trusted_root = str(Path(storage_root).expanduser().resolve(strict=True))
        current = create_file(
            trusted_root,
            FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES | SYNCHRONIZE,
            FILE_SHARE_ALL, None, OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, None,
        )
        if handle_value(current) == INVALID_HANDLE_VALUE:
            current = None
            raise OSError(ctypes.get_last_error(), "Could not open storage root")
        root_attributes = attributes(current)
        if not root_attributes & FILE_ATTRIBUTE_DIRECTORY:
            raise OSError("Storage root is not a directory")

        for component in parts[:-1]:
            next_handle = open_relative(current, component, directory=True)
            try:
                component_attributes = attributes(next_handle)
                if not component_attributes & FILE_ATTRIBUTE_DIRECTORY:
                    raise OSError("Path component is not a directory")
            except Exception:
                close_handle(next_handle)
                raise
            close_handle(current)
            current = next_handle

        final_handle = open_relative(current, parts[-1], directory=False)
        final_attributes = attributes(final_handle)
        if final_attributes & FILE_ATTRIBUTE_DIRECTORY or get_file_type(final_handle) != FILE_TYPE_DISK:
            raise OSError("Final object is not a regular disk file")

        # open_osfhandle transfers ownership to the CRT descriptor.
        descriptor = msvcrt.open_osfhandle(handle_value(final_handle), os.O_RDONLY | os.O_BINARY)
        final_handle = None
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            os.close(descriptor)
            raise OSError("Final object is not a regular file")
        return descriptor, metadata
    except HTTPException:
        raise
    except (OSError, ValueError, TypeError):
        raise HTTPException(status_code=404, detail="Ficheiro não encontrado.") from None
    finally:
        if final_handle is not None:
            close_handle(final_handle)
        if current is not None:
            close_handle(current)


def _open_beneath(storage_root: Path, parts: tuple[str, ...]) -> tuple[int, os.stat_result]:
    if os.name == "nt":
        return _open_beneath_windows(storage_root, parts)
    return _open_beneath_posix(storage_root, parts)


def _single_byte_range(value: str | None, size: int) -> tuple[int, int] | None:
    if not value:
        return None
    if not value.startswith("bytes=") or "," in value:
        return None
    spec = value[6:].strip()
    if "-" not in spec:
        raise HTTPException(status_code=416, detail="Intervalo de bytes inválido.", headers={"Content-Range": f"bytes */{size}"})
    first, last = spec.split("-", 1)
    try:
        if not first:
            suffix = int(last)
            if suffix <= 0 or size <= 0:
                raise ValueError
            start = max(0, size - suffix)
            end = size - 1
        else:
            start = int(first)
            end = size - 1 if not last else int(last)
            if start < 0 or start >= size or end < start:
                raise ValueError
            end = min(end, size - 1)
    except (TypeError, ValueError):
        raise HTTPException(status_code=416, detail="Intervalo de bytes inválido.", headers={"Content-Range": f"bytes */{size}"}) from None
    return start, end


def secure_storage_file_response(
    relative_path: str,
    *,
    media_type: str | None = None,
    headers: dict[str, str] | None = None,
    storage_root: Path,
    range_header: str | None = None,
) -> StreamingResponse:
    parts = _validated_parts(relative_path)
    file_fd, metadata = _open_beneath(storage_root, parts)
    resolved_media_type = media_type or mimetypes.guess_type(parts[-1])[0] or "application/octet-stream"
    response_headers = dict(headers or {})
    response_headers["Accept-Ranges"] = "bytes"
    try:
        byte_range = _single_byte_range(range_header, metadata.st_size)
    except HTTPException:
        os.close(file_fd)
        raise
    if byte_range is None:
        start, end = 0, metadata.st_size - 1
        status_code = 200
    else:
        start, end = byte_range
        status_code = 206
        response_headers["Content-Range"] = f"bytes {start}-{end}/{metadata.st_size}"
    content_length = max(0, end - start + 1)
    response_headers["Content-Length"] = str(content_length)

    closed = False

    def close_once() -> None:
        nonlocal closed
        if not closed:
            closed = True
            try:
                os.close(file_fd)
            except OSError:
                pass

    def stream() -> Iterator[bytes]:
        try:
            if os.name == "nt" and start:
                os.lseek(file_fd, start, os.SEEK_SET)
            remaining = content_length
            offset = start
            while remaining > 0:
                chunk_size = min(_STORAGE_CHUNK_BYTES, remaining)
                chunk = os.pread(file_fd, chunk_size, offset) if os.name == "posix" else os.read(file_fd, chunk_size)
                if not chunk:
                    break
                yield chunk
                offset += len(chunk)
                remaining -= len(chunk)
        finally:
            close_once()

    return StreamingResponse(
        stream(),
        status_code=status_code,
        media_type=resolved_media_type,
        headers=response_headers,
        background=BackgroundTask(close_once),
    )
