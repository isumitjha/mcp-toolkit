"""Tool results. Every string that comes from the system is a `Text`, which `clean` sanitises."""

import unicodedata
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def clean(text: str) -> str:
    """Replace control and format characters, such as terminal escapes and bidi overrides."""
    # Cs: undecodable bytes in file names and PATH arrive as lone surrogates.
    return "".join("\ufffd" if unicodedata.category(c) in ("Cc", "Cf", "Cs") else c for c in text)


Text = Annotated[str, AfterValidator(clean)]


class ToolStatus(BaseModel):
    name: str
    path: Text | None = Field(description="Where the name resolves on PATH; null if not found")
    version: Text | None = Field(description="First line of `--version`; null if that failed")
    shadowed: list[Text] = Field(description="Other copies further down PATH that `path` hides")


class ToolsReport(BaseModel):
    tools: list[ToolStatus]
    path_problems: list[Text] = Field(description="Duplicate, missing, empty or relative entries")


class Listener(BaseModel):
    # `cwd` is set after parsing; validating it on assignment cleans it like the other fields.
    model_config = ConfigDict(validate_assignment=True)

    command: Text
    pid: int
    user: Text
    protocol: Text
    address: Text = Field(description="Listening address and port, such as 127.0.0.1:5432")
    cwd: Text | None = Field(
        default=None, description="Working directory of the process; null if it is not shown"
    )


class PortListeners(BaseModel):
    listeners: list[Listener]


class BinaryArchitecture(BaseModel):
    architectures: list[str] = Field(
        description="Each architecture once, in slice order for a universal binary"
    )
    arm64: bool = Field(description="True if any slice runs natively on Apple Silicon")


class EnvFileProblem(BaseModel):
    file: Literal["reference", "target"]
    line: int
    problem: str


class EnvKeyDiff(BaseModel):
    missing: list[str] = Field(description="Keys in the reference that the target lacks")
    extra: list[str] = Field(description="Keys in the target that the reference lacks")
    shared: int = Field(description="How many keys both files have")
    problems: list[EnvFileProblem] = Field(description="The first 20 problems of each file")
    problem_count: int = Field(description="How many problems the two files have in all")
