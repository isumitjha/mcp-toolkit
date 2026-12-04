import json
import os
import platform
import struct
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters

from mcp_toolkit import files
from mcp_toolkit.server import create_server, main

SECRET = "s3cr3t-value-that-must-never-leave"
# Made-up key material. Lines like the last base64 one, `=` padding included, look like `NAME=`.
BASE64_SECRET = "q9ZsT4bXw2LmN8vKp3RtY6uHj1GfD5sAeC7xWz0oIkU="
PEM = [
    "-----BEGIN " + "PRIVATE KEY-----",
    "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQDf3uQx7Rz2Kp8W",
    "Lm4Vn9sT2bXc5YhJ0aQe1RtUo6PiZg3Dk7FwNyA8BvCxEh4MjSl9GrKt2Hq0WpOz",
    "Tb7Yc2Lk9Qx4Vr0Hs6Jw3Np8Gm1Fe5Da==",
    "-----END " + "PRIVATE KEY-----",
]


async def call(tool, arguments=None, roots=(), tools=()):
    async with Client(create_server(roots, tools)) as client:
        return await client.call_tool(tool, arguments or {})


def text_of(result):
    return "".join(block.text for block in result.content)


@pytest.fixture
def fake_lsof(make_tool, tmp_path):
    """A stand-in lsof that records the arguments of every call.

    A listener query prints `stdout` and `stderr` and exits with `code`; a working directory
    query (`-a -p PIDS -d cwd`) prints `cwd`.
    """

    def install(stdout="", code=0, stderr="", cwd=""):
        for name, text in (("out", stdout), ("err", stderr), ("cwd", cwd)):
            (tmp_path / name).write_text(text)
        calls = tmp_path / "calls"
        make_tool(
            "lsof",
            f"printf '%s ' \"$@\" >> '{calls}'\necho >> '{calls}'\n"
            f"if [ \"$2\" = -p ]; then /bin/cat '{tmp_path}/cwd'; exit 0; fi\n"
            f"/bin/cat '{tmp_path}/out'\n/bin/cat '{tmp_path}/err' >&2\nexit {code}",
        )
        return lambda: (
            [line.split() for line in calls.read_text().splitlines()] if calls.exists() else []
        )

    return install


@pytest.mark.anyio
async def test_every_tool_is_read_only_and_returns_structured_output():
    async with Client(create_server([])) as client:
        tools = (await client.list_tools()).tools
    assert [tool.name for tool in tools] == [
        "check_tools",
        "find_port_listeners",
        "compare_env_keys",
        "check_binary_architecture",
    ]
    for tool in tools:
        assert tool.annotations and tool.annotations.read_only_hint is True
        assert tool.annotations.open_world_hint is False
        assert tool.output_schema and tool.description


@pytest.mark.anyio
async def test_check_tools_reports_versions_shadowed_copies_and_path_problems(
    tmp_path, make_tool, bin_dir, monkeypatch
):
    git = make_tool("git", "echo 'git version 9.9\x1b[31m'\necho second line")
    other = make_tool("git", "echo 'git version 1.0'", directory=tmp_path / "other")
    make_tool("node", "exit 1")
    monkeypatch.setenv("PATH", f"{bin_dir}:{tmp_path / 'other'}:{bin_dir}")
    result = await call("check_tools")
    assert not result.is_error
    report = result.structured_content
    tools = {tool["name"]: tool for tool in report["tools"]}
    assert tools["git"] == {
        "name": "git",
        "path": git,
        "version": "git version 9.9\ufffd[31m",
        "shadowed": [other],
    }
    assert tools["node"]["version"] is None
    assert tools["docker"] == {"name": "docker", "path": None, "version": None, "shadowed": []}
    assert report["path_problems"] == [f"PATH lists {bin_dir} more than once"]


