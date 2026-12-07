"""
ebilanz -- the E-Bilanz (§ 5b EStG) of a German Kleinstkapitalgesellschaft as an XBRL instance of the
HGB taxonomy (Kerntaxonomie, fiscal MicroBilG shell), and a readable Markdown summary of it.

The module keeps no books. It is handed a *ledger* object by the bookkeeping program that calls it
(see README.md, "The interface") and returns text; the caller writes the files.

    import ebilanz
    xbrl, md, figures = ebilanz.generate(ledger, 2025, stammdaten_path, preliminary=False)

The figures are the adopted Jahresabschluss's: each account's closing goes to the taxonomy position
the mapping names (mapping-skr03.csv by default), every total above it is rolled up through the
taxonomy's own calculation tree (taxonomy-<version>.csv, extracted by taxonomy.py), and the result
is checked against the ledger's Jahresabschluss totals position by position. The Mussfelder the
books have no figure for are sent empty (NIL), as the BMF letter of 28.09.2011, Rn. 16, asks. The
Stammdaten (GCD module) come from the caller's stammdaten CSV. docs.md has the sources; eric_send.py
takes the file to ERiC (ELSTER's library); validate.py checks it without ERiC.
"""
import csv
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = (HERE / "VERSION").read_text(encoding="utf-8").strip() if (HERE / "VERSION").exists() else "unknown"
MAPPING_SKR03 = HERE / "mapping-skr03.csv"

# The version each fiscal year must use (BMF-Schreiben 27.05.2024: 6.8 for years beginning after 31.12.2024).
EBILANZ_TAXONOMY = {2025: ("6.8", "2024-04-01")}
# The lines of the Jahresabschluss (Kleinstkapitalgesellschaft, § 266 Abs. 1 S. 4 and § 275 Abs. 5 HGB)
# the ledger's position() answers with, and where each lives in the taxonomy: every account's element
# must lie below the anchor of the account's line, so a mapping cannot move a figure between lines.
EBILANZ_ANCHOR = {
    "A.I": "bs.ass.fixAss.intan", "A.II": "bs.ass.fixAss.tan",
    "B.II": "bs.ass.currAss.receiv", "B.IV": "bs.ass.currAss.cashEquiv",
    "P.A.I": "bs.eqLiab.equity.subscribed", "P.A.IV": "bs.eqLiab.equity.retainedEarnings",
    "P.B": "bs.eqLiab.accruals", "P.C1": "bs.eqLiab.liab.shareholders", "P.C2": "bs.eqLiab.liab.other",
    "G1": "ismi.netIncome.netSales", "G2": "ismi.netIncome.otherOpRevenue", "G3": "ismi.netIncome.materialServices",
    "G4": "ismi.netIncome.staff", "G5": "ismi.netIncome.deprAmort", "G6": "ismi.netIncome.otherCost",
    "G7": "ismi.netIncome.otherCost", "G8": "ismi.netIncome.tax", "G9": "ismi.netIncome.tax",
}
EBILANZ_ROOTS = ("bs.ass", "bs.eqLiab", "ismi.netIncome")
# The steuerlicher Betriebsvermögensvergleich: ERiC requires it whenever a GuV is announced (rule 170205066).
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
EBILANZ_STAMMDATEN = ("company_name", "legal_status", "street", "house_no", "zip", "city", "country", "steuernummer",
                      "land", "income_classification", "accounting_standard", "shareholder_name",
                      "shareholder_legal_status", "shareholder_share")
NS = {"xbrli": "http://www.xbrl.org/2003/instance", "link": "http://www.xbrl.org/2003/linkbase",
      "xlink": "http://www.w3.org/1999/xlink", "xsi": "http://www.w3.org/2001/XMLSchema-instance",
      "iso4217": "http://www.xbrl.org/2003/iso4217"}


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


def ebilanz_taxonomy(year):
    if year not in EBILANZ_TAXONOMY:
        raise SystemExit(f"refused: no taxonomy version is set for fiscal year {year} (EBILANZ_TAXONOMY)")
    version, stamp = EBILANZ_TAXONOMY[year]
    gaap = {r["element"]: r for r in read_reference_csv(HERE / f"taxonomy-{version}.csv")}
    gcd = {r["element"]: r for r in read_reference_csv(HERE / f"gcd-{version}.csv")}
    return version, stamp, gaap, gcd


