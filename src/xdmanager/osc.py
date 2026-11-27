"""Custom wavetable oscillators for the minilogue xd (logue SDK v1 user units).

A design is 2-6 single-cycle waves of ``WAVE_LEN`` samples. The Shape knob
morphs through them; Shift+Shape drives a "warp" stage whose type is chosen in
the synth's edit menu. We band-limit each wave into ``LEVELS`` mip-levels
(fewer harmonics for higher notes, so nothing aliases), emit them as an int16
C table plus a small DSP routine, and compile the result with KORG's logue SDK
inside a Docker container.

The browser preview (static/osc.js) mirrors ``OSC_C`` - keep the two in step.
"""

from __future__ import annotations

import io
import json
import math
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
import zlib
from pathlib import Path

WAVE_LEN = 256                 # samples per single-cycle wave
MAX_HARM = WAVE_LEN // 2       # 128 harmonics at mip-level 0
LEVELS = 6                     # 128, 64, 32, 16, 8, 4 harmonics
MIN_WAVES, MAX_WAVES = 2, 6    # 6 waves * 6 levels * 257 * 2 bytes = 18.5 KB of the 32 KB
NAME_MAX = 12

# Edit-menu parameters, in the order the synth shows them.
PARAMS = [
    ("Warp Type", 0, 3, ""),    # shown as 1-4: Fold, Bend, Sync, Crush
    ("Detune", 0, 100, "%"),
    ("Sub Osc", 0, 100, "%"),
    ("Drive", 0, 100, "%"),
]
WARP_TYPES = ["Fold", "Bend", "Sync", "Crush"]

SDK_COMMIT = "e78b16c6068b1c30fc072f2aebb8da5eef6c005c"    # korginc/logue-sdk
CMSIS_COMMIT = "f25cf2c15304ad872a5b9761651d3f57d6202906"  # pinned by the SDK
IMAGE = "xdmanager-logue-sdk:1"

DOCKERFILE = f"""\
FROM ubuntu:20.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \\
      gcc-arm-none-eabi libnewlib-arm-none-eabi make zip git ca-certificates \\
 && rm -rf /var/lib/apt/lists/*
RUN git clone -q --filter=blob:none --no-checkout https://github.com/korginc/logue-sdk.git /sdk \\
 && cd /sdk && git sparse-checkout init --cone && git sparse-checkout set platform/minilogue-xd \\
 && git checkout -q {SDK_COMMIT} \\
 && git clone -q --filter=blob:none --no-checkout https://github.com/ARM-software/CMSIS.git platform/ext/CMSIS \\
 && cd platform/ext/CMSIS && git sparse-checkout init --cone && git sparse-checkout set CMSIS/Include \\
 && git checkout -q {CMSIS_COMMIT}
RUN printf '%s\\n' '#!/bin/sh' 'set -e' \\
      'P=/sdk/platform/minilogue-xd/userosc' \\
      'rm -rf "$P" && cp -r /sdk/platform/minilogue-xd/dummy-osc "$P"' \\
      'cp /project/src/* "$P/"' \\
      'cd "$P" && make GCC_BIN_PATH=/usr/bin install' \\
      'mkdir -p /project/out && cp "$P"/*.mnlgxdunit /project/out/' \\
      > /usr/local/bin/build-osc && chmod +x /usr/local/bin/build-osc
CMD ["build-osc"]
"""


# ---------------------------------------------------------------- design model
def validate(design: dict) -> dict:
    """Normalise a design from the browser; raises ValueError if unusable."""
    name = str(design.get("name") or "").strip()
    name = re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9 ._-]", "", name))[:NAME_MAX].strip()
    if not name:
        raise ValueError("give the oscillator a name (letters, digits, space . _ -)")
    waves = design.get("waves")
    if not isinstance(waves, list) or not MIN_WAVES <= len(waves) <= MAX_WAVES:
        raise ValueError(f"need {MIN_WAVES}-{MAX_WAVES} waves")
    clean = []
    for i, w in enumerate(waves):
        if not isinstance(w, list) or len(w) != WAVE_LEN:
            raise ValueError(f"wave {i + 1} must have {WAVE_LEN} samples")
        try:
            vals = [float(x) for x in w]
        except (TypeError, ValueError):
            raise ValueError(f"wave {i + 1} has non-numeric samples")
        if not all(math.isfinite(x) for x in vals):
            raise ValueError(f"wave {i + 1} has non-finite samples")
        peak = max(abs(x) for x in vals)
        if peak > 1.0:  # harmonic edits can overshoot; the tables get normalised anyway
            vals = [x / peak for x in vals]
        clean.append(vals)
    return {"name": name, "waves": clean}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "osc"


