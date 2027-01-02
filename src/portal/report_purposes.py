"""Purpose-specific wording for the Word valuation report.

Each purpose adds the points a valuer must confirm for that filing. The text names the
relevant rule and what it asks for in general terms; it is a checklist for a professional,
not legal advice, and every item is left for the valuer to tick and evidence.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PrescribedValue:
    """A value the rule itself defines, for rules that the engine's discounted cash flow value does not meet."""

    heading: str
    method: str
    intro: str
    terms: tuple[tuple[str, str], ...]  # letter in the formula, what it stands for
    result: tuple[str, str]  # label, hint for the open field


@dataclass(frozen=True)
class Signatory:
    """Who signs the report. Each law names its own professionals, so the wording cannot be shared."""

    signed_by: str = "the valuer"  # completes "signature by ..." on the cover
    name_label: str = "Name of valuer"
    details: tuple[tuple[str, str], ...] = (  # label, hint for the open field
        ("Registration number", "registration or professional membership number"),
    )


@dataclass(frozen=True)
class ReportPurpose:
    key: str
    label: str
    title: str
    purpose_line: str
    standard_hint: str
    regulatory_points: tuple[str, ...]
    checklist: tuple[str, ...]
    value_note: str = ""  # warning printed right above the model's figures
    prescribed: PrescribedValue | None = None
    signatory: Signatory = Signatory()


NET_ASSET_FORMULA = "(A + B + C + D − L) × PV ÷ PE"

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

# Checked on the Income Tax Department's site on 2 January 2027: rules 56 and 57 of the Income-tax Rules, 2026,
# and sections 79 and 92 of the Income-tax Act, 2025.
RULE_57 = ReportPurpose(
    key="rule_57",
    label="Income-tax: Rule 57 (from 1 April 2026)",
    title="Valuation Report under Rule 57 of the Income-tax Rules, 2026",
    purpose_line="Fair market value of unquoted equity shares under Rule 57 of the Income-tax Rules, 2026",
    standard_hint="Rule 57 (Table, Sl. No. 4), Income-tax Rules, 2026",
    regulatory_points=(
        "Rule 57 applies where the valuation date is on or after 1 April 2026. For an earlier date, "
        "use Rule 11UA of the Income-tax Rules, 1962.",
        f"For unquoted equity shares the rule gives one method, the net asset formula {NET_ASSET_FORMULA}. "
        "It has no discounted cash flow option.",
        "The valuation date (Rule 56) is the date the shares are received for section 92, the date they are transferred "
        "for section 79, and the date inventory is converted into, or treated as, a capital asset for section 26(2)(j).",
        "For an Indian company the rule needs the audited balance sheet drawn up on the valuation date (Rule 56).",
        "Other unquoted shares and securities, such as preference shares, are not valued with this formula. They are taken "
        "at the price they would fetch in the open market, and a report from a merchant banker or an accountant may be "
        "obtained (Table, Sl. No. 5).",
    ),
    checklist=(
        "Section of the Income-tax Act, 2025 under which the valuation is required is identified",
        "Valuation date is stated and is on or after 1 April 2026",
        "Audited balance sheet drawn up on the valuation date is on file",
        "Registered valuer's report for jewellery and artistic work (B) is on file, if the company holds any",
        "Shares and securities the company holds (C) are valued under the same rule",
        "Stamp duty value of immovable property (D) is on file, if the company holds any",
        "Each amount left out of the assets (A) and the liabilities (L) is listed with its reason",
    ),
    value_note=(
        "This is not the fair market value under Rule 57. The rule does not accept the income approach for unquoted "
        "equity shares, so this value and the figures after it are for comparison only."
    ),
    prescribed=PrescribedValue(
        heading="Fair market value under Rule 57",
        method=f"Net asset value, {NET_ASSET_FORMULA}. The income approach described below is for comparison only.",
        intro=(
            f"Fair market value of unquoted equity shares = {NET_ASSET_FORMULA}. Parvouch has not worked out this value, "
            "because it needs market values and stamp duty values that are not in the books. Complete each line from the "
            "audited balance sheet and the supporting valuations. The free Rule 57 calculator on the Parvouch site does "
            "the arithmetic."
        ),
        terms=(
            ("A", "book value of all assets other than jewellery, artistic work, shares, securities and immovable property, "
                  "less income-tax paid (net of refund claimed) and amounts that do not represent the value of any asset"),
            ("B", "open-market value of jewellery and artistic work, from a registered valuer's report"),
            ("C", "fair market value of shares and securities, determined under this rule"),
            ("D", "stamp duty value of immovable property"),
            ("L", "book value of liabilities, leaving out equity capital, reserves and surplus other than those set apart "
                  "towards depreciation, undeclared dividends, excess tax provision, provisions for unascertained "
                  "liabilities, and contingent liabilities other than arrears of cumulative preference dividend"),
            ("PV", "paid-up value of one equity share"),
            ("PE", "total paid-up equity share capital in the balance sheet"),
        ),
        result=("Fair market value per equity share", NET_ASSET_FORMULA),
    ),
)

