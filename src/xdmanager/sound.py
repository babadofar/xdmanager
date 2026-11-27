"""Patch creation helpers: factory init, starting-point templates, randomise and mutate."""

from __future__ import annotations

import random

from . import params
from .program import PROGRAM_SIZE, Program

# Factory "Init Program" (bytes 0..169; the rest is zero), taken from a real xd.
_INIT_HEAD = bytes.fromhex(
    "50524f47496e69742050726f6772616d0200000100040201000200000201000200000000000000"
    "000000000000000000000000000000ff0300000000ff030000000000000002ff031e000000000200"
    "02000101a80200020200010000000000ff01ff010000ff01ff010000ff01ff01020216780c0a0004"
    "c80c00000c32010100000001000101006664646464646400000000000000000d0002000200505245"
    "4453455144b00410004b36"
)


def init_program(name: str = "Init Program") -> Program:
    p = Program(_INIT_HEAD.ljust(PROGRAM_SIZE, b"\x00"))
    p.name = name
    return p


# Pitch: 512 = 0 cents; 532..548 maps 0..+16 cents, 476..492 maps -16..0.
def cents(c: float) -> int:
    if c == 0:
        return 512
    if 0 < c <= 16:
        return round(532 + c)
    if -16 <= c < 0:
        return round(492 + c)
    raise ValueError("template detune limited to +-16 cents")


TEMPLATES: dict[str, dict[str, int]] = {
    "Init": {},
    "Warm Pad": dict(
        vco1_wave=2, vco2_wave=2, vco2_pitch=cents(7), vco1_level=800, vco2_level=800,
        cutoff=520, resonance=180, cutoff_keytrack=1,
        amp_attack=620, amp_decay=600, amp_sustain=900, amp_release=700,
        eg_attack=500, eg_decay=700, eg_int=700, eg_target=0,
        lfo_wave=1, lfo_rate=300, lfo_int=560, lfo_target=1,
        modfx_on=1, modfx_type=2, modfx_ensemble=0, modfx_time=400, modfx_depth=600,
        reverb_on=1, reverb_type=0, reverb_time=750, reverb_depth=600, reverb_mix=420,
    ),
    "Fat Bass": dict(
        voice_mode_type=3, voice_mode_depth=180, octave=1,
        vco1_wave=2, vco1_octave=0, vco2_wave=0, vco2_octave=0, vco2_shape=300,
        vco1_level=1023, vco2_level=900, multi_type=0, multi_noise=1, multi_level=120,
        cutoff=300, resonance=350, cutoff_drive=1, cutoff_keytrack=1,
        amp_attack=0, amp_decay=500, amp_sustain=850, amp_release=120,
        eg_attack=0, eg_decay=380, eg_int=800, eg_target=0, amp_velocity=60,
    ),
    "Sync Lead": dict(
        voice_mode_type=3, voice_mode_depth=250,
        vco1_wave=2, vco2_wave=2, vco2_octave=2, sync=1, vco1_level=0, vco2_level=1023,
        cutoff=760, resonance=250, portamento=30,
        amp_attack=10, amp_decay=600, amp_sustain=950, amp_release=250,
        eg_attack=0, eg_decay=550, eg_int=850, eg_target=1,
        delay_on=1, delay_type=2, delay_time=550, delay_depth=450, delay_mix=300,
    ),
    "Pluck": dict(
        vco1_wave=0, vco1_shape=350, vco2_wave=2, vco2_pitch=cents(-5),
        vco1_level=900, vco2_level=700,
        cutoff=260, resonance=420, cutoff_velocity=80, cutoff_keytrack=2,
        amp_attack=0, amp_decay=450, amp_sustain=0, amp_release=400,
        eg_attack=0, eg_decay=330, eg_int=920, eg_target=0,
        delay_on=1, delay_type=6, delay_time=640, delay_depth=380, delay_mix=280,
        reverb_on=1, reverb_type=4, reverb_mix=200,
    ),
    "FM Bell": dict(
        vco1_level=0, vco2_level=0, multi_type=1, multi_vpm=1, multi_level=1023,
        multi_octave=2, shape_vpm=560, shift_shape_vpm=300, vpm_feedback=120,
        vpm_mod_attack=100, vpm_mod_decay=70, vpm_mod_keytrack=130,
        cutoff=1023, amp_attack=0, amp_decay=780, amp_sustain=0, amp_release=760,
        amp_velocity=90,
        reverb_on=1, reverb_type=3, reverb_time=650, reverb_depth=600, reverb_mix=380,
    ),
    "Supersaw Unison": dict(
        voice_mode_type=3, voice_mode_depth=700,
        vco1_wave=2, vco2_wave=2, vco2_pitch=cents(12), vco1_level=900, vco2_level=900,
        cutoff=700, resonance=120,
        amp_attack=30, amp_sustain=1023, amp_release=350,
        modfx_on=1, modfx_type=1, modfx_chorus=0, modfx_depth=500,
        reverb_on=1, reverb_type=0, reverb_mix=300,
    ),
    "Arp Sequence": dict(
        voice_mode_type=1, voice_mode_depth=200, arp_rate=4, arp_gate=50,
        vco1_wave=0, vco1_shape=500, vco2_wave=2, vco2_octave=2, vco1_level=900, vco2_level=500,
        cutoff=420, resonance=500,
        amp_attack=0, amp_decay=400, amp_sustain=300, amp_release=250,
        eg_decay=300, eg_int=780,
        lfo_mode=2, lfo_wave=1, lfo_rate=704, lfo_int=600, lfo_target=0,
        delay_on=1, delay_type=8, delay_mix=330,
    ),
    "Noise Sweep FX": dict(
        vco1_level=0, vco2_level=0, multi_type=0, multi_noise=2, multi_level=1023,
        shape_noise=600, cutoff=200, resonance=780,
        amp_attack=700, amp_sustain=1023, amp_release=800,
        eg_attack=800, eg_decay=900, eg_int=1000,
        lfo_wave=1, lfo_rate=180, lfo_int=700, lfo_target=0,
        reverb_on=1, reverb_type=6, reverb_time=900, reverb_mix=600,
    ),
}


