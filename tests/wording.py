"""Finds words that claim an audit, a certification or a check nobody did, in anything a reader can see."""
from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from html.parser import HTMLParser
from pathlib import Path

ALLOWED = re.compile(
    r"not an audit|no auditor has examined|not audited|audit trail|audit logs?\b"
    r"|audited balance sheet|audit committee|certified by a professional"  # what the law asks of the client
    r"|audit\(or\)\?",  # the pattern that finds a company's audit fees
    re.I,
)
CLAIMS = re.compile(
    r"(?<![\w/.\-:])audit\w*(?![\w/:]|\.\w)"  # the word itself, not a name in the code
    r"|\bofficial\w*|\bcertifi(?:ed|cation)\b|\battest\w*|\bguardrails?\b|\bquant reviewer\b"
    r"|\bimmutable (?:audit|ledger|\d-stage)|\bcryptographically verified\b"
    r"|\b100% verified\b|\bverified (?:ready|under|by)\b|\bbig[- ]?4 (?:verif|crypto|provenance)\w*|\bperfect\w*"
    r"|\bproof of where\b|\b(?:each|every) figure (?:\w+ ){0,6}is traced\b",
    re.I,
)
IN_A_REPORT = re.compile(CLAIMS.pattern + r"|\bzero-touch\b|\b6/6\b", re.I)
RESULTS_TYPED_IN = re.compile(
    r"\b6/6\b|\b(?:6|six)[- ](?:gate|invariant|structural)\w*|\b0\.0{2,}e\+00\b"
    r"|\b0\.00 (?:variance|err\w*|discrepancy|plug\w*)\b", re.I)
SEEN_ATTRIBUTES = {"title", "placeholder", "aria-label", "alt", "content"}


def found(pattern: re.Pattern[str], text: str) -> list[str]:
    """Each match with the words around it, so a failure says where to look."""
    rest = ALLOWED.sub(" ", re.sub(r"\s+", " ", text))
    return [rest[max(0, m.start() - 30): m.end() + 30].strip() for m in pattern.finditer(rest)]


class _Visible(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._skip += tag in ("script", "style")
        self.parts += [value for name, value in attrs if name in SEEN_ATTRIBUTES and value]

    def handle_endtag(self, tag: str) -> None:
        self._skip -= tag in ("script", "style")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def page_text(html: str) -> str:
    """The words a visitor can read, with tooltips and the description search engines show."""
    page = _Visible()
    page.feed(html)
    return " | ".join([*page.parts, *re.findall(r'"description": "([^"]*)"', html)])


def script_text(script: str) -> str:
    """The phrases in a page script: quoted text with a space in it."""
    script = re.sub(r"^\s*//.*$", "", script, flags=re.M)
    quoted = re.findall(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"|`((?:[^`\\]|\\.)*)`", script)
    phrases = (page_text(re.sub(r"\$\{[^}]*\}", " ", "".join(parts))) for parts in quoted)
    return " | ".join(phrase for phrase in phrases if " " in phrase.strip())


def python_text(source: str) -> str:
    """The phrases in a Python file, leaving out its docstrings and comments."""
    tree = ast.parse(source)
    docs = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)}
    phrases = (node.value for node in ast.walk(tree)
               if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs)
    return " | ".join(re.sub(r'class="[^"]*"', "", phrase) for phrase in phrases if " " in phrase.strip())


def file_text(path: Path) -> str:
    source = path.read_text(encoding="utf-8")
    return {".html": page_text, ".js": script_text, ".py": python_text}.get(path.suffix, str)(source)


def slide_text(slide) -> str:
    """Everything written on a slide, tables included."""
    boxes = [shape.text_frame.text for shape in slide.shapes if shape.has_text_frame]
    cells = [cell.text for shape in slide.shapes if shape.has_table for cell in shape.table.iter_cells()]
    return "\n".join([*boxes, *cells])


def _pdf(path: str) -> str:
    import fitz

    with fitz.open(path) as pages:
        return " ".join(page.get_text() for page in pages)


def _slides(path: str) -> str:
    from pptx import Presentation

    return " ".join(slide_text(slide) for slide in Presentation(path).slides)


def _workbook(path: str) -> str:
    import openpyxl

    book = openpyxl.load_workbook(path)
    tabs = [name.replace("_", " ") for name in book.sheetnames]
    cells = [str(cell.value) for sheet in book for row in sheet.iter_rows() for cell in row if cell.value is not None]
    return " | ".join([*tabs, *cells, str(book.properties.keywords or "")])


def _data(path: str) -> str:
    """The values in a data file, without the names of its fields."""
    return re.sub(r'"\w+":', " ", Path(path).read_text(encoding="utf-8"))


def _page(path: str) -> str:
    return page_text(Path(path).read_text(encoding="utf-8"))


def pack_texts(files: Mapping[str, str]) -> dict[str, str]:
    """The words in each file of a report pack, with the name the reader sees on it."""
    readers = {".pdf": _pdf, ".pptx": _slides, ".xlsx": _workbook, ".html": _page, ".json": _data}
    opened = {key: Path(path) for key, path in files.items() if Path(path).suffix != ".zip"}
    return {key: f"{path.stem.replace('_', ' ')} | "
                 f"{readers.get(path.suffix, lambda name: Path(name).read_text(encoding='utf-8'))(str(path))}"
            for key, path in opened.items()}
