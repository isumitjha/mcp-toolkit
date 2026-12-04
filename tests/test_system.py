import os
import subprocess
import sys
import time

import pytest

from mcp_toolkit.models import Listener, clean
from mcp_toolkit.system import (
    find_all,
    first_line,
    lsof_command,
    parse_listeners,
    path_problems,
    run,
)

# Field output as printed by `lsof -nP -iTCP -sTCP:LISTEN -FpcLPn`.
SAMPLE = """p812
cpostgres
Lalice
f7
PTCP
n127.0.0.1:5432
f8
PTCP
n[::1]:5432
p4410
cnode
Lalice
f23
PTCP
n*:3000
f24
PTCP
n*:3000
p4411
cnode
Lalice
f19
n*:3000
PTCP
"""


def test_parse_listeners_groups_files_under_their_process():
    assert parse_listeners(SAMPLE) == [
        Listener(
            command="postgres", pid=812, user="alice", protocol="TCP", address="127.0.0.1:5432"
        ),
        Listener(command="postgres", pid=812, user="alice", protocol="TCP", address="[::1]:5432"),
        Listener(command="node", pid=4410, user="alice", protocol="TCP", address="*:3000"),
        Listener(command="node", pid=4411, user="alice", protocol="TCP", address="*:3000"),
    ]


def test_parse_listeners_cleans_every_field_from_lsof():
    (listener,) = parse_listeners("p7\ncno\x1bde\nLal\x1bice\nf3\nPT\x1bCP\nn*:30\x1b00\n")
    fields = (listener.command, listener.user, listener.protocol, listener.address)
    assert fields == ("no\ufffdde", "al\ufffdice", "T\ufffdCP", "*:30\ufffd00")


def test_parse_listeners_handles_empty_and_partial_output():
    assert parse_listeners("") == []
    assert parse_listeners("p1\ncinit\n") == []


def test_lsof_command_never_resolves_names():
    assert lsof_command("/usr/sbin/lsof", 8080) == [
        "/usr/sbin/lsof",
        "-nP",
        "-iTCP:8080",
        "-sTCP:LISTEN",
        "-FpcLPn",
    ]
    assert lsof_command("/usr/sbin/lsof", None)[2] == "-iTCP"


def test_clean_replaces_control_and_format_characters():
    assert (
        clean("ok\x1b[2J\r\n\u202eevil\udcff\x7f")
        == "ok\ufffd[2J\ufffd\ufffd\ufffdevil\ufffd\ufffd"
    )
    assert clean("café ✓ 東京") == "café ✓ 東京"


def test_find_all_reports_shadowed_copies_in_path_order(tmp_path, make_tool):
    first = make_tool("git", directory=tmp_path / "a")
    second = make_tool("git", directory=tmp_path / "b")
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "git").symlink_to(first)
    path = os.pathsep.join(str(tmp_path / d) for d in "abc")
    assert find_all("git", path) == [first, second]


def test_find_all_never_uses_relative_path_entries(tmp_path, make_tool, monkeypatch):
    make_tool("git", directory=tmp_path / "rel")
    monkeypatch.chdir(tmp_path)
    assert find_all("git", os.pathsep.join(["rel", ""])) == []


def test_path_problems(tmp_path):
    existing = str(tmp_path)
    path = os.pathsep.join([existing, "", existing, str(tmp_path / "missing"), "."])
    assert path_problems(path) == [
        "PATH has an empty entry, which means the current directory",
        f"PATH lists {existing} more than once",
        f"PATH entry does not exist: {tmp_path / 'missing'}",
        "PATH entry is relative to the current directory: .",
    ]
    assert path_problems(existing) == []


def test_first_line_runs_commands_safely(tmp_path):
    python = sys.executable
    assert first_line(python, "-c", "print('tool 1.2\\nmore')") == "tool 1.2"
    assert first_line(python, "-c", "import sys; sys.stderr.write('v9')") == "v9"
    assert first_line(python, "-c", "import sys; print('x'); sys.exit(3)") is None
    assert first_line(python, "-c", "import sys; sys.stdout.buffer.write(b'v\\xff')") == "v\ufffd"
    assert first_line(python, "-c", "import sys; print(sys.stdin.read() or 'eof')") == "eof"
    assert first_line(str(tmp_path / "missing")) is None


@pytest.mark.parametrize(
    "code",
    [
        "import time; time.sleep(10)",
        # Closing its output does not end the wait for the process itself.
        "import os, time; os.close(1); os.close(2); time.sleep(10)",
    ],
)
def test_run_stops_commands_that_take_too_long(code):
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run([sys.executable, "-c", code], timeout=0.5)
    assert time.monotonic() - start < 5


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_first_line_stops_commands_that_print_too_much(stream):
    python = sys.executable
    assert first_line(python, "-c", f"import sys; sys.{stream}.write('v1\\n' + 'x' * 9000)") is None
    # A program that floods its output, like `yes`, is stopped long before the 5-second timeout.
    flood = f"import sys\nwhile True: sys.{stream}.write('y\\n' * 1000)"
    start = time.monotonic()
    assert first_line(python, "-c", flood) is None
    assert time.monotonic() - start < 4


def test_commands_never_see_relative_path_entries(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", os.path.dirname(sys.executable)]))
    seen = first_line(sys.executable, "-c", "import os; print(os.environ['PATH'])")
    assert seen == os.path.dirname(sys.executable)
