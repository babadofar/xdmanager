import io
import json
import math
import os
import shutil
import subprocess
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from xdmanager import osc
from xdmanager.server import create_app

N = osc.WAVE_LEN
SINE = [math.sin(2 * math.pi * k / N) for k in range(N)]
SAW = [1 - 2 * k / N for k in range(N)]
SQUARE = [1.0 if k < N // 2 else -1.0 for k in range(N)]
DESIGN = {"name": "Test Osc", "waves": [SINE, SAW, SQUARE]}


def test_validate_cleans_and_rejects():
    d = osc.validate({"name": "  Héllo/World!!  long name", "waves": [SINE, SAW]})
    assert d["name"] == "HlloWorld lo"
    with pytest.raises(ValueError):
        osc.validate({"name": "", "waves": [SINE, SAW]})
    with pytest.raises(ValueError):
        osc.validate({"name": "x", "waves": [SINE]})
    with pytest.raises(ValueError):
        osc.validate({"name": "x", "waves": [SINE] * (osc.MAX_WAVES + 1)})
    with pytest.raises(ValueError):
        osc.validate({"name": "x", "waves": [SINE, SAW[:-1]]})
    with pytest.raises(ValueError):
        osc.validate({"name": "x", "waves": [SINE, [float("nan")] * N]})
    # overshooting waves are scaled down, not clipped
    loud = osc.validate({"name": "x", "waves": [[2 * x for x in SINE], SAW]})["waves"][0]
    assert max(loud) == pytest.approx(1.0)
    assert loud[10] == pytest.approx(SINE[10])


def test_mip_levels_are_band_limited():
    levels = osc.mip_levels(SAW)
    assert len(levels) == osc.LEVELS
    assert max(abs(x) for lv in levels for x in lv) == pytest.approx(1.0)
    for k, lv in enumerate(levels):
        limit = osc.MAX_HARM >> k
        coef = osc.harmonics(lv)
        above = max(math.hypot(a, b) for a, b in coef[limit:]) if limit < osc.MAX_HARM else 0.0
        assert above < 1e-9, (k, above)
        # saw harmonics fall off as 1/h; the highest kept one is still there
        assert math.hypot(*coef[limit - 1]) > 0.1 / limit


def test_c_source_and_manifest():
    src = osc.c_source(DESIGN)
    assert "#define NWAVES 3" in src
    assert src.count("/* wave ") == 3
    assert "@" not in src.replace("@NAME@", "")  # every placeholder substituted
    m = osc.manifest(DESIGN)["header"]
    assert m["platform"] == "minilogue-xd" and m["module"] == "osc"
    assert m["name"] == "Test Osc" and m["num_param"] == len(m["params"]) <= 6
    for name, lo, hi, _ in m["params"]:
        assert len(name) <= 10 and -100 <= lo < hi <= 100


def test_source_zip():
    z = zipfile.ZipFile(io.BytesIO(osc.source_zip(DESIGN)))
    names = set(z.namelist())
    assert {"test_osc/osc.c", "test_osc/manifest.json", "test_osc/project.mk", "test_osc/README.txt"} <= names
    assert "PROJECT = test_osc" in z.read("test_osc/project.mk").decode()


def test_check_unit():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x/manifest.json", json.dumps(osc.manifest(DESIGN)))
        z.writestr("x/payload.bin", b"\0" * 1000)
    assert osc.check_unit(buf.getvalue()) == 1000


# A stand-in for the logue SDK headers so the generated DSP can run on the host.
STUB_H = r"""
#include <stdint.h>
#include <math.h>
typedef int32_t q31_t;
typedef struct { int32_t shape_lfo; uint16_t pitch, cutoff, resonance, reserved0[3]; } user_osc_param_t;
enum { k_user_osc_param_id1, k_user_osc_param_id2, k_user_osc_param_id3, k_user_osc_param_id4,
       k_user_osc_param_id5, k_user_osc_param_id6, k_user_osc_param_shape, k_user_osc_param_shiftshape };
#define param_val_to_f32(val) ((uint16_t)val * 9.77517106549365e-004f)
#define q31_to_f32(q) ((float)(q) * 4.65661287307739e-010f)
#define f32_to_q31(f) ((q31_t)((float)(f) * (float)0x7FFFFFFF))
static inline float clip1m1f(float x) { return x > 1.f ? 1.f : (x < -1.f ? -1.f : x); }
static inline float si_roundf(float x) { return (float)((int32_t)(x + copysignf(0.5f, x))); }
static inline float osc_sinf(float x) { return sinf(6.283185307f * x); }
static inline float osc_w0f_for_note(uint8_t n, uint8_t m) { (void)m; return 440.f * powf(2.f, (n - 69) / 12.f) / 48000.f; }
#define OSC_INIT osc_init
#define OSC_CYCLE osc_cycle
#define OSC_NOTEON osc_noteon
#define OSC_NOTEOFF osc_noteoff
#define OSC_PARAM osc_param
"""

MAIN_C = r"""
#include <stdio.h>
#include <stdlib.h>
#include "userosc.h"
void osc_init(uint32_t, uint32_t); void osc_cycle(const user_osc_param_t *const, int32_t *, const uint32_t);
void osc_noteon(const user_osc_param_t *const); void osc_param(uint16_t, uint16_t);
int main(int argc, char **argv) {
  (void)argc;
  user_osc_param_t p = {0};
  p.pitch = atoi(argv[1]) << 8;
  p.shape_lfo = 0x20000000;
  osc_init(0, 0);
  osc_param(k_user_osc_param_shape, atoi(argv[2]));
  osc_param(k_user_osc_param_shiftshape, atoi(argv[3]));
  for (int i = 0; i < 4; i++) osc_param(i, atoi(argv[4 + i]));
  osc_noteon(&p);
  int32_t buf[64];
  for (int b = 0; b < 16; b++) { osc_cycle(&p, buf, 64); for (int i = 0; i < 64; i++) printf("%f\n", q31_to_f32(buf[i])); }
  return 0;
}
"""


@pytest.mark.skipif(shutil.which("cc") is None, reason="no host C compiler")
def test_generated_c_runs(tmp_path):
    (tmp_path / "userosc.h").write_text(STUB_H)
    (tmp_path / "main.c").write_text(MAIN_C)
    (tmp_path / "osc.c").write_text(osc.c_source(DESIGN))
    exe = tmp_path / "run"
    r = subprocess.run(["cc", "-O1", "-Wall", "-Wextra", "-Werror", "-o", str(exe),
                        str(tmp_path / "main.c"), str(tmp_path / "osc.c"), "-lm"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    # note, shape, shift-shape, warp type, detune, sub, drive
    for args in [(48, 0, 0, 0, 0, 0, 0), (60, 512, 700, 0, 0, 0, 0), (36, 800, 900, 1, 0, 0, 0),
                 (72, 1023, 1023, 2, 0, 0, 0), (60, 300, 600, 3, 0, 0, 0), (96, 100, 0, 0, 100, 100, 100),
                 (127, 1023, 1023, 2, 50, 0, 0)]:
        out = subprocess.run([str(exe), *map(str, args)], capture_output=True, text=True, check=True).stdout
        ys = [float(x) for x in out.split()]
        assert len(ys) == 1024
        assert all(math.isfinite(y) and abs(y) <= 1.0 for y in ys), args
        assert max(abs(y) for y in ys) > 0.2, args


def test_osc_api(tmp_path):
    c = TestClient(create_app(tmp_path))
    info = c.get("/api/osc/info").json()
    assert info["waveLen"] == N and info["designs"] == []
    assert len(info["warpTypes"]) == 4

    r = c.post("/api/osc/save", json={"design": DESIGN}).json()
    assert r["name"] == "Test Osc"
    assert r["designs"] == [{"name": "Test Osc", "waves": 3, "built": False}]
    assert (tmp_path / "oscillators" / "test_osc.json").exists()
    assert c.get("/api/osc/design/Test Osc").json()["waves"][1][5] == pytest.approx(SAW[5])
    assert c.get("/api/osc/design/nope").status_code == 404

    r = c.post("/api/osc/source", json={"design": DESIGN})
    assert r.status_code == 200 and "test_osc_source.zip" in r.headers["content-disposition"]
    assert c.post("/api/osc/source", json={"design": {"name": "x", "waves": []}}).status_code == 400
    assert c.post("/api/osc/build", json={"design": {"name": "", "waves": [SINE, SAW]}}).status_code == 400
    assert c.get("/api/osc/unit/Test Osc").status_code == 404
    assert c.get("/api/osc/build").json()["running"] is False

    assert c.delete("/api/osc/design/Test Osc").json()["designs"] == []


@pytest.mark.skipif(not os.environ.get("XD_DOCKER_TEST"), reason="set XD_DOCKER_TEST=1 to run the Docker build")
def test_docker_build(tmp_path):
    c = TestClient(create_app(tmp_path))
    c.post("/api/osc/build", json={"design": DESIGN})
    for _ in range(1200):
        b = c.get("/api/osc/build").json()
        if not b["running"]:
            break
        time.sleep(0.5)
    assert b["error"] is None, "\n".join(b["log"])
    assert 0 < b["result"]["payload"] <= 32768
    r = c.get("/api/osc/unit/Test Osc")
    assert r.status_code == 200
    assert osc.check_unit(r.content) == b["result"]["payload"]
