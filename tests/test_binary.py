import struct

import pytest

from mcp_toolkit.binary import architectures

X86_64, ARM64 = 0x01000007, 0x0100000C


def thin(cputype, subtype=0, order="<", magic=0xFEEDFACF):
    return struct.pack(order + "III", magic, cputype, subtype) + bytes(20)


def universal(*slices, wide=False):
    header = struct.pack(">II", 0xCAFEBABF if wide else 0xCAFEBABE, len(slices))
    for cputype, subtype in slices:
        if wide:
            header += struct.pack(">IIQQII", cputype, subtype, 0, 0, 14, 0)
        else:
            header += struct.pack(">IIIII", cputype, subtype, 0, 0, 14)
    return header


def elf(machine, little=True):
    order = "<" if little else ">"
    ident = b"\x7fELF" + bytes([2, 1 if little else 2]) + bytes(10)
    return ident + struct.pack(order + "HH", 2, machine)


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (thin(ARM64), ["arm64"]),
        (thin(ARM64, 0x80000002), ["arm64e"]),
        (thin(X86_64), ["x86_64"]),
        (thin(7, magic=0xFEEDFACE), ["i386"]),
        (thin(0x12, order=">", magic=0xFEEDFACE), ["ppc"]),
        (universal((X86_64, 3), (ARM64, 0x80000002)), ["x86_64", "arm64e"]),
        (universal((X86_64, 3), (ARM64, 0), wide=True), ["x86_64", "arm64"]),
        (universal((X86_64, 3), (ARM64, 0x80000002), (ARM64, 0x8000000C)), ["x86_64", "arm64e"]),
        (elf(183), ["arm64"]),
        (elf(62), ["x86_64"]),
        (elf(21, little=False), ["machine 21"]),
    ],
)
def test_architectures(header, expected):
    assert architectures(header) == expected


@pytest.mark.parametrize(
    "header",
    [
        b"#!/bin/sh\necho hi\n",
        b"",
        # A Java class file: same magic as a universal binary, major version 52.
        b"\xca\xfe\xba\xbe\x00\x00\x00\x34" + bytes(32),
        # A universal header that claims more slices than it holds.
        struct.pack(">II", 0xCAFEBABE, 3) + bytes(20),
        # Truncated right after the magic number.
        b"\xca\xfe\xba\xbe\x00",
    ],
)
def test_rejects_anything_else(header):
    with pytest.raises(ValueError):
        architectures(header)
