"""Authenticated client for a separately hosted private ACE-Step 1.5 service."""

from __future__ import annotations

import json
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
from urllib.parse import urljoin, urlparse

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


class _PublicAceError(RuntimeError):
    """Static, deliberately user-visible ACE-Step failure."""


class AceStepMusic(BaseTool):
    name = "ace_step_music"
    version = "1.0.0"
    tier = ToolTier.GENERATE
    capability = "music_generation"
    provider = "ace_step"
    stability = ToolStability.BETA
    execution_mode = ExecutionMode.ASYNC
    determinism = Determinism.SEEDED
    runtime = ToolRuntime.API

    dependencies = ["env:ACESTEP_API_URL", "env:ACESTEP_API_KEY", "cmd:ffprobe"]
    install_instructions = (
        "Run the private ACE-Step API service and set ACESTEP_API_URL and "
        "ACESTEP_API_KEY."
    )
    agent_skills = ["acestep"]
    capabilities = [
        "generate_music",
        "generate_background_music",
        "generate_song",
        "generate_instrumental",
    ]
    supports = {
        "instrumental": True,
        "vocals": True,
        "custom_lyrics": True,
        "local_generation": False,
    }
    best_for = [
        "private authenticated ACE-Step service generation",
        "instrumental background scores without Suno",
    ]
    not_good_for = ["unreachable ACE-Step services", "sub-10-second audio"]
    input_schema = {
        "type": "object",
        "required": ["prompt", "duration_seconds", "output_path"],
        "properties": {
            "prompt": {"type": "string"},
            "lyrics": {"type": "string"},
            "duration_seconds": {"type": "number", "minimum": 10, "maximum": 600},
            "output_path": {"type": "string"},
            "force_instrumental": {"type": "boolean", "default": True},
            "thinking": {"type": "boolean", "default": False},
            "seed": {"type": "integer"},
        },
    }
    resource_profile = ResourceProfile(
        cpu_cores=1,
        ram_mb=512,
        vram_mb=0,
        disk_mb=200,
        network_required=True,
    )
    retry_policy = RetryPolicy(
        max_retries=0,
        backoff_seconds=0.0,
        retryable_errors=[],
    )
    idempotency_key_fields = ["prompt", "lyrics", "duration_seconds", "seed"]
    side_effects = ["writes audio file to output_path", "calls the private ACE-Step service"]
    user_visible_verification = ["Listen for mood, duration, artifacts, and unwanted vocals"]

    _POLL_INTERVAL = 2.0
    _MAX_WAIT = 900.0
    _MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024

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

    @classmethod
    def validate_inputs(cls, inputs: dict[str, Any]) -> str | None:
        prompt = inputs.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return "prompt must not be empty"
        raw_duration = inputs.get("duration_seconds")
        if isinstance(raw_duration, bool) or not isinstance(raw_duration, (int, float)):
            return "duration_seconds must be a number between 10 and 600"
        duration = float(raw_duration)
        if not 10 <= duration <= 600:
            return "duration_seconds must be between 10 and 600"
        raw_output_path = inputs.get("output_path")
        if not isinstance(raw_output_path, str):
            return "output_path must end in .mp3"
        output_path = Path(raw_output_path)
        if not output_path.name or output_path.suffix.lower() != ".mp3":
            return "output_path must end in .mp3"
        if "lyrics" in inputs and not isinstance(inputs["lyrics"], str):
            return "lyrics must be a string"
        if "thinking" in inputs and not isinstance(inputs["thinking"], bool):
            return "thinking must be a boolean"
        if "force_instrumental" in inputs and not isinstance(inputs["force_instrumental"], bool):
            return "force_instrumental must be a boolean"
        if "seed" in inputs and (
            isinstance(inputs["seed"], bool) or not isinstance(inputs["seed"], int)
        ):
            return "seed must be an integer"
        return None

    @classmethod
    def _is_valid_mp3(cls, path: Path) -> bool:
        ffprobe = cls._ffprobe_path()
        try:
            if not ffprobe or not path.is_file() or path.stat().st_size == 0:
                return False
            completed = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_type,codec_name",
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
            isinstance(stream, dict)
            and stream.get("codec_type") == "audio"
            and stream.get("codec_name") == "mp3"
            for stream in streams
        )

    @staticmethod
    def _raise_for_status_without_redirect(response: Any, operation: str) -> None:
        status_code = int(getattr(response, "status_code", 0) or 0)
        if 300 <= status_code < 400:
            raise _PublicAceError(f"ACE-Step {operation} redirect rejected")
        response.raise_for_status()

    @staticmethod
    def _close_response(response: Any) -> None:
        close = getattr(response, "close", None)
        if callable(close):
            with suppress(Exception):
                close()

    @staticmethod
    def _destination_error(output_path: Path) -> str | None:
        try:
            mode = output_path.lstat().st_mode
        except FileNotFoundError:
            return None
        except NotADirectoryError:
            return "output directory is not writable"
        except OSError:
            return "output_path could not be inspected"
        if stat.S_ISREG(mode):
            return None
        if stat.S_ISDIR(mode):
            return "output_path must not be an existing directory"
        return "output_path must be absent or an existing regular file"

    @staticmethod
    def _validated_task_id(value: object, sensitive_values: set[str]) -> str | None:
        if not isinstance(value, str):
            return None
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", value) is None:
            return None
        if value in sensitive_values:
            return None
        return value

    def get_status(self) -> ToolStatus:
        base_url = os.environ.get("ACESTEP_API_URL", "").rstrip("/")
        if not (
            base_url
            and os.environ.get("ACESTEP_API_KEY")
            and self._ffprobe_is_usable()
        ):
            return ToolStatus.UNAVAILABLE
        response = None
        try:
            import requests

            response = requests.get(f"{base_url}/health", timeout=2, allow_redirects=False)
            self._raise_for_status_without_redirect(response, "health")
            payload = response.json()
            data = payload.get("data", {}) if isinstance(payload, dict) else {}
            if (
                payload.get("code") == 200
                and data.get("status") == "ok"
                and data.get("models_initialized") is True
                and data.get("loaded_model")
            ):
                return ToolStatus.AVAILABLE
        except Exception:
            pass
        finally:
            self._close_response(response)
        return ToolStatus.UNAVAILABLE

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        raw_duration = inputs.get("duration_seconds")
        if isinstance(raw_duration, bool) or not isinstance(raw_duration, (int, float)):
            return self._MAX_WAIT
        duration = float(raw_duration)
        return min(self._MAX_WAIT, max(60.0, duration * 6.0))

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        validation_error = self.validate_inputs(inputs)
        if validation_error:
            return ToolResult(success=False, error=validation_error)
        output_path = Path(str(inputs["output_path"]))
        destination_error = self._destination_error(output_path)
        if destination_error:
            return ToolResult(success=False, error=destination_error)
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, probe_name = tempfile.mkstemp(
                prefix=f".{output_path.name}.", suffix=".preflight", dir=output_path.parent
            )
            os.close(descriptor)
            Path(probe_name).unlink(missing_ok=True)
        except OSError:
            return ToolResult(success=False, error="ACE-Step could not prepare the output directory")
        if self.get_status() != ToolStatus.AVAILABLE:
            return ToolResult(success=False, error="ACE-Step is unavailable. " + self.install_instructions)

        started = time.monotonic()
        try:
            result = self._generate(inputs)
        except _PublicAceError as exc:
            return ToolResult(success=False, error=f"ACE-Step generation failed: {exc}")
        except Exception:
            return ToolResult(success=False, error="ACE-Step generation failed")
        result.duration_seconds = round(time.monotonic() - started, 2)
        return result

    def _generate(self, inputs: dict[str, Any]) -> ToolResult:
        import requests

        base_url = os.environ["ACESTEP_API_URL"].rstrip("/")
        api_key = os.environ["ACESTEP_API_KEY"]
        duration = float(inputs["duration_seconds"])
        if not 10 <= duration <= 600:
            raise ValueError("duration_seconds must be between 10 and 600")

        instrumental = bool(inputs.get("force_instrumental", True))
        payload: dict[str, Any] = {
            "prompt": inputs["prompt"],
            "lyrics": "[Instrumental]" if instrumental else inputs.get("lyrics", ""),
            "audio_duration": duration,
            "audio_format": "mp3",
            "thinking": bool(inputs.get("thinking", False)),
            "batch_size": 1,
        }
        if "seed" in inputs:
            payload.update({"use_random_seed": False, "seed": int(inputs["seed"])})

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        response = requests.post(
            f"{base_url}/release_task",
            headers=headers,
            json=payload,
            timeout=30,
            allow_redirects=False,
        )
        try:
            self._raise_for_status_without_redirect(response, "release_task")
            body = response.json()
        finally:
            self._close_response(response)
        raw_task_id = (body.get("data") or {}).get("task_id")
        sensitive_values = {
            value
            for value in (
                api_key,
                str(inputs.get("prompt", "")),
                str(inputs.get("lyrics", "")),
            )
            if value
        }
        task_id = self._validated_task_id(raw_task_id, sensitive_values)
        if body.get("code") != 200 or task_id is None:
            raise _PublicAceError("release_task returned no task_id")

        deadline = time.monotonic() + self._MAX_WAIT
        task: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            response = requests.post(
                f"{base_url}/query_result",
                headers=headers,
                json={"task_id_list": [task_id]},
                timeout=30,
                allow_redirects=False,
            )
            try:
                self._raise_for_status_without_redirect(response, "query_result")
                query = response.json()
            finally:
                self._close_response(response)
            if not isinstance(query, dict) or query.get("code") != 200:
                raise _PublicAceError("query_result failed")
            tasks = query.get("data") or []
            task = tasks[0] if tasks else None
            status = task.get("status") if task else None
            if status == 1:
                break
            if status == 2:
                raise _PublicAceError("task failed")
            time.sleep(self._POLL_INTERVAL)
        else:
            raise _PublicAceError(f"ACE-Step task exceeded {self._MAX_WAIT:.0f}s")

        raw_result = task.get("result") if task else None
        tracks = json.loads(raw_result) if isinstance(raw_result, str) else raw_result
        if not isinstance(tracks, list) or not tracks:
            raise _PublicAceError("query_result returned no tracks")
        track = tracks[0]
        audio_path = track.get("file")
        if not audio_path:
            raise _PublicAceError("ACE-Step track did not include an audio file URL")

        base_origin = urlparse(base_url)
        download_url = urljoin(f"{base_url}/", str(audio_path).lstrip("/"))
        download_origin = urlparse(download_url)
        if (
            base_origin.scheme not in {"http", "https"}
            or not base_origin.netloc
            or (download_origin.scheme, download_origin.netloc)
            != (base_origin.scheme, base_origin.netloc)
        ):
            raise _PublicAceError("audio URL is outside configured ACE-Step origin")

        output_path = Path(inputs["output_path"])
        download = requests.get(
            download_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=120,
            stream=True,
            allow_redirects=False,
        )
        try:
            self._raise_for_status_without_redirect(download, "audio download")
            content_type = str(download.headers.get("Content-Type", "")).split(";", 1)[0].lower()
            if content_type not in {"audio/mpeg", "audio/mp3", "application/octet-stream"}:
                raise _PublicAceError("download did not return supported audio content")

            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{output_path.name}.", suffix=".part", dir=output_path.parent
            )
            temporary_path = Path(temporary_name)
            total = 0
            try:
                owned_descriptor = descriptor
                descriptor = -1
                with os.fdopen(owned_descriptor, "wb") as stream:
                    for chunk in download.iter_content(chunk_size=64 * 1024):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > self._MAX_DOWNLOAD_BYTES:
                            raise _PublicAceError("audio content exceeded the 100 MiB limit")
                        stream.write(chunk)
                if total == 0 or not self._is_valid_mp3(temporary_path):
                    raise _PublicAceError("download did not contain valid MP3 audio content")
                os.replace(temporary_path, output_path)
            finally:
                if descriptor >= 0:
                    with suppress(OSError):
                        os.close(descriptor)
                with suppress(OSError):
                    temporary_path.unlink(missing_ok=True)
        finally:
            close = getattr(download, "close", None)
            if callable(close):
                with suppress(Exception):
                    close()

        seed_value = track.get("seed_value")
        return ToolResult(
            success=True,
            data={
                "provider": "ace_step",
                "prompt": inputs["prompt"],
                "duration_seconds": duration,
                "instrumental": instrumental,
                "output": str(output_path),
                "format": "mp3",
                "task_id": task_id,
            },
            artifacts=[str(output_path)],
            cost_usd=0.0,
            seed=int(seed_value) if str(seed_value).isdigit() else None,
            model="ace-step/1.5",
        )
