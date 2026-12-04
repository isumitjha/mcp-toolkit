"""Developer tools on PATH and processes listening on TCP ports, without changing anything."""

import os
import selectors
import shutil
import subprocess
import time
from collections.abc import Sequence

from mcp.server.mcpserver.exceptions import ToolError

from .models import Listener, ToolsReport, ToolStatus, clean

TOOLS = ("git", "python3", "pip3", "node", "npm", "uv", "docker")
VERSION_BYTES = 8192


def absolute_path() -> str:
    """PATH without relative entries, so nothing is ever run from the current directory."""
    entries = os.environ.get("PATH", "").split(os.pathsep)
    return os.pathsep.join(entry for entry in entries if os.path.isabs(entry))


def run(
    command: list[str], timeout: float, limit: int = 1024 * 1024
) -> subprocess.CompletedProcess[str]:
    """Run `command` without stdin, with only the absolute PATH entries.

    A command that runs longer than `timeout` seconds or prints more than `limit` bytes to
    stdout or stderr is killed, and TimeoutExpired or SubprocessError is raised.
    """
    process = subprocess.Popen(
        command,
        # Over stdio, this process's stdin carries the MCP messages: a child must never read it.
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        # Scripts such as npm find their interpreter through PATH, so they get the safe PATH too.
        env={**os.environ, "PATH": absolute_path()},
    )
    assert process.stdout and process.stderr
    output = {process.stdout.fileno(): b"", process.stderr.fileno(): b""}
    deadline = time.monotonic() + timeout
    with process, selectors.DefaultSelector() as selector:
        for fd in output:
            selector.register(fd, selectors.EVENT_READ)
        try:
            while selector.get_map():
                if (left := deadline - time.monotonic()) <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                for key, _ in selector.select(left):
                    chunk = os.read(key.fd, 4096)
                    output[key.fd] += chunk
                    if not chunk:
                        selector.unregister(key.fd)
                    elif len(output[key.fd]) > limit:
                        raise subprocess.SubprocessError(f"more than {limit} bytes of output")
            process.wait(deadline - time.monotonic())
        finally:
            process.kill()  # does nothing once the process has exited
    stdout, stderr = (data.decode(errors="replace") for data in output.values())
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def first_line(*command: str) -> str | None:
    """The first line a short, read-only command prints, or None if it fails."""
    try:
        result = run(list(command), timeout=5, limit=VERSION_BYTES)
    except (OSError, subprocess.SubprocessError):
        return None
    output = (result.stdout or result.stderr).strip()
    return output.splitlines()[0] if result.returncode == 0 and output else None


def find_all(tool: str, path: str) -> list[str]:
    """Every distinct executable named `tool` in the absolute entries of `path`, in order."""
    found, seen = [], set()
    for entry in path.split(os.pathsep):
        if not os.path.isabs(entry):
            continue
        hit = shutil.which(tool, path=entry)
        if hit and (real := os.path.realpath(hit)) not in seen:
            seen.add(real)
            found.append(hit)
    return found


def path_problems(path: str) -> list[str]:
    problems, seen = [], set()
    for entry in path.split(os.pathsep):
        if not entry:
            problems.append("PATH has an empty entry, which means the current directory")
        elif not os.path.isabs(entry):
            problems.append(f"PATH entry is relative to the current directory: {entry}")
        elif entry in seen:
            problems.append(f"PATH lists {entry} more than once")
        elif not os.path.isdir(entry):
            problems.append(f"PATH entry does not exist: {entry}")
        seen.add(entry)
    return problems


def check_tools(names: Sequence[str]) -> ToolsReport:
    path = os.environ.get("PATH", "")
    tools = []
    for name in names:
        hits = find_all(name, path)
        tools.append(
            ToolStatus(
                name=name,
                path=hits[0] if hits else None,
                version=first_line(hits[0], "--version") if hits else None,
                shadowed=hits[1:],
            )
        )
    return ToolsReport(tools=tools, path_problems=path_problems(path))


def lsof_command(lsof: str, port: int | None) -> list[str]:
    # -n/-P skip DNS and service-name lookups; -F prints one field per line for parsing.
    return [lsof, "-nP", f"-iTCP:{port}" if port else "-iTCP", "-sTCP:LISTEN", "-FpcLPn"]


def parse_listeners(output: str) -> list[Listener]:
    """Parse `lsof -F` output: a `p` line starts a process, an `f` line one of its files."""
    found: dict[tuple[str, int, str, str, str], None] = {}  # a socket can be on several fds
    process: dict[str, str] = {}
    file: dict[str, str] = {}

    def flush() -> None:
        if "p" in process and "n" in file:
            pid = int(process["p"])
            row = (process.get("c", "?"), pid, process.get("L", "?"), file.get("P", "?"), file["n"])
            found[row] = None

    for line in output.splitlines():
        field, value = line[:1], line[1:]
        if field in ("p", "f"):
            flush()
            file = {}
            if field == "p":
                process = {"p": value}
        elif field in ("c", "L"):
            process[field] = value
        elif field:
            file[field] = value
    flush()
    return [
        Listener(command=command, pid=pid, user=user, protocol=protocol, address=address)
        for command, pid, user, protocol, address in found
    ]


def working_directories(lsof: str, pids: list[int]) -> dict[int, str]:
    """The working directory of each process in `pids` that lsof can see."""
    command = [lsof, "-a", "-p", ",".join(map(str, pids)), "-d", "cwd", "-Fn"]
    try:
        # lsof exits 1 if any process could not be read, but still prints the others.
        output = run(command, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    found, pid = {}, None
    for line in output.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            found[pid] = line[1:]
    return found


def find_listeners(port: int | None) -> list[Listener]:
    lsof = shutil.which("lsof", path=absolute_path())
    if not lsof:
        raise ToolError("lsof was not found in an absolute PATH directory")
    try:
        result = run(lsof_command(lsof, port), timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ToolError(clean(f"could not run lsof: {exc}")) from exc
    # lsof exits 1 when nothing matches; anything else is a real failure.
    if result.returncode not in (0, 1):
        raise ToolError(clean(f"lsof failed: {result.stderr.strip()}"))
    listeners = parse_listeners(result.stdout)
    if listeners:
        cwds = working_directories(lsof, sorted({listener.pid for listener in listeners}))
        for listener in listeners:
            listener.cwd = cwds.get(listener.pid)
    return listeners
