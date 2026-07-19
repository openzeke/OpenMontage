"""Contract tests for the current HeyGen v3 avatar-video API."""

from __future__ import annotations

from typing import Any

import pytest
import requests

from tools.base_tool import ToolStatus
from tools.video import _shared
from tools.video import heygen_video as heygen_module
from tools.video._shared import generate_heygen_video, poll_heygen
from tools.video.heygen_video import HeyGenVideo


class _JsonResponse:
    def __init__(
        self,
        payload: Any,
        *,
        content: bytes = b"",
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._payload = payload
        self._content = content
        self.status_code = status_code
        self.headers = headers or {}

    def raise_for_status(self) -> None:
        return None

    def json(self) -> Any:
        return self._payload

    def iter_content(self, chunk_size: int):
        assert chunk_size > 0
        yield self._content


def test_malformed_url_port_is_rejected_before_paid_submission(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    paid_call_attempted = False

    def fake_post(*args, **kwargs):
        nonlocal paid_call_attempted
        paid_call_attempted = True
        raise AssertionError("paid request must not be attempted")

    monkeypatch.setattr("requests.post", fake_post)
    assert _shared._is_safe_https_url(
        "https://files.heygen.ai:bad/audio.mp3",
        allowed_host_suffixes=("heygen.ai",),
    ) is False

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "audio_url": "https://files.heygen.ai:bad/audio.mp3",
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert paid_call_attempted is False


@pytest.mark.parametrize(
    "url",
    [
        "https://127.1/a",
        "https://2130706433/a",
        "https://0x7f000001/a",
        "https://0177.0.0.1/a",
        "https://localhost./a",
    ],
)
def test_noncanonical_loopback_urls_are_rejected(url):
    assert _shared._is_safe_https_url(url) is False


def test_generate_heygen_video_uses_documented_v3_avatar_contract(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    output_path = tmp_path / "presenter.mp4"
    calls: list[tuple[str, str]] = []

    def fake_post(url, *, headers, json, timeout, allow_redirects):
        calls.append(("post", url))
        assert allow_redirects is False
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

    def fake_get(url, *, headers=None, timeout, allow_redirects, stream=False):
        calls.append(("get", url))
        assert allow_redirects is False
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
        assert stream is True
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
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is True
    assert result.model == "avatar"
    assert result.data["video_id"] == "video-123"
    assert result.data["duration_seconds"] == 5.0
    assert result.data["cost_reported"] is False
    assert result.data["actual_cost_usd"] is None
    assert result.data["billing_state"] == "unknown"
    assert result.data["submission_state"] == "accepted"
    assert result.data["job_state"] == "completed"
    assert result.data["retry_safe"] is False
    assert result.cost_usd is None
    assert output_path.read_bytes() == b"video-bytes"
    assert calls == [
        ("post", "https://api.heygen.com/v3/videos"),
        ("get", "https://api.heygen.com/v3/videos/video-123"),
        ("get", "https://files.heygen.ai/video/video-123.mp4"),
    ]


def test_generate_heygen_video_rejects_authenticated_redirect(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")

    def fake_post(url, *, headers, json, timeout, allow_redirects):
        assert allow_redirects is False
        return _JsonResponse(
            {},
            status_code=307,
            headers={"Location": "https://attacker.example/collect"},
        )

    monkeypatch.setattr("requests.post", fake_post)

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen create request returned a redirect; submission status is unknown."
    assert result.data["submission_state"] == "unknown"
    assert result.data["retry_safe"] is False


def test_generate_heygen_video_marks_submit_timeout_unknown_and_not_retry_safe(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")

    def timeout_post(*args, **kwargs):
        raise requests.ReadTimeout("sensitive-script-and-provider-diagnostics")

    monkeypatch.setattr("requests.post", timeout_post)

    result = generate_heygen_video(
        {
            "script": "sensitive-script-and-provider-diagnostics",
            "avatar_id": "avatar-123",
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen create request failed; submission status is unknown."
    assert result.data["submission_state"] == "unknown"
    assert result.data["job_state"] == "unknown"
    assert result.data["retry_safe"] is False
    assert result.cost_usd is None
    assert "sensitive-script" not in result.error


def test_generate_heygen_video_preserves_video_id_when_polling_is_unknown(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    monkeypatch.setattr(
        "requests.post",
        lambda *args, **kwargs: _JsonResponse({"data": {"video_id": "video-123"}}),
    )

    def timeout_get(*args, **kwargs):
        raise requests.ReadTimeout("sensitive-script-and-provider-diagnostics")

    monkeypatch.setattr("requests.get", timeout_get)

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen status request failed; job state is unknown."
    assert result.data["submission_state"] == "accepted"
    assert result.data["job_state"] == "unknown"
    assert result.data["video_id"] == "video-123"
    assert result.data["retry_safe"] is False
    assert result.cost_usd is None
    assert "sensitive-script" not in result.error


def test_generate_heygen_video_marks_server_error_submission_unknown(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    monkeypatch.setattr(
        "requests.post",
        lambda *args, **kwargs: _JsonResponse({}, status_code=503),
    )

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen create request failed; submission status is unknown."
    assert result.data["submission_state"] == "unknown"
    assert result.data["retry_safe"] is False


def test_generate_heygen_video_rejects_untrusted_download_host(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    monkeypatch.setattr(
        _shared,
        "poll_heygen",
        lambda *args, **kwargs: {
            "id": "video-123",
            "status": "completed",
            "video_url": "https://attacker.example/video.mp4",
        },
    )
    monkeypatch.setattr(
        "requests.post",
        lambda *args, **kwargs: _JsonResponse({"data": {"video_id": "video-123"}}),
    )
    monkeypatch.setattr(
        "requests.get",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("untrusted download host must not be fetched")
        ),
    )

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen completed without a trusted HTTPS video_url."


def test_generate_heygen_video_enforces_download_size_limit(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    output_path = tmp_path / "out.mp4"
    output_path.write_bytes(b"existing")
    monkeypatch.setattr(
        _shared,
        "poll_heygen",
        lambda *args, **kwargs: {
            "id": "video-123",
            "status": "completed",
            "video_url": "https://files.heygen.ai/video/video-123.mp4",
        },
    )
    monkeypatch.setattr(
        "requests.post",
        lambda *args, **kwargs: _JsonResponse({"data": {"video_id": "video-123"}}),
    )
    monkeypatch.setattr(
        "requests.get",
        lambda *args, **kwargs: _JsonResponse(
            {},
            headers={"Content-Length": str(_shared.HEYGEN_MAX_DOWNLOAD_BYTES + 1)},
        ),
    )

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "output_path": str(output_path),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen download exceeded the maximum artifact size."
    assert output_path.read_bytes() == b"existing"


def test_generate_heygen_video_preserves_completed_job_on_download_timeout(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    monkeypatch.setattr(
        _shared,
        "poll_heygen",
        lambda *args, **kwargs: {
            "id": "video-123",
            "status": "completed",
            "video_url": "https://files.heygen.ai/video/video-123.mp4",
        },
    )
    monkeypatch.setattr(
        "requests.post",
        lambda *args, **kwargs: _JsonResponse({"data": {"video_id": "video-123"}}),
    )

    def timeout_get(*args, **kwargs):
        raise requests.ReadTimeout("signed-url-and-provider-diagnostics")

    monkeypatch.setattr("requests.get", timeout_get)

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen download request failed for the completed job."
    assert result.data["submission_state"] == "accepted"
    assert result.data["job_state"] == "completed"
    assert result.data["video_id"] == "video-123"
    assert result.data["retry_safe"] is False
    assert result.cost_usd is None
    assert "signed-url" not in result.error


def test_generate_heygen_video_rejects_invalid_sources_before_api_call(monkeypatch):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")

    def fail_post(*args, **kwargs):
        raise AssertionError("invalid input must not reach HeyGen")

    monkeypatch.setattr("requests.post", fail_post)

    approval = {"paid_call_approved": True, "unmetered_cost_acknowledged": True}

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
            "unmetered_cost_acknowledged": True,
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
    assert tool.estimate_cost({}) is None
    assert "unmetered_cost_acknowledged" in tool.input_schema["required"]
    assert "expected_cost_usd" not in tool.input_schema["properties"]
    dry_run = tool.dry_run({})
    assert dry_run["estimated_cost_usd"] is None
    assert dry_run["cost_estimate_confidence"] == "unknown"


def test_generate_heygen_video_does_not_reflect_malformed_response_payload(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")

    def fake_post(*args, **kwargs):
        return _JsonResponse({"error": "sensitive-script-and-provider-diagnostics"})

    monkeypatch.setattr("requests.post", fake_post)

    result = generate_heygen_video(
        {
            "script": "sensitive-script-and-provider-diagnostics",
            "avatar_id": "avatar-123",
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen create response was invalid; submission status is unknown."
    assert result.data["submission_state"] == "unknown"
    assert result.data["retry_safe"] is False
    assert "sensitive-script" not in result.error


@pytest.mark.parametrize("payload", [[], {"data": []}])
def test_generate_heygen_video_treats_non_object_create_payload_as_unknown(
    monkeypatch, tmp_path, payload
):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    monkeypatch.setattr("requests.post", lambda *args, **kwargs: _JsonResponse(payload))

    result = generate_heygen_video(
        {
            "script": "sensitive-script",
            "avatar_id": "avatar-123",
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen create response was invalid; submission status is unknown."
    assert result.data["submission_state"] == "unknown"
    assert result.data["retry_safe"] is False


@pytest.mark.parametrize(
    ("response", "expected_error"),
    [
        (_JsonResponse([], status_code=200), "HeyGen status response was invalid; job state is unknown."),
        (
            _JsonResponse({}, status_code=302, headers={"Location": "https://attacker.example"}),
            "HeyGen status request returned a redirect; job state is unknown.",
        ),
    ],
)
def test_poll_heygen_rejects_invalid_or_redirected_status_responses(
    monkeypatch, response, expected_error
):
    def fake_get(url, *, headers, timeout, allow_redirects):
        assert allow_redirects is False
        return response

    monkeypatch.setattr("requests.get", fake_get)

    with pytest.raises(RuntimeError, match=f"^{expected_error}$"):
        poll_heygen("video-123", "test-key", timeout=1)


def test_heygen_tool_wrapper_does_not_reflect_unexpected_exception(monkeypatch):
    tool = HeyGenVideo()
    monkeypatch.setattr(tool, "get_status", lambda: ToolStatus.AVAILABLE)
    monkeypatch.setattr(
        heygen_module,
        "generate_heygen_video",
        lambda inputs: (_ for _ in ()).throw(
            RuntimeError("sensitive-script-and-provider-diagnostics")
        ),
    )

    result = tool.execute(
        {
            "script": "sensitive-script-and-provider-diagnostics",
            "avatar_id": "avatar-123",
            "output_path": "out.mp4",
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen video generation failed without a provider-safe result."
    assert result.cost_usd is None
    assert result.data["submission_state"] == "unknown"
    assert result.data["job_state"] == "unknown"
    assert result.data["billing_state"] == "unknown"
    assert result.data["retry_safe"] is False
    assert "sensitive-script" not in result.error


def test_heygen_tool_preserves_completed_job_for_malformed_video_url(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    monkeypatch.setattr(
        "requests.post",
        lambda *args, **kwargs: _JsonResponse({"data": {"video_id": "video-123"}}),
    )
    monkeypatch.setattr(
        _shared,
        "poll_heygen",
        lambda *args, **kwargs: {
            "id": "video-123",
            "status": "completed",
            "video_url": "https://[",
        },
    )
    tool = HeyGenVideo()
    monkeypatch.setattr(tool, "get_status", lambda: ToolStatus.AVAILABLE)

    result = tool.execute(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.cost_usd is None
    assert result.data["submission_state"] == "accepted"
    assert result.data["job_state"] == "completed"
    assert result.data["video_id"] == "video-123"
    assert result.data["billing_state"] == "unknown"
    assert result.data["retry_safe"] is False


def test_generate_heygen_video_requires_output_path_before_paid_call(monkeypatch):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    monkeypatch.setattr(
        "requests.post",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("missing output path must not reach HeyGen")
        ),
    )

    result = generate_heygen_video(
        {
            "script": "Hello",
            "avatar_id": "avatar-123",
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen requires an explicit output_path before submission."


@pytest.mark.parametrize(
    ("field", "value", "expected_error"),
    [
        ("script", "   ", "HeyGen script must contain non-whitespace text."),
        ("avatar_id", "avatar id", "HeyGen avatar_id is invalid."),
        ("audio_url", "http://example.com/audio.mp3", "HeyGen audio_url must be a valid HTTPS URL."),
        (
            "reference_image_url",
            "file:///etc/passwd",
            "HeyGen reference_image_url must be a valid HTTPS URL.",
        ),
        ("aspect_ratio", "3:2", "HeyGen aspect_ratio is invalid."),
        ("resolution", "8k", "HeyGen resolution is invalid."),
    ],
)
def test_generate_heygen_video_validates_fields_before_paid_call(
    monkeypatch, tmp_path, field, value, expected_error
):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    monkeypatch.setattr(
        "requests.post",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("invalid fields must not reach HeyGen")
        ),
    )
    request = {
        "script": "Hello",
        "avatar_id": "avatar-123",
        "output_path": str(tmp_path / "out.mp4"),
        "paid_call_approved": True,
        "unmetered_cost_acknowledged": True,
    }
    request[field] = value
    if field == "audio_url":
        request.pop("script")
    if field == "reference_image_url":
        request.pop("avatar_id")
        request["voice_id"] = "voice-123"

    result = generate_heygen_video(request)

    assert result.success is False
    assert result.error == expected_error


def test_generate_heygen_video_rejects_disguised_local_image_before_paid_call(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    image_path = tmp_path / "person.png"
    image_path.write_bytes(b"not-an-image")
    monkeypatch.setattr(
        "requests.post",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("invalid image must not reach HeyGen")
        ),
    )

    result = generate_heygen_video(
        {
            "script": "Hello",
            "reference_image_path": str(image_path),
            "voice_id": "voice-123",
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen reference_image_path must contain a supported image."


def test_generate_heygen_video_rejects_invalid_download_without_clobbering_output(monkeypatch, tmp_path):
    monkeypatch.setenv("HEYGEN_API_KEY", "test-key")
    output_path = tmp_path / "presenter.mp4"
    output_path.write_bytes(b"existing-video")

    def fake_post(*args, **kwargs):
        return _JsonResponse({"data": {"video_id": "video-123", "status": "pending"}})

    def fake_get(url, *, headers=None, timeout, allow_redirects, stream):
        assert url == "https://files.heygen.ai/video/video-123.mp4"
        assert allow_redirects is False
        assert stream is True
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
            "unmetered_cost_acknowledged": True,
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
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen output_path must target a regular file."


def test_generate_heygen_video_rejects_non_https_download_url(monkeypatch, tmp_path):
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
            "output_path": str(tmp_path / "out.mp4"),
            "paid_call_approved": True,
            "unmetered_cost_acknowledged": True,
        }
    )

    assert result.success is False
    assert result.error == "HeyGen completed without a valid HTTPS video_url."
    assert result.data["submission_state"] == "accepted"
    assert result.data["job_state"] == "completed"
    assert result.data["video_id"] == "video-123"
