import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.api.security import (
    MASK, install_security, is_lan_client, is_masked, mask_settings, sanitize_settings_update,
)
from backend.config import AGRMSettings
from backend.core.job_store import JobStore


# ---------- secret masking ----------

def test_mask_settings_hides_secrets_and_flags_presence():
    out = mask_settings({"gemini_api_key": "AIza-real", "plex_token": "", "makemkv_key": "T-abc",
                         "api_token": "tok", "review_mode": True})
    assert out["gemini_api_key"] == MASK and out["gemini_api_key_set"] is True
    assert out["plex_token"] == "" and out["plex_token_set"] is False
    assert out["makemkv_key"] == MASK and out["api_token"] == MASK
    assert out["review_mode"] is True
    assert "AIza-real" not in str(out)


def test_is_masked():
    assert is_masked(MASK) and is_masked("***")
    assert not is_masked("") and not is_masked(None) and not is_masked("AIza*key")


def test_sanitize_drops_masks_flags_and_protected_fields():
    clean, dropped = sanitize_settings_update({
        "gemini_api_key": MASK,            # echoed placeholder -> ignored
        "plex_token": "new-token",         # real update -> kept
        "makemkv_key": "",                 # explicit clear -> kept
        "gemini_api_key_set": True,        # UI flag -> ignored
        "media_dir": "/etc",               # protected
        "db_path": "/tmp/x.db",            # protected
        "api_token": "evil",               # protected
        "review_mode": False,
    })
    assert clean == {"plex_token": "new-token", "makemkv_key": "", "review_mode": False}
    assert sorted(dropped) == ["api_token", "db_path", "media_dir"]


def test_settings_defaults_have_no_wildcard_cors():
    s = AGRMSettings()
    assert "*" not in s.cors_origins


# ---------- token auth middleware ----------

def _app(token: str) -> TestClient:
    app = FastAPI()
    cfg = AGRMSettings(api_token=token)
    install_security(app, lambda: cfg)

    @app.get("/api/thing")
    async def thing():
        return {"ok": True}

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    @app.get("/index.html")
    async def index():
        return {"page": True}

    @app.websocket("/ws/telemetry")
    async def ws(sock: WebSocket):
        await sock.accept()
        await sock.send_json({"hello": 1})
        await sock.close()

    return TestClient(app)


def test_auth_disabled_when_no_token():
    c = _app("")
    assert c.get("/api/thing").status_code == 200


