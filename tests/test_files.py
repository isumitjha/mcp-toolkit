import os
import threading
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_toolkit.files import read


@pytest.fixture
def root(tmp_path):
    (tmp_path / "root" / "sub").mkdir(parents=True)
    (tmp_path / "root" / ".env").write_text("A=1\n")
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / ".env").write_text("SECRET=1\n")
    return (tmp_path / "root").resolve()


def refusal(path, roots):
    with pytest.raises(ToolError) as exc:
        read(path, roots, 100)
    return str(exc.value)


def test_reads_inside_the_root(root):
    assert read(".env", [root], 100) == b"A=1\n"
    assert read(str(root / ".env"), [root], 100) == b"A=1\n"
    assert read("sub/../.env", [root], 100) == b"A=1\n"


def test_reads_at_most_size_bytes(root):
    assert read(".env", [root], 2) == b"A="


def test_relative_paths_start_at_the_first_root(root, tmp_path):
    other = (tmp_path / "outside").resolve()
    assert read(".env", [other, root], 100) == b"SECRET=1\n"
    assert read(str(root / ".env"), [other, root], 100) == b"A=1\n"


def test_refuses_everything_without_a_root(root):
    assert "without --root" in refusal(str(root / ".env"), [])


@pytest.mark.parametrize(
    "path",
    [
        "../outside/.env",
        "sub/../../outside/.env",
        "/etc/hosts",
        # A sibling whose name starts with the root's name is still outside it.
        "../root-other/.env",
    ],
)
def test_refuses_paths_outside_the_root(root, path):
    (root.parent / "root-other").mkdir()
    (root.parent / "root-other" / ".env").write_text("X=1\n")
    assert "outside the allowed roots" in refusal(path, [root])


def test_refuses_symlinks_that_lead_outside(root):
    (root / "link").symlink_to(root.parent / "outside" / ".env")
    (root / "linked-dir").symlink_to(root.parent / "outside")
    assert "outside the allowed roots" in refusal("link", [root])
    assert "outside the allowed roots" in refusal("linked-dir/.env", [root])


def test_follows_symlinks_that_stay_inside(root):
    (root / "sub" / "link").symlink_to(root / ".env")
    assert read("sub/link", [root], 100) == b"A=1\n"


def test_refuses_a_fifo_without_waiting_for_a_writer(root):
    os.mkfifo(root / "fifo")
    messages = []
    thread = threading.Thread(target=lambda: messages.append(refusal("fifo", [root])), daemon=True)
    thread.start()
    thread.join(timeout=5)
    assert messages == ["fifo is not a regular file"]


def test_refuses_devices_and_directories(root):
    assert refusal("/dev/null", [Path("/dev").resolve()]) == "/dev/null is not a regular file"
    assert refusal("sub", [root]) == "sub is not a regular file"


def test_never_opens_a_fifo_or_a_device(root, monkeypatch):
    # Opening a FIFO would release a writer blocked on it.
    os.mkfifo(root / "fifo")
    opened, real_open = [], os.open

    def recording_open(path, *args, **kwargs):
        opened.append(os.path.basename(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", recording_open)
    assert refusal("fifo", [root]) == "fifo is not a regular file"
    assert refusal("/dev/null", [Path("/dev").resolve()]) == "/dev/null is not a regular file"
    assert "fifo" not in opened and "null" not in opened


def test_a_directory_swapped_for_a_symlink_after_the_check_is_not_followed(root, monkeypatch):
    (root / "sub" / ".env").write_text("A=1\n")
    real_resolve = Path.resolve

    def racing_resolve(self, strict=False):
        resolved = real_resolve(self, strict)
        if resolved == root / "sub" / ".env":
            (root / "sub").rename(root.parent / "moved")
            (root / "sub").symlink_to(root.parent / "outside")
        return resolved

    monkeypatch.setattr(Path, "resolve", racing_resolve)
    assert refusal("sub/.env", [root]).startswith("cannot read sub/.env: ")


@pytest.mark.parametrize("swap", ["symlink", "fifo"])
def test_a_file_swapped_after_the_check_is_not_read(root, monkeypatch, swap):
    real_stat = os.stat

    def racing_stat(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        if path == ".env" and "dir_fd" in kwargs:
            (root / ".env").unlink()
            if swap == "symlink":
                (root / ".env").symlink_to(root.parent / "outside" / ".env")
            else:
                os.mkfifo(root / ".env")
        return result

    monkeypatch.setattr(os, "stat", racing_stat)
    messages = []
    thread = threading.Thread(target=lambda: messages.append(refusal(".env", [root])), daemon=True)
    thread.start()
    thread.join(timeout=5)
    expected = "cannot read .env: " if swap == "symlink" else ".env is not a regular file"
    assert len(messages) == 1 and messages[0].startswith(expected)


def test_reads_only_allowed_names_after_resolving_symlinks(root):
    (root / "id_rsa").write_text("KEY\n")
    (root / "key.env").symlink_to(root / "id_rsa")
    assert read(".env", [root], 100, [".env", "*.env"]) == b"A=1\n"
    for path in ("id_rsa", "key.env", "."):
        with pytest.raises(ToolError, match=r"does not have an allowed name: \.env, \*\.env$"):
            read(path, [root], 100, [".env", "*.env"])


def test_reports_missing_files_without_a_traceback(root):
    assert refusal("missing", [root]) == "cannot read missing: No such file or directory"


def test_reports_a_nul_byte_without_a_traceback(root):
    assert refusal("a\0b", [root]).startswith("cannot read a\0b: ")
