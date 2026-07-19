"""Provider-routing regression coverage for VideoSelector (REVIEW §8 #3, #5, #7, #10).

The selector had NO routing tests (``ls tests | grep video`` turned up only
provider-specific suites), so several routing defects shipped:

- #3 Seedance dedup race: two tools sharing provider="seedance" (the fal and
  Replicate backends) were keyed by provider string in tool_by_provider, so
  only the first-registered was ever selectable. The other was invisible.
- #5 preferred_provider had no score-gap gate: it returned the preferred
  provider on the first ranking match regardless of how far below the top it
  scored (the comment claimed "unless drastically worse" but nothing enforced it).
- #7 fallback_tools appended image_selector unconditionally — a motion-required
  brief could fall back to an image-only tool.

These tests exercise _select_best_tool / estimate_cost / estimate_runtime /
fallback_tools_for directly with stub providers, patching lib.scoring.rank_providers
for deterministic rankings so we test ROUTING logic, not the scorer.
"""

from __future__ import annotations

from typing import Any

import pytest

from tools.base_tool import ToolResult, ToolStatus
from tools.video.heygen_video import HeyGenVideo
from tools.video.muapi_video import MuAPIVideo
from tools.video.video_selector import VideoSelector


class _StubTool:
    """Minimal stand-in satisfying what _select_best_tool / _filter_candidates touch."""

    capability = "video_generation"

    def __init__(
        self,
        name: str,
        provider: str,
        *,
        supports_image_to_video: bool = True,
        status: ToolStatus = ToolStatus.AVAILABLE,
        cost: float = 0.10,
        runtime: float = 60.0,
    ) -> None:
        self.name = name
        self.provider = provider
        self.quality_score: float | None = None
        self.best_for = [name]
        self.supports = {
            "text_to_video": True,
            "image_to_video": supports_image_to_video,
        }
        self.input_schema = {"properties": {"prompt": {}}}
        self._status = status
        self._cost = cost
        self._runtime = runtime

    # --- BaseTool surface used by the selector -------------------------------
    def get_status(self) -> ToolStatus:
        return self._status

    def is_operation_available(self, operation: str) -> bool:
        return self.supports.get(operation, False)

    def get_info(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "provider": self.provider,
            "agent_skills": [],
            "best_for": self.best_for,
            "supports": self.supports,
            "quality_score": self.quality_score,
        }

    def estimate_cost(self, inputs: dict[str, Any]) -> float:
        return self._cost

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        return self._runtime


# ProviderScore.weighted_score is a read-only computed property, so we can't
# override it per-instance. Instead _ScoreStub exposes the same attribute surface
# (provider / tool_name / weighted_score) the selector reads via getattr.
class _ScoreStub:
    def __init__(self, tool_name: str, provider: str, weighted: float) -> None:
        self.tool_name = tool_name
        self.provider = provider
        self.weighted_score = weighted

    def explain(self) -> str:  # noqa: D401 - selector may call this
        return f"{self.tool_name} ({self.provider}): {self.weighted_score:.2f}"

    def to_dict(self) -> dict[str, Any]:
        return {"tool_name": self.tool_name, "provider": self.provider, "weighted_score": self.weighted_score}


def _complete_heygen_request(tmp_path) -> dict[str, Any]:
    return {
        "preferred_provider": "heygen",
        "script": "Hello",
        "avatar_id": "avatar-123",
        "output_path": str(tmp_path / "out.mp4"),
        "paid_call_approved": True,
        "unmetered_cost_acknowledged": True,
    }


@pytest.fixture()
def rankings(monkeypatch):
    """Set the ranking table the patched rank_providers returns."""
    table: list[_ScoreStub] = []

    def fake_rank(candidates, task_context):  # noqa: ANN001
        return list(table)

    monkeypatch.setattr("lib.scoring.rank_providers", fake_rank)
    return table


# ---------------------------------------------------------------------------
# #3 — Seedance dedup race: two tools, same provider, must both be selectable
# ---------------------------------------------------------------------------

def test_two_tools_sharing_provider_are_both_selectable(rankings):
    """The higher-RANKED of two same-provider tools wins; the other isn't shadowed.

    Pre-fix, tool_by_provider keyed by provider string, so whichever of
    seedance_video / seedance_replicate registered second was unreachable
    even if it ranked higher.
    """
    fal = _StubTool("seedance_video", "seedance")
    rep = _StubTool("seedance_replicate", "seedance")
    rankings.extend([
        _ScoreStub("seedance_replicate", "seedance", 0.90),  # ranked higher
        _ScoreStub("seedance_video", "seedance", 0.80),
    ])

    tool, score = VideoSelector()._select_best_tool(
        {"preferred_provider": "auto"}, [fal, rep], {}
    )
    assert tool is not None
    assert tool.name == "seedance_replicate", "higher-ranked same-provider tool must win"