# ---------------------------------------------------------------- band-limiting
_COS = [math.cos(2 * math.pi * k / WAVE_LEN) for k in range(WAVE_LEN)]
_SIN = [math.sin(2 * math.pi * k / WAVE_LEN) for k in range(WAVE_LEN)]


def harmonics(wave: list[float]) -> list[tuple[float, float]]:
    """(cos, sin) coefficients for harmonics 1..MAX_HARM (DC dropped)."""
    n = WAVE_LEN
    out = []
    for h in range(1, MAX_HARM + 1):
        a = b = 0.0
        for k, x in enumerate(wave):
            j = (h * k) % n
            a += x * _COS[j]
            b += x * _SIN[j]
        scale = (1.0 if h == MAX_HARM else 2.0) / n  # Nyquist bin isn't doubled
        out.append((a * scale, b * scale))
    return out


def synth_level(coef: list[tuple[float, float]], nharm: int) -> list[float]:
    n = WAVE_LEN
    out = [0.0] * n
    for h in range(1, nharm + 1):
        a, b = coef[h - 1]
        if a == 0.0 and b == 0.0:
            continue
        for k in range(n):
            j = (h * k) % n
            out[k] += a * _COS[j] + b * _SIN[j]
    return out


def mip_levels(wave: list[float]) -> list[list[float]]:
    """LEVELS band-limited copies, jointly normalised to a peak of 1."""
    coef = harmonics(wave)
    levels = [synth_level(coef, MAX_HARM >> k) for k in range(LEVELS)]
    peak = max((abs(x) for lv in levels for x in lv), default=0.0)
    if peak < 1e-9:
        return levels
    return [[x / peak for x in lv] for lv in levels]


