"""
ebilanz -- the E-Bilanz (§ 5b EStG) of a German Kapitalgesellschaft (GmbH, UG, AG, ...) or of a sole
owner's business on the Bilanz (Einzelkaufmann, Einzelunternehmen, Freiberufler) as an XBRL instance of
the HGB taxonomy (Kerntaxonomie, fiscal shell), and a readable Markdown summary of it.

The module keeps no books. It is handed a *ledger* object by the bookkeeping program that calls it
(see README.md, "The interface") and returns text; the caller writes the files.

    import ebilanz
    xbrl, md, figures = ebilanz.generate(ledger, 2025, stammdaten_path, preliminary=False)

The figures are the adopted Jahresabschluss's: each account's closing goes to the taxonomy position
the mapping names (mapping-skr03.csv by default, plus the company's own overrides), every total above
it is rolled up through the taxonomy's own calculation tree (taxonomy-<version>[-gkv].csv, extracted by
taxonomy.py), and the result is checked against the ledger's Jahresabschluss totals line by line. The
GuV is the short form of a Kleinstkapitalgesellschaft (MicroBilG shell) or the full GuV nach dem
Gesamtkostenverfahren (full fiscal shell), as the Stammdaten say. The Mussfelder the books have no
figure for are sent empty (NIL), as the BMF letter of 28.09.2011, Rn. 16, asks. The Stammdaten (GCD
module) come from the caller's Stammdaten CSV. docs.md has the sources; eric_send.py takes the file to
ERiC (ELSTER's library); validate.py checks it without ERiC.
"""
import csv
import re
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = (HERE / "VERSION").read_text(encoding="utf-8").strip() if (HERE / "VERSION").exists() else "unknown"
MAPPING_SKR03 = HERE / "mapping-skr03.csv"
# A sole owner's capital and Privat accounts, laid over the default mapping (whose 0870-0929 and 1800-1999
# are "-": a corporation has none).
MAPPING_SKR03_SOLE_OWNER = HERE / "mapping-skr03-einzelunternehmen.csv"

# The version each fiscal year must use (BMF-Schreiben 27.05.2024: 6.8 for years beginning after 31.12.2024).
EBILANZ_TAXONOMY = {2025: ("6.8", "2024-04-01")}
# The two fiscal shells: the extract, the schema the instance names, the root of the GuV and its report part.
SHELLS = {
    "microbilg": {"extract": "taxonomy-{version}.csv", "schema": "de-gaap-ci-{stamp}-shell-fiscal-microbilg.xsd",
                  "root": "ismi.netIncome", "part": "GuVMicroBilG", "title": "GuV nach MicroBilG"},
    "gkv": {"extract": "taxonomy-{version}-gkv.csv", "schema": "de-gaap-ci-{stamp}-shell-fiscal.xsd",
            "root": "is.netIncome", "part": "GuV", "title": "GuV nach dem Gesamtkostenverfahren"},
}
# The lines of the Jahresabschluss the ledger's position() answers with, and where each lives in the
# taxonomy: every account's element must lie below the anchor of the account's line, so a mapping cannot
# move a figure between lines. The Bilanz lines (§ 266 HGB) serve both GuV forms; a ledger may use the
# coarse letters (A, B, P.C) or the finer numerals. P.C1/P.C2 are the short form's split of the
# liabilities (§ 42 Abs. 3 GmbHG: what is owed to shareholders on its own line).
BILANZ_ANCHOR = {
    "A": "bs.ass.fixAss", "A.I": "bs.ass.fixAss.intan", "A.II": "bs.ass.fixAss.tan", "A.III": "bs.ass.fixAss.fin",
    "B": "bs.ass.currAss", "B.I": "bs.ass.currAss.inventory", "B.II": "bs.ass.currAss.receiv",
    "B.III": "bs.ass.currAss.securities", "B.IV": "bs.ass.currAss.cashEquiv",
    "C": "bs.ass.prepaidExp",
    "P.A": "bs.eqLiab.equity", "P.A.I": "bs.eqLiab.equity.subscribed", "P.A.II": "bs.eqLiab.equity.capRes",
    "P.A.K": "bs.eqLiab.equity.subscribed.privateAccountSP",       # a sole owner's capital and Privat accounts
    "P.A.III": "bs.eqLiab.equity.revenueRes", "P.A.IV": "bs.eqLiab.equity.retainedEarnings",
    "P.B": "bs.eqLiab.accruals", "P.C": "bs.eqLiab.liab", "P.C1": "bs.eqLiab.liab.shareholders",
    "P.C2": "bs.eqLiab.liab.other", "P.D": "bs.eqLiab.defIncome",
}
# The GuV of a Kleinstkapitalgesellschaft (§ 275 Abs. 5 HGB): G6/G7 (sonstige Aufwendungen, Zinsen) and
# G8/G9 (Steuern vom Einkommen und vom Ertrag, sonstige Steuern) share one line of the MicroBilG GuV.
GUV_ANCHOR = {
    "microbilg": {
        "G1": "ismi.netIncome.netSales", "G2": "ismi.netIncome.otherOpRevenue", "G3": "ismi.netIncome.materialServices",
        "G4": "ismi.netIncome.staff", "G5": "ismi.netIncome.deprAmort", "G6": "ismi.netIncome.otherCost",
        "G7": "ismi.netIncome.otherCost", "G8": "ismi.netIncome.tax", "G9": "ismi.netIncome.tax",
    },
    # The GuV nach dem Gesamtkostenverfahren (§ 275 Abs. 2 HGB), numbered as the law numbers it; 15
    # (Ergebnis nach Steuern) and 17 (Jahresüberschuss) are totals, not lines an account sits on.
    "gkv": {
        "GKV1": "is.netIncome.regular.operatingTC.grossTradingProfit.totalOutput.netSales",
        "GKV2": "is.netIncome.regular.operatingTC.grossTradingProfit.totalOutput.inventoryChange",
        "GKV3": "is.netIncome.regular.operatingTC.grossTradingProfit.totalOutput.ownWork",
        "GKV4": "is.netIncome.regular.operatingTC.otherOpRevenue",
        "GKV5": "is.netIncome.regular.operatingTC.grossTradingProfit.materialServices",
        "GKV6": "is.netIncome.regular.operatingTC.staff",
        "GKV7": "is.netIncome.regular.operatingTC.deprAmort",
        "GKV8": "is.netIncome.regular.operatingTC.otherCost",
        "GKV9": "is.netIncome.regular.fin.netParticipation.earnings",
        "GKV10": "is.netIncome.regular.fin.netParticipation.earningSecurities",
        "GKV11": "is.netIncome.regular.fin.netInterest.income",
        "GKV12": "is.netIncome.regular.fin.netParticipation.amortFinanc",
        "GKV13": "is.netIncome.regular.fin.netInterest.expenses",
        "GKV14": "is.netIncome.tax",
        "GKV16": "is.netIncome.otherTaxes",
    },
}
# A sole owner's business may not use the MicroBilG GuV (its positions are not marked for an Einzelunternehmen),
# but its ledger may keep the short lines G1-G9: each goes to the line of the full GuV (§ 275 Abs. 2 HGB) it
# is part of. A corporation numbers the full GuV itself (GKV1-GKV16).
SHORT_LINES_IN_FULL_GUV = {
        "G1": "is.netIncome.regular.operatingTC.grossTradingProfit.totalOutput.netSales",
        "G2": "is.netIncome.regular.operatingTC.otherOpRevenue",
        "G3": "is.netIncome.regular.operatingTC.grossTradingProfit.materialServices",
        "G4": "is.netIncome.regular.operatingTC.staff",
        "G5": "is.netIncome.regular.operatingTC.deprAmort",
        "G6": "is.netIncome.regular.operatingTC.otherCost",
        "G7": "is.netIncome.regular.fin.netInterest.expenses",
        "G8": "is.netIncome.tax",
        "G9": "is.netIncome.otherTaxes",
}
# The 0.1.0 name: the lines of a Kleinstkapitalgesellschaft with the MicroBilG GuV.
EBILANZ_ANCHOR = {**BILANZ_ANCHOR, **GUV_ANCHOR["microbilg"]}
EBILANZ_REQUIRED = ("M", "MK", "S")        # Mussfeld, Mussfeld (Kontennachweis erwünscht), Summenmussfeld
# Positions the declared balance sheet may not carry a value for (the taxonomy's notPermittedFor): an
# Einheitsbilanz (HAOE) is at once the commercial and the tax balance sheet, so neither kind applies.
EBILANZ_NOT_PERMITTED = {"HAOE": {"steuerlich", "handelsrechtlich"}, "AO": {"steuerlich"}, "HGBM": {"handelsrechtlich"}}
EBILANZ_ALWAYS_EXCLUDED = {"Einreichung an Finanzverwaltung"}
# Rn. 16 limits the Mussfelder to those of the company's legal form expressly only from taxonomy 6.9 on.
# ERiC's own 6.8 example of a GmbH (HandelsbilanzLandwirt_GmbH.xml, listed as valid in ERiC's
# E-Bilanz_Taxonomie_6_8.pdf, ch. 5) sends every Mussfeld of its report parts as NIL, the
# partnership-only ones and those not permitted in its balance sheet included. False follows it;
# True would send NIL only for those valid for corporations and permitted (validate.py --corporation-only).
EBILANZ_ONLY_CORPORATION_MUSSFELDER = False
# Positions ERiC rejects for the fiscal year although the taxonomy marks them Mussfeld (rule 170155119: "nicht
# gültig, da der angegebene Wirtschaftsjahresbeginn vor dem 'ValidSince'-Datum ... liegt"). Their validity dates
# live inside ERiC, not in the published taxonomy; ERiC's own 6.8 GmbH example omits exactly these five.
ERIC_NOT_VALID = {"6.8": frozenset({
    "fpl.additions.releaseInvestmentDeductionEStG7g_2.reversal4PrevYear",
    "fpl.additions.releaseInvestmentDeductionEStG7g_2.reversal5PrevYear",
    "fpl.additions.releaseInvestmentDeductionEStG7g_2.reversal6PrevYear",
    "fpl.fiscalCorrectonsTaxGroup.IncomeFromChangeOfAdjustmentItem",
    "fpl.fiscalCorrectonsTaxGroup.ExpenseFromChangeOfAdjustmentItem"})}
