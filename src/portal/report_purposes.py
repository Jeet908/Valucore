"""Purpose-specific wording for the Word valuation report.

Each purpose adds the points a valuer must confirm for that filing. The text names the
relevant rule and what it asks for in general terms; it is a checklist for a professional,
not legal advice, and every item is left for the valuer to tick and evidence.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ReportPurpose:
    key: str
    label: str
    title: str
    purpose_line: str
    standard_hint: str
    regulatory_points: tuple[str, ...]
    checklist: tuple[str, ...]


GENERAL = ReportPurpose(
    key="general",
    label="General valuation",
    title="Valuation Report",
    purpose_line="",
    standard_hint="e.g. ICAI Valuation Standards 2018 / IVS",
    regulatory_points=(),
    checklist=(
        "Purpose, valuation date and premise of value are stated",
        "Key assumptions reviewed and reasons recorded",
        "Source documents for the financial statements are on file",
    ),
)

RULE_11UA = ReportPurpose(
    key="rule_11ua",
    label="Income-tax: Rule 11UA",
    title="Valuation Report under Rule 11UA of the Income-tax Rules, 1962",
    purpose_line="Fair market value of unquoted equity shares under Rule 11UA of the Income-tax Rules, 1962",
    standard_hint="Rule 11UA, Income-tax Rules, 1962; ICAI Valuation Standards 2018",
    regulatory_points=(
        "Rule 11UA sets out the methods for determining the fair market value of unquoted equity shares, "
        "including the book-value (net asset) method and the discounted cash flow method.",
        "Where the DCF method is used, the rule specifies who may issue the report. Confirm that the signatory "
        "is eligible for the section under which the valuation is made.",
        "The valuation date must match the date the rule requires for the transaction (for example, the date of issue or transfer).",
    ),
    checklist=(
        "Section of the Income-tax Act under which the valuation is required is identified",
        "Method chosen (DCF or book value) is permitted for that section and the choice is recorded",
        "Signatory's eligibility to issue this report is confirmed",
        "Book-value (net asset) figure computed from the audited balance sheet, if required",
        "Projections are approved by management and the approval is on file",
    ),
)

FEMA = ReportPurpose(
    key="fema",
    label="FEMA pricing (foreign investment)",
    title="Valuation Report for Pricing under FEMA",
    purpose_line="Fair value of equity instruments for issue or transfer involving a person resident outside India, under FEMA (Non-debt Instruments) Rules, 2019",
    standard_hint="FEMA (Non-debt Instruments) Rules, 2019; internationally accepted pricing methodology on an arm's length basis",
    regulatory_points=(
        "For unlisted companies, the pricing guidelines require fair value determined by an internationally accepted "
        "pricing methodology on an arm's length basis, certified by a professional permitted under the rules.",
        "On issue or transfer to a person resident outside India, the price generally may not be below fair value; "
        "on transfer from a person resident outside India to a resident, it generally may not be above fair value.",
        "Confirm the instrument, the direction of the transaction and the professional category of the signatory.",
    ),
    checklist=(
        "Direction of the transaction (resident to non-resident, or the reverse) is stated",
        "Instrument type (equity shares, CCPS, CCDs, etc.) is stated",
        "Method is an internationally accepted pricing methodology and is named",
        "Signatory's professional category is permitted to certify this valuation",
        "Valuation date is within the period accepted for the reporting form",
    ),
)

COMPANIES_ACT = ReportPurpose(
    key="companies_act",
    label="Companies Act, s.247",
    title="Valuation Report under Section 247 of the Companies Act, 2013",
    purpose_line="Valuation by a registered valuer under section 247 of the Companies Act, 2013",
    standard_hint="Companies (Registered Valuers and Valuation) Rules, 2017; ICAI Valuation Standards 2018",
    regulatory_points=(
        "Section 247 requires the valuation to be made by a registered valuer appointed by the audit committee or, "
        "where there is none, the board of directors.",
        "The Companies (Registered Valuers and Valuation) Rules, 2017 require the report to follow the applicable valuation standards.",
        "The valuer must not have a direct or indirect interest in the asset being valued, and must disclose any past interest.",
    ),
    checklist=(
        "Appointing authority (audit committee or board) and date of appointment recorded",
        "Registration number and asset class of the registered valuer stated",
        "Declaration of independence and absence of interest included",
        "Valuation standards followed are named",
        "Sources of information and procedures performed are listed",
    ),
)

PURPOSES: dict[str, ReportPurpose] = {p.key: p for p in (GENERAL, RULE_11UA, FEMA, COMPANIES_ACT)}


def get_purpose(key: str | None) -> ReportPurpose:
    """Known purpose, or the general report for anything else."""
    return PURPOSES.get((key or "general").strip().lower(), GENERAL)
