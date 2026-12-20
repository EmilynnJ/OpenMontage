"""Small private HTTP API so the FrameForge web app can drive the runner.

The web app (login, key vault, project screens) calls this worker; the worker
runs OpenMontage. Every request needs ``Authorization: Bearer <token>`` where
the token is ``FRAMEFORGE_WORKER_TOKEN`` (at least 32 characters). The token
and the approval secret never reach the AI director.

Run it with::

    FRAMEFORGE_WORKER_TOKEN=... FRAMEFORGE_APPROVAL_SECRET=... \\
        uvicorn frameforge.worker_api:app --host 0.0.0.0 --port 8787

Endpoints:

    POST /projects                       create + start a product-ad project
    GET  /projects/{id}                  status, pending approval, stage list
    POST /projects/{id}/run              resume a stopped or waiting run
    POST /projects/{id}/approvals        approve / revise / reject a stage
                                         (send the pending "revision" to approve
                                         exactly what the owner looked at)
    POST /projects/{id}/stop             Stop button
    GET  /projects/{id}/files/{path}     review sheets and renders only
    GET  /health

The logic lives in :class:`WorkerService` (plain Python, testable without a
web server); the FastAPI app is a thin wrapper around it.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hmac
import json
import math
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

from PIL import Image, UnidentifiedImageError

from frameforge import PIPELINE

try:  # module scope: FastAPI resolves the string annotations against these globals
    from starlette.requests import Request
except ImportError:  # the service layer works without the web stack
    Request = Any  # type: ignore[misc,assignment]
from frameforge.product_photos import PHOTO_EXTENSIONS
from frameforge.runner import Runner

PROJECT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")  # the web app's ids; Runner checks again
MAX_PHOTO_BYTES = 15 * 1024 * 1024
MAX_PHOTOS = 20
# A small compressed file can still decode to a huge bitmap; refuse it before decoding.
MAX_PHOTO_PIXELS = 40_000_000
SERVABLE_PREFIXES = ("artifacts/asset_review/", "renders/")
MIN_TOKEN_LENGTH = 32
# Base64 is 4/3 the size of the bytes; anything longer than this is over the
# per-photo limit before it is decoded.
MAX_PHOTO_B64_CHARS = (MAX_PHOTO_BYTES * 4) // 3 + 8
MAX_BODY_BYTES = MAX_PHOTOS * MAX_PHOTO_B64_CHARS + 1024 * 1024


class ServiceError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class WorkerService:
    def __init__(self, *, state_dir: Optional[Path] = None, projects_dir: Optional[Path] = None, background: bool = True):
        self.state_dir = state_dir
        self.projects_dir = projects_dir
        self.background = background
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()

    def _runner(self, project_id: str) -> Runner:
        if not PROJECT_ID.match(project_id or ""):
            raise ServiceError(400, "project id must be 1-64 lowercase letters, digits, - or _")
        return Runner(project_id, state_dir=self.state_dir, projects_dir=self.projects_dir)

    def _existing(self, project_id: str) -> Runner:
        runner = self._runner(project_id)
        if not runner.load_state():
            raise ServiceError(404, "no such project")
        return runner

    # ---- actions ----

    def create_project(self, body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ServiceError(400, "send a JSON object")
        if not isinstance(body.get("project_id"), str):
            raise ServiceError(400, "project_id is required")
        runner = self._runner(body["project_id"])
        if runner.load_state():
            raise ServiceError(409, "project already exists")
        for field in ("title", "product_sheet", "on_screen_text"):
            if not isinstance(body.get(field), str) or not body[field].strip():
                raise ServiceError(400, f"{field} is required")
        for field in ("brief", "style"):
            if body.get(field) is not None and not isinstance(body[field], str):
                raise ServiceError(400, f"{field} must be text")
        if body.get("pipeline") not in (None, "", PIPELINE):
            # This service runs the product-ad pipeline and its gates only.
            raise ServiceError(400, f"pipeline must be {PIPELINE}")
        try:
            budget = float(body.get("budget_usd", 0))
        except (TypeError, ValueError):
            raise ServiceError(400, "budget_usd must be a number") from None
        if not math.isfinite(budget) or not 0 < budget <= 100:
            raise ServiceError(400, "budget_usd must be above 0 and at most 100")
        photos = body.get("photos") or []
        if not isinstance(photos, list) or not photos or len(photos) > MAX_PHOTOS:
            raise ServiceError(400, f"send between 1 and {MAX_PHOTOS} photos")
        names: set[str] = set()
        for i, photo in enumerate(photos):
            if not isinstance(photo, dict) or not isinstance(photo.get("base64"), str):
                raise ServiceError(400, f"photo {i + 1} must be an object with name and base64")
            if photo.get("name") is not None and not isinstance(photo["name"], str):
                raise ServiceError(400, f"photo {i + 1} name must be text")
            name = Path(photo.get("name") or f"photo-{i}.jpg").name
            if name.lower() in names:
                raise ServiceError(400, f"two photos are named {name}; give each photo its own name")
            names.add(name.lower())
            if len(photo["base64"]) > MAX_PHOTO_B64_CHARS:
                raise ServiceError(400, f"photo {name} is larger than 15 MB")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            photo_dir = tmp_path / "photos"
            photo_dir.mkdir()
            for i, photo in enumerate(photos):
                name = Path(photo.get("name") or f"photo-{i}.jpg").name
                if Path(name).suffix.lower() not in PHOTO_EXTENSIONS:
                    raise ServiceError(400, f"unsupported photo type: {name}")
                try:
                    data = base64.b64decode(photo["base64"], validate=True)
                except (binascii.Error, ValueError):
                    raise ServiceError(400, f"photo {name} is not valid base64") from None
                if not data or len(data) > MAX_PHOTO_BYTES:
                    raise ServiceError(400, f"photo {name} is empty or larger than 15 MB")
                (photo_dir / name).write_bytes(data)
                # Reject unreadable images before the project is created.
                try:
                    with Image.open(photo_dir / name) as img:
                        img.verify()
                    with Image.open(photo_dir / name) as img:
                        if img.width * img.height > MAX_PHOTO_PIXELS:
                            raise ServiceError(400, f"photo {name} has more than {MAX_PHOTO_PIXELS:,} pixels")
                        img.load()  # verify() does not decode the pixels; load() does
                except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
                    raise ServiceError(400, f"photo {name} is not a readable image") from None
            sheet = tmp_path / "product_sheet.md"
            sheet.write_text(str(body["product_sheet"]), encoding="utf-8")
            text = tmp_path / "on_screen_text.md"
            text.write_text(str(body["on_screen_text"]), encoding="utf-8")
            try:
                runner.start(
                    title=str(body["title"]),
                    brief=str(body.get("brief", "")),
                    product_sheet=sheet,
                    on_screen_text=text,
                    photos=photo_dir,
                    budget_usd=budget,
                    pipeline=PIPELINE,
                    style=body.get("style") or "apothecary-noir",
                )
            except (ValueError, RuntimeError) as exc:
                raise ServiceError(400, str(exc)) from None
        self.run_project(runner.project_id)
        return self.get_status(runner.project_id)

    def run_project(self, project_id: str) -> dict[str, Any]:
        runner = self._existing(project_id)
        with self._lock:
            thread = self._threads.get(project_id)
            if thread and thread.is_alive():
                return {"started": False, "reason": "already running"}

            requested_at = time.time()

            def target() -> None:
                nonlocal requested_at
                # Re-run while an approval for the waiting stage is in the inbox, so
                # one that arrives while the last run is unwinding is not stranded.
                for _ in range(10):
                    try:
                        # A Stop pressed after this request (even before the run starts) still counts.
                        state = runner.run(wait=False, requested_at=requested_at)
                    except RuntimeError as exc:
                        if "already running" in str(exc):
                            runner.event("run_skipped", reason="already running")
                            return
                        self._record_run_error(runner, exc)
                        return
                    except Exception as exc:  # noqa: BLE001 - every failure must leave a visible state
                        self._record_run_error(runner, exc)
                        return
                    requested_at = time.time()
                    waiting = state.get("waiting_for") if state.get("status") == "awaiting_approval" else None
                    if not waiting or not any(a.stage == waiting for a in runner.queue.pending()):
                        return

            if not self.background:
                target()
                return {"started": True}
            thread = threading.Thread(target=target, name=f"frameforge-{project_id}", daemon=True)
            self._threads[project_id] = thread
            thread.start()
        return {"started": True}

    def submit_approval(self, project_id: str, body: dict[str, Any]) -> dict[str, Any]:
        runner = self._existing(project_id)
        stage = str(body.get("stage", ""))
        decision = str(body.get("decision", ""))
        state = runner.load_state()
        from lib.checkpoint import get_pipeline_stages

        if stage not in get_pipeline_stages(state["pipeline"]):
            raise ServiceError(400, f"unknown stage: {stage}")
        try:
            revision = body.get("revision")
            if revision is not None and not isinstance(revision, str):
                raise ValueError("revision must be text")
            approval = runner.submit_approval(
                stage, decision, str(body.get("notes", ""))[:4000], str(body.get("by", "owner"))[:80], revision,
            )
        except ValueError as exc:
            raise ServiceError(400, str(exc)) from None
        self.run_project(project_id)
        return {"approval_id": approval.approval_id, "stage": stage, "decision": decision}

    @staticmethod
    def _record_run_error(runner: Runner, exc: Exception) -> None:
        from frameforge.director import redact

        message = redact(f"{type(exc).__name__}: {exc}")
        runner.event("run_error", error=message)
        with contextlib.suppress(Exception):
            state = runner.load_state()
            if state and state.get("status") in ("running", "ready"):
                state["status"] = "run_error"
                state["detail"] = {"error": message}
                runner.save_state(state)

    def stop_project(self, project_id: str) -> dict[str, Any]:
        self._existing(project_id).request_stop()
        return {"stop_requested": True}

    def get_status(self, project_id: str) -> dict[str, Any]:
        status = self._existing(project_id).status()
        state = dict(status.get("state") or {})
        state.pop("session_id", None)
        status["state"] = state
        status["running"] = bool(self._threads.get(project_id) and self._threads[project_id].is_alive())
        return status

    def file_path(self, project_id: str, rel: str) -> Path:
        runner = self._existing(project_id)
        base = runner.project_dir.resolve()
        path = (base / rel.lstrip("/")).resolve()
        if base not in path.parents:
            raise ServiceError(403, "only review sheets and renders can be downloaded")
        inside = path.relative_to(base).as_posix()
        if not inside.startswith(SERVABLE_PREFIXES):
            raise ServiceError(403, "only review sheets and renders can be downloaded")
        if not path.is_file():
            raise ServiceError(404, "file not found")
        return path


def _token() -> str:
    token = os.environ.get("FRAMEFORGE_WORKER_TOKEN", "")
    if len(token) < MIN_TOKEN_LENGTH:
        raise RuntimeError(f"Set FRAMEFORGE_WORKER_TOKEN to a random value of at least {MIN_TOKEN_LENGTH} characters")
    return token


def authorized(header: Optional[str], token: str) -> bool:
    if not header or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[len("Bearer "):].encode(), token.encode())


def create_app(service: Optional[WorkerService] = None, token: Optional[str] = None):
    from fastapi import Depends, FastAPI, Header, HTTPException
    from fastapi.responses import FileResponse, JSONResponse

    from frameforge.approvals import SECRET_ENV

    if not os.environ.get(SECRET_ENV):
        # A served worker never falls back to a secret file in the state folder.
        raise RuntimeError(f"{SECRET_ENV} must be set for the worker")
    service = service or WorkerService()
    token = token if token is not None else _token()
    if len(token) < MIN_TOKEN_LENGTH:
        raise RuntimeError(f"the worker token must be at least {MIN_TOKEN_LENGTH} characters")
    app = FastAPI(title="FrameForge worker", docs_url=None, redoc_url=None, openapi_url=None)

    def require_token(authorization: Optional[str] = Header(default=None)) -> None:
        if not authorized(authorization, token):
            raise HTTPException(status_code=401, detail="unauthorized")

    @app.exception_handler(ServiceError)
    async def _service_error(_request: Request, exc: ServiceError):
        return JSONResponse(status_code=exc.status, content={"detail": exc.message})

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/projects", dependencies=[Depends(require_token)])
    async def create(request: Request):
        length = request.headers.get("content-length")
        if length is None or not length.isdigit() or int(length) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="send the request with a Content-Length under the upload limit")
        body = await request.body()
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="request too large")
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            raise HTTPException(status_code=400, detail="send a JSON object") from None
        # Decoding and resizing photos is slow, blocking work: keep it off the event loop.
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(service.create_project, data)

    @app.get("/projects/{project_id}", dependencies=[Depends(require_token)])
    def status(project_id: str):
        return service.get_status(project_id)

    @app.post("/projects/{project_id}/run", dependencies=[Depends(require_token)])
    def run(project_id: str):
        return service.run_project(project_id)

    @app.post("/projects/{project_id}/approvals", dependencies=[Depends(require_token)])
    async def approve(project_id: str, request: Request):
        return service.submit_approval(project_id, await request.json())

    @app.post("/projects/{project_id}/stop", dependencies=[Depends(require_token)])
    def stop(project_id: str):
        return service.stop_project(project_id)

    @app.get("/projects/{project_id}/files/{rel:path}", dependencies=[Depends(require_token)])
    def files(project_id: str, rel: str):
        return FileResponse(service.file_path(project_id, rel))

    return app


def __getattr__(name: str):
    # ``uvicorn frameforge.worker_api:app`` builds the app on first access, so
    # importing this module (tests, tools) never needs the token.
    if name == "app":
        return create_app()
    raise AttributeError(name)