def test_auth_enforced_when_token_set():
    c = _app("s3cret")
    assert c.get("/api/thing").status_code == 401
    assert c.get("/api/thing", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/api/thing", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert c.get("/api/thing", headers={"X-AGRM-Token": "s3cret"}).status_code == 200
    assert c.get("/api/thing?token=s3cret").status_code == 200


def test_health_and_static_pages_are_not_protected():
    c = _app("s3cret")
    assert c.get("/api/health").status_code == 200
    assert c.get("/index.html").status_code == 200


def test_cors_preflight_not_blocked_by_auth():
    c = _app("s3cret")
    r = c.options("/api/thing", headers={
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "GET",
    })
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_cors_rejects_unlisted_origin():
    c = _app("")
    r = c.get("/api/thing", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_websocket_requires_token():
    c = _app("s3cret")
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws/telemetry"):
            pass
    with c.websocket_connect("/ws/telemetry?token=s3cret") as sock:
        assert sock.receive_json() == {"hello": 1}


# ---------- job store column whitelist ----------

@pytest.mark.asyncio
async def test_update_track_rejects_unknown_columns(tmp_path):
    store = JobStore(tmp_path / "t.db")
    await store.init_db()
    await store.create_job(job_id="j1", disc_label="X", disc_type="DVD", device="/dev/sr0")
    await store.add_track(track_id="j1_t01", job_id="j1", track_index=0, duration_sec=60,
                          raw_filename="a.mkv", raw_path="/tmp/a.mkv")
    with pytest.raises(ValueError):
        await store.update_track("j1_t01", **{"status = 'x', canonical_title": "pwn"})
    with pytest.raises(ValueError):
        await store.update_job("j1", not_a_column=1)
    await store.update_track("j1_t01", canonical_title="ok", status="staged")
    t = await store.get_track("j1_t01")
    assert t["canonical_title"] == "ok" and t["status"] == "staged"


# ---------- real app: settings endpoints ----------

def test_settings_endpoints_mask_secrets_and_protect_paths(monkeypatch, tmp_path):
    from backend.api import main

    cfg = AGRMSettings(
        config_dir=tmp_path, staging_dir=tmp_path / "s", media_dir=tmp_path / "m",
        db_path=tmp_path / "x.db", gemini_api_key="AIza-REAL", plex_token="PLEX-REAL",
        makemkv_key="MKV-REAL",
    )
    monkeypatch.setattr(main, "settings", cfg)
    monkeypatch.setattr(main, "save_settings", lambda s: None)
    # update_settings() reassigns these module globals and pokes the hardware wrappers; register
    # them with monkeypatch so they are restored and cannot leak into other tests.
    from unittest.mock import MagicMock
    monkeypatch.setattr(main, "file_organizer", main.file_organizer)
    monkeypatch.setattr(main, "gemini_matcher", main.gemini_matcher)
    monkeypatch.setattr(main, "transcoder", MagicMock())
    monkeypatch.setattr(main, "ripper", MagicMock())
    c = TestClient(main.app)

    got = c.get("/api/settings").json()
    assert got["gemini_api_key"] == MASK and got["gemini_api_key_set"] is True
    assert "AIza-REAL" not in c.get("/api/settings").text

    # Dashboard posts the whole (masked) object back: secrets must survive, paths must not move.
    got["media_dir"] = "/etc"
    got["review_mode"] = not cfg.review_mode
    expected_review = got["review_mode"]
    out = c.post("/api/settings", json=got)
    assert out.status_code == 200
    assert cfg.gemini_api_key == "AIza-REAL"
    assert cfg.plex_token == "PLEX-REAL"
    assert cfg.makemkv_key == "MKV-REAL"
    assert cfg.media_dir == tmp_path / "m"
    assert cfg.review_mode is expected_review
    assert "PLEX-REAL" not in out.text

    # A genuinely new secret is applied.
    c.post("/api/settings", json={"plex_token": "NEW-TOKEN"})
    assert cfg.plex_token == "NEW-TOKEN"


# ---------- LAN bypass and alternative auth methods ----------

def test_is_lan_client_detection():
    # Direct client IP (RFC1918)
    assert is_lan_client({"headers": [], "client": ("192.168.1.50", 12345)}) is True
    assert is_lan_client({"headers": [], "client": ("10.0.1.20", 12345)}) is True
    assert is_lan_client({"headers": [], "client": ("172.16.0.5", 12345)}) is True
    assert is_lan_client({"headers": [], "client": ("127.0.0.1", 12345)}) is True
    assert is_lan_client({"headers": [], "client": ("::1", 12345)}) is True

    # Public client IP
    assert is_lan_client({"headers": [], "client": ("203.0.113.1", 12345)}) is False
    assert is_lan_client({"headers": [], "client": ("8.8.8.8", 12345)}) is False

    # X-Forwarded-For (proxy)
    assert is_lan_client({"headers": [(b"x-forwarded-for", b"192.168.1.100, 10.0.0.1")]}) is True
    assert is_lan_client({"headers": [(b"x-forwarded-for", b"203.0.113.5, 192.168.1.1")]}) is False

    # X-Real-IP
    assert is_lan_client({"headers": [(b"x-real-ip", b"10.200.1.5")]}) is True
    assert is_lan_client({"headers": [(b"x-real-ip", b"98.123.45.67")]}) is False

    # Missing or invalid IP
    assert is_lan_client({"headers": [], "client": None}) is False
    assert is_lan_client({"headers": [], "client": ("not-an-ip", 12345)}) is False


def test_lan_bypass_allows_local_ips_without_token():
    app = FastAPI()
    cfg = AGRMSettings(api_token="secret-token", allow_lan_bypass=True)
    install_security(app, lambda: cfg)

    @app.get("/api/data")
    async def get_data():
        return {"data": 123}

    client = TestClient(app)

    # Simulated LAN client via client_host
    client_lan = TestClient(app, client=("192.168.1.105", 50000))
    res_lan = client_lan.get("/api/data")
    assert res_lan.status_code == 200
    assert res_lan.json() == {"data": 123}

    # Simulated WAN/Public client via client_host
    client_wan = TestClient(app, client=("203.0.113.1", 50000))
    res_wan = client_wan.get("/api/data")
    assert res_wan.status_code == 401

    # WAN client with token succeeds
    res_wan_auth = client_wan.get("/api/data", headers={"Authorization": "Bearer secret-token"})
    assert res_wan_auth.status_code == 200


def test_lan_bypass_disabled_requires_token_everywhere():
    app = FastAPI()
    cfg = AGRMSettings(api_token="secret-token", allow_lan_bypass=False)
    install_security(app, lambda: cfg)

    @app.get("/api/data")
    async def get_data():
        return {"data": 123}

    client_lan = TestClient(app, client=("192.168.1.105", 50000))
    assert client_lan.get("/api/data").status_code == 401
    assert client_lan.get("/api/data", headers={"Authorization": "Bearer secret-token"}).status_code == 200


def test_cookie_and_auth_param_authentication():
    app = FastAPI()
    cfg = AGRMSettings(api_token="secret-token", allow_lan_bypass=False)
    install_security(app, lambda: cfg)

    @app.get("/api/data")
    async def get_data():
        return {"data": 123}

    client = TestClient(app, client=("203.0.113.1", 50000))

    # Auth via cookie
    res_cookie = client.get("/api/data", headers={"Cookie": "other=1; agrm_token=secret-token; foo=bar"})
    assert res_cookie.status_code == 200

    # Auth via ?auth= query param
    res_query_auth = client.get("/api/data?auth=secret-token")
    assert res_query_auth.status_code == 200

    # Auth via ?token= query param
    res_query_token = client.get("/api/data?token=secret-token")
    assert res_query_token.status_code == 200


def test_tmdb_api_key_masking_and_settings_propagation(tmp_path):
    from unittest.mock import AsyncMock, patch
    from backend.api import main as api_main

    c = TestClient(api_main.app)
    old_key = getattr(api_main.settings, "tmdb_api_key", "")
    old_file_organizer = api_main.file_organizer
    try:
        with (
            patch.object(api_main, "save_settings", lambda s: None),
            patch.object(api_main, "emit_log", new=AsyncMock()),
            patch.object(api_main, "broadcast_ws", new=AsyncMock()),
        ):
            # 1. Setting a key masks it in GET /api/settings and updates metadata_fetcher live
            res = c.post("/api/settings", json={"tmdb_api_key": "my-tmdb-v3-secret"})
            assert res.status_code == 200
            body = res.json()
            assert body["tmdb_api_key"] == MASK
            assert body["tmdb_api_key_set"] is True
            assert api_main.metadata_fetcher.tmdb_api_key == "my-tmdb-v3-secret"

            # 2. Echoing masked placeholder preserves existing key
            res2 = c.post("/api/settings", json={"tmdb_api_key": MASK})
            assert res2.status_code == 200
            assert api_main.settings.tmdb_api_key == "my-tmdb-v3-secret"
            assert api_main.metadata_fetcher.tmdb_api_key == "my-tmdb-v3-secret"

            # 3. Clearing with empty string resets key cleanly
            res3 = c.post("/api/settings", json={"tmdb_api_key": ""})
            assert res3.status_code == 200
            assert res3.json()["tmdb_api_key"] == ""
            assert res3.json()["tmdb_api_key_set"] is False
            assert api_main.metadata_fetcher.tmdb_api_key is None
    finally:
        api_main.settings.tmdb_api_key = old_key
        api_main.metadata_fetcher.set_tmdb_api_key(old_key)
        api_main.file_organizer = old_file_organizer


def test_tmdb_test_endpoint_handles_unsaved_masked_and_empty_keys():
    from unittest.mock import AsyncMock, patch
    from backend.api import main as api_main

    c = TestClient(api_main.app)
    old_key = getattr(api_main.settings, "tmdb_api_key", "")
    seen_keys = []

    async def fake_validate(key=None):
        seen_keys.append(key)
        if not (key or "").strip():
            return {"valid": False, "auth_type": None, "message": "Enter a TMDB API key or Read Access Token to test."}
        return {"valid": True, "auth_type": "v3_api_key", "message": "TMDB v3 API Key verified."}

    try:
        api_main.settings.tmdb_api_key = "saved-tmdb-key"
        with patch.object(api_main.metadata_fetcher, "validate_tmdb_api_key", side_effect=fake_validate):
            # 1. Unsaved pasted key is tested directly
            r1 = c.post("/api/tmdb/test", json={"api_key": "unsaved-pasted-key"})
            assert r1.status_code == 200
            assert r1.json()["valid"] is True

            # 2. Masked placeholder falls back to saved key
            r2 = c.post("/api/tmdb/test", json={"api_key": MASK})
            assert r2.status_code == 200
            assert r2.json()["valid"] is True

            # 3. Empty key falls back to saved key if set, or reports invalid when none saved
            api_main.settings.tmdb_api_key = ""
            r3 = c.post("/api/tmdb/test", json={"api_key": ""})
            assert r3.status_code == 200
            assert r3.json()["valid"] is False

        assert seen_keys == ["unsaved-pasted-key", "saved-tmdb-key", ""]
    finally:
        api_main.settings.tmdb_api_key = old_key

