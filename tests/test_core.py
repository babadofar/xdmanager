import os

import pytest

from xdmanager import sysex
from xdmanager.device import FakeSynth, Synth, make_init_program
from xdmanager.library import Library
from xdmanager.program import PROGRAM_SIZE, Program


@pytest.mark.parametrize("n", [0, 1, 6, 7, 8, 13, 14, 32, 1024])
def test_7bit_roundtrip(n):
    data = os.urandom(n)
    enc = sysex.encode_7bit(data)
    assert all(b < 0x80 for b in enc)
    assert len(enc) == sysex.encoded_len(n)
    assert sysex.decode_7bit(enc) == data


def test_7bit_known_vector():
    # MSB of byte 0 and byte 6 set -> header bits 0 and 6
    data = bytes([0x80, 1, 2, 3, 4, 5, 0xFF])
    assert sysex.encode_7bit(data) == bytes([0x41, 0x00, 1, 2, 3, 4, 5, 0x7F])


def test_program_size_encoding():
    # 1024 bytes -> 146 full groups (1168) + 2 remaining (+3) = 1171
    assert sysex.encoded_len(PROGRAM_SIZE) == 1171


def test_program_request_numbering():
    assert sysex.request_program(0)[-2:] == [0, 0]
    assert sysex.request_program(127)[-2:] == [127, 0]
    assert sysex.request_program(128)[-2:] == [0, 1]
    assert sysex.request_program(499)[-2:] == [499 & 0x7F, 3]
    with pytest.raises(ValueError):
        sysex.request_program(500)


def test_parse_program_dump_roundtrip():
    p = make_init_program("Hello")
    r = sysex.parse([0xF0, *sysex.program_dump(321, bytes(p.data), channel=5), 0xF7])
    assert r.function == sysex.PROGRAM_DUMP and r.program == 321 and r.channel == 5
    assert Program(r.data).name == "Hello"


def test_parse_ignores_foreign():
    assert sysex.parse([0x7E, 0, 6, 2]) is None


def test_name_sanitising():
    p = make_init_program()
    p.name = "Bass ~ äÖ 1234567890"
    assert p.name == "Bass ? ?? 12"
    assert len(p.name) <= 12


def lib_with_names(tmp_path, n=10):
    lib = Library(tmp_path)
    for i in range(n):
        lib.slots[i] = make_init_program(f"P{i}")
    return lib


def names(lib, n=10):
    return [p.name if p else None for p in lib.slots[:n]]


def test_swap_and_undo(tmp_path):
    lib = lib_with_names(tmp_path)
    lib.swap(0, 3)
    assert names(lib)[:4] == ["P3", "P1", "P2", "P0"]
    assert lib.undo()
    assert names(lib)[:4] == ["P0", "P1", "P2", "P3"]
    assert lib.redo()
    assert names(lib)[0] == "P3"


def test_move_shifts_between(tmp_path):
    lib = lib_with_names(tmp_path)
    lib.move(5, 1)
    assert names(lib)[:7] == ["P0", "P5", "P1", "P2", "P3", "P4", "P6"]
    lib.move(1, 5)
    assert names(lib)[:7] == ["P0", "P1", "P2", "P3", "P4", "P5", "P6"]
    assert len(lib.slots) == 500


def test_move_block(tmp_path):
    lib = lib_with_names(tmp_path)
    lib.move_block([7, 2, 8], 0)
    assert names(lib) == ["P2", "P7", "P8", "P0", "P1", "P3", "P4", "P5", "P6", "P9"]
    assert len(lib.slots) == 500


def test_changed_slots_and_persistence(tmp_path):
    lib = lib_with_names(tmp_path)
    for i in range(10):
        lib.set_from_device(i, lib.slots[i])
    assert lib.changed_slots() == []
    lib.swap(2, 4)
    lib.rename(0, "New")
    assert lib.changed_slots() == [0, 2, 4]
    lib.save()
    lib2 = Library(tmp_path)
    assert lib2.load()
    assert lib2.changed_slots() == [0, 2, 4]
    assert lib2.slots[0].name == "New"


def test_fake_synth_pull_push():
    fake = FakeSynth()
    synth = Synth(fake)
    assert synth.read_program(42).name == "Prog 043"
    p = synth.read_program(1)
    p.name = "Moved"
    synth.write_program(400, p)
    assert fake.memory[400].name == "Moved"
    got = synth.read_all(indices=[0, 400])
    assert got[400].name == "Moved"


def test_name_nul_padded():
    p = make_init_program("Bass")
    assert bytes(p.data[4:16]) == b"Bass" + b"\x00" * 8
    assert p.name == "Bass"


def test_parse_strips_realtime_bytes():
    p = make_init_program("Clocked")
    body = sysex.program_dump(7, bytes(p.data))
    body = body[:50] + [0xF8] + body[50:100] + [0xFE] + body[100:]
    r = sysex.parse(body)
    assert r.program == 7 and Program(r.data) == p


def test_librarian_roundtrip():
    from xdmanager.files import programs_from_file, write_librarian
    progs = [make_init_program(f"L{i}") for i in range(3)]
    raw = write_librarian(progs, favorites=list(range(16)))
    assert raw[:2] == b"PK"
    back = programs_from_file(raw)
    assert [p.name for p in back] == ["L0", "L1", "L2"]


def test_syx_multi_import():
    from xdmanager.files import programs_from_file
    a, b = make_init_program("A"), make_init_program("B")
    raw = bytes([0xF0, *sysex.program_dump(0, bytes(a.data)), 0xF7,
                 0xF0, *sysex.program_dump(1, bytes(b.data)), 0xF7])
    assert [p.name for p in programs_from_file(raw)] == ["A", "B"]


def test_put_many_bounds(tmp_path):
    lib = Library(tmp_path)
    assert lib.put_many(498, [make_init_program("x")] * 2) == [498, 499]
    with pytest.raises(IndexError):
        lib.put_many(499, [make_init_program("x")] * 2)
