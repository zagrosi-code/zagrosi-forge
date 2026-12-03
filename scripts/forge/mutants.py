"""Built-in Python mutants for changed lines: operator, constant, condition and return swaps.

Edits are made in the source text at AST and token positions, so formatting and line
numbers survive. Listing mutants is cheap; `build` makes one mutated file and reports
whether it still compiles.
"""

from __future__ import annotations

import ast
import bisect
import io
import re
import tokenize

COMPARE: dict[type[ast.cmpop], str] = {ast.Lt: "<=", ast.LtE: "<", ast.Gt: ">=", ast.GtE: ">", ast.Eq: "!=", ast.NotEq: "==",
           ast.Is: "is not", ast.IsNot: "is", ast.In: "not in", ast.NotIn: "in"}
ARITHMETIC: dict[type[ast.operator], str] = {ast.Add: "-", ast.Sub: "+", ast.Mult: "/", ast.Div: "*", ast.FloorDiv: "/", ast.Mod: "//"}
OPERATOR_WORDS = {"<", "<=", ">", ">=", "==", "!=", "is", "not", "in", "+", "-", "*", "/", "//", "%", "and", "or"}
SMALL_INTEGER = 1024
LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z")
BREAK = re.compile(r"\r\n|\r|\n")
NOT_KEYWORD = re.compile(r"not[ \t]*")


def split_lines(text: str, *, keepends: bool = False) -> list[str]:
    """Lines broken only at \\n, \\r\\n or \\r, as Python's parser counts them; str.splitlines also breaks at \\f."""
    lines = LINE.findall(text)
    return lines if keepends else [line.rstrip("\r\n") for line in lines]


class _Source:
    def __init__(self, text: str):
        self.text = text
        self.lines = split_lines(text, keepends=True)
        self.starts = [0]
        for line in self.lines:
            self.starts.append(self.starts[-1] + len(line))
        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
        except tokenize.TokenError as exc:
            raise SyntaxError(str(exc)) from exc
        self.tokens = [(self.offset(*token.start, chars=True), self.offset(*token.end, chars=True))
                       for token in tokens if token.string in OPERATOR_WORDS]
        self.token_starts = [start for start, _ in self.tokens]

    def offset(self, line: int, column: int, *, chars: bool = False) -> int:
        """Absolute character offset; AST columns count UTF-8 bytes, token columns count characters."""
        if line > len(self.lines):
            return len(self.text)
        if not chars:
            column = len(self.lines[line - 1].encode()[:column].decode(errors="ignore"))
        return self.starts[line - 1] + column

    def span(self, node: ast.expr) -> tuple[int, int]:
        end_line = node.lineno if node.end_lineno is None else node.end_lineno
        end_column = node.col_offset if node.end_col_offset is None else node.end_col_offset
        return self.offset(node.lineno, node.col_offset), self.offset(end_line, end_column)

    def line(self, offset: int) -> int:
        return min(bisect.bisect_right(self.starts, offset), len(self.lines))

    def operator(self, left: ast.expr, right: ast.expr) -> tuple[int, int] | None:
        """Span of the operator tokens between two operands, ignoring brackets."""
        low, high = self.span(left)[1], self.span(right)[0]
        found = []
        for start, end in self.tokens[bisect.bisect_left(self.token_starts, low):]:
            if end > high:
                break
            found.append((start, end))
        return (found[0][0], found[-1][1]) if found else None


def _main_guard(test: ast.AST) -> bool:
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq)):
        return False
    sides = (test.left, test.comparators[0])
    return (any(isinstance(side, ast.Name) and side.id == "__name__" for side in sides)
            and any(isinstance(side, ast.Constant) and side.value == "__main__" for side in sides))


def _skipped(tree: ast.AST) -> set[int]:
    """Nodes whose mutants mislead: f-string parts (unreliable spans), annotations (equivalent mutants)
    and `__name__ == "__main__"` guards (flipping one runs a script on import)."""
    roots: list[ast.AST] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            roots.append(node)
        elif isinstance(node, ast.arg) and node.annotation:
            roots.append(node.annotation)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns:
            roots.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            roots.append(node.annotation)
        elif isinstance(node, ast.If) and _main_guard(node.test):
            roots.append(node.test)
    return {id(child) for root in roots for child in ast.walk(root)}


def _edits(source: _Source, tree: ast.AST):
    """(start, end, replacement, operator) edits outside the skipped nodes."""
    skipped = _skipped(tree)
    for node in ast.walk(tree):
        if id(node) in skipped:
            continue
        if isinstance(node, ast.Compare):
            for index, operator in enumerate(node.ops):
                left = node.left if index == 0 else node.comparators[index - 1]
                if span := source.operator(left, node.comparators[index]):
                    yield *span, COMPARE[type(operator)], "compare"
        elif isinstance(node, ast.BinOp) and type(node.op) in ARITHMETIC:
            if span := source.operator(node.left, node.right):
                yield *span, ARITHMETIC[type(node.op)], "arithmetic"
        elif isinstance(node, ast.BoolOp):
            replacement = "or" if isinstance(node.op, ast.And) else "and"
            for left, right in zip(node.values, node.values[1:]):
                if span := source.operator(left, right):
                    yield *span, replacement, "boolean"
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            start = source.span(node)[0]
            if keyword := NOT_KEYWORD.match(source.text, start):
                yield start, keyword.end(), "", "not"
        elif isinstance(node, ast.Constant) and type(node.value) is bool:
            yield *source.span(node), str(not node.value), "constant"
        elif isinstance(node, ast.Constant) and type(node.value) is int and abs(node.value) <= SMALL_INTEGER:
            yield *source.span(node), str(node.value + 1), "constant"
        elif isinstance(node, (ast.If, ast.While)) and id(node.test) not in skipped:
            start, end = source.span(node.test)
            yield start, end, f"not ({source.text[start:end]})", "condition"
        elif isinstance(node, ast.Return) and node.value is not None and not (
                isinstance(node.value, ast.Constant) and node.value.value is None):
            yield *source.span(node.value), "None", "return"


def mutants(text: str, lines: set[int]) -> list[dict]:
    """Mutants that touch one of the given 1-based lines, in source order, before any is built.

    Each carries the review-map fields line, end_line, operator, description and the original
    text of those lines; `edit` holds the (start, end, replacement) that `build` applies.
    Raises SyntaxError when the text does not parse with this interpreter.
    """
    tree = ast.parse(text)
    source = _Source(text)
    current = split_lines(text)
    results = []
    for start, end, replacement, operator in sorted(set(_edits(source, tree))):
        line, end_line = source.line(start), source.line(max(start, end - 1))
        if lines.intersection(range(line, end_line + 1)):
            results.append({"line": line, "end_line": end_line, "operator": operator,
                            "description": "negate condition" if operator == "condition"
                            else f"{' '.join(text[start:end].split())[:60]} -> {replacement or '(removed)'}",
                            "original": "\n".join(current[line - 1:end_line]), "edit": (start, end, replacement)})
    return results


def build(text: str, mutant: dict) -> tuple[str, str, bool]:
    """The mutated file, the mutant's lines in it, and whether the file still compiles."""
    start, end, replacement = mutant["edit"]
    mutated = text[:start] + replacement + text[end:]
    try:
        compile(mutated, "<mutant>", "exec")
        compiles = True
    except (SyntaxError, ValueError, RecursionError):
        compiles = False
    shift = len(BREAK.findall(replacement)) - len(BREAK.findall(text[start:end]))
    return mutated, "\n".join(split_lines(mutated)[mutant["line"] - 1:mutant["end_line"] + shift]), compiles
