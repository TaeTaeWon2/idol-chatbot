"""배포 인증 정책과 앱 재시작 시 SQLite 데이터 보존을 확인합니다."""

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from pydantic import SecretStr

from app.core.config import DeploymentSettings

SCHEDULE_PATH = "/manager/schedules"
SCHEDULE = {
    "idol_number": 4,
    "title": "서비스 키 검증용 방송",
    "kind": "라이브 방송",
    "starts_at": "2027-02-14T19:00",
}


def _manager_login(client: TestClient, settings: DeploymentSettings) -> str:
    password = settings.manager_password
    assert password is not None
    response = client.post("/auth/login", json={"username": "manager", "password": password.get_secret_value()})
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.mark.parametrize(
    "key_headers",
    [
        pytest.param({}, id="missing-key"),
        pytest.param({"X-API-Key": "wrong-fixture-key"}, id="wrong-key"),
    ],
)
def test_service_key_rejects_signed_in_manager(deployed_client, deployed_settings, key_headers):
    token = _manager_login(deployed_client, deployed_settings)
    response = deployed_client.post(
        SCHEDULE_PATH, headers={"Authorization": f"Bearer {token}", **key_headers}, json=SCHEDULE
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "유효한 서비스 API 키가 필요합니다."}
    schedules = deployed_client.get("/schedules", params={"idol_number": 4, "month": "2027-02"})
    assert schedules.status_code == 200
    assert all(item["title"] != SCHEDULE["title"] for item in schedules.json())


def test_valid_service_key_does_not_grant_manager_role(deployed_client, deployed_fan_headers, service_headers):
    response = deployed_client.post(SCHEDULE_PATH, headers={**deployed_fan_headers, **service_headers}, json=SCHEDULE)

    assert response.status_code == 403
    assert response.json() == {"detail": "매니저 권한이 필요합니다."}


def test_restart_rotates_existing_manager_password_and_revokes_session(client_factory, deployed_settings):
    previous_password = "fixture-previous-manager-password"
    deployed_settings.manager_password = SecretStr(previous_password)
    with client_factory() as before:
        token = _manager_login(before, deployed_settings)
        old_session = {"Authorization": f"Bearer {token}"}
        assert before.get("/auth/me", headers=old_session).json()["role"] == "manager"

    deployed_settings.manager_password = SecretStr("fixture-replacement-manager-password")
    with client_factory() as after:
        old_login = after.post("/auth/login", json={"username": "manager", "password": previous_password})
        assert old_login.status_code == 401
        assert after.get("/auth/me", headers=old_session).status_code == 401
        new_token = _manager_login(after, deployed_settings)
        current_user = after.get("/auth/me", headers={"Authorization": f"Bearer {new_token}"})
        assert current_user.status_code == 200
        assert current_user.json()["role"] == "manager"


def test_restart_preserves_fan_and_chat_in_the_same_sqlite_file(
    client_factory, temporary_db, fake_model, service_headers
):
    credentials = {"username": "restart-fan", "password": "fixture-fan-password"}
    message = "온실에 다시 올게."
    reply = "기다릴게. 그때 또 이야기하자."
    fake_model.responses.append(AIMessage(content=reply))

    with client_factory() as before:
        signup = before.post("/auth/signup", json={**credentials, "nickname": "온실 손님"})
        assert signup.status_code == 201
        login = before.post("/auth/login", json=credentials)
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}", **service_headers}
        sent = before.post("/chat/4/messages", json={"message": message}, headers=headers)
        assert sent.status_code == 200
        assert sent.json() == {"reply": reply, "photo_url": None}

    assert temporary_db.is_file()
    with client_factory() as after:
        login = after.post("/auth/login", json=credentials)
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}", **service_headers}
        history = after.get("/chat/4/messages", headers=headers)
        assert history.status_code == 200
        assert history.json() == [{"message": message, "reply": reply, "photo_url": None}]
    assert fake_model.call_count == 1
