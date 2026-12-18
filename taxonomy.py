#!/usr/bin/env python3
"""
taxonomy -- extract what the E-Bilanz generator needs from the official HGB taxonomy.

    python3 -I taxonomy.py <taxonomy-dir> <shell-fiscal-microbilg.xlsx> <gcd-shell.xlsx> [version] [--full <shell-fiscal.xlsx>]

The taxonomy is published by the Finanzverwaltung on https://www.esteuer.de/ (section
"Taxonomien"), (c) XBRL Deutschland e.V. For fiscal year 2025 the mandatory version is 6.8
(2024-04-01, BMF-Schreiben 27.05.2024); 6.9 may be used voluntarily. Download, outside git:

    https://www.esteuer.de/download/taxonomie_20240610/german-gaap-taxonomy-v6.8-2024-04-01-xbrl.zip
    https://www.esteuer.de/download/taxonomie_20240610/de-gaap-ci-2024-04-01-shell-fiscal.zip
    https://www.esteuer.de/download/taxonomie_20240610/de-gcd-2024-04-01-shell.xlsx

unzip the first two, and pass the folder that holds `xbrl/` plus the two spreadsheets
(`de-gaap-ci-2024-04-01-shell-fiscal-microbilg.xlsx` from the second zip), and with --full the
spreadsheet of the full fiscal shell (`de-gaap-ci-2024-04-01-shell-fiscal.xlsx`, same zip). The
taxonomy files themselves are not committed; this script writes small CSV extracts that are:

    taxonomy-<version>.csv           every position of the Bilanz, of the GuV nach MicroBilG and of the
                                     steuerlicher Betriebsvermögensvergleich (BVV) of the fiscal
                                     MicroBilG shell (shell-fiscal-microbilg.xsd); then those of the
                                     report parts whose Mussfelder ERiC asks for in every instance
                                     (Ergebnisverwendung EV, Kapitalkontenentwicklung KKE, steuerliche
                                     Gewinnermittlung SGE with its fpl tree, bei Feststellungsverfahren
                                     SGEP, für besondere Fälle SGEB) and of the Anhang (AH), not
                                     repeating a position listed under an earlier part
    taxonomy-<version>-gkv.csv       (--full) the same for the full fiscal shell (shell-fiscal.xsd):
                                     Bilanz, the full GuV (Gesamt- and Umsatzkostenverfahren), BVV, then
                                     the other parts

                                     each in the fiscal (steuerliche) view: its calculation parent and
                                     weight, balance side, period type, the fiscal requirement
                                     (Mussfeld ...), whether it counts for corporations (KSt)
                                     and for an Einzelunternehmen (EU),
                                     for which balance sheet it is not permitted, nillable, type,
                                     its short German label (terse60), and whether it is a primary
                                     item of a dimensional table (reported only in a context that
                                     names the table's dimensions, such as the Anlagenspiegel)
    gcd-<version>.csv                every element of the GCD module (Stammdaten): substitution
                                     group, type, nillable, the tuple's content model, the
                                     fiscal requirement, label

Spreadsheets are read with the standard library (zipfile + ElementTree); nothing is executed
from the download. The header line of each extract names the source files and their SHA-256.
"""
import csv
import hashlib
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

SS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
XS = "{http://www.w3.org/2001/XMLSchema}"
LINK = "{http://www.xbrl.org/2003/linkbase}"
XLINK = "{http://www.w3.org/1999/xlink}"
XBRLI = "{http://www.xbrl.org/2003/instance}"

PARTS = {"Bilanz": "B", "Gewinn- und Verlustrechnung nach MicroBilG": "GuV", "Gewinn- und Verlustrechnung": "GuV",
         "Steuerlicher Betriebsvermögensvergleich": "BVV"}
# The other report parts whose Mussfelder ERiC 6.8 asks for in every instance, announced or not (rule
# 170155092; ERiC's own 6.8 example of a GmbH, HandelsbilanzLandwirt_GmbH.xml, sends them all as NIL), and
# the Anhang, which holds the Anlagenspiegel ERiC requires (170405045). Their rows follow those of the three
# parts above; a position already listed under an earlier part is not repeated.
MORE_PARTS = {"Ergebnisverwendung": "EV", "Kapitalkontenentwicklung für Personenhandelsgesellschaften": "KKE",
              "Steuerliche Gewinnermittlung": "SGE", "Steuerliche Gewinnermittlung bei Feststellungsverfahren": "SGEP",
              "Steuerliche Gewinnermittlung für besondere Fälle": "SGEB", "Anhang": "AH"}
