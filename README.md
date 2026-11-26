# xdmanager

Patch librarian for the KORG minilogue xd: reorganise the 500 program slots
in a browser, then push only what changed.

```sh
uv run xdmanager          # opens http://127.0.0.1:8765
```

Connect the synth over USB, keep its Global setting **MIDI Route = USB**, and
pick the `… SOUND` output and `… KBD/KNOB` input (auto-selected). Use
**Demo** to try it without hardware.

- Drag = swap · ⌥-drag = insert (shift slots in between) · ⇧-drag = copy
- ⌘/⇧-click several slots and drag to move them as a block
- Double-click / Enter to rename · Space to audition (edit buffer only)
- ⌘Z / ⇧⌘Z undo / redo
- Import `.syx`, `.mnlgxdprog`, `.mnlgxdlib`, `.mnlgxdpreset`; export `.syx`,
  `.mnlgxdprog`, and full `.mnlgxdlib`

The working copy lives in `~/.xdmanager/library.json`. **Push** first writes a
backup of the synth's current contents to `~/.xdmanager/backups/`, then
writes each changed slot, waiting for the synth to acknowledge each one.

## Protocol notes (corrections to KORG's MIDI Implementation rev 1.01)

- Program data is 1024 bytes (1171 encoded), not 336/384.
- 10-bit parameters are little-endian (LSB at the lower offset).
- Program number in 0x1C/0x4C: `n & 0x7F, n >> 7`.
- Names are NUL-padded.
- Voice mode type: 1 ARP, 2 CHORD, 3 UNISON, 4 POLY.

```sh
uv run pytest
```
