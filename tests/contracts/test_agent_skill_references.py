"""Repository-wide contracts for tool-declared agent skills."""

from __future__ import annotations

import ast
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[2]
_SKILLS_ROOT = _ROOT / ".agents" / "skills"


def test_every_tool_agent_skill_reference_exists():
    missing: list[str] = []

    for path in sorted((_ROOT / "tools").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if not any(isinstance(target, ast.Name) and target.id == "agent_skills" for target in targets):
                continue
            if node.value is None:
                continue
            value = ast.literal_eval(node.value)
            for skill in value:
                if not (_SKILLS_ROOT / skill / "SKILL.md").is_file():
                    missing.append(f"{path.relative_to(_ROOT)} -> {skill}")

    assert missing == [], "Missing agent skills:\n" + "\n".join(missing)
