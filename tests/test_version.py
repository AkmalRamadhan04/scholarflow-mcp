"""The version is written in several files; a release must not leave one of them behind."""

import re
import tomllib
from pathlib import Path

from scholarflow_mcp import __version__
from scholarflow_mcp.config import USER_AGENT
from scholarflow_mcp.core import acquisition, bibliography, discovery, screening

ROOT = Path(__file__).resolve().parent.parent


def _find(file: str, pattern: str) -> str:
    match = re.search(pattern, (ROOT / file).read_text(encoding="utf-8"), re.MULTILINE)
    assert match, f"No version found in {file}"
    return match.group(1)


def test_every_file_states_the_same_version() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    assert {
        "pyproject.toml": tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"],
        "uv.lock": next(p["version"] for p in lock["package"] if p["name"] == "scholarflow-mcp"),
        "SKILL.md": _find("skills/scholarflow/SKILL.md", r'^  version: "([^"]+)"'),
        "README.md": _find("README.md", r"^  version = \{([^}]+)\}"),
        "cookbook": _find("docs/client-integration-cookbook.md", r"^# .*scholarflow-mcp v([\d.]+)"),
        "CHANGELOG.md": _find("CHANGELOG.md", r"^## \[(\d[^\]]*)\]"),
    } == dict.fromkeys(
        ("pyproject.toml", "uv.lock", "SKILL.md", "README.md", "cookbook", "CHANGELOG.md"), __version__
    )


def test_requests_name_the_installed_version() -> None:
    assert USER_AGENT.startswith(f"ScholarFlowMCP/{__version__} (")
    for module in (acquisition, bibliography, discovery, screening):
        assert module.USER_AGENT is USER_AGENT
    assert bibliography._build_user_agent("me@example.org") == (
        f"ScholarFlowMCP/{__version__} (https://github.com/AkmalRamadhan04/scholarflow-mcp; mailto:me@example.org)"
    )


def test_readme_links_also_work_on_pypi() -> None:
    """PyPI shows the README without the repository, so a link such as `docs/architecture.md` is dead there."""
    links = re.findall(r"\]\(([^)\s]+)\)", (ROOT / "README.md").read_text(encoding="utf-8"))
    assert [link for link in links if not link.startswith(("https://", "#"))] == []
    prefix = "https://github.com/AkmalRamadhan04/scholarflow-mcp/blob/main/"
    files = [link.removeprefix(prefix) for link in links if link.startswith(prefix)]
    assert files and [file for file in files if not (ROOT / file).is_file()] == []