REQUIREMENT = {"Mussfeld": "M", "Mussfeld, Kontennachweis erwünscht": "MK", "Summenmussfeld": "S",
               "Rechnerisch notwendig, soweit vorhanden": "R", "": ""}
# The two fiscal shells: the spreadsheet's name, the linkbases whose calculation arcs make the tree, and
# the extract written. The MicroBilG shell's GuV is the short form of § 275 Abs. 5 HGB (ismi.*) with
# the detailed is.* positions below it; the full shell's GuV is § 275 Abs. 2/3 HGB (is.*).
SHELLS = {
    "microbilg": {"calculation": ("calculation-balanceSheet.xml", "calculation-incomeStatementMicroBilG.xml",
                                  "calculation-incomeStatementMicroBilG-subsidiary-classification.xml",
                                  "calculation-transfersTaxAssets.xml", "calculation-determinationOfTaxableIncome.xml",
                                  "calculation-appropriationProfits.xml"),
                  "out": "taxonomy-{version}.csv"},
    "gkv": {"calculation": ("calculation-balanceSheet.xml", "calculation-incomeStatement.xml",
                            "calculation-transfersTaxAssets.xml", "calculation-determinationOfTaxableIncome.xml",
                            "calculation-appropriationProfits.xml"),
            "out": "taxonomy-{version}-gkv.csv"},
}
CALCULATION = SHELLS["microbilg"]["calculation"]
# From a linkbase that may hold other trees, only the arcs of one report part are taken: the BVV, the
# steuerliche Gewinnermittlung (fpl = fpl.netIncome + fpl.additions - fpl.deductions + ..., and fplgm.* of the
# Feststellungsverfahren) and the Ergebnisverwendung.
CALCULATION_ONLY = {"calculation-transfersTaxAssets.xml": "BVV.", "calculation-determinationOfTaxableIncome.xml": "fpl",
                    "calculation-appropriationProfits.xml": "incomeUse."}
