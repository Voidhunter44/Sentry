import asyncio
import logging
import queue

import pytest
from fastapi.testclient import TestClient

import app as sentry_app
from roaster import GENERIC_ROASTS

TOKEN = "test-token-0123456789abcdef"


class FakeVisionPipeline:
    def __init__(self):
        self.q = queue.Queue()
        self.started = False
        self.sensitivity = None

    async def start(self):
        self.started = True

    async def stop(self):
        self.q.put(None)  # unblock the events() consumer

    def push(self, kind, snapshot_jpeg=None, detail=""):
        self.q.put(sentry_app.vision.VisionEvent(
            kind=kind, snapshot_jpeg=snapshot_jpeg, detail=detail))

    async def events(self):
        while True:
            item = await asyncio.to_thread(self.q.get)
            if item is None:
                return
            yield item

    def set_sensitivity(self, value):
        self.sensitivity = value


class FakeHttpClient:
    def __init__(self):
        self.posts = []

    async def post(self, url, **kwargs):
        self.posts.append({"url": url, **kwargs})

        class Resp:
            status_code = 204
        return Resp()

    async def aclose(self):
        pass


def make_config(tmp_path, send_photos=False):
    return sentry_app.Config(
        auth_token=TOKEN,
        token_is_ephemeral=False,
        cooldown_seconds=15.0,
        alerts_log=str(tmp_path / "captures" / "alerts.jsonl"),
        captures_dir=str(tmp_path / "captures"),
        discord_webhook_url="https://discord.test/webhook/FAKE",
        discord_send_photos=send_photos,
    )


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.delenv("ROAST_API_KEY", raising=False)
    config = make_config(tmp_path)
    pipeline = FakeVisionPipeline()
    http = FakeHttpClient()
    monkeypatch.setattr(sentry_app.vision, "VisionPipeline", lambda **kw: pipeline)
    monkeypatch.setattr(sentry_app.httpx, "AsyncClient", lambda **kw: http)
    app = sentry_app.create_app(config)
    with TestClient(app) as client:
        yield client, pipeline, http, config


def auth(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


def login(client, token=TOKEN):
    return client.post("/login", data={"token": token}, follow_redirects=False)


def test_starts_disarmed_and_vision_started(rig):
    client, pipeline, _, _ = rig
    resp = client.get("/api/status", headers=auth())
    assert resp.status_code == 200
    body = resp.json()
    assert body["armed"] is False
    assert body["state"] == "disarmed"
    assert body["discord_enabled"] is True
    assert body["discord_photos_opt_in"] is False
    assert pipeline.started is True


def test_auth_required_and_no_query_token(rig):
    client, _, _, _ = rig
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers=auth("wrong")).status_code == 401
    assert client.get("/api/status", params={"token": TOKEN}).status_code == 401
    assert client.get("/", params={"token": TOKEN}, follow_redirects=False).status_code == 303
    assert client.get("/dashboard", params={"token": TOKEN}, follow_redirects=False).status_code == 303
    assert client.get("/", follow_redirects=False).status_code == 303
    assert client.get("/login").status_code == 200


def test_login_sets_session_cookie_and_grants_access(rig):
    client, _, _, _ = rig
    resp = login(client)
    assert resp.status_code == 303
    cookie = resp.cookies.get(sentry_app.SESSION_COOKIE)
    assert cookie
    assert resp.headers["set-cookie"].lower().find("httponly") >= 0
    assert resp.headers["set-cookie"].lower().find("samesite=strict") >= 0
    assert client.get("/", follow_redirects=False).status_code == 200
    assert client.get("/dashboard", follow_redirects=False).status_code == 200
    assert client.get("/api/status").status_code == 200
    assert login(client, "nope").status_code == 200  # login page with error
    client.post("/api/logout")
    assert client.get("/api/status").status_code == 401


def test_login_rate_limited(rig):
    client, _, _, _ = rig
    for _ in range(5):
        login(client, "wrong")
    resp = login(client, "wrong")
    assert b"Too many attempts" in resp.content
    # even a correct token is refused while throttled
    resp = login(client, TOKEN)
    assert b"Too many attempts" in resp.content