def from_template(name: str) -> Program:
    if name not in TEMPLATES:
        raise KeyError(f"unknown template {name!r}")
    p = init_program(name[:12])
    params.write(p.data, TEMPLATES[name])
    return p


# ---------------------------------------------------------------------------
# Randomise / mutate
# ---------------------------------------------------------------------------

# Parameters that are fun to randomise. Effects/control/tuning are left alone
# by default so results stay playable.
SOUND_GROUPS = {"Voice", "VCO 1", "VCO 2", "Multi Engine", "Mixer", "Filter", "Amp EG", "EG", "LFO"}
NEVER = {"octave", "key_trig", "multi_user", "voice_mode_type"}


def _rand_value(p: params.Param, rng: random.Random) -> int:
    if p.options:
        return rng.choice(list(p.options))
    return rng.randint(p.min, p.max)


def randomize(program: Program, rng: random.Random | None = None,
              include_fx: bool = False) -> Program:
    """A fresh random sound, with guard rails so it is audible."""
    rng = rng or random.Random()
    out = program.copy()
    groups = SOUND_GROUPS | ({"Mod FX", "Delay", "Reverb"} if include_fx else set())
    vals = {p.key: _rand_value(p, rng) for p in params.PARAMS
            if p.group in groups and p.key not in NEVER}
    # Keep it playable: something must be audible, filter not closed,
    # amp envelope not silent, pitches near centre most of the time.
    vals["vco1_level"] = rng.randint(500, 1023)
    vals["cutoff"] = rng.randint(250, 1023)
    vals["amp_sustain"] = rng.choice([0, rng.randint(400, 1023)])
    vals["amp_decay"] = rng.randint(250, 1023)
    vals["amp_attack"] = rng.choice([0, rng.randint(0, 600)])
    vals["vco1_pitch"] = 512
    vals["vco2_pitch"] = rng.choice([512, cents(rng.uniform(-16, 16)), rng.randint(0, 1023)])
    vals["lfo_int"] = rng.randint(380, 650)
    if vals.get("multi_type") == 2:  # user osc slot may be empty
        vals["multi_type"] = rng.randint(0, 1)
    params.write(out.data, vals)
    return out


def mutate(program: Program, amount: float = 0.15, rng: random.Random | None = None) -> Program:
    """Nudge continuous sound parameters by up to ``amount`` of their range;
    occasionally flip a switch."""
    rng = rng or random.Random()
    out = program.copy()
    vals = {}
    for p in params.PARAMS:
        if p.group not in SOUND_GROUPS or p.key in NEVER:
            continue
        cur = p.get(out.data)
        if p.options:
            if rng.random() < amount / 3:
                vals[p.key] = rng.choice(list(p.options))
        else:
            span = (p.max - p.min) * amount
            vals[p.key] = round(cur + rng.uniform(-span, span))
    params.write(out.data, vals)  # Param.set clamps to range
    return out


def morph(a: Program, b: Program, t: float) -> Program:
    """Blend two patches: continuous params interpolate, switches follow the nearer one."""
    out = a.copy()
    vals = {}
    for p in params.PARAMS:
        va, vb = p.get(a.data), p.get(b.data)
        vals[p.key] = (vb if t >= 0.5 else va) if p.options else round(va + (vb - va) * t)
    params.write(out.data, vals)
    return out
