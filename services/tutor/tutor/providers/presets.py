# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: deeptutor/services/provider_registry.py (PROVIDERS: names, default_api_base,
# api_base_by_format, env_key), DeepTutor 1.6.15. Reduced to the vendors a mainland-China
# deployment can reach, re-keyed as contracts.Preset; the routing logic is not copied.
"""Known vendors for the "add connection" form (docs/V04-ARCH.md §2.2). A preset only fills the
form: the user can change every field. Base URLs are DeepTutor's, not re-verified here
(docs/V04-ARCH.md §10)."""

from __future__ import annotations

from contracts import Preset

PRESETS: tuple[Preset, ...] = (
    Preset(id="anthropic", label="Anthropic", kind="anthropic", base_url="https://api.anthropic.com",
           key_env="ANTHROPIC_API_KEY", hint="中国大陆无法直连；可改成兼容 Anthropic 接口的网关地址"),
    Preset(id="custom_anthropic", label="Anthropic 兼容网关", kind="anthropic", base_url="",
           hint="任何实现 Anthropic Messages API 的地址"),
    Preset(id="openai", label="OpenAI", kind="openai", base_url="https://api.openai.com/v1", key_env="OPENAI_API_KEY"),
    Preset(id="deepseek", label="DeepSeek", kind="openai", base_url="https://api.deepseek.com", key_env="DEEPSEEK_API_KEY"),
    Preset(id="dashscope", label="阿里云百炼（DashScope 兼容模式）", kind="openai",
           base_url="https://dashscope.aliyuncs.com/compatible-mode/v1", key_env="DASHSCOPE_API_KEY",
           voice_adapter="dashscope"),
    Preset(id="siliconflow", label="SiliconFlow 硅基流动", kind="openai", base_url="https://api.siliconflow.cn/v1",
           key_env="SILICONFLOW_API_KEY"),
    Preset(id="moonshot", label="Moonshot / Kimi", kind="openai", base_url="https://api.moonshot.cn/v1",
           key_env="MOONSHOT_API_KEY"),
    Preset(id="zhipu", label="智谱 BigModel", kind="openai", base_url="https://open.bigmodel.cn/api/paas/v4",
           key_env="ZHIPUAI_API_KEY"),
    Preset(id="volcengine", label="火山方舟（豆包）", kind="openai", base_url="https://ark.cn-beijing.volces.com/api/v3",
           key_env="ARK_API_KEY", voice_adapter="volcengine",
           hint="语音（豆包语音）是另一套地址和密钥，在语音连接里单独填"),
    Preset(id="minimax", label="MiniMax（国内站）", kind="openai", base_url="https://api.minimaxi.com/v1",
           key_env="MINIMAX_API_KEY", voice_adapter="minimax",
           hint="国际站是 api.minimax.io，两边的密钥不通用"),
    Preset(id="qianfan", label="百度千帆", kind="openai", base_url="https://qianfan.baidubce.com/v2", key_env="QIANFAN_API_KEY"),
    Preset(id="ollama", label="Ollama（本机）", kind="openai", base_url="http://127.0.0.1:11434/v1"),
    Preset(id="vllm", label="vLLM / 本机 OpenAI 兼容服务", kind="openai", base_url="http://127.0.0.1:8000/v1"),
    Preset(id="custom", label="其他 OpenAI 兼容地址", kind="openai", base_url=""),
)


def preset(pid: str | None) -> Preset | None:
    return next((p for p in PRESETS if p.id == pid), None)
