"""The MCP server: read-only tools over stdio."""

import argparse
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import binary, dotenv, files, system
from .models import BinaryArchitecture, EnvFileProblem, EnvKeyDiff, PortListeners, ToolsReport

VERSION = version("isumitjha-mcp-toolkit")
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)


def create_server(roots: Sequence[Path], tools: Sequence[str] = ()) -> MCPServer:
    # Paths are compared after resolving symlinks, so the roots must be resolved too.
    roots = [root.resolve() for root in roots]
    allowed = ", ".join(map(str, roots)) or "none, so the file tools are disabled"
    names = list(dict.fromkeys([*system.TOOLS, *tools]))
    server = MCPServer(
        "mcp-toolkit",
        version=VERSION,
        instructions="Read-only facts about the machine this server runs on. "
        f"Directories the file tools may read: {allowed}.",
    )

    @server.tool(annotations=READ_ONLY)
    def check_tools() -> ToolsReport:
        """Report which git, python3, pip3, node, npm, uv and docker this machine would run.

        Tools the user added with --tool come after those. For each tool: the path its name
        resolves to on PATH, the first line of its `--version` output, and other copies further
        down PATH that the first one hides. Also lists PATH problems: duplicate, missing, empty or
        relative entries. This is the PATH of the server process, which the MCP client set when
        it started the server; a login shell may see a different one. Runs only
        `<tool> --version`, for tools in absolute PATH directories.
        """
        return system.check_tools(names)

    @server.tool(annotations=READ_ONLY)
    def find_port_listeners(
        port: Annotated[
            int | None,
            Field(ge=1, le=65535, description="TCP port to check; omit it to list every port"),
        ] = None,
    ) -> PortListeners:
        """List the processes listening on a local TCP port, or on every TCP port.

        Use it to find what holds a port, for example after an "address already in use" error.
        Each listener has the command name, PID, user, protocol, listening address and the
        process's working directory (cwd), which usually tells which project a dev server was
        started from. The operating system shows other users' processes only to root, so an empty
        list means that no process visible to this user is listening. Nothing is stopped or
        signalled, and command lines are not read.
        """
        return PortListeners(listeners=system.find_listeners(port))

    @server.tool(annotations=READ_ONLY)
    def compare_env_keys(
        reference: Annotated[
            str, Field(description="File that lists every key, e.g. .env.example")
        ],
        target: Annotated[str, Field(description="File to check, e.g. .env")],
    ) -> EnvKeyDiff:
        """Compare the key names of two dotenv files, such as .env.example and .env.

        Returns the keys the target is missing, the keys only the target has, how many keys both
        have, and problems in either file (duplicate keys, lines that are not KEY=value, unclosed
        quotes) by line number, the first 20 of each file. Values are never returned. Both files
        must be named .env, .env.* or *.env and be inside a directory the server was started
        with (--root); a relative path starts at the first of them.
        """
        ref, tgt = dotenv.load(reference, roots), dotenv.load(target, roots)
        return EnvKeyDiff(
            missing=sorted(ref.keys - tgt.keys),
            extra=sorted(tgt.keys - ref.keys),
            shared=len(ref.keys & tgt.keys),
            problems=[
                EnvFileProblem(file=file, line=line, problem=problem)
                for file, env in (("reference", ref), ("target", tgt))
                for line, problem in env.problems
            ],
            problem_count=ref.problem_count + tgt.problem_count,
        )

    @server.tool(annotations=READ_ONLY)
    def check_binary_architecture(
        path: Annotated[str, Field(description="Executable or library file to inspect")],
    ) -> BinaryArchitecture:
        """Report the CPU architectures in a Mach-O or ELF binary, without running it.

        Use it to find out whether a binary runs natively on Apple Silicon (arm64 or arm64e) or
        only under Rosetta (x86_64), or which architecture a Linux binary was built for. A
        universal binary lists each of its architectures once. Only the first 4 KiB are read.
        The file must be inside a directory the server was started with (--root); a relative
        path starts at the first of them.
        """
        try:
            found = binary.architectures(files.read(path, roots, binary.HEADER_BYTES))
        except ValueError as exc:
            raise ToolError(f"{path}: {exc}") from None
        return BinaryArchitecture(
            architectures=found, arm64=not binary.APPLE_SILICON.isdisjoint(found)
        )

    return server


def command_name(value: str) -> str:
    # A name with a slash would be run as a path instead of being looked up on PATH.
    if not value or "/" in value:
        raise argparse.ArgumentTypeError(f"{value!r} is not a command name")
    return value


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="mcp-toolkit",
        description="Run a read-only MCP server over stdio. It changes nothing on this machine.",
    )
    parser.add_argument(
        "--root",
        action="append",
        default=[],
        type=Path,
        metavar="PATH",
        help="a directory the file tools may read (repeatable); without one they read nothing",
    )
    parser.add_argument(
        "--tool",
        action="append",
        default=[],
        type=command_name,
        metavar="NAME",
        help="also report this tool in check_tools (repeatable); it is run with --version",
    )
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)
    # Client configs pass arguments without a shell, so `~` is not expanded for us.
    roots = [root.expanduser() for root in args.root]
    for root in roots:
        if not root.is_dir():
            parser.error(f"--root {root} is not a directory")
    create_server(roots, args.tool).run()
