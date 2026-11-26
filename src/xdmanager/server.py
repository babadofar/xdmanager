"""FastAPI backend: exposes the library and synth to the browser UI."""

from __future__ import annotations

import threading
import traceback
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import sysex
from .device import DeviceError, FakeSynth, MidoTransport, Synth, list_ports
from .library import Library
from .files import programs_from_file, write_librarian

STATIC = Path(__file__).parent / "static"


class ConnectReq(BaseModel):
    input: str | None = None
    output: str | None = None
    channel: int = 0
    demo: bool = False


class PullReq(BaseModel):
    indices: list[int] | None = None
    adopt: bool = True  # overwrite working copy with what was read


class SlotReq(BaseModel):
    slot: int


class TwoReq(BaseModel):
    src: int
    dst: int


class BlockReq(BaseModel):
    indices: list[int]
    dst: int


class RenameReq(BaseModel):
    slot: int
    name: str


class Job:
    def __init__(self) -> None:
        self.name: str | None = None
        self.done = 0
        self.total = 0
        self.error: str | None = None
        self.message: str | None = None
        self.running = False

    def as_dict(self) -> dict:
        return vars(self).copy()


class State:
    def __init__(self, home: Path | None = None) -> None:
        self.lib = Library(home)
        self.lib.load()
        self.synth: Synth | None = None
        self.port_info: dict | None = None
        self.job = Job()
        self.lock = threading.RLock()


