from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from tg_signer.ai_tools import (
    DEFAULT_CALCULATION_PROMPT,
    DEFAULT_IMAGE_PROMPT,
    AITools,
    OpenAIConfigManager,
)


@pytest.mark.asyncio
async def test_default_model_requests_omit_temperature(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    config = OpenAIConfigManager(tmp_path).load_config()
    with patch("tg_signer.ai_tools.get_openai_client") as client:
        tools = AITools(config)
        create = AsyncMock()
        client.return_value.chat.completions.create = create
        create.side_effect = [
            SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=text))]
            )
            for text in ('{"option": 0}', "4", "hello")
        ]

        assert await tools.choose_option_by_image(b"image", "?", [(0, "A")]) == 0
        assert await tools.calculate_problem("2 + 2") == "4"
        assert await tools.get_reply("Reply briefly", "Hi") == "hello"

    for call in create.await_args_list:
        assert call.kwargs["model"] == "gpt-6-luna"
        assert "temperature" not in call.kwargs
    assert create.await_args_list[0].kwargs["response_format"] == {
        "type": "json_object"
    }
    assert (
        DEFAULT_IMAGE_PROMPT
        in create.await_args_list[0].kwargs["messages"][0]["content"]
    )
    assert (
        create.await_args_list[1].kwargs["messages"][0]["content"]
        == DEFAULT_CALCULATION_PROMPT
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("prompt", ["仅关注第二行\n忽略题号", "   "])
async def test_action_system_prompts_preserve_question_and_format(prompt):
    with patch("tg_signer.ai_tools.get_openai_client"):
        tools = AITools({"api_key": "test-key"})
    with patch.object(tools, "_create_completion") as create:
        message = SimpleNamespace(content='{"option": 1}')
        create.return_value.choices = [SimpleNamespace(message=message)]
        assert (
            await tools.choose_option_by_image(
                b"image", "选哪个？", [(0, "A"), (1, "B")], sys_prompt=prompt
            )
            == 1
        )
        system, user = create.await_args.kwargs["messages"]
        assert system["content"].startswith(prompt.strip() or DEFAULT_IMAGE_PROMPT)
        assert "JSON" in system["content"] and '"option"' in system["content"]
        assert "选哪个？" in user["content"][0]["text"]
        assert user["content"][1]["type"] == "image_url"

        message.content = "4"
        assert await tools.calculate_problem("2 + 2", sys_prompt=prompt) == "4"
        system, user = create.await_args.kwargs["messages"]
        assert system["content"] == (prompt.strip() or DEFAULT_CALCULATION_PROMPT)
        assert "2 + 2" in user["content"]


def test_custom_model_and_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_MODEL", "custom-model")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.com/v1")
    with patch("tg_signer.ai_tools.get_openai_client") as client:
        tools = AITools(OpenAIConfigManager(tmp_path).load_config())
    assert tools.default_model == "custom-model"
    client.assert_called_once_with(
        api_key="test-key", base_url="https://example.com/v1"
    )