# ---------------------------------------------------------------- code generation
OSC_C = r"""/* Generated by xdmanager - wavetable oscillator "@NAME@". */
#include "userosc.h"

#define NWAVES @NWAVES@
#define NLEVELS @LEVELS@
#define WLEN @WAVE_LEN@
#define MAXHARM @MAX_HARM@

/* [wave][level][WLEN + 1 guard sample] */
static const int16_t k_tables[NWAVES][NLEVELS][WLEN + 1] = {
@TABLES@
};

typedef struct {
  float phi, phi2, phisub;   /* phases 0..1: main, detuned copy, sub */
  float shape, lfoz, warp;
  float detune, sub, drive;
  uint32_t warp_type;
  float hold; uint32_t hold_n; /* crush: sample & hold */
} state_t;

static state_t s;

static inline float tab(const int16_t *t, float p) {
  const float x = p * WLEN;
  const uint32_t i0 = (uint32_t)x;
  const float f = x - (float)i0;
  const uint32_t i = i0 & (WLEN - 1);  /* p rounding up to 1.0 wraps to 0 */
  return ((float)t[i] + f * (float)(t[i + 1] - t[i])) * (1.f / 32767.f);
}

static inline uint32_t level_for(float w) {
  /* highest harmonic must stay below ~0.45 * sample rate */
  float top = (float)MAXHARM * w;
  uint32_t lv = 0;
  while (top > 0.45f && lv < NLEVELS - 1) { top *= 0.5f; lv++; }
  return lv;
}

/* morph through the waves at position pos (0..1) */
static inline float scan(float pos, uint32_t lv, float p) {
  const float x = pos * (NWAVES - 1);
  uint32_t i = (uint32_t)x;
  if (i > NWAVES - 2) i = NWAVES - 2;
  const float f = x - (float)i;
  const float a = tab(k_tables[i][lv], p);
  const float b = tab(k_tables[i + 1][lv], p);
  return a + f * (b - a);
}

static inline float bend(float p, float amt) {
  const float m = 0.5f - 0.48f * amt;
  return p < m ? p * (0.5f / m) : 0.5f + (p - m) * (0.5f / (1.f - m));
}

static inline float fold(float x) {
  /* triangle fold into [-1, 1] */
  x = (x + 1.f) * 0.25f;
  x -= (float)(int32_t)x;
  if (x < 0.f) x += 1.f;
  return 1.f - 4.f * fabsf(x - 0.5f) ;
}

static inline float voice(float pos, float w, float p) {
  switch (s.warp_type) {
  case 1: /* bend: phase distortion */
    return scan(pos, level_for(w * (1.f + 3.f * s.warp)), bend(p, s.warp));
  case 2: { /* sync: hard-synced slave up to 8x */
    const float r = 1.f + 7.f * s.warp;
    float q = p * r;
    q -= (float)(uint32_t)q;
    return scan(pos, level_for(w * r), q);
  }
  default:
    return scan(pos, level_for(w), p);
  }
}

void OSC_INIT(uint32_t platform, uint32_t api) {
  (void)platform; (void)api;
  s.shape = 0.f; s.warp = 0.f; s.detune = 0.f; s.sub = 0.f; s.drive = 0.f;
  s.warp_type = 0;
}

void OSC_CYCLE(const user_osc_param_t *const params, int32_t *yn, const uint32_t frames) {
  const float w = osc_w0f_for_note(params->pitch >> 8, params->pitch & 0xFF);
  const float w2 = w * (1.f + 0.0175f * s.detune);   /* up to ~30 cents */
  const float lfo = q31_to_f32(params->shape_lfo);
  float lfoz = s.lfoz;
  const float lfo_inc = (lfo - lfoz) / frames;
  float phi = s.phi, phi2 = s.phi2, phisub = s.phisub;
  const float dmix = s.detune >= 0.1f ? 0.5f : 5.f * s.detune;  /* fade the copy in */
  const float gain = 1.f + 4.f * s.drive;
  const uint32_t crush = s.warp_type == 3;
  const uint32_t hold_len = 1 + (uint32_t)(s.warp * s.warp * 40.f);
  const float bits = 4096.f / (1.f + 255.f * s.warp * s.warp);

  for (uint32_t n = 0; n < frames; n++) {
    float pos = s.shape + lfoz;
    pos = pos < 0.f ? 0.f : (pos > 1.f ? 1.f : pos);
    float x = voice(pos, w, phi);
    if (dmix > 0.f) x = (1.f - dmix) * x + dmix * voice(pos, w2, phi2);
    if (s.warp_type == 0 && s.warp > 0.f) x = fold(x * (1.f + 4.f * s.warp));
    if (crush && s.warp > 0.f) {
      if (s.hold_n == 0) { s.hold = si_roundf(x * bits) / bits; s.hold_n = hold_len; }
      s.hold_n--;
      x = s.hold;
    }
    x += s.sub * osc_sinf(phisub);
    if (s.drive > 0.f) {
      x *= gain;
      x = x > 3.f ? 3.f : (x < -3.f ? -3.f : x);
      x = x * (27.f + x * x) / (27.f + 9.f * x * x);
    }
    yn[n] = f32_to_q31(clip1m1f(x * 0.8f));
    phi += w;  phi -= (uint32_t)phi;
    phi2 += w2; phi2 -= (uint32_t)phi2;
    phisub += 0.5f * w; phisub -= (uint32_t)phisub;
    lfoz += lfo_inc;
  }
  s.phi = phi; s.phi2 = phi2; s.phisub = phisub; s.lfoz = lfoz;
}

void OSC_NOTEON(const user_osc_param_t *const params) {
  (void)params;
  s.phi = 0.f; s.phi2 = 0.f; s.phisub = 0.f; s.hold_n = 0;
}

void OSC_NOTEOFF(const user_osc_param_t *const params) { (void)params; }

void OSC_PARAM(uint16_t index, uint16_t value) {
  switch (index) {
  case k_user_osc_param_id1: s.warp_type = value > 3 ? 3 : value; break;
  case k_user_osc_param_id2: s.detune = value * 0.01f; break;
  case k_user_osc_param_id3: s.sub = value * 0.01f; break;
  case k_user_osc_param_id4: s.drive = value * 0.01f; break;
  case k_user_osc_param_shape: s.shape = param_val_to_f32(value); break;
  case k_user_osc_param_shiftshape: s.warp = param_val_to_f32(value); break;
  default: break;
  }
}
"""