# The steuerliche Gewinnermittlung (report part SGE, the fpl tree: fpl = fpl.netIncome + fpl.additions -
# fpl.deductions + ...) is the profit computation of a sole trader or partnership. fpl.netIncome is the
# Jahresüberschuss/-fehlbetrag it starts from (ERiC rules 170205069/170205080 tie it to the GuV result for EU/PG)
# and fpl the steuerliche Gewinn after additions such as the Gewerbesteuer (§ 4 Abs. 5b EStG). For a
# corporation every fpl position is "rechtsformfremd" (no legalFormKSt in the taxonomy; ERiC rule 170185125
# refuses a value, and SGE may not be announced): its Mussfelder are sent as NIL and the steuerliche Gewinn
# belongs in the KSt return. A value on any position not marked for corporations is refused here. For a sole
# owner (legalFormEU) the SGE is announced and fpl carries the result and the additions the ledger names
# (ledger.fiscal_additions); a value on a position not marked for an Einzelunternehmen is refused.
# The Anlagenspiegel (brutto) is required for every fiscal year beginning after 31.12.2016 (ERiC rule
# 170405045, satisfied by any fact of the table). As in ERiC's own 6.8 GmbH example, which has fixed assets,
# the table is sent with one NIL fact on its total ('all') for the Anlagevermögen in the Steuerbilanz view.
ANLAGENSPIEGEL = ("D-AS", "all", (("dim_changes.nt.ass.gross", "bs.ass.fixAss"), ("dim_taxTrans", "dim_taxBal")))
EBILANZ_STAMMDATEN = ("company_name", "legal_status", "street", "house_no", "zip", "city", "country", "steuernummer",
                      "land", "income_classification", "accounting_standard", "shareholder_name",
                      "shareholder_legal_status", "shareholder_share")
# The legal forms of a Kapitalgesellschaft this generator serves (GCD module, genInfo.company.id.legalStatus),
# and the spellings it accepts for each, compared case-insensitively with spaces collapsed. A KGaA is not
# among them: its general partner's capital account is not modelled.
LEGAL_FORMS = {
    "GMBH": ("gmbh", "gesellschaft mit beschränkter haftung", "gesellschaft mit beschraenkter haftung"),
    "gGMBH": ("ggmbh", "gemeinnützige gmbh", "gemeinnuetzige gmbh",
              "gemeinnützige gesellschaft mit beschränkter haftung"),
    "UG": ("ug", "ug (haftungsbeschränkt)", "ug (haftungsbeschraenkt)", "ug haftungsbeschränkt", "ug haftungsbeschraenkt",
           "unternehmergesellschaft", "unternehmergesellschaft (haftungsbeschränkt)",
           "unternehmergesellschaft (haftungsbeschraenkt)"),
    "AG": ("ag", "aktiengesellschaft"),
    "gAG": ("gag", "gemeinnützige ag", "gemeinnuetzige ag", "gemeinnützige aktiengesellschaft"),
    "SE": ("se", "societas europaea", "europäische gesellschaft", "europaeische gesellschaft"),
    "REIT": ("reit", "reit-ag", "reit ag", "reit-se", "reit se"),
    "LTD": ("ltd", "ltd.", "limited", "private limited company"),
    "KOG": ("kog", "komplementär-gmbh", "komplementaer-gmbh", "komplementär gmbh", "komplementaer gmbh"),
    "RHRB": ("rhrb", "rechtsform ausländischen rechts hrb", "rechtsform auslaendischen rechts hrb"),
}
# A sole owner's business (GCD legalStatus EU, EUF, EUN, FB): no shareholder, its equity the owner's capital
# account (bs.eqLiab.equity.subscribed.privateAccountSP), the full GuV, and the steuerliche Gewinnermittlung.
SOLE_OWNER_FORMS = {
    "EU": ("eu", "e.k.", "e. k.", "ek", "einzelkaufmann", "eingetragener kaufmann"),
    "EUF": ("euf", "e.kfr.", "e. kfr.", "einzelkauffrau", "eingetragene kauffrau"),
    "EUN": ("eun", "einzelunternehmen", "einzelunternehmer", "einzelunternehmerin"),
    "FB": ("fb", "freiberufler", "freiberuflerin", "freier beruf", "angehörige der freien berufe"),
}
# The accounting standard of a sole owner's business, when the Stammdaten give none. A Kaufmann (e.K., e.Kfr.)
# keeps HGB books and his Handelsbilanz is the tax balance sheet too (HAOE, "Einheitsbilanz"). An Einzelunternehmen
# without register entry or a Freiberufler is no Kaufmann (§§ 1, 238, 242 HGB): no Handelsbilanz exists, his Bilanz
# is the Betriebsvermögensvergleich of § 4 Abs. 1 EStG, a balance sheet under tax law only (AO, "deutsches
# Steuerrecht"). The Finanzverwaltung processes AO and HAOE alike as a Steuerbilanz (Technischer Leitfaden 6.9,
# B.13), so an explicit HAOE or HGBM for him is kept, with a warning.
SOLE_OWNER_STANDARD = {"EU": "HAOE", "EUF": "HAOE", "EUN": "AO", "FB": "AO"}
SOLE_OWNER_STAMMDATEN = tuple(k for k in EBILANZ_STAMMDATEN
                              if not k.startswith("shareholder_") and k != "accounting_standard")
SHAREHOLDER_FORMS = ("NPP", "NPB", "PG", "KOER")
# Size class (§§ 267, 267a HGB) -> (GCD sizeClass, reportedSizeClassBs); spellings case-insensitive.
SIZE_CLASSES = {
    "KstK": (("kstk", "kleinst", "kleinstkapitalgesellschaft", "micro"), "Kst"),
    "KK": (("kk", "klein", "kleine kapitalgesellschaft", "small"), "K"),
    "MK": (("mk", "mittel", "mittelgroß", "mittelgross", "mittelgroße kapitalgesellschaft", "medium"), "M"),
    "GK": (("gk", "groß", "gross", "große kapitalgesellschaft", "grosse kapitalgesellschaft", "large"), "G"),
}
INCOME_STATEMENTS = {"microbilg": ("microbilg", "micro", "kurz", "guvmicrobilg"),
                     "gkv": ("gkv", "full", "gesamtkostenverfahren", "guv")}
YES, NO = ("yes", "ja", "true", "1", "y"), ("no", "nein", "false", "0", "n", "")
# Equity: what a movement of each kind of account means for the Betriebsvermögensvergleich. Capital
# (subscribed capital net of the unpaid part, capital reserve, payments for a resolved capital increase)
# rises by an Einlage and falls by a repayment; what was earned (profit or loss carried forward,
# revenue reserves) falls by a distribution and cannot rise within the year.
EQUITY_CAPITAL = ("bs.eqLiab.equity.subscribed", "bs.eqLiab.equity.capRes", "bs.eqLiab.equity.paymForCapitalIncrease",
                  "bs.eqLiab.equity.capIncreaseContributionsInclPremium")
