"""Confined, read-only local storage adapter for ARENA TEST fixtures.

This adapter is deliberately TEST-only. It never creates, replaces, moves, or
deletes objects. Locators are opaque relative object keys, not host paths.
"""
from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterator


class StorageError(RuntimeError):
    """Base class for storage boundary failures."""


class StorageConfigurationError(StorageError):
    """Raised when a storage adapter is configured unsafely."""


class StorageLocatorError(StorageError):
    """Raised when a locator is malformed or escapes its storage root."""


class StorageNotFound(StorageError):
    """Raised when the requested object does not exist."""


class StorageAccessDenied(StorageError):
    """Raised when the object cannot be accessed safely."""


@dataclass(frozen=True)
class StorageObjectStat:
    size_bytes: int
    is_regular_file: bool


class LocalTestStorage:
    """Read-only local adapter rooted at one explicitly configured TEST folder.

    The root must already exist and must not be a symlink. Every path component
    is opened relative to a pinned directory descriptor with O_NOFOLLOW.
    """

    provider = "local_artifact_store"
    environment = "test"

    def __init__(self, root: str | Path, *, environment: str):
        if environment != "test":
            raise StorageConfigurationError(
                "LocalTestStorage accepts only the explicit 'test' environment."
            )
        if root is None:
            raise StorageConfigurationError("An explicit TEST storage root is required.")
        self._root = Path(root).absolute()
        try:
            info = self._root.lstat()
        except OSError as exc:
            raise StorageConfigurationError("TEST storage root is unavailable.") from exc
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise StorageConfigurationError(
                "TEST storage root must be an existing real directory, not a symlink."
            )
        self._root_identity = (info.st_dev, info.st_ino)

    @staticmethod
    def _parts(locator: str) -> tuple[str, ...]:
        if not isinstance(locator, str) or not locator or "\x00" in locator:
            raise StorageLocatorError("Storage locator is invalid.")
        if locator.startswith("/") or "\\" in locator:
            raise StorageLocatorError("Storage locator must be a relative POSIX object key.")
        parts = locator.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise StorageLocatorError("Storage locator contains an unsafe path component.")
        if any(":" in part for part in parts):
            raise StorageLocatorError("Storage locator contains a forbidden path component.")
        return tuple(parts)

    def _open_root(self) -> int:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(self._root, flags)
            info = os.fstat(fd)
            if (
                not stat.S_ISDIR(info.st_mode)
                or (info.st_dev, info.st_ino) != self._root_identity
            ):
                os.close(fd)
                raise StorageAccessDenied("TEST storage root identity changed.")
            return fd
        except StorageAccessDenied:
            raise
        except OSError as exc:
            raise StorageAccessDenied("TEST storage root cannot be opened safely.") from exc

    @contextmanager
    def _open_object(self, locator: str) -> Iterator[BinaryIO]:
        parts = self._parts(locator)
        directory_fd = self._open_root()
        file_fd: int | None = None
        try:
            directory_flags = (
                os.O_RDONLY
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0)
            )
            for component in parts[:-1]:
                try:
                    next_fd = os.open(component, directory_flags, dir_fd=directory_fd)
                except FileNotFoundError as exc:
                    raise StorageNotFound("Storage object was not found.") from exc
                except OSError as exc:
                    raise StorageAccessDenied("Storage path cannot be traversed safely.") from exc
                os.close(directory_fd)
                directory_fd = next_fd

            file_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            try:
                file_fd = os.open(parts[-1], file_flags, dir_fd=directory_fd)
            except FileNotFoundError as exc:
                raise StorageNotFound("Storage object was not found.") from exc
            except OSError as exc:
                raise StorageAccessDenied("Storage object cannot be opened safely.") from exc

            info = os.fstat(file_fd)
            if not stat.S_ISREG(info.st_mode):
                raise StorageAccessDenied("Storage object must be a regular file.")
            stream = os.fdopen(file_fd, "rb")
            file_fd = None
            try:
                yield stream
            finally:
                stream.close()
        finally:
            if file_fd is not None:
                os.close(file_fd)
            os.close(directory_fd)

    def stat(self, locator: str) -> StorageObjectStat:
        """Return object metadata without returning or buffering its bytes."""
        with self._open_object(locator) as stream:
            info = os.fstat(stream.fileno())
            return StorageObjectStat(
                size_bytes=info.st_size,
                is_regular_file=stat.S_ISREG(info.st_mode),
            )

    @contextmanager
    def open_read(self, locator: str) -> Iterator[BinaryIO]:
        """Open one object as a binary stream; caller owns the context lifetime."""
        with self._open_object(locator) as stream:
            yield stream