RULE_11UA = ReportPurpose(
    key="rule_11ua",
    label="Income-tax: Rule 11UA (before 1 April 2026)",
    title="Valuation Report under Rule 11UA of the Income-tax Rules, 1962",
    purpose_line="Fair market value of unquoted equity shares under Rule 11UA of the Income-tax Rules, 1962",
    standard_hint="Rule 11UA, Income-tax Rules, 1962; ICAI Valuation Standards 2018",
    regulatory_points=(
        "Rule 11UA applies where the valuation date is before 1 April 2026. From that date, "
        "use Rule 57 of the Income-tax Rules, 2026.",
        "Where shares were received or transferred (sections 56(2)(x) and 50CA), the rule sets the net asset formula "
        f"{NET_ASSET_FORMULA}. A discounted cash flow value is not the fair market value in that case.",
        "The discounted cash flow method counts only for shares issued under section 56(2)(viib), and only when a merchant "
        "banker determines the value. That section was withdrawn from assessment year 2025-26.",
        "The valuation date must match the date the rule requires for the transaction (for example, the date of issue or transfer).",
    ),
    checklist=(
        "Section of the Income-tax Act under which the valuation is required is identified",
        "Method chosen (DCF or book value) is permitted for that section and the choice is recorded",
        "Signatory's eligibility to issue this report is confirmed",
        "Net asset figure computed from the audited balance sheet, if required",
        "Projections are approved by management and the approval is on file",
    ),
    value_note=(
        "Where shares were received or transferred, this is not the fair market value under Rule 11UA: use the net asset "
        "formula. It counts only for shares issued under section 56(2)(viib), when a merchant banker determines it."
    ),
    signatory=Signatory(
        details=(
            ("Professional category", "merchant banker, if the discounted cash flow value is used under section 56(2)(viib)"),
            *Signatory().details,
        ),
    ),
)

# Signers checked on 2 January 2027 in a reproduction of rule 21 as notified on 17 October 2019, not on the RBI's
# own site. The RBI's draft Foreign Investment Rules of July 2026 would replace these rules: check again once final.
FEMA = ReportPurpose(
    key="fema",
    label="FEMA pricing (foreign investment)",
    title="Valuation Report for Pricing under FEMA",
    purpose_line="Fair value of equity instruments for issue or transfer involving a person resident outside India, under FEMA (Non-debt Instruments) Rules, 2019",
    standard_hint="FEMA (Non-debt Instruments) Rules, 2019; internationally accepted pricing methodology on an arm's length basis",
    regulatory_points=(
        "For unlisted companies, other than in a share swap, the pricing guidelines require fair value determined by an "
        "internationally accepted pricing methodology on an arm's length basis. A chartered accountant, a SEBI-registered "
        "merchant banker or a practising cost accountant must certify it. A registered valuer may sign only if they also "
        "hold one of these qualifications.",
        "For a share swap, whatever the size of the transaction, the valuation must be made by a SEBI-registered merchant "
        "banker or an investment banker outside India registered with the host-country regulator.",
        "On issue or transfer to a person resident outside India, the price generally may not be below fair value; "
        "on transfer from a person resident outside India to a resident, it generally may not be above fair value.",
        "Confirm the instrument, the direction of the transaction and the professional category of the signatory.",
    ),
    checklist=(
        "Direction of the transaction (resident to non-resident, or the reverse) is stated",
        "Instrument type (equity shares, CCPS, CCDs, etc.) is stated",
        "Whether the transaction is a share swap is stated, because fewer professionals may sign for one",
        "Method is an internationally accepted pricing methodology and is named",
        "Signatory's professional category is permitted to certify this valuation",
        "Valuation date is within the period accepted for the reporting form",
    ),
    signatory=Signatory(
        signed_by="a professional permitted to certify it under the FEMA rules",
        name_label="Name of certifying professional",
        details=(
            ("Professional category",
             "chartered accountant, SEBI-registered merchant banker or practising cost accountant; for a share swap, only a "
             "SEBI-registered merchant banker or an investment banker outside India registered with the host-country regulator"),
            *Signatory().details,
        ),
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
        "A registered valuer may value only the asset classes they are registered for; shares fall under Securities or "
        "Financial Assets. Where a firm or company is appointed, only a partner or director who is a registered valuer "
        "for that asset class may sign.",
        "The valuer must not have a direct or indirect interest in the asset being valued, and must not have had one in the "
        "three years before the appointment or take one in the three years after the valuation.",
    ),
    checklist=(
        "Appointing authority (audit committee or board) and date of appointment recorded",
        "Registration number and asset class of the registered valuer stated",
        "Declaration of independence included: no interest now or in the three years before the appointment, and an "
        "undertaking not to take one in the three years after the valuation",
        "Valuation standards followed are named",
        "Sources of information and procedures performed are listed",
    ),
    signatory=Signatory(
        signed_by="the registered valuer",
        name_label="Name of registered valuer",
        details=(
            ("Registration number", "registration number with the IBBI"),
            ("Asset class of registration", "Securities or Financial Assets, for shares"),
        ),
    ),
)

PURPOSES: dict[str, ReportPurpose] = {p.key: p for p in (GENERAL, RULE_57, FEMA, COMPANIES_ACT, RULE_11UA)}


def get_purpose(key: str | None) -> ReportPurpose:
    """Known purpose, or the general report for anything else."""
    return PURPOSES.get((key or "general").strip().lower(), GENERAL)
