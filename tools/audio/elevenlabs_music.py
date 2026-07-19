"""Explicit paid ElevenLabs music provider backed by MusicGen's implementation."""

from __future__ import annotations

import copy
import os
from typing import Any

from tools.audio.music_gen import MusicGen
from tools.base_tool import RetryPolicy, ToolResult, ToolStatus


class ElevenLabsMusic(MusicGen):
    """Registry-visible ElevenLabs music provider with fail-closed paid approval."""

    name = "elevenlabs_music"
    version = "1.0.0"
    provider = "elevenlabs"
    dependencies = ["env:ELEVENLABS_API_KEY", "cmd:ffprobe"]
    agent_skills = ["music", "elevenlabs"]
    retry_policy = RetryPolicy(max_retries=0, backoff_seconds=0.0, retryable_errors=[])
    input_schema = copy.deepcopy(MusicGen.input_schema)
    input_schema["properties"].pop("provider", None)
    for _ace_only_field in ("lyrics", "thinking", "seed"):
        input_schema["properties"].pop(_ace_only_field, None)
    best_for = ["explicitly approved paid ElevenLabs music generation"]
    not_good_for = ["automatic fallback", "unapproved paid calls"]

    def get_status(self) -> ToolStatus:
        from tools.audio.ace_step_music import AceStepMusic

        return (
            ToolStatus.AVAILABLE
            if os.environ.get("ELEVENLABS_API_KEY") and AceStepMusic._ffprobe_is_usable()
            else ToolStatus.UNAVAILABLE
        )

    @staticmethod
    def _with_provider(inputs: dict[str, Any]) -> dict[str, Any]:
        prepared = dict(inputs)
        prepared["provider"] = "elevenlabs"
        return prepared

    def estimate_cost(self, inputs: dict[str, Any]) -> float:
        return super().estimate_cost(self._with_provider(inputs))

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        return super().estimate_runtime(self._with_provider(inputs))

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        return super().execute(self._with_provider(inputs))
