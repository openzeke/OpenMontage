"""Contract tests for the current HeyGen v3 avatar-video API."""

from __future__ import annotations

from typing import Any

import pytest

from tools.video import _shared
from tools.video._shared import generate_heygen_video, poll_heygen
from tools.video.heygen_video import HeyGenVideo


class _JsonResponse:
    def __init__(self, payload: dict[str, Any], *, content: bytes = b"") -> None:
        self._payload = payload
        self.content = content

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


def test_generate_heygen_video_uses_documented_v3_avatar_contract(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    output_path = tmp_path / "presenter.mp4"
    calls: list[tuple[str, str]] = []

    def fake_post(url, *, headers, json, timeout):
        calls.append(("post", url))
        assert url == "https://api.heygen.com/v3/videos"
        assert headers == {"x-api-key": "test-key", "Content-Type": "application/json"}
        assert json == {
            "type": "avatar",
            "avatar_id": "avatar-123",
            "script": "Plan rigorously. Build only what matters.",
            "motion_prompt": "Natural restrained hand gestures.",
            "aspect_ratio": "16:9",
            "output_format": "mp4",
        }
        assert timeout == 30
        return _JsonResponse({"data": {"video_id": "video-123", "status": "pending", "output_format": "mp4"}})

    def fake_get(url, *, headers=None, timeout):
        calls.append(("get", url))
        if url == "https://api.heygen.com/v3/videos/video-123":
            assert headers == {"x-api-key": "test-key"}
            assert timeout == 30
            return _JsonResponse(
                {
                    "data": {
                        "id": "video-123",
                        "status": "completed",
                        "video_url": "https://files.heygen.ai/video/video-123.mp4",
                        "duration": 5.0,
                    }
                }
            )
        assert url == "https://files.heygen.ai/video/video-123.mp4"
        assert headers is None
        assert timeout == 120
        return _JsonResponse({}, content=b"video-bytes")

    monkeypatch.setattr("requests.post", fake_post)
    monkeypatch.setattr("requests.get", fake_get)
    monkeypatch.setattr(_shared, "_is_valid_video", lambda path: True)

    result = generate_heygen_video(
        {
            "prompt": "Natural restrained hand gestures.",
            "script": "Plan rigorously. Build only what matters.",
            "avatar_id": "avatar-123",
            "aspect_ratio": "16:9",
            "output_path": str(output_path),
            "paid_call_approved": True,
            "expected_cost_usd": 1.0,
        }
    )

    assert result.success is True
    assert result.model == "avatar"
    assert result.data["video_id"] == "video-123"
    assert result.data["duration_seconds"] == 5.0
    assert result.data["cost_reported"] is False
    assert result.data["expected_cost_ceiling_usd"] == 1.0
    assert result.cost_usd == 0.0
    assert output_path.read_bytes() == b"video-bytes"
    assert calls == [
        ("post", "https://api.heygen.com/v3/videos"),
        ("get", "https://api.heygen.com/v3/videos/video-123"),
        ("get", "https://files.heygen.ai/video/video-123.mp4"),
    ]


def test_generate_heygen_video_rejects_invalid_sources_before_api_call(monkeypatch):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")

    def fail_post(*args, **kwargs):
        raise AssertionError("invalid input must not reach HeyGen")

    monkeypatch.setattr("requests.post", fail_post)

    approval = {"paid_call_approved": True, "expected_cost_usd": 1.0}

    missing_visual = generate_heygen_video({"script": "Hello", **approval})
    assert missing_visual.success is False
    assert missing_visual.error is not None
    assert "exactly one visual source" in missing_visual.error

    multiple_visuals = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "reference_image_url": "https://example.com/person.png",
            **approval,
        }
    )
    assert multiple_visuals.success is False
    assert multiple_visuals.error is not None
    assert "exactly one visual source" in multiple_visuals.error

    image_without_voice = generate_heygen_video(
        {"script": "Hello", "reference_image_url": "https://example.com/person.png", **approval}
    )
    assert image_without_voice.success is False
    assert image_without_voice.error is not None
    assert "require voice_id" in image_without_voice.error


def test_generate_heygen_video_requires_explicit_paid_call_approval(monkeypatch):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")

    def fail_post(*args, **kwargs):
        raise AssertionError("unapproved input must not reach HeyGen")

    monkeypatch.setattr("requests.post", fail_post)

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "expected_cost_usd": 1.0,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen generation requires paid_call_approved=true."


