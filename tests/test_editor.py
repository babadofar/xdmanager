import random

from fastapi.testclient import TestClient

from xdmanager import params, sound
from xdmanager.server import create_app


def test_param_offsets_unique_and_in_bounds():
    used = {}
    for p in params.PARAMS:
        for off in ([p.offset, p.offset + 1] if p.wide else [p.offset]):
            assert off not in used, f"{p.key} overlaps {used[off]}"
            assert 16 <= off < 1024
            used[off] = p.key


def test_init_matches_factory_values():
    v = params.read_all(sound.init_program().data)
    assert v["voice_mode_type"] == 4  # Poly
    assert v["vco1_level"] == 1023 and v["cutoff"] == 1023
    assert v["program_level"] == 102 and v["program_transpose"] == 13
    assert sound.init_program().name == "Init Program"


def test_little_endian_roundtrip():
    p = sound.init_program()
    params.write(p.data, {"cutoff": 0x2AB})
    assert p.data[60] == 0xAB and p.data[61] == 0x02
    assert params.BY_KEY["cutoff"].get(p.data) == 0x2AB


def test_templates_valid():
    for name in sound.TEMPLATES:
        p = sound.from_template(name)
        for prm in params.PARAMS:
            v = prm.get(p.data)
            assert prm.min <= v <= prm.max, (name, prm.key, v)


def test_randomize_and_mutate_stay_in_range():
    rng = random.Random(1)
    p = sound.init_program()
    for _ in range(50):
        p = sound.randomize(p, rng, include_fx=True)
        p = sound.mutate(p, 0.3, rng)
        for prm in params.PARAMS:
            v = prm.get(p.data)
            assert prm.min <= v <= prm.max, (prm.key, v)
            if prm.options:
                assert v in prm.options
        assert bytes(p.data[156:160]) == b"PRED"  # untouched headers


def test_morph_endpoints():
    a = sound.from_template("Fat Bass")
    b = sound.from_template("Warm Pad")
    assert sound.morph(a, b, 0) == a
    mid = params.read_all(sound.morph(a, b, 0.5).data)
    va, vb = params.read_all(a.data), params.read_all(b.data)
    assert min(va["cutoff"], vb["cutoff"]) <= mid["cutoff"] <= max(va["cutoff"], vb["cutoff"])


def test_editor_api_flow(tmp_path):
    app = create_app(tmp_path)
    c = TestClient(app)
    schema = c.get("/api/params").json()
    assert "Filter" in schema["groups"] and "Warm Pad" in schema["templates"]

    c.post("/api/connect", json={"demo": True})
    st = c.post("/api/editor/load", json={"template": "Pluck"}).json()
    assert st["name"] == "Pluck"
    fake = app.state.st.synth.t
    assert fake.edit_buffer.name == "Pluck"  # auditioned live

    st = c.post("/api/editor/set", json={"values": {"cutoff": 700}, "name": "My Pluck"}).json()
    assert st["values"]["cutoff"] == 700 and st["name"] == "My Pluck"
    assert c.post("/api/editor/set", json={"values": {"nope": 1}}).status_code == 400

    c.post("/api/editor/randomize", json={})
    st = c.post("/api/editor/back").json()
    assert st["values"]["cutoff"] == 700

    lib_state = c.post("/api/editor/save", json={"slot": 9}).json()
    assert lib_state["slots"][9]["name"] == "My Pluck"
    assert lib_state["slots"][9]["changed"]

    st = c.post("/api/editor/load", json={"slot": 9}).json()
    assert st["source"] == "slot 10"
