"""Enforce Python module layer boundaries and forbid circular dependencies.

Uses stdlib `ast` over all production modules under `server/` (pruning `.venv`,
`tests`, `migrations`, caches, and static uploads so discovery stays instant).
"""

import ast
import os
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]

PRUNED_DIRS = {
    ".git",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "dist",
    "migrations",
    "tests",
    "uploads",
}

ALLOWED_LAYER_DEPS: dict[str, set[str]] = {
    "main": {"api", "service", "config", "dtos"},
    "api": {"service", "config", "dtos"},
    "service": {"model", "config", "dtos"},
    "model": {"config", "dtos"},
    "dtos": {"config"},
    "config": set(),
    "vulture_whitelist": set(),
}


@dataclass(frozen=True)
class ImportEdge:
    source: str
    lineno: int
    target: str


def _discover_modules(root: Path) -> dict[str, Path]:
    modules: dict[str, Path] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in PRUNED_DIRS and not d.startswith("."))
        for filename in sorted(filenames):
            if not filename.endswith(".py"):
                continue
            path = Path(dirpath) / filename
            rel = path.relative_to(root).with_suffix("")
            parts = list(rel.parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            if not parts:
                continue
            modules[".".join(parts)] = path
    return modules


def _is_type_checking_guard(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


class _RuntimeImportVisitor(ast.NodeVisitor):
    """Collect import nodes everywhere except inside `if TYPE_CHECKING:` blocks."""

    def __init__(self) -> None:
        self.nodes: list[ast.Import | ast.ImportFrom] = []

    def visit_If(self, node: ast.If) -> None:
        if _is_type_checking_guard(node.test):
            for stmt in node.orelse:
                self.visit(stmt)
            return
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        self.nodes.append(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.nodes.append(node)


def _resolve_target(candidate: str, known_modules: set[str]) -> str | None:
    target = candidate
    while target:
        if target in known_modules:
            return target
        target = target.rsplit(".", 1)[0] if "." in target else ""
    return None


def _collect_edges(modules: dict[str, Path]) -> list[ImportEdge]:
    known = set(modules)
    edges: list[ImportEdge] = []

    for mod, path in sorted(modules.items()):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        visitor = _RuntimeImportVisitor()
        visitor.visit(tree)

        pkg = mod if path.name == "__init__.py" else (mod.rsplit(".", 1)[0] if "." in mod else "")

        for node in visitor.nodes:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    target = _resolve_target(alias.name, known)
                    if target and target != mod:
                        edges.append(ImportEdge(source=mod, lineno=node.lineno, target=target))
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base_parts = pkg.split(".") if pkg else []
                    up = node.level - 1
                    if up:
                        base_parts = base_parts[:-up]
                    if node.module:
                        base_parts.extend(node.module.split("."))
                    base = ".".join(base_parts)
                else:
                    base = node.module or ""

                for alias in node.names:
                    candidate = f"{base}.{alias.name}" if base and alias.name != "*" else base
                    target = _resolve_target(candidate, known) or _resolve_target(base, known)
                    if target and target != mod:
                        edges.append(ImportEdge(source=mod, lineno=node.lineno, target=target))

    return edges


def _layer_of(module_name: str) -> str:
    return module_name.split(".", 1)[0]


def _find_sccs(nodes: set[str], adjacency: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index
        indices[v] = lowlink[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)

        for w in sorted(adjacency.get(v, ())):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])

        if lowlink[v] == indices[v]:
            scc: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                scc.append(w)
                if w == v:
                    break
            if len(scc) > 1:
                sccs.append(sorted(scc))

    for node in sorted(nodes):
        if node not in indices:
            strongconnect(node)

    return sccs


def test_layer_boundaries():
    modules = _discover_modules(SERVER_ROOT)
    unknown_layers = sorted({_layer_of(m) for m in modules} - set(ALLOWED_LAYER_DEPS))
    assert not unknown_layers, (
        f"Uncategorized top-level server module(s) {unknown_layers}; add them to ALLOWED_LAYER_DEPS."
    )

    edges = _collect_edges(modules)
    violations: list[str] = []
    for edge in edges:
        src_layer = _layer_of(edge.source)
        dst_layer = _layer_of(edge.target)
        if src_layer == dst_layer:
            continue
        if dst_layer not in ALLOWED_LAYER_DEPS[src_layer]:
            violations.append(
                f"  {edge.source}:{edge.lineno} -> {edge.target} (layer '{src_layer}' cannot depend on '{dst_layer}')"
            )

    assert not violations, "Module boundary violations detected:\n" + "\n".join(violations)


def test_no_circular_dependencies():
    modules = _discover_modules(SERVER_ROOT)
    edges = _collect_edges(modules)

    adjacency: dict[str, set[str]] = defaultdict(set)
    edge_lines: dict[tuple[str, str], list[int]] = defaultdict(list)
    for edge in edges:
        adjacency[edge.source].add(edge.target)
        edge_lines[(edge.source, edge.target)].append(edge.lineno)

    sccs = _find_sccs(set(modules), adjacency)
    if not sccs:
        return

    lines: list[str] = ["Circular dependencies detected:"]
    for idx, scc in enumerate(sccs, start=1):
        scc_set = set(scc)
        lines.append(f"  Cycle group #{idx}: {' <-> '.join(scc)}")
        for src in scc:
            for dst in sorted(adjacency[src] & scc_set):
                line_list = ", ".join(str(n) for n in sorted(set(edge_lines[(src, dst)])))
                lines.append(f"    {src}:{line_list} -> {dst}")

    raise AssertionError("\n".join(lines))


def test_no_cross_file_private_imports():
    """A leading underscore means file-local; promote shared helpers to public names."""
    modules = _discover_modules(SERVER_ROOT)
    known = set(modules)
    violations: list[str] = []

    for mod, path in sorted(modules.items()):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                target = _resolve_target(node.module, known)
                if not target or target == mod:
                    continue
                for alias in node.names:
                    if alias.name.startswith("_") and alias.name != "*":
                        violations.append(f"  {mod}:{node.lineno} imports private {target}.{alias.name}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if "._" in alias.name:
                        violations.append(f"  {mod}:{node.lineno} imports private {alias.name}")

    assert not violations, "Private helpers may not be imported across modules:\n" + "\n".join(violations)


def test_production_modules_stay_small():
    """A module should have one reason to change; 250 lines is the hard ceiling."""
    too_big = sorted(
        (lines, mod)
        for mod, path in _discover_modules(SERVER_ROOT).items()
        if (lines := len(path.read_text(encoding="utf-8").splitlines())) > 250
    )
    assert not too_big, f"Modules over 250 lines; split by responsibility: {too_big}"


def test_no_init_files():
    """Python 3 namespace packages need no __init__.py; no re-export barrels either."""
    init_files = sorted(
        str(path.relative_to(SERVER_ROOT))
        for path in SERVER_ROOT.rglob("__init__.py")
        if not PRUNED_DIRS.intersection(path.parts)
    )
    assert not init_files, f"Unnecessary __init__.py files: {init_files}"
