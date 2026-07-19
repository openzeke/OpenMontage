"""HeyGen-backed cloud video generation."""

from __future__ import annotations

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
    catalog_visible = False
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
    agent_skills = ["heygen-avatar-v3"]

    capabilities = ["avatar_video", "image_avatar_video"]
    supports = {
        "reference_image": True,
        "text_to_video": False,
        "image_to_video": False,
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
        "required": ["output_path", "paid_call_approved", "unmetered_cost_acknowledged"],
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
            "unmetered_cost_acknowledged": {
                "type": "boolean",
                "description": (
                    "Must be true to acknowledge that OpenMontage cannot estimate, cap, "
                    "or reconcile this provider charge."
                ),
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

    def is_selectable(self, inputs: dict[str, object]) -> bool:
        """Require an explicit, complete HeyGen request before selector routing."""
        if inputs.get("preferred_provider") != "heygen":
            return False
        if inputs.get("paid_call_approved") is not True:
            return False
        if inputs.get("unmetered_cost_acknowledged") is not True:
            return False
        if "expected_cost_usd" in inputs:
            return False
        output_path = inputs.get("output_path")
        if not isinstance(output_path, str) or not output_path.strip():
            return False

        def supplied(key: str) -> bool:
            value = inputs.get(key)
            return isinstance(value, str) and bool(value.strip())

        visual_keys = (
            "avatar_id",
            "reference_image_url",
            "reference_image_path",
            "image_asset_id",
        )
        audio_keys = ("script", "audio_url", "audio_asset_id")
        if sum(supplied(key) for key in visual_keys) != 1:
            return False
        if sum(supplied(key) for key in audio_keys) != 1:
            return False
        if not supplied("avatar_id") and supplied("script") and not supplied("voice_id"):
            return False
        return True

    def estimate_cost(self, inputs: dict[str, Any]) -> float | None:
        return None

    def dry_run(self, inputs: dict[str, Any]) -> dict[str, Any]:
        result = super().dry_run(inputs)
        result.update(
            {
                "paid_api": True,
                "estimated_cost_usd": None,
                "cost_estimate_confidence": "unknown",
                "cost_estimate_basis": (
                    "HeyGen does not report a pre-submit quote or actual charge to this adapter."
                ),
            }
        )
        return result

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        return 120.0

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        if inputs.get("paid_call_approved") is not True:
            return ToolResult(success=False, error="HeyGen generation requires paid_call_approved=true.")
        if inputs.get("unmetered_cost_acknowledged") is not True:
            return ToolResult(
                success=False,
                error="HeyGen generation requires unmetered_cost_acknowledged=true.",
            )
        if self.get_status() != ToolStatus.AVAILABLE:
            return ToolResult(success=False, error="HeyGen video generation is unavailable. " + self.install_instructions)
        start = time.time()
        try:
            result = generate_heygen_video(inputs)
        except Exception:
            return ToolResult(
                success=False,
                error="HeyGen video generation failed without a provider-safe result.",
                data={
                    "provider": "heygen",
                    "submission_state": "unknown",
                    "job_state": "unknown",
                    "retry_safe": False,
                    "cost_reported": False,
                    "actual_cost_usd": None,
                    "billing_state": "unknown",
                },
                cost_usd=None,
            )
        result.duration_seconds = round(time.time() - start, 2)
        return result