def test_heygen_metadata_does_not_advertise_gateway_models_or_paid_retries():
    tool = HeyGenVideo()

    assert set(tool.provider_matrix) == {"avatar", "image"}
    assert tool.fallback is None
    assert tool.fallback_tools == []
    assert tool.retry_policy.max_retries == 0
    assert set(tool.dependencies) == {"env:HEYGEN_API_KEY", "cmd:ffprobe"}
    assert "veo_3_1" not in str(tool.get_info()).lower()


def test_generate_heygen_video_does_not_reflect_malformed_response_payload(monkeypatch):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")

    def fake_post(*args, **kwargs):
        return _JsonResponse({"error": "sensitive-script-and-provider-diagnostics"})

    monkeypatch.setattr("requests.post", fake_post)

    result = generate_heygen_video(
        {
            "script": "sensitive-script-and-provider-diagnostics",
            "avatar_id": "avatar-123",
            "paid_call_approved": True,
            "expected_cost_usd": 1.0,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen create response did not include a valid video_id."
    assert "sensitive-script" not in result.error


def test_generate_heygen_video_rejects_invalid_download_without_clobbering_output(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    output_path = tmp_path / "presenter.mp4"
    output_path.write_bytes(b"existing-video")

    def fake_post(*args, **kwargs):
        return _JsonResponse({"data": {"video_id": "video-123", "status": "pending"}})

    def fake_get(url, *, headers=None, timeout):
        assert url == "https://files.heygen.ai/video/video-123.mp4"
        return _JsonResponse({}, content=b"<html>provider error</html>")

    monkeypatch.setattr("requests.post", fake_post)
    monkeypatch.setattr("requests.get", fake_get)
    monkeypatch.setattr(
        _shared,
        "poll_heygen",
        lambda *args, **kwargs: {
            "id": "video-123",
            "status": "completed",
            "video_url": "https://files.heygen.ai/video/video-123.mp4",
        },
    )
    monkeypatch.setattr(_shared, "_is_valid_video", lambda path: False, raising=False)

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "output_path": str(output_path),
            "paid_call_approved": True,
            "expected_cost_usd": 1.0,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen download was not a valid video artifact."
    assert output_path.read_bytes() == b"existing-video"
    assert list(tmp_path.glob(".*.part")) == []


def test_poll_heygen_does_not_reflect_provider_failure_message(monkeypatch):
    def fake_get(*args, **kwargs):
        return _JsonResponse(
            {
                "data": {
                    "id": "video-123",
                    "status": "failed",
                    "failure_code": "POLICY_REJECTED",
                    "failure_message": "sensitive-script-and-provider-diagnostics",
                }
            }
        )

    monkeypatch.setattr("requests.get", fake_get)

    with pytest.raises(RuntimeError) as exc_info:
        poll_heygen("video-123", "test-key")

    assert str(exc_info.value) == "HeyGen generation failed (code=POLICY_REJECTED)."
    assert "sensitive-script" not in str(exc_info.value)


def test_generate_heygen_video_rejects_directory_output_before_paid_call(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    output_path = tmp_path / "not-a-file.mp4"
    output_path.mkdir()

    def fail_post(*args, **kwargs):
        raise AssertionError("invalid output target must not reach HeyGen")

    monkeypatch.setattr("requests.post", fail_post)

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "output_path": str(output_path),
            "paid_call_approved": True,
            "expected_cost_usd": 1.0,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen output_path must target a regular file."


def test_generate_heygen_video_rejects_non_https_download_url(monkeypatch):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")

    def fake_post(*args, **kwargs):
        return _JsonResponse({"data": {"video_id": "video-123", "status": "pending"}})

    def fail_get(*args, **kwargs):
        raise AssertionError("invalid download URL must not be fetched")

    monkeypatch.setattr("requests.post", fake_post)
    monkeypatch.setattr("requests.get", fail_get)
    monkeypatch.setattr(
        _shared,
        "poll_heygen",
        lambda *args, **kwargs: {
            "id": "video-123",
            "status": "completed",
            "video_url": "file:///etc/passwd",
        },
    )

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "paid_call_approved": True,
            "expected_cost_usd": 1.0,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen completed without a valid HTTPS video_url."
