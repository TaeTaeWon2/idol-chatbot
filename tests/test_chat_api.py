"""일반 대화와 SSE 요청의 거절, 저장, 팬별 조회를 확인합니다."""

import sqlite3
from contextlib import closing

import pytest
from langchain_core.messages import AIMessage


@pytest.mark.parametrize("suffix", ["", "/stream"], ids=["json", "sse"])
@pytest.mark.parametrize(
    ("idol_number", "message", "signed_in", "expected_status"),
    [
        pytest.param(4, "안녕, 나루엔!", False, 401, id="no-token"),
        pytest.param(999, "안녕, 나루엔!", True, 404, id="unknown-idol"),
        pytest.param(4, "", True, 422, id="empty-message"),
        pytest.param(4, "   ", True, 422, id="blank-message"),
    ],
)
def test_rejected_chat_does_not_call_model(
    client, fake_model, fan_headers, suffix, idol_number, message, signed_in, expected_status
):
    headers = fan_headers["fan-a"] if signed_in else {}
    response = client.post(f"/chat/{idol_number}/messages{suffix}", json={"message": message}, headers=headers)

    assert response.status_code == expected_status
    assert response.headers["content-type"].split(";", 1)[0] == "application/json"
    assert response.json()["detail"]
    assert fake_model.call_count == 0


@pytest.mark.parametrize("suffix", ["", "/stream"], ids=["json", "sse"])
@pytest.mark.parametrize(
    "key_headers",
    [
        pytest.param({}, id="missing-key"),
        pytest.param({"X-API-Key": "wrong-fixture-key"}, id="wrong-key"),
    ],
)
def test_service_key_rejects_signed_in_chat_before_model_or_stream(
    deployed_client, fake_model, deployed_fan_headers, suffix, key_headers
):
    response = deployed_client.post(
        f"/chat/4/messages{suffix}",
        json={"message": "안녕, 나루엔!"},
        headers={**deployed_fan_headers, **key_headers},
    )

    assert response.status_code == 401
    assert response.headers["content-type"].split(";", 1)[0] == "application/json"
    assert response.json() == {"detail": "유효한 서비스 API 키가 필요합니다."}
    assert fake_model.call_count == 0


def test_valid_service_key_allows_signed_in_chat(deployed_client, fake_model, deployed_fan_headers, service_headers):
    reply = "안녕, 또 만나서 반가워."
    fake_model.responses.append(AIMessage(content=reply))
    response = deployed_client.post(
        "/chat/4/messages",
        json={"message": "안녕, 나루엔!"},
        headers={**deployed_fan_headers, **service_headers},
    )

    assert response.status_code == 200
    assert response.json() == {"reply": reply, "photo_url": None}
    assert fake_model.call_count == 1


def test_completed_chat_is_saved_and_visible_only_to_its_fan(client, fake_model, fan_headers, temporary_db, read_sse):
    path = "/chat/4/messages"
    fan_a = fan_headers["fan-a"]
    normal_message = "안녕, 나루엔!"
    normal_reply = "안녕, 오늘도 만나서 반가워."
    live_message = "오늘 온실은 어때?"
    live_reply = "허브 새싹이 자라고 있어."

    fake_model.responses.extend([AIMessage(content=normal_reply), AIMessage(content=live_reply)])
    response = client.post(path, json={"message": normal_message}, headers=fan_a)
    assert response.status_code == 200
    assert response.json() == {"reply": normal_reply, "photo_url": None}

    with client.stream("POST", f"{path}/stream", json={"message": live_message}, headers=fan_a) as stream:
        events = read_sse(stream)
    assert events[-1] == ("done", {"photo_url": None})
    assert "".join(data["text"] for name, data in events if name == "text_delta") == live_reply
    assert fake_model.call_count == 2

    with closing(sqlite3.connect(temporary_db)) as connection:
        (fan_a_number,) = connection.execute("SELECT user_number FROM users WHERE username = ?", ("fan-a",)).fetchone()
        rows = connection.execute(
            "SELECT user_number, idol_number, message, reply, photo_url FROM chat_turns ORDER BY turn_number"
        ).fetchall()

    assert rows == [
        (fan_a_number, 4, normal_message, normal_reply, None),
        (fan_a_number, 4, live_message, live_reply, None),
    ]
    owner_history = client.get(path, headers=fan_a)
    assert owner_history.status_code == 200
    assert owner_history.json() == [
        {"message": normal_message, "reply": normal_reply, "photo_url": None},
        {"message": live_message, "reply": live_reply, "photo_url": None},
    ]
    other_history = client.get(path, headers=fan_headers["fan-b"])
    assert other_history.status_code == 200
    assert other_history.json() == []
