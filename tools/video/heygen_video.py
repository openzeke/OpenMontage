"""HeyGen-backed cloud video generation."""

from __future__ import annotations

import math
import os
import shutil
import time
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
from tools.video._shared import generate_heygen_video


class HeyGenVideo(BaseTool):
    name = "heygen_video"
    version = "0.2.0"
    tier = ToolTier.GENERATE
    capability = "video_generation"
    provider = "heygen"
    stability = ToolStability.EXPERIMENTAL
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.STOCHASTIC
    runtime = ToolRuntime.API

    dependencies = ["env:HEYGEN_API_KEY", "cmd:ffprobe"]
    install_instructions = (
        "Inject HEYGEN_API_KEY through the runtime secret manager and install ffprobe. "
        "OpenZeke stores the key in Infisical /shared/media. "
        "Get a HeyGen key at https://app.heygen.com/settings/api."
    )
    fallback = None
    fallback_tools = []
    agent_skills = ["ai-video-gen", "create-video"]

    capabilities = ["avatar_video", "image_avatar_video"]
    supports = {
        "reference_image": True,
        "text_to_video": True,
        "image_to_video": True,
        "offline": False,
        "native_audio": False,
        "cloud_generation": True,
    }
    best_for = [
        "spoken avatar videos from an existing HeyGen avatar",
        "lip-synced presenter videos from a supplied image",
    ]
    not_good_for = [
        "offline or privacy-constrained rendering",
        "free local-first production",
    ]
    provider_matrix = {
        "avatar": {"tool": "heygen_video", "name": "HeyGen Avatar", "quality": "high", "speed": "medium", "mode": "api"},
        "image": {"tool": "heygen_video", "name": "HeyGen Image Avatar", "quality": "high", "speed": "medium", "mode": "api"},
    }

    input_schema = {
        "type": "object",
        "required": ["paid_call_approved", "expected_cost_usd"],
        "properties": {
            "script": {"type": "string"},
            "audio_url": {"type": "string"},
            "audio_asset_id": {"type": "string"},
            "avatar_id": {"type": "string"},
            "reference_image_url": {"type": "string"},
            "reference_image_path": {"type": "string"},
            "image_asset_id": {"type": "string"},
            "voice_id": {"type": "string"},
            "prompt": {"type": "string", "description": "Deprecated alias for motion_prompt."},
            "motion_prompt": {"type": "string"},
            "title": {"type": "string"},
            "resolution": {"type": "string", "enum": ["720p", "1080p", "4k"]},
            "paid_call_approved": {
                "type": "boolean",
                "description": "Must be true before the paid HeyGen request is submitted.",
            },
            "expected_cost_usd": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "Explicit authorization ceiling; never reported as actual provider spend.",
            },
            "aspect_ratio": {
                "type": "string",
                "enum": ["16:9", "9:16", "4:5", "5:4", "1:1", "auto"],
                "default": "16:9",
            },
            "output_path": {"type": "string"},
        },
    }

    resource_profile = ResourceProfile(cpu_cores=1, ram_mb=512, vram_mb=0, disk_mb=500, network_required=True)
    retry_policy = RetryPolicy(max_retries=0, backoff_seconds=0.0, retryable_errors=[])
    idempotency_key_fields = ["script", "audio_url", "audio_asset_id", "avatar_id", "reference_image_url", "reference_image_path", "image_asset_id", "aspect_ratio"]
    side_effects = ["writes video file to output_path", "calls HeyGen API"]
    user_visible_verification = ["Watch generated clip for motion quality and prompt adherence"]

    def get_status(self) -> ToolStatus:
        return (
            ToolStatus.AVAILABLE
            if os.environ.get("HEYGEN_API_KEY") and shutil.which("ffprobe")
            else ToolStatus.UNAVAILABLE
        )

    def estimate_cost(self, inputs: dict[str, Any]) -> float:
        value = inputs.get("expected_cost_usd")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0.0
        estimate = float(value)
        return estimate if math.isfinite(estimate) and estimate > 0 else 0.0

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        return 120.0

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        if inputs.get("paid_call_approved") is not True:
            return ToolResult(success=False, error="HeyGen generation requires paid_call_approved=true.")
        if self.estimate_cost(inputs) <= 0:
            return ToolResult(success=False, error="HeyGen generation requires a positive finite expected_cost_usd.")
        if self.get_status() != ToolStatus.AVAILABLE:
            return ToolResult(success=False, error="HeyGen video generation is unavailable. " + self.install_instructions)
        start = time.time()
        try:
            result = generate_heygen_video(inputs)
        except Exception as exc:
            return ToolResult(success=False, error=f"HeyGen video generation failed: {exc}")
        result.duration_seconds = round(time.time() - start, 2)
        return result