# The dimensional tables (Anlagenspiegel, Verbindlichkeitenspiegel, Kapitalkontenentwicklung, ...): a position
# that is a primary item of a hypercube is reported only in a context naming the table's dimensions.
DIMENSIONS = "dimensions-definition-"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_sheet(path):
    """The first sheet of an .xlsx as a list of {column letter: text}."""
    z = zipfile.ZipFile(path)
    strings = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(SS + "si"):
            strings.append("".join(t.text or "" for t in si.iter(SS + "t")))
    first = sorted((n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                   key=lambda n: int(re.findall(r"\d+", n)[0]))[0]
    rows = []
    for r in ET.fromstring(z.read(first)).iter(SS + "row"):
        cells = {}
        for c in r.findall(SS + "c"):
            col = re.match(r"[A-Z]+", c.get("r")).group()
            v, kind = c.find(SS + "v"), c.get("t")
            if kind == "inlineStr":
                cells[col] = "".join(x.text or "" for x in c.iter(SS + "t"))
            elif v is None:
                cells[col] = ""
            else:
                cells[col] = strings[int(v.text)] if kind == "s" else v.text
        rows.append(cells)
    return rows


def columns(rows):
    """The header row (the one naming 'name' and 'fiscalRequirement') as {title: letter}."""
    for r in rows[:12]:
        if "fiscalRequirement" in r.values() and "name" in r.values():
            out = {}
            for letter, title in r.items():
                out.setdefault(title, letter)       # 'name' occurs twice; the first is the element
            return out, rows.index(r)
    raise SystemExit("no header row with 'name' and 'fiscalRequirement' in the spreadsheet")


def calculation_arcs(gaap_dir, prefix, calculation=CALCULATION):
    parent = {}
    for name in calculation:
        root = ET.parse(gaap_dir / f"{prefix}-{name}").getroot()
        for link in root.iter(LINK + "calculationLink"):
            locs = {l.get(XLINK + "label"): l.get(XLINK + "href").split("#")[1].split("_", 1)[1]
                    for l in link.iter(LINK + "loc")}
            for arc in link.iter(LINK + "calculationArc"):
                child, par = locs[arc.get(XLINK + "to")], locs[arc.get(XLINK + "from")]
                if not child.startswith(CALCULATION_ONLY.get(name, "")):
                    continue
                if child in parent and parent[child][0] != par:
                    raise SystemExit(f"{child} has two calculation parents: {parent[child][0]} and {par}")
                parent[child] = (par, str(int(float(arc.get("weight")))))
    return parent


def primary_items(gaap_dir, prefix):
    """Every position that is a primary item of a hypercube (the 'all' arcs and the domain-members below them)."""
    out = set()
    for path in sorted(gaap_dir.glob(f"{prefix}-{DIMENSIONS}*.xml")):
        for link in ET.parse(path).getroot().iter(LINK + "definitionLink"):
            locs = {l.get(XLINK + "label"): l.get(XLINK + "href").split("#")[1].split("_", 1)[1]
                    for l in link.iter(LINK + "loc")}
            below, stack = {}, []
            for arc in link.iter(LINK + "definitionArc"):
                role = arc.get(XLINK + "arcrole").rsplit("/", 1)[1]
                frm, to = locs[arc.get(XLINK + "from")], locs[arc.get(XLINK + "to")]
                if role == "all":
                    stack.append(frm)
                elif role == "domain-member":
                    below.setdefault(frm, []).append(to)
            while stack:
                name = stack.pop()
                if name not in out:
                    out.add(name)
                    stack += below.get(name, [])
    return out


def schema_elements(xsd):
    out = {}
    for e in ET.parse(xsd).getroot().findall(XS + "element"):
        model = next((c.tag.replace(XS, "") for c in e.iter() if c.tag in (XS + "choice", XS + "sequence")), "")
        refs = [r.get("ref").split(":", 1)[1] for r in e.iter(XS + "element") if r.get("ref")]
        out[e.get("name")] = {"substitution": (e.get("substitutionGroup") or "").split(":")[-1],
                              "type": e.get("type") or "", "nillable": e.get("nillable") or "false",
                              "period": e.get(XBRLI + "periodType") or "", "abstract": e.get("abstract") or "false",
                              "model": model, "children": " ".join(refs)}
    return out


def gaap_extract(gaap_dir, prefix, stamp, xlsx, shell, version, out_dir):
    """One taxonomy extract: the positions of the Bilanz, the GuV and the BVV of one fiscal shell."""
    calculation = SHELLS[shell]["calculation"]
    gaap_schema = {**schema_elements(gaap_dir / f"{prefix}-dimensions.xsd"), **schema_elements(gaap_dir / f"{prefix}.xsd")}
    parent = calculation_arcs(gaap_dir, prefix, calculation)
    dimensional = primary_items(gaap_dir, prefix)
    rows = read_sheet(xlsx)
    col, header = columns(rows)
    get = lambda r, title: (r.get(col[title]) or "").strip()
    out, seen, names = [], set(), set()
    for parts in (PARTS, MORE_PARTS):                   # the three parts first, as in 0.2.0; then the others
        stack = {}
        for r in rows[header + 1:]:
            part, name = parts.get(get(r, "Berichtsteil")), get(r, "name")
            if not part or not name or get(r, "prefix") != "de-gaap-ci":
                continue
            level = float(get(r, "lvl") or 0)
            stack[level] = name
            for deeper in [l for l in stack if l > level]:
                del stack[deeper]
            above = [l for l in stack if l < level]
            if (part, name) in seen or (parts is MORE_PARTS and name in names):
                continue
            if parts is MORE_PARTS and gaap_schema.get(name, {}).get("substitution") in ("hypercubeItem", "dimensionItem"):
                continue                                # a table's hypercube or dimension, not a position
            seen.add((part, name))
            names.add(name)
            out.append(row(gaap_schema, parent, dimensional, get, r, part, name, stack[max(above)] if above else "", prefix))
    tax_path = out_dir / SHELLS[shell]["out"].format(version=version)
    with open(tax_path, "w", newline="", encoding="utf-8") as f:
        f.write(f"# HGB-Taxonomie {version} ({stamp}), (c) XBRL Deutschland e.V., published on https://www.esteuer.de/ ; "
                f"extracted by taxonomy.py from {Path(xlsx).name} sha256 {sha256(xlsx)} "
                f"and the calculation linkbases {', '.join(calculation)}\n")
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    return tax_path


def row(gaap_schema, parent, dimensional, get, r, part, name, pres_parent, prefix):
    """One line of an extract."""
    if name not in gaap_schema:
        raise SystemExit(f"{name} is in the spreadsheet but not in {prefix}.xsd")
    requirement = get(r, "fiscalRequirement")
    if requirement not in REQUIREMENT:
        raise SystemExit(f"{name}: unknown fiscalRequirement {requirement!r}")
    calc_parent, weight = parent.get(name, ("", ""))
    s = gaap_schema[name]
    return {"element": name, "part": part, "parent": calc_parent, "weight": weight, "pres_parent": pres_parent,
            "balance": get(r, "balance"), "period": s["period"], "requirement": REQUIREMENT[requirement],
            "kst": "1" if get(r, "legalFormKSt") == "true" else "",
            "eu": "1" if get(r, "legalFormEU") == "true" else "", "not_permitted": get(r, "notPermittedFor"),
            "abstract": s["abstract"], "nillable": s["nillable"], "type": s["type"],
            "label": get(r, "terse60 de") or get(r, "standard de"),
            "dimensional": "1" if name in dimensional else ""}


def extract(taxonomy_dir, micro_xlsx, gcd_xlsx, version="6.8", out_dir=None, full_xlsx=None):
    taxonomy_dir = Path(taxonomy_dir)
    found = sorted(taxonomy_dir.rglob("de-gaap-ci-*-shell-fiscal-microbilg.xsd"))
    if not found:
        raise SystemExit(f"no de-gaap-ci-*-shell-fiscal-microbilg.xsd under {taxonomy_dir}")
    gaap_dir = found[0].parent
    prefix = found[0].name.replace("-shell-fiscal-microbilg.xsd", "")
    stamp = prefix.replace("de-gaap-ci-", "")
    gcd_dir = gaap_dir.parent / f"de-gcd-{stamp}"
    out_dir = Path(out_dir or Path(__file__).resolve().parent)
    out_dir.mkdir(exist_ok=True)

    written = [gaap_extract(gaap_dir, prefix, stamp, micro_xlsx, "microbilg", version, out_dir)]
    if full_xlsx:
        written.append(gaap_extract(gaap_dir, prefix, stamp, full_xlsx, "gkv", version, out_dir))

    gcd_schema = schema_elements(gcd_dir / f"de-gcd-{stamp}.xsd")
    rows = read_sheet(gcd_xlsx)
    col, header = columns(rows)
    get = lambda r, title: (r.get(col[title]) or "").strip()
    attrs = {}
    for r in rows[header + 1:]:
        name = get(r, "name")
        if name and name not in attrs:
            attrs[name] = (REQUIREMENT.get(get(r, "fiscalRequirement"), get(r, "fiscalRequirement")),
                           "1" if get(r, "legalFormKSt") == "true" else "",
                           "1" if get(r, "legalFormEU") == "true" else "", get(r, "standard de"))
    gcd_path = out_dir / f"gcd-{version}.csv"
    with open(gcd_path, "w", newline="", encoding="utf-8") as f:
        f.write(f"# GCD-Modul {version} ({stamp}), (c) XBRL Deutschland e.V., published on https://www.esteuer.de/ ; "
                f"extracted by taxonomy.py from de-gcd-{stamp}.xsd and {Path(gcd_xlsx).name} "
                f"sha256 {sha256(gcd_xlsx)}\n")
        w = csv.writer(f)
        w.writerow(["element", "substitution", "type", "nillable", "period", "model", "children", "requirement", "kst", "eu",
                    "label"])
        for name, s in gcd_schema.items():
            req, kst, eu, label = attrs.get(name, ("", "", "", ""))
            w.writerow([name, s["substitution"], s["type"], s["nillable"], s["period"], s["model"], s["children"], req, kst, eu,
                        label])
    return written + [gcd_path]


if __name__ == "__main__":
    args = sys.argv[1:]
    full = None
    if "--full" in args:
        i = args.index("--full")
        full = args[i + 1]
        del args[i:i + 2]
    if len(args) < 3:
        print(__doc__)
        sys.exit(2)
    for p in extract(*args[:4], full_xlsx=full):
        print(f"wrote {p}")
