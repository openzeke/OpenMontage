"""Policy-disabled Suno compatibility tool.

The provider identity remains importable for historical manifests, but this
deployment must never advertise, discover, authenticate, retry, or execute it.
"""

from __future__ import annotations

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


class SunoMusic(BaseTool):
    """Fail-closed placeholder retained for backward-compatible imports."""

    name = "suno_music"
    version = "0.2.0"
    tier = ToolTier.GENERATE
    capability = "music_generation"
    provider = "suno"
    stability = ToolStability.BETA
    execution_mode = ExecutionMode.ASYNC
    determinism = Determinism.STOCHASTIC
    runtime = ToolRuntime.API

    dependencies: list[str] = []
    install_instructions = "Disabled by provider policy."
    agent_skills: list[str] = []
    capabilities: list[str] = []
    supports: dict[str, bool] = {}
    best_for: list[str] = []
    not_good_for = ["Disabled by provider policy."]
    fallback_tools = ["music_gen"]
    input_schema = {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }
    resource_profile = ResourceProfile(
        cpu_cores=0,
        ram_mb=0,
        vram_mb=0,
        disk_mb=0,
        network_required=False,
    )
    retry_policy = RetryPolicy(max_retries=0)
    idempotency_key_fields: list[str] = []
    side_effects: list[str] = []
    user_visible_verification: list[str] = []

    @staticmethod
    def _is_disabled() -> bool:
        return True

    def is_policy_disabled(self) -> bool:
        return True

    def get_status(self) -> ToolStatus:
        return ToolStatus.UNAVAILABLE

    def estimate_cost(self, inputs: dict[str, Any]) -> float:
        del inputs
        return 0.0

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        del inputs
        return ToolResult(success=False, error="Suno is disabled by provider policy.")
