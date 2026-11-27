# xdmanager

A browser-based companion for the KORG minilogue xd:

- **Library**: reorganise the 500 program slots, then push only what changed.
- **Editor**: edit every sound parameter, live on the synth.
- **Oscillators**: design your own wavetable oscillators and compile them into
  user units for the synth's multi engine.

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

## Patch editor

The **Editor** tab shows every sound parameter, grouped like the panel. Each
change is played on the synth's edit buffer straight away; nothing is stored on
the synth until you **Save** to a slot and then **Push**.

- Start from a template (Warm Pad, Fat Bass, Sync Lead, Pluck, FM Bell, …),
  from a library slot (✎ Edit patch), or **From synth** to grab a sound you
  tweaked on the hardware.
- 🎲 Random / 🎲 +FX for new sounds, **Mutate** to nudge the current one,
  **Morph** towards another slot, **Back** to undo any of those.
- Double-click a slider to type an exact value.

## Custom oscillators

The minilogue xd's multi engine can run up to 16 user oscillators: small
programs written with KORG's [logue SDK](https://github.com/korginc/logue-sdk).
Normally you'd write those in C. The **Oscillators** tab lets you design one
visually instead. It generates the C code, compiles it, and gives you a
`.mnlgxdunit` file to load onto the synth.

### What you're building

A **morphing wavetable oscillator**: a row of 2–6 single-cycle waveforms. The
synth's **Shape** knob sweeps through them from left to right, blending
smoothly between neighbours. Point the synth's LFO at Shape, and the sound
moves on its own. Typical uses are PWM-style sweeps, vowel morphs ("ah" →
"ee" → "oo"), FM sounds that brighten as you turn the knob, and organ
registrations.

### Designing

1. **Start from a preset.** Under **New from**, pick one such as *Classic*
   (sine → triangle → saw → square), *PWM sweep*, *Vowels A E I O U*,
   *FM index sweep*, *Harmonic build-up*, *Organ registrations*,
   *Sync sweep*, *Wavefolder* or *Digital chaos*.
2. **Shape each wave.** Click a thumbnail in the strip to select it, then:
   - **Draw** on the big canvas with the mouse.
   - **Drag the harmonic bars** below it to raise or lower individual
     overtones. Bar 1 is the fundamental; higher bars add brightness.
   - **Replace with…** a single generated wave (sine, saw, pulse, vowel, FM,
     organ, folded sine, random spectrum, …).
   - Use the tools: *Normalize*, *Smooth*, *Invert*, *Reverse*, *Odd only*
     (hollow, square-like), *Blend* (halfway between the neighbours),
     *Copy*/*Paste*, reorder with ◀ ▶, *+ Dup* to add a wave, ✕ to remove one.
3. **Listen.** The **Preview** panel plays the oscillator in your browser, using
   the same DSP code that runs on the synth. Play with the mouse or the
   computer keyboard (`A W S E D F T G Y H U J K` = one octave from C, `Z`/`X`
   = octave down/up). Move *Shape* to hear the morph, or set *LFO → Shape* to
   hear it sweep. The scope shows the waveform at the current Shape position.
4. **Save** keeps the design for later (**Open** lists saved designs). ⌘Z /
   ⇧⌘Z undo and redo edits.

The faint blue line behind the wave you're editing shows what the synth plays
for high notes. Waves are stored in 6 versions with fewer overtones, chosen
by pitch, so high notes don't produce harsh digital artefacts (aliasing).

### Building and loading

1. Give the oscillator a name (up to 12 characters; it appears on the synth's
   display) and press **⚙ Build .mnlgxdunit**. The build log shows progress.
2. Press **⇣ Unit** to download the `.mnlgxdunit` file.
3. Open the **minilogue xd Sound Librarian**, go to the user oscillator tab,
   drag the file into a free slot, and send it to the synth.
4. On the synth, set **MULTI ENGINE** to **USR** and pick your oscillator.

Building requires [Docker](https://www.docker.com/products/docker-desktop/) to
be running. The first build downloads Ubuntu, the ARM compiler, and a pinned
copy of the logue SDK into an image called `xdmanager-logue-sdk` (≈1.3 GB,
a few minutes, once only). Later builds take a few seconds. Without Docker,
**⇣ C source** downloads the generated project, with instructions for
building it with the logue SDK yourself.

### Controls on the synth

| Control | What it does |
| --- | --- |
| **Shape** | Morphs through the waves, left → right (the LFO can modulate it) |
| **Shift + Shape** | Warp amount for the selected Warp Type |
| Edit menu: **Warp Type** | 1 **Fold**: wavefolding, adds bright, buzzy overtones · 2 **Bend**: phase distortion, squeezes the wave toward its start · 3 **Sync**: hard-sync sweep, up to 8× · 4 **Crush**: bit and sample-rate reduction |
| Edit menu: **Detune** | Adds a second, detuned copy for a thicker, chorused sound (up to ~30 cents) |
| Edit menu: **Sub Osc** | Mixes in a sine one octave below |
| Edit menu: **Drive** | Soft saturation |

### Limits and files

- 2–6 waves of 256 samples each. The synth gives a user oscillator 32 KB in
  total, and 6 waves use about 20 KB of it.
- Designs and built units are saved in `~/.xdmanager/oscillators/`.
- `XD_DOCKER_TEST=1 uv run pytest` also runs a real Docker build.

### Troubleshooting

- **No Oscillators tab:** hard-reload the page (⌘⇧R); the browser may be
  showing a cached copy.
- **"Docker is installed but not running":** start Docker Desktop (or OrbStack)
  and build again.
- **No sound in the preview:** click a key on the on-screen keyboard first;
  browsers only start audio after a click or key press.

## Protocol notes (corrections to KORG's MIDI Implementation rev 1.01)

- Program data is 1024 bytes (1171 encoded), not 336/384.
- 10-bit parameters are little-endian (LSB at the lower offset).
- Program number in 0x1C/0x4C: `n & 0x7F, n >> 7`.
- Names are NUL-padded.
- Voice mode type: 1 ARP, 2 CHORD, 3 UNISON, 4 POLY.

```sh
uv run pytest
```
