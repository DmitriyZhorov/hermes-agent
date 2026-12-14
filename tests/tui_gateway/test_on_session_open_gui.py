"""``on_session_open`` fires for GUI sessions created via the TUI gateway.

Desktop GUI sessions are created by ``tui_gateway/methods_session.py``
(``session.create``), not via the gateway authority that fires
``on_session_open`` for local sessions. These tests pin the TUI-gateway
delivery: creating a GUI session delivers the hook once, with
``platform='desktop'`` and ``reason='create'``; creating a second session
delivers again; a profile with no consumer delivers nothing and errors
nothing.
"""

from __future__ import annotations

import pytest

# Imported for its autouse closer fixture registration.
from tests.gateway.fixtures.storage_handles import (
    close_storage_handles,
    storage_handle,
)
from tui_gateway import server
from tui_gateway.transport import bind_transport, reset_transport


class _Socket:
    auth_identity = {"provider": "basic", "user_id": "alice"}

    def write(self, frame):
        return True


@pytest.fixture()
def captured(monkeypatch, tmp_path):
    """Real DB + captured invoke_hook calls; agent build stubbed out."""
    db = storage_handle(tmp_path)
    monkeypatch.setattr(server, "_get_db", lambda: db)
    monkeypatch.setattr(server, "_resolve_model", lambda: "test-model")
    monkeypatch.setattr(server, "_start_agent_build", lambda *a, **k: None)
    calls: list[tuple[str, dict]] = []
    from hermes_cli import lifecycle

    def _capture(name, **kwargs):
        calls.append((name, kwargs))
        return []

    monkeypatch.setattr(lifecycle, "invoke_hook", _capture)
    # discover_plugins / has_hook gate lives in lifecycle too; keep real has_hook
    # so an absent consumer is a genuine no-op, not a capture artifact.
    yield calls
    # Defensive: clear any sessions the dispatch left behind. (The storage handle
    # is closed by the autouse closer imported above.)
    for sid in list(server._sessions):
        server._sessions.pop(sid, None)


def _create(captured, tmp_path, **extra):
    token = bind_transport(_Socket())
    try:
        params = {"cols": 80, "source": "gui", "cwd": str(tmp_path), **extra}
        resp = server.handle_request({"id": "1", "method": "session.create", "params": params})
        assert resp["result"]["session_id"]
        return resp["result"]
    finally:
        reset_transport(token)


def test_gui_session_create_fires_on_session_open(captured, tmp_path):
    result = _create(captured, tmp_path)
    opened = [kw for name, kw in captured if name == "on_session_open"]
    assert len(opened) == 1
    assert opened[0]["session_id"] == result["stored_session_id"]
    assert opened[0]["platform"] == "desktop"
    assert opened[0]["reason"] == "create"


def test_second_gui_session_fires_again(captured, tmp_path):
    _create(captured, tmp_path)
    _create(captured, tmp_path)
    opened = [kw for name, kw in captured if name == "on_session_open"]
    assert len(opened) == 2
    assert opened[0]["session_id"] != opened[1]["session_id"]


def test_resume_poll_on_live_session_does_not_refire(captured, tmp_path):
    """A resume poll on an already-attached session is not a new open (gateway parity)."""
    result = _create(captured, tmp_path)
    token = bind_transport(_Socket())
    try:
        server.handle_request({
            "id": "2", "method": "session.resume",
            "params": {"session_id": result["stored_session_id"]},
        })
    finally:
        reset_transport(token)
    opened = [kw for name, kw in captured if name == "on_session_open"]
    assert len(opened) == 1


def test_resume_after_close_fires_again(captured, tmp_path):
    """Close, then resume the stored chat: a fresh attachment fires once more."""
    result = _create(captured, tmp_path, messages=[{"role": "user", "content": "hi"}])
    token = bind_transport(_Socket())
    try:
        server.handle_request({
            "id": "2", "method": "session.close",
            "params": {"session_id": result["session_id"]},
        })
        server.handle_request({
            "id": "3", "method": "session.resume",
            "params": {"session_id": result["stored_session_id"]},
        })
    finally:
        reset_transport(token)
    opened = [kw for name, kw in captured if name == "on_session_open"]
    assert len(opened) == 2
    assert opened[1]["session_id"] == result["stored_session_id"]
    assert opened[1]["platform"] == "desktop"
    assert opened[1]["reason"] == "resume"