def read_stammdaten(path):
    """The company's GCD facts: a CSV key,value[,note]. Refuses a missing file or a missing required key."""
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"refused: no Stammdaten file {path}")
    with path.open(newline="", encoding="utf-8") as f:
        rows = {r["key"]: (r["value"] or "").strip() for r in csv.DictReader(f)}
    missing = [k for k in EBILANZ_STAMMDATEN if not rows.get(k)]
    if missing:
        raise SystemExit(f"refused: {path.name} has no value for {', '.join(missing)}")
    if rows["accounting_standard"] not in EBILANZ_NOT_PERMITTED:
        raise SystemExit(f"refused: accounting_standard {rows['accounting_standard']} is not one of "
                         f"{', '.join(EBILANZ_NOT_PERMITTED)}")
    return rows


def read_mapping(path=MAPPING_SKR03):
    """account -> taxonomy element, from a CSV account,element[,note]."""
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"refused: no mapping file {path}")
    with path.open(newline="", encoding="utf-8") as f:
        return {r["account"]: r["element"].strip() for r in csv.DictReader(f)}


def steuernummer_13(number, land):
    """The 13-digit ELSTER form of a Steuernummer. Only Berlin's rule is known here: FF/BBB/UUUUP -> 11FF0BBBUUUUP."""
    if land != "Berlin":
        raise SystemExit(f"refused: the 13-digit Steuernummer is only derived for Berlin, not {land}")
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


def ebilanz_figures(ledger, year, stammdaten_path, mapping_path=MAPPING_SKR03):
    """
    Every value the E-Bilanz carries, rolled up from the ledger through the taxonomy's calculation
    tree, and the Mussfelder without a value (NIL). Refuses an unmapped account, a mapping outside
    its Jahresabschluss line, and any total that differs from the Jahresabschluss.
    """
    version, stamp, gaap, _ = ebilanz_taxonomy(year)
    stamm = read_stammdaten(stammdaten_path)
    mapping_name = Path(mapping_path).name
    mapping = read_mapping(mapping_path)
    for account, element in mapping.items():
        if element not in gaap:
            raise SystemExit(f"refused: {mapping_name} maps {account} to {element}, which taxonomy {version} does not have")
    tb = ledger.trial_balance(year)
    t = ledger.totals(year, tb)
    own, accounts_of, problems = defaultdict(Decimal), defaultdict(list), []
    for a, r in tb.items():
        if r.closing == 0:
            continue
        element = mapping.get(a)
        if element is None:
            problems.append(f"account {a} {ledger.account_name(a)} ({fmt(r.closing)}) has no line in {mapping_name}")
            continue
        position = ledger.position(a)
        anchor = EBILANZ_ANCHOR.get(position)
        if anchor is None or (element != anchor and anchor not in ebilanz_ancestors(gaap, element)):
            problems.append(f"account {a} is on line {position} of the Jahresabschluss, but {element} is not below {anchor}")
            continue
        g = gaap[element]
        own[element] += r.closing if g["balance"] == "debit" else -r.closing
        accounts_of[element].append(a)
    if problems:
        raise SystemExit("refused: the E-Bilanz cannot place every account:\n  " + "\n  ".join(problems))
    # What no account holds: the result on the equity side, and a negative equity shown as the
    # 'nicht durch Eigenkapital gedeckter Fehlbetrag' on both sides (§ 268 Abs. 3 HGB).
    own["bs.eqLiab.equity.netIncome"] += t["result"]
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

    for root in EBILANZ_ROOTS:
        total(root)
    # Betriebsvermögensvergleich (BVV): the Betriebsvermögen is the equity less the uncovered deficit
    # (ERiC rule 170405114), at the end of this year and of the year before; no Einlagen, Entnahmen or
    # Kapitalanpassung are booked to equity, so they are sent as NIL. Its result is rolled up through the
    # calculation tree and must equal the GuV result (rule 170405110).
    # The Betriebsvermögen at the start is the equity the year opened with (the openings of the capital
    # and the profit or loss carried forward), so the year needs no books of the year before.
    opening_equity = -sum((r.opening for a, r in ledger.trial_balance(year).items()
                           if ledger.position(a) in ("P.A.I", "P.A.IV")), Decimal(0))
    own["BVV.profitLoss.assetsCurrentYear"] = (values.get("bs.eqLiab.equity") or Decimal(0)) \
        - (values.get("bs.ass.deficitNotCoveredByCapital") or Decimal(0))
    own["BVV.profitLoss.assetsPreviousYear.assets"] = opening_equity
    total("BVV.profitLoss")
    stray = [n for n in own if n not in values]
    if stray:
        raise SystemExit(f"refused: {', '.join(stray)} do not roll up into the Bilanz or the GuV")
    # The cross-checks: the E-Bilanz must say what the adopted Jahresabschluss says.
    expected = {"bs.ass": t["aktiva"], "bs.eqLiab": t["passiva"], "ismi.netIncome": t["result"],
                "bs.eqLiab.equity.netIncome": t["result"], "bs.ass.deficitNotCoveredByCapital": t["deficit"],
                "bs.eqLiab.equity": max(t["equity"], Decimal(0)), "BVV.profitLoss": t["result"],
                "BVV.profitLoss.assetsCurrentYear": t["equity"]}
    by_anchor = defaultdict(Decimal)          # G6/G7 and G8/G9 share one line of the MicroBilG GuV
    for code, amount in t["by_position"].items():
        by_anchor[EBILANZ_ANCHOR[code]] += amount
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

    def relevant(name):
        g = gaap.get(name)
        if g is None:
            return True
        for_us = g["kst"] == "1" or not EBILANZ_ONLY_CORPORATION_MUSSFELDER
        return for_us and not ({k.strip() for k in g["not_permitted"].split(",") if k.strip()} & excluded_kinds)

    nil = []
    for name, g in gaap.items():
        if name in values or g["requirement"] not in EBILANZ_REQUIRED or g["abstract"] == "true":
            continue
        chain = ebilanz_ancestors(gaap, name) if g["parent"] else ([g["pres_parent"]] if g["pres_parent"] else [])
        if relevant(name) and all(relevant(a) for a in chain):
            if g["nillable"] != "true":
                raise SystemExit(f"refused: the Mussfeld {name} has no value and may not be sent empty")
            nil.append(name)
    return {"version": version, "stamp": stamp, "values": values, "nil": nil, "totals": t, "gaap": gaap,
            "accounts_of": dict(accounts_of), "tb": tb, "stammdaten": stamm}


