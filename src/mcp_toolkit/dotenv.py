"""Key names in dotenv files. Values are skipped, never stored."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from . import files

ASSIGNMENT = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
# Base64 data that spans lines without quotes, such as a PEM key, can end in a line that looks
# like `NAME=` (`=` is padding). Such a line is no key when it follows a long line of base64, or
# when the name is in mixed case: keys without an underscore and a value rarely are.
BASE64_LINE = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")
BASE64_END = re.compile(r"[A-Za-z0-9]+={1,2}")
MIXED_CASE = re.compile(r"(?=.*[a-z])(?=.*[A-Z])")
QUOTES = "\"'`"
# Other files, such as keys and certificates, are never read: their lines can look like `NAME=`.
NAMES = (".env", ".env.*", "*.env")
MAX_BYTES = 1024 * 1024
MAX_PROBLEMS = 20


@dataclass
class EnvKeys:
    keys: set[str] = field(default_factory=set)
    problems: list[tuple[int, str]] = field(default_factory=list)  # the first MAX_PROBLEMS
    problem_count: int = 0
    assignments: int = 0
    invalid: int = 0

    def problem(self, line: int, text: str) -> None:
        self.problem_count += 1
        if len(self.problems) < MAX_PROBLEMS:
            self.problems.append((line, text))


def closing_quote(text: str, quote: str) -> int:
    """Index of the quote that ends a value in `text`, or -1. Backslash escapes apply in "..."."""
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == "\\" and quote == '"':
            escaped = True
        elif char == quote:
            return index
    return -1


def parse(text: str) -> EnvKeys:
    """Key names, and the line numbers of anything odd."""
    env = EnvKeys()
    # Split on newlines only: splitlines() would also split on form feeds and U+2028.
    lines = enumerate(text.split("\n"), 1)
    after_base64 = False
    for number, line in lines:
        if not (stripped := line.strip()) or stripped.startswith("#"):
            continue
        if not (match := ASSIGNMENT.match(line)):
            env.invalid += 1
            env.problem(number, "not a KEY=value line")
            after_base64 = bool(BASE64_LINE.fullmatch(stripped))
            continue
        ends_base64 = BASE64_END.fullmatch(stripped) and (
            after_base64 or MIXED_CASE.match(stripped)
        )
        after_base64 = False
        if ends_base64:
            env.problem(number, "looks like the end of base64 data, not a key")
            continue
        env.assignments += 1
        if (key := match.group(1)) in env.keys:
            env.problem(number, f"duplicate key {key}")
        env.keys.add(key)
        value = line[match.end() :].lstrip()
        if not value or value[0] not in QUOTES:
            continue
        # A quoted value may span lines; its continuation lines are part of the value.
        quote, rest, end_line = value[0], value[1:], number
        while (end := closing_quote(rest, quote)) < 0:
            next_line = next(lines, None)
            if next_line is None:
                env.problem(number, f"{quote} quote is never closed")
                break
            end_line, rest = next_line
        else:
            after = rest[end + 1 :].strip()
            if after and not after.startswith("#"):
                env.problem(end_line, "unexpected text after a closing quote")
    return env


def load(path: str, roots: Sequence[Path]) -> EnvKeys:
    data = files.read(path, roots, MAX_BYTES + 1, NAMES)
    if len(data) > MAX_BYTES:
        # Parsing only the start could report keys as missing that are really there.
        raise ToolError(f"{path} is larger than 1 MiB")
    try:
        env = parse(data.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise ToolError(f"{path} is not UTF-8 text") from None
    if env.invalid > env.assignments:
        raise ToolError(f"{path} is not a dotenv file: most of its lines are not KEY=value")
    return env
