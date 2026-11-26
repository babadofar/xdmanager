import time

from fastapi.testclient import TestClient

from xdmanager.server import create_app


def wait_job(c):
    for _ in range(200):
        j = c.get("/api/job").json()
        if not j["running"]:
            return j
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_demo_roundtrip(tmp_path):
    app = create_app(tmp_path)
    c = TestClient(app)
    assert c.get("/").status_code == 200

    st = c.post("/api/connect", json={"demo": True}).json()
    assert st["connected"]["demo"]

    # Pushing before pulling is refused (no backup possible)
    c.post("/api/pull", json={"indices": [0, 1, 2]})
    assert wait_job(c)["error"] is None
    st = c.get("/api/state").json()
    assert [s["name"] for s in st["slots"][:3]] == ["Prog 001", "Prog 002", "Prog 003"]
    assert st["slots"][3] is None

    st = c.post("/api/swap", json={"src": 0, "dst": 2}).json()
    assert st["changedCount"] == 2
    st = c.post("/api/rename", json={"slot": 1, "name": "Fat Bass"}).json()
    assert st["changedCount"] == 3

    # Copy into a slot we never read -> push must refuse
    c.post("/api/copy", json={"src": 1, "dst": 10})
    r = c.post("/api/push")
    assert r.status_code == 400 and "pull them first" in r.json()["detail"]
    c.post("/api/undo")

    c.post("/api/push")
    j = wait_job(c)
    assert j["error"] is None, j
    fake = app.state.st.synth.t
    assert [fake.memory[i].name for i in range(3)] == ["Prog 003", "Fat Bass", "Prog 001"]
    assert c.get("/api/state").json()["changedCount"] == 0
    assert list((tmp_path / "backups").glob("*.json"))

    syx = c.get("/api/export/1").content
    assert syx[0] == 0xF0 and syx[-1] == 0xF7
    st = c.post("/api/import/5", files={"file": ("x.syx", syx)}).json()
    assert st["slots"][5]["name"] == "Fat Bass"