def test_ws_auth(rig):
    client, _, _, _ = rig
    with pytest.raises(Exception):
        with client.websocket_connect("/ws"):
            pass
    with pytest.raises(Exception):
        with client.websocket_connect(f"/ws?token={TOKEN}"):
            pass
    with client.websocket_connect("/ws", headers=auth()):
        pass
    login(client)
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json() == {"type": "state", "state": "disarmed"}


def test_arm_disarm_via_api_and_ws(rig):
    client, _, _, _ = rig
    login(client)
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["state"] == "disarmed"
        resp = client.post("/api/arm", headers=auth())
        assert resp.json() == {"armed": True, "state": "idle"}
        assert ws.receive_json() == {"type": "state", "state": "idle"}
        ws.send_json({"type": "disarm"})
        for _ in range(5):
            msg = ws.receive_json()
            if msg.get("state") == "disarmed":
                break
        assert msg["state"] == "disarmed"
    assert client.get("/api/status", headers=auth()).json()["armed"] is False


def test_unknown_face_alerts_with_generic_roast_and_text_only_discord(rig):
    client, pipeline, http, _ = rig
    client.post("/api/arm", headers=auth())
    login(client)
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()  # initial state
        pipeline.push("unknown_face", snapshot_jpeg=b"FAKEJPEGDATA", detail="face_not_in_whitelist")
        for _ in range(10):
            msg = ws.receive_json()
            if msg.get("type") == "roast":
                break
        roast = msg["text"]
        assert roast in GENERIC_ROASTS
        assert "FAKEJPEG" not in str(msg)
    assert client.get("/api/status", headers=auth()).json()["state"] == "unknown_alert"
    assert len(http.posts) == 1
    post = http.posts[0]
    assert "files" not in post
    assert roast in post["json"]["content"]
    alerts = client.get("/api/alerts", headers=auth()).json()["alerts"]
    assert len(alerts) == 1
    assert alerts[0]["detail"] == "face_not_in_whitelist"
    assert "FAKEJPEG" not in str(alerts)


def test_photo_opt_in_forwards_snapshot_to_discord(tmp_path, monkeypatch):
    monkeypatch.delenv("ROAST_API_KEY", raising=False)
    config = make_config(tmp_path, send_photos=True)
    pipeline = FakeVisionPipeline()
    http = FakeHttpClient()
    monkeypatch.setattr(sentry_app.vision, "VisionPipeline", lambda **kw: pipeline)
    monkeypatch.setattr(sentry_app.httpx, "AsyncClient", lambda **kw: http)
    app = sentry_app.create_app(config)
    import time
    with TestClient(app) as client:
        client.post("/api/arm", headers=auth())
        pipeline.push("unknown_face", snapshot_jpeg=b"FAKEJPEGDATA")
        for _ in range(50):
            if http.posts:
                break
            time.sleep(0.05)
    assert len(http.posts) == 1
    assert http.posts[0]["files"]["file"][1] == b"FAKEJPEGDATA"


def test_cooldown_suppresses_repeat_alerts(rig):
    import time
    client, pipeline, http, _ = rig
    client.post("/api/arm", headers=auth())
    pipeline.push("unknown_face", detail="first")
    for _ in range(50):
        if http.posts:
            break
        time.sleep(0.05)
    pipeline.push("unknown_face", detail="second-inside-cooldown")
    time.sleep(0.3)
    assert len(http.posts) == 1
    alerts = client.get("/api/alerts", headers=auth()).json()["alerts"]
    assert len(alerts) == 1


def test_events_ignored_while_disarmed(rig):
    import time
    client, pipeline, http, _ = rig
    pipeline.push("unknown_face", snapshot_jpeg=b"FAKEJPEGDATA")
    time.sleep(0.3)
    assert client.get("/api/status", headers=auth()).json()["state"] == "disarmed"
    assert http.posts == []
    assert client.get("/api/alerts", headers=auth()).json()["alerts"] == []


def test_trusted_face_returns_to_idle(rig):
    import time
    client, pipeline, http, _ = rig
    client.post("/api/arm", headers=auth())
    pipeline.push("face_detected")
    pipeline.push("trusted_face", detail="face_matched_whitelist")
    time.sleep(0.3)
    assert client.get("/api/status", headers=auth()).json()["state"] == "idle"
    assert http.posts == []