@pytest.mark.anyio
async def test_check_tools_cleans_paths_from_the_system(tmp_path, make_tool, monkeypatch):
    first = make_tool("git", "echo 'git version 9.9'", directory=tmp_path / "a\x1b[2J")
    second = make_tool("git", "echo 'git version 1.0'", directory=tmp_path / "b\x1b[2J")
    missing = str(tmp_path / "c\x1b[2J")
    monkeypatch.setenv(
        "PATH", os.pathsep.join([str(Path(first).parent), str(Path(second).parent), missing])
    )
    report = (await call("check_tools")).structured_content
    assert report["tools"][0] == {
        "name": "git",
        "path": first.replace("\x1b", "\ufffd"),
        "version": "git version 9.9",
        "shadowed": [second.replace("\x1b", "\ufffd")],
    }
    assert report["path_problems"] == [
        "PATH entry does not exist: " + missing.replace("\x1b", "\ufffd")
    ]


@pytest.mark.anyio
async def test_check_tools_reports_tools_added_with_the_tool_option(make_tool):
    cargo = make_tool("cargo", "echo 'cargo 1.90.0'")
    result = await call("check_tools", tools=["cargo", "git", "cargo"])
    names = [tool["name"] for tool in result.structured_content["tools"]]
    assert names == ["git", "python3", "pip3", "node", "npm", "uv", "docker", "cargo"]
    assert result.structured_content["tools"][-1] == {
        "name": "cargo",
        "path": cargo,
        "version": "cargo 1.90.0",
        "shadowed": [],
    }


@pytest.mark.anyio
async def test_find_port_listeners_runs_lsof_with_fixed_arguments(fake_lsof):
    lsof_calls = fake_lsof(
        "p812\ncpost\x1b]0;gres\nLalice\nf7\nPTCP\nn127.0.0.1:5432\n",
        cwd="p812\nfcwd\nn/srv/db\x1b[0m\n",
    )
    result = await call("find_port_listeners", {"port": 5432})
    assert result.structured_content == {
        "listeners": [
            {
                "command": "post\ufffd]0;gres",
                "pid": 812,
                "user": "alice",
                "protocol": "TCP",
                "address": "127.0.0.1:5432",
                "cwd": "/srv/db\ufffd[0m",
            }
        ]
    }
    assert lsof_calls() == [
        ["-nP", "-iTCP:5432", "-sTCP:LISTEN", "-FpcLPn"],
        ["-a", "-p", "812", "-d", "cwd", "-Fn"],
    ]
    await call("find_port_listeners")
    assert lsof_calls()[2] == ["-nP", "-iTCP", "-sTCP:LISTEN", "-FpcLPn"]


@pytest.mark.anyio
async def test_find_port_listeners_asks_once_for_every_working_directory(fake_lsof):
    lsof_calls = fake_lsof(
        "p812\ncpostgres\nLalice\nf7\nPTCP\nn127.0.0.1:5432\nf8\nPTCP\nn[::1]:5432\n"
        "p4410\ncnode\nLalice\nf23\nPTCP\nn*:3000\n",
        cwd="p4410\nfcwd\nn/home/me/shop\n",
    )
    result = await call("find_port_listeners")
    listeners = result.structured_content["listeners"]
    assert [(item["pid"], item["cwd"]) for item in listeners] == [
        (812, None),
        (812, None),
        (4410, "/home/me/shop"),
    ]
    assert lsof_calls()[1] == ["-a", "-p", "812,4410", "-d", "cwd", "-Fn"]


@pytest.mark.anyio
async def test_find_port_listeners_reports_nothing_listening(fake_lsof):
    lsof_calls = fake_lsof(code=1)
    result = await call("find_port_listeners", {"port": 8080})
    assert not result.is_error
    assert result.structured_content == {"listeners": []}
    assert len(lsof_calls()) == 1


@pytest.mark.anyio
async def test_find_port_listeners_reports_lsof_failures(fake_lsof):
    fake_lsof(code=3, stderr="lsof: boom\x07")
    result = await call("find_port_listeners")
    assert result.is_error
    assert text_of(result).endswith("lsof failed: lsof: boom\ufffd")


@pytest.mark.anyio
@pytest.mark.parametrize("port", [0, 65536, "3000; rm -rf /"])
async def test_find_port_listeners_rejects_invalid_ports_before_running_lsof(fake_lsof, port):
    lsof_calls = fake_lsof()
    result = await call("find_port_listeners", {"port": port})
    assert result.is_error
    assert lsof_calls() == []


