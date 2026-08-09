"""Every third-party module the code imports must be pinned in the lock.

Four packages were missing at once — lxml, pyproj, python-multipart,
geoalchemy2, google-genai — and every local run passed anyway, because the
developer's environment happened to have them. The images install with
`--require-hashes --no-deps`, so an unpinned import is simply absent there:
the API refused to start, alembic could not run, and the Gemini provider
raised on use.

Playing whack-a-mole one CI failure at a time is how that took five rounds.
This test walks the import graph instead.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOTS = ("apps/api", "apps/worker", "scripts", "tests")

# Packages whose import name differs from the name on PyPI.
DISTRIBUTION_OF = {
    "yaml": "pyyaml",
    "multipart": "python-multipart",
    "pydantic_settings": "pydantic-settings",
    "google": "google-genai",
    "dotenv": "python-dotenv",
}

# Modules that live in this repository, not on PyPI.
FIRST_PARTY = {"app", "worker", "tests"}


def imported_top_level_modules() -> set[str]:
    modules: set[str] = set()
    for source_root in SOURCE_ROOTS:
        for path in (ROOT / source_root).rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    modules.add(node.module.split(".")[0])
    return modules


def locked_distributions() -> set[str]:
    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    return {name.lower() for name in re.findall(r"(?m)^([A-Za-z0-9._-]+)==", lock)}


def test_every_imported_third_party_package_is_in_the_lock() -> None:
    locked = locked_distributions()
    missing = sorted(
        f"{module} (pip name: {DISTRIBUTION_OF.get(module, module)})"
        for module in imported_top_level_modules()
        if module not in sys.stdlib_module_names
        and module not in FIRST_PARTY
        and DISTRIBUTION_OF.get(module, module).lower() not in locked
    )
    assert not missing, (
        "imported but not pinned in requirements.lock, so absent from the images: "
        + ", ".join(missing)
    )