EQUITY_EARNED = ("bs.eqLiab.equity.retainedEarnings", "bs.eqLiab.equity.revenueRes", "bs.eqLiab.equity.profitLoss")
KONTENNACHWEIS = "detailedInformation.accountBalances"
KONTENNACHWEIS_ITEMS = ("positionName", "accountNumber", "accountDescription", "amount")
NS = {"xbrli": "http://www.xbrl.org/2003/instance", "link": "http://www.xbrl.org/2003/linkbase",
      "xlink": "http://www.w3.org/1999/xlink", "xsi": "http://www.w3.org/2001/XMLSchema-instance",
      "iso4217": "http://www.xbrl.org/2003/iso4217", "xbrldi": "http://xbrl.org/2006/xbrldi"}
ZERO = Decimal(0)


def fmt(amount):
    """Decimal -> '1.234,56' the German way, for printing only."""
    sign = "-" if amount < 0 else ""
    whole, _, cents = f"{abs(amount):.2f}".partition(".")
    whole = f"{int(whole):,}".replace(",", ".")
    return f"{sign}{whole},{cents}"


def read_reference_csv(path):
    """A CSV whose first line may be a '#' comment (the source of an extract)."""
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"missing {path}; see taxonomy.py")
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(line for line in f if not line.startswith("#")))


def ebilanz_taxonomy(year, shell="microbilg"):
    if year not in EBILANZ_TAXONOMY:
        raise SystemExit(f"refused: no taxonomy version is set for fiscal year {year} (EBILANZ_TAXONOMY)")
    version, stamp = EBILANZ_TAXONOMY[year]
    gaap = {r["element"]: r for r in read_reference_csv(HERE / SHELLS[shell]["extract"].format(version=version))}
    gcd = {r["element"]: r for r in read_reference_csv(HERE / f"gcd-{version}.csv")}
    return version, stamp, gaap, gcd


def spelled(value, table, what):
    """The code whose spellings include `value` (case-insensitive, spaces collapsed), else a refusal listing them."""
    key = " ".join(value.split()).lower()
    for code, spellings in table.items():
        if key == code.lower() or key in spellings:
            return code
    raise SystemExit(f"refused: {what} {value!r} is not known; allowed: {', '.join(table)}")


def legal_form(value):
    """The GCD legal-form code from a common spelling (GmbH -> GMBH, UG (haftungsbeschränkt) -> UG, e.K. -> EU)."""
    return spelled(value, {**LEGAL_FORMS, **SOLE_OWNER_FORMS}, "legal_status")


def is_sole_owner(stammdaten):
    return stammdaten["legal_status"] in SOLE_OWNER_FORMS


def is_kaufmann(stammdaten):
    """A corporation or a registered Einzelkaufmann / Einzelkauffrau (EU, EUF): HGB books, a Jahresabschluss."""
    return stammdaten["legal_status"] not in ("EUN", "FB")


def adoption_words(stammdaten, on):
    """What made the accounts final, in the readable summary. A corporation's are adopted by its members
    (Feststellung, § 46 Nr. 1 GmbHG); a Kaufmann draws up and signs his own (§§ 242, 245 HGB); a business
    that is no Kaufmann has only its Bilanz und GuV under § 4 Abs. 1 EStG, made on a date."""
    day = on.strftime("%d.%m.%Y")
    if not is_sole_owner(stammdaten):
        return f"Jahresabschluss festgestellt am {day}"
    if is_kaufmann(stammdaten):
        return f"Jahresabschluss aufgestellt und unterzeichnet am {day} (§ 245 HGB)"
    return f"Bilanz und GuV (Gewinnermittlung nach § 4 Abs. 1 EStG) erstellt am {day}"


def read_stammdaten(path):
    """
    The company's GCD facts: a CSV key,value[,note]. Refuses a missing file, a missing required key and
    an unknown legal form, size class or GuV form. Adds the derived keys: legal_status (the GCD code),
    size_class, income_statement (microbilg or gkv), kontennachweis (True/False), mapping_overrides (a path or None).
    """
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"refused: no Stammdaten file {path}")
    with path.open(newline="", encoding="utf-8") as f:
        rows = {r["key"]: (r["value"] or "").strip() for r in csv.DictReader(f)}
    if not rows.get("legal_status"):
        raise SystemExit(f"refused: {path.name} has no value for legal_status")
    rows["legal_status"] = legal_form(rows["legal_status"])
    sole_owner = is_sole_owner(rows)
    missing = [k for k in (SOLE_OWNER_STAMMDATEN if sole_owner else EBILANZ_STAMMDATEN) if not rows.get(k)]
    if missing:
        raise SystemExit(f"refused: {path.name} has no value for {', '.join(missing)}")
    warnings = []
    if sole_owner:
        given = rows.get("accounting_standard") or ""
        rows["accounting_standard"] = given or SOLE_OWNER_STANDARD[rows["legal_status"]]
        if given and given != SOLE_OWNER_STANDARD[rows["legal_status"]] and not is_kaufmann(rows):
            warnings.append(f"accounting_standard {given} for legal_status {rows['legal_status']}: a business that is no "
                            "Kaufmann keeps no Handelsbilanz; its Bilanz is a Steuerbilanz (AO, deutsches Steuerrecht). "
                            "Kept as given; leave it empty for AO")
    if rows["accounting_standard"] not in EBILANZ_NOT_PERMITTED:
        raise SystemExit(f"refused: accounting_standard {rows['accounting_standard']} is not one of "
                         f"{', '.join(EBILANZ_NOT_PERMITTED)}")
    if sole_owner:
        # No shareholder, no size class of §§ 267, 267a HGB (they classify Kapitalgesellschaften) and no MicroBilG
        # GuV, whose positions the taxonomy does not mark for an Einzelunternehmen: the full GuV.
        given = [k for k in rows if k.startswith("shareholder_") and rows[k]]
        if given or rows.get("size_class"):
            raise SystemExit(f"refused: {', '.join(given + (['size_class'] if rows.get('size_class') else []))} "
                             f"for legal_status {rows['legal_status']}: a sole owner's business has no shareholder and "
                             "no size class; leave them empty")
        size = None
        guv = spelled(rows.get("income_statement") or "gkv", INCOME_STATEMENTS, "income_statement")
        if guv == "microbilg":
            raise SystemExit("refused: the GuV nach MicroBilG is for a Kleinstkapitalgesellschaft; a sole owner's "
                             "business sends the full GuV (income_statement gkv)")
    else:
        rows["shareholder_legal_status"] = spelled(rows["shareholder_legal_status"], {c: () for c in SHAREHOLDER_FORMS},
                                                   "shareholder_legal_status")
        size = spelled(rows.get("size_class") or "KstK", {k: v[0] for k, v in SIZE_CLASSES.items()}, "size_class")
        default_guv = "microbilg" if size == "KstK" else "gkv"
        guv = spelled(rows.get("income_statement") or default_guv, INCOME_STATEMENTS, "income_statement")
        if guv == "microbilg" and size != "KstK":
            raise SystemExit(f"refused: the GuV nach MicroBilG (§ 275 Abs. 5 HGB) is only for a Kleinstkapitalgesellschaft, "
                             f"not size_class {size}; set income_statement to gkv")
    kn = (rows.get("kontennachweis") or "").lower()
    if kn not in YES + NO:
        raise SystemExit(f"refused: kontennachweis {rows.get('kontennachweis')!r} is not yes or no")
    overrides = rows.get("mapping_overrides") or None
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    rows.update(size_class=size, income_statement=guv, kontennachweis=kn in YES, warnings=warnings,
                mapping_overrides=str((path.parent / overrides).resolve()) if overrides else None)
    return rows


# ---------------------------------------------------------------------------------------------------
# The chart mapping: account (or a range of accounts) -> taxonomy element
# ---------------------------------------------------------------------------------------------------

