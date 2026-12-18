#!/usr/bin/env python3
"""
validate -- check an E-Bilanz XBRL instance as far as is possible without ERiC.

    python3 -I validate.py <E-Bilanz.xbrl> [--taxonomy <dir of the unzipped taxonomy>] [--corporation-only]

Independent of the generator in ebilanz.py: it reads only the instance and the taxonomy extract
beside it that belongs to the shell the instance names (taxonomy-<version>.csv for the MicroBilG shell,
taxonomy-<version>-gkv.csv for the full fiscal shell; with --taxonomy also the full schema files), and checks

  1. the XML is well-formed;
  2. every element exists in the taxonomy (the extract; with --taxonomy also the full .xsd files);
  3. GCD tuples hold only what their schema allows, sequences in schema order;
  4. xsi:nil only on nillable elements;
  5. each fact's context has the element's period type (instant for the Bilanz, duration otherwise);
  6. monetary facts carry unitRef EUR, decimals="2" and a plain amount with two decimals;
  7. every calculation in the taxonomy foots: a reported total equals the weighted sum of its
     reported parts;
  8. every Mussfeld / Summenmussfeld of every report part in the extract is present (with a value or
     NIL), as in ERiC's own 6.8 example of a GmbH (rule 170155092; with --corporation-only: only those
     for a corporation and permitted in the declared balance sheet), except the primary items of a
     dimensional table and the positions ERiC holds not valid for the year (170155119, which must be
     absent); no value on a position the declared Bilanzierungsstandard does not permit; for a
     corporation no value on a position the taxonomy does not mark for the legal form KSt, the
     steuerliche Gewinnermittlung (fpl) included, and SGE not announced (170185125); every GCD
     Mussfeld present (those not for corporations as NIL); an Anlagenspiegel fact in a context of
     its table (170405045); where fpl.netIncome carries a value it is the GuV result (170205069)
     and the fpl tree foots (check 7). This applies the same rule to the same extract as the
     generator: it catches a regression, it does not prove the rule is ERiC's;
  9. Aktiva = Passiva, and the GuV result equals the result in the Bilanz;
 10. ERiC's rules for the Betriebsvermögensvergleich (Jahresdokumentation 6.8): announced whenever
     a GuV is (170205066); its result equals the GuV result (170405110 for the MicroBilG GuV,
     170405109 for the full GuV); the Betriebsvermögen at the year end equals equity less the
     uncovered deficit (170405114); the deficit shown on both sides is the same (170405164);
 11. the Kontennachweis (detailedInformation.accountBalances, ERiC rules 170195097-170195103): every
     entry has its four items, none empty, in the duration context; the position is a de-gaap-ci
     monetary position with a value; the report part Kontensalden (KS) is announced exactly when
     entries are sent; the entries of a position add up to it.

What it cannot check is ERiC's own plausibility rules (the Finanzverwaltung's checks run inside
ERiC); eric_send.py validate runs those once ERiC is installed. Exit code 0 = no errors.
"""
import csv
import re
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

XBRLI = "http://www.xbrl.org/2003/instance"
XSI = "{http://www.w3.org/2001/XMLSchema-instance}nil"
HERE = Path(__file__).resolve().parent          # the taxonomy extracts live beside this script
# The GCD legal forms of a sole owner's business (Einzelkaufmann, -kauffrau, Einzelunternehmen, freie Berufe).
SOLE_OWNER_FORMS = ("EU", "EUF", "EUN", "FB")
NOT_PERMITTED = {"HAOE": {"steuerlich", "handelsrechtlich"}, "AO": {"steuerlich"}, "HGBM": {"handelsrechtlich"}}
ALWAYS_EXCLUDED = {"Einreichung an Finanzverwaltung"}
# The shell an instance names -> (the extract beside this script, the root of its GuV).
SHELLS = {"shell-fiscal-microbilg.xsd": ("taxonomy-{version}.csv", "ismi.netIncome"),
          "shell-fiscal.xsd": ("taxonomy-{version}-gkv.csv", "is.netIncome")}
KONTENNACHWEIS = "detailedInformation.accountBalances"
# Positions ERiC rejects for the year although marked Mussfeld (170155119); their dates are kept inside ERiC.
ERIC_NOT_VALID = {"6.8": {"fpl.additions.releaseInvestmentDeductionEStG7g_2.reversal4PrevYear",
                          "fpl.additions.releaseInvestmentDeductionEStG7g_2.reversal5PrevYear",
                          "fpl.additions.releaseInvestmentDeductionEStG7g_2.reversal6PrevYear",
                          "fpl.fiscalCorrectonsTaxGroup.IncomeFromChangeOfAdjustmentItem",
                          "fpl.fiscalCorrectonsTaxGroup.ExpenseFromChangeOfAdjustmentItem"}}
