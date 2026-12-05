"""The test harness: Home Assistant's own pytest-homeassistant.

pytest-homeassistant-custom-component (PHACC) is retired and stops at Home
Assistant 2026.10.4, so a suite on it never runs a newer Home Assistant.
pytest-homeassistant starts at 2026.11, so only the job for the oldest release
hacs.json allows still installs PHACC, through the shim in conftest.py.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
OLD_HARNESS = "pytest-homeassistant-custom-component"
OLD_MODULE = "pytest_homeassistant_custom_component"
WORKFLOW = ROOT / ".github" / "workflows" / "validate.yml"


def _requirements() -> list[str]:
    lines = (ROOT / "requirements-test.txt").read_text().splitlines()
    kept = (line.split("#", 1)[0].strip() for line in lines)
    return [line for line in kept if line]


def test_the_tests_pin_one_exact_pytest_homeassistant_release() -> None:
    pins = [
        line for line in _requirements() if line.startswith("pytest-homeassistant==")
    ]
    assert len(pins) == 1, f"expected one pytest-homeassistant pin, found {pins}"
    assert re.fullmatch(r"pytest-homeassistant==\d+\.\d+\.\d+", pins[0])


def test_the_retired_harness_is_not_in_the_test_requirements() -> None:
    assert not [line for line in _requirements() if line.startswith(OLD_HARNESS)]


def test_only_the_oldest_release_job_installs_the_retired_harness() -> None:
    oldest = json.loads((ROOT / "hacs.json").read_text())["homeassistant"]
    lines = [line for line in WORKFLOW.read_text().splitlines() if OLD_HARNESS in line]
    assert len(lines) == 1, lines
    workflow = WORKFLOW.read_text()
    row = re.search(rf'- ha: "{re.escape(oldest)}"\n(?:\s+\w+: .*\n)+', workflow)
    assert row is not None, f"no job for the oldest release {oldest}"
    assert OLD_HARNESS in row.group(0)


def test_no_test_imports_the_retired_harness_but_the_shim() -> None:
    offenders = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "tests").rglob("*.py")
        if path.name not in {"conftest.py", Path(__file__).name}
        and OLD_MODULE in path.read_text()
    ]
    assert offenders == []
