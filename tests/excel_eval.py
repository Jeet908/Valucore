"""Recalculates the workbooks we generate, so tests can check them without Microsoft Excel.

Covers only the functions those workbooks use, and fails on anything else.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

import openpyxl
from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.utils import range_boundaries


def _flat(args) -> List[float]:
    values: List[Any] = []
    for a in args:
        values.extend(_flat(a) if isinstance(a, list) else [a])
    return [v for v in values if isinstance(v, (int, float))]


FUNCTIONS = {
    "SUM": lambda *a: sum(_flat(a)),
    "AVERAGE": lambda *a: sum(_flat(a)) / len(_flat(a)),
    "MAX": lambda *a: max(_flat(a)),
    "MIN": lambda *a: min(_flat(a)),
    "ROUND": lambda x, n: round(x, int(n)),
    "NPV": lambda rate, *a: sum(v / (1 + rate) ** i for i, v in enumerate(_flat(a), start=1)),
}


class Recalculated:
    """Values of a workbook after recalculation: `book.value("Sheet", "B4")`."""

    def __init__(self, path: str, changes: Dict[Tuple[str, str], Any] | None = None) -> None:
        self.book = openpyxl.load_workbook(path)
        for (sheet, ref), value in (changes or {}).items():
            self.book[sheet][ref].value = value
        self._done: Dict[Tuple[str, str], Any] = {}

    def value(self, sheet: str, ref: str) -> Any:
        key = (sheet, ref.replace("$", ""))
        if key not in self._done:
            cell = self.book[sheet][key[1]]
            self._done[key] = self._calculate(sheet, cell.value) if cell.data_type == "f" else cell.value
        return self._done[key]

    def calculate_all(self) -> int:
        """Every formula in the book; raises if one cannot be calculated."""
        cells = [(ws.title, c.coordinate) for ws in self.book for row in ws.iter_rows() for c in row if c.data_type == "f"]
        for sheet, ref in cells:
            self.value(sheet, ref)
        return len(cells)

    def _ref(self, sheet: str, text: str) -> Any:
        if "!" in text:
            sheet, text = text.rsplit("!", 1)
            sheet = sheet.strip("'")
        if ":" not in text:
            value = self.value(sheet, text)
            return 0 if value is None else value
        left, top, right, bottom = range_boundaries(text.replace("$", ""))
        return [self.value(sheet, self.book[sheet].cell(r, c).coordinate)
                for r in range(top, bottom + 1) for c in range(left, right + 1)]

    def _calculate(self, sheet: str, formula: str) -> Any:
        parts: List[str] = []
        for token in Tokenizer(formula).items:
            text = token.value
            if token.type == Token.FUNC and token.subtype == Token.OPEN:
                name = text[:-1].upper()
                # IF and CHOOSE only calculate the branch they return, as Excel does.
                parts.append({"IF": "_if(lambda: (", "CHOOSE": "_choose(lambda: ("}.get(name, f"F[{name!r}](lambda: ("))
            elif token.type == Token.FUNC:
                parts.append("))")
            elif token.type == Token.SEP:
                parts.append("), lambda: (")
            elif token.type == Token.OPERAND and token.subtype == Token.RANGE:
                assert re.search(r"\d", text), f"{text} is not a cell, in {formula}"
                parts.append(f"ref({text!r})")
            elif token.type == Token.OPERAND and token.subtype == Token.TEXT:
                parts.append(repr(text.strip('"')))
            elif token.type == Token.OP_IN:
                parts.append({"^": "**", "=": "==", "<>": "!="}.get(text, text))
            elif token.type != Token.WSPACE:
                parts.append(text)
        scope = {
            "F": {k: (lambda f: lambda *a: f(*(x() for x in a)))(f) for k, f in FUNCTIONS.items()},
            "_if": lambda test, yes, no: yes() if test() else no(),
            "_choose": lambda index, *options: options[int(index()) - 1](),
            "ref": lambda text: self._ref(sheet, text),
            "__builtins__": {},
        }
        return eval("".join(parts), scope)  # nosec B307 - formulas from workbooks this test run wrote
