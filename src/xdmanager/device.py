"""Talking to a minilogue xd over MIDI (via mido / python-rtmidi).

``Synth`` is the real thing; ``FakeSynth`` emulates the SysEx behaviour in
memory so the rest of the app can be developed and tested without hardware.
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable, Protocol

from . import sysex
from .program import Program, PROGRAM_SIZE

Progress = Callable[[int, int], None]  # (done, total)


class DeviceError(RuntimeError):
    pass


class Transport(Protocol):
    def send(self, body: list[int]) -> None: ...
    def receive(self, timeout: float) -> sysex.Reply | None: ...
    def close(self) -> None: ...


# --------------------------------------------------------------------------
# Real MIDI transport
# --------------------------------------------------------------------------

def list_ports() -> dict[str, list[str]]:
    import mido

    return {"inputs": mido.get_input_names(), "outputs": mido.get_output_names()}


def _pick(names: list[str], prefer: tuple[str, ...]) -> str | None:
    xd = [n for n in names if "minilogue xd" in n.lower()]
    for key in prefer:
        for n in xd:
            if key in n.lower():
                return n
    return xd[0] if xd else None


class MidoTransport:
    def __init__(self, in_name: str | None = None, out_name: str | None = None):
        import mido

        ports = list_ports()
        # On USB the xd exposes several ports; SysEx goes through the
        # "SOUND"/main port for output and "KBD/KNOB" for input. Fall back to
        # whatever contains "minilogue xd".
        in_name = in_name or _pick(ports["inputs"], ("kbd", "knob"))
        out_name = out_name or _pick(ports["outputs"], ("sound",))
        if not in_name or not out_name:
            raise DeviceError(f"minilogue xd not found. Ports: {ports}")
        self.in_name, self.out_name = in_name, out_name
        self._q: queue.Queue[sysex.Reply] = queue.Queue()
        self._out = mido.open_output(out_name)
        self._in = mido.open_input(in_name, callback=self._on_msg)

    def _on_msg(self, msg) -> None:
        if msg.type == "sysex":
            r = sysex.parse(msg.data)
            if r is not None:
                self._q.put(r)

    def send(self, body: list[int]) -> None:
        import mido

        self._out.send(mido.Message("sysex", data=body))

    def receive(self, timeout: float) -> sysex.Reply | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain(self) -> None:
        while not self._q.empty():
            self._q.get_nowait()

    def close(self) -> None:
        self._in.close()
        self._out.close()


# --------------------------------------------------------------------------
# Fake synth for offline development
# --------------------------------------------------------------------------

def make_init_program(name: str = "Init Program") -> Program:
    data = bytearray(PROGRAM_SIZE)
    data[0:4] = b"PROG"
    data[156:160] = b"PRED"
    data[160:162] = b"SQ"
    p = Program(bytes(data))
    p.name = name
    return p


class FakeSynth:
    """In-memory stand-in that answers SysEx like the xd does."""

    def __init__(self, latency: float = 0.0):
        self.memory = [make_init_program(f"Prog {i + 1:03d}") for i in range(sysex.NUM_PROGRAMS)]
        self.edit_buffer = self.memory[0].copy()
        self.global_data = bytearray(b"GLOB" + bytes(156))
        self.latency = latency
        self._q: queue.Queue[sysex.Reply] = queue.Queue()
        self.in_name = self.out_name = "FakeSynth"

    def send(self, body: list[int]) -> None:
        r = sysex.parse(body)
        if r is None:
            return
        f = r.function
        reply: list[int]
        if f == sysex.REQ_PROGRAM:
            n = r.data[0] | (r.data[1] << 7)
            reply = sysex.program_dump(n, bytes(self.memory[n].data))
        elif f == sysex.REQ_CURRENT_PROGRAM:
            reply = sysex.current_program_dump(bytes(self.edit_buffer.data))
        elif f == sysex.REQ_GLOBAL:
            reply = sysex.global_dump(bytes(self.global_data))
        elif f == sysex.PROGRAM_DUMP:
            self.memory[r.program] = Program(r.data)
            reply = [*sysex.header(), sysex.ACK]
        elif f == sysex.CURRENT_PROGRAM_DUMP:
            self.edit_buffer = Program(r.data)
            reply = [*sysex.header(), sysex.ACK]
        else:
            reply = [*sysex.header(), 0x24]
        if self.latency:
            time.sleep(self.latency)
        self._q.put(sysex.parse(reply))

    def receive(self, timeout: float) -> sysex.Reply | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain(self) -> None:
        while not self._q.empty():
            self._q.get_nowait()

    def close(self) -> None:
        pass


# --------------------------------------------------------------------------
# High-level operations
# --------------------------------------------------------------------------

class Synth:
    def __init__(self, transport: Transport, channel: int = 0, timeout: float = 2.0,
                 write_delay: float = 0.05):
        self.t = transport
        self.channel = channel
        self.timeout = timeout
        self.write_delay = write_delay  # breathing room for flash writes
        self._lock = threading.Lock()

    def close(self) -> None:
        self.t.close()

    def _wait(self, want: set[int]) -> sysex.Reply:
        deadline = time.monotonic() + self.timeout
        while (left := deadline - time.monotonic()) > 0:
            r = self.t.receive(left)
            if r is None:
                break
            if r.function in want:
                return r
            if r.is_status and not r.is_ack:
                raise DeviceError(r.status_text)
        raise DeviceError("timed out waiting for the minilogue xd")

    def _drain(self) -> None:
        drain = getattr(self.t, "drain", None)
        if drain:
            drain()

    def read_program(self, num: int) -> Program:
        with self._lock:
            self._drain()
            self.t.send(sysex.request_program(num, self.channel))
            r = self._wait({sysex.PROGRAM_DUMP})
            if r.program != num:
                raise DeviceError(f"asked for program {num}, got {r.program}")
            return Program(r.data)

    def read_current(self) -> Program:
        with self._lock:
            self._drain()
            self.t.send(sysex.request_current_program(self.channel))
            return Program(self._wait({sysex.CURRENT_PROGRAM_DUMP}).data)

    def write_program(self, num: int, program: Program) -> None:
        with self._lock:
            self._drain()
            self.t.send(sysex.program_dump(num, bytes(program.data), self.channel))
            self._wait({sysex.ACK})
            if self.write_delay:
                time.sleep(self.write_delay)

    def audition(self, program: Program) -> None:
        """Load into the edit buffer only; nothing is saved on the synth."""
        with self._lock:
            self._drain()
            self.t.send(sysex.current_program_dump(bytes(program.data), self.channel))
            self._wait({sysex.ACK})

    def read_all(self, progress: Progress | None = None,
                 indices: list[int] | None = None) -> dict[int, Program]:
        indices = list(range(sysex.NUM_PROGRAMS)) if indices is None else indices
        out: dict[int, Program] = {}
        for k, i in enumerate(indices):
            out[i] = self.read_program(i)
            if progress:
                progress(k + 1, len(indices))
        return out
