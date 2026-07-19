"""Contracts keeping HeyGen guidance aligned with the implemented v3 adapter."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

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


def test_hyperframes_audio_callers_contain_no_retired_heygen_routes():
    paths = (
        "hyperframes-media/scripts/audio.mjs",
        "hyperframes-media/scripts/lib/tts.mjs",
        "hyperframes-media/scripts/lib/bgm.mjs",
        "hyperframes-media/scripts/lib/sfx.mjs",
    )
    forbidden = (
        'from "./heygen.mjs"',
        'provider === "heygen"',
        '"heygen", "elevenlabs"',
        "HEYGEN_API_KEY",
        "heygen auth",
        "HeyGen retrieval",
    )
    for relative in paths:
        content = (SKILL_ROOT / relative).read_text()
        for marker in forbidden:
            assert marker not in content, (relative, marker)


def test_hyperframes_paid_audio_routes_require_explicit_approval():
    audio = (SKILL_ROOT / "hyperframes-media/scripts/audio.mjs").read_text()
    tts = (SKILL_ROOT / "hyperframes-media/scripts/lib/tts.mjs").read_text()
    bgm = (SKILL_ROOT / "hyperframes-media/scripts/lib/bgm.mjs").read_text()
    lyria = (SKILL_ROOT / "hyperframes-media/scripts/lyria-recipe.py").read_text()
    assert "paid_call_approved" in audio
    assert "paidCallApproved" in tts
    assert "paidCallApproved" in bgm
    assert "--paid-call-approved" in bgm
    assert "--paid-call-approved" in lyria


def test_hyperframes_tts_stays_local_without_paid_approval():
    if not shutil.which("node"):
        pytest.skip("Node.js is unavailable")
    module = (SKILL_ROOT / "hyperframes-media/scripts/lib/tts.mjs").as_uri()
    script = f"""
import {{ pickProvider }} from {json.dumps(module)};
process.env.ELEVENLABS_API_KEY = "sentinel";
let error = "";
try {{ pickProvider("elevenlabs"); }} catch (exc) {{ error = exc.message; }}
console.log(JSON.stringify({{ auto: pickProvider(null), error }}));
"""
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["auto"] == "kokoro"
    assert "paid_call_approved=true" in output["error"]


def test_lyria_recipe_fails_before_provider_without_paid_approval(tmp_path):
    recipe = SKILL_ROOT / "hyperframes-media/scripts/lyria-recipe.py"
    output = tmp_path / "bgm.wav"
    result = subprocess.run(
        [sys.executable, str(recipe), "--output", str(output), "--duration", "1"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "requires --paid-call-approved" in result.stderr
    assert not output.exists()


def test_discoverable_hyperframes_guidance_contains_no_retired_heygen_audio_route():
    paths = (
        "hyperframes-media/references/tts-to-captions.md",
        "website-to-video/SKILL.md",
        "website-to-video/references/step-4-vo.md",
        "music-to-video/SKILL.md",
    )
    forbidden = (
        "--provider heygen",
        "HeyGen TTS",
        "HeyGen sign-in",
        "HeyGen retrieval",
        "sign in, or",
    )
    for root in SKILL_ROOTS:
        for relative in paths:
            path = root / relative
            if not path.exists():
                continue
            content = path.read_text()
            for marker in forbidden:
                assert marker not in content, (root, relative, marker)


def test_retired_direct_call_archive_is_not_repository_discoverable():
    assert not (ROOT / "docs/archive/retired-heygen-skill-references").exists()


def test_website_video_guidance_has_no_links_to_removed_hyperframes_tree():
    for root in SKILL_ROOTS:
        website_root = root / "website-to-video"
        for path in website_root.rglob("*.md") if website_root.exists() else ():
            assert "hyperframes/references" not in path.read_text(), path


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
