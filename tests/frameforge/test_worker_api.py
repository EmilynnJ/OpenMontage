import base64
import io

import pytest
from PIL import Image

from frameforge.worker_api import ServiceError, WorkerService, authorized


def _photo_b64():
    buf = io.BytesIO()
    Image.new("RGB", (400, 600), (50, 50, 50)).save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode()


def _body(**over):
    body = {"project_id": "ad-web", "title": "Spell vials", "brief": "62 s ad",
            "product_sheet": "Matte gray-black wax.", "on_screen_text": "Hand poured in Ohio\n",
            "budget_usd": 2, "photos": [{"name": "vial.jpg", "base64": _photo_b64()}]}
    body.update(over)
    return body


@pytest.fixture
def service(env, monkeypatch):
    monkeypatch.setenv("FAKE_PROJECT_DIR", str(env["projects"] / "ad-web"))
    return WorkerService(state_dir=env["state"], projects_dir=env["projects"], background=False)


def test_create_runs_to_the_first_gate_and_approvals_move_it_on(service):
    status = service.create_project(_body())
    assert status["state"]["status"] == "awaiting_approval"
    assert status["pending"]["stage"] == "proposal"
    assert "session_id" not in status["state"]

    service.submit_approval("ad-web", {"stage": "proposal", "decision": "approve"})
    assert service.get_status("ad-web")["pending"]["stage"] == "script"


def test_bad_requests_are_refused(service):
    with pytest.raises(ServiceError, match="project id"):
        service.create_project(_body(project_id="../etc"))
    with pytest.raises(ServiceError, match="budget"):
        service.create_project(_body(budget_usd=500))
    with pytest.raises(ServiceError, match="photo"):
        service.create_project(_body(photos=[{"name": "x.exe", "base64": "AAAA"}]))
    with pytest.raises(ServiceError, match="no such project"):
        service.get_status("nope")


def test_only_review_sheets_and_renders_can_be_downloaded(service, env):
    service.create_project(_body())
    sheet = env["projects"] / "ad-web" / "artifacts" / "asset_review" / "s01.png"
    sheet.parent.mkdir(parents=True, exist_ok=True)
    sheet.write_bytes(b"png")
    assert service.file_path("ad-web", "artifacts/asset_review/s01.png") == sheet.resolve()
    for rel in ["product_sheet.md", "../../state/ad-web/state.json", "renders/../product_sheet.md"]:
        with pytest.raises(ServiceError):
            service.file_path("ad-web", rel)


def test_bearer_token_check():
    token = "t" * 40
    assert authorized(f"Bearer {token}", token)
    assert not authorized(f"Bearer {'x' * 40}", token)
    assert not authorized(None, token)


def test_http_app_requires_the_token(service):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from frameforge.worker_api import create_app

    token = "s" * 40
    client = TestClient(create_app(service, token))
    assert client.get("/health").status_code == 200
    assert client.get("/projects/ad-web").status_code == 401
    assert client.post("/projects", json=_body()).status_code == 401
    created = client.post("/projects", json=_body(), headers={"Authorization": f"Bearer {token}"})
    assert created.status_code == 200
    assert created.json()["pending"]["stage"] == "proposal"


def test_an_unreadable_photo_is_refused_before_the_project_exists(service, env):
    bad = base64.b64encode(b"not really a jpeg").decode()
    with pytest.raises(ServiceError, match="not a readable image"):
        service.create_project(_body(photos=[{"name": "vial.jpg", "base64": bad}]))
    assert not (env["projects"] / "ad-web").exists()


def test_request_is_importable_at_module_scope_for_fastapi():
    import frameforge.worker_api as api

    assert "Request" in vars(api)


def test_malformed_requests_are_400s_not_crashes(service):
    for body in (["not", "an", "object"], _body(title=None), _body(photos=["x"]), _body(photos=[{"name": 3, "base64": ""}])):
        with pytest.raises(ServiceError) as err:
            service.create_project(body)
        assert err.value.status == 400
    twice = [{"name": "vial.jpg", "base64": _photo_b64()}, {"name": "VIAL.jpg", "base64": _photo_b64()}]
    with pytest.raises(ServiceError, match="named"):
        service.create_project(_body(photos=twice))
    with pytest.raises(ServiceError, match="pipeline"):
        service.create_project(_body(pipeline="cinematic"))
    with pytest.raises(ServiceError, match="larger"):
        service.create_project(_body(photos=[{"name": "big.jpg", "base64": "A" * (16 * 1024 * 1024 * 4 // 3)}]))


def test_a_damaged_photo_is_refused_before_the_project_exists(service, env):
    good = base64.b64decode(_photo_b64())
    damaged = base64.b64encode(good[: len(good) // 2]).decode()
    with pytest.raises(ServiceError, match="readable"):
        service.create_project(_body(photos=[{"name": "half.jpg", "base64": damaged}]))
    assert not (env["projects"] / "ad-web").exists()


def test_a_short_token_is_refused_even_when_passed_in(service):
    pytest.importorskip("fastapi")
    from frameforge.worker_api import create_app

    with pytest.raises(RuntimeError, match="at least"):
        create_app(service, "short")


def test_a_photo_with_too_many_pixels_is_refused_before_decoding(service, env, monkeypatch):
    import frameforge.worker_api as worker_api

    monkeypatch.setattr(worker_api, "MAX_PHOTO_PIXELS", 1000)
    with pytest.raises(ServiceError, match="pixels"):
        service.create_project(_body())
    assert not (env["projects"] / "ad-web").exists()
