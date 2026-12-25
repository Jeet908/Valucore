"""
statements.py - Which tables of a file hold the accounts, and the one table they make together.

A workbook may open with a cover, a contents page or the notes, and have every statement on a sheet of its own. Each line is
read from the statement it belongs to: sales and costs from the statement of income, balances from the balance sheet. Other
tables, such as the highlights in another unit, the quarters or a second set of accounts, are never mixed with them.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Tuple

import pandas as pd

from financial_engine.core.fiscal_years import names_part_of_a_year, names_this_or_last_year, same_year, year_end
from src.ingestion.columns import SeveralAccounts, names_first, period_columns, reported_only, tidy
from src.ingestion.lines import Line
from src.ingestion.normalizer import ASSETS, OWED, fields_named, is_operating_cost, named_rows, pivot_trial_balance
from src.ingestion.units import naming_a_unit, stated_unit

_PROFITS = frozenset({"ebitda", "ebit", "pbt", "pat"})
_CHARGES = frozenset({"depreciation", "interest"})  # a cash flow statement gives them too
_INCOME = _PROFITS | _CHARGES | {"revenue", "other_income", "cogs", "gross_profit", "operating_costs", "tax"}
_BALANCES = ASSETS | OWED
_TOTALS = frozenset({"total_assets", "total_liab_equity"})
_FLOWS = frozenset({"cfo", "cfi", "cff"})

# Sheets that repeat, explain or plan what the statements say.
_SUPPORTING = (r"(?<![a-z])(?:notes?|schedules?(?!\W*iii)|annex(?:ure)?s?|ratios?|highlights?|key|summary|snapshot|dashboard|segments?|projections?"
               r"|projected|forecasts?|budget(?:ed)?|plan|assumptions?|inputs?|dcf|valuation|checks?|contents|index|cover)(?![a-z])")
_NAMES_A_SUPPORTING_SHEET = re.compile(_SUPPORTING, re.IGNORECASE)
_TITLES_A_SUPPORTING_TABLE = re.compile(rf"\W*{_SUPPORTING}|.*{_SUPPORTING}\W*$", re.IGNORECASE)
_NAMES_A_CONTENTS_PAGE = re.compile(r"\W*(?:table of )?(?:contents|index|toc)[\W\d]*", re.IGNORECASE)
_FEWEST_PAGES = 6  # fewer amounts may rise from line to line by chance
# What is left of a sheet's name without these tells one set of accounts from another: "Standalone BS", "Consolidated BS".
_STATEMENT_WORDS = frozenset("p l pl pnl profit loss bs balance sheet cf cash flow flows is income statement statements of and the to a c ac account "
                             "accounts trading financial position results operations fy".split())
_KINDS_OF_ACCOUNTS = re.compile(r"\b(?:standalone|consolidated)\b")
_TITLES_A_STATEMENT = re.compile(r"\b(?:balance sheet|profit (?:and|&) loss|p ?& ?l|(?:income|cash flow) statement|cash flows?$"
                                 r"|statement of (?!accounts?\b|significant\b)\w+)", re.IGNORECASE)


def titles_a_supporting_table(title: str) -> bool:
    """Whether a table with this title repeats, explains or plans what the statements say, such as "Notes to the accounts"."""
    return bool(_TITLES_A_SUPPORTING_TABLE.match(title))


def titles_a_statement(title: str) -> bool:
    return bool(_TITLES_A_STATEMENT.search(title))


@dataclass(frozen=True, eq=False)
class _Table:
    """A table of the file with its years, from the oldest on, and the fields its lines give."""

    frame: pd.DataFrame
    years: Tuple[str, ...]
    fields: FrozenSet[str]
    is_trial_balance: bool

    @cached_property
    def sheet(self) -> str:
        return self.frame.attrs.get("sheet", "")

    @cached_property
    def is_supporting(self) -> bool:
        titles = self.frame.attrs.get("titles", [])
        return bool(_NAMES_A_SUPPORTING_SHEET.search(self.sheet)) or any(map(titles_a_supporting_table, titles))

    @cached_property
    def is_for_part_of_a_year(self) -> bool:
        ends = [year_end(year) for year in self.years]
        said = any(map(names_part_of_a_year, [*self.years, *self.frame.attrs.get("titles", [])]))
        return said or (None not in ends and len(set(ends)) < len(ends))

    @cached_property
    def is_statement_of_income(self) -> bool:
        return not self.is_trial_balance and "revenue" in self.fields and not self.fields.isdisjoint(_PROFITS)

    @cached_property
    def is_balance_sheet(self) -> bool:
        found = self.fields & _BALANCES
        return not (self.is_trial_balance or found.isdisjoint(ASSETS) or found.isdisjoint(OWED)) and (len(found) > 3 or bool(found & _TOTALS))

    @cached_property
    def latest_year(self) -> int:
        return (year_end(self.years[-1]) if self.years else None) or 0

    @cached_property
    def set_of_accounts(self) -> FrozenSet[str]:
        said = {kind for title in self.frame.attrs.get("titles", []) for kind in _KINDS_OF_ACCOUNTS.findall(title.lower())}
        return (frozenset(re.findall("[a-z]+", self.sheet.lower())) - _STATEMENT_WORDS) | said


@dataclass(frozen=True)
class _Accounts:
    """The statements found in a file. The years are those of the main one, mostly the statement of income."""

    main: _Table
    balance: Optional[_Table] = None
    flows: Optional[_Table] = None
    others: Tuple[_Table, ...] = ()
    left_out: Optional[_Table] = None  # a cash flow statement for other years

    def giving(self, field: str) -> List[_Table]:
        """The tables that this field is read from. Costs may be spread over several, anything else comes from one."""
        if field in _BALANCES:
            # Without a balance sheet, the list of liabilities counts and not the details of some loans.
            places = [self.balance] if self.balance else sorted([self.main, *self.others], key=lambda table: -len(table.fields & _BALANCES))
        elif field not in _INCOME:
            places = [self.flows, self.main, self.balance]
        elif not self.main.is_statement_of_income:
            places = [self.main, *self.others]
        else:
            places = [self.main, self.flows, *self.others] if field in _CHARGES else [self.main]
        found = [table for table in places if table and field in table.fields]
        return found if field == "operating_costs" else found[:1]


def _fields_given(label: str) -> FrozenSet[str]:
    return fields_named(label) | (frozenset({"operating_costs"}) if is_operating_cost(label) else frozenset())


def _in_order(table: pd.DataFrame) -> pd.DataFrame:
    return reported_only(names_first(tidy(table)))


def _is_a_contents_page(frame: pd.DataFrame, rows: Sequence[Line]) -> bool:
    """Whether a table says so or has what looks like page numbers: whole, small and never lower than on the line before."""
    if any(map(_NAMES_A_CONTENTS_PAGE.fullmatch, [frame.attrs.get("sheet", ""), *frame.attrs.get("titles", [])])):
        return True
    pages = [amounts[0] or 0 for _, amounts in rows if len(amounts) == 1]
    return len(rows) == len(pages) >= _FEWEST_PAGES and pages == sorted(pages) and all(0 < page < 1000 and page % 1 == 0 for page in pages)


def _read(table: pd.DataFrame) -> _Table:
    frame = _in_order(table)
    lines = pivot_trial_balance(frame)
    years = period_columns(lines)
    rows = named_rows(lines, years)
    if _is_a_contents_page(frame, rows):
        return _Table(frame, (), frozenset(), is_trial_balance=False)
    fields = frozenset().union(*(_fields_given(label) for label, _ in rows))
    return _Table(frame, tuple(years), fields, is_trial_balance=lines is not frame)


def _main_statement(tables: Sequence[_Table]) -> Optional[_Table]:
    """The latest and fullest statement of income, or else what comes closest to one."""
    def standing(table: _Table) -> Tuple[bool, bool, int]:
        kind = 0 if table.is_statement_of_income else 1 if table.is_trial_balance else 2
        return table.is_supporting, table.is_for_part_of_a_year, kind

    with_sales = [table for table in tables if "revenue" in table.fields]
    if not with_sales:
        longest = max((table for table in tables if table.years), key=lambda table: len(table.frame), default=None)
        return next((table for table in tables if table.is_balance_sheet), longest)
    best = min(map(standing, with_sales))
    equals = [table for table in with_sales if standing(table) == best]
    latest = max(table.latest_year for table in equals)
    return max((table for table in equals if table.latest_year in (0, latest)), key=lambda table: len(table.fields & _INCOME))


def _know_their_order(years: Sequence[str]) -> bool:
    return all(year_end(year) is not None for year in years) or all(map(names_this_or_last_year, years))


def _columns_for(years: Sequence[str], table: _Table) -> Dict[str, str]:
    """The columns that a table has for these years. Years without one, or where it is not certain, are left out."""
    left = [column for column in table.years if column not in years]
    alike = {year: [year] if year in table.years else [column for column in left if same_year(year, column)] for year in years}
    times = Counter(column for columns in alike.values() for column in columns)
    found = {year: columns[0] for year, columns in alike.items() if len(columns) == 1 and times[columns[0]] == 1}
    if found or len(years) != len(table.years) or all(year_end(heading) is not None for heading in [*years, *table.years]):
        return found
    # "FY25" and "Current year", or the only column of each.
    in_order = len(years) == 1 or (_know_their_order(years) and _know_their_order(table.years))
    return dict(zip(years, table.years)) if in_order else {}


def _covers(table: _Table, main: _Table) -> bool:
    """Whether a table has a column for the latest year of the main one."""
    return bool(main.years) and main.years[-1] in _columns_for(main.years, table)


def _with_what_belongs_to(main: _Table, tables: Sequence[_Table]) -> _Accounts:
    """The balance sheet, the cash flows and the other tables that go with the main statement."""
    if main.is_trial_balance:
        return _Accounts(main)

    def standing(table: _Table) -> Tuple[bool, bool, bool, int]:
        return table.is_supporting, not _covers(table, main), table.set_of_accounts != main.set_of_accounts, -len(table.fields)

    balance = min((table for table in tables if table.is_balance_sheet), key=standing, default=None)
    flows = min((table for table in tables if len(table.fields & _FLOWS) > 1), key=standing, default=None)
    others = tuple(table for table in tables if table not in (main, balance, flows) and _covers(table, main) and not (
        table.is_supporting or table.is_for_part_of_a_year or table.is_trial_balance or table.is_statement_of_income or table.is_balance_sheet))
    if flows and not _covers(flows, main):
        return _Accounts(main, balance, None, others, left_out=flows)
    return _Accounts(main, balance, flows, others)


def _listed(names: Iterable[str]) -> str:
    """The names in quotation marks: "A", "B" and "C"."""
    *before, last = [f'"{name}"' for name in names]
    return f"{', '.join(before)} and {last}" if before else last


def _named(statement: str, table: _Table) -> str:
    return f'The {statement} "{table.sheet}"' if table.sheet else f"The {statement}"


def _texts(table: _Table) -> List[str]:
    cells = (cell for heading in table.frame.columns for cell in table.frame[heading] if isinstance(cell, str))
    return [*table.frame.attrs.get("banner_text", []), *table.frame.columns, *cells]


def _check(used: Iterable[_Table], accounts: _Accounts) -> None:
    """Refuses a balance sheet for other years than the statement of income, and statements in different units."""
    main, balance = accounts.main, accounts.balance
    if balance and "revenue" in main.fields and not _covers(balance, main):
        raise ValueError(f"{_named('balance sheet', balance)} has the columns {_listed(balance.years)}. {_named('statement of income', main)} "
                         f'ends with "{main.years[-1]}". Give both the same years in their headings.')
    units = {table: unit for table in used if (unit := stated_unit(_texts(table)))}
    if len(set(units.values())) > 1:
        given = ", ".join(f'"{table.sheet}" in {unit}' if table.sheet else unit for table, unit in units.items())
        raise ValueError(f"The statements give their amounts in different units: {given}. Upload accounts in one unit.")


def _read_from(accounts: _Accounts) -> Dict[_Table, FrozenSet[str]]:
    """The fields that are read from each table, in the order in which the lines are put together."""
    tables = dict.fromkeys(table for table in (accounts.main, *accounts.others, accounts.balance, accounts.flows) if table)
    giving = {field: accounts.giving(field) for table in tables for field in table.fields}
    read = {table: frozenset(field for field, places in giving.items() if table in places) for table in tables}
    # Without a statement of income, a line that is not known may be a cost on whatever sheet it stands.
    return {table: fields for table, fields in read.items() if fields or not accounts.main.is_statement_of_income}


def _lines_of(table: _Table, fields: FrozenSet[str], accounts: _Accounts) -> pd.DataFrame:
    """The lines that give these fields and those that are not known, in the columns of the main statement."""
    only_flows = table is accounts.flows and table not in (accounts.main, accounts.balance)

    def belongs(name: str) -> bool:
        given = _fields_given(name.lower().strip())
        return not given.isdisjoint(fields) or not (given or only_flows)

    names, columns = table.frame.columns[0], _columns_for(accounts.main.years, table)
    lines = table.frame[table.frame[names].fillna("").astype(str).map(belongs).astype(bool)]
    return lines[[names, *columns.values()]].set_axis([accounts.main.frame.columns[0], *columns], axis=1)


def _notes(used: Sequence[_Table], accounts: _Accounts, tables: Sequence[_Table]) -> List[str]:
    """What a reader must know about the tables that are left out."""
    main = accounts.main
    notes = [note for table in used for note in table.frame.attrs.get("notes", [])]
    if accounts.left_out:
        notes.append(f'{_named("cash flow statement", accounts.left_out)} is left out: it has no column for "{main.years[-1]}".')
    if any(table.is_statement_of_income and table.sheet != main.sheet and not (table.is_supporting or table.is_for_part_of_a_year) for table in tables):
        notes.append(f"The file has more than one statement of income. The figures come from {_listed(dict.fromkeys(table.sheet for table in used))}.")
    return list(dict.fromkeys(notes))


def _all_read(tables: Iterable[pd.DataFrame]) -> List[_Table]:
    """The tables that hold one set of accounts at most. Raises SeveralAccounts when the sales are in another one only."""
    found: List[_Table] = []
    refused: Optional[SeveralAccounts] = None
    for table in tables:
        try:
            found.append(_read(table))
        except SeveralAccounts as error:
            refused = refused or error
    if refused and not any("revenue" in table.fields for table in found):
        raise refused
    return found


def accounts_table(tables: Sequence[pd.DataFrame]) -> pd.DataFrame:
    """The accounts in these tables as one table: the names of its lines in the first column, and its reported years."""
    if len(tables) == 1:
        return _in_order(tables[0])
    found = _all_read(tables)
    main = _main_statement(found)
    if main is None:
        return pd.DataFrame()
    accounts = _with_what_belongs_to(main, found)
    read = _read_from(accounts)
    used = list(read)
    _check(used, accounts)
    table = pd.concat([_lines_of(table, fields, accounts) for table, fields in read.items()], ignore_index=True) if len(used) > 1 else main.frame.copy()
    banner = [text for each in used for text in [*each.frame.attrs.get("banner_text", []), *each.frame.columns]]
    if not naming_a_unit(text for each in used for text in _texts(each)):
        # Only the cover or the accounting policies may say it.
        banner += naming_a_unit(text for each in found if not each.fields for text in _texts(each))
    table.attrs = {"banner_text": banner, "notes": _notes(used, accounts, found)}
    return table
