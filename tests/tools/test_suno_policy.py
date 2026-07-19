"""OpenZeke provider-policy contracts for Suno."""

from __future__ import annotations

from pathlib import Path

from tools.audio.suno_music import SunoMusic
from tools.base_tool import ToolStatus
from tools.tool_registry import ToolRegistry


_ROOT = Path(__file__).resolve().parents[2]


def test_disabled_suno_stays_unavailable_even_with_api_key(monkeypatch):
    monkeypatch.setenv("SUNO_API_KEY", "test-key")
    monkeypatch.delenv("SUNO_DISABLED", raising=False)

    tool = SunoMusic()
    assert tool.get_status() == ToolStatus.UNAVAILABLE

    result = tool.execute({"prompt": "must not submit"})
    assert result.success is False
    assert result.error is not None
    assert "disabled" in result.error.lower()


def test_disabled_suno_exposes_no_setup_or_retry_surface():
    tool = SunoMusic()

    assert tool.install_instructions == "Disabled by provider policy."
    assert tool.agent_skills == []
    assert tool.capabilities == []
    assert tool.best_for == []
    assert tool.retry_policy.max_retries == 0


def test_disabled_suno_is_excluded_from_registry_and_provider_menu(monkeypatch):
    monkeypatch.setenv("SUNO_API_KEY", "test-key")
    monkeypatch.delenv("SUNO_DISABLED", raising=False)
    registry = ToolRegistry()

    registry.register(SunoMusic())
    registry._discovered_packages.add("tools")
    summary = registry.provider_menu_summary()

    assert registry.get("suno_music") is None
    assert registry.get_by_provider("suno") == []
    assert all(offer.get("provider") != "suno" for offer in summary["setup_offers"])


def test_repository_does_not_recommend_disabled_suno():
    stale_snippets = {
        "README.md": [
            "SUNO_API_KEY=your-key",
            "Suno/ElevenLabs music",
            "| **Suno AI** | Cloud API |",
        ],
        "README_zh-CN.md": [
            "SUNO_API_KEY=your-key",
            "Suno/ElevenLabs 音乐",
            "| **Suno AI** | 云端 API |",
        ],
        "PROMPT_GALLERY.md": ["music (Suno)", "Suno soundtrack"],
        "skills/pipelines/explainer/asset-director.md": ["Use `suno_music` if available"],
        "tools/audio/music_library.py": ["use music_gen / suno_music"],
        "tools/tool_registry.py": ["Add SUNO_API_KEY to .env"],
        "tools/audio/suno_music.py": [
            "Get a key at https://sunoapi.org/api-key",
            "full song generation with vocals and lyrics",
            "high-quality instrumental background music",
        ],
    }

    for relative_path, snippets in stale_snippets.items():
        body = (_ROOT / relative_path).read_text(encoding="utf-8")
        for snippet in snippets:
            assert snippet not in body, f"{relative_path} still recommends disabled Suno: {snippet}"
