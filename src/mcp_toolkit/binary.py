"""CPU architectures from Mach-O and ELF headers. Binaries are read, never run."""

import struct

HEADER_BYTES = 4096

# <mach/machine.h>
CPU_ARCH_ABI64 = 0x01000000
CPU_SUBTYPE_MASK = 0xFF000000
CPU_SUBTYPE_PTRAUTH_ABI = 0x80000000
MACHO_CPUS = {
    7: "i386",
    7 | CPU_ARCH_ABI64: "x86_64",
    12: "arm",
    12 | CPU_ARCH_ABI64: "arm64",
    12 | 0x02000000: "arm64_32",
    18: "ppc",
    18 | CPU_ARCH_ABI64: "ppc64",
}
# <elf.h> e_machine
ELF_MACHINES = {3: "i386", 40: "arm", 62: "x86_64", 183: "arm64", 243: "riscv"}
APPLE_SILICON = {"arm64", "arm64e"}


def macho_arch(cputype: int, cpusubtype: int) -> str:
    name = MACHO_CPUS.get(cputype, f"cpu {cputype:#x}")
    # arm64e is subtype 2; newer arm64e variants carry only the pointer-auth ABI flag.
    if name == "arm64" and (
        cpusubtype & ~CPU_SUBTYPE_MASK == 2 or cpusubtype & CPU_SUBTYPE_PTRAUTH_ABI
    ):
        return "arm64e"
    return name


def architectures(header: bytes) -> list[str]:
    """Architectures in a Mach-O (thin or universal) or ELF header; ValueError for anything else."""
    magic = header[:4]
    if magic in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf") and len(header) >= 8:
        (count,) = struct.unpack_from(">I", header, 4)
        # Java class files share the universal magic; their "count" is a version number >= 45.
        if 0 < count < 20:
            size = 20 if magic[3] == 0xBE else 32
            if len(header) < 8 + count * size:
                raise ValueError("truncated universal header")
            slices = (struct.unpack_from(">II", header, 8 + i * size) for i in range(count))
            return list(dict.fromkeys(macho_arch(*cpu) for cpu in slices))
    for order in ("<", ">"):
        if len(header) >= 12 and struct.unpack_from(order + "I", header)[0] in (
            0xFEEDFACE,
            0xFEEDFACF,
        ):
            return [macho_arch(*struct.unpack_from(order + "II", header, 4))]
    if magic == b"\x7fELF" and len(header) >= 20:
        order = "<" if header[5] == 1 else ">"
        (machine,) = struct.unpack_from(order + "H", header, 18)
        return [ELF_MACHINES.get(machine, f"machine {machine}")]
    raise ValueError("not a Mach-O or ELF binary")
