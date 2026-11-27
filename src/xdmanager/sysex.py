"""Low-level SysEx encoding for the KORG minilogue xd.

Reference: KORG "minilogue xd MIDI Implementation" rev 1.01 (2020-02-10).

All messages share the header ``F0 42 3g 00 01 51`` where ``g`` is the
global MIDI channel (0-15). Byte lists here exclude the leading F0 and the
trailing F7 unless stated otherwise (the transport adds them).
"""

from __future__ import annotations

from dataclasses import dataclass

KORG_ID = 0x42
FAMILY_ID = (0x00, 0x01, 0x51)  # minilogue xd

# Function IDs (requests, host -> synth)
REQ_CURRENT_PROGRAM = 0x10
REQ_PROGRAM = 0x1C
REQ_GLOBAL = 0x0E
REQ_USER_API_VERSION = 0x17
REQ_USER_MODULE_INFO = 0x18
REQ_USER_SLOT_STATUS = 0x19
REQ_USER_SLOT_DATA = 0x1A

# Function IDs (dumps, both directions)
CURRENT_PROGRAM_DUMP = 0x40
PROGRAM_DUMP = 0x4C
GLOBAL_DUMP = 0x51
USER_API_VERSION = 0x47
USER_MODULE_INFO = 0x48
USER_SLOT_STATUS = 0x49
USER_SLOT_DATA = 0x4A

# Status replies
STATUS_MESSAGES = {
    0x23: "DATA LOAD COMPLETED",
    0x24: "DATA LOAD ERROR",
    0x26: "DATA FORMAT ERROR",
    0x27: "USER DATA SIZE ERROR",
    0x28: "USER DATA CRC ERROR",
    0x29: "USER TARGET ERROR",
    0x2A: "USER API ERROR",
    0x2B: "USER LOAD SIZE ERROR",
    0x2C: "USER MODULE ERROR",
    0x2D: "USER SLOT ERROR",
    0x2E: "USER FORMAT ERROR",
    0x2F: "USER INTERNAL ERROR",
}
ACK = 0x23

NUM_PROGRAMS = 500


# --------------------------------------------------------------------------
# 7-bit <-> 8-bit conversion (NOTE 1 in the implementation doc)
#
# Every 7 bytes of 8-bit data become 8 MIDI bytes: first a byte holding the
# MSBs of the following 7 bytes (bit n = MSB of byte n), then the 7 bytes
# with their MSB cleared. A trailing partial group works the same way.
# --------------------------------------------------------------------------

def encode_7bit(data: bytes) -> bytes:
    out = bytearray()
    for i in range(0, len(data), 7):
        chunk = data[i : i + 7]
        msbs = 0
        for j, b in enumerate(chunk):
            msbs |= ((b >> 7) & 1) << j
        out.append(msbs)
        out.extend(b & 0x7F for b in chunk)
    return bytes(out)


def decode_7bit(data: bytes) -> bytes:
    out = bytearray()
    for i in range(0, len(data), 8):
        msbs = data[i]
        for j, b in enumerate(data[i + 1 : i + 8]):
            out.append(b | (((msbs >> j) & 1) << 7))
    return bytes(out)


def encoded_len(n: int) -> int:
    """Size of ``n`` 8-bit bytes once 7-bit encoded."""
    full, rest = divmod(n, 7)
    return full * 8 + (rest + 1 if rest else 0)


# --------------------------------------------------------------------------
# Message construction
# --------------------------------------------------------------------------

def header(channel: int = 0) -> list[int]:
    if not 0 <= channel <= 15:
        raise ValueError("channel must be 0-15")
    return [KORG_ID, 0x30 | channel, *FAMILY_ID]


def _check_prog(num: int) -> None:
    if not 0 <= num < NUM_PROGRAMS:
        raise ValueError(f"program number must be 0-{NUM_PROGRAMS - 1}, got {num}")


def program_number_bytes(num: int) -> list[int]:
    """Program number as two 7-bit bytes, LSB first."""
    _check_prog(num)
    return [num & 0x7F, (num >> 7) & 0x7F]


def request_current_program(channel: int = 0) -> list[int]:
    return [*header(channel), REQ_CURRENT_PROGRAM]


def request_program(num: int, channel: int = 0) -> list[int]:
    return [*header(channel), REQ_PROGRAM, *program_number_bytes(num)]


def request_global(channel: int = 0) -> list[int]:
    return [*header(channel), REQ_GLOBAL]


def program_dump(num: int, data: bytes, channel: int = 0) -> list[int]:
    """Write ``data`` (raw 8-bit program bytes) into memory slot ``num``."""
    return [*header(channel), PROGRAM_DUMP, *program_number_bytes(num), *encode_7bit(data)]


def current_program_dump(data: bytes, channel: int = 0) -> list[int]:
    """Load ``data`` into the edit buffer (audition without saving)."""
    return [*header(channel), CURRENT_PROGRAM_DUMP, *encode_7bit(data)]


def global_dump(data: bytes, channel: int = 0) -> list[int]:
    return [*header(channel), GLOBAL_DUMP, *encode_7bit(data)]


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

@dataclass
class Reply:
    function: int
    channel: int
    program: int | None = None  # for PROGRAM_DUMP
    data: bytes = b""  # decoded 8-bit payload, when applicable

    @property
    def is_status(self) -> bool:
        return 0x20 <= self.function <= 0x2F

    @property
    def is_ack(self) -> bool:
        return self.function == ACK

    @property
    def status_text(self) -> str:
        return STATUS_MESSAGES.get(self.function, f"STATUS 0x{self.function:02X}")


def parse(msg: bytes | list[int]) -> Reply | None:
    """Parse a minilogue xd SysEx body (without F0/F7). Returns None if foreign."""
    # Drop realtime bytes (F8-FE) that older RtMidi versions can leave inside SysEx.
    b = bytes(x for x in msg if x < 0xF8)
    if b and b[0] == 0xF0:
        b = b[1:]
    if b and b[-1] == 0xF7:
        b = b[:-1]
    if len(b) < 6 or b[0] != KORG_ID or (b[1] & 0xF0) != 0x30 or tuple(b[2:5]) != FAMILY_ID:
        return None
    channel = b[1] & 0x0F
    func = b[5]
    body = b[6:]
    if func == PROGRAM_DUMP:
        return Reply(func, channel, program=body[0] | (body[1] << 7), data=decode_7bit(body[2:]))
    if func in (CURRENT_PROGRAM_DUMP, GLOBAL_DUMP, USER_MODULE_INFO, USER_SLOT_STATUS, USER_SLOT_DATA):
        return Reply(func, channel, data=decode_7bit(body))
    return Reply(func, channel, data=bytes(body))
