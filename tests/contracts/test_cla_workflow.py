"""Contracts for the repository-local CLA workflow."""

from pathlib import Path


WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "cla.yml"


def test_cla_workflow_is_fork_safe() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "${{ github.repository_owner }}" in text
    assert "${{ github.repository }}" in text
    assert "calesthio/OpenMontage" not in text
