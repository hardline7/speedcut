
from fastapi.testclient import TestClient

from dashboard import speedcut_mcp
from dashboard.server import create_app
from speedcut import auth


def rpc(client, method, params=None, *, secret="read", origin=None):
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    headers = {"Authorization": "Bearer " + secret}
    if origin:
        headers["Origin"] = origin
    return client.post("/mcp", json=request, headers=headers)


def call(client, name, arguments=None, *, secret="read"):
    return rpc(client, "tools/call", {"name": name, "arguments": arguments or {}}, secret=secret).json()["result"]


def client_for(tmp_path, monkeypatch):
    monkeypatch.setenv("SPEEDCUT_DATABASE_URL", "postgresql:///speedcut_mcp_protocol_test")
    monkeypatch.setattr(speedcut_mcp, "lookup", lambda key: ("tester", key) if key in speedcut_mcp.PERMISSIONS else None)
    monkeypatch.setattr(auth, "audit", lambda *args, **kwargs: None)
    return TestClient(create_app(tmp_path), base_url="http://127.0.0.1")


def test_login_and_origin_are_required_before_mcp_tool_dispatch(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)
    assert rpc(client, "tools/list", secret="invalid").status_code == 401
    assert rpc(client, "tools/list", origin="https://another.example").status_code == 403
    capability = rpc(client, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert capability["protocolVersion"] == "2025-06-18"
    assert capability["serverInfo"]["name"] == "speedcut"
    assert client.get("/mcp", headers={"Authorization": "Bearer read"}).status_code == 405
    event = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                        headers={"Authorization": "Bearer read"})
    assert event.status_code == 202


def test_scopes_filter_catalog_and_prevent_direct_call(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)
    names = lambda secret: {row["name"] for row in rpc(client, "tools/list", secret=secret).json()["result"]["tools"]}
    assert {"list_ideas", "project_status", "openfilm_timeline", "upload_queue", "channel_analytics"} <= names("read")
    assert {"openfilm_edit", "create_project"} <= names("edit")
    assert {"youtube_upload", "set_video_share"} <= names("publish")
    assert "youtube_upload" not in names("edit")
    assert rpc(client, "tools/call", {"name": "create_project"}, secret="read").json()["error"]["code"] == -32602
    assert rpc(client, "tools/call", {"name": "youtube_upload"}, secret="edit").json()["error"]["code"] == -32602


def test_tools_reuse_projects_and_never_accept_server_paths(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)
    assert call(client, "list_projects")["structuredContent"] == {"projects": [], "total": 0}
    invalid = call(client, "create_project", {"body": {"id": "test", "src": "/etc/passwd"}}, secret="edit")
    assert invalid["isError"]
    assert not (tmp_path / "projects" / "test").exists()
    assert call(client, "create_project", {"body": {"id": "test", "mode": "film", "link": "https://youtube.com.example.org/"}},
                secret="edit")["isError"]


def test_mcp_media_returns_normal_upload_token_and_checks_scope(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)
    path = "/mcp/media?filename=source.mp4"
    headers = {"Content-Type": "application/octet-stream"}
    assert client.post(path, content=b"input media", headers={**headers, "Authorization": "Bearer read"}).status_code == 403
    result = client.post(path, content=b"input media", headers={**headers, "Authorization": "Bearer edit"})
    assert result.status_code == 201
    token = result.json()["token"].removeprefix("upload:")
    assert (tmp_path / ".dashboard-uploads" / token / "input.mp4").read_bytes() == b"input media"
