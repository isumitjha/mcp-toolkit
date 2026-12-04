import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_toolkit import files
from mcp_toolkit.dotenv import MAX_BYTES, load, parse

SECRET = "s3cr3t-value-that-must-never-leave"


def test_parse_collects_keys_only():
    env = parse(f"# comment\n\nexport A={SECRET}\n  B = 'x'\nC=\n")
    assert env.keys == {"A", "B", "C"}
    assert env.problems == []
    assert SECRET not in repr(env)


def test_parse_reports_duplicates_and_invalid_lines_by_number():
    env = parse(f"A=1\nnot an assignment {SECRET}\nA=2\n1BAD=x\n")
    assert env.keys == {"A"}
    assert env.problems == [
        (2, "not a KEY=value line"),
        (3, "duplicate key A"),
        (4, "not a KEY=value line"),
    ]
    assert SECRET not in repr(env)


def test_quoted_values_spanning_lines_are_not_parsed_as_keys():
    # The last line of base64 data often ends in "==", which looks like `NAME=` on its own.
    text = 'CERT="-----BEGIN DATA-----\nq9ZsT4abcdQ==\n-----END DATA-----"\nNEXT=1\n'
    text += 'SCRIPT=`echo one\nFAKE=1`\nQUOTED="say \\"hi\\"\nLATE=2"\n'
    env = parse(text)
    assert env.keys == {"CERT", "NEXT", "SCRIPT", "QUOTED"}
    assert env.problems == []


def test_base64_data_spanning_lines_without_quotes_gives_no_keys():
    # Made-up base64 data. Its last line ends in `=` padding, so it looks like `NAME=`.
    line = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQDf3uQx7Rz2Kp8W"
    text = f"A=1\nKEY=-----BEGIN DATA-----\n{line}\nNS0=\n-----END DATA-----\n"
    text += f"WRAPPED={line}\nq9ZsT4abcdQ==\nPORT=\nhttp_proxy=\nNODE_ENV==\n"
    env = parse(text)
    assert env.keys == {"A", "KEY", "WRAPPED", "PORT", "http_proxy", "NODE_ENV"}
    assert env.problems == [
        (3, "not a KEY=value line"),
        (4, "looks like the end of base64 data, not a key"),
        (5, "not a KEY=value line"),
        (7, "looks like the end of base64 data, not a key"),
    ]


def test_only_the_first_problems_are_kept_but_all_are_counted():
    env = parse("A=1\n" * 50)
    assert env.problems == [(line, "duplicate key A") for line in range(2, 22)]
    assert env.problem_count == 49


def test_unclosed_quotes_and_trailing_text_are_reported():
    env = parse(f'A="ok" # comment\nB="oops\nC=2\nD="3"\nE="{SECRET}\nF=1\n')
    assert env.keys == {"A", "B", "E"}
    assert env.problems == [
        (4, "unexpected text after a closing quote"),
        (5, '" quote is never closed'),
    ]


def test_line_numbers_count_newlines_only():
    env = parse("A=x\u2028y\fz\nA=2\n")
    assert env.problems == [(2, "duplicate key A")]


def test_load_strips_a_byte_order_mark(tmp_path):
    (tmp_path / "bom.env").write_bytes(b"\xef\xbb\xbfA=1\n")
    assert load("bom.env", [tmp_path]).keys == {"A"}


def test_load_refuses_files_it_cannot_parse_completely(tmp_path):
    (tmp_path / "big.env").write_bytes(b"A=1\n" + b"#" * MAX_BYTES)
    (tmp_path / "latin1.env").write_bytes(b"A=caf\xe9\n")
    with pytest.raises(ToolError, match="larger than 1 MiB"):
        load("big.env", [tmp_path])
    with pytest.raises(ToolError, match="not UTF-8 text"):
        load("latin1.env", [tmp_path])


def test_load_reads_at_most_one_byte_more_than_it_accepts(tmp_path, monkeypatch):
    (tmp_path / "huge.env").write_bytes(b"A=1\n" * MAX_BYTES)
    real_read, sizes = files.read, []

    def measuring_read(*args):
        data = real_read(*args)
        sizes.append(len(data))
        return data

    monkeypatch.setattr(files, "read", measuring_read)
    with pytest.raises(ToolError, match="larger than 1 MiB"):
        load("huge.env", [tmp_path])
    assert sizes == [MAX_BYTES + 1]


def test_load_reads_only_dotenv_files(tmp_path):
    for name in (".env", ".env.local", ".env.example", "prod.env"):
        (tmp_path / name).write_text("A=1\n")
        assert load(name, [tmp_path]).keys == {"A"}
    (tmp_path / "secret.b64").write_text("q9ZsT4bXw2LmN8vKp3RtY6uHj1GfD5sAeC7xWz0oIkU=\n")
    (tmp_path / "linked.env").symlink_to(tmp_path / "secret.b64")
    for name in ("secret.b64", "linked.env", "env", "app.env.bak"):
        with pytest.raises(ToolError, match="does not have an allowed name"):
            load(name, [tmp_path])


def test_load_refuses_files_that_are_mostly_not_assignments(tmp_path):
    (tmp_path / "notes.env").write_text("TODO=1\nrotate the keys\nask ops first\n")
    (tmp_path / "junk.env").write_bytes(b"x\n" * (MAX_BYTES // 2))
    (tmp_path / "half.env").write_text("A=1\nnot an assignment\n")
    for name in ("notes.env", "junk.env"):
        with pytest.raises(ToolError, match="not a dotenv file: most of its lines are not KEY="):
            load(name, [tmp_path])
    assert load("half.env", [tmp_path]).keys == {"A"}
