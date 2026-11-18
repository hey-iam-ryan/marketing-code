"""Image Ops phải chép mọi module mà ``runner.py`` import (lỗi #352: thiếu kanban_intake.py)."""

import ast
import pathlib
import re
import unittest

HERE = pathlib.Path(__file__).resolve().parent


def _copied_files() -> set[str]:
    text = (HERE / "Dockerfile").read_text(encoding="utf-8")
    copied: set[str] = set()
    for line in text.splitlines():
        if line.startswith("COPY"):
            copied.update(re.findall(r"[\w/]+\.py", line))
    return copied


def _local_imports(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
        elif isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
    return {name for name in names if (HERE / f"{name}.py").is_file()}


class DockerfileModulesTest(unittest.TestCase):
    def test_every_module_imported_by_runner_is_copied(self):
        copied = _copied_files()
        seen: set[str] = set()
        pending = ["runner", "mcp_server"]
        while pending:
            name = pending.pop()
            if name in seen:
                continue
            seen.add(name)
            pending.extend(_local_imports(HERE / f"{name}.py") - seen)
        missing = sorted(f"{name}.py" for name in seen if f"{name}.py" not in copied)
        self.assertEqual(missing, [], f"Dockerfile thiếu COPY: {missing}")

    def test_analyst_package_and_its_imports_are_copied(self):
        copied = _copied_files()
        modules = sorted(
            path for path in (HERE / "analyst").glob("*.py")
            if not path.name.startswith("test_")
        )
        missing = [f"analyst/{path.name}" for path in modules
                   if f"analyst/{path.name}" not in copied]
        for path in modules:
            missing.extend(
                f"{name}.py" for name in sorted(_local_imports(path))
                if f"{name}.py" not in copied
            )
        self.assertEqual(sorted(set(missing)), [], f"Dockerfile thiếu COPY: {missing}")


if __name__ == "__main__":
    unittest.main()
