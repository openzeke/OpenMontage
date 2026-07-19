"""Contracts keeping HeyGen guidance aligned with the implemented v3 adapter."""

from pathlib import Path

from tools.video.heygen_video import HeyGenVideo


ROOT = Path(__file__).resolve().parents[2]
ACTIVE_GUIDANCE = [
    ROOT / ".agents/skills/ai-video-gen/SKILL.md",
    ROOT / ".agents/skills/create-video/SKILL.md",
    ROOT / "docs/PROVIDERS.md",
    ROOT / "skills/INDEX.md",
    ROOT / "skills/creative/video-gen-prompting.md",
]
SKILL_ROOTS = (ROOT / ".agents/skills", ROOT / ".claude/skills")
SKILL_ROOT = SKILL_ROOTS[0]


def test_heygen_tool_points_to_dedicated_v3_skill():
    assert HeyGenVideo.agent_skills == ["heygen-avatar-v3"]
    skill = (ROOT / ".agents/skills/heygen-avatar-v3/SKILL.md").read_text()
    assert "POST /v3/videos" in skill
    assert "GET /v3/videos/{video_id}" in skill
    assert "unmetered_cost_acknowledged" in skill
    assert "/v1/workflows" not in skill


def test_active_guidance_does_not_describe_removed_heygen_gateway():
    for path in ACTIVE_GUIDANCE:
        content = path.read_text()
        assert "/v1/workflows" not in content, path
        assert "api.heygen.com/v1/workflows" not in content, path
        assert "VEO 3.1 via HeyGen" not in content, path
        assert "Seedance 1.5 Pro via HeyGen" not in content, path


def test_discoverable_skills_contain_no_direct_heygen_bypass():
    forbidden = ("api.heygen.com", "mcp__heygen")
    for root in SKILL_ROOTS:
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            try:
                content = path.read_text()
            except UnicodeDecodeError:
                continue
            for marker in forbidden:
                assert marker not in content, (path, marker)


def test_hyperframes_heygen_audio_backend_is_fail_closed():
    content = (SKILL_ROOT / "hyperframes-media/scripts/lib/heygen.mjs").read_text()
    assert "fetch(" not in content
    assert "return null" in content
    assert "unavailable" in content.lower()


def test_media_use_heygen_catalog_backend_is_fail_closed():
    backend = (SKILL_ROOT / "media-use/scripts/lib/heygen-search.mjs").read_text()
    guidance = (SKILL_ROOT / "media-use/SKILL.md").read_text()
    assert "node:child_process" not in backend
    assert "execFileSync" not in backend
    assert "return null" in backend
    for marker in ("HEYGEN_API_KEY", "heygen auth", "static.heygen.ai"):
        assert marker not in guidance


def test_unwrapped_seedance_and_website_tts_guidance_excludes_heygen():
    seedance = (SKILL_ROOT / "seedance-2-0/SKILL.md").read_text()
    website_tts = (SKILL_ROOT / "website-to-video/references/step-4-vo.md").read_text()
    assert "HEYGEN_API_KEY" not in seedance
    assert "| **HeyGen**" not in seedance
    assert "Requires HeyGen API key" not in website_tts
    assert "paste it here" not in website_tts


def test_agent_guide_advertises_only_governed_heygen_route():
    content = (ROOT / "AGENT_GUIDE.md").read_text()
    avatar_row = next(line for line in content.splitlines() if "**Avatar / lip-sync**" in line)
    assert "`heygen-avatar-v3`" in avatar_row
    for retired in ("`avatar-video`", "`heygen`", "`faceswap`", "`video-translate`"):
        assert retired not in avatar_row


def test_provider_docs_identify_infisical_as_external_runtime_injection():
    content = (ROOT / "docs/PROVIDERS.md").read_text()
    assert "OpenZeke runtime injects" in content
    assert "OpenZeke retrieves this" not in content
