"""대화 테스트가 외부 서비스와 로컬 사용자 데이터에 접근하지 않도록 준비합니다."""

import json
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from PIL import Image
from pydantic import Field, SecretStr

from app import main
from app.agents import chat_agent
from app.core.config import KST, DeploymentSettings
from app.db import database
from app.services import auth_service, chat_service, photo_service


class FakeSolar(BaseChatModel):
    """일반 응답과 스트림이 같은 호출 카운터와 정해 둔 응답을 씁니다."""

    responses: list[AIMessage] = Field(default_factory=list)
    call_count: int = 0
    tool_bindings: list[tuple[list[str], Any]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "test-solar"

    def bind_tools(self, tools, *, tool_choice=None, **kwargs) -> Runnable:
        self.tool_bindings.append(([getattr(tool, "name", "") for tool in tools], tool_choice))
        return self.bind(tools=tools, tool_choice=tool_choice, **kwargs)

    def _next_response(self) -> AIMessage:
        self.call_count += 1
        if not self.responses:
            raise AssertionError("The test did not provide a model response for this call.")
        return self.responses.pop(0)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._next_response())])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs) -> Iterator[ChatGenerationChunk]:
        message = self._next_response()
        if message.tool_calls:
            yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_calls=message.tool_calls))
            return

        text = message.text
        middle = max(1, len(text) // 2)
        for part in (text[:middle], text[middle:]):
            if part:
                yield ChatGenerationChunk(message=AIMessageChunk(content=part))


@pytest.fixture
def fake_model() -> FakeSolar:
    return FakeSolar(cache=False)


@pytest.fixture
def fixed_time() -> datetime:
    return datetime(2027, 1, 1, 12, 0, tzinfo=KST)


@pytest.fixture
def temporary_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "idol.db"
    monkeypatch.setattr(database, "DB_PATH", db_path)
    return db_path


@pytest.fixture
def generated_photos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    photos_dir = tmp_path / "photos"
    generated: list[Path] = []

    def save_test_image(profile_name: str, scene: str, destination: Path) -> None:
        assert destination.parent == photos_dir
        with Image.new("RGB", (1, 1), "green") as image:
            image.save(destination, format="PNG")
        generated.append(destination)

    monkeypatch.setattr(main, "PHOTOS_DIR", photos_dir)
    monkeypatch.setattr(photo_service, "PHOTOS_DIR", photos_dir)
    monkeypatch.setattr(photo_service, "_generate", save_test_image)
    return generated


@pytest.fixture
def deployment_settings(monkeypatch: pytest.MonkeyPatch) -> DeploymentSettings:
    # Construct fixture settings independently of the real environment and .env.
    settings = DeploymentSettings.model_construct()
    monkeypatch.setattr(main, "DeploymentSettings", lambda: settings)
    return settings


@pytest.fixture
def deployed_settings(deployment_settings: DeploymentSettings) -> DeploymentSettings:
    deployment_settings.deployment_mode = True
    deployment_settings.service_api_key = SecretStr("fixture-service-key")
    deployment_settings.manager_password = SecretStr("fixture-manager-password")
    deployment_settings.photo_generation_enabled = False
    return deployment_settings


@pytest.fixture
def service_headers(deployed_settings: DeploymentSettings) -> dict[str, str]:
    key = deployed_settings.service_api_key
    assert key is not None
    return {"X-API-Key": key.get_secret_value()}


@pytest.fixture
def client_factory(
    monkeypatch: pytest.MonkeyPatch,
    temporary_db: Path,
    generated_photos: list[Path],
    fixed_time: datetime,
    fake_model: FakeSolar,
    deployment_settings: DeploymentSettings,
) -> Callable[[], TestClient]:
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_time.replace(tzinfo=None) if tz is None else fixed_time.astimezone(tz)

    clock = SimpleNamespace(time=fixed_time.timestamp)
    monkeypatch.setattr(chat_service, "datetime", FixedDateTime)
    for service in (auth_service, chat_service, photo_service):
        monkeypatch.setattr(service, "time", clock)

    # Replace the provider before startup and avoid constructing settings from .env.
    monkeypatch.setattr(chat_agent, "ChatUpstage", lambda **options: fake_model)
    monkeypatch.setattr(main, "Settings", lambda: SimpleNamespace(upstage_api_key="unused-by-fake-model"))

    return lambda: TestClient(main.app)


@pytest.fixture
def client(client_factory: Callable[[], TestClient]) -> Iterator[TestClient]:
    with client_factory() as test_client:
        yield test_client


@pytest.fixture
def deployed_client(
    client_factory: Callable[[], TestClient],
    deployed_settings: DeploymentSettings,
) -> Iterator[TestClient]:
    with client_factory() as test_client:
        yield test_client


def _fan_headers(client: TestClient, name: str) -> dict[str, str]:
    credentials = {"username": name, "password": "fixture-password"}
    signup = client.post("/auth/signup", json={**credentials, "nickname": name})
    assert signup.status_code == 201
    login = client.post("/auth/login", json=credentials)
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.fixture
def fan_headers(client: TestClient) -> dict[str, dict[str, str]]:
    return {name: _fan_headers(client, name) for name in ("fan-a", "fan-b")}


@pytest.fixture
def deployed_fan_headers(deployed_client: TestClient) -> dict[str, str]:
    return _fan_headers(deployed_client, "fan-a")


def _parse_sse(response: Response) -> list[tuple[str, dict[str, Any]]]:
    assert response.status_code == 200
    assert response.headers["content-type"].split(";", 1)[0] == "text/event-stream"
    events: list[tuple[str, dict[str, Any]]] = []
    event = ""
    data: list[str] = []
    for line in response.iter_lines():
        if not line:
            if data:
                events.append((event, json.loads("\n".join(data))))
            event = ""
            data = []
        elif line.startswith("event:"):
            event = line.removeprefix("event:").removeprefix(" ")
        elif line.startswith("data:"):
            data.append(line.removeprefix("data:").removeprefix(" "))
    assert not data, "The final SSE event was not terminated by a blank line."
    return events


@pytest.fixture
def read_sse():
    return _parse_sse