def _c_tables(waves: list[list[float]]) -> str:
    out = []
    for wi, w in enumerate(waves):
        lv_strs = []
        for lv in mip_levels(w):
            vals = [max(-32767, min(32767, round(x * 32767))) for x in lv]
            vals.append(vals[0])  # guard sample for interpolation
            rows = [", ".join(str(v) for v in vals[i:i + 16]) for i in range(0, len(vals), 16)]
            lv_strs.append("    {" + ",\n     ".join(rows) + "}")
        out.append(f"  {{ /* wave {wi + 1} */\n" + ",\n".join(lv_strs) + "\n  }")
    return ",\n".join(out)


def c_source(design: dict) -> str:
    d = validate(design)
    subs = {"@NAME@": d["name"], "@NWAVES@": str(len(d["waves"])), "@LEVELS@": str(LEVELS),
            "@WAVE_LEN@": str(WAVE_LEN), "@MAX_HARM@": str(MAX_HARM), "@TABLES@": _c_tables(d["waves"])}
    src = OSC_C
    for k, v in subs.items():
        src = src.replace(k, v)
    return src


def manifest(design: dict) -> dict:
    d = validate(design)
    return {"header": {
        "platform": "minilogue-xd",
        "module": "osc",
        "api": "1.1-0",
        "dev_id": 0,
        "prg_id": zlib.crc32(d["name"].encode()) & 0x7FFFFFFF,
        "version": "1.0-0",
        "name": d["name"],
        "num_param": len(PARAMS),
        "params": [list(p) for p in PARAMS],
    }}


def project_files(design: dict) -> dict[str, str]:
    d = validate(design)
    proj = slug(d["name"])
    return {
        "manifest.json": json.dumps(manifest(d), indent=4) + "\n",
        "project.mk": f"PROJECT = {proj}\nUCSRC = osc.c\nUCXXSRC =\nUINCDIR =\nUDEFS =\nULIB =\nULIBDIR =\n",
        "osc.c": c_source(d),
        "design.json": json.dumps(d) + "\n",
    }


SOURCE_README = """\
Wavetable oscillator generated by xdmanager.

To build it yourself with KORG's logue SDK (https://github.com/korginc/logue-sdk):

  cp -r logue-sdk/platform/minilogue-xd/dummy-osc logue-sdk/platform/minilogue-xd/{proj}
  cp manifest.json project.mk osc.c logue-sdk/platform/minilogue-xd/{proj}/
  cd logue-sdk/platform/minilogue-xd/{proj} && make install

Then load {proj}.mnlgxdunit with the minilogue xd Sound Librarian.

Edit menu: Warp Type (1 Fold, 2 Bend, 3 Sync, 4 Crush), Detune, Sub Osc, Drive.
Shape = morph through the waves, Shift+Shape = warp amount.
"""


def source_zip(design: dict) -> bytes:
    d = validate(design)
    proj = slug(d["name"])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for fn, body in project_files(d).items():
            z.writestr(f"{proj}/{fn}", body)
        z.writestr(f"{proj}/README.txt", SOURCE_README.format(proj=proj))
    return buf.getvalue()