ANLAGENSPIEGEL_DIMENSION = "dim_changes.nt.ass.gross"
XBRLDI = "http://xbrl.org/2006/xbrldi"
KN_ITEMS = ["detailedInformation.accountbalances." + n for n in ("positionName", "accountNumber", "accountDescription", "amount")]


def read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return {r["element"]: r for r in csv.DictReader(line for line in f if not line.startswith("#"))}


def local(tag):
    ns, _, name = tag[1:].partition("}")
    return ns, name


def schema_names(taxonomy_dir):
    names = set()
    for xsd in Path(taxonomy_dir).rglob("*.xsd"):
        if "de-gaap-ci" in xsd.name or "de-gcd" in xsd.name:
            names |= set(re.findall(r'<xs:element\s+name="([^"]+)"', xsd.read_text(encoding="utf-8")))
    return names


def validate(path, taxonomy_dir=None, extract_dir=HERE, corporation_only=False):
    errors, notes = [], []
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        return [f"not well-formed XML: {e}"], notes
    if local(root.tag) != (XBRLI, "xbrl"):
        return [f"the root is {root.tag}, not xbrli:xbrl"], notes
    gaap_ns = next((ns for ns in {local(e.tag)[0] for e in root.iter()} if "/de-gaap-ci-" in ns), None)
    gcd_ns = next((ns for ns in {local(e.tag)[0] for e in root.iter()} if "/de-gcd-" in ns), None)
    if not gaap_ns or not gcd_ns:
        return ["the instance has no de-gaap-ci or no de-gcd facts"], notes
    stamp = gaap_ns.rsplit("de-gaap-ci-", 1)[1]
    version = {"2024-04-01": "6.8", "2025-04-01": "6.9"}.get(stamp)
    if version is None:
        return [f"no taxonomy extract for {stamp}"], notes
    refs = [r.get("{http://www.w3.org/1999/xlink}href", "") for r in root.iter("{http://www.xbrl.org/2003/linkbase}schemaRef")]
    gaap_ref = next((h for h in refs if "/de-gaap-ci-" in h), "")
    shell = next((k for k in SHELLS if gaap_ref.endswith(f"de-gaap-ci-{stamp}-{k}")), None)
    if shell is None:
        return [f"the de-gaap-ci schemaRef {gaap_ref!r} names neither the fiscal MicroBilG nor the full fiscal shell"], notes
    extract, result_root = SHELLS[shell]
    gaap, gcd = read(extract_dir / extract.format(version=version)), read(extract_dir / f"gcd-{version}.csv")
    full = schema_names(taxonomy_dir) if taxonomy_dir else None
    notes.append(f"taxonomy {version} ({stamp}), {shell}" + (", checked against the full schema files" if full else ""))

    contexts, dims = {}, {}
    for c in root.findall(f"{{{XBRLI}}}context"):
        period = c.find(f"{{{XBRLI}}}period")
        contexts[c.get("id")] = "instant" if period.find(f"{{{XBRLI}}}instant") is not None else "duration"
        dims[c.get("id")] = {m.get("dimension", "").split(":")[-1]: (m.text or "").split(":")[-1]
                             for m in c.iter(f"{{{XBRLDI}}}explicitMember")}
    units = {u.get("id"): "".join(m.text or "" for m in u.iter(f"{{{XBRLI}}}measure")) for u in root.findall(f"{{{XBRLI}}}unit")}

    # GCD: names, tuple content, nil, contexts
    heads = {}
    for name, g in gcd.items():
        heads.setdefault(g["substitution"], set()).add(name)

    def check_gcd(el):
        _, name = local(el.tag)
        g = gcd.get(name)
        if g is None:
            errors.append(f"de-gcd:{name} is not in the GCD module {version}")
            return
        if full is not None and name not in full:
            errors.append(f"de-gcd:{name} is not in the schema files")
        kids = [local(k.tag)[1] for k in el]
        if g["substitution"] == "tuple":
            allowed = g["children"].split()
            expanded = {a: {a} | heads.get(a, set()) for a in allowed}
            positions = []
            for k in kids:
                where = [i for i, a in enumerate(allowed) if k in expanded[a]]
                if not where:
                    errors.append(f"de-gcd:{name} may not contain {k}")
                else:
                    positions.append(where[0])
            if g["model"] == "sequence" and positions != sorted(positions):
                errors.append(f"de-gcd:{name}: children out of the schema's sequence")
            for k in el:
                check_gcd(k)
        else:
            if kids:
                errors.append(f"de-gcd:{name} is an item but has children")
            if el.get(XSI) == "true" and g["nillable"] != "true":
                errors.append(f"de-gcd:{name} is nil but not nillable")
            if contexts.get(el.get("contextRef")) != (g["period"] or "duration") or dims.get(el.get("contextRef")):
                errors.append(f"de-gcd:{name} has the wrong context {el.get('contextRef')}")
            if el.get(XSI) != "true":
                gcd_values.add(name)

    facts, nils, present_gcd, kontennachweis, gcd_values, table_facts = {}, set(), set(), [], set(), []
    for el in root:
        ns, name = local(el.tag)
        if ns == gaap_ns and name == KONTENNACHWEIS:
            kids = [local(k.tag)[1] for k in el]
            if kids != KN_ITEMS:
                errors.append(f"de-gaap-ci:{name} holds {kids}, not {KN_ITEMS} in this order")
                continue
            texts = [(k.text or "").strip() for k in el]
            if any(k.get(XSI) == "true" or not t for k, t in zip(el, texts)):
                errors.append(f"a Kontennachweis entry has an empty item (ERiC 170195097): {texts}")
                continue
            if any(contexts.get(k.get("contextRef")) != "duration" for k in el):
                errors.append(f"a Kontennachweis entry is not in the duration context (ERiC 170195101): {texts}")
            amount = el[3]
            if units.get(amount.get("unitRef")) != "iso4217:EUR" or amount.get("decimals") != "2" \
                    or not re.fullmatch(r"-?\d+\.\d\d", texts[3]):
                errors.append(f"Kontennachweis amount {texts[3]!r} is not EUR with decimals=2")
                continue
            kontennachweis.append((texts[0], texts[1], Decimal(texts[3])))
            continue
        if ns == gcd_ns:
            check_gcd(el)
            present_gcd |= {local(e.tag)[1] for e in el.iter()}
        elif ns == gaap_ns:
            g = gaap.get(name)
            if g is None:
                errors.append(f"de-gaap-ci:{name} is not a position of the report parts in the {version} extract")
                continue
            context_dims = dims.get(el.get("contextRef"), {})
            if g.get("dimensional") == "1" or context_dims:
                if g.get("dimensional") != "1" or not context_dims:
                    errors.append(f"de-gaap-ci:{name} is {'a table position outside' if not context_dims else 'not a table position, but in'} "
                                  f"a dimensional context {el.get('contextRef')}")
                elif contexts.get(el.get("contextRef")) != g["period"]:
                    errors.append(f"de-gaap-ci:{name} ({g['period']}) has context {el.get('contextRef')}")
                else:
                    table_facts.append((name, context_dims, el.get(XSI) == "true"))
                continue
            if full is not None and name not in full:
                errors.append(f"de-gaap-ci:{name} is not in the schema files")
            if name in facts or name in nils:
                errors.append(f"de-gaap-ci:{name} is reported twice")
            if contexts.get(el.get("contextRef")) != g["period"]:
                errors.append(f"de-gaap-ci:{name} ({g['period']}) has context {el.get('contextRef')}")
            if g["type"] == "xbrli:monetaryItemType" and units.get(el.get("unitRef")) != "iso4217:EUR":
                errors.append(f"de-gaap-ci:{name} is not in EUR")
            if el.get(XSI) == "true":
                if g["nillable"] != "true":
                    errors.append(f"de-gaap-ci:{name} is nil but not nillable")
                nils.add(name)
            else:
                if el.get("decimals") != "2" or not re.fullmatch(r"-?\d+\.\d\d", (el.text or "").strip()):
                    errors.append(f"de-gaap-ci:{name}: {el.text!r} is not an amount with decimals=2")
                    continue
                facts[name] = Decimal(el.text.strip())
        elif (ns, name) not in {(XBRLI, "context"), (XBRLI, "unit"), ("http://www.xbrl.org/2003/linkbase", "schemaRef")}:
            errors.append(f"unexpected element {el.tag}")

    # 7. calculations
    children = {}
    for name, g in gaap.items():
        if g["parent"]:
            children.setdefault(g["parent"], []).append((name, int(g["weight"])))
    for parent, kids in children.items():
        reported = [(k, w) for k, w in kids if k in facts]
        if parent in facts and reported:
            total = sum(w * facts[k] for k, w in reported)
            if total != facts[parent]:
                errors.append(f"{parent} = {facts[parent]}, but its parts sum to {total}")
        elif reported and parent not in facts:
            errors.append(f"{parent} is missing, though parts of it are reported")

    # 8. Mussfelder
    standard = next((n.rsplit(".", 1)[1] for n in present_gcd if n.startswith("genInfo.report.id.accountingStandard.accountingStandard.")), None)
    if standard not in NOT_PERMITTED:
        errors.append(f"accounting standard {standard} not understood")
        standard = "HAOE"
    excluded = ALWAYS_EXCLUDED | (NOT_PERMITTED[standard] if corporation_only else set())

    def relevant(name):
        g = gaap.get(name)
        return g is None or ((g["kst"] == "1" or not corporation_only) and not ({x.strip() for x in g["not_permitted"].split(",")} & excluded))

    def permitted(name):
        g = gaap.get(name)
        return g is None or not ({x.strip() for x in g["not_permitted"].split(",")} & NOT_PERMITTED[standard])

    def chain(name):
        out, g = [], gaap[name]
        if not g["parent"]:
            return [g["pres_parent"]] if g["pres_parent"] else []
        while gaap[name]["parent"]:
            name = gaap[name]["parent"]
            out.append(name)
        return out

    not_valid = ERIC_NOT_VALID.get(version, set())
    missing = [n for n, g in gaap.items() if g["requirement"] in ("M", "MK", "S") and g["abstract"] != "true"
               and g.get("dimensional") != "1" and n not in not_valid
               and relevant(n) and all(relevant(a) for a in chain(n)) and n not in facts and n not in nils]
    errors += [f"Mussfeld {n} is missing (ERiC 170155092)" for n in missing]
    errors += [f"{n} is not valid for this fiscal year and may not be sent (ERiC 170155119)"
               for n in sorted(not_valid & (set(facts) | nils))]
    # Every GCD Mussfeld, the report parts among them (each listed, announced or NIL, as ERiC's examples do).
    gcd_missing = [n for n, g in gcd.items() if g["requirement"] == "M" and n not in present_gcd]
    errors += [f"GCD Mussfeld {n} is missing (ERiC 170155092)" for n in gcd_missing]
    not_allowed = [n for n in facts if not permitted(n) or (corporation_only and not relevant(n))]
    errors += [f"{n} carries a value but is not for a corporation / not permitted in a {standard} balance sheet" for n in not_allowed]
    legal = next((n.rsplit(".", 1)[1] for n in present_gcd if n.startswith("genInfo.company.id.legalStatus.legalStatus.")), None)
    corporation = legal is not None and gcd.get(f"genInfo.company.id.legalStatus.legalStatus.{legal}", {}).get("kst") == "1"
    # A sole owner's business (legal form EU, EUF, EUN, FB: the taxonomy's legalFormEU) is held to its own column.
    column = "kst" if corporation else "eu" if legal in SOLE_OWNER_FORMS else None
    if column:
        foreign = [n for n in facts if gaap[n][column] != "1"] + \
                  [n for n in sorted(gcd_values) if gcd[n][column] != "1" and gcd[n]["substitution"] != "tuple"]
        errors += [f"{n} carries a value but is not for the legal form {legal} (rechtsformfremd, ERiC 170185125)" for n in foreign]
    # Warnings, not errors (ERiC accepts both): a business that is no Kaufmann has no Handelsbilanz, so its
    # standard is AO; and a sole owner has no Feststellung or Billigung for dateofapproval (§ 328 Abs. 1a HGB).
    if legal in ("EUN", "FB") and standard != "AO":
        notes.append(f"warning: accounting standard {standard} for legal form {legal}: no Kaufmann, no Handelsbilanz; "
                     "AO (deutsches Steuerrecht) is the standard of his Bilanz")
    if legal in SOLE_OWNER_FORMS and "genInfo.report.id.reportStatus.reportStatus.dateofapproval" in present_gcd:
        notes.append(f"warning: dateofapproval for legal form {legal}: a sole owner adopts no accounts (it is the "
                     "date of a Feststellung or Billigung, § 328 Abs. 1a HGB)")
    if not any(d.get(ANLAGENSPIEGEL_DIMENSION) for _, d, _ in table_facts):
        errors.append("no fact of the Anlagenspiegel (brutto) is sent (ERiC 170405045)")

    # 9. the two statements agree
    if facts.get("bs.ass") != facts.get("bs.eqLiab"):
        errors.append(f"Aktiva {facts.get('bs.ass')} != Passiva {facts.get('bs.eqLiab')}")
    in_bilanz = "bs.eqLiab.equity.subscribed.privateAccountSP.netIncome" if legal in SOLE_OWNER_FORMS else "bs.eqLiab.equity.netIncome"
    if facts.get(result_root) != facts.get(in_bilanz):
        errors.append(f"GuV result {facts.get(result_root)} != Bilanz result {facts.get(in_bilanz)}")
    # 10. ERiC's Betriebsvermögensvergleich rules
    announced = {local(e.tag)[1].rsplit(".", 1)[1] for e in root.iter()
                 if local(e.tag)[1].startswith("genInfo.report.id.reportElement.reportElements.") and e.get(XSI) != "true"}
    if announced & {"GuV", "GuVMicroBilG"} and "BVV" not in announced:
        errors.append("a GuV is announced but the Betriebsvermögensvergleich (reportElements.BVV) is not (ERiC 170205066)")
    zero = Decimal(0)
    if "fpl.netIncome" in facts and facts["fpl.netIncome"] != facts.get(result_root, zero):
        errors.append(f"fpl.netIncome {facts['fpl.netIncome']} != GuV result {facts.get(result_root)} (ERiC 170205069)")
    if "BVV" in announced:
        result = facts.get(result_root)
        if result is not None and facts.get("BVV.profitLoss", zero) != result:
            errors.append(f"BVV.profitLoss {facts.get('BVV.profitLoss')} != GuV result {result} "
                          f"(ERiC {'170405110' if result_root == 'ismi.netIncome' else '170405109'})")
        bv = facts.get("bs.eqLiab.equity", zero) - facts.get("bs.ass.deficitNotCoveredByCapital", zero)
        if facts.get("BVV.profitLoss.assetsCurrentYear", zero) != bv:
            errors.append(f"BVV.profitLoss.assetsCurrentYear {facts.get('BVV.profitLoss.assetsCurrentYear')} != "
                          f"equity less uncovered deficit {bv} (ERiC 170405114)")
    shown = facts.get("bs.eqLiab.equity.deficitNotCoveredByCapital")
    if shown and shown != facts.get("bs.ass.deficitNotCoveredByCapital"):
        errors.append("the uncovered deficit differs between Aktiva and Passiva (ERiC 170405164)")
    # 11. the Kontennachweis
    by_position = {}
    for position, account, amount in kontennachweis:
        prefix, _, name = position.partition(":")
        if prefix != "de-gaap-ci" or name not in gaap:
            errors.append(f"Kontennachweis position {position!r} is not a de-gaap-ci position of the taxonomy (ERiC 170195098)")
        elif gaap[name]["type"] != "xbrli:monetaryItemType":
            errors.append(f"Kontennachweis position {position} is not monetary (ERiC 170195099)")
        elif name not in facts:
            errors.append(f"Kontennachweis position {position} carries no value (ERiC 170195102)")
        else:
            by_position[name] = by_position.get(name, zero) + amount
    for name, amount in by_position.items():
        if amount != facts[name]:
            errors.append(f"the Kontennachweis of {name} adds up to {amount}, not {facts[name]}")
    if bool(kontennachweis) != ("KS" in announced):
        errors.append("Kontennachweis entries are sent but the report part KS is not announced" if kontennachweis
                      else "the report part KS (Kontensalden) is announced but no Kontennachweis is sent")
    notes.append(f"{len(facts)} values, {len(nils)} NIL, {len(table_facts)} table facts, {len(present_gcd)} GCD elements, {len(kontennachweis)} "
                 f"Kontennachweis entries; Bilanzsumme {facts.get('bs.ass')}, result {facts.get(result_root)}")
    return errors, notes


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        sys.exit(2)
    taxonomy = args[args.index("--taxonomy") + 1] if "--taxonomy" in args else None
    errors, notes = validate(args[0], taxonomy, corporation_only="--corporation-only" in args)
    for n in notes:
        print("  " + n)
    for e in errors:
        print("✗ " + e)
    print("no errors" if not errors else f"{len(errors)} errors")
    sys.exit(1 if errors else 0)
