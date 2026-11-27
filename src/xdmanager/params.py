"""Sound parameters of a minilogue xd program (TABLE 2 of the MIDI implementation).

Corrections applied vs. the KORG document: 10-bit values are little-endian
uint16; VOICE MODE TYPE is 1=ARP 2=CHORD 3=UNISON 4=POLY.
The step sequencer data (offsets 160..1021) is preserved but not edited here.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Param:
    key: str
    label: str
    offset: int
    group: str
    min: int = 0
    max: int = 1023
    wide: bool = False  # True = uint16 LE, else uint8
    options: dict[int, str] = field(default_factory=dict)  # enum labels
    fmt: str = ""  # display hint for the UI: "pct", "bipolar", "db", "cent", "semi"

    def get(self, data: bytes | bytearray) -> int:
        if self.wide:
            return data[self.offset] | (data[self.offset + 1] << 8)
        v = data[self.offset]
        return v - 256 if self.min < 0 and v > 127 else v

    def set(self, data: bytearray, value: int) -> None:
        value = max(self.min, min(self.max, int(value)))
        if self.options and value not in self.options:
            raise ValueError(f"{self.key}: {value} is not one of {sorted(self.options)}")
        if self.wide:
            data[self.offset] = value & 0xFF
            data[self.offset + 1] = (value >> 8) & 0xFF
        else:
            data[self.offset] = value & 0xFF

    def as_dict(self) -> dict:
        d = {"key": self.key, "label": self.label, "group": self.group,
             "min": self.min, "max": self.max, "fmt": self.fmt}
        if self.options:
            d["options"] = [[k, v] for k, v in self.options.items()]
        return d


def _enum(*names: str, start: int = 0) -> dict[int, str]:
    return {i + start: n for i, n in enumerate(names)}


WAVES = _enum("SQR", "TRI", "SAW")
FEET = _enum("16'", "8'", "4'", "2'")
OFF_ON = _enum("Off", "On")
PCT3 = _enum("0%", "50%", "100%")
ASSIGN = _enum("Gate Time", "Portamento", "V.M Depth", "VCO1 Pitch", "VCO1 Shape", "VCO2 Pitch",
               "VCO2 Shape", "Cross Mod", "Multi Shape", "VCO1 Level", "VCO2 Level", "Multi Level",
               "Cutoff", "Resonance", "A.EG Attack", "A.EG Decay", "A.EG Sustain", "A.EG Release",
               "EG Attack", "EG Decay", "EG Int", "LFO Rate", "LFO Int", "Mod FX Speed",
               "Mod FX Depth", "Reverb Time", "Reverb Depth", "Delay Time", "Delay Depth")
USER16 = {i: f"User {i + 1}" for i in range(16)}
TUNINGS = {**_enum("Equal Temp", "Pure Major", "Pure Minor", "Pythagorean", "Werckmeister",
                   "Kirnburger", "Slendro", "Pelog", "Ionian", "Dorian", "Aeolian", "Major Penta",
                   "Minor Penta", "Reverse", "AFX001", "AFX002", "AFX003", "AFX004", "AFX005",
                   "AFX006", "DC001", "DC002", "DC003"),
           **{128 + i: f"User Scale {i + 1}" for i in range(6)},
           **{134 + i: f"User Octave {i + 1}" for i in range(6)}}

W = dict(wide=True)
P = Param
PARAMS: list[Param] = [
    # Voice
    P("voice_mode_type", "Voice Mode", 21, "Voice", 1, 4, options=_enum("Arp", "Chord", "Unison", "Poly", start=1)),
    P("voice_mode_depth", "V.M Depth", 19, "Voice", **W),
    P("octave", "Octave", 16, "Voice", 0, 4, options=_enum("-2", "-1", "0", "+1", "+2")),
    P("portamento", "Portamento", 17, "Voice", 0, 127),
    P("key_trig", "Key Trig", 18, "Voice", 0, 1, options=OFF_ON),
    # VCO 1
    P("vco1_wave", "Wave", 22, "VCO 1", 0, 2, options=WAVES),
    P("vco1_octave", "Octave", 23, "VCO 1", 0, 3, options=FEET),
    P("vco1_pitch", "Pitch", 24, "VCO 1", fmt="cent", **W),
    P("vco1_shape", "Shape", 26, "VCO 1", **W),
    # VCO 2
    P("vco2_wave", "Wave", 28, "VCO 2", 0, 2, options=WAVES),
    P("vco2_octave", "Octave", 29, "VCO 2", 0, 3, options=FEET),
    P("vco2_pitch", "Pitch", 30, "VCO 2", fmt="cent", **W),
    P("vco2_shape", "Shape", 32, "VCO 2", **W),
    P("sync", "Sync", 34, "VCO 2", 0, 1, options=OFF_ON),
    P("ring", "Ring", 35, "VCO 2", 0, 1, options=OFF_ON),
    P("cross_mod", "Cross Mod", 36, "VCO 2", **W),
    # Multi engine
    P("multi_type", "Type", 38, "Multi Engine", 0, 2, options=_enum("Noise", "VPM", "User")),
    P("multi_noise", "Noise", 39, "Multi Engine", 0, 3, options=_enum("High", "Low", "Peak", "Decim")),
    P("multi_vpm", "VPM", 40, "Multi Engine", 0, 15, options=_enum(
        "Sin1", "Sin2", "Sin3", "Sin4", "Saw1", "Saw2", "Squ1", "Squ2", "Fat1", "Fat2",
        "Air1", "Air2", "Decay1", "Decay2", "Creep", "Throat")),
    P("multi_user", "User Osc", 41, "Multi Engine", 0, 15, options=USER16),
    P("shape_noise", "Shape (Noise)", 42, "Multi Engine", **W),
    P("shape_vpm", "Shape (VPM)", 44, "Multi Engine", **W),
    P("shape_user", "Shape (User)", 46, "Multi Engine", **W),
    P("shift_shape_noise", "Shift Shape (Noise)", 48, "Multi Engine", **W),
    P("shift_shape_vpm", "Shift Shape (VPM)", 50, "Multi Engine", **W),
    P("shift_shape_user", "Shift Shape (User)", 52, "Multi Engine", **W),
    P("multi_octave", "Octave", 130, "Multi Engine", 0, 3, options=FEET),
    P("multi_routing", "Routing", 131, "Multi Engine", 0, 1, options=_enum("Pre VCF", "Post VCF")),
    P("vpm_feedback", "VPM Feedback", 136, "Multi Engine", 0, 200, fmt="bipolar"),
    P("vpm_noise", "VPM Noise Depth", 137, "Multi Engine", 0, 200, fmt="bipolar"),
    P("vpm_shape_mod", "VPM Shape Mod Int", 138, "Multi Engine", 0, 200, fmt="bipolar"),
    P("vpm_mod_attack", "VPM Mod Attack", 139, "Multi Engine", 0, 200, fmt="bipolar"),
    P("vpm_mod_decay", "VPM Mod Decay", 140, "Multi Engine", 0, 200, fmt="bipolar"),
    P("vpm_mod_keytrack", "VPM Mod KeyTrack", 141, "Multi Engine", 0, 200, fmt="bipolar"),
    # Mixer
    P("vco1_level", "VCO 1", 54, "Mixer", **W),
    P("vco2_level", "VCO 2", 56, "Mixer", **W),
    P("multi_level", "Multi", 58, "Mixer", **W),
    # Filter
    P("cutoff", "Cutoff", 60, "Filter", **W),
    P("resonance", "Resonance", 62, "Filter", **W),
    P("cutoff_drive", "Drive", 64, "Filter", 0, 2, options=PCT3),
    P("cutoff_keytrack", "Key Track", 65, "Filter", 0, 2, options=PCT3),
    P("cutoff_velocity", "Velocity", 128, "Filter", 0, 127),
    # Amp EG
    P("amp_attack", "Attack", 66, "Amp EG", **W),
    P("amp_decay", "Decay", 68, "Amp EG", **W),
    P("amp_sustain", "Sustain", 70, "Amp EG", **W),
    P("amp_release", "Release", 72, "Amp EG", **W),
    P("amp_velocity", "Velocity", 129, "Amp EG", 0, 127),
    # Mod EG
    P("eg_attack", "Attack", 74, "EG", **W),
    P("eg_decay", "Decay", 76, "EG", **W),
    P("eg_int", "Int", 78, "EG", fmt="egint", **W),
    P("eg_target", "Target", 80, "EG", 0, 2, options=_enum("Cutoff", "Pitch 2", "Pitch")),
    P("eg_legato", "Legato", 132, "EG", 0, 1, options=OFF_ON),
    # LFO
    P("lfo_wave", "Wave", 81, "LFO", 0, 2, options=WAVES),
    P("lfo_mode", "Mode", 82, "LFO", 0, 2, options=_enum("1-Shot", "Normal", "BPM")),
    P("lfo_rate", "Rate", 83, "LFO", **W),
    P("lfo_int", "Int", 85, "LFO", **W),
    P("lfo_target", "Target", 87, "LFO", 0, 2, options=_enum("Cutoff", "Shape", "Pitch")),
    P("lfo_target_osc", "Target Osc", 127, "LFO", 0, 3, options=_enum("All", "VCO1+VCO2", "VCO2", "Multi")),
    P("lfo_key_sync", "Key Sync", 125, "LFO", 0, 1, options=OFF_ON),
    P("lfo_voice_sync", "Voice Sync", 126, "LFO", 0, 1, options=OFF_ON),
    # Effects
    P("modfx_on", "Mod FX", 88, "Mod FX", 0, 1, options=OFF_ON),
    # 0 occurs in some factory patches though the doc lists only 1..5
    P("modfx_type", "Type", 89, "Mod FX", 0, 5, options=_enum("—", "Chorus", "Ensemble", "Phaser", "Flanger", "User")),
    P("modfx_chorus", "Chorus", 90, "Mod FX", 0, 7, options=_enum(
        "Stereo", "Light", "Deep", "Triphase", "Harmonic", "Mono", "Feedback", "Vibrato")),
    P("modfx_ensemble", "Ensemble", 91, "Mod FX", 0, 2, options=_enum("Stereo", "Light", "Mono")),
    P("modfx_phaser", "Phaser", 92, "Mod FX", 0, 7, options=_enum(
        "Stereo", "Fast", "Orange", "Small", "Small Reso", "Black", "Formant", "Twinkle")),
    P("modfx_flanger", "Flanger", 93, "Mod FX", 0, 7, options=_enum(
        "Stereo", "Light", "Mono", "High Sweep", "Mid Sweep", "Pan Sweep", "Mono Sweep", "Triphase")),
    P("modfx_user", "User", 94, "Mod FX", 0, 15, options=USER16),
    P("modfx_time", "Time", 95, "Mod FX", **W),
    P("modfx_depth", "Depth", 97, "Mod FX", **W),
    P("delay_on", "Delay", 99, "Delay", 0, 1, options=OFF_ON),
    P("delay_type", "Type", 100, "Delay", 0, 19, options=_enum(
        "Stereo", "Mono", "Ping Pong", "Hipass", "Tape", "One Tap", "Stereo BPM", "Mono BPM",
        "Ping BPM", "Hipass BPM", "Tape BPM", "Doubling",
        *(f"User {i}" for i in range(1, 9)))),
    P("delay_time", "Time", 101, "Delay", **W),
    P("delay_depth", "Depth", 103, "Delay", **W),
    P("delay_mix", "Dry/Wet", 151, "Delay", 0, 1024, **W),
    P("reverb_on", "Reverb", 105, "Reverb", 0, 1, options=OFF_ON),
    P("reverb_type", "Type", 106, "Reverb", 0, 17, options=_enum(
        "Hall", "Smooth", "Arena", "Plate", "Room", "Early Ref", "Space", "Riser", "Submarine",
        "Horror", *(f"User {i}" for i in range(1, 9)))),
    P("reverb_time", "Time", 107, "Reverb", **W),
    P("reverb_depth", "Depth", 109, "Reverb", **W),
    P("reverb_mix", "Dry/Wet", 153, "Reverb", 0, 1024, **W),
    # Program / control
    P("program_level", "Level", 135, "Program", 12, 132, fmt="db"),
    P("program_transpose", "Transpose", 150, "Program", 1, 25, fmt="semi13"),
    P("program_tuning", "Fine Tune", 124, "Program", 0, 100, fmt="cent50"),
    P("micro_tuning", "Micro Tuning", 122, "Program", 0, 139, options=TUNINGS),
    P("scale_key", "Scale Key", 123, "Program", 0, 24, fmt="semi12"),
    P("portamento_mode", "Porta Mode", 133, "Program", 0, 1, options=_enum("Auto", "On")),
    P("portamento_bpm", "Porta BPM", 134, "Program", 0, 1, options=OFF_ON),
    P("bend_up", "Bend +", 111, "Control", 0, 12),
    P("bend_down", "Bend −", 112, "Control", 0, 12),
    P("joy_up_assign", "Joystick + Assign", 113, "Control", 0, 28, options=ASSIGN),
    P("joy_up_range", "Joystick + Range", 114, "Control", 0, 200, fmt="bipolar"),
    P("joy_down_assign", "Joystick − Assign", 115, "Control", 0, 28, options=ASSIGN),
    P("joy_down_range", "Joystick − Range", 116, "Control", 0, 200, fmt="bipolar"),
    P("aftertouch_assign", "Aftertouch Assign", 155, "Control", 0, 28, options=ASSIGN),
    P("arp_gate", "Arp Gate", 1022, "Control", 0, 72),
    P("arp_rate", "Arp Rate", 1023, "Control", 0, 10, options=_enum(
        "64th", "48th", "32nd", "24th", "16th", "16th.", "12th", "8th", "8th.", "6th", "4th")),
]

BY_KEY = {p.key: p for p in PARAMS}
GROUPS = list(dict.fromkeys(p.group for p in PARAMS))


def read_all(data: bytes | bytearray) -> dict[str, int]:
    return {p.key: p.get(data) for p in PARAMS}


def write(data: bytearray, values: dict[str, int]) -> None:
    for k, v in values.items():
        if k not in BY_KEY:
            raise KeyError(f"unknown parameter {k!r}")
        BY_KEY[k].set(data, v)