def xml_text(value):
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def ebilanz_gcd(year, figures, status, approved_on, today):
    """The Stammdaten (GCD module) in the order and nesting the de-gcd schema prescribes."""
    s = figures["stammdaten"]
    st13 = steuernummer_13(s["steuernummer"], s["land"])
    numerator, _, denominator = s["shareholder_share"].partition("/")

    def item(name, value):
        if value is None or value == "":
            return f'<de-gcd:{name} xsi:nil="true" contextRef="D"/>' if value is None else f'<de-gcd:{name} contextRef="D"/>'
        return f'<de-gcd:{name} contextRef="D">{xml_text(value)}</de-gcd:{name}>'

    def tup(name, *inner):
        return [f"<de-gcd:{name}>", *["  " + line for part in inner for line in (part if isinstance(part, list) else [part])],
                f"</de-gcd:{name}>"]

    included = {"B", "BVV", "GuVMicroBilG"}
    elements = ["B", "BAL", "BVV", "EB", "EV", "GuV", "GuVMicroBilG", "STU"]
    lines = [item("genInfo.doc.id.generationDate", today.isoformat())]
    lines += tup("genInfo.report.id.reportType", item("genInfo.report.id.reportType.reportType.JA", ""))
    lines += tup("genInfo.report.id.reportStatus", item(f"genInfo.report.id.reportStatus.reportStatus.{status}", ""))
    if approved_on:
        lines.append(item("genInfo.report.id.reportStatus.reportStatus.dateofapproval", approved_on.isoformat()))
    lines += tup("genInfo.report.id.revisionStatus", item("genInfo.report.id.revisionStatus.revisionStatus.E", ""))
    lines += tup("genInfo.report.id.reportElement",
                 *[item(f"genInfo.report.id.reportElement.reportElements.{e}", "" if e in included else None) for e in elements])
    lines += tup("genInfo.report.id.reportElement.allocation.notesMicroBilG",
                 item("genInfo.report.id.reportElement.allocation.notesMicroBilG.toBalance", ""))
    lines += tup("genInfo.report.id.statementType", item("genInfo.report.id.statementType.statementType.E", ""))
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
    lines += tup("genInfo.company.id.sizeClass", item("genInfo.company.id.sizeClass.sizeClass.KstK", ""))
    lines += tup("genInfo.company.id.reportedSizeClassBs", item("genInfo.company.id.reportedSizeClassBs.Kst", ""))
    lines += tup("genInfo.company.id.reportedSizeClassIs", item("genInfo.company.id.reportedSizeClassIs.Kst", ""))
    lines.append(item("genInfo.company.id.business", s.get("business") or None))
    lines += tup("genInfo.company.id.incomeClassification", item(f"genInfo.company.id.incomeClassification.{s['income_classification']}", ""))
    lines += tup("genInfo.company.id.entityWithTaxablePurposeBusiness", item("genInfo.company.id.entityWithTaxablePurposeBusiness.normal", None))
    lines += tup("genInfo.company.id.domesticBranchOfForeignCompany", item("genInfo.company.id.domesticBranchOfForeignCompany.other", None))
    lines += tup("genInfo.company.id.shareholder",
                 item("genInfo.company.id.shareholder.name", s["shareholder_name"]),
                 item("genInfo.company.id.shareholder.id", "0001"),
                 item("genInfo.company.id.shareholder.taxnumber", s.get("shareholder_taxnumber") or None),
                 item("genInfo.company.id.shareholder.taxid", s.get("shareholder_taxid") or None),
                 item("genInfo.company.id.shareholder.WID", None),
                 tup("genInfo.company.id.shareholder.legalStatus",
                     item(f"genInfo.company.id.shareholder.legalStatus.legalStatus.{s['shareholder_legal_status']}", "")),
                 tup("genInfo.company.id.shareholder.ShareDivideKey",
                     item("genInfo.company.id.shareholder.ShareDivideKey.numerator", numerator),
                     item("genInfo.company.id.shareholder.ShareDivideKey.denominator", denominator)))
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
    entity = f'<xbrli:entity><xbrli:identifier scheme="http://www.rzf-nrw.de/Steuernummer">{st13}</xbrli:identifier></xbrli:entity>'
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<xbrli:xbrl ' + " ".join(f'xmlns:{k}="{v}"' for k, v in NS.items())
           + f' xmlns:de-gcd="http://www.xbrl.de/taxonomies/de-gcd-{stamp}"'
           + f' xmlns:de-gaap-ci="http://www.xbrl.de/taxonomies/de-gaap-ci-{stamp}">',
           f'  <link:schemaRef xlink:type="simple" xlink:href="http://www.xbrl.de/taxonomies/de-gcd-{stamp}/de-gcd-{stamp}-shell.xsd"/>',
           f'  <link:schemaRef xlink:type="simple" xlink:href="http://www.xbrl.de/taxonomies/de-gaap-ci-{stamp}/de-gaap-ci-{stamp}-shell-fiscal-microbilg.xsd"/>',
           f'  <xbrli:context id="D">{entity}<xbrli:period><xbrli:startDate>{year}-01-01</xbrli:startDate>'
           f'<xbrli:endDate>{year}-12-31</xbrli:endDate></xbrli:period></xbrli:context>',
           f'  <xbrli:context id="I">{entity}<xbrli:period><xbrli:instant>{year}-12-31</xbrli:instant></xbrli:period></xbrli:context>',
           '  <xbrli:unit id="EUR"><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unit>']
    out += ["  " + line for line in gcd_lines]
    for name, g in gaap.items():                       # in the taxonomy's own order
        context = "I" if g["period"] == "instant" else "D"
        if name in figures["values"]:
            out.append(f'  <de-gaap-ci:{name} contextRef="{context}" unitRef="EUR" decimals="2">'
                       f'{ebilanz_amount(figures["values"][name])}</de-gaap-ci:{name}>')
        elif name in figures["nil"]:
            out.append(f'  <de-gaap-ci:{name} xsi:nil="true" contextRef="{context}" unitRef="EUR"/>')
    out.append("</xbrli:xbrl>")
    figures.update(status=status, approved_on=approved_on, st13=st13)
    return "\n".join(out) + "\n", figures


