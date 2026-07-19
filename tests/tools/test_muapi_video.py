"""Contract tests for OpenMontage's official MuAPI CLI provider."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

from tools.base_tool import ToolStatus
from tools.video.muapi_video import MuAPIVideo
from tools.video.video_selector import VideoSelector


def _readiness_response(command):
    if Path(command[0]).name == "ffprobe" and command[1:] == ["-version"]:
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
    if command[1:] == ["version", "--output-json"]:
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps({"name": "muapi-cli", "version": "0.2.7"}),
            stderr="",
        )
    if command[1:3] == ["account", "balance"]:
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps({"balance": 10.0, "currency": "USD"}),
            stderr="",
        )
    return None


def test_requires_explicit_paid_approval_before_starting_cli(monkeypatch, tmp_path):
    monkeypatch.setenv("MUAPI_API_KEY", "test-key")
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))
    called = False

    def fake_run(command, **kwargs):
        nonlocal called
        called = True
        return subprocess.CompletedProcess(command, 0, stdout="{}", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = MuAPIVideo().execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": "slow dolly shot through a warm studio",
            "output_path": str(tmp_path / "clip.mp4"),
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "paid_call_approved=true" in result.error
    assert called is False


def test_status_rejects_non_executable_cli(monkeypatch, tmp_path):
    monkeypatch.setenv("MUAPI_API_KEY", "test-key")
    cli = tmp_path / "muapi"
    cli.write_text("not executable\n")
    cli.chmod(0o600)
    monkeypatch.setenv("MUAPI_CLI", str(cli))

    assert MuAPIVideo().get_status() == ToolStatus.UNAVAILABLE


def test_status_rejects_uncommissioned_cli_version(monkeypatch, tmp_path):
    monkeypatch.setenv("MUAPI_API_KEY", "test-key")
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps(
                {
                    "name": "muapi-cli",
                    "version": "0.2.6",
                    "message": "Upgrade to 0.2.7",
                }
            ),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert MuAPIVideo().get_status() == ToolStatus.UNAVAILABLE


def test_status_rejects_unauthenticated_cli(monkeypatch, tmp_path):
    monkeypatch.setenv("MUAPI_API_KEY", "invalid-key")
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))

    def fake_run(command, **kwargs):
        if command[1:] == ["version", "--output-json"]:
            return _readiness_response(command)
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps({"error": "unauthorized"}),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert MuAPIVideo().get_status() == ToolStatus.UNAVAILABLE


def test_status_requires_ffprobe(monkeypatch, tmp_path):
    monkeypatch.setenv("MUAPI_API_KEY", "test-key")
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))
    monkeypatch.setattr(MuAPIVideo, "_ffprobe_path", staticmethod(lambda: ""), raising=False)
    monkeypatch.setattr(subprocess, "run", lambda command, **kwargs: _readiness_response(command))

    assert MuAPIVideo().get_status() == ToolStatus.UNAVAILABLE


def test_status_functionally_proves_ffprobe_before_authenticated_account_check(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("MUAPI_API_KEY", "test-key")
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    ffprobe = tmp_path / "ffprobe"
    ffprobe.write_text("#!/bin/sh\n")
    ffprobe.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))
    monkeypatch.setattr(
        MuAPIVideo, "_ffprobe_path", staticmethod(lambda: str(ffprobe)), raising=False
    )
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        if command[0] == str(ffprobe):
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="broken")
        if command[1:3] == ["account", "balance"]:
            raise AssertionError("authenticated readiness ran before functional ffprobe proof")
        return _readiness_response(command)

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert MuAPIVideo().get_status() == ToolStatus.UNAVAILABLE
    assert commands == [[str(ffprobe), "-version"]]


def test_muapi_schema_requires_complete_explicit_request():
    required = set(MuAPIVideo.input_schema["required"])

    assert {
        "model",
        "prompt",
        "provider_inputs",
        "duration",
        "aspect_ratio",
        "output_path",
        "paid_call_approved",
        "expected_cost_usd",
        "timeout_seconds",
    } <= required
    assert MuAPIVideo.input_schema["properties"]["duration"]["type"] == "integer"
    assert MuAPIVideo.input_schema["properties"]["aspect_ratio"]["enum"] == [
        "16:9",
        "9:16",
        "1:1",
    ]


def test_muapi_runtime_estimate_is_nonzero_and_bounded_by_explicit_timeout():
    tool = MuAPIVideo()

    assert tool.estimate_runtime({"timeout_seconds": 123}) == 123.0
    assert tool.estimate_runtime({}) == 600.0


def test_muapi_prerequisite_and_skill_metadata_is_complete():
    tool = MuAPIVideo()
    root = Path(__file__).resolve().parents[2]

    assert set(tool.dependencies) == {
        "env:MUAPI_API_KEY",
        "cmd:muapi",
        "cmd:ffprobe",
    }
    assert "0.2.7" in tool.install_instructions
    assert "ffprobe" in tool.install_instructions
    assert tool.agent_skills == ["muapi-video"]
    skill = root / ".agents/skills/muapi-video/SKILL.md"
    assert skill.is_file()
    body = skill.read_text(encoding="utf-8")
    assert "tools/video/muapi_video.py" in body
    assert "muapi-cli" in body
    assert "timeout_seconds" in body
    for field in ("provider_inputs", "duration", "aspect_ratio"):
        assert f'"{field}"' in body
    guide = (root / "AGENT_GUIDE.md").read_text(encoding="utf-8")
    providers = (root / "docs/PROVIDERS.md").read_text(encoding="utf-8")
    readme = (root / "README.md").read_text(encoding="utf-8")
    readme_zh = (root / "README_zh-CN.md").read_text(encoding="utf-8")
    assert re.search(r"For MuAPI video, require .*?`timeout_seconds`", guide, re.DOTALL)
    assert re.search(r"For MuAPI video, require .*?`provider_inputs`", guide, re.DOTALL)
    assert re.search(r"For MuAPI video, require .*?`duration`", guide, re.DOTALL)
    assert re.search(r"For MuAPI video, require .*?`aspect_ratio`", guide, re.DOTALL)
    assert re.search(r"\*\*MuAPI:\*\*.*?`timeout_seconds`", providers, re.DOTALL)
    assert re.search(r"\*\*MuAPI:\*\*.*?`provider_inputs`", providers, re.DOTALL)
    assert re.search(r"\*\*MuAPI:\*\*.*?`duration`", providers, re.DOTALL)
    assert re.search(r"\*\*MuAPI:\*\*.*?`aspect_ratio`", providers, re.DOTALL)
    assert "MUAPI_API_KEY" in readme
    assert "**MuAPI**" in readme
    assert "MUAPI_API_KEY" in readme_zh
    assert "**MuAPI**" in readme_zh


def test_selector_requires_complete_explicit_muapi_request(monkeypatch, tmp_path):
    tool = MuAPIVideo()
    monkeypatch.setattr(tool, "get_status", lambda: ToolStatus.AVAILABLE)
    selector = VideoSelector()

    assert selector._tool_selectable(tool, {"prompt": "generic video"}) is False
    assert selector._tool_selectable(
        tool,
        {
            "preferred_provider": "muapi",
            "model": "seedance-2-mini-text-to-video",
            "prompt": "explicit MuAPI video",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(tmp_path / "clip.mp4"),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        },
    ) is True


@pytest.mark.parametrize(
    "missing, expected_error",
    [
        ("provider_inputs", "provider_inputs"),
        ("duration", "duration"),
        ("aspect_ratio", "aspect_ratio"),
    ],
)
def test_missing_explicit_muapi_field_fails_before_authenticated_readiness(
    monkeypatch, tmp_path, missing, expected_error
):
    tool = MuAPIVideo()
    monkeypatch.setattr(
        tool,
        "get_status",
        lambda: (_ for _ in ()).throw(
            AssertionError("authenticated readiness must not run for an incomplete request")
        ),
    )
    request = {
        "model": "seedance-2-mini-text-to-video",
        "prompt": "explicit MuAPI video",
        "provider_inputs": {},
        "duration": 5,
        "aspect_ratio": "16:9",
        "output_path": str(tmp_path / "clip.mp4"),
        "paid_call_approved": True,
        "expected_cost_usd": 0.42,
        "timeout_seconds": 600,
    }
    request.pop(missing)

    result = tool.execute(request)

    assert result.success is False
    assert result.error is not None
    assert expected_error in result.error


@pytest.mark.parametrize(
    "overrides, expected_error",
    [
        ({"prompt": "   "}, "prompt"),
        ({"prompt": None}, "prompt"),
        ({"prompt": {"secret": "value"}}, "prompt"),
        ({"model": "-unsafe"}, "model"),
        ({"model": None}, "model"),
        ({"model": ["veo3"]}, "model"),
        ({"output_path": "clip.txt"}, "output_path"),
        ({"provider_inputs": []}, "provider_inputs"),
        ({"provider_inputs": {"bad": {1, 2}}}, "JSON serializable"),
        ({"timeout_seconds": True}, "timeout_seconds"),
        ({"timeout_seconds": 30.5}, "timeout_seconds"),
        ({"timeout_seconds": 601}, "timeout_seconds"),
    ],
)
def test_invalid_request_fails_before_authenticated_readiness(
    monkeypatch, tmp_path, overrides, expected_error
):
    tool = MuAPIVideo()

    def unexpected_status():
        raise AssertionError("authenticated readiness must not run for invalid input")

    monkeypatch.setattr(tool, "get_status", unexpected_status)
    request = {
        "model": "seedance-2-mini-text-to-video",
        "prompt": "valid prompt",
        "provider_inputs": {},
        "duration": 5,
        "aspect_ratio": "16:9",
        "output_path": str(tmp_path / "clip.mp4"),
        "paid_call_approved": True,
        "expected_cost_usd": 0.42,
        "timeout_seconds": 600,
    }
    request.update(overrides)

    result = tool.execute(request)

    assert result.success is False
    assert result.error is not None
    assert expected_error in result.error


def test_missing_timeout_fails_before_authenticated_readiness(monkeypatch, tmp_path):
    tool = MuAPIVideo()
    monkeypatch.setattr(
        tool,
        "get_status",
        lambda: (_ for _ in ()).throw(
            AssertionError("authenticated readiness must not run without an explicit timeout")
        ),
    )

    result = tool.execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": "studio shot",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(tmp_path / "clip.mp4"),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            # Deliberately omit timeout_seconds.
        }
    )

    assert result.success is False
    assert result.error == "timeout_seconds must be an explicit integer"


def test_uses_private_input_file_and_publishes_exact_output(monkeypatch, tmp_path):
    monkeypatch.setenv("MUAPI_API_KEY", "test-key")
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))
    captured: dict = {}
    prompt = "slow dolly shot through a warm studio"
    signed_url = "https://cdn.example/input.png?token=secret-value"
    output_path = tmp_path / "project" / "clip.mp4"

    def fake_run(command, **kwargs):
        readiness = _readiness_response(command)
        if readiness is not None:
            return readiness
        if Path(command[0]).name == "ffprobe":
            return subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps({"streams": [{"codec_type": "video"}]}),
                stderr="",
            )
        captured["command"] = command
        captured["kwargs"] = kwargs
        input_file = Path(command[command.index("--input-file") + 1])
        captured["input_file"] = input_file
        captured["input_mode"] = stat.S_IMODE(input_file.stat().st_mode)
        captured["inputs"] = json.loads(input_file.read_text())
        download_dir = Path(command[command.index("--download") + 1])
        captured["download_dir"] = download_dir
        artifact = download_dir / "clip.mp4"
        artifact.write_bytes(b"video")
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps(
                {
                    "request_id": None,
                    "id": "req-1",
                    "outputs": ["https://cdn.example/clip.mp4?signature=private"],
                    "cost_usd": "0.42",
                }
            ),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = MuAPIVideo().execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": prompt,
            "provider_inputs": {
                "image_url": signed_url,
            },
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(output_path),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is True
    assert result.artifacts == [str(output_path)]
    assert result.data["output"] == str(output_path)
    assert result.data["output_path"] == str(output_path)
    assert result.data["format"] == "mp4"
    assert output_path.read_bytes() == b"video"
    assert captured["kwargs"]["shell"] is False
    assert captured["command"][:3] == [
        str(cli),
        "run",
        "seedance-2-mini-text-to-video",
    ]
    assert "--input-file" in captured["command"]
    assert "--input" not in captured["command"]
    assert prompt not in captured["command"]
    assert signed_url not in captured["command"]
    assert captured["inputs"] == {
        "duration": 5,
        "aspect_ratio": "16:9",
        "image_url": signed_url,
        "prompt": prompt,
    }
    assert captured["input_mode"] == 0o600
    assert captured["input_file"].exists() is False
    assert captured["download_dir"].exists() is False
    assert captured["download_dir"] != output_path.parent
    assert "--output-json" in captured["command"]
    assert result.data["request_id"] == "req-1"
    assert "remote_outputs" not in result.data
    assert result.cost_usd == 0.42


def test_cli_errors_never_reflect_prompts_or_provider_inputs(monkeypatch, tmp_path):
    secret = "test-muapi-secret"
    prompt = "TOP_SECRET_PROMPT"
    private_input = "TOP_SECRET_INPUT"
    signed_url = f"https://cdn.example/{private_input}/input.png?token=signed-secret"
    monkeypatch.setenv("MUAPI_API_KEY", secret)
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))

    def fake_run(command, **kwargs):
        readiness = _readiness_response(command)
        if readiness is not None:
            return readiness
        return subprocess.CompletedProcess(
            command,
            1,
            stdout="",
            stderr=(
                f'prompt={prompt} input={private_input} key={secret} source={signed_url} '
                '"request_id":"TOP_SECRET_INPUT"'
            ),
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = MuAPIVideo().execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": prompt,
            "provider_inputs": {"image_url": signed_url, "private_value": private_input},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(tmp_path / "clip.mp4"),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is False
    assert result.error == "MuAPI CLI failed with exit code 1"
    assert result.data == {}
    assert secret not in result.error
    assert prompt not in result.error
    assert private_input not in result.error
    assert "signed-secret" not in result.error


def test_redactor_fails_closed_on_malformed_url():
    text = MuAPIVideo._redact("source=https://cdn.example:bad/file?token=secret")

    assert "token=secret" not in text
    assert "REDACTED" in text


def test_remote_output_count_handles_nullable_cli_field():
    assert MuAPIVideo._remote_output_count(None) == 0
    assert MuAPIVideo._remote_output_count([]) == 0
    assert MuAPIVideo._remote_output_count("https://cdn.example/clip.mp4?token=secret") == 1
    assert MuAPIVideo._remote_output_count(["one", "two"]) == 2


@pytest.mark.parametrize(
    "value",
    [None, 7, "", " request-1", "../secret", "request id", "x" * 129],
)
def test_request_id_validation_fails_closed(value):
    assert MuAPIVideo._validated_request_id(value) is None


@pytest.mark.parametrize("value", ["req-1", "abc_123", "550e8400-e29b-41d4-a716-446655440000"])
def test_request_id_validation_accepts_opaque_ids(value):
    assert MuAPIVideo._validated_request_id(value) == value


def test_request_id_validation_rejects_sensitive_values():
    assert MuAPIVideo._validated_request_id(
        "secret-key", {"secret-key", "private-input"}
    ) is None


def test_rejects_download_that_is_not_a_valid_video(monkeypatch, tmp_path):
    monkeypatch.setenv("MUAPI_API_KEY", "test-key")
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))
    output_path = tmp_path / "clip.mp4"

    def fake_run(command, **kwargs):
        readiness = _readiness_response(command)
        if readiness is not None:
            return readiness
        if Path(command[0]).name == "ffprobe":
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="invalid data")
        download_dir = Path(command[command.index("--download") + 1])
        (download_dir / "clip.mp4").write_bytes(b"<html>provider error</html>")
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps({"request_id": "req-bad", "outputs": []}),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = MuAPIVideo().execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": "studio shot",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(output_path),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "valid video" in result.error
    assert output_path.exists() is False


def test_timeout_does_not_scrape_request_id_or_retry(monkeypatch, tmp_path):
    monkeypatch.setenv("MUAPI_API_KEY", "test-key")
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))
    generation_calls = 0

    def fake_run(command, **kwargs):
        nonlocal generation_calls
        readiness = _readiness_response(command)
        if readiness is not None:
            return readiness
        generation_calls += 1
        raise subprocess.TimeoutExpired(
            command,
            kwargs["timeout"],
            output='{"request_id":"req-timeout","url":"https://cdn.example/x?token=secret"}',
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = MuAPIVideo().execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": "studio shot",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(tmp_path / "clip.mp4"),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 30,
        }
    )

    assert result.success is False
    assert result.data == {}
    assert generation_calls == 1
    assert not list(tmp_path.glob(".muapi-*"))


def test_secure_input_preflight_runs_before_authenticated_readiness(monkeypatch, tmp_path):
    tool = MuAPIVideo()

    def unexpected_status():
        raise AssertionError("authenticated readiness must follow secure local staging")

    def denied_mkstemp(*args, **kwargs):
        raise PermissionError("private destination detail")

    monkeypatch.setattr(tool, "get_status", unexpected_status)
    monkeypatch.setattr("tools.video.muapi_video.tempfile.mkstemp", denied_mkstemp)

    result = tool.execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": "studio shot",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(tmp_path / "clip.mp4"),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is False
    assert result.error == "MuAPI could not prepare secure input files"


def test_existing_directory_destination_fails_before_authenticated_readiness(monkeypatch, tmp_path):
    output_path = tmp_path / "clip.mp4"
    output_path.mkdir()
    tool = MuAPIVideo()

    def unexpected_status():
        raise AssertionError("authenticated readiness must not run for an invalid destination")

    monkeypatch.setattr(tool, "get_status", unexpected_status)

    result = tool.execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": "studio shot",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(output_path),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is False
    assert result.error == "output_path must not be an existing directory"


@pytest.mark.parametrize("kind", ["fifo", "symlink"])
def test_unsupported_destination_fails_before_authenticated_readiness(
    monkeypatch, tmp_path, kind
):
    output_path = tmp_path / "clip.mp4"
    if kind == "fifo":
        os.mkfifo(output_path)
    else:
        target = tmp_path / "target.mp4"
        target.write_bytes(b"existing")
        output_path.symlink_to(target)
    tool = MuAPIVideo()
    monkeypatch.setattr(
        tool,
        "get_status",
        lambda: (_ for _ in ()).throw(
            AssertionError("authenticated readiness must not run for an unsupported destination")
        ),
    )

    result = tool.execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": "studio shot",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(output_path),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is False
    assert result.error == "output_path must be absent or an existing regular file"


@pytest.mark.parametrize("invalid_cost", [True, "0.42", float("nan"), float("inf")])
def test_invalid_expected_cost_fails_before_authenticated_readiness(
    monkeypatch, tmp_path, invalid_cost
):
    tool = MuAPIVideo()

    def unexpected_status():
        raise AssertionError("authenticated readiness must not run for an invalid cost")

    monkeypatch.setattr(tool, "get_status", unexpected_status)

    result = tool.execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": "studio shot",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(tmp_path / "clip.mp4"),
            "paid_call_approved": True,
            "expected_cost_usd": invalid_cost,
        }
    )

    assert result.success is False
    assert result.error == "MuAPI generation requires a positive finite expected_cost_usd."


def test_spawn_error_returns_controlled_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("MUAPI_API_KEY", "test-key")
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))

    def fake_run(command, **kwargs):
        readiness = _readiness_response(command)
        if readiness is not None:
            return readiness
        raise OSError("exec format error")

    monkeypatch.setattr(subprocess, "run", fake_run)

    result = MuAPIVideo().execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": "studio shot",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(tmp_path / "clip.mp4"),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is False
    assert result.error is not None
    assert "could not start" in result.error
    assert not list(tmp_path.glob(".muapi-*"))


def test_unwritable_output_directory_fails_before_generation(monkeypatch, tmp_path):
    monkeypatch.setenv("MUAPI_API_KEY", "test-key")
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))
    output_path = tmp_path / "locked" / "clip.mp4"
    generation_calls = 0

    def fake_run(command, **kwargs):
        nonlocal generation_calls
        readiness = _readiness_response(command)
        if readiness is not None:
            return readiness
        generation_calls += 1
        raise AssertionError("generation must not start for an unwritable output directory")

    original_mkdir = Path.mkdir

    def fake_mkdir(path, *args, **kwargs):
        if path == output_path.parent:
            raise PermissionError("private destination detail")
        return original_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(Path, "mkdir", fake_mkdir)

    result = MuAPIVideo().execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": "studio shot",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(output_path),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is False
    assert result.error == "MuAPI could not prepare the output directory"
    assert generation_calls == 0


def test_publish_error_is_controlled_and_preserves_existing_output(monkeypatch, tmp_path):
    monkeypatch.setenv("MUAPI_API_KEY", "test-key")
    cli = tmp_path / "muapi"
    cli.write_text("#!/bin/sh\n")
    cli.chmod(0o700)
    monkeypatch.setenv("MUAPI_CLI", str(cli))
    output_path = tmp_path / "clip.mp4"
    output_path.write_bytes(b"existing-video")

    def fake_run(command, **kwargs):
        readiness = _readiness_response(command)
        if readiness is not None:
            return readiness
        if Path(command[0]).name == "ffprobe":
            return subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps({"streams": [{"codec_type": "video"}]}),
                stderr="",
            )
        download_dir = Path(command[command.index("--download") + 1])
        (download_dir / "clip.mp4").write_bytes(b"new-video")
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps({"request_id": "req-publish", "outputs": []}),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(os, "replace", lambda source, destination: (_ for _ in ()).throw(OSError()))

    result = MuAPIVideo().execute(
        {
            "model": "seedance-2-mini-text-to-video",
            "prompt": "studio shot",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(output_path),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is False
    assert result.error == "MuAPI could not publish the generated artifact"
    assert result.data == {"request_id": "req-publish"}
    assert output_path.read_bytes() == b"existing-video"
    assert not list(tmp_path.glob(".muapi-*"))