@pytest.mark.anyio
async def test_lsof_is_never_taken_from_a_relative_path_entry(tmp_path, make_tool, monkeypatch):
    make_tool("lsof", "echo p1", directory=tmp_path / "rel")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "rel")
    result = await call("find_port_listeners")
    assert result.is_error
    assert "lsof was not found in an absolute PATH directory" in text_of(result)


@pytest.mark.anyio
async def test_compare_env_keys_reports_key_names_and_never_values(tmp_path):
    (tmp_path / ".env.example").write_text("A=\nB=\nC=\n")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / ".env").write_text(f"A=1\nC={SECRET}\nD='{SECRET}'\nA=2\n")
    result = await call(
        "compare_env_keys", {"reference": ".env.example", "target": "app/.env"}, [tmp_path]
    )
    assert result.structured_content == {
        "missing": ["B"],
        "extra": ["D"],
        "shared": 2,
        "problems": [{"file": "target", "line": 4, "problem": "duplicate key A"}],
        "problem_count": 1,
    }
    assert SECRET not in text_of(result) + json.dumps(result.structured_content)


@pytest.mark.anyio
async def test_compare_env_keys_stays_inside_the_roots(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / ".env").write_text("A=1\n")
    (root / "escape").symlink_to(tmp_path / "secret.env")
    (tmp_path / "secret.env").write_text(f"{SECRET}=1\n")
    for target in ("../secret.env", "escape", str(tmp_path / "secret.env")):
        result = await call("compare_env_keys", {"reference": ".env", "target": target}, [root])
        assert result.is_error
        assert "outside the allowed roots" in text_of(result)
        assert SECRET not in text_of(result)
    result = await call("compare_env_keys", {"reference": ".env", "target": ".env"})
    assert result.is_error
    assert "started without --root" in text_of(result)


@pytest.mark.anyio
async def test_compare_env_keys_never_returns_any_part_of_a_secret(tmp_path):
    keys, pem = "".join(f"KEY_{n}=\n" for n in range(5)), "\n".join(PEM)
    (tmp_path / ".env.example").write_text(keys)
    (tmp_path / "secret.b64").write_text(BASE64_SECRET + "\n")
    (tmp_path / "key.pem").write_text(pem + "\n")
    (tmp_path / "linked.env").symlink_to(tmp_path / "secret.b64")
    (tmp_path / "cert.env").write_text(pem + "\n")
    (tmp_path / "unquoted.env").write_text(f"{keys}PRIVATE_KEY={pem}\n")
    (tmp_path / "quoted.env").write_text(f'{keys}PRIVATE_KEY="{pem}"\n')
    secrets = [line.rstrip("=") for line in [BASE64_SECRET, *PEM[1:-1]]]
    fragments = {secret[i : i + 8] for secret in secrets for i in range(len(secret) - 7)}
    for target, error in [
        ("secret.b64", "does not have an allowed name"),
        ("key.pem", "does not have an allowed name"),
        ("linked.env", "does not have an allowed name"),
        ("cert.env", "is not a dotenv file"),
        ("unquoted.env", None),
        ("quoted.env", None),
    ]:
        arguments = {"reference": ".env.example", "target": target}
        result = await call("compare_env_keys", arguments, [tmp_path])
        output = text_of(result) + json.dumps(result.structured_content)
        assert not [fragment for fragment in fragments if fragment in output], target
        if error:
            assert result.is_error and error in text_of(result)
        else:
            assert result.structured_content["extra"] == ["PRIVATE_KEY"]


@pytest.mark.anyio
async def test_compare_env_keys_lists_only_the_first_problems(tmp_path):
    (tmp_path / ".env").write_text("A=1\n" * 30)
    result = await call("compare_env_keys", {"reference": ".env", "target": ".env"}, [tmp_path])
    assert len(result.structured_content["problems"]) == 40
    assert result.structured_content["problem_count"] == 58


