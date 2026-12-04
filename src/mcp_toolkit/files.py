"""Reading files, only inside the directories the server was started with (--root)."""

import os
import stat
from collections.abc import Sequence
from fnmatch import fnmatchcase
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError


def open_directory(root: Path, names: Sequence[str]) -> int:
    """Open the directory root/names[0]/names[1]/..., refusing a symlink at every step."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    for name in names:
        try:
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        finally:
            os.close(fd)
        fd = child
    return fd


def read(path: str, roots: Sequence[Path], size: int, names: Sequence[str] = ("*",)) -> bytes:
    """Up to `size` bytes of the regular file at `path`, which must be inside one of `roots`.

    A relative path starts at the first root. Symlinks and `..` are resolved before the check,
    so neither can lead outside the roots. The resolved file name must match one of the glob
    patterns in `names`.
    """
    if not roots:
        raise ToolError("file access is disabled: the server was started without --root")
    try:
        resolved = (roots[0] / path).resolve()
    except ValueError as exc:  # a NUL byte in the path
        raise ToolError(f"cannot read {path}: {exc}") from None
    root = next((root for root in roots if resolved.is_relative_to(root)), None)
    if root is None:
        raise ToolError(f"{path} is outside the allowed roots: {', '.join(map(str, roots))}")
    *directories, name = resolved.relative_to(root).parts or (".",)
    if not any(fnmatchcase(name, pattern) for pattern in names):
        raise ToolError(f"{path} does not have an allowed name: {', '.join(names)}")
    try:
        # The resolved path is opened step by step from the root, following no symlinks: one put
        # in place of a directory or of the file after the check makes the read fail.
        directory = open_directory(root, directories)
        try:
            # Checked before opening, because opening a FIFO or device can have side effects.
            if not stat.S_ISREG(os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode):
                raise ToolError(f"{path} is not a regular file")
            # O_NONBLOCK: a FIFO swapped in after the check would otherwise wait for a writer.
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        finally:
            os.close(directory)
    except OSError as exc:
        raise ToolError(f"cannot read {path}: {exc.strerror}") from exc
    try:
        # Checked again on the open file, in case it was swapped for a device or FIFO in between.
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ToolError(f"{path} is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as file:
            return file.read(size)
    finally:
        os.close(fd)