class Mapping:
    """
    account -> element, from one or more CSVs `account,element[,note]`. `account` is one account
    ("4120") or an inclusive range of accounts of the same length ("4100-4199"). The element may be

      X           the position;
      D|C         D for a debit balance, C for a credit balance (e.g. Bestandsveränderungen);
      X;Y         alternatives: the first that lies below the account's line in the Jahresabschluss
                  (e.g. Vorsteuer as a receivable, or netted against the VAT liability);
      -           deliberately not mapped: an account with a balance is refused, with the note as reason.

    Precedence: a later file (the company's overrides) beats an earlier one; within a file an exact line
    beats a range and a narrower range beats a wider one. Overlapping ranges that are not nested, and an
    account or range given twice in one file, are refused when the file is read.
    """

    def __init__(self, paths):
        self.layers = []                     # later layers win
        for path in paths:
            self.layers.append(self._read(Path(path)))

    @staticmethod
    def _read(path):
        if not path.exists():
            raise SystemExit(f"refused: no mapping file {path}")
        exact, ranges = {}, []
        with path.open(newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                key, element = (r["account"] or "").strip(), (r["element"] or "").strip()
                line = {"element": element, "note": (r.get("note") or "").strip(), "file": path.name, "key": key}
                m = re.fullmatch(r"(\d+)-(\d+)", key)
                if m:
                    lo, hi = m.groups()
                    if len(lo) != len(hi) or int(lo) > int(hi):
                        raise SystemExit(f"refused: {path.name}: {key} is not a range of accounts of one length")
                    ranges.append((lo, hi, line))
                elif re.fullmatch(r"\d+", key):
                    if key in exact:
                        raise SystemExit(f"refused: {path.name} maps {key} twice")
                    exact[key] = line
                else:
                    raise SystemExit(f"refused: {path.name}: {key!r} is not an account or a range of accounts")
        for i, (lo, hi, _) in enumerate(ranges):
            for lo2, hi2, _ in ranges[i + 1:]:
                if len(lo) != len(lo2) or int(hi) < int(lo2) or int(hi2) < int(lo):
                    continue
                nested = (int(lo) <= int(lo2) and int(hi2) <= int(hi)) or (int(lo2) <= int(lo) and int(hi) <= int(hi2))
                if not nested or (lo, hi) == (lo2, hi2):
                    raise SystemExit(f"refused: {path.name}: the ranges {lo}-{hi} and {lo2}-{hi2} overlap")
        ranges.sort(key=lambda x: int(x[1]) - int(x[0]))          # narrowest first
        return exact, ranges, path.name

    def line(self, account):
        """The mapping line that governs `account`, or None."""
        for exact, ranges, _ in reversed(self.layers):
            if account in exact:
                return exact[account]
            for lo, hi, line in ranges:
                if len(account) == len(lo) and account.isdigit() and int(lo) <= int(account) <= int(hi):
                    return line
        return None

    def lines(self):
        for exact, ranges, _ in self.layers:
            yield from exact.values()
            yield from (line for _, _, line in ranges)

    @staticmethod
    def candidates(element, balance):
        """The elements a line offers for an account whose balance (debit-positive) is `balance`."""
        if element == "-":
            return []
        out = []
        for alternative in element.split(";"):
            debit, bar, credit = alternative.strip().partition("|")
            out.append((credit if bar and balance < 0 else debit).strip())
        return out

    def elements(self):
        """Every element any line can name."""
        return {e.strip() for line in self.lines() if line["element"] != "-"
                for alt in line["element"].split(";") for e in alt.split("|")}

    def __getitem__(self, account):          # 0.1.0: mapping[account] -> element of a plain line
        line = self.line(account)
        if line is None:
            raise KeyError(account)
        return line["element"]

    def get(self, account, default=None):
        line = self.line(account)
        return default if line is None else line["element"]


def read_mapping(path=MAPPING_SKR03, overrides=None):
    """The mapping (a Mapping) from the default file and, if given, the company's overrides."""
    return Mapping([path] + ([overrides] if overrides else []))


def steuernummer_13(number, land):
    """
    The 13-digit ELSTER form of a Steuernummer. A 13-digit number is taken as it is (any Land); from the
    form printed on the Bescheid only Berlin's rule is derived here: FF/BBB/UUUUP -> 11FF0BBBUUUUP.
    """
    digits = number.replace(" ", "")
    if re.fullmatch(r"\d{13}", digits):
        return digits
    if land != "Berlin":
        raise SystemExit(f"refused: the 13-digit Steuernummer is only derived for Berlin, not {land}; "
                         f"give the 13-digit ELSTER form (eric_send.py info confirms it)")
    m = re.fullmatch(r"(\d{2})/(\d{3})/(\d{5})", number)
    if not m:
        raise SystemExit(f"refused: {number} is not a Berlin Steuernummer FF/BBB/UUUUP")
    return f"11{m.group(1)}0{m.group(2)}{m.group(3)}"


def ebilanz_ancestors(gaap, element):
    seen = []
    while gaap[element]["parent"]:
        element = gaap[element]["parent"]
        seen.append(element)
    return seen


def below(gaap, element, anchor):
    return element in gaap and (element == anchor or anchor in ebilanz_ancestors(gaap, element))


# ---------------------------------------------------------------------------------------------------
# The figures
# ---------------------------------------------------------------------------------------------------

def equity_movements(ledger, year, tb, element_of, gaap):
    """
    Einlagen and Entnahmen/Ausschüttungen of the year, from the equity accounts' movements (closing less
    opening, credit-positive), or from ledger.equity_movements(year) if the ledger has it. Refuses a
    movement it cannot classify.
    """
    groups, total = {"capital": ZERO, "earned": ZERO}, ZERO
    privat = {"deposits": ZERO, "withdrawals": ZERO}
    for a, element in element_of.items():
        r = tb[a]
        movement = -(r.closing - r.opening)
        if movement == 0:
            continue
        if element.endswith(".privateAccountSP.incomeUseDeposits"):        # a sole owner's Privateinlagen
            privat["deposits"] += movement
            total += movement
            continue
        if element.endswith(".privateAccountSP.incomeUseWithdrawals"):     # and Privatentnahmen
            privat["withdrawals"] -= movement
            total += movement
            continue
        chain = [element] + ebilanz_ancestors(gaap, element)
        kind = "capital" if any(c in EQUITY_CAPITAL for c in chain) else \
            "earned" if any(c in EQUITY_EARNED for c in chain) else None
        if kind is None:
            raise SystemExit(f"refused: account {a} ({element}) moved by {fmt(movement)} in {year}; the E-Bilanz cannot "
                             f"say whether that is an Einlage or an Entnahme")
        groups[kind] += movement
        total += movement
    if hasattr(ledger, "equity_movements"):
        given = ledger.equity_movements(year)
        contributions, withdrawals = Decimal(given.get("contributions", 0)), Decimal(given.get("distributions", 0))
        if contributions < 0 or withdrawals < 0 or contributions - withdrawals != total:
            raise SystemExit(f"refused: ledger.equity_movements gives Einlagen {fmt(contributions)} and Entnahmen "
                             f"{fmt(withdrawals)}, but the equity accounts moved by {fmt(total)} in {year}")
        return contributions, withdrawals
    capital, earned = groups["capital"], groups["earned"]
    if privat["deposits"] or privat["withdrawals"]:
        if capital or earned:
            raise SystemExit(f"refused: the owner's capital account moved by {fmt(capital + earned)} in {year} beside the "
                             "Privat accounts; book the year's Einlagen and Entnahmen on the Privat accounts only")
        return privat["deposits"], privat["withdrawals"]
    if earned > 0:
        raise SystemExit(f"refused: the profit or loss carried forward and the reserves rose by {fmt(earned)} in {year}; "
                         "a transfer within the equity (or last year's result booked during the year) cannot be told "
                         "from an Einlage: give the ledger an equity_movements(year) method (README.md)")
    if capital > 0 and earned < 0:
        raise SystemExit(f"refused: the capital rose by {fmt(capital)} and the profit carried forward or the reserves fell "
                         f"by {fmt(-earned)} in {year}; a capital increase from the company's own funds cannot be told "
                         "from an Einlage and a distribution: give the ledger an equity_movements(year) method (README.md)")
    return max(capital, ZERO), max(-capital, ZERO) + max(-earned, ZERO)


def ebilanz_figures(ledger, year, stammdaten_path, mapping_path=MAPPING_SKR03):
    """
    Every value the E-Bilanz carries, rolled up from the ledger through the taxonomy's calculation
    tree, and the Mussfelder without a value (NIL). Refuses an unmapped account, a mapping outside
    its Jahresabschluss line, and any total that differs from the Jahresabschluss.
    """
    stamm = read_stammdaten(stammdaten_path)
    sole_owner = is_sole_owner(stamm)
    form_column = "eu" if sole_owner else "kst"           # the taxonomy's legalFormEU or legalFormKSt
    net_income = "bs.eqLiab.equity.subscribed.privateAccountSP.netIncome" if sole_owner else "bs.eqLiab.equity.netIncome"
    shell = stamm["income_statement"]
    version, stamp, gaap, _ = ebilanz_taxonomy(year, shell)
    root = SHELLS[shell]["root"]
    anchors = {**BILANZ_ANCHOR, **GUV_ANCHOR[shell], **(SHORT_LINES_IN_FULL_GUV if sole_owner else {})}
    mapping_name = Path(mapping_path).name
    mapping = Mapping([mapping_path] + ([MAPPING_SKR03_SOLE_OWNER] if sole_owner else [])
                      + ([stamm["mapping_overrides"]] if stamm["mapping_overrides"] else []))
    for line in mapping.lines():
        if line["element"] == "-":
            continue
        for element in (e.strip() for alt in line["element"].split(";") for e in alt.split("|")):
            if element not in gaap:
                raise SystemExit(f"refused: {line['file']} maps {line['key']} to {element}, which taxonomy {version} "
                                 f"({SHELLS[shell]['title']}) does not have")
    tb = ledger.trial_balance(year)
    t = ledger.totals(year, tb)
    own, accounts_of, problems, equity_of = defaultdict(Decimal), defaultdict(list), [], {}
    for a, r in tb.items():
        position = ledger.position(a)
        if r.closing == 0 and not (r.opening != 0 and str(position).startswith("P.A")):
            continue
        anchor = anchors.get(position)
        line = mapping.line(a)
        balance = r.closing if r.closing != 0 else r.opening
        if line is None:
            problems.append(f"account {a} {ledger.account_name(a)} ({fmt(r.closing)}) has no line in {mapping_name}")
            continue
        if line["element"] == "-":
            problems.append(f"account {a} {ledger.account_name(a)} ({fmt(r.closing)}) is deliberately not mapped "
                            f"({line['file']} {line['key']}: {line['note']})")
            continue
        if anchor is None:
            problems.append(f"account {a} is on line {position}, which the {SHELLS[shell]['title']} does not know "
                            f"(lines: {', '.join(anchors)})")
            continue
        options = Mapping.candidates(line["element"], balance)
        element = next((e for e in options if below(gaap, e, anchor)), None)
        if element is None:
            # name the line the account's element does lie under (SKR03 class 3, Wareneingang, is Materialaufwand:
            # G3 in the short GuV, GKV5 in the full one)
            fits = [ln for ln, anc in anchors.items() if any(below(gaap, e, anc) for e in options)]
            problems.append(f"account {a} is on line {position} of the Jahresabschluss, but {' / '.join(options)} "
                            f"is not below {anchor}" + (f"; put the account on line {' or '.join(fits)}" if fits else ""))
            continue
        if anchor.startswith("bs.eqLiab.equity") or below(gaap, element, "bs.eqLiab.equity"):
            equity_of[a] = element
        if r.closing == 0:
            continue
        g = gaap[element]
        own[element] += r.closing if g["balance"] == "debit" else -r.closing
        accounts_of[element].append(a)
    if problems:
        raise SystemExit("refused: the E-Bilanz cannot place every account:\n  " + "\n  ".join(problems))
    # What no account holds: the result on the equity side, and a negative equity shown as the
    # 'nicht durch Eigenkapital gedeckter Fehlbetrag' on both sides (§ 268 Abs. 3 HGB).
    own[net_income] += t["result"]
    if t["deficit"] and sole_owner:
        raise SystemExit("refused: a sole owner's negative capital (bs.ass.deficitNotCoveredByCapital.privateAccountSP) "
                         "is not built yet")
    if t["deficit"]:
        own["bs.ass.deficitNotCoveredByCapital"] += t["deficit"]
        own["bs.eqLiab.equity.deficitNotCoveredByCapital"] += t["deficit"]
    children = defaultdict(list)
    for name, g in gaap.items():
        if g["parent"]:
            children[g["parent"]].append(name)
    values = {}

    def total(name):
        parts = [(int(gaap[c]["weight"]), total(c)) for c in children[name]]
        parts = [(w, v) for w, v in parts if v is not None]
        if name in own and parts:
            raise SystemExit(f"refused: {name} holds a figure of its own and figures below it; map to the positions below")
        if name in own:
            values[name] = own[name]
        elif parts:
            values[name] = sum((w * v for w, v in parts), Decimal(0))
        return values.get(name)

    for top in ("bs.ass", "bs.eqLiab", root):
        total(top)
    if sole_owner:
        # The steuerliche Gewinnermittlung: the result, plus what the ledger says is not deductible (the
        # Gewerbesteuer, § 4 Abs. 5b EStG; Bewirtung, § 4 Abs. 5 EStG; ...), each on a position below fpl.additions.
        own["fpl.netIncome"] = t["result"]
        additions = ledger.fiscal_additions(year) if hasattr(ledger, "fiscal_additions") else {}
        for element, amount in additions.items():
            if element not in gaap or not below(gaap, element, "fpl.additions"):
                raise SystemExit(f"refused: ledger.fiscal_additions names {element}, which is not below fpl.additions")
            if Decimal(amount):
                own[element] = own.get(element, ZERO) + Decimal(amount)
        total("fpl")
    # Betriebsvermögensvergleich (BVV): the Betriebsvermögen is the equity less the uncovered deficit
    # (ERiC rule 170405114), at the end of this year and of the year before. The Betriebsvermögen at the
    # start is the equity the year opened with (the openings of the equity accounts, which carry last
    # year's result), so the year needs no books of the year before. Einlagen and Entnahmen/Ausschüttungen
    # come from the equity accounts' movements (equity_movements); without any they are sent as NIL, as is
    # the Kapitalanpassung. The result is rolled up through the calculation tree and must equal the GuV
    # result (rules 170405109/170405110).
    opening_equity = -sum((tb[a].opening for a in equity_of), Decimal(0))
    contributions, withdrawals = equity_movements(ledger, year, tb, equity_of, gaap)
    own["BVV.profitLoss.assetsCurrentYear"] = (values.get("bs.eqLiab.equity") or Decimal(0)) \
        - (values.get("bs.ass.deficitNotCoveredByCapital") or Decimal(0))
    own["BVV.profitLoss.assetsPreviousYear.assets"] = opening_equity
    if contributions:
        own["BVV.profitLoss.contribution"] = contributions
    if withdrawals:
        own["BVV.profitLoss.withdrawalDistrib"] = withdrawals
    total("BVV.profitLoss")
    stray = [n for n in own if n not in values]
    if stray:
        raise SystemExit(f"refused: {', '.join(stray)} do not roll up into the Bilanz or the GuV")
    # The cross-checks: the E-Bilanz must say what the adopted Jahresabschluss says.
    expected = {"bs.ass": t["aktiva"], "bs.eqLiab": t["passiva"], root: t["result"],
                net_income: t["result"], "bs.ass.deficitNotCoveredByCapital": t["deficit"],
                "bs.eqLiab.equity": max(t["equity"], Decimal(0)), "BVV.profitLoss": t["result"],
                "BVV.profitLoss.assetsCurrentYear": t["equity"]}
    unknown = [code for code in t["by_position"] if code not in anchors]
    if unknown:
        raise SystemExit(f"refused: the Jahresabschluss has lines {', '.join(unknown)}, which the "
                         f"{SHELLS[shell]['title']} does not know (lines: {', '.join(anchors)})")
    used = {anchors[code] for code in t["by_position"]}
    by_anchor = defaultdict(Decimal)          # a line's anchor holds its own amount and that of every finer line below it
    for code, amount in t["by_position"].items():
        a = anchors[code]
        for anchor in used:
            if below(gaap, a, anchor):
                by_anchor[anchor] += amount
    for anchor in used:                       # the result is shown beside a line whose taxonomy position holds it
        if below(gaap, net_income, anchor):   # (a sole owner's netIncome lies below the capital account)
            by_anchor[anchor] += t["result"]
    expected.update(by_anchor)
    mismatches = [f"{name}: E-Bilanz {fmt(values.get(name) or Decimal(0))}, Jahresabschluss {fmt(amount)}"
                  for name, amount in expected.items() if (values.get(name) or Decimal(0)) != amount]
    if values.get("bs.ass") != values.get("bs.eqLiab"):
        mismatches.append(f"Aktiva {fmt(values.get('bs.ass') or 0)} != Passiva {fmt(values.get('bs.eqLiab') or 0)}")
    if mismatches:
        raise SystemExit("refused: the E-Bilanz does not tie to the Jahresabschluss:\n  " + "\n  ".join(mismatches))
    # The Mussfelder for a corporation the books have no figure for: sent without a value.
    excluded_kinds = EBILANZ_ALWAYS_EXCLUDED | (EBILANZ_NOT_PERMITTED[stamm["accounting_standard"]]
                                                if EBILANZ_ONLY_CORPORATION_MUSSFELDER else set())
    not_permitted = [n for n in values if {k.strip() for k in gaap[n]["not_permitted"].split(",") if k.strip()}
                     & EBILANZ_NOT_PERMITTED[stamm["accounting_standard"]]]
    if not_permitted:
        raise SystemExit(f"refused: {', '.join(not_permitted)} may carry no value in a {stamm['accounting_standard']} balance sheet")

    foreign = [n for n in values if gaap[n][form_column] != "1"]
    if foreign:
        whom = "an Einzelunternehmen (legal form EU" if sole_owner else "a corporation (legal form KSt"
        raise SystemExit(f"refused: {', '.join(foreign)} may carry no value for {whom} not marked in the taxonomy; "
                         f"ERiC rule 170185125)")
    not_valid = ERIC_NOT_VALID.get(version, frozenset())

    def relevant(name):
        g = gaap.get(name)
        if g is None:
            return True
        for_us = g[form_column] == "1" or not EBILANZ_ONLY_CORPORATION_MUSSFELDER
        return for_us and not ({k.strip() for k in g["not_permitted"].split(",") if k.strip()} & excluded_kinds)

    nil = []
    for name, g in gaap.items():
        if name in values or g["requirement"] not in EBILANZ_REQUIRED or g["abstract"] == "true" \
                or g.get("dimensional") == "1" or name in not_valid:
            continue
        chain = ebilanz_ancestors(gaap, name) if g["parent"] else ([g["pres_parent"]] if g["pres_parent"] else [])
        if relevant(name) and all(relevant(a) for a in chain):
            if g["nillable"] != "true":
                raise SystemExit(f"refused: the Mussfeld {name} has no value and may not be sent empty")
            nil.append(name)
    # The Kontennachweis: one entry per account on the position it was mapped to, its share of the value.
    kontennachweis = []
    if stamm["kontennachweis"]:
        for name, g in gaap.items():
            for a in accounts_of.get(name, []):
                closing = tb[a].closing
                kontennachweis.append((name, a, ledger.account_name(a) or f"Konto {a}",
                                       closing if g["balance"] == "debit" else -closing))
    return {"version": version, "stamp": stamp, "values": values, "nil": nil, "totals": t, "gaap": gaap,
            "accounts_of": dict(accounts_of), "tb": tb, "stammdaten": stamm, "shell": shell, "root": root,
            "contributions": contributions, "withdrawals": withdrawals, "kontennachweis": kontennachweis,
            "sole_owner": sole_owner, "net_income": net_income}


def xml_text(value):
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def ebilanz_gcd(year, figures, status, approved_on, today):
    """The Stammdaten (GCD module) in the order and nesting the de-gcd schema prescribes."""
    s = figures["stammdaten"]
    st13 = steuernummer_13(s["steuernummer"], s["land"])
    sole_owner = figures["sole_owner"]
    micro_guv = figures["shell"] == "microbilg"

    def item(name, value):
        if value is None or value == "":
            return f'<de-gcd:{name} xsi:nil="true" contextRef="D"/>' if value is None else f'<de-gcd:{name} contextRef="D"/>'
        return f'<de-gcd:{name} contextRef="D">{xml_text(value)}</de-gcd:{name}>'

    def tup(name, *inner):
        return [f"<de-gcd:{name}>", *["  " + line for part in inner for line in (part if isinstance(part, list) else [part])],
                f"</de-gcd:{name}>"]

    included = {"B", "BVV", SHELLS[figures["shell"]]["part"]} | ({"KS"} if figures["kontennachweis"] else set()) \
        | ({"SGE"} if sole_owner else set())
    # Every report part the GCD module marks Mussfeld is listed, announced or NIL (ERiC 170155092), and the MicroBilG GuV.
    elements = ["B", "BAL", "BVV", "EB", "EV", "GuV", "GuVMicroBilG", "KKE", "SGE", "SGEP", "STU"] \
        + (["KS"] if figures["kontennachweis"] else [])
    lines = [item("genInfo.doc.id.generationDate", today.isoformat())]
    lines += tup("genInfo.report.id.reportType", item("genInfo.report.id.reportType.reportType.JA", ""))
    lines += tup("genInfo.report.id.reportStatus", item(f"genInfo.report.id.reportStatus.reportStatus.{status}", ""))
    # dateofapproval is the date of the Feststellung or Billigung (§ 328 Abs. 1a HGB): a corporation's members'
    # resolution. A sole owner adopts nothing; his E-Bilanz is final by its status E alone (Leitfaden 6.9, B.14.3.1.1).
    if approved_on and not sole_owner:
        lines.append(item("genInfo.report.id.reportStatus.reportStatus.dateofapproval", approved_on.isoformat()))
    lines += tup("genInfo.report.id.revisionStatus", item("genInfo.report.id.revisionStatus.revisionStatus.E", ""))
    lines += tup("genInfo.report.id.reportElement",
                 *[item(f"genInfo.report.id.reportElement.reportElements.{e}", "" if e in included else None) for e in elements])
    if s["size_class"] == "KstK":           # a Kleinstkapitalgesellschaft's notes stand under its balance sheet
        lines += tup("genInfo.report.id.reportElement.allocation.notesMicroBilG",
                     item("genInfo.report.id.reportElement.allocation.notesMicroBilG.toBalance", ""))
    lines += tup("genInfo.report.id.statementType", item("genInfo.report.id.statementType.statementType.E", ""))
    # Mussfelder for partnerships, NIL for a corporation (as in ERiC's 6.8 GmbH example).
    lines += tup("genInfo.report.id.statementType.tax", item("genInfo.report.id.statementType.tax.statementTypeTax.GHB", None))
    lines.append(item("genInfo.report.id.incomeStatementendswithBalProfit", "false"))
    lines += tup("genInfo.report.id.accountingStandard",
                 item(f"genInfo.report.id.accountingStandard.accountingStandard.{s['accounting_standard']}", ""))
    lines += tup("genInfo.report.id.specialAccountingStandard", item("genInfo.report.id.specialAccountingStandard.K", ""))
    lines += tup("genInfo.report.id.incomeStatementFormat", item("genInfo.report.id.incomeStatementFormat.incomeStatementFormat.GKV", ""))
    lines += tup("genInfo.report.id.consolidationRange", item("genInfo.report.id.consolidationRange.consolidationRange.EA", ""))
    lines += tup("genInfo.report.id.accordingTo", item("genInfo.report.id.accordingTo.name", None),
                 tup("genInfo.report.id.accordingTo.idNo", item("genInfo.company.id.idNo.type.companyId.ST13", None),
                     item("genInfo.company.id.idNo.type.companyId.BF4", None)),
                 item("genInfo.report.id.accordingTo.yearEnd", None))
    lines += [item("genInfo.report.period.fiscalYearBegin", f"{year}-01-01"),
              item("genInfo.report.period.fiscalYearEnd", f"{year}-12-31"),
              item("genInfo.report.period.balSheetClosingDate", f"{year}-12-31"),
              item("genInfo.report.period.fiscalPreviousYearBegin", f"{year - 1}-01-01"),
              item("genInfo.report.period.fiscalPreviousYearEnd", f"{year - 1}-12-31"),
              item("genInfo.report.period.balSheetClosingDatePreviousYear", f"{year - 1}-12-31"),
              item("genInfo.company.id.name", s["company_name"])]
    lines += tup("genInfo.company.id.legalStatus", item(f"genInfo.company.id.legalStatus.legalStatus.{s['legal_status']}", ""))
    lines += [item("genInfo.company.id.location", "Firmensitz"),
              item("genInfo.company.id.location.street", s["street"]),
              item("genInfo.company.id.location.houseNo", s["house_no"]),
              item("genInfo.company.id.location.zipCode", s["zip"]),
              item("genInfo.company.id.location.city", s["city"]),
              item("genInfo.company.id.location.country", s["country"])]
    lines += tup("genInfo.company.id.idNo",
                 item("genInfo.company.id.idNo.type.companyId.HRN", s.get("register_number") or None),
                 item("genInfo.company.id.idNo.type.companyId.UID", s.get("ust_idnr") or None),
                 item("genInfo.company.id.idNo.type.companyId.ST13", st13),
                 item("genInfo.company.id.idNo.type.companyId.STID", None),
                 item("genInfo.company.id.idNo.type.companyId.STWID", None),
                 item("genInfo.company.id.idNo.type.companyId.BF4", st13[:4]))
    if not sole_owner:                      # §§ 267, 267a HGB classify Kapitalgesellschaften only
        size, bs_scope = s["size_class"], SIZE_CLASSES[s["size_class"]][1]
        is_scope = "Kst" if micro_guv else ("G" if size == "GK" else "M")
        lines += tup("genInfo.company.id.sizeClass", item(f"genInfo.company.id.sizeClass.sizeClass.{size}", ""))
        lines += tup("genInfo.company.id.reportedSizeClassBs", item(f"genInfo.company.id.reportedSizeClassBs.{bs_scope}", ""))
        lines += tup("genInfo.company.id.reportedSizeClassIs", item(f"genInfo.company.id.reportedSizeClassIs.{is_scope}", ""))
    lines.append(item("genInfo.company.id.business", s.get("business") or None))
    lines += tup("genInfo.company.id.incomeClassification", item(f"genInfo.company.id.incomeClassification.{s['income_classification']}", ""))
    lines += tup("genInfo.company.id.entityWithTaxablePurposeBusiness", item("genInfo.company.id.entityWithTaxablePurposeBusiness.normal", None))
    lines += tup("genInfo.company.id.domesticBranchOfForeignCompany", item("genInfo.company.id.domesticBranchOfForeignCompany.other", None))
    lines.append(item("genInfo.company.id.optionKStGs1a", None))     # § 1a KStG: a partnership's option only
    # A sole owner's business has no Gesellschafter, but ERiC asks for the tuple's Mussfelder whatever the legal
    # form (rule 170155092, tried with ERiC 45): they are sent without a value (NIL), the tuple's form NPP.
    owner = (lambda key, value=None: value) if sole_owner else (lambda key, value=None: s[key] if value is None else value)
    numerator, _, denominator = (None, None, None) if sole_owner else s["shareholder_share"].partition("/")
    lines += tup("genInfo.company.id.shareholder",
                 item("genInfo.company.id.shareholder.name", owner("shareholder_name")),
                 item("genInfo.company.id.shareholder.id", None if sole_owner else "0001"),
                 tup("genInfo.company.id.shareholder.group", item("genInfo.company.id.shareholder.group.genPartnerFullyLiable", None)),
                 f'<de-gcd:genInfo.company.id.shareholder.currentnumber xsi:nil="true" contextRef="D" unitRef="PURE"/>',
                 item("genInfo.company.id.shareholder.taxnumber", s.get("shareholder_taxnumber") or None),
                 item("genInfo.company.id.shareholder.taxid", s.get("shareholder_taxid") or None),
                 item("genInfo.company.id.shareholder.WID", None),
                 tup("genInfo.company.id.shareholder.legalStatus",
                     item(f"genInfo.company.id.shareholder.legalStatus.legalStatus.{'NPP' if sole_owner else s['shareholder_legal_status']}",
                          None if sole_owner else "")),
                 tup("genInfo.company.id.shareholder.ShareDivideKey",
                     item("genInfo.company.id.shareholder.ShareDivideKey.numerator", numerator),
                     item("genInfo.company.id.shareholder.ShareDivideKey.denominator", denominator)),
                 item("genInfo.company.id.shareholder.SpecialBalanceRequired", None),
                 item("genInfo.company.id.shareholder.extensionRequired", None))
    return lines, st13


def ebilanz_amount(value):
    return f"{value.quantize(Decimal('0.01'))}"


def ebilanz_instance(ledger, year, stammdaten_path, preliminary=False, today=None, mapping_path=MAPPING_SKR03):
    """The XBRL instance and the figures behind it. Final ('endgültig') only for adopted accounts (ledger.adopted_on)."""
    today = today or date.today()
    if preliminary:
        ledger.refuse_unless_clean(year, "an E-Bilanz")
        status, approved_on = "V", None
    else:
        status, approved_on = "E", ledger.adopted_on(year)
    figures = ebilanz_figures(ledger, year, stammdaten_path, mapping_path)
    stamp, gaap = figures["stamp"], figures["gaap"]
    gcd_lines, st13 = ebilanz_gcd(year, figures, status, approved_on, today)
    _, _, _, gcd = ebilanz_taxonomy(year)
    unknown = sorted({n for n in re.findall(r"<de-gcd:([\w.]+)", "\n".join(gcd_lines)) if n not in gcd})
    if unknown:
        raise SystemExit(f"refused: the GCD module {figures['version']} has no element {', '.join(unknown)}")
    schema = SHELLS[figures["shell"]]["schema"].format(stamp=stamp)
    entity = f'<xbrli:entity><xbrli:identifier scheme="http://www.rzf-nrw.de/Steuernummer">{st13}</xbrli:identifier></xbrli:entity>'
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<xbrli:xbrl ' + " ".join(f'xmlns:{k}="{v}"' for k, v in NS.items())
           + f' xmlns:de-gcd="http://www.xbrl.de/taxonomies/de-gcd-{stamp}"'
           + f' xmlns:de-gaap-ci="http://www.xbrl.de/taxonomies/de-gaap-ci-{stamp}">',
           f'  <link:schemaRef xlink:type="simple" xlink:href="http://www.xbrl.de/taxonomies/de-gcd-{stamp}/de-gcd-{stamp}-shell.xsd"/>',
           f'  <link:schemaRef xlink:type="simple" xlink:href="http://www.xbrl.de/taxonomies/de-gaap-ci-{stamp}/{schema}"/>',
           f'  <xbrli:context id="D">{entity}<xbrli:period><xbrli:startDate>{year}-01-01</xbrli:startDate>'
           f'<xbrli:endDate>{year}-12-31</xbrli:endDate></xbrli:period></xbrli:context>',
           f'  <xbrli:context id="I">{entity}<xbrli:period><xbrli:instant>{year}-12-31</xbrli:instant></xbrli:period></xbrli:context>',
           f'  <xbrli:context id="{ANLAGENSPIEGEL[0]}">{entity}<xbrli:period><xbrli:startDate>{year}-01-01</xbrli:startDate>'
           f'<xbrli:endDate>{year}-12-31</xbrli:endDate></xbrli:period><xbrli:scenario>'
           + "".join(f'<xbrldi:explicitMember dimension="de-gaap-ci:{d}">de-gaap-ci:{m}</xbrldi:explicitMember>'
                     for d, m in ANLAGENSPIEGEL[2]) + '</xbrli:scenario></xbrli:context>',
           '  <xbrli:unit id="EUR"><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unit>',
           '  <xbrli:unit id="PURE"><xbrli:measure>xbrli:pure</xbrli:measure></xbrli:unit>']
    out += ["  " + line for line in gcd_lines]
    for name, g in gaap.items():                       # in the taxonomy's own order
        context = "I" if g["period"] == "instant" else "D"
        if name in figures["values"]:
            out.append(f'  <de-gaap-ci:{name} contextRef="{context}" unitRef="EUR" decimals="2">'
                       f'{ebilanz_amount(figures["values"][name])}</de-gaap-ci:{name}>')
        elif name in figures["nil"]:
            unit = ' unitRef="EUR"' if g["type"] == "xbrli:monetaryItemType" else ""
            out.append(f'  <de-gaap-ci:{name} xsi:nil="true" contextRef="{context}"{unit}/>')
    out.append(f'  <de-gaap-ci:{ANLAGENSPIEGEL[1]} xsi:nil="true" contextRef="{ANLAGENSPIEGEL[0]}" unitRef="EUR"/>')
    # The Kontennachweis (ERiC's 6.8 example HandelsbilanzGastronom_PersG.xml): every item in the duration
    # context, the position as a QName with the de-gaap-ci prefix (ERiC rule 170195098).
    for name, account, description, amount in figures["kontennachweis"]:
        p = "detailedInformation.accountbalances"
        out += [f"  <de-gaap-ci:{KONTENNACHWEIS}>",
                f'    <de-gaap-ci:{p}.positionName contextRef="D">de-gaap-ci:{name}</de-gaap-ci:{p}.positionName>',
                f'    <de-gaap-ci:{p}.accountNumber contextRef="D">{xml_text(account)}</de-gaap-ci:{p}.accountNumber>',
                f'    <de-gaap-ci:{p}.accountDescription contextRef="D">{xml_text(description)}</de-gaap-ci:{p}.accountDescription>',
                f'    <de-gaap-ci:{p}.amount contextRef="D" unitRef="EUR" decimals="2">{ebilanz_amount(amount)}</de-gaap-ci:{p}.amount>',
                f"  </de-gaap-ci:{KONTENNACHWEIS}>"]
    out.append("</xbrli:xbrl>")
    figures.update(status=status, approved_on=approved_on, st13=st13)
    return "\n".join(out) + "\n", figures