def test_lower_ranked_same_provider_still_reachable_when_higher_unavailable(rankings):
    """If the top-ranked same-provider tool is unavailable, the other is selected.

    Pre-fix the unavailable one could shadow the available one in tool_by_provider
    depending on registration order.
    """
    fal = _StubTool("seedance_video", "seedance", status=ToolStatus.UNAVAILABLE)
    rep = _StubTool("seedance_replicate", "seedance")
    rankings.extend([
        _ScoreStub("seedance_video", "seedance", 0.95),     # ranked higher but unavailable
        _ScoreStub("seedance_replicate", "seedance", 0.80),
    ])

    tool, score = VideoSelector()._select_best_tool(
        {"preferred_provider": "auto"}, [fal, rep], {}
    )
    assert tool is not None
    assert tool.name == "seedance_replicate"


# ---------------------------------------------------------------------------
# #5 — preferred_provider score-gap gate
# ---------------------------------------------------------------------------

def test_preferred_provider_honored_when_within_gap(rankings):
    """Preferred provider ranked #2 but within the gap → selected."""
    veo = _StubTool("veo_video", "veo")
    kling = _StubTool("kling_video", "kling")
    rankings.extend([
        _ScoreStub("veo_video", "veo", 0.90),
        _ScoreStub("kling_video", "kling", 0.80),  # 0.10 below top, within default 0.15 gap
    ])

    tool, score = VideoSelector()._select_best_tool(
        {"preferred_provider": "kling"}, [veo, kling], {}
    )
    assert tool.name == "kling_video"


def test_preferred_provider_ignored_when_drastically_worse(rankings):
    """Preferred provider far below top → top-ranked provider wins instead.

    Pre-fix the preferred provider was returned on the first ranking match
    regardless of the gap (no gate), silently dragging selection to a worse tool.
    """
    veo = _StubTool("veo_video", "veo")
    kling = _StubTool("kling_video", "kling")
    rankings.extend([
        _ScoreStub("veo_video", "veo", 0.95),
        _ScoreStub("kling_video", "kling", 0.50),  # 0.45 below top, outside 0.15 gap
    ])

    tool, score = VideoSelector()._select_best_tool(
        {"preferred_provider": "kling"}, [veo, kling], {}
    )
    assert tool.name == "veo_video", "preference must yield to a drastically better top"


def test_preferred_provider_gap_is_configurable(rankings):
    """A wider gap lets an otherwise-too-low preferred provider win."""
    veo = _StubTool("veo_video", "veo")
    kling = _StubTool("kling_video", "kling")
    rankings.extend([
        _ScoreStub("veo_video", "veo", 0.95),
        _ScoreStub("kling_video", "kling", 0.70),  # 0.25 below top
    ])

    # default gap (0.15) → veo wins
    tool_default, _ = VideoSelector()._select_best_tool(
        {"preferred_provider": "kling"}, [veo, kling], {}
    )
    assert tool_default.name == "veo_video"

    # widened gap (0.30) → kling wins
    tool_wide, _ = VideoSelector()._select_best_tool(
        {"preferred_provider": "kling", "preferred_provider_gap": 0.30}, [veo, kling], {}
    )
    assert tool_wide.name == "kling_video"


def test_preferred_provider_not_in_rankings_falls_through(rankings):
    """An unknown/preferred provider that doesn't rank yields the top provider."""
    veo = _StubTool("veo_video", "veo")
    rankings.append(_ScoreStub("veo_video", "veo", 0.90))

    tool, _ = VideoSelector()._select_best_tool(
        {"preferred_provider": "nonexistent"}, [veo], {}
    )
    assert tool.name == "veo_video"


# ---------------------------------------------------------------------------
# #7 — fallback_tools gate for motion-required briefs
# ---------------------------------------------------------------------------

def test_fallback_excludes_image_selector_for_image_to_video():
    sel = VideoSelector()
    fallback = sel.fallback_tools_for({"operation": "image_to_video"})
    assert "image_selector" not in fallback


def test_fallback_excludes_image_selector_for_reference_to_video():
    sel = VideoSelector()
    fallback = sel.fallback_tools_for({"operation": "reference_to_video"})
    assert "image_selector" not in fallback


