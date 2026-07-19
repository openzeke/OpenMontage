"""Contract tests for the local ACE-Step music provider."""

from __future__ import annotations

import base64
import json
import sys
import types
from pathlib import Path

import jsonschema
import pytest

from tools.audio.ace_step_music import AceStepMusic
from tools.audio.elevenlabs_music import ElevenLabsMusic
from tools.audio.freesound_music import FreesoundMusic
from tools.audio.google_music import GoogleMusic
from tools.audio.music_gen import MusicGen
from tools.audio.pixabay_music import PixabayMusic
from tools.base_tool import ToolResult, ToolStatus
from tools.tool_registry import ToolRegistry


_TINY_VALID_MP3 = base64.b64decode(
    "SUQzBAAAAAAAIlRTU0UAAAAOAAADTGF2ZjYyLjMuMTAwAAAAAAAAAAAAAAD/4zjAAAAAAAAAAAAA"
    "SW5mbwAAAA8AAAAEAAAB+ACSkpKSkpKSkpKSkpKSkpKSkpKSkpKSkpK2tra2tra2tra2tra2tra"
    "2tra2tra2tra229vb29vb29vb29vb29vb29vb29vb29vb2////////////////////////////////"
    "/8AAAAATGF2YzYyLjExAAAAAAAAAAAAAAAAJAOgAAAAAAAAAfhadkreAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAD/4xjEAAAAA0gAAAAATEFNRTMuMTAx"
    "IChiZXRhIDMpVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVX/4xjEOwAA"
    "A0gAAAAAVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV"
    "VVVVVVVVVX/4xjEdgAAA0gAAAAAVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV"
    "VVVVVVVVVVVVVVVVVVVVVVVVVVVVVX/4xjEsQAAA0gAAAAAVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV"
    "VVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVU="
)


class _FakeResponse:
    def __init__(self, *, payload=None, content: bytes = b"", headers=None, status_code=200) -> None:
        self._payload = payload
        self.content = content
        self.headers = headers or {}
        self.status_code = status_code
        self.closed = False

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self._payload

    def iter_content(self, *, chunk_size: int):
        for start in range(0, len(self.content), chunk_size):
            yield self.content[start : start + chunk_size]

    def close(self) -> None:
        self.closed = True


def test_status_requires_reachable_initialized_service(monkeypatch):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    fake = types.ModuleType("requests")

    def get(url, *, timeout=None):
        raise OSError("connection refused")

    setattr(fake, "get", get)
    monkeypatch.setitem(sys.modules, "requests", fake)

    assert AceStepMusic().get_status() == ToolStatus.UNAVAILABLE


def test_status_rejects_reachable_service_with_uninitialized_models(monkeypatch):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    fake = types.ModuleType("requests")

    def get(url, *, timeout=None):
        return _FakeResponse(
            payload={
                "code": 200,
                "data": {
                    "status": "ok",
                    "models_initialized": False,
                    "loaded_model": None,
                },
            }
        )

    setattr(fake, "get", get)
    monkeypatch.setitem(sys.modules, "requests", fake)

    assert AceStepMusic().get_status() == ToolStatus.UNAVAILABLE


