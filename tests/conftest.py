import pytest


@pytest.fixture
def bin_dir(tmp_path, monkeypatch):
    """An empty directory that is the whole PATH."""
    path = tmp_path / "bin"
    path.mkdir()
    monkeypatch.setenv("PATH", str(path))
    return path


@pytest.fixture
def make_tool(bin_dir):
    """Write an executable shell script, by default into the PATH directory."""

    def make(name, body="", directory=bin_dir):
        directory.mkdir(exist_ok=True)
        tool = directory / name
        tool.write_text(f"#!/bin/sh\n{body}\n")
        tool.chmod(0o755)
        return str(tool)

    return make