def test_config_update_and_validation(rig):
    client, pipeline, _, _ = rig
    resp = client.post("/api/config", headers=auth(),
                       json={"cooldown_seconds": 30, "sensitivity": 80})
    assert resp.status_code == 200
    assert resp.json()["updated"] == {"cooldown_seconds": 30.0, "sensitivity": 80}
    assert pipeline.sensitivity == 80
    assert client.post("/api/config", headers=auth(),
                       json={"cooldown_seconds": 0}).status_code == 400
    assert client.post("/api/config", headers=auth(),
                       json={"cooldown_seconds": "abc"}).status_code == 400
    assert client.post("/api/config", json={"cooldown_seconds": 30}).status_code == 401


def test_test_alert_endpoint(rig):
    client, _, http, _ = rig
    client.post("/api/arm", headers=auth())
    resp = client.post("/api/test/alert", headers=auth())
    assert resp.json()["ok"] is True
    assert client.get("/api/status", headers=auth()).json()["state"] == "unknown_alert"
    alerts = client.get("/api/alerts", headers=auth()).json()["alerts"]
    assert alerts and alerts[0]["detail"] == "manual_test"


def test_no_secrets_or_photos_in_logs(rig, caplog):
    import time
    client, pipeline, http, config = rig
    client.post("/api/arm", headers=auth())
    login(client)
    with caplog.at_level(logging.DEBUG):
        pipeline.push("unknown_face", snapshot_jpeg=b"FAKEJPEGDATA", detail="x")
        for _ in range(50):
            if http.posts:
                break
            time.sleep(0.05)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert TOKEN not in text
    assert "FAKEJPEG" not in text
    assert "discord.test/webhook" not in text


def test_camera_failure_leaves_server_running(tmp_path, monkeypatch):
    class BrokenPipeline:
        async def start(self):
            raise RuntimeError("no camera")

        async def stop(self):
            pass

        async def events(self):
            yield  # pragma: no cover

    monkeypatch.delenv("ROAST_API_KEY", raising=False)
    monkeypatch.setattr(sentry_app.vision, "VisionPipeline", lambda **kw: BrokenPipeline())
    config = make_config(tmp_path)
    app = sentry_app.create_app(config)
    with TestClient(app) as client:
        body = client.get("/api/status", headers=auth()).json()
        assert body["vision_pipeline"] is None
        client.post("/api/arm", headers=auth())
        assert client.post("/api/test/alert", headers=auth()).json()["ok"] is True
        updated = client.post("/api/config", headers=auth(), json={"sensitivity": 80})
        assert updated.json()["updated"]["sensitivity"] == "unsupported_by_pipeline"


def test_login_handles_malformed_and_non_object_json(rig):
    client, _, _, _ = rig
    resp = client.post("/login", content="{not json",
                       headers={"content-type": "application/json"})
    assert resp.status_code == 200 and b"Wrong token" in resp.content
    resp = client.post("/login", content=b'{"token": "\xff\xfe"}',
                       headers={"content-type": "application/json"})
    assert resp.status_code == 200 and b"Wrong token" in resp.content
    for body in ("null", "[1, 2]", '"just a string"'):
        resp = client.post("/login", content=body,
                           headers={"content-type": "application/json"})
        assert resp.status_code == 200 and b"Wrong token" in resp.content
    # each failure counted: 6 failures in the window means throttled now
    resp = client.post("/login", data={"token": TOKEN})
    assert b"Too many attempts" in resp.content


def test_config_rejects_malformed_and_non_object_json(rig):
    client, _, _, _ = rig
    assert client.post("/api/config", headers=auth(),
                       content="{not json").status_code == 400
    assert client.post("/api/config", headers=auth(),
                       content=b"\xff\xfe").status_code == 400
    for body in ("null", "[1, 2]", '"text"', "42"):
        assert client.post("/api/config", headers=auth(),
                           content=body).status_code == 400
    resp = client.post("/api/config", headers=auth(), json={"cooldown_seconds": 20})
    assert resp.status_code == 200
    assert resp.json()["updated"] == {"cooldown_seconds": 20.0}