def ebilanz_document(year, figures):
    """What the E-Bilanz says, readable: every position with a value, and the Mussfelder sent empty."""
    gaap, values, s = figures["gaap"], figures["values"], figures["stammdaten"]
    t = figures["totals"]
    status = "endgültig, Jahresabschluss festgestellt am " + figures["approved_on"].strftime("%d.%m.%Y") \
        if figures["status"] == "E" else "vorläufig (nicht zur Übermittlung)"
    out = [f"# E-Bilanz {year} — Inhalt der Übermittlung", "",
           f"{s['company_name']} · Steuernummer {s['steuernummer']} (ELSTER: {figures['st13']}) · "
           f"Wirtschaftsjahr 01.01.–31.12.{year} · HGB-Taxonomie {figures['version']} ({figures['stamp']}), "
           f"Kerntaxonomie, steuerliche Sicht nach MicroBilG · Bilanzierungsstandard {s['accounting_standard']} · "
           f"Berichtsbestandteile: Bilanz, GuV nach MicroBilG, steuerlicher Betriebsvermögensvergleich · Status: {status}.", "",
           f"Datei: `E-Bilanz-{year}.xbrl` (XBRL-Instanz). Die Werte stammen aus dem Hauptbuch; jede Summe ist über den "
           "Rechenbaum der Taxonomie gebildet und gegen den Jahresabschluss geprüft.", ""]
    for part, title in (("B", f"Bilanz zum 31.12.{year}"), ("GuV", f"Gewinn- und Verlustrechnung {year} (MicroBilG)"),
                        ("BVV", f"Steuerlicher Betriebsvermögensvergleich {year}")):
        out += [f"## {title}", "", "| Position | Taxonomie-Element | Konten | Wert |", "|---|---|---|---:|"]
        for name, g in gaap.items():
            if g["part"] == part and name in values:
                depth = len(ebilanz_ancestors(gaap, name))
                label = ("\u2003" * depth) + g["label"].replace("|", "/")      # em spaces: Markdown keeps them
                label = f"**{label}**" if depth == 0 else label
                accounts = ", ".join(figures["accounts_of"].get(name, []))
                out.append(f"| {label} | `{name}` | {accounts} | {fmt(values[name])} |")
        out.append("")
    out += ["## Abgleich mit dem Jahresabschluss", "",
            f"- Summe Aktiva = Summe Passiva = {fmt(values['bs.ass'])} (Bilanzsumme laut Jahresabschluss {fmt(t['aktiva'])}).",
            f"- Jahresergebnis der GuV {fmt(values['ismi.netIncome'])} = Jahresergebnis in der Bilanz "
            f"{fmt(values['bs.eqLiab.equity.netIncome'])} = Ergebnis des Betriebsvermögensvergleichs "
            f"{fmt(values['BVV.profitLoss'])}.",
            f"- Betriebsvermögen = Eigenkapital abzüglich des nicht gedeckten Fehlbetrags: "
            f"{fmt(values['BVV.profitLoss.assetsCurrentYear'])} am 31.12.{year}, "
            f"{fmt(values['BVV.profitLoss.assetsPreviousYear.assets'])} am 31.12.{year - 1}.",
            "- Jede Zeile des Jahresabschlusses ist gleich der Taxonomie-Position, unter der ihre Konten liegen.",
            "- Steuerbilanz = Handelsbilanz (Einheitsbilanz): keine Überleitungsrechnung.", "",
            f"## Mussfelder ohne Wert ({len(figures['nil'])}, als NIL übermittelt)", "",
            "Diese Pflichtpositionen kommen in den Büchern nicht vor; sie werden ohne Wert übermittelt "
            "(BMF-Schreiben vom 28.09.2011, Rn. 16).", ""]
    for part, title in (("B", "Bilanz"), ("GuV", "GuV"), ("BVV", "Betriebsvermögensvergleich")):
        names = [n for n in figures["nil"] if gaap[n]["part"] == part]
        out += [f"**{title}** ({len(names)}): " + ", ".join(f"`{n}`" for n in names), ""]
    out += ["## Stammdaten (GCD)", "", "| Feld | Wert |", "|---|---|"]
    for key in ("company_name", "legal_status", "street", "house_no", "zip", "city", "country", "steuernummer",
                "register_number", "ust_idnr", "business", "income_classification", "accounting_standard",
                "shareholder_name", "shareholder_legal_status", "shareholder_share", "shareholder_taxnumber", "shareholder_taxid"):
        out.append(f"| {key} | {s.get(key) or '(leer, NIL)'} |")
    return "\n".join(out) + "\n"


def generate(ledger, year, stammdaten_path, preliminary=False, today=None, mapping_path=MAPPING_SKR03):
    """The whole E-Bilanz of `year`: (xbrl text, markdown text, figures). The caller writes the files."""
    xbrl, figures = ebilanz_instance(ledger, year, stammdaten_path, preliminary, today, mapping_path)
    return xbrl, ebilanz_document(year, figures), figures