def test_fallback_keeps_image_selector_for_text_to_video():
    """A still-image degraded fallback is acceptable for a non-motion brief."""
    sel = VideoSelector()
    fallback = sel.fallback_tools_for({"operation": "text_to_video"})
    assert "image_selector" in fallback


def test_static_fallback_tools_property_still_lists_image_selector():
    """The input-agnostic property preserves the old shape for external consumers."""
    assert "image_selector" in VideoSelector().fallback_tools


# ---------------------------------------------------------------------------
# #10 — estimate_cost / estimate_runtime delegate to the selected provider
# ---------------------------------------------------------------------------

def test_estimate_cost_uses_selected_provider(rankings):
    veo = _StubTool("veo_video", "veo", cost=0.42)
    kling = _StubTool("kling_video", "kling", cost=0.99)
    rankings.append(_ScoreStub("veo_video", "veo", 0.90))
    rankings.append(_ScoreStub("kling_video", "kling", 0.50))

    sel = VideoSelector()
    sel._providers = lambda: [veo, kling]  # type: ignore[assignment]
    assert sel.estimate_cost({"prompt": "x"}) == pytest.approx(0.42)


def test_estimate_runtime_uses_selected_provider(rankings):
    veo = _StubTool("veo_video", "veo", runtime=123.0)
    rankings.append(_ScoreStub("veo_video", "veo", 0.90))

    sel = VideoSelector()
    sel._providers = lambda: [veo]  # type: ignore[assignment]
    assert sel.estimate_runtime({"prompt": "x"}) == pytest.approx(123.0)


def test_estimate_cost_zero_when_no_providers():
    sel = VideoSelector()
    sel._providers = lambda: []  # type: ignore[assignment]
    assert sel.estimate_cost({"prompt": "x"}) == 0.0


def test_selector_schema_exposes_explicit_muapi_contract():
    properties = VideoSelector.input_schema["properties"]

    assert {"model", "provider_inputs", "paid_call_approved", "expected_cost_usd", "timeout_seconds"} <= set(properties)