def create_app(home: Path | None = None) -> FastAPI:
    app = FastAPI(title="xdmanager")
    st = State(home)
    app.state.st = st

    def mutate(fn, *args):
        with st.lock:
            if st.job.running:
                raise HTTPException(409, "busy: " + (st.job.name or ""))
            try:
                fn(*args)
            except (IndexError, ValueError) as e:
                raise HTTPException(400, str(e))
            st.lib.save()
        return state()

    def require_synth() -> Synth:
        if st.synth is None:
            raise HTTPException(400, "not connected to a synth")
        return st.synth

    def run_job(name: str, work) -> None:
        with st.lock:
            if st.job.running:
                raise HTTPException(409, "busy: " + (st.job.name or ""))
            st.job = Job()
            st.job.name, st.job.running = name, True

        def runner():
            try:
                st.job.message = work(st.job)
            except Exception as e:  # surfaced to the UI
                st.job.error = f"{type(e).__name__}: {e}"
                traceback.print_exc()
            finally:
                with st.lock:
                    st.lib.save()
                st.job.running = False

        threading.Thread(target=runner, daemon=True).start()

    # ---- state ------------------------------------------------------------
    @app.get("/api/state")
    def state():
        lib = st.lib
        changed = set(lib.changed_slots())
        return {
            "slots": [
                None if p is None else {
                    "name": p.name,
                    "digest": p.digest,
                    "changed": i in changed,
                    "onDevice": lib.device[i] is not None,
                }
                for i, p in enumerate(lib.slots)
            ],
            "changedCount": len(changed),
            "canUndo": lib.can_undo,
            "canRedo": lib.can_redo,
            "connected": st.port_info,
            "job": st.job.as_dict(),
        }

    @app.get("/api/job")
    def job():
        return st.job.as_dict()

    # ---- connection -------------------------------------------------------
    @app.get("/api/ports")
    def ports():
        try:
            return list_ports()
        except Exception as e:
            return {"inputs": [], "outputs": [], "error": str(e)}


    @app.post("/api/connect")
    def connect(req: ConnectReq):
        with st.lock:
            if st.synth:
                st.synth.close()
                st.synth = None
            try:
                t = FakeSynth() if req.demo else MidoTransport(req.input, req.output)
            except DeviceError as e:
                st.port_info = None
                raise HTTPException(404, str(e))
            st.synth = Synth(t, channel=req.channel)
            st.port_info = {"input": t.in_name, "output": t.out_name,
                            "channel": req.channel, "demo": req.demo}
        return state()

    @app.post("/api/disconnect")
    def disconnect():
        with st.lock:
            if st.synth:
                st.synth.close()
            st.synth, st.port_info = None, None
        return state()

    # ---- sync -------------------------------------------------------------

    @app.post("/api/pull")
    def pull(req: PullReq):
        synth = require_synth()

        def work(job: Job):
            idx = req.indices if req.indices is not None else list(range(sysex.NUM_PROGRAMS))
            job.total = len(idx)
            for k, i in enumerate(idx):
                p = synth.read_program(i)
                with st.lock:
                    st.lib.set_from_device(i, p)
                    if req.adopt:
                        st.lib.slots[i] = p.copy()
                job.done = k + 1
            return f"Read {len(idx)} programs"

        run_job("pull", work)
        return st.job.as_dict()

    @app.post("/api/push")
    def push():
        synth = require_synth()
        with st.lock:
            todo = st.lib.changed_slots()
            unknown = [i for i in todo if st.lib.device[i] is None]
        if not todo:
            raise HTTPException(400, "nothing to push")
        if unknown:
            raise HTTPException(
                400,
                f"{len(unknown)} target slot(s) have not been read from the synth yet "
                f"(e.g. {unknown[0] + 1}); pull them first so they can be backed up",
            )

        def work(job: Job):
            backup = st.lib.backup_device()
            job.total = len(todo)
            for k, i in enumerate(todo):
                with st.lock:
                    p = st.lib.slots[i].copy()
                synth.write_program(i, p)
                with st.lock:
                    st.lib.set_from_device(i, p)
                job.done = k + 1
            return f"Wrote {len(todo)} programs (backup: {backup.name})"

        run_job("push", work)
        return st.job.as_dict()


    @app.post("/api/audition")
    def audition(req: SlotReq):
        synth = require_synth()
        p = st.lib.slots[req.slot]
        if p is None:
            raise HTTPException(400, "empty slot")
        try:
            synth.audition(p)
        except DeviceError as e:
            raise HTTPException(502, str(e))
        return {"ok": True}

    # ---- reorganisation ---------------------------------------------------



    @app.post("/api/swap")
    def swap(r: TwoReq):
        return mutate(st.lib.swap, r.src, r.dst)

    @app.post("/api/move")
    def move(r: TwoReq):
        return mutate(st.lib.move, r.src, r.dst)

    @app.post("/api/move_block")
    def move_block(r: BlockReq):
        return mutate(st.lib.move_block, r.indices, r.dst)

    @app.post("/api/copy")
    def copy(r: TwoReq):
        return mutate(st.lib.copy, r.src, r.dst)

    @app.post("/api/rename")
    def rename(r: RenameReq):
        return mutate(st.lib.rename, r.slot, r.name)

    @app.post("/api/revert")
    def revert(r: SlotReq):
        return mutate(st.lib.revert, r.slot)

    @app.post("/api/undo")
    def undo():
        return mutate(st.lib.undo)

    @app.post("/api/redo")
    def redo():
        return mutate(st.lib.redo)

    # ---- import / export --------------------------------------------------
    def _download(body: bytes, fname: str) -> Response:
        return Response(body, media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{fname}"'})

    @app.get("/api/export/{slot}")
    def export_one(slot: int, fmt: str = "syx"):
        p = st.lib.slots[slot] if 0 <= slot < sysex.NUM_PROGRAMS else None
        if p is None:
            raise HTTPException(404, "empty slot")
        base = f"{slot + 1:03d}_{p.name.strip() or 'program'}"
        if fmt == "prog":
            return _download(write_librarian([p]), base + ".mnlgxdprog")
        body = bytes([0xF0, *sysex.current_program_dump(bytes(p.data)), 0xF7])
        return _download(body, base + ".syx")

    @app.get("/api/export_library")
    def export_library():
        slots = st.lib.slots
        missing = [i for i, p in enumerate(slots) if p is None]
        if missing:
            raise HTTPException(400, f"{len(missing)} slots are unknown (e.g. {missing[0] + 1}); pull all first")
        return _download(write_librarian(slots), "minilogue_xd.mnlgxdlib")

    @app.post("/api/import/{slot}")
    async def import_file(slot: int, file: UploadFile):
        raw = await file.read()
        try:
            progs = programs_from_file(raw)
        except ValueError as e:
            raise HTTPException(400, str(e))
        res = mutate(st.lib.put_many, slot, progs)
        res["imported"] = len(progs)
        return res

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app

