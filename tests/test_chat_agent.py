"""첫 모델 호출에서 사진 도구 선택 규칙을 확인합니다."""

from unittest.mock import Mock

import pytest
from langchain.agents.middleware import ModelRequest
from langchain_core.messages import HumanMessage
from langgraph.runtime import Runtime

from app.agents.chat_agent import select_requested_tool
from app.agents.tools import ChatContext


@pytest.mark.parametrize(
    ("message", "expected_tool"),
    [
        pytest.param("새벽 온실에서 노래하는 모습 사진으로 보내 줘", "send_photo", id="photo"),
        pytest.param("안녕, 나루엔!", None, id="greeting"),
    ],
)
def test_first_model_call_selects_photo_tool_only_for_explicit_request(fake_model, fixed_time, message, expected_tool):
    context = ChatContext(
        user_number=1,
        idol_number=4,
        profile={},
        profile_name="my_idol.png",
        now=fixed_time,
        message=message,
        memories=[],
    )
    request = ModelRequest(model=fake_model, messages=[HumanMessage(content=message)], runtime=Runtime(context=context))
    handler = Mock()

    select_requested_tool.wrap_model_call(request, handler)

    handler.assert_called_once()
    assert handler.call_args.args[0].tool_choice == expected_tool
    assert fake_model.call_count == 0
