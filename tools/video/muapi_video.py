"""MuAPI video generation through the official schema-driven CLI."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from tools.base_tool import (
    BaseTool,
    Determinism,
    ExecutionMode,
    ResourceProfile,
    RetryPolicy,
    ToolResult,
    ToolRuntime,
    ToolStability,
    ToolStatus,
    ToolTier,
)


class MuAPIVideo(BaseTool):
    name = "muapi_video"
    version = "1.0.0"
    tier = ToolTier.GENERATE
    capability = "video_generation"
    provider = "muapi"
    stability = ToolStability.BETA
    execution_mode = ExecutionMode.ASYNC
    determinism = Determinism.STOCHASTIC
    runtime = ToolRuntime.API
    defer_readiness_to_execute = True

    dependencies = ["env:MUAPI_API_KEY", "cmd:muapi", "cmd:ffprobe"]
    install_instructions = (
        "Install the official muapi-cli 0.2.7 and ffprobe, ensure both are executable, "
        "optionally set MUAPI_CLI to the CLI's absolute path, and provide "
        "MUAPI_API_KEY through the secrets manager."
    )
    agent_skills = ["muapi-video"]
    capabilities = [
        "text_to_video",
        "schema_driven_muapi_endpoint",
        "download_generated_video",
    ]
    supports = {
        "explicit_model": True,
        "provider_specific_inputs": True,
        "automatic_polling": True,
        "local_download": True,
        "explicit_paid_approval": True,
    }
    best_for = [
        "MuAPI video models selected explicitly by endpoint",
        "pipeline stages that require a downloaded video artifact",
    ]
    not_good_for = [
        "music generation (use ACE-Step)",
        "unapproved paid calls without an explicit model",
    ]
    input_schema = {
        "type": "object",
        "required": [
            "model",
            "prompt",
            "provider_inputs",
            "duration",
            "aspect_ratio",
            "output_path",
            "paid_call_approved",
            "expected_cost_usd",
            "timeout_seconds",
        ],
        "properties": {
            "model": {"type": "string", "minLength": 1},
            "prompt": {"type": "string", "minLength": 1},
            "provider_inputs": {"type": "object"},
            "duration": {"type": "integer", "minimum": 1, "maximum": 600},
            "aspect_ratio": {"type": "string", "enum": ["16:9", "9:16", "1:1"]},
            "output_path": {"type": "string", "minLength": 1},
            "paid_call_approved": {"type": "boolean"},
            "expected_cost_usd": {"type": "number", "exclusiveMinimum": 0},
            "timeout_seconds": {"type": "integer", "minimum": 30, "maximum": 600},
        },
    }
    output_schema = {
        "type": "object",
        "required": ["provider", "model", "output", "output_path", "format"],
        "properties": {
            "provider": {"const": "muapi"},
            "model": {"type": "string"},
            "request_id": {"type": ["string", "null"]},
            "output": {"type": "string"},
            "output_path": {"type": "string"},
            "format": {"type": "string"},
            "remote_output_count": {"type": "integer", "minimum": 0},
            "cost_reported": {"type": "boolean"},
            "expected_cost_usd": {"type": "number", "minimum": 0},
        },
    }
    resource_profile = ResourceProfile(
        cpu_cores=1,
        ram_mb=512,
        vram_mb=0,
        disk_mb=4096,
        network_required=True,
    )
    retry_policy = RetryPolicy(
        max_retries=0,
        backoff_seconds=0.0,
        retryable_errors=[],
    )
    idempotency_key_fields = ["model", "prompt", "provider_inputs"]
    side_effects = [
        "spends MuAPI credits",
        "uploads provider inputs referenced by the selected endpoint",
        "writes generated media to output_path",
    ]
    user_visible_verification = ["Review the clip for continuity, artifacts, and prompt adherence"]

    _MEDIA_SUFFIXES = {".mp4", ".mov", ".webm", ".mkv", ".gif"}
    _CLI_VERSION = "0.2.7"

    @staticmethod
    def _cli_path() -> str:
        return os.environ.get("MUAPI_CLI", shutil.which("muapi") or "")

    @staticmethod
    def _ffprobe_path() -> str:
        return shutil.which("ffprobe") or ""

    @classmethod
    def _ffprobe_is_usable(cls) -> bool:
        ffprobe = cls._ffprobe_path()
        if not ffprobe or not Path(ffprobe).is_file() or not os.access(ffprobe, os.X_OK):
            return False
        try:
            completed = subprocess.run(
                [ffprobe, "-version"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return completed.returncode == 0

    @staticmethod
    def _redact(text: str) -> str:
        redacted = text
        secret = os.environ.get("MUAPI_API_KEY", "")
        if secret:
            redacted = redacted.replace(secret, "REDACTED")
        redacted = re.sub(r"(?i)(Bearer\s+)[^\s;,]+", r"\1REDACTED", redacted)

        def redact_url(match: re.Match[str]) -> str:
            raw_url = match.group(0)
            parsed = urlsplit(raw_url)
            hostname = parsed.hostname or ""
            try:
                port = parsed.port
            except ValueError:
                return "REDACTED_URL"
            if ":" in hostname and not hostname.startswith("["):
                hostname = f"[{hostname}]"
            netloc = hostname
            if port is not None:
                netloc = f"{netloc}:{port}"
            query = "REDACTED" if parsed.query else ""
            return urlunsplit((parsed.scheme, netloc, parsed.path, query, ""))

        return re.sub(r"https?://[^\s<>\"']+", redact_url, redacted)

    @staticmethod
    def _is_valid_video(path: Path) -> bool:
        ffprobe = MuAPIVideo._ffprobe_path()
        if not ffprobe or not path.is_file() or path.stat().st_size == 0:
            return False
        try:
            completed = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_type",
                    "-of",
                    "json",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
                shell=False,
            )
            payload = json.loads(completed.stdout) if completed.returncode == 0 else {}
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            return False
        streams = payload.get("streams", []) if isinstance(payload, dict) else []
        return any(
            isinstance(stream, dict) and stream.get("codec_type") == "video"
            for stream in streams
        )

    @staticmethod
    def _remote_output_count(value: object) -> int:
        if isinstance(value, (list, tuple)):
            return len(value)
        if isinstance(value, str) and value:
            return 1
        return 0

    @staticmethod
    def _validated_request_id(
        value: object, sensitive_values: set[str] | None = None
    ) -> str | None:
        if not isinstance(value, str):
            return None
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", value) is None:
            return None
        if sensitive_values and value in sensitive_values:
            return None
        return value

    @staticmethod
    def _sensitive_strings(value: object) -> set[str]:
        found: set[str] = set()
        pending = [value]
        while pending:
            item = pending.pop()
            if isinstance(item, str):
                if item:
                    found.add(item)
            elif isinstance(item, dict):
                pending.extend(item.values())
            elif isinstance(item, (list, tuple, set)):
                pending.extend(item)
        return found

    @staticmethod
    def _destination_error(output_path: Path) -> str | None:
        try:
            mode = output_path.lstat().st_mode
        except FileNotFoundError:
            return None
        except OSError:
            return "output_path could not be inspected"
        if stat.S_ISREG(mode):
            return None
        if stat.S_ISDIR(mode):
            return "output_path must not be an existing directory"
        return "output_path must be absent or an existing regular file"

    @staticmethod
    def _timeout_seconds(inputs: dict[str, Any]) -> int | None:
        raw_timeout = inputs.get("timeout_seconds")
        if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, int):
            return None
        return raw_timeout if 30 <= raw_timeout <= 600 else None

    def get_status(self) -> ToolStatus:
        cli = self._cli_path()
        if not (
            os.environ.get("MUAPI_API_KEY")
            and cli
            and Path(cli).is_file()
            and os.access(cli, os.X_OK)
        ):
            return ToolStatus.UNAVAILABLE
        if not self._ffprobe_is_usable():
            return ToolStatus.UNAVAILABLE
        try:
            completed = subprocess.run(
                [cli, "version", "--output-json"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ToolStatus.UNAVAILABLE
        try:
            version_payload = json.loads(completed.stdout) if completed.returncode == 0 else None
        except json.JSONDecodeError:
            return ToolStatus.UNAVAILABLE
        if not (
            isinstance(version_payload, dict)
            and version_payload.get("name") == "muapi-cli"
            and version_payload.get("version") == self._CLI_VERSION
        ):
            return ToolStatus.UNAVAILABLE
        try:
            auth_check = subprocess.run(
                [cli, "account", "balance", "--output-json"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                shell=False,
            )
            auth_payload = json.loads(auth_check.stdout) if auth_check.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            return ToolStatus.UNAVAILABLE
        balance = auth_payload.get("balance") if isinstance(auth_payload, dict) else None
        currency = auth_payload.get("currency") if isinstance(auth_payload, dict) else None
        if (
            isinstance(balance, (int, float))
            and not isinstance(balance, bool)
            and balance >= 0
            and isinstance(currency, str)
            and bool(currency.strip())
        ):
            return ToolStatus.AVAILABLE
        return ToolStatus.UNAVAILABLE

    def estimate_cost(self, inputs: dict[str, Any]) -> float:
        expected = self._expected_cost(inputs)
        return expected if expected is not None else 0.0

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        timeout = self._timeout_seconds(inputs)
        return float(timeout if timeout is not None else 600)

    @staticmethod
    def _expected_cost(inputs: dict[str, Any]) -> float | None:
        raw = inputs.get("expected_cost_usd")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None
        expected = float(raw)
        return expected if math.isfinite(expected) and expected > 0 else None

    def is_selectable(self, inputs: dict[str, object]) -> bool:
        model = inputs.get("model")
        prompt = inputs.get("prompt")
        raw_output_path = inputs.get("output_path")
        provider_inputs = inputs.get("provider_inputs")
        duration = inputs.get("duration")
        aspect_ratio = inputs.get("aspect_ratio")
        if not (
            inputs.get("preferred_provider") == self.provider
            and isinstance(model, str)
            and bool(model.strip())
            and not model.strip().startswith("-")
            and isinstance(prompt, str)
            and bool(prompt.strip())
            and isinstance(raw_output_path, str)
            and bool(raw_output_path.strip())
            and inputs.get("paid_call_approved") is True
            and self._expected_cost(dict(inputs)) is not None
            and self._timeout_seconds(dict(inputs)) is not None
            and isinstance(provider_inputs, dict)
            and isinstance(duration, int)
            and not isinstance(duration, bool)
            and 1 <= duration <= 600
            and aspect_ratio in {"16:9", "9:16", "1:1"}
        ):
            return False
        output_path = Path(raw_output_path)
        if (
            not output_path.name
            or output_path.suffix.lower() not in self._MEDIA_SUFFIXES
            or self._destination_error(output_path) is not None
        ):
            return False
        try:
            json.dumps(provider_inputs, ensure_ascii=False)
        except (TypeError, ValueError):
            return False
        return True

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        if inputs.get("paid_call_approved") is not True:
            return ToolResult(
                success=False,
                error="MuAPI generation requires paid_call_approved=true.",
            )
        expected_cost = self._expected_cost(inputs)
        if expected_cost is None:
            return ToolResult(
                success=False,
                error="MuAPI generation requires a positive finite expected_cost_usd.",
            )
        raw_model = inputs.get("model")
        if not isinstance(raw_model, str):
            return ToolResult(success=False, error="model must be an explicit MuAPI endpoint slug")
        model = raw_model.strip()
        raw_prompt = inputs.get("prompt")
        if not isinstance(raw_prompt, str):
            return ToolResult(success=False, error="prompt must be a non-empty string")
        prompt = raw_prompt.strip()
        if not model or model.startswith("-"):
            return ToolResult(success=False, error="model must be an explicit MuAPI endpoint slug")
        if not prompt:
            return ToolResult(success=False, error="prompt must be a non-empty string")

        output_path = Path(str(inputs.get("output_path", "")))
        if not output_path.name or output_path.suffix.lower() not in self._MEDIA_SUFFIXES:
            return ToolResult(success=False, error="output_path must name a supported video file")
        destination_error = self._destination_error(output_path)
        if destination_error:
            return ToolResult(success=False, error=destination_error)
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return ToolResult(success=False, error="MuAPI could not prepare the output directory")

        if "provider_inputs" not in inputs:
            return ToolResult(success=False, error="provider_inputs must be an explicit object")
        provider_inputs = inputs.get("provider_inputs")
        if not isinstance(provider_inputs, dict):
            return ToolResult(success=False, error="provider_inputs must be an object")
        duration = inputs.get("duration")
        if isinstance(duration, bool) or not isinstance(duration, int):
            return ToolResult(success=False, error="duration must be an explicit integer")
        if not 1 <= duration <= 600:
            return ToolResult(success=False, error="duration must be between 1 and 600")
        aspect_ratio = inputs.get("aspect_ratio")
        if aspect_ratio not in {"16:9", "9:16", "1:1"}:
            return ToolResult(
                success=False,
                error="aspect_ratio must be one of 16:9, 9:16, or 1:1",
            )
        provider_payload = dict(provider_inputs)
        provider_payload["prompt"] = prompt
        provider_payload["duration"] = duration
        provider_payload["aspect_ratio"] = aspect_ratio
        try:
            serialized_inputs = json.dumps(provider_payload, ensure_ascii=False)
        except (TypeError, ValueError):
            return ToolResult(success=False, error="provider_inputs must be JSON serializable")

        timeout = self._timeout_seconds(inputs)
        if timeout is None:
            if "timeout_seconds" not in inputs:
                return ToolResult(success=False, error="timeout_seconds must be an explicit integer")
            if isinstance(inputs.get("timeout_seconds"), bool) or not isinstance(
                inputs.get("timeout_seconds"), int
            ):
                return ToolResult(success=False, error="timeout_seconds must be an integer")
            return ToolResult(success=False, error="timeout_seconds must be between 30 and 600")

        try:
            descriptor, input_name = tempfile.mkstemp(
                prefix=".muapi-input-", suffix=".json", dir=output_path.parent
            )
        except OSError:
            return ToolResult(success=False, error="MuAPI could not prepare secure input files")
        input_path = Path(input_name)
        payload: dict[str, Any] = {}
        request_id: str | None = None
        try:
            os.fchmod(descriptor, 0o600)
            owned_descriptor = descriptor
            descriptor = -1
            with os.fdopen(owned_descriptor, "w", encoding="utf-8") as stream:
                stream.write(serialized_inputs)

            if self.get_status() != ToolStatus.AVAILABLE:
                return ToolResult(success=False, error="MuAPI is unavailable. " + self.install_instructions)

            started = time.monotonic()

            with tempfile.TemporaryDirectory(
                prefix=".muapi-download-", dir=output_path.parent
            ) as download_name:
                download_dir = Path(download_name)
                command = [
                    self._cli_path(),
                    "run",
                    model,
                    "--input-file",
                    str(input_path),
                    "--wait",
                    "--download",
                    str(download_dir),
                    "--output-json",
                ]
                try:
                    completed = subprocess.run(
                        command,
                        capture_output=True,
                        text=True,
                        timeout=timeout,
                        check=False,
                        shell=False,
                    )
                except subprocess.TimeoutExpired:
                    return ToolResult(
                        success=False,
                        error=f"MuAPI exceeded the {timeout}s timeout",
                    )
                except OSError:
                    return ToolResult(
                        success=False,
                        error="MuAPI CLI could not start",
                    )

                if completed.returncode != 0:
                    return ToolResult(
                        success=False,
                        error=f"MuAPI CLI failed with exit code {completed.returncode}",
                    )

                try:
                    payload = json.loads(completed.stdout)
                except json.JSONDecodeError as exc:
                    return ToolResult(success=False, error=f"MuAPI did not return valid JSON: {exc}")
                if not isinstance(payload, dict):
                    return ToolResult(success=False, error="MuAPI JSON output must be an object")
                request_id_value = payload.get("request_id") or payload.get("id")
                sensitive_values = self._sensitive_strings(provider_payload)
                sensitive_values.update({model, serialized_inputs})
                api_key = os.environ.get("MUAPI_API_KEY")
                if api_key:
                    sensitive_values.add(api_key)
                request_id = self._validated_request_id(request_id_value, sensitive_values)

                candidates = sorted(
                    path
                    for path in download_dir.rglob("*")
                    if path.is_file()
                    and not path.is_symlink()
                    and path.suffix.lower() in self._MEDIA_SUFFIXES
                )
                if len(candidates) != 1:
                    return ToolResult(
                        success=False,
                        data={"request_id": request_id},
                        error=f"MuAPI downloaded {len(candidates)} video artifacts; expected exactly one",
                    )
                if not self._is_valid_video(candidates[0]):
                    return ToolResult(
                        success=False,
                        data={"request_id": request_id},
                        error="MuAPI download was not a valid video artifact",
                    )
                try:
                    os.replace(candidates[0], output_path)
                except OSError:
                    data = {"request_id": request_id} if request_id else {}
                    return ToolResult(
                        success=False,
                        data=data,
                        error="MuAPI could not publish the generated artifact",
                    )
        except OSError:
            data = {"request_id": request_id} if request_id else {}
            return ToolResult(
                success=False,
                data=data,
                error="MuAPI local artifact handling failed",
            )
        finally:
            if descriptor >= 0:
                with suppress(OSError):
                    os.close(descriptor)
            with suppress(OSError):
                input_path.unlink(missing_ok=True)

        raw_cost = payload.get("cost_usd", payload.get("cost"))
        # `expected_cost` is an approval ceiling, not evidence of a provider
        # charge. Never report the ceiling as actual spend when MuAPI omits or
        # malforms cost metadata; downstream ledgers can reconcile against the
        # account balance while preserving `cost_reported=False`.
        cost_reported = False
        actual_cost = 0.0
        if raw_cost is not None:
            try:
                actual_cost = float(raw_cost)
                cost_reported = True
            except (TypeError, ValueError):
                pass
        return ToolResult(
            success=True,
            data={
                "provider": "muapi",
                "model": model,
                "cost_reported": cost_reported,
                "expected_cost_ceiling_usd": expected_cost,
                "request_id": request_id,
                "output": str(output_path),
                "output_path": str(output_path),
                "format": output_path.suffix.lower().lstrip("."),
                "remote_output_count": self._remote_output_count(payload.get("outputs")),
            },
            artifacts=[str(output_path)],
            cost_usd=actual_cost,
            duration_seconds=round(time.monotonic() - started, 2),
            model=model,
        )