def ebilanz_document(year, figures):
    """What the E-Bilanz says, readable: every position with a value, and the Mussfelder sent empty."""
    gaap, values, s = figures["gaap"], figures["values"], figures["stammdaten"]
    t, root, micro_guv = figures["totals"], figures["root"], figures["shell"] == "microbilg"
    status = "endgültig, " + adoption_words(s, figures["approved_on"]) \
        if figures["status"] == "E" else "vorläufig (nicht zur Übermittlung)"
    view = "steuerliche Sicht nach MicroBilG" if micro_guv else "steuerliche Sicht, GuV nach dem Gesamtkostenverfahren"
    parts = "Bilanz, GuV nach MicroBilG, steuerlicher Betriebsvermögensvergleich" if micro_guv \
        else "Bilanz, GuV (Gesamtkostenverfahren), steuerlicher Betriebsvermögensvergleich"
    if figures["kontennachweis"]:
        parts += ", Kontensalden (Kontennachweis)"
    out = [f"# E-Bilanz {year} — Inhalt der Übermittlung", "",
           f"{s['company_name']} · Steuernummer {s['steuernummer']} (ELSTER: {figures['st13']}) · "
           f"Wirtschaftsjahr 01.01.–31.12.{year} · HGB-Taxonomie {figures['version']} ({figures['stamp']}), "
           f"Kerntaxonomie, {view} · Bilanzierungsstandard {s['accounting_standard']} · "
           f"Berichtsbestandteile: {parts} · Status: {status}.", "",
           f"Datei: `E-Bilanz-{year}.xbrl` (XBRL-Instanz). Die Werte stammen aus dem Hauptbuch; jede Summe ist über den "
           "Rechenbaum der Taxonomie gebildet und gegen den Jahresabschluss geprüft.", ""]
    guv_title = f"Gewinn- und Verlustrechnung {year} (MicroBilG)" if micro_guv \
        else f"Gewinn- und Verlustrechnung {year} (Gesamtkostenverfahren)"
    shown = (("B", f"Bilanz zum 31.12.{year}"), ("GuV", guv_title), ("BVV", f"Steuerlicher Betriebsvermögensvergleich {year}")) \
        + ((("SGE", f"Steuerliche Gewinnermittlung {year}"),) if figures["sole_owner"] else ())
    for part, title in shown:
        out += [f"## {title}", "", "| Position | Taxonomie-Element | Konten | Wert |", "|---|---|---|---:|"]
        for name, g in gaap.items():
            if g["part"] == part and name in values:
                depth = len(ebilanz_ancestors(gaap, name))
                label = (" " * depth) + g["label"].replace("|", "/")      # em spaces: Markdown keeps them
                label = f"**{label}**" if depth == 0 else label
                accounts = ", ".join(figures["accounts_of"].get(name, []))
                out.append(f"| {label} | `{name}` | {accounts} | {fmt(values[name])} |")
        out.append("")
    out += ["## Abgleich mit dem Jahresabschluss", "",
            f"- Summe Aktiva = Summe Passiva = {fmt(values['bs.ass'])} (Bilanzsumme laut Jahresabschluss {fmt(t['aktiva'])}).",
            f"- Jahresergebnis der GuV {fmt(values[root])} = Jahresergebnis in der Bilanz "
            f"{fmt(values[figures['net_income']])} = Ergebnis des Betriebsvermögensvergleichs "
            f"{fmt(values['BVV.profitLoss'])}.",
            f"- Betriebsvermögen = Eigenkapital abzüglich des nicht gedeckten Fehlbetrags: "
            f"{fmt(values['BVV.profitLoss.assetsCurrentYear'])} am 31.12.{year}, "
            f"{fmt(values['BVV.profitLoss.assetsPreviousYear.assets'])} am 31.12.{year - 1}."]
    if figures["contributions"]:
        out.append(f"- Einlagen im Wirtschaftsjahr (Zunahme von gezeichnetem Kapital und Kapitalrücklage): "
                   f"{fmt(figures['contributions'])}.")
    if figures["withdrawals"]:
        out.append(f"- Entnahmen / Ausschüttungen im Wirtschaftsjahr (Abnahme von Kapital, Vortrag oder Rücklagen): "
                   f"{fmt(figures['withdrawals'])}.")
    out += ["- Jede Zeile des Jahresabschlusses ist gleich der Taxonomie-Position, unter der ihre Konten liegen.",
            "- Steuerbilanz = Handelsbilanz (Einheitsbilanz): keine Überleitungsrechnung." if s["accounting_standard"] == "HAOE"
            else "- Bilanzierungsstandard AO (deutsches Steuerrecht): die Bilanz ist eine Steuerbilanz, keine Handelsbilanz."
            if s["accounting_standard"] == "AO" else f"- Bilanzierungsstandard {s['accounting_standard']}.",
            (f"- Steuerliche Gewinnermittlung (fpl): Jahresergebnis {fmt(values['fpl.netIncome'])}, steuerlicher Gewinn "
             f"{fmt(values['fpl'])} (nach den Hinzurechnungen nicht abziehbarer Ausgaben)." if figures["sole_owner"] else
             "- Steuerliche Gewinnermittlung (fpl): für eine Kapitalgesellschaft rechtsformfremd, alle Positionen ohne "
             "Wert; der steuerliche Gewinn steht in der Körperschaftsteuererklärung."),
            "- Anlagenspiegel (brutto): ohne Werte übermittelt (eine NIL-Angabe zum Anlagevermögen, wie ERiCs "
            "Beispiel einer GmbH).", *[f"- Warnung: {w}." for w in s.get("warnings", [])], "",
            f"## Mussfelder ohne Wert ({len(figures['nil'])}, als NIL übermittelt)", "",
            "Diese Pflichtpositionen kommen in den Büchern nicht vor; sie werden ohne Wert übermittelt "
            "(BMF-Schreiben vom 28.09.2011, Rn. 16).", ""]
    for part, title in (("B", "Bilanz"), ("GuV", "GuV"), ("BVV", "Betriebsvermögensvergleich"),
                        ("EV", "Ergebnisverwendung"), ("KKE", "Kapitalkontenentwicklung"),
                        ("SGE", "Steuerliche Gewinnermittlung"), ("SGEP", "Steuerliche Gewinnermittlung bei Feststellungsverfahren"),
                        ("SGEB", "Steuerliche Gewinnermittlung für besondere Fälle"), ("AH", "Anhang")):
        names = [n for n in figures["nil"] if gaap[n]["part"] == part]
        if names or part in ("B", "GuV", "BVV"):
            out += [f"**{title}** ({len(names)}): " + ", ".join(f"`{n}`" for n in names), ""]
    if figures["kontennachweis"]:
        out += [f"## Kontennachweis ({len(figures['kontennachweis'])} Konten)", "",
                "| Taxonomie-Element | Konto | Bezeichnung | Betrag |", "|---|---|---|---:|"]
        out += [f"| `{name}` | {a} | {d.replace('|', '/')} | {fmt(amount)} |" for name, a, d, amount in figures["kontennachweis"]]
        out.append("")
    out += ["## Stammdaten (GCD)", "", "| Feld | Wert |", "|---|---|"]
    for key in ("company_name", "legal_status", "street", "house_no", "zip", "city", "country", "steuernummer",
                "register_number", "ust_idnr", "business", "income_classification", "accounting_standard",
                "shareholder_name", "shareholder_legal_status", "shareholder_share", "shareholder_taxnumber", "shareholder_taxid"):
        out.append(f"| {key} | {s.get(key) or '(leer, NIL)'} |")
    if not (micro_guv and s["size_class"] == "KstK") and not figures["sole_owner"]:
        out.append(f"| size_class | {s['size_class']} |")
        out.append(f"| income_statement | {s['income_statement']} |")
    return "\n".join(out) + "\n"


def generate(ledger, year, stammdaten_path, preliminary=False, today=None, mapping_path=MAPPING_SKR03):
    """The whole E-Bilanz of `year`: (xbrl text, markdown text, figures). The caller writes the files."""
    xbrl, figures = ebilanz_instance(ledger, year, stammdaten_path, preliminary, today, mapping_path)
    return xbrl, ebilanz_document(year, figures), figures