@pytest.mark.anyio
async def test_compare_env_keys_reports_a_nul_byte_in_a_path(tmp_path):
    result = await call("compare_env_keys", {"reference": "a\0.env", "target": ".env"}, [tmp_path])
    assert result.is_error
    assert "cannot read a\0.env: " in text_of(result)


@pytest.mark.anyio
async def test_a_root_given_through_a_symlink_is_resolved(tmp_path):
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / ".env").write_text("A=1\n")
    (tmp_path / "link").symlink_to(tmp_path / "project")
    target = str(tmp_path / "link" / ".env")
    arguments = {"reference": ".env", "target": target}
    result = await call("compare_env_keys", arguments, [tmp_path / "link"])
    assert not result.is_error, text_of(result)


@pytest.mark.anyio
async def test_check_binary_architecture_reads_headers_inside_the_roots(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    intel = struct.pack("<III", 0xFEEDFACF, 0x01000007, 3) + bytes(20)
    (root / "tool").write_bytes(intel)
    (root / "run.sh").write_text("#!/bin/sh\n")
    (tmp_path / "outside").write_bytes(intel)
    result = await call("check_binary_architecture", {"path": "tool"}, [root])
    assert result.structured_content == {"architectures": ["x86_64"], "arm64": False}
    result = await call("check_binary_architecture", {"path": "run.sh"}, [root])
    assert result.is_error
    assert text_of(result).endswith("run.sh: not a Mach-O or ELF binary")
    for path in ("../outside", str(tmp_path / "outside")):
        result = await call("check_binary_architecture", {"path": path}, [root])
        assert result.is_error
        assert "outside the allowed roots" in text_of(result)


@pytest.mark.anyio
async def test_check_binary_architecture_reads_only_the_first_4_kib(tmp_path, monkeypatch):
    header = struct.pack("<III", 0xFEEDFACF, 0x0100000C, 0) + bytes(20)
    (tmp_path / "big").write_bytes(header + bytes(1024 * 1024))
    real_read, sizes = files.read, []

    def measuring_read(*args):
        data = real_read(*args)
        sizes.append(len(data))
        return data

    monkeypatch.setattr(files, "read", measuring_read)
    result = await call("check_binary_architecture", {"path": "big"}, [tmp_path])
    assert result.structured_content == {"architectures": ["arm64"], "arm64": True}
    assert sizes == [4096]


@pytest.mark.anyio
async def test_check_binary_architecture_reads_a_real_interpreter():
    python = Path(sys.executable).resolve()
    result = await call("check_binary_architecture", {"path": python.name}, [python.parent])
    machine = {"aarch64": "arm64"}.get(platform.machine(), platform.machine())
    assert machine in result.structured_content["architectures"]


@pytest.mark.anyio
async def test_console_script_serves_over_stdio_and_keeps_stdin_from_tools(
    tmp_path, make_tool, bin_dir
):
    # Over stdio, a tool that read stdin would hang or swallow the client's messages.
    make_tool("git", 'if read -r line; then echo "read: $line"; else echo "git version 9.9"; fi')
    make_tool("deno", "echo 'deno 2.5.0'")
    (tmp_path / ".env").write_text("A=1\n")
    server = StdioServerParameters(
        command=str(Path(sys.executable).parent / "mcp-toolkit"),
        args=["--root", str(tmp_path), "--tool", "deno"],
        env={"PATH": str(bin_dir)},
    )
    async with Client(server) as client:
        tools = (await client.call_tool("check_tools", {})).structured_content
        env = await client.call_tool("compare_env_keys", {"reference": ".env", "target": ".env"})
    assert tools and tools["tools"][0]["version"] == "git version 9.9"
    assert tools["tools"][-1]["version"] == "deno 2.5.0"
    assert env.structured_content == {
        "missing": [],
        "extra": [],
        "shared": 1,
        "problems": [],
        "problem_count": 0,
    }


def test_main_refuses_a_root_that_is_not_a_directory(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--root", str(tmp_path / "missing")])
    assert exc.value.code == 2
    assert "is not a directory" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["../tools/evil", "bin/evil", ""])
def test_main_accepts_only_command_names_for_tool(name, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--tool", name])
    assert exc.value.code == 2
    assert "is not a command name" in capsys.readouterr().err
