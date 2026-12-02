"""Conservative, static-only Python and JavaScript/TypeScript structure extraction."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field

from .discovery import SourceFile


@dataclass
class Symbol:
    name: str
    qualified_name: str
    kind: str
    start: int
    end: int
    parent: str | None = None


@dataclass
class Import:
    specifier: str
    start: int
    end: int
    kind: str
    dynamic: bool = False
    member_name: str | None = None


@dataclass
class Analysis:
    source: SourceFile
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[Import] = field(default_factory=list)
    diagnostic: str | None = None


def _line_starts(text: str) -> list[int]:
    starts = [0]
    for match in re.finditer("\n", text):
        starts.append(match.end())
    return starts


def _ast_offset(node: ast.AST, starts: list[int]) -> tuple[int, int]:
    start_line = max(0, getattr(node, "lineno", 1) - 1)
    end_line = max(start_line, getattr(node, "end_lineno", start_line + 1) - 1)
    start_byte = starts[start_line] + getattr(node, "col_offset", 0)
    end_byte = starts[end_line] + getattr(node, "end_col_offset", 0)
    return start_byte, max(start_byte, end_byte)


def analyze_python(source: SourceFile) -> Analysis:
    try:
        text = source.content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return Analysis(source, diagnostic="unsupported_encoding")
    try:
        tree = ast.parse(text, filename=source.relative_path, type_comments=True)
    except (SyntaxError, ValueError) as exc:
        return Analysis(source, diagnostic=f"syntax_error:{getattr(exc, 'lineno', 0)}")
    starts = [len(text[:start].encode("utf-8")) for start in _line_starts(text)]
    bom_bytes = 3 if source.content.startswith(b"\xef\xbb\xbf") else 0
    out = Analysis(source)
    module_name = source.relative_path.rsplit(".", 1)[0].replace("/", ".")

    class Visitor(ast.NodeVisitor):
        stack: list[tuple[str, str]]

        def __init__(self) -> None:
            self.stack = []

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            self._definition(node, "class")

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self._definition(node, "function")

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self._definition(node, "function")

        def visit_Assign(self, node: ast.Assign) -> None:
            if not self.stack:
                start, end = _ast_offset(node, starts)
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        kind = "constant" if target.id.isupper() else "variable"
                        qname = f"{module_name}.{target.id}"
                        out.symbols.append(Symbol(target.id, qname, kind, start + bom_bytes, end + bom_bytes))

        def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
            if not self.stack and isinstance(node.target, ast.Name):
                start, end = _ast_offset(node, starts)
                kind = "constant" if node.target.id.isupper() else "variable"
                qname = f"{module_name}.{node.target.id}"
                out.symbols.append(Symbol(node.target.id, qname, kind, start + bom_bytes, end + bom_bytes))

        def _definition(self, node: ast.AST, kind: str) -> None:
            name = getattr(node, "name")
            qualified = ".".join([part for part in [module_name, *(p[0] for p in self.stack), name] if part])
            start, end = _ast_offset(node, starts)
            parent = self.stack[-1][1] if self.stack else None
            out.symbols.append(Symbol(name, qualified, kind, start + bom_bytes, end + bom_bytes, parent))
            self.stack.append((name, qualified))
            for child in getattr(node, "body", []):
                self.visit(child)
            self.stack.pop()

        def visit_Import(self, node: ast.Import) -> None:
            start, end = _ast_offset(node, starts)
            for alias in node.names:
                out.imports.append(Import(alias.name, start + bom_bytes, end + bom_bytes, "import"))

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            start, end = _ast_offset(node, starts)
            dots = "." * node.level
            specifier = dots + (node.module or "")
            if node.names and node.names[0].name != "*":
                for alias in node.names:
                    out.imports.append(Import(specifier, start + bom_bytes, end + bom_bytes, "import", False, alias.name))
            else:
                out.imports.append(Import(specifier, start + bom_bytes, end + bom_bytes, "import"))

    Visitor().visit(tree)
    out.symbols.sort(key=lambda s: (s.start, s.end, s.qualified_name))
    return out


_JS_TOKEN = re.compile(
    r"(?P<ws>\s+)|(?P<line>//[^\n]*)|(?P<block>/\*[\s\S]*?\*/)|"
    r"(?P<string>'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\")|"
    r"(?P<template>`(?:\\.|[^`\\])*`)|(?P<identifier>[A-Za-z_$][\w$]*)|(?P<punct>.)"
)


@dataclass
class Token:
    value: str
    kind: str
    start: int
    end: int


def _tokens(text: str) -> list[Token]:
    return [Token(m.group(), m.lastgroup or "punct", m.start(), m.end()) for m in _JS_TOKEN.finditer(text)
            if (m.lastgroup or "") not in {"ws", "line", "block"}]


def analyze_js(source: SourceFile) -> Analysis:
    try:
        text = source.content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return Analysis(source, diagnostic="unsupported_encoding")
    toks = _tokens(text)
    out = Analysis(source)
    significant = toks
    module_name = source.relative_path.rsplit(".", 1)[0].replace("/", ".")
    declaration_words = {"function": "function", "class": "class", "interface": "interface", "type": "type", "enum": "enum"}
    depth = 0
    i = 0
    while i < len(significant):
        tok = significant[i]
        if tok.value == "{":
            depth += 1
        elif tok.value == "}":
            depth = max(0, depth - 1)
        if tok.value == "import":
            # Static imports only: `import ... from "x"` and `import "x"`.
            end_i = i + 1
            while end_i < len(significant) and significant[end_i].value not in {";", "import", "export"}:
                if significant[end_i].kind == "string" and (end_i == i + 1 or any(t.value == "from" for t in significant[i + 1:end_i])):
                    spec = significant[end_i].value[1:-1]
                    out.imports.append(Import(spec, tok.start, significant[end_i].end, "import"))
                    break
                if significant[end_i].value == "(" and end_i == i + 1:
                    if end_i + 1 < len(significant) and significant[end_i + 1].kind == "string":
                        string = significant[end_i + 1]
                        out.imports.append(Import(string.value[1:-1], tok.start, string.end, "import", True))
                    break
                end_i += 1
        if tok.value in declaration_words and i + 1 < len(significant) and significant[i + 1].kind == "identifier":
            name = significant[i + 1]
            if depth == 0:
                qname = f"{module_name}.{name.value}"
                out.symbols.append(Symbol(name.value, qname, declaration_words[tok.value], tok.start, name.end))
        if tok.value in {"const", "let", "var"} and i + 1 < len(significant) and significant[i + 1].kind == "identifier" and depth == 0:
            name = significant[i + 1]
            next_values = [t.value for t in significant[i + 2:i + 12]]
            kind = "function" if ("function" in next_values or "=>" in next_values) else "variable"
            qname = f"{module_name}.{name.value}"
            out.symbols.append(Symbol(name.value, qname, kind, tok.start, name.end))
        i += 1
    # Deduplicate overlapping recognizers while preserving source positions.
    unique: dict[tuple[str, int, int], Symbol] = {}
    for sym in out.symbols:
        unique[(sym.qualified_name, sym.start, sym.end)] = sym
    out.symbols = sorted(unique.values(), key=lambda s: (s.start, s.end, s.qualified_name))
    bom_bytes = 3 if source.content.startswith(b"\xef\xbb\xbf") else 0
    char_to_byte = [bom_bytes]
    total = bom_bytes
    for char in text:
        total += len(char.encode("utf-8"))
        char_to_byte.append(total)
    for symbol in out.symbols:
        symbol.start = char_to_byte[min(symbol.start, len(text))]
        symbol.end = char_to_byte[min(symbol.end, len(text))]
    for occurrence in out.imports:
        occurrence.start = char_to_byte[min(occurrence.start, len(text))]
        occurrence.end = char_to_byte[min(occurrence.end, len(text))]
    return out


def analyze(source: SourceFile) -> Analysis:
    return analyze_python(source) if source.language == "python" else analyze_js(source)
