"""A single minilogue xd program (patch) as raw bytes plus convenient accessors."""

from __future__ import annotations

import base64
import hashlib

PROGRAM_SIZE = 1024  # 8-bit bytes; see TABLE 2 (offsets 0..1023)
NAME_OFFSET, NAME_LEN = 4, 12

ALLOWED_NAME_CHARS = set(" !#$%&'()*,-./:?") | set("0123456789") | {
    chr(c) for c in range(ord("A"), ord("Z") + 1)
} | {chr(c) for c in range(ord("a"), ord("z") + 1)}


class Program:
    __slots__ = ("data",)

    def __init__(self, data: bytes):
        if len(data) < 16 or data[:4] != b"PROG":
            raise ValueError("not minilogue xd program data (missing 'PROG' header)")
        self.data = bytearray(data)

    # ---- name -------------------------------------------------------------
    @property
    def name(self) -> str:
        raw = bytes(self.data[NAME_OFFSET : NAME_OFFSET + NAME_LEN])
        return raw.split(b"\x00", 1)[0].decode("ascii", "replace").rstrip()

    @name.setter
    def name(self, value: str) -> None:
        clean = "".join(c if c in ALLOWED_NAME_CHARS else "?" for c in value)[:NAME_LEN]
        # The synth pads names with NUL bytes (confirmed on real dumps).
        raw = clean.rstrip().encode("ascii").ljust(NAME_LEN, b"\x00")
        self.data[NAME_OFFSET : NAME_OFFSET + NAME_LEN] = raw

    # ---- identity ---------------------------------------------------------
    @property
    def digest(self) -> str:
        return hashlib.sha1(self.data).hexdigest()[:12]

    def copy(self) -> "Program":
        return Program(bytes(self.data))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Program) and self.data == other.data

    # ---- serialisation ----------------------------------------------------
    def to_b64(self) -> str:
        return base64.b64encode(self.data).decode()

    @classmethod
    def from_b64(cls, s: str) -> "Program":
        return cls(base64.b64decode(s))

    def __repr__(self) -> str:
        return f"Program({self.name!r}, {self.digest})"
