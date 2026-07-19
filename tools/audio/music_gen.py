"""ACE-first music selector with explicit, approval-gated ElevenLabs routing."""

from __future__ import annotations

import os
import stat
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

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


class MusicGen(BaseTool):
    name = "music_gen"
    version = "0.1.0"
    tier = ToolTier.GENERATE
    capability = "music_generation"
    provider = "selector"
    stability = ToolStability.EXPERIMENTAL
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.STOCHASTIC
    runtime = ToolRuntime.API

    dependencies = []  # selected provider readiness is checked dynamically
    install_instructions = (
        "Default ACE-Step: run the private service, set ACESTEP_API_URL and "
        "ACESTEP_API_KEY, and install ffprobe. Explicit paid ElevenLabs: set "
        "ELEVENLABS_API_KEY and install ffprobe."
    )

    agent_skills = ["music", "acestep", "elevenlabs"]

    capabilities = [
        "generate_background_music",
        "generate_song",
        "generate_instrumental",
    ]

    input_schema = {
        "type": "object",
        "required": ["prompt", "duration_seconds", "output_path"],
        "properties": {
            "prompt": {
                "type": "string",
                "description": "Music description (mood, genre, instruments, tempo)",
            },
            "duration_seconds": {
                "type": "number",
                "description": (
                    "Required target duration from the approved script/proposal: "
                    "3-600s for explicit ElevenLabs, 10-600s for ACE-Step."
                ),
            },
            "output_path": {"type": "string"},
            "provider": {
                "type": "string",
                "enum": ["ace_step", "elevenlabs"],
                "default": "ace_step",
                "description": "Explicit provider selection; paid fallback is never automatic.",
            },
            "paid_call_approved": {
                "type": "boolean",
                "default": False,
                "description": "Required true before invoking paid ElevenLabs generation.",
            },
            "force_instrumental": {
                "type": "boolean",
                "default": True,
                "description": (
                    "Whether to generate instrumental-only music (no vocals). "
                    "Defaults to True — the music-gen-usage mandate is to always "
                    "set force_instrumental=true for video background music, since "
                    "vocals collide with narration/dialogue. Set False only for "
                    "explicitly vocal-led pieces."
                ),
            },
            "lyrics": {
                "type": "string",
                "description": "ACE-Step lyrics; used only when instrumental mode is disabled.",
            },
            "thinking": {
                "type": "boolean",
                "default": False,
                "description": "ACE-Step thinking mode.",
            },
            "seed": {
                "type": "integer",
                "description": "ACE-Step deterministic seed.",
            },
        },
        "allOf": [
            {
                "if": {
                    "properties": {"provider": {"const": "elevenlabs"}},
                    "required": ["provider"],
                },
                "then": {
                    "properties": {
                        "duration_seconds": {"minimum": 3, "maximum": 600}
                    }
                },
                "else": {
                    "properties": {
                        "duration_seconds": {"minimum": 10, "maximum": 600}
                    }
                },
            }
        ],
    }

    resource_profile = ResourceProfile(
        cpu_cores=1, ram_mb=256, vram_mb=0, disk_mb=200, network_required=True
    )
    retry_policy = RetryPolicy(max_retries=0, backoff_seconds=0.0, retryable_errors=[])
    idempotency_key_fields = [
        "provider",
        "prompt",
        "lyrics",
        "duration_seconds",
        "force_instrumental",
        "seed",
    ]
    side_effects = [
        "writes audio file to output_path",
        "calls the selected ACE-Step or ElevenLabs service",
    ]
    user_visible_verification = [
        "Listen to generated music for mood and quality",
    ]
    _MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024


    def get_status(self) -> ToolStatus:
        from tools.audio.ace_step_music import AceStepMusic

        if AceStepMusic().get_status() == ToolStatus.AVAILABLE:
            return ToolStatus.AVAILABLE
        if os.environ.get("ELEVENLABS_API_KEY") and AceStepMusic._ffprobe_path():
            return ToolStatus.AVAILABLE
        return ToolStatus.UNAVAILABLE

    def estimate_cost(self, inputs: dict[str, Any]) -> float:
        provider = str(inputs.get("provider", "ace_step"))
        if provider == "ace_step":
            return 0.0
        if provider != "elevenlabs":
            raise ValueError(f"Unsupported music provider: {provider}")
        # ElevenLabs Music API pricing varies by plan. Conservative estimate:
        raw_duration = inputs.get("duration_seconds")
        if isinstance(raw_duration, bool) or not isinstance(raw_duration, (int, float)):
            raise ValueError(
                "music_gen.estimate_cost: duration_seconds is required. "
                "Derive it from the approved target runtime in the script/proposal. "
                "Silent defaults are not permitted."
            )
        # Approximate: ~$0.05 per 30 seconds
        return round(float(raw_duration) / 30 * 0.05, 4)

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        provider = str(inputs.get("provider", "ace_step"))
        if provider == "ace_step":
            from tools.audio.ace_step_music import AceStepMusic

            return AceStepMusic().estimate_runtime(inputs)
        if provider == "elevenlabs":
            return 180.0
        return 0.0

    @staticmethod
    def validate_inputs(inputs: dict[str, Any], provider: str) -> str | None:
        if provider == "ace_step":
            from tools.audio.ace_step_music import AceStepMusic

            return AceStepMusic.validate_inputs(inputs)
        prompt = inputs.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return "prompt must not be empty"
        raw_duration = inputs.get("duration_seconds")
        if isinstance(raw_duration, bool) or not isinstance(raw_duration, (int, float)):
            return "duration_seconds must be a number"
        duration = float(raw_duration)
        if not 3 <= duration <= 600:
            return "duration_seconds must be between 3 and 600 for elevenlabs"
        raw_output_path = inputs.get("output_path")
        if not isinstance(raw_output_path, str):
            return "output_path must end in .mp3"
        output_path = Path(raw_output_path)
        if not output_path.name or output_path.suffix.lower() != ".mp3":
            return "output_path must end in .mp3"
        if "force_instrumental" in inputs and not isinstance(inputs["force_instrumental"], bool):
            return "force_instrumental must be a boolean"
        for ace_only_field in ("lyrics", "thinking", "seed"):
            if ace_only_field in inputs:
                return f"{ace_only_field} is supported only by ace_step"
        return None

    @staticmethod
    def _preflight_output_path(output_path: Path) -> str | None:
        try:
            mode = output_path.lstat().st_mode
        except FileNotFoundError:
            mode = None
        except NotADirectoryError:
            return "output directory is not writable"
        except OSError:
            return "output_path could not be inspected"
        if mode is not None and not stat.S_ISREG(mode):
            if stat.S_ISDIR(mode):
                return "output_path must not be an existing directory"
            return "output_path must be absent or an existing regular file"
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, probe_name = tempfile.mkstemp(
                prefix=f".{output_path.name}.", suffix=".preflight", dir=output_path.parent
            )
            os.close(descriptor)
            Path(probe_name).unlink(missing_ok=True)
        except OSError:
            return "Music generation could not prepare the output directory"
        return None

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        from tools.audio.ace_step_music import AceStepMusic

        provider = str(inputs.get("provider", "ace_step"))
        if provider not in {"ace_step", "elevenlabs"}:
            return ToolResult(success=False, error=f"Unsupported music provider: {provider}")
        if provider == "elevenlabs" and inputs.get("paid_call_approved") is not True:
            return ToolResult(
                success=False,
                error="ElevenLabs generation requires paid_call_approved=true.",
            )
        validation_error = self.validate_inputs(inputs, provider)
        if validation_error:
            return ToolResult(success=False, error=validation_error)

        ace_step = AceStepMusic()
        if provider == "ace_step":
            result = ace_step.execute(inputs)
            if not result.success and result.error and "unavailable" in result.error.lower():
                return ToolResult(
                    success=False,
                    error=(
                        f"{result.error} Paid fallback is never automatic; "
                        "select provider='elevenlabs' explicitly."
                    ),
                )
            return result
        output_path = Path(str(inputs["output_path"]))
        preflight_error = self._preflight_output_path(output_path)
        if preflight_error:
            return ToolResult(success=False, error=preflight_error)
        if not AceStepMusic._ffprobe_is_usable():
            return ToolResult(
                success=False,
                error="a functional ffprobe is required to validate ElevenLabs audio",
            )
        api_key = os.environ.get("ELEVENLABS_API_KEY")
        if not api_key:
            return ToolResult(
                success=False,
                error="No ACE-Step service or ElevenLabs API key is configured. " + self.install_instructions,
            )

        start = time.time()

        try:
            result = self._generate(inputs, api_key)
        except Exception:
            return ToolResult(success=False, error="ElevenLabs music generation failed")

        result.duration_seconds = round(time.time() - start, 2)
        if result.success:
            result.cost_usd = self.estimate_cost(inputs)
        return result

    def _generate(self, inputs: dict[str, Any], api_key: str) -> ToolResult:
        import logging
        import requests

        logging.getLogger(__name__)

        prompt = inputs["prompt"]
        raw_duration = inputs.get("duration_seconds")
        if isinstance(raw_duration, bool) or not isinstance(raw_duration, (int, float)):
            return ToolResult(
                success=False,
                error=(
                    "music_gen: duration_seconds is required. "
                    "Derive it from the approved target runtime in the script/proposal. "
                    "Silent defaults to 60s are not permitted — the generated music "
                    "must match the actual video duration."
                ),
            )

        duration = float(raw_duration)
        url = "https://api.elevenlabs.io/v1/music"

        headers = {
            "xi-api-key": api_key,
            "Content-Type": "application/json",
        }

        payload = {
            "prompt": prompt,
            "music_length_ms": int(duration * 1000),
            # music-gen-usage mandate: always set force_instrumental=true for
            # video background music (vocals collide with narration). The input
            # schema defaults this to True, so callers get the mandate by
            # default; they may opt out only by passing force_instrumental=False.
            "force_instrumental": bool(inputs.get("force_instrumental", True)),
        }

        output_path = Path(inputs["output_path"])
        response = requests.post(
            url,
            headers=headers,
            json=payload,
            timeout=180,
            stream=True,
            allow_redirects=False,
        )
        try:
            status_code = int(getattr(response, "status_code", 0) or 0)
            if 300 <= status_code < 400:
                raise RuntimeError("ElevenLabs music redirect rejected")
            response.raise_for_status()
            content_type = str(response.headers.get("Content-Type", "")).split(";", 1)[0].lower()
            if content_type not in {"audio/mpeg", "audio/mp3", "application/octet-stream"}:
                raise RuntimeError(
                    f"ElevenLabs did not return audio content ({content_type or 'missing MIME type'})"
                )

            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{output_path.name}.", suffix=".part", dir=output_path.parent
            )
            temporary_path = Path(temporary_name)
            total = 0
            try:
                owned_descriptor = descriptor
                descriptor = -1
                with os.fdopen(owned_descriptor, "wb") as stream:
                    for chunk in response.iter_content(chunk_size=64 * 1024):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > self._MAX_DOWNLOAD_BYTES:
                            raise RuntimeError("ElevenLabs audio exceeded the 100 MiB limit")
                        stream.write(chunk)
                from tools.audio.ace_step_music import AceStepMusic

                if total == 0 or not AceStepMusic._is_valid_mp3(temporary_path):
                    raise RuntimeError("ElevenLabs did not return valid MP3 audio")
                os.replace(temporary_path, output_path)
            finally:
                if descriptor >= 0:
                    with suppress(OSError):
                        os.close(descriptor)
                with suppress(OSError):
                    temporary_path.unlink(missing_ok=True)
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                with suppress(Exception):
                    close()

        return ToolResult(
            success=True,
            data={
                "provider": "elevenlabs",
                "prompt": prompt,
                "duration_seconds": duration,
                "output": str(output_path),
                "format": "mp3",
            },
            artifacts=[str(output_path)],
        )
