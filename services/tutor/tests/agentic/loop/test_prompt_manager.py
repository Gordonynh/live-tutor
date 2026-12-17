# Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
# Source: tests/core/test_prompt_manager.py, tests/services/test_prompt_manager.py, DeepTutor 1.6.15. The
# singleton, get_prompt and cache cases kept; module/language path cases replaced by the versioned zh layout.
"""PromptManager over tutor/agentic/prompts/zh (docs/V13-ARCH.md §4.6)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from tutor.agentic.services.prompt import PromptManager, get_prompt_manager
from tutor.agentic.services.prompt.manager import PROMPTS_ROOT


class TestPromptManager:
    def setup_method(self):
        PromptManager._instance = None
        PromptManager._cache = {}

    def teardown_method(self):
        PromptManager._instance = None
        PromptManager._cache = {}

    def test_singleton_pattern(self):
        assert PromptManager() is PromptManager()

    def test_get_prompt_manager_returns_singleton(self):
        assert get_prompt_manager() is get_prompt_manager()

    def test_chat_pack_loads_for_any_language(self):
        pm = PromptManager()
        for language in ("zh", "en", "ja"):
            prompts = pm.load_prompts("chat", "agentic_chat", language)
            assert prompts["loop"]["system"]
            assert "这一步是代理辅导" in prompts["general"]

    def test_missing_pack_is_empty_and_not_cached(self):
        pm = PromptManager()
        assert pm.load_prompts("chat", "no_such_pack", "zh") == {}
        assert pm._cache == {}

    def test_caching_and_clear(self):
        pm = PromptManager()
        first = pm.load_prompts("chat", "agentic_chat", "zh")
        assert pm.load_prompts("chat", "agentic_chat", "zh") is first
        pm.clear_cache()
        assert pm._cache == {}
        assert pm.load_prompts("chat", "agentic_chat", "zh") is not first

    def test_reload_bypasses_cache(self):
        pm = PromptManager()
        first = pm.load_prompts("chat", "agentic_chat", "zh")
        assert pm.reload_prompts("chat", "agentic_chat", "zh") is not first

    def test_highest_version_wins_and_digest(self, tmp_path: Path):
        zh = tmp_path / "zh"
        zh.mkdir()
        (zh / "demo.v1.yaml").write_text("general: one\n", encoding="utf-8")
        (zh / "demo.v2.yaml").write_text("general: two\n", encoding="utf-8")
        (zh / "demo.v10.yaml").write_text("general: ten\n", encoding="utf-8")
        (zh / "demo_other.v3.yaml").write_text("general: other\n", encoding="utf-8")
        pm = PromptManager(root=tmp_path)
        assert pm.load_prompts("x", "demo", "zh") == {"general": "ten"}
        name, digest = pm.digest("demo")
        assert name == "demo.v10.yaml"
        assert digest == hashlib.sha256((zh / "demo.v10.yaml").read_bytes()).hexdigest()[:16]
        assert pm.digest("absent") is None

    def test_shipped_root_is_the_agentic_prompts_dir(self):
        assert PROMPTS_ROOT.parts[-2:] == ("agentic", "prompts")
        assert (PROMPTS_ROOT / "zh" / "agentic_chat.v1.yaml").is_file()

    def test_get_prompt_helper(self):
        pm = get_prompt_manager()
        test_prompts = {
            "system": {"role": "You are a helpful assistant", "task": "Answer questions"},
            "simple_key": "Simple value",
        }
        assert pm.get_prompt(test_prompts, "system", "role") == "You are a helpful assistant"
        assert pm.get_prompt(test_prompts, "simple_key") == "Simple value"
        assert pm.get_prompt(test_prompts, "nonexistent", "field", "fallback_value") == "fallback_value"
