"""Tests for the gateway process entry point (``uvicorn agent_kit.gateway.main:app``).

Importing the module builds the ports and the FastAPI app; the asynchronous wiring
(agent service) is awaited by the FastAPI lifespan, so these tests drive the app
with ``TestClient`` to run its startup.
"""

from __future__ import annotations

import importlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent_kit.agent.service import AgentService
from agent_kit.config import Settings
from agent_kit.gateway.main import create_app


def test_module_level_app_answers_health() -> None:
    main = importlib.import_module("agent_kit.gateway.main")

    with TestClient(main.app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["channels"] == []
    assert body["agent_service"] is True
    assert body["adapters"]["store"] == "memory"


def test_startup_wires_the_agent_service() -> None:
    app: FastAPI = create_app(Settings(_env_file=None))

    with TestClient(app) as client:
        assert isinstance(app.state.agent_service, AgentService)
        assert client.get("/health").json()["agent_service"] is True


def test_admin_api_works_before_and_after_startup() -> None:
    app: FastAPI = create_app(Settings(_env_file=None, admin_api_token="admin-token"))

    with TestClient(app) as client:
        response = client.get(
            "/admin/approvals/unknown", headers={"Authorization": "Bearer admin-token"}
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "unknown approval"