def test_complete_explicit_muapi_request_cannot_be_outscored(monkeypatch, rankings, tmp_path):
    muapi = MuAPIVideo()
    other = _StubTool("other_video", "other")
    captured: dict[str, Any] = {}
    other_called = False

    monkeypatch.setattr(muapi, "get_status", lambda: ToolStatus.AVAILABLE)

    def execute_muapi(inputs):
        captured.update(inputs)
        return ToolResult(success=True, data={})

    def execute_other(inputs):
        nonlocal other_called
        other_called = True
        return ToolResult(success=True, data={})

    monkeypatch.setattr(muapi, "execute", execute_muapi)
    other.execute = execute_other  # type: ignore[attr-defined]
    rankings.extend(
        [
            _ScoreStub("other_video", "other", 0.99),
            _ScoreStub("muapi_video", "muapi", 0.10),
        ]
    )
    selector = VideoSelector()
    selector._providers = lambda: [other, muapi]  # type: ignore[assignment]

    result = selector.execute(
        {
            "preferred_provider": "muapi",
            "model": "seedance-2-mini-text-to-video",
            "prompt": "explicit MuAPI clip",
            "output_path": str(tmp_path / "clip.mp4"),
            "provider_inputs": {"seed": 7},
            "duration": 5,
            "aspect_ratio": "9:16",
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is True
    assert result.data["selected_provider"] == "muapi"
    assert other_called is False
    assert captured["provider_inputs"] == {"seed": 7, "duration": 5, "aspect_ratio": "9:16"}


def test_muapi_selector_defers_authenticated_readiness_until_secure_execute(
    monkeypatch, rankings, tmp_path
):
    muapi = MuAPIVideo()
    status_calls = 0
    executed = False

    def status():
        nonlocal status_calls
        status_calls += 1
        raise AssertionError("selector must defer authenticated MuAPI readiness")

    def execute(inputs):
        nonlocal executed
        executed = True
        return ToolResult(success=False, error="staging probe")

    monkeypatch.setattr(muapi, "get_status", status)
    monkeypatch.setattr(muapi, "execute", execute)
    rankings.append(_ScoreStub("muapi_video", "muapi", 1.0))
    selector = VideoSelector()
    selector._providers = lambda: [muapi]  # type: ignore[assignment]

    result = selector.execute(
        {
            "preferred_provider": "muapi",
            "model": "seedance-2-mini-text-to-video",
            "prompt": "explicit MuAPI clip",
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
    assert executed is True
    assert status_calls == 0


def test_muapi_selector_rejects_invalid_local_request_before_readiness(
    monkeypatch, rankings, tmp_path
):
    muapi = MuAPIVideo()
    status_calls = 0

    def status():
        nonlocal status_calls
        status_calls += 1
        return ToolStatus.AVAILABLE

    monkeypatch.setattr(muapi, "get_status", status)
    rankings.append(_ScoreStub("muapi_video", "muapi", 1.0))
    selector = VideoSelector()
    selector._providers = lambda: [muapi]  # type: ignore[assignment]

    result = selector.execute(
        {
            "preferred_provider": "muapi",
            "model": "seedance-2-mini-text-to-video",
            "prompt": "explicit MuAPI clip",
            "provider_inputs": {},
            "duration": 5,
            "aspect_ratio": "16:9",
            "output_path": str(tmp_path / "clip.txt"),
            "paid_call_approved": True,
            "expected_cost_usd": 0.42,
            "timeout_seconds": 600,
        }
    )

    assert result.success is False
    assert status_calls == 0


@pytest.mark.parametrize("available", [True, False])
def test_explicit_muapi_request_fails_without_substitution(
    monkeypatch, rankings, tmp_path, available
):
    muapi = MuAPIVideo()
    other = _StubTool("other_video", "other")
    other_called = False
    monkeypatch.setattr(
        muapi,
        "get_status",
        lambda: ToolStatus.AVAILABLE if available else ToolStatus.UNAVAILABLE,
    )

    def execute_other(inputs):
        nonlocal other_called
        other_called = True
        return ToolResult(success=True, data={})

    other.execute = execute_other  # type: ignore[attr-defined]
    rankings.extend(
        [
            _ScoreStub("other_video", "other", 0.99),
            _ScoreStub("muapi_video", "muapi", 0.10),
        ]
    )
    selector = VideoSelector()
    selector._providers = lambda: [other, muapi]  # type: ignore[assignment]
    request = {
        "preferred_provider": "muapi",
        "model": "seedance-2-mini-text-to-video",
        "prompt": "explicit MuAPI clip",
        "output_path": str(tmp_path / "clip.mp4"),
        "paid_call_approved": True,
        "expected_cost_usd": 0.42,
    }
    if available:
        request.pop("paid_call_approved")

    result = selector.execute(request)

    assert result.success is False
    assert result.error is not None
    assert "no substitute" in result.error.lower()
    assert other_called is False


def test_selector_requires_complete_explicit_heygen_request(monkeypatch, tmp_path):
    heygen = HeyGenVideo()
    monkeypatch.setattr(heygen, "get_status", lambda: ToolStatus.AVAILABLE)
    selector = VideoSelector()

    assert "heygen" in selector.NON_SUBSTITUTABLE_PROVIDERS
    assert heygen.supports["text_to_video"] is False
    assert heygen.supports["image_to_video"] is False
    assert selector._tool_selectable(heygen, {"prompt": "generic cinematic video"}) is False
    assert selector._tool_selectable(
        heygen,
        {"preferred_provider": "heygen", "script": "Hello"},
    ) is False
    assert selector._tool_selectable(heygen, _complete_heygen_request(tmp_path)) is True


def test_generic_fallback_metadata_excludes_non_substitutable_heygen(monkeypatch):
    heygen = HeyGenVideo()
    other = _StubTool("other_video", "other")
    selector = VideoSelector()
    selector._providers = lambda: [heygen, other]  # type: ignore[assignment]

    generic: dict[str, object] = {
        "operation": "text_to_video",
        "prompt": "generic video",
    }
    motion: dict[str, object] = {"operation": "reference_to_video"}
    assert "heygen_video" not in selector.fallback_tools
    assert "heygen_video" not in selector.fallback_tools_for(generic)
    assert "other_video" in selector.fallback_tools
    assert "other_video" in selector.fallback_tools_for(motion)


def test_all_generic_selector_metadata_excludes_non_substitutable_heygen(monkeypatch):
    heygen = HeyGenVideo()
    other = _StubTool("other_video", "other")
    monkeypatch.setattr(heygen, "get_status", lambda: ToolStatus.AVAILABLE)
    other.execute = lambda inputs: ToolResult(success=True, data={})  # type: ignore[attr-defined]

    table = [
        _ScoreStub("other_video", "other", 0.99),
        _ScoreStub("heygen_video", "heygen", 0.10),
    ]

    def fake_rank(candidates, task_context):  # noqa: ANN001
        allowed = {tool.name for tool in candidates}
        return [score for score in table if score.tool_name in allowed]

    monkeypatch.setattr("lib.scoring.rank_providers", fake_rank)
    selector = VideoSelector()
    selector._providers = lambda: [other, heygen]  # type: ignore[assignment]
    generic: dict[str, object] = {
        "operation": "text_to_video",
        "prompt": "generic cinematic video",
    }

    generated = selector.execute(generic)
    ranked = selector.execute({**generic, "operation": "rank"})

    assert generated.success is True
    assert "heygen_video" not in generated.data["alternatives_considered"]
    assert "heygen" not in selector.provider_matrix
    assert all(item["provider"] != "heygen" for item in ranked.data["rankings"])


def test_generic_registry_surfaces_exclude_explicit_only_heygen():
    from tools.tool_registry import ToolRegistry

    registry = ToolRegistry()
    tool = HeyGenVideo()
    registry.register(tool)
    registry._discovered_packages.add("tools")

    assert registry.get("heygen_video") is tool
    assert registry.list_all() == []
    assert registry.list_all(include_explicit_only=True) == ["heygen_video"]
    assert registry.get_by_tier(tool.tier) == []
    assert registry.get_by_capability("video_generation") == []
    assert registry.get_by_capability(
        "video_generation", include_explicit_only=True
    ) == [tool]
    assert registry.get_by_stability(tool.stability) == []
    assert registry.find_by_capability(tool.capabilities[0]) == []
    assert registry.get_available() == []
    assert registry.get_unavailable() == []
    assert "heygen_video" not in registry.network_required_tools()
    generic = {
        "support_envelope": registry.support_envelope(),
        "capability_catalog": registry.capability_catalog(),
        "provider_catalog": registry.provider_catalog(),
        "provider_menu": registry.provider_menu(),
        "provider_menu_summary": registry.provider_menu_summary(),
    }
    assert "heygen" not in repr(generic).lower()


def test_incomplete_explicit_heygen_request_fails_without_substitution(
    monkeypatch, rankings, tmp_path
):
    heygen = HeyGenVideo()
    other = _StubTool("other_video", "other")
    other_called = False
    monkeypatch.setattr(heygen, "get_status", lambda: ToolStatus.AVAILABLE)

    def execute_other(inputs):
        nonlocal other_called
        other_called = True
        return ToolResult(success=True, data={})

    other.execute = execute_other  # type: ignore[attr-defined]
    rankings.extend(
        [
            _ScoreStub("other_video", "other", 0.99),
            _ScoreStub("heygen_video", "heygen", 0.10),
        ]
    )
    selector = VideoSelector()
    selector._providers = lambda: [other, heygen]  # type: ignore[assignment]
    request = _complete_heygen_request(tmp_path)
    request.pop("unmetered_cost_acknowledged")

    result = selector.execute(request)

    assert result.success is False
    assert result.error is not None
    assert "no substitute" in result.error.lower()
    assert other_called is False


def test_successful_explicit_heygen_selection_advertises_no_fallback(
    monkeypatch, rankings, tmp_path
):
    heygen = HeyGenVideo()
    other = _StubTool("other_video", "other")
    monkeypatch.setattr(heygen, "get_status", lambda: ToolStatus.AVAILABLE)
    monkeypatch.setattr(
        heygen,
        "execute",
        lambda inputs: ToolResult(success=True, data={"provider": "heygen"}),
    )
    rankings.extend(
        [
            _ScoreStub("other_video", "other", 0.99),
            _ScoreStub("heygen_video", "heygen", 0.10),
        ]
    )
    selector = VideoSelector()
    selector._providers = lambda: [other, heygen]  # type: ignore[assignment]

    result = selector.execute(_complete_heygen_request(tmp_path))

    assert result.success is True
    assert result.data["selected_provider"] == "heygen"
    assert result.data["fallback_tools"] == []
    assert result.data["alternatives_considered"] == []


def test_complete_explicit_heygen_request_uses_real_scorer(monkeypatch, tmp_path):
    heygen = HeyGenVideo()
    monkeypatch.setattr(heygen, "get_status", lambda: ToolStatus.AVAILABLE)
    monkeypatch.setattr(
        heygen,
        "execute",
        lambda inputs: ToolResult(success=True, data={"provider": "heygen"}),
    )
    selector = VideoSelector()
    selector._providers = lambda: [heygen]  # type: ignore[assignment]

    request = _complete_heygen_request(tmp_path)
    result = selector.execute(request)

    assert result.success is True
    assert result.data["selected_provider"] == "heygen"
    assert selector.estimate_cost(request) is None
