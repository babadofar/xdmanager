"""The working copy of all 500 program slots, with reorganisation and undo.

Two parallel arrays are kept:

* ``slots``  - the working copy the user edits.
* ``device`` - what we believe is currently stored on the synth (as of the
  last pull or successful push). ``None`` means "unknown".

``changed_slots()`` is the diff between the two, which is exactly what
needs to be pushed.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from .program import Program
from .sysex import NUM_PROGRAMS

DEFAULT_HOME = Path.home() / ".xdmanager"
MAX_UNDO = 200


class Library:
    def __init__(self, home: Path | None = None):
        self.home = Path(home) if home else DEFAULT_HOME
        self.slots: list[Program | None] = [None] * NUM_PROGRAMS
        self.device: list[Program | None] = [None] * NUM_PROGRAMS
        self._undo: list[list[Program | None]] = []
        self._redo: list[list[Program | None]] = []

    # ---- helpers ----------------------------------------------------------
    @staticmethod
    def _check(*idx: int) -> None:
        for i in idx:
            if not 0 <= i < NUM_PROGRAMS:
                raise IndexError(f"slot {i} out of range 0-{NUM_PROGRAMS - 1}")

    def _snapshot(self) -> None:
        self._undo.append([p.copy() if p else None for p in self.slots])
        del self._undo[:-MAX_UNDO]
        self._redo.clear()

    # ---- undo/redo --------------------------------------------------------
    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self.slots)
        self.slots = self._undo.pop()
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self.slots)
        self.slots = self._redo.pop()
        return True

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    # ---- reorganisation ---------------------------------------------------
    def swap(self, a: int, b: int) -> None:
        self._check(a, b)
        if a == b:
            return
        self._snapshot()
        self.slots[a], self.slots[b] = self.slots[b], self.slots[a]

    def move(self, src: int, dst: int) -> None:
        """Move ``src`` to ``dst``, shifting the slots in between by one.

        E.g. move(10, 3): slot 10 lands in 3, old 3..9 become 4..10.
        Only slots between src and dst are touched.
        """
        self._check(src, dst)
        if src == dst:
            return
        self._snapshot()
        p = self.slots.pop(src)
        self.slots.insert(dst, p)

    def move_block(self, indices: list[int], dst: int) -> None:
        """Move several slots (kept in their order) so they start at ``dst``.

        The rest of the bank closes up around them; ``dst`` is interpreted in
        the final layout.
        """
        self._check(*indices, dst)
        idx = sorted(set(indices))
        if dst + len(idx) > NUM_PROGRAMS:
            raise IndexError("block would run past the last slot")
        self._snapshot()
        moving = [self.slots[i] for i in idx]
        rest = [p for i, p in enumerate(self.slots) if i not in set(idx)]
        self.slots = rest[:dst] + moving + rest[dst:]

    def copy(self, src: int, dst: int) -> None:
        self._check(src, dst)
        self._snapshot()
        p = self.slots[src]
        self.slots[dst] = p.copy() if p else None

    def put(self, dst: int, program: Program) -> None:
        self._check(dst)
        self._snapshot()
        self.slots[dst] = program.copy()

    def put_many(self, start: int, programs: list[Program]) -> list[int]:
        """Place programs in consecutive slots from ``start`` (one undo step)."""
        self._check(start)
        if start + len(programs) > NUM_PROGRAMS:
            raise IndexError(
                f"{len(programs)} programs don't fit from slot {start + 1} "
                f"(only {NUM_PROGRAMS - start} slots left)")
        self._snapshot()
        for k, p in enumerate(programs):
            self.slots[start + k] = p.copy()
        return list(range(start, start + len(programs)))

    def rename(self, idx: int, name: str) -> None:
        self._check(idx)
        p = self.slots[idx]
        if p is None:
            raise ValueError(f"slot {idx} is empty/unknown")
        self._snapshot()
        p = p.copy()
        p.name = name
        self.slots[idx] = p

    def revert(self, idx: int) -> None:
        """Discard working-copy changes to one slot."""
        self._check(idx)
        self._snapshot()
        d = self.device[idx]
        self.slots[idx] = d.copy() if d else None

    # ---- sync state -------------------------------------------------------
    def changed_slots(self) -> list[int]:
        return [
            i
            for i, (w, d) in enumerate(zip(self.slots, self.device))
            if w is not None and w != d
        ]

    def set_from_device(self, idx: int, program: Program) -> None:
        """Record a program read from (or successfully written to) the synth."""
        self._check(idx)
        self.device[idx] = program.copy()

    def adopt_device(self) -> None:
        """Make the working copy equal to the device state (after a full pull)."""
        self._snapshot()
        self.slots = [p.copy() if p else None for p in self.device]

    # ---- persistence ------------------------------------------------------
    @staticmethod
    def _dump_list(lst: list[Program | None]) -> list[str | None]:
        return [p.to_b64() if p else None for p in lst]

    @staticmethod
    def _load_list(lst: list[str | None]) -> list[Program | None]:
        out = [Program.from_b64(s) if s else None for s in lst]
        out += [None] * (NUM_PROGRAMS - len(out))
        return out[:NUM_PROGRAMS]

    def to_json(self) -> dict:
        return {
            "format": "xdmanager-library",
            "version": 1,
            "slots": self._dump_list(self.slots),
            "device": self._dump_list(self.device),
        }

    def load_json(self, doc: dict) -> None:
        if doc.get("format") != "xdmanager-library":
            raise ValueError("not an xdmanager library file")
        self.slots = self._load_list(doc["slots"])
        self.device = self._load_list(doc.get("device", []))
        self._undo.clear()
        self._redo.clear()

    @property
    def path(self) -> Path:
        return self.home / "library.json"

    def save(self) -> Path:
        self.home.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_json()))
        tmp.replace(self.path)
        return self.path

    def load(self) -> bool:
        if not self.path.exists():
            return False
        self.load_json(json.loads(self.path.read_text()))
        return True

    def backup_device(self, label: str = "pre-push") -> Path:
        """Snapshot what is on the synth (as far as we know) before writing."""
        d = self.home / "backups"
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{time.strftime('%Y%m%d-%H%M%S')}-{label}.json"
        doc = {"format": "xdmanager-library", "version": 1,
               "slots": self._dump_list(self.device), "device": self._dump_list(self.device)}
        path.write_text(json.dumps(doc))
        return path
