"""The integration parses JSON with Home Assistant's helpers, not orjson.

Home Assistant 2026.12.2 replaced orjson with meteorjson. Its helpers in
homeassistant.util.json follow whichever library it uses, so the
integration must not import orjson itself.
"""

import ast
from pathlib import Path

INTEGRATION = Path(__file__).parent.parent / "custom_components/ef_powerocean_hybrid"


def _imported_modules(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            modules.add(node.module.split(".")[0])
    return modules


def test_no_module_imports_orjson() -> None:
    offenders = [
        str(path.relative_to(INTEGRATION))
        for path in sorted(INTEGRATION.rglob("*.py"))
        if "orjson" in _imported_modules(path)
    ]
    assert offenders == []