# ---------------------------------------------------------------- designs on disk
class Store:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, name: str, ext: str) -> Path:
        return self.root / f"{slug(name)}{ext}"

    def list(self) -> list[dict]:
        if not self.root.exists():
            return []
        out = []
        for p in sorted(self.root.glob("*.json")):
            try:
                d = json.loads(p.read_text())
            except (OSError, ValueError):
                continue
            unit = p.with_suffix(".mnlgxdunit")
            out.append({"name": d.get("name", p.stem), "waves": len(d.get("waves", [])),
                        "built": unit.exists() and unit.stat().st_mtime >= p.stat().st_mtime})
        return out

    def load(self, name: str) -> dict:
        p = self._path(name, ".json")
        if not p.exists():
            raise KeyError(name)
        return json.loads(p.read_text())

    def save(self, design: dict) -> dict:
        d = validate(design)
        self.root.mkdir(parents=True, exist_ok=True)
        self._path(d["name"], ".json").write_text(json.dumps(d))
        return d

    def delete(self, name: str) -> None:
        for ext in (".json", ".mnlgxdunit"):
            self._path(name, ext).unlink(missing_ok=True)

    def unit_path(self, name: str) -> Path:
        return self._path(name, ".mnlgxdunit")


# ---------------------------------------------------------------- building
class Builder:
    """Runs one Docker build at a time in a background thread."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.lock = threading.Lock()
        self.running = False
        self.log: list[str] = []
        self.error: str | None = None
        self.result: dict | None = None

    def status(self) -> dict:
        return {"running": self.running, "log": self.log[-400:], "error": self.error,
                "result": self.result, "docker": shutil.which("docker") is not None}

    def start(self, design: dict) -> None:
        d = validate(design)
        with self.lock:
            if self.running:
                raise RuntimeError("a build is already running")
            self.running, self.log, self.error, self.result = True, [], None, None
        threading.Thread(target=self._run, args=(d,), daemon=True).start()

    def _say(self, line: str) -> None:
        self.log.append(line.rstrip("\n"))

    def _stream(self, cmd: list[str], stdin: str | None = None) -> int:
        self._say("$ " + " ".join(cmd))
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if stdin is not None:
            p.stdin.write(stdin)
            p.stdin.close()
        for line in p.stdout:
            self._say(line)
        return p.wait()

    def _run(self, d: dict) -> None:
        try:
            docker = shutil.which("docker")
            if not docker:
                raise RuntimeError("Docker is not installed (or not on PATH)")
            if subprocess.run([docker, "info"], capture_output=True).returncode != 0:
                raise RuntimeError("Docker is installed but not running - start Docker Desktop")
            if subprocess.run([docker, "image", "inspect", IMAGE], capture_output=True).returncode != 0:
                self._say("First build: creating the logue SDK image (a few minutes, once only)…")
                if self._stream([docker, "build", "-t", IMAGE, "-"], stdin=DOCKERFILE) != 0:
                    raise RuntimeError("could not build the logue SDK Docker image (see log)")
            self.store.save(d)
            with tempfile.TemporaryDirectory(prefix="xdosc-") as tmp:
                src = Path(tmp, "src")
                src.mkdir()
                for fn, body in project_files(d).items():
                    if fn != "design.json":
                        (src / fn).write_text(body)
                if self._stream([docker, "run", "--rm", "-v", f"{tmp}:/project", IMAGE]) != 0:
                    raise RuntimeError("compile failed (see log)")
                units = list(Path(tmp, "out").glob("*.mnlgxdunit"))
                if not units:
                    raise RuntimeError("build finished but produced no .mnlgxdunit")
                data = units[0].read_bytes()
            payload = check_unit(data)
            dest = self.store.unit_path(d["name"])
            dest.write_bytes(data)
            self.result = {"name": d["name"], "file": dest.name, "payload": payload}
            self._say(f"✓ Built {dest.name} ({payload} byte payload of 32768)")
        except Exception as e:
            self.error = str(e)
            self._say("✗ " + str(e))
        finally:
            self.running = False


def check_unit(data: bytes) -> int:
    """Sanity-check a .mnlgxdunit archive; returns the payload size."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        man = next((n for n in names if n.endswith("/manifest.json")), None)
        pay = next((n for n in names if n.endswith("/payload.bin")), None)
        if not man or not pay:
            raise ValueError("unit is missing manifest.json or payload.bin")
        json.loads(z.read(man))
        size = len(z.read(pay))
    if size > 32 * 1024:
        raise ValueError(f"payload is {size} bytes; the minilogue xd allows 32768")
    return size