def test_generates_instrumental_track_and_downloads_artifact(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    captured: dict = {"posts": [], "responses": []}
    task_result = json.dumps(
        [
            {
                "file": "/v1/audio?path=result.mp3",
                "metas": {"duration": 12},
                "seed_value": "42",
            }
        ]
    )
    fake = types.ModuleType("requests")

    def response(**kwargs):
        item = _FakeResponse(**kwargs)
        captured["responses"].append(item)
        return item

    def post(url, *, headers=None, json=None, timeout=None, allow_redirects=None):
        captured["posts"].append((url, headers, json, timeout, allow_redirects))
        if url.endswith("/release_task"):
            return response(
                payload={"code": 200, "data": {"task_id": "task-1", "status": "queued"}}
            )
        return response(
            payload={"code": 200, "data": [{"status": 1, "result": task_result}]}
        )

    def get(url, *, headers=None, timeout=None, stream=None, allow_redirects=None):
        if url.endswith("/health"):
            captured["health_allow_redirects"] = allow_redirects
            return response(
                payload={
                    "code": 200,
                    "data": {
                        "status": "ok",
                        "models_initialized": True,
                        "loaded_model": "acestep-v15-turbo",
                    },
                }
            )
        captured["download"] = (url, headers, timeout, allow_redirects)
        return response(content=_TINY_VALID_MP3, headers={"Content-Type": "audio/mpeg"})

    fake.post = post
    fake.get = get
    monkeypatch.setitem(sys.modules, "requests", fake)

    output = tmp_path / "score.mp3"
    result = AceStepMusic().execute(
        {
            "prompt": "warm cinematic ambient score",
            "duration_seconds": 12,
            "output_path": str(output),
        }
    )

    assert result.success is True
    assert output.read_bytes() == _TINY_VALID_MP3
    release_payload = captured["posts"][0][2]
    assert release_payload["lyrics"] == "[Instrumental]"
    assert release_payload["audio_duration"] == 12
    assert release_payload["batch_size"] == 1
    assert release_payload["thinking"] is False
    assert result.data["provider"] == "ace_step"
    assert all(post_call[4] is False for post_call in captured["posts"])
    assert captured["health_allow_redirects"] is False
    assert captured["download"][3] is False
    assert len(captured["responses"]) == 4
    assert all(item.closed for item in captured["responses"])


def test_rejects_generation_redirect_without_polling(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    calls: list[tuple[str, bool | None]] = []
    fake = types.ModuleType("requests")
    redirect = _FakeResponse(payload={"code": 307}, status_code=307)

    def post(url, *, headers=None, json=None, timeout=None, allow_redirects=None):
        calls.append((url, allow_redirects))
        return redirect

    def get(url, *, timeout=None, allow_redirects=None):
        return _FakeResponse(
            payload={
                "code": 200,
                "data": {
                    "status": "ok",
                    "models_initialized": True,
                    "loaded_model": "acestep-v15-turbo",
                },
            }
        )

    setattr(fake, "post", post)
    setattr(fake, "get", get)
    monkeypatch.setitem(sys.modules, "requests", fake)

    result = AceStepMusic().execute(
        {
            "prompt": "private prompt",
            "duration_seconds": 12,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "redirect" in result.error.lower()
    assert calls == [("http://127.0.0.1:8001/release_task", False)]
    assert redirect.closed is True


def test_release_error_detail_is_not_reflected(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    monkeypatch.setattr(AceStepMusic, "get_status", lambda self: ToolStatus.AVAILABLE)
    fake = types.ModuleType("requests")
    response = _FakeResponse(payload={"code": 500, "error": "release leaked test-key"})

    def post(url, *, headers=None, json=None, timeout=None, allow_redirects=None):
        return response

    setattr(fake, "post", post)
    monkeypatch.setitem(sys.modules, "requests", fake)

    result = AceStepMusic().execute(
        {
            "prompt": "cinematic score",
            "duration_seconds": 10,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "release leaked" not in result.error
    assert "test-key" not in result.error
    assert "release_task returned no task_id" in result.error
    assert response.closed is True


def test_transport_exception_detail_is_not_reflected(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    monkeypatch.setattr(AceStepMusic, "get_status", lambda self: ToolStatus.AVAILABLE)
    fake = types.ModuleType("requests")

    def post(url, *, headers=None, json=None, timeout=None, allow_redirects=None):
        raise RuntimeError("transport leaked test-key")

    setattr(fake, "post", post)
    monkeypatch.setitem(sys.modules, "requests", fake)

    result = AceStepMusic().execute(
        {
            "prompt": "cinematic score",
            "duration_seconds": 10,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error == "ACE-Step generation failed"
    assert "transport leaked" not in result.error
    assert "test-key" not in result.error


def test_sensitive_release_task_id_is_rejected_before_polling(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    monkeypatch.setattr(AceStepMusic, "get_status", lambda self: ToolStatus.AVAILABLE)
    fake = types.ModuleType("requests")
    calls = 0

    def post(url, *, headers=None, json=None, timeout=None, allow_redirects=None):
        nonlocal calls
        calls += 1
        if calls > 1:
            raise AssertionError("sensitive task ID must not be polled")
        return _FakeResponse(payload={"code": 200, "data": {"task_id": "test-key"}})

    setattr(fake, "post", post)
    monkeypatch.setitem(sys.modules, "requests", fake)

    result = AceStepMusic().execute(
        {
            "prompt": "cinematic score",
            "duration_seconds": 10,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "test-key" not in result.error
    assert "release_task returned no task_id" in result.error
    assert calls == 1


def test_music_gen_prefers_ace_step_over_elevenlabs(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-ace-key")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    monkeypatch.setattr(AceStepMusic, "get_status", lambda self: ToolStatus.AVAILABLE)

    def fake_ace_execute(self, inputs):
        return ToolResult(success=True, data={"provider": "ace_step"})

    def fail_if_elevenlabs_runs(self, inputs, api_key):
        raise AssertionError("ElevenLabs must not run when ACE-Step is available")

    monkeypatch.setattr(AceStepMusic, "execute", fake_ace_execute)
    monkeypatch.setattr(MusicGen, "_generate", fail_if_elevenlabs_runs)

    result = MusicGen().execute(
        {
            "prompt": "cinematic score",
            "duration_seconds": 12,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is True
    assert result.data["provider"] == "ace_step"


def test_music_gen_ace_route_preflights_output_before_health(monkeypatch, tmp_path):
    blocked_parent = tmp_path / "not-a-directory"
    blocked_parent.write_text("blocked", encoding="utf-8")
    health_calls = 0

    def unexpected_health(self):
        nonlocal health_calls
        health_calls += 1
        return ToolStatus.AVAILABLE

    monkeypatch.setattr(AceStepMusic, "get_status", unexpected_health)

    result = MusicGen().execute(
        {
            "prompt": "cinematic score",
            "duration_seconds": 12,
            "output_path": str(blocked_parent / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "output directory" in result.error
    assert health_calls == 0


def test_ace_route_rejects_existing_directory_before_health(monkeypatch, tmp_path):
    output_path = tmp_path / "score.mp3"
    output_path.mkdir()

    def unexpected_health(self):
        raise AssertionError("ACE health must not run for an invalid destination")

    monkeypatch.setattr(AceStepMusic, "get_status", unexpected_health)

    result = MusicGen().execute(
        {
            "prompt": "cinematic score",
            "duration_seconds": 12,
            "output_path": str(output_path),
        }
    )

    assert result.success is False
    assert result.error == "output_path must not be an existing directory"


@pytest.mark.parametrize("kind", ["fifo", "symlink"])
def test_ace_route_rejects_special_destination_before_health(monkeypatch, tmp_path, kind):
    output_path = tmp_path / "score.mp3"
    if kind == "fifo":
        import os

        os.mkfifo(output_path)
    else:
        target = tmp_path / "target.mp3"
        target.write_bytes(b"existing")
        output_path.symlink_to(target)

    def unexpected_health(self):
        raise AssertionError("ACE health must not run for an invalid destination")

    monkeypatch.setattr(AceStepMusic, "get_status", unexpected_health)

    result = MusicGen().execute(
        {
            "prompt": "cinematic score",
            "duration_seconds": 12,
            "output_path": str(output_path),
        }
    )

    assert result.success is False
    assert result.error == "output_path must be absent or an existing regular file"


def test_music_gen_does_not_implicitly_fallback_to_paid_elevenlabs(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    monkeypatch.setattr(AceStepMusic, "get_status", lambda self: ToolStatus.UNAVAILABLE)
    called = False

    def fake_generate(self, inputs, api_key):
        nonlocal called
        called = True
        return ToolResult(success=True, data={"provider": "elevenlabs"})

    monkeypatch.setattr(MusicGen, "_generate", fake_generate)

    result = MusicGen().execute(
        {
            "prompt": "cinematic score",
            "duration_seconds": 12,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "explicit" in result.error.lower()
    assert called is False


def test_music_gen_requires_paid_approval_for_elevenlabs(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    called = False

    def fake_generate(self, inputs, api_key):
        nonlocal called
        called = True
        return ToolResult(success=True, data={"provider": "elevenlabs"})

    monkeypatch.setattr(MusicGen, "_generate", fake_generate)

    result = MusicGen().execute(
        {
            "provider": "elevenlabs",
            "prompt": "cinematic score",
            "duration_seconds": 12,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "paid_call_approved=true" in result.error
    assert called is False


def test_music_gen_runs_explicitly_approved_elevenlabs_request(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    called = False

    def fake_generate(self, inputs, api_key):
        nonlocal called
        called = True
        return ToolResult(success=True, data={"provider": "elevenlabs"})

    monkeypatch.setattr(MusicGen, "_generate", fake_generate)

    result = MusicGen().execute(
        {
            "provider": "elevenlabs",
            "paid_call_approved": True,
            "prompt": "cinematic score",
            "duration_seconds": 12,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is True
    assert result.data["provider"] == "elevenlabs"
    assert called is True


def test_elevenlabs_preflights_destination_before_paid_post(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    blocked_parent = tmp_path / "not-a-directory"
    blocked_parent.write_text("file", encoding="utf-8")
    fake = types.ModuleType("requests")
    post_calls = 0

    def post(*args, **kwargs):
        nonlocal post_calls
        post_calls += 1
        return _FakeResponse(content=_TINY_VALID_MP3, headers={"Content-Type": "audio/mpeg"})

    setattr(fake, "post", post)
    monkeypatch.setitem(sys.modules, "requests", fake)

    result = MusicGen().execute(
        {
            "provider": "elevenlabs",
            "paid_call_approved": True,
            "prompt": "score",
            "duration_seconds": 12,
            "output_path": str(blocked_parent / "score.mp3"),
        }
    )

    assert result.success is False
    assert post_calls == 0


def test_elevenlabs_rejects_existing_directory_before_paid_generation(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    output_path = tmp_path / "score.mp3"
    output_path.mkdir()
    generation_calls = 0

    def unexpected_generate(self, inputs, api_key):
        nonlocal generation_calls
        generation_calls += 1
        raise AssertionError("paid generation must not run for an invalid destination")

    monkeypatch.setattr(MusicGen, "_generate", unexpected_generate)

    result = MusicGen().execute(
        {
            "provider": "elevenlabs",
            "paid_call_approved": True,
            "prompt": "score",
            "duration_seconds": 12,
            "output_path": str(output_path),
        }
    )

    assert result.success is False
    assert result.error == "output_path must not be an existing directory"
    assert generation_calls == 0


def test_elevenlabs_rejects_numeric_string_duration_before_paid_generation(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    generation_calls = 0

    def unexpected_generate(self, inputs, api_key):
        nonlocal generation_calls
        generation_calls += 1
        raise AssertionError("paid generation must not run for a schema-invalid duration")

    monkeypatch.setattr(MusicGen, "_generate", unexpected_generate)

    result = MusicGen().execute(
        {
            "provider": "elevenlabs",
            "paid_call_approved": True,
            "prompt": "score",
            "duration_seconds": "3",
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error == "duration_seconds must be a number"
    assert generation_calls == 0


def test_elevenlabs_transport_exception_detail_is_not_reflected(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")

    def fail_generate(self, inputs, api_key):
        raise RuntimeError("transport leaked test-eleven-key")

    monkeypatch.setattr(MusicGen, "_generate", fail_generate)

    result = MusicGen().execute(
        {
            "provider": "elevenlabs",
            "paid_call_approved": True,
            "prompt": "score",
            "duration_seconds": 3,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error == "ElevenLabs music generation failed"
    assert "transport leaked" not in result.error
    assert "test-eleven-key" not in result.error


@pytest.mark.parametrize("kind", ["fifo", "symlink"])
def test_elevenlabs_rejects_unsupported_destination_before_paid_generation(
    monkeypatch, tmp_path, kind
):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    output_path = tmp_path / "score.mp3"
    if kind == "fifo":
        import os

        os.mkfifo(output_path)
    else:
        target = tmp_path / "target.mp3"
        target.write_bytes(b"existing")
        output_path.symlink_to(target)
    generation_calls = 0

    def unexpected_generate(self, inputs, api_key):
        nonlocal generation_calls
        generation_calls += 1
        raise AssertionError("paid generation must not run for an unsupported destination")

    monkeypatch.setattr(MusicGen, "_generate", unexpected_generate)

    result = MusicGen().execute(
        {
            "provider": "elevenlabs",
            "paid_call_approved": True,
            "prompt": "score",
            "duration_seconds": 12,
            "output_path": str(output_path),
        }
    )

    assert result.success is False
    assert result.error == "output_path must be absent or an existing regular file"
    assert generation_calls == 0


def test_elevenlabs_rejects_broken_ffprobe_before_paid_generation(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    ffprobe = tmp_path / "ffprobe"
    ffprobe.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    ffprobe.chmod(0o700)
    monkeypatch.setattr(AceStepMusic, "_ffprobe_path", staticmethod(lambda: str(ffprobe)))
    generation_calls = 0

    def unexpected_generate(self, inputs, api_key):
        nonlocal generation_calls
        generation_calls += 1
        raise AssertionError("paid generation must not run with unusable ffprobe")

    monkeypatch.setattr(MusicGen, "_generate", unexpected_generate)

    result = MusicGen().execute(
        {
            "provider": "elevenlabs",
            "paid_call_approved": True,
            "prompt": "score",
            "duration_seconds": 12,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error == "a functional ffprobe is required to validate ElevenLabs audio"
    assert generation_calls == 0


def test_elevenlabs_rejects_json_body_and_preserves_existing_output(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    output = tmp_path / "score.mp3"
    output.write_bytes(b"existing")
    fake = types.ModuleType("requests")

    def post(*args, **kwargs):
        return _FakeResponse(
            content=b'{"error":"generation failed"}',
            headers={"Content-Type": "application/json"},
        )

    setattr(fake, "post", post)
    monkeypatch.setitem(sys.modules, "requests", fake)

    result = MusicGen().execute(
        {
            "provider": "elevenlabs",
            "paid_call_approved": True,
            "prompt": "score",
            "duration_seconds": 12,
            "output_path": str(output),
        }
    )

    assert result.success is False
    assert output.read_bytes() == b"existing"


def test_elevenlabs_streams_valid_mp3_and_closes_response(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    output = tmp_path / "score.mp3"
    captured: dict = {}

    class Response(_FakeResponse):
        closed = False

        def close(self):
            self.closed = True

    response = Response(content=_TINY_VALID_MP3, headers={"Content-Type": "audio/mpeg"})
    fake = types.ModuleType("requests")

    def post(*args, **kwargs):
        captured.update(kwargs)
        return response

    setattr(fake, "post", post)
    monkeypatch.setitem(sys.modules, "requests", fake)

    result = MusicGen().execute(
        {
            "provider": "elevenlabs",
            "paid_call_approved": True,
            "prompt": "score",
            "duration_seconds": 12,
            "output_path": str(output),
        }
    )

    assert result.success is True
    assert output.read_bytes() == _TINY_VALID_MP3
    assert captured["stream"] is True
    assert captured["allow_redirects"] is False
    assert response.closed is True
    assert list(tmp_path.glob("*.part")) == []


def test_music_gen_reports_zero_cost_when_ace_step_is_available(monkeypatch):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-ace-key")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    monkeypatch.setattr(AceStepMusic, "get_status", lambda self: ToolStatus.AVAILABLE)

    assert MusicGen().estimate_cost({"duration_seconds": 120}) == 0.0


def test_commissioned_pascal_profile_does_not_claim_20gb_vram():
    profile = AceStepMusic().get_info()["resource_profile"]

    assert profile["vram_mb"] <= 11264
    assert "cmd:ffprobe" in AceStepMusic.dependencies


def test_music_provider_runtime_and_disk_metadata_cover_bounded_execution():
    ace_inputs = {"duration_seconds": 18}
    eleven_inputs = {"provider": "elevenlabs", "duration_seconds": 18}

    assert 0 < AceStepMusic().estimate_runtime(ace_inputs) <= AceStepMusic._MAX_WAIT
    assert MusicGen().estimate_runtime(ace_inputs) == AceStepMusic().estimate_runtime(ace_inputs)
    assert MusicGen().estimate_runtime(eleven_inputs) > 0
    assert ElevenLabsMusic().estimate_runtime({"duration_seconds": 18}) > 0
    assert MusicGen.resource_profile.disk_mb >= 200
    assert ElevenLabsMusic.resource_profile.disk_mb >= 200


def test_ace_step_skill_matches_current_http_adapter():
    root = Path(__file__).resolve().parents[2]
    body = (root / ".agents/skills/acestep/SKILL.md").read_text(encoding="utf-8")

    assert "tools/audio/ace_step_music.py" in body
    assert "ACESTEP_API_URL" in body
    assert "ACESTEP_API_KEY" in body
    assert "Runs on RunPod serverless" not in body
    assert "Requires `RUNPOD_API_KEY`" not in body
    assert "python tools/music_gen.py" not in body
    assert "related_skills: [music]" not in body


def test_music_guidance_and_qa_plan_match_commissioned_provider_policy():
    root = Path(__file__).resolve().parents[2]
    usage = (root / "skills/creative/music-gen-usage.md").read_text(encoding="utf-8")
    cinematic = (root / "skills/pipelines/cinematic/asset-director.md").read_text(
        encoding="utf-8"
    )
    qa_plan = (root / "tests/qa/QA_PLAN.md").read_text(encoding="utf-8")

    assert "private ACE-Step" in usage
    assert "explicit ElevenLabs" in usage
    assert "never an automatic fallback" in usage
    assert "Prefer `music_gen`" in cinematic
    assert "private ACE-Step" in cinematic
    assert "all ready to run" not in qa_plan
    for missing_script in ("test_01_tts.py", "test_02_image_gen.py", "test_03_music.py"):
        assert missing_script not in qa_plan


def test_requires_explicit_output_path():
    assert "output_path" in AceStepMusic.input_schema["required"]


def test_music_gen_is_registered_as_a_selector(monkeypatch):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-ace-key")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    monkeypatch.setattr(AceStepMusic, "get_status", lambda self: ToolStatus.AVAILABLE)

    assert MusicGen().get_info()["provider"] == "selector"


def test_music_selector_metadata_matches_supported_music_operations():
    assert "acestep" in MusicGen.agent_skills
    assert "music" not in AceStepMusic.agent_skills
    assert "sound-effects" not in MusicGen.agent_skills
    assert "generate_sfx" not in MusicGen.capabilities
    assert "generate_sfx" not in ElevenLabsMusic.capabilities
    assert "cmd:ffprobe" in ElevenLabsMusic.dependencies
    assert "generate_music" in AceStepMusic.capabilities
    assert AceStepMusic.supports["local_generation"] is False
    assert "ACESTEP_API_URL" in MusicGen.install_instructions
    assert "ELEVENLABS_API_KEY" in MusicGen.install_instructions
    assert not {"lyrics", "thinking", "seed"} & ElevenLabsMusic.input_schema["properties"].keys()


def test_music_selector_schema_describes_provider_specific_duration_contracts():
    duration = MusicGen.input_schema["properties"]["duration_seconds"]
    conditional = MusicGen.input_schema["allOf"][0]

    assert "Omitting" not in duration["description"]
    assert "minimum" not in duration
    assert conditional["then"]["properties"]["duration_seconds"] == {
        "minimum": 3,
        "maximum": 600,
    }
    assert conditional["else"]["properties"]["duration_seconds"] == {
        "minimum": 10,
        "maximum": 600,
    }

    base = {"prompt": "score", "output_path": "score.mp3"}
    jsonschema.validate({**base, "duration_seconds": 10}, MusicGen.input_schema)
    jsonschema.validate(
        {**base, "provider": "elevenlabs", "duration_seconds": 3},
        MusicGen.input_schema,
    )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**base, "duration_seconds": 3}, MusicGen.input_schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {**base, "provider": "elevenlabs", "duration_seconds": "3"},
            MusicGen.input_schema,
        )


def test_provider_skill_links_are_semantically_scoped():
    assert GoogleMusic.agent_skills == ["lyria"]
    assert FreesoundMusic.agent_skills == []
    assert PixabayMusic.agent_skills == []
    assert ElevenLabsMusic.agent_skills == ["music", "elevenlabs"]


def test_music_provider_docs_match_ace_first_remote_service_contract():
    root = Path(__file__).resolve().parents[2]
    providers = (root / "docs/PROVIDERS.md").read_text(encoding="utf-8")
    architecture = (root / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
    cinematic = (root / "skills/pipelines/cinematic/asset-director.md").read_text(
        encoding="utf-8"
    )
    proposal = (root / "skills/pipelines/explainer/proposal-director.md").read_text(
        encoding="utf-8"
    )
    qa_plan = (root / "tests/qa/QA_PLAN.md").read_text(encoding="utf-8")

    assert "Authenticated local ACE-Step" not in (AceStepMusic.__doc__ or "")
    assert "$0 + GPU** | Private ACE-Step" not in providers
    assert "Free local service" not in providers
    assert "separately hosted private ACE-Step service" in providers
    assert "music_gen` (ElevenLabs, paid)" not in cinematic
    assert "music_gen (ElevenLabs)" not in proposal
    assert "music_gen` (ElevenLabs)" not in qa_plan
    assert "ACESTEP_API_URL" in architecture
    assert "ACESTEP_API_KEY" in architecture
    assert "elevenlabs_music" in architecture


def test_music_selector_schema_exposes_supported_ace_inputs():
    properties = MusicGen.input_schema["properties"]

    assert {"lyrics", "thinking", "seed", "force_instrumental"} <= properties.keys()


@pytest.mark.parametrize(
    "field, invalid_value, expected_error",
    [
        ("lyrics", [], "lyrics"),
        ("thinking", "false", "thinking"),
        ("seed", True, "seed"),
        ("seed", "42", "seed"),
        ("force_instrumental", "true", "force_instrumental"),
    ],
)
def test_ace_specific_inputs_are_validated_by_provider_and_selector(
    field, invalid_value, expected_error, tmp_path
):
    request = {
        "prompt": "cinematic score",
        "duration_seconds": 12,
        "output_path": str(tmp_path / "score.mp3"),
        field: invalid_value,
    }

    assert expected_error in str(AceStepMusic.validate_inputs(request))
    assert expected_error in str(MusicGen.validate_inputs(request, "ace_step"))


def test_invalid_ace_seed_fails_before_readiness(monkeypatch, tmp_path):
    def unexpected_health(self):
        raise AssertionError("ACE health must not run for malformed provider inputs")

    monkeypatch.setattr(AceStepMusic, "get_status", unexpected_health)

    result = MusicGen().execute(
        {
            "prompt": "cinematic score",
            "duration_seconds": 12,
            "output_path": str(tmp_path / "score.mp3"),
            "seed": "42",
        }
    )

    assert result.success is False
    assert result.error == "seed must be an integer"


def test_elevenlabs_music_requires_ffprobe_for_readiness(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    monkeypatch.setattr(AceStepMusic, "_ffprobe_path", staticmethod(lambda: ""))

    assert ElevenLabsMusic().get_status() == ToolStatus.UNAVAILABLE


def test_rejects_cross_origin_audio_download_without_leaking_token(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    task_result = json.dumps(
        [{"file": "https://attacker.invalid/result.mp3", "seed_value": "42"}]
    )
    fake = types.ModuleType("requests")
    get_called = False

    def post(url, *, headers=None, json=None, timeout=None, allow_redirects=None):
        if url.endswith("/release_task"):
            return _FakeResponse(payload={"code": 200, "data": {"task_id": "task-1"}})
        return _FakeResponse(
            payload={"code": 200, "data": [{"status": 1, "result": task_result}]}
        )

    def get(url, *, headers=None, timeout=None, stream=None, allow_redirects=None):
        nonlocal get_called
        if url.endswith("/health"):
            return _FakeResponse(
                payload={
                    "code": 200,
                    "data": {
                        "status": "ok",
                        "models_initialized": True,
                        "loaded_model": "acestep-v15-turbo",
                    },
                }
            )
        get_called = True
        return _FakeResponse(content=b"must-not-download")

    setattr(fake, "post", post)
    setattr(fake, "get", get)
    monkeypatch.setitem(sys.modules, "requests", fake)

    result = AceStepMusic().execute(
        {
            "prompt": "cinematic score",
            "duration_seconds": 10,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "outside configured ACE-Step origin" in result.error
    assert get_called is False


def test_provider_task_failure_detail_is_not_reflected(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    fake = types.ModuleType("requests")

    def get(url, *, headers=None, timeout=None, stream=None, allow_redirects=None):
        return _FakeResponse(
            payload={
                "code": 200,
                "data": {
                    "status": "ok",
                    "models_initialized": True,
                    "loaded_model": "acestep-v15-turbo",
                },
            }
        )

    def post(url, *, headers=None, json=None, timeout=None, allow_redirects=None):
        if url.endswith("/release_task"):
            return _FakeResponse(payload={"code": 200, "data": {"task_id": "task-1"}})
        return _FakeResponse(
            payload={
                "code": 200,
                "data": [
                    {
                        "status": 2,
                        "result": json_module.dumps(
                            [{"error": "GPU out of memory test-key"}]
                        ),
                    }
                ],
            }
        )

    json_module = json
    setattr(fake, "get", get)
    setattr(fake, "post", post)
    monkeypatch.setitem(sys.modules, "requests", fake)

    result = AceStepMusic().execute(
        {
            "prompt": "cinematic score",
            "duration_seconds": 10,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "GPU out of memory" not in result.error
    assert "test-key" not in result.error
    assert "task failed" in result.error


def test_rejects_failed_query_wrapper(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    monkeypatch.setattr(AceStepMusic, "get_status", lambda self: ToolStatus.AVAILABLE)
    monkeypatch.setattr(AceStepMusic, "_MAX_WAIT", 0.01)
    monkeypatch.setattr(AceStepMusic, "_POLL_INTERVAL", 0.0)
    fake = types.ModuleType("requests")

    def post(url, *, headers=None, json=None, timeout=None, allow_redirects=None):
        if url.endswith("/release_task"):
            return _FakeResponse(payload={"code": 200, "data": {"task_id": "task-1"}})
        return _FakeResponse(
            payload={"code": 500, "error": "queue store unavailable test-key", "data": []}
        )

    setattr(fake, "post", post)
    monkeypatch.setitem(sys.modules, "requests", fake)

    result = AceStepMusic().execute(
        {"prompt": "cinematic score", "duration_seconds": 10, "output_path": str(tmp_path / "score.mp3")}
    )

    assert result.success is False
    assert result.error is not None
    assert "queue store unavailable" not in result.error
    assert "test-key" not in result.error
    assert "query_result failed" in result.error


def test_rejects_non_audio_download_without_writing_output(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    fake = types.ModuleType("requests")
    task_result = json.dumps([{"file": "/v1/audio?path=result.mp3"}])

    def get(url, *, headers=None, timeout=None, stream=None, allow_redirects=None):
        if url.endswith("/health"):
            return _FakeResponse(
                payload={
                    "code": 200,
                    "data": {
                        "status": "ok",
                        "models_initialized": True,
                        "loaded_model": "acestep-v15-turbo",
                    },
                }
            )
        return _FakeResponse(
            content=b"<html>upstream error</html>",
            headers={"Content-Type": "text/test-key"},
        )

    def post(url, *, headers=None, json=None, timeout=None, allow_redirects=None):
        if url.endswith("/release_task"):
            return _FakeResponse(payload={"code": 200, "data": {"task_id": "task-1"}})
        return _FakeResponse(payload={"code": 200, "data": [{"status": 1, "result": task_result}]})

    setattr(fake, "get", get)
    setattr(fake, "post", post)
    monkeypatch.setitem(sys.modules, "requests", fake)
    output = tmp_path / "score.mp3"

    result = AceStepMusic().execute(
        {"prompt": "cinematic score", "duration_seconds": 10, "output_path": str(output)}
    )

    assert result.success is False
    assert result.error is not None
    assert "audio content" in result.error
    assert "test-key" not in result.error
    assert output.exists() is False


@pytest.mark.parametrize(
    ("inputs", "expected_error"),
    [
        ({"prompt": "score", "duration_seconds": 5, "output_path": "score.mp3"}, "between 10 and 600"),
        ({"prompt": "score", "duration_seconds": "10", "output_path": "score.mp3"}, "must be a number"),
        ({"prompt": "score", "duration_seconds": 10, "output_path": "score.wav"}, "end in .mp3"),
        ({"prompt": "", "duration_seconds": 10, "output_path": "score.mp3"}, "prompt"),
    ],
)
def test_ace_rejects_invalid_request_before_readiness(monkeypatch, inputs, expected_error):
    monkeypatch.setattr(
        AceStepMusic,
        "get_status",
        lambda self: (_ for _ in ()).throw(AssertionError("readiness must not run")),
    )

    result = AceStepMusic().execute(inputs)

    assert result.success is False
    assert result.error is not None
    assert expected_error in result.error


def test_music_gen_rejects_invalid_ace_request_before_health(monkeypatch, tmp_path):
    health_called = False

    def status(self):
        nonlocal health_called
        health_called = True
        return ToolStatus.AVAILABLE

    monkeypatch.setattr(AceStepMusic, "get_status", status)

    result = MusicGen().execute(
        {
            "provider": "ace_step",
            "prompt": "score",
            "duration_seconds": 5,
            "output_path": str(tmp_path / "score.wav"),
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "between 10 and 600" in result.error
    assert health_called is False


def test_music_gen_missing_duration_is_controlled_before_paid_call(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    generation_called = False

    def generate(self, inputs, api_key):
        nonlocal generation_called
        generation_called = True
        return ToolResult(success=False, error="must not run")

    monkeypatch.setattr(MusicGen, "_generate", generate)

    result = MusicGen().execute(
        {
            "provider": "elevenlabs",
            "paid_call_approved": True,
            "prompt": "score",
            "output_path": str(tmp_path / "score.mp3"),
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "duration_seconds" in result.error
    assert generation_called is False


def test_rejects_structurally_invalid_mp3_and_preserves_existing_output(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    monkeypatch.setattr(AceStepMusic, "get_status", lambda self: ToolStatus.AVAILABLE)
    fake = types.ModuleType("requests")
    task_result = json.dumps([{"file": "/v1/audio?path=result.mp3"}])

    def post(url, *, headers=None, json=None, timeout=None, allow_redirects=None):
        if url.endswith("/release_task"):
            return _FakeResponse(payload={"code": 200, "data": {"task_id": "task-1"}})
        return _FakeResponse(payload={"code": 200, "data": [{"status": 1, "result": task_result}]})

    def get(url, *, headers=None, timeout=None, stream=None, allow_redirects=None):
        return _FakeResponse(content=b"ID3not-a-real-mp3", headers={"Content-Type": "audio/mpeg"})

    setattr(fake, "post", post)
    setattr(fake, "get", get)
    monkeypatch.setitem(sys.modules, "requests", fake)
    output = tmp_path / "score.mp3"
    output.write_bytes(b"existing-audio")

    result = AceStepMusic().execute(
        {"prompt": "cinematic score", "duration_seconds": 10, "output_path": str(output)}
    )

    assert result.success is False
    assert result.error is not None
    assert "valid MP3" in result.error
    assert output.read_bytes() == b"existing-audio"


def test_registry_exposes_explicit_elevenlabs_music_provider(monkeypatch, tmp_path):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
    registry = ToolRegistry()
    registry.discover("tools.audio")
    providers = [
        tool
        for tool in registry.get_by_provider("elevenlabs")
        if tool.capability == "music_generation"
    ]

    assert [tool.name for tool in providers] == ["elevenlabs_music"]
    result = providers[0].execute(
        {
            "prompt": "score",
            "duration_seconds": 10,
            "output_path": str(tmp_path / "score.mp3"),
        }
    )
    assert result.success is False
    assert result.error is not None
    assert "paid_call_approved=true" in result.error


def test_oversized_ace_download_preserves_existing_output(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_API_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("ACESTEP_API_KEY", "test-key")
    monkeypatch.setattr(AceStepMusic, "get_status", lambda self: ToolStatus.AVAILABLE)
    monkeypatch.setattr(AceStepMusic, "_MAX_DOWNLOAD_BYTES", 16)
    fake = types.ModuleType("requests")
    task_result = json.dumps([{"file": "/v1/audio?path=result.mp3"}])

    def post(url, *, headers=None, json=None, timeout=None, allow_redirects=None):
        if url.endswith("/release_task"):
            return _FakeResponse(payload={"code": 200, "data": {"task_id": "task-1"}})
        return _FakeResponse(payload={"code": 200, "data": [{"status": 1, "result": task_result}]})

    def get(url, *, headers=None, timeout=None, stream=None, allow_redirects=None):
        return _FakeResponse(content=_TINY_VALID_MP3, headers={"Content-Type": "audio/mpeg"})

    setattr(fake, "post", post)
    setattr(fake, "get", get)
    monkeypatch.setitem(sys.modules, "requests", fake)
    output = tmp_path / "score.mp3"
    output.write_bytes(b"existing-audio")

    result = AceStepMusic().execute(
        {"prompt": "cinematic score", "duration_seconds": 10, "output_path": str(output)}
    )

    assert result.success is False
    assert result.error is not None
    assert "100 MiB limit" in result.error
    assert output.read_bytes() == b"existing-audio"
    assert list(tmp_path.glob("*.part")) == []
