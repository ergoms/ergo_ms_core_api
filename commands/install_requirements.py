"""Проверка ограничений модулей и версий выбранных групп poetry.lock."""

import ast
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from packaging.markers import InvalidMarker, Marker
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name


class InstallRequirements:
    @staticmethod
    def _lock_marker_applies(marker: Optional[str]) -> bool:
        if not marker:
            return True
        try:
            return Marker(marker).evaluate()
        except InvalidMarker:
            return False

    @staticmethod
    def _parse_lock_marker_value(raw: str) -> str:
        value = raw.strip()
        try:
            parsed = ast.literal_eval(value)
            if isinstance(parsed, str):
                return parsed
        except (SyntaxError, ValueError):
            pass
        return value.strip('"')

    def _parse_poetry_lock(
        self, lock_path: Path, groups: Optional[frozenset] = None
    ) -> Dict[str, str]:
        if not lock_path.exists():
            return {}

        versions: Dict[str, str] = {}
        current_name: Optional[str] = None
        current_version: Optional[str] = None
        current_groups: List[str] = []
        current_marker: Optional[str] = None

        def _flush() -> None:
            nonlocal current_name, current_version, current_groups, current_marker
            if not current_name or not current_version:
                return
            if not self._lock_marker_applies(current_marker):
                current_name = None
                current_version = None
                current_groups = []
                current_marker = None
                return
            if groups is None or any(group in groups for group in current_groups):
                versions[current_name] = current_version
            current_name = None
            current_version = None
            current_groups = []
            current_marker = None

        for line in lock_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped == "[[package]]":
                _flush()
                continue
            if stripped.startswith("name = "):
                current_name = stripped.split("=", 1)[1].strip().strip('"')
            elif stripped.startswith("version = "):
                current_version = stripped.split("=", 1)[1].strip().strip('"')
            elif stripped.startswith("groups = "):
                try:
                    current_groups = ast.literal_eval(stripped.split("=", 1)[1].strip())
                except (SyntaxError, ValueError):
                    current_groups = []
            elif stripped.startswith("markers = "):
                current_marker = self._parse_lock_marker_value(stripped.split("=", 1)[1])

        _flush()
        return versions

    def _to_pip_requirement(self, pkg: str, constraint: Any, project_root: Path) -> str:
        del project_root
        if isinstance(constraint, str):
            return f"{pkg}{self._pep508_version(constraint)}"
        if isinstance(constraint, dict):
            version = constraint.get("version", "")
            if version:
                return f"{pkg}{self._pep508_version(version)}"
        return pkg

    def _pep508_version(self, constraint: str) -> str:
        value = constraint.strip()
        if not value or value == "*":
            return ""

        if value.startswith("^"):
            base = value[1:]
            major = int(base.split(".", 1)[0])
            if major == 0:
                parts = base.split(".")
                minor = int(parts[1]) if len(parts) > 1 else 0
                return f">={base},<0.{minor + 1}.0"
            return f">={base},<{major + 1}.0.0"

        if value.startswith("~"):
            base = value[1:]
            parts = base.split(".")
            if len(parts) >= 2:
                return f">={base},<{parts[0]}.{int(parts[1]) + 1}.0"
            return f">={base}"

        if re.match(r"^[<>=!~]", value):
            return value

        return f"=={value}"

    def _get_poetry_deps(self, data: dict) -> dict:
        return data.get("tool", {}).get("poetry", {}).get("dependencies", {})

    def _merge_dependencies(
        self, root_data: dict, module_configs: List[Tuple[str, dict]],
    ) -> Tuple[dict, dict]:
        root = self._get_poetry_deps(root_data)
        merged = dict(root)
        names = {canonicalize_name(pkg): pkg for pkg in root}
        sources = {pkg: {"core": spec} for pkg, spec in root.items()}
        conflicts = {}
        for module, dependencies in module_configs:
            for name, spec in dependencies.items():
                pkg = names.setdefault(canonicalize_name(name), name)
                if pkg == "python":
                    continue
                sources.setdefault(pkg, {})[module] = spec
                if pkg not in merged or merged[pkg] == spec:
                    merged[pkg] = spec
                    continue
                result = self._intersect(merged[pkg], spec)
                if result is None:
                    conflicts[pkg] = sources[pkg]
                else:
                    merged[pkg] = result
        return merged, conflicts

    def _intersect(self, left, right):
        """Сохраняет обе границы и источник пакета независимо от порядка модулей."""
        options = {}
        versions = SpecifierSet()
        for constraint in (left, right):
            data = dict(constraint) if isinstance(constraint, dict) else {"version": constraint}
            versions &= SpecifierSet(self._pep508_version(data.pop("version", "")))
            for key, value in data.items():
                if key in options and value != options[key]:
                    return None
                options[key] = value
        # До первого poetry install может использоваться старая packaging.
        if hasattr(versions, "is_unsatisfiable"):
            empty = versions.is_unsatisfiable()
        else:
            from poetry.core.constraints.version import parse_constraint

            empty = parse_constraint(str(versions) or "*").is_empty()
        if empty:
            return None
        return {**options, "version": str(versions)} if options else str(versions)

    def _lock_allows_modules(self, root, merged, groups):
        locked = self._parse_poetry_lock(root / "poetry.lock", groups=self._lock_groups_for_install(groups))
        versions = {canonicalize_name(name): version for name, version in locked.items()}
        for name, spec in merged.items():
            version = versions.get(canonicalize_name(name))
            if version and not self._requirement_satisfied(self._to_pip_requirement(name, spec, root), versions):
                print(f"Конфликт версий: {name}=={version} из poetry.lock не удовлетворяет {spec}.")
                return False
        return True

    @staticmethod
    def _report_conflicts(conflicts):
        print("Несовместимые требования к версиям пакетов:")
        for pkg, sources in conflicts.items():
            for src, ver in sources.items():
                print(f"  {pkg} [{src}]: {ver}")
