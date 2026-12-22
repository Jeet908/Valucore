"""
formula_checker.py
FormulaChecker scans an Excel workbook for formula errors.
"""
import re
from dataclasses import dataclass, field
from typing import List, Tuple
import openpyxl
from openpyxl.formula.tokenizer import Token, Tokenizer


@dataclass
class FormulaCheckResult:
    error_cells: List[Tuple[str, str, str]] = field(default_factory=list)
    has_errors: bool = False
    total_formulas_scanned: int = 0


class FormulaChecker:
    ERROR_TOKENS = ["#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!", "#SPILL!", "#CALC!"]
    _SHEET_REF_RE = re.compile(r"'([^']+)'!")

    _CELL_REF_RE = re.compile(
        r"^(?:(?:'[^']+'|[A-Za-z_][\w.]*)!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?$")

    def __init__(self):
        pass

    @classmethod
    def _unknown_names(cls, formula: str, defined: set) -> List[str]:
        operands = [t.value for t in Tokenizer(formula).items if t.type == Token.OPERAND and t.subtype == Token.RANGE]
        return [name for name in operands if name not in defined and not cls._CELL_REF_RE.match(name)]

    def scan(self, xlsx_path: str) -> FormulaCheckResult:
        """
        Scans xlsx_path for broken formula patterns, missing cross-sheet references,
        disallowed formulas in 08_Raw_Data, and cached evaluation error tokens.
        """
        wb = openpyxl.load_workbook(xlsx_path, data_only=False)
        wb_eval = openpyxl.load_workbook(xlsx_path, data_only=True)
        error_cells: List[Tuple[str, str, str]] = []
        seen_coords = set()
        total_formulas = 0

        try:
            valid_sheets = set(wb.sheetnames)
            for sheetname in wb.sheetnames:
                ws = wb[sheetname]
                for row in ws.iter_rows():
                    for cell in row:
                        val = cell.value
                        if cell.data_type == "f" and isinstance(val, str):
                            total_formulas += 1
                            if sheetname == "08_Raw_Data":
                                key = (sheetname, cell.coordinate)
                                if key not in seen_coords:
                                    error_cells.append((sheetname, cell.coordinate, val))
                                    seen_coords.add(key)
                                continue
                            # Check missing cross-sheet references
                            for ref_sheet in self._SHEET_REF_RE.findall(val):
                                if ref_sheet not in valid_sheets:
                                    key = (sheetname, cell.coordinate)
                                    if key not in seen_coords:
                                        error_cells.append((sheetname, cell.coordinate, val))
                                        seen_coords.add(key)
                                    break
                            # Words that are not cells, such as =Revenue-COGS, stop Excel opening the file
                            if self._unknown_names(val, set(wb.defined_names)):
                                key = (sheetname, cell.coordinate)
                                if key not in seen_coords:
                                    error_cells.append((sheetname, cell.coordinate, val))
                                    seen_coords.add(key)
                            # Check literal error tokens (ignore safe IFERROR/ISERROR fallbacks)
                            upper_val = val.upper()
                            if "IFERROR" not in upper_val and "ISERROR" not in upper_val:
                                for err in self.ERROR_TOKENS:
                                    if err in val:
                                        key = (sheetname, cell.coordinate)
                                        if key not in seen_coords:
                                            error_cells.append((sheetname, cell.coordinate, val))
                                            seen_coords.add(key)
                                        break
                        elif isinstance(val, str) and val in self.ERROR_TOKENS:
                            key = (sheetname, cell.coordinate)
                            if key not in seen_coords:
                                error_cells.append((sheetname, cell.coordinate, val))
                                seen_coords.add(key)

            for sheetname in wb_eval.sheetnames:
                ws_eval = wb_eval[sheetname]
                for row in ws_eval.iter_rows():
                    for cell in row:
                        val = cell.value
                        if isinstance(val, str) and val in self.ERROR_TOKENS:
                            key = (sheetname, cell.coordinate)
                            if key not in seen_coords:
                                error_cells.append((sheetname, cell.coordinate, val))
                                seen_coords.add(key)
        finally:
            wb.close()
            wb_eval.close()

        return FormulaCheckResult(
            error_cells=error_cells,
            has_errors=len(error_cells) > 0,
            total_formulas_scanned=total_formulas,
        )
