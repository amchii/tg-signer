from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from tg_signer.ai_tools import AITools, OpenAIConfigManager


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
