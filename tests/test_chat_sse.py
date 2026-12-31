"""인사와 사진 요청의 이벤트 순서와 전달 데이터를 확인합니다."""

from types import SimpleNamespace

from langchain_core.messages import AIMessage

from app.services import photo_service

STREAM_URL = "/chat/4/messages/stream"


def test_greeting_stream_sends_text_then_done(client, fake_model, fan_headers, read_sse):
    reply = "안녕! 만나서 반가워."
    fake_model.responses.append(AIMessage(content=reply))

    with client.stream("POST", STREAM_URL, json={"message": "안녕, 나루엔!"}, headers=fan_headers["fan-a"]) as response:
        events = read_sse(response)

    assert len(events) >= 2
    assert all(name == "text_delta" for name, _ in events[:-1])
    assert "".join(data["text"] for _, data in events[:-1]) == reply
    assert events[-1] == ("done", {"photo_url": None})
    assert fake_model.call_count == 1


def test_photo_stream_announces_tool_then_sends_reply_and_photo(
    client, fake_model, fan_headers, generated_photos, read_sse
):
    reply = "새벽 온실에서 노래하는 모습을 담았어."
    fake_model.responses.extend(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "send_photo",
                        "args": {"scene": "새벽 온실에서 노래하는 모습"},
                        "id": "test-send-photo",
                    },
                ],
            ),
            AIMessage(content=reply),
        ]
    )

    with client.stream(
        "POST",
        STREAM_URL,
        json={"message": "새벽 온실에서 노래하는 모습 사진으로 보내 줘"},
        headers=fan_headers["fan-a"],
    ) as response:
        events = read_sse(response)

    assert len(events) >= 3
    assert events[0] == ("tool_start", {"tool": "send_photo", "message": "사진을 그리고 있어요."})
    assert all(name == "text_delta" for name, _ in events[1:-1])
    assert "".join(data["text"] for _, data in events[1:-1]) == reply
    assert len(generated_photos) == 1
    assert generated_photos[0].is_file()
    assert events[-1] == ("done", {"photo_url": f"/photos/{generated_photos[0].name}"})
    assert fake_model.call_count == 2


def test_vm_photo_request_streams_text_without_photo_tool(
    deployed_client, fake_model, deployed_fan_headers, service_headers, generated_photos, read_sse, monkeypatch
):
    monkeypatch.setattr(photo_service, "shutil", SimpleNamespace(which=lambda _command: None))

    reply = "사진은 보내지 못하지만, 새벽 온실에서 부르는 첫 소절은 들려줄 수 있어."
    fake_model.responses.append(AIMessage(content=reply))

    with deployed_client.stream(
        "POST",
        STREAM_URL,
        json={"message": "새벽 온실에서 노래하는 모습 사진으로 보내 줘"},
        headers={**deployed_fan_headers, **service_headers},
    ) as response:
        events = read_sse(response)

    assert len(events) >= 2
    assert all(name == "text_delta" for name, _ in events[:-1])
    assert "".join(data["text"] for _, data in events[:-1]) == reply
    assert events[-1] == ("done", {"photo_url": None})
    assert fake_model.call_count == 1
    assert fake_model.tool_bindings
    for tools, tool_choice in fake_model.tool_bindings:
        assert "send_photo" not in tools
        assert tool_choice != "send_photo"
    assert generated_photos == []
