"""
Tests of the E-Bilanz software on a fictitious company (Muster Tech UG). No real company's data.

    python3 -m unittest test_ebilanz          (from this folder)

The optional ERiC test runs only when ERIC_HOME and EBILANZ_HERSTELLER_ID are set; it validates the
fixture file locally and never sends.
"""
import contextlib
import io
import os
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

import ebilanz
import eric_send
import validate

HERE = Path(__file__).resolve().parent
D = Decimal
XBRLI = "{http://www.xbrl.org/2003/instance}"
XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"
GAAP_NS = "{http://www.xbrl.de/taxonomies/de-gaap-ci-2024-04-01}"
GCD_NS = "{http://www.xbrl.de/taxonomies/de-gcd-2024-04-01}"
TODAY = date(2026, 1, 15)

STAMMDATEN = """key,value,note
company_name,Muster Tech UG (haftungsbeschränkt),fictitious
legal_status,UG,
street,Beispielweg,
house_no,1,
zip,10115,
city,Berlin,
country,Deutschland,
steuernummer,27/612/34567,fictitious Berlin form
land,Berlin,
register_number,HRB 000000 B,
ust_idnr,,
business,Softwareentwicklung,
income_classification,trade,
accounting_standard,HAOE,
shareholder_name,Erika Mustermann,
shareholder_legal_status,NPP,
shareholder_share,1/1,
shareholder_taxnumber,,
shareholder_taxid,,
"""

# account: (name, line of the Jahresabschluss, type, opening, closing), debit-positive.
# A year with a profit and a positive equity: result 2.500, equity 500.
PROFIT_YEAR = {
    "0320": ("Pkw", "A.II", "aktiva", D("12000.00"), D("10000.00")),
    "0480": ("GWG", "A.II", "aktiva", D("0.00"), D("1.00")),
    "1200": ("Bank", "B.IV", "aktiva", D("1000.00"), D("6199.00")),
    "0800": ("Gezeichnetes Kapital", "P.A.I", "passiva", D("-1000.00"), D("-1000.00")),
    "0868": ("Verlustvortrag", "P.A.IV", "passiva", D("3000.00"), D("3000.00")),
    "0977": ("Rückstellungen", "P.B", "passiva", D("0.00"), D("-500.00")),
    "0730": ("Gesellschafterdarlehen", "P.C1", "passiva", D("-15000.00"), D("-15000.00")),
    "1576": ("Vorsteuer 19 %", "P.C2", "passiva", D("0.00"), D("50.00")),
    "1776": ("Umsatzsteuer 19 %", "P.C2", "passiva", D("0.00"), D("-250.00")),
    "8400": ("Erlöse 19 %", "G1", "ertrag", D("0"), D("-5000.00")),
    "8611": ("Sachbezüge Kfz", "G2", "ertrag", D("0"), D("-1200.00")),
    "4830": ("Abschreibungen", "G5", "aufwand", D("0"), D("2000.00")),
    "4980": ("Betriebsbedarf", "G6", "aufwand", D("0"), D("1300.00")),
    "4970": ("Nebenkosten des Geldverkehrs", "G6", "aufwand", D("0"), D("200.00")),
    "4510": ("Kfz-Steuer", "G9", "aufwand", D("0"), D("200.00")),
}


def loss_year():
    """The same company with a loss of 2.000: equity -4.000, shown as an uncovered deficit."""
    year = dict(PROFIT_YEAR)
    year["4980"] = ("Betriebsbedarf", "G6", "aufwand", D("0"), D("5800.00"))
    year["1200"] = ("Bank", "B.IV", "aktiva", D("1000.00"), D("1699.00"))
    return year


@dataclass
class Row:
    opening: Decimal
    closing: Decimal


class Ledger:
    """A minimal implementation of the interface README.md describes."""

    def __init__(self, accounts, adopted_on=None, clean=True):
        self.accounts, self._adopted, self.clean = accounts, adopted_on, clean

    def trial_balance(self, year):
        return {a: Row(o, c) for a, (_, _, _, o, c) in self.accounts.items()}

    def position(self, account):
        return self.accounts[account][1]

    def account_name(self, account):
        return self.accounts[account][0]

    def refuse_unless_clean(self, year, what):
        if not self.clean:
            raise SystemExit(f"refused: {year} has errors; no {what}")

    def adopted_on(self, year):
        if self._adopted is None:
            raise SystemExit(f"no Feststellung for {year}")
        return self._adopted

    def totals(self, year, tb=None):
        tb = tb or self.trial_balance(year)
        by = defaultdict(Decimal)
        result = D(0)
        for a, r in tb.items():
            _, pos, kind, _, _ = self.accounts[a]
            if r.closing == 0:
                continue
            if pos.startswith("P."):
                by[pos] += -r.closing
            elif pos.startswith("G"):
                by[pos] += -r.closing if kind == "ertrag" else r.closing
                result -= r.closing
            else:
                by[pos] += r.closing
        equity = by["P.A.I"] + by["P.A.IV"] + result
        deficit = -equity if equity < 0 else D(0)
        aktiva = sum((v for k, v in by.items() if not k.startswith(("P.", "G"))), D(0)) + deficit
        passiva = max(equity, D(0)) + by["P.B"] + by["P.C1"] + by["P.C2"]
        return {"by_position": dict(by), "result": result, "equity": equity, "deficit": deficit,
                "aktiva": aktiva, "passiva": passiva}


def parse(xbrl):
    """A small independent reader: (facts {name: Decimal}, nils {name}, fact elements, root)."""
    root = ET.fromstring(xbrl.encode("utf-8"))
    facts, nils, elements = {}, set(), []
    for e in root:
        if e.tag.startswith(GAAP_NS):
            name = e.tag[len(GAAP_NS):]
            elements.append((name, e))
            if e.get(XSI_NIL) == "true":
                nils.add(name)
            else:
                facts[name] = D(e.text)
    return facts, nils, elements, root


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ebilanz-test-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.stammdaten = self.write("stammdaten.csv", STAMMDATEN)
        self.gaap = ebilanz.ebilanz_taxonomy(2025)[2]

    def write(self, name, text):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def generate(self, accounts=None, preliminary=True, adopted_on=None, today=TODAY, **kw):
        ledger = Ledger(accounts or PROFIT_YEAR, adopted_on=adopted_on)
        return ebilanz.generate(ledger, 2025, kw.pop("stammdaten", self.stammdaten), preliminary=preliminary,
                                today=today, **kw)

    def refusal(self, **kw):
        with self.assertRaises(SystemExit) as refused:
            self.generate(**kw)
        return str(refused.exception)

    def mapping_with(self, old, new):
        text = ebilanz.MAPPING_SKR03.read_text(encoding="utf-8")
        assert old in text
        return self.write("mapping.csv", text.replace(old, new))


class GeneratorTests(Fixture):
    """The behaviour carried over from the books' original E-Bilanz tests."""

    def test_the_instance_carries_the_ledger_rolled_up_and_ties_to_the_jahresabschluss(self):
        xml, _, f = self.generate()
        v, t = f["values"], Ledger(PROFIT_YEAR).totals(2025)
        self.assertEqual((v["bs.ass"], v["bs.eqLiab"]), (t["aktiva"], t["aktiva"]))
        self.assertEqual(v["ismi.netIncome"], D("2500.00"))
        self.assertEqual(v["bs.eqLiab.equity.netIncome"], D("2500.00"))
        self.assertEqual(v["bs.ass.fixAss.tan.otherEquipm.passengerCars"], D("10000.00"))
        self.assertEqual(v["is.netIncome.regular.operatingTC.otherOpRevenue.ownConsumption.nonCashBenefitsCompCar"], D("1200.00"))
        self.assertEqual(v["ismi.netIncome.otherCost"], D("1500.00"))
        self.assertEqual(v["bs.eqLiab.liab.other.theroffTax.vat"], D("200.00"))      # Vorsteuer netted
        self.assertIn('<de-gaap-ci:bs.ass contextRef="I" unitRef="EUR" decimals="2">', xml)
        self.assertIn('<de-gaap-ci:bs.ass.prepaidExp xsi:nil="true" contextRef="I" unitRef="EUR"/>', xml)
        self.assertIn('<de-gaap-ci:bs.ass.deficitNotCoveredByCapital.privateAccountSP xsi:nil="true"', xml)
        self.assertNotRegex(xml, r'privateAccountSP[^>]*decimals=')
        self.assertIn("reportStatus.reportStatus.V ", xml)
        self.assertIn(">1127061234567<", xml)
        errors, _ = validate.validate(self.write("x.xbrl", xml))
        self.assertEqual(errors, [])

    def test_an_account_without_a_mapping_is_refused(self):
        text = ebilanz.MAPPING_SKR03.read_text(encoding="utf-8")
        mapping = self.write("mapping.csv", "\n".join(l for l in text.splitlines() if not l.startswith("4970,")) + "\n")
        message = self.refusal(mapping_path=mapping)
        self.assertIn("4970", message)
        self.assertIn("no line in mapping.csv", message)

    def test_a_mapping_outside_the_accounts_jahresabschluss_line_is_refused(self):
        line = "4970,is.netIncome.regular.operatingTC.otherCost.miscellaneous"
        message = self.refusal(mapping_path=self.mapping_with(line, "4970,is.netIncome.otherTaxes.other"))
        self.assertIn("not below ismi.netIncome.otherCost", message)
        message = self.refusal(mapping_path=self.mapping_with(line, "4970,is.netIncome.no.such.position"))
        self.assertIn("does not have", message)

    def test_aktiva_unequal_passiva_is_refused(self):
        class Lopsided(Ledger):
            def totals(self, year, tb=None):
                t = super().totals(year, tb)
                return dict(t, aktiva=t["aktiva"] + D("0.01"))
        with self.assertRaises(SystemExit) as refused:
            ebilanz.generate(Lopsided(PROFIT_YEAR), 2025, self.stammdaten, preliminary=True, today=TODAY)
        self.assertIn("does not tie", str(refused.exception))

    def test_a_final_e_bilanz_needs_the_adopted_accounts(self):
        self.assertIn("Feststellung", self.refusal(preliminary=False))
        with self.assertRaises(SystemExit) as refused:
            ebilanz.generate(Ledger(PROFIT_YEAR, clean=False), 2025, self.stammdaten, preliminary=True)
        self.assertIn("has errors", str(refused.exception))

    def test_the_berlin_steuernummer_in_its_13_digit_form(self):
        self.assertEqual(ebilanz.steuernummer_13("27/612/34567", "Berlin"), "1127061234567")
        with self.assertRaises(SystemExit):
            ebilanz.steuernummer_13("27/612/34567", "Bayern")       # only Berlin's rule is implemented
        with self.assertRaises(SystemExit):
            ebilanz.steuernummer_13("2761234567", "Berlin")          # not the form FF/BBB/UUUUP

    def test_a_year_without_a_taxonomy_is_refused(self):
        with self.assertRaises(SystemExit) as refused:
            ebilanz.generate(Ledger(PROFIT_YEAR), 2019, self.stammdaten, preliminary=True)
        self.assertIn("no taxonomy version", str(refused.exception))

    def test_missing_stammdaten_are_refused(self):
        self.assertIn("no Stammdaten file", self.refusal(stammdaten=self.tmp / "none.csv"))
        broken = self.write("s.csv", STAMMDATEN.replace("steuernummer,27/612/34567", "steuernummer,"))
        self.assertIn("no value for steuernummer", self.refusal(stammdaten=broken))
        odd = self.write("t.csv", STAMMDATEN.replace("accounting_standard,HAOE", "accounting_standard,IFRS"))
        self.assertIn("accounting_standard IFRS", self.refusal(stammdaten=odd))


class BetriebsvermoegensvergleichTests(Fixture):
    def check(self, accounts, start, end, result):
        _, _, f = self.generate(accounts)
        v = f["values"]
        self.assertEqual(v["BVV.profitLoss.assetsPreviousYear.assets"], start)       # capital + Vortrag at opening
        self.assertEqual(v["BVV.profitLoss.assetsCurrentYear"], end)                 # equity less uncovered deficit
        self.assertEqual(v["BVV.profitLoss"], end - start)
        self.assertEqual(v["BVV.profitLoss"], v["ismi.netIncome"])
        self.assertEqual(v["BVV.profitLoss"], result)

    def test_a_profit_year(self):
        self.check(PROFIT_YEAR, D("-2000.00"), D("500.00"), D("2500.00"))

    def test_a_loss_year_with_an_uncovered_deficit(self):
        self.check(loss_year(), D("-2000.00"), D("-4000.00"), D("-2000.00"))

    def test_an_einlage_booked_to_capital_is_reported_as_one(self):
        # 0.1.0 refused this year; a capital increase paid in is an Einlage of the BVV.
        accounts = dict(PROFIT_YEAR)
        accounts["0800"] = ("Gezeichnetes Kapital", "P.A.I", "passiva", D("-1000.00"), D("-1500.00"))
        accounts["1200"] = ("Bank", "B.IV", "aktiva", D("1000.00"), D("6699.00"))
        _, md, f = self.generate(accounts)
        v = f["values"]
        self.assertEqual(v["BVV.profitLoss.contribution"], D("500.00"))
        self.assertNotIn("BVV.profitLoss.withdrawalDistrib", v)
        self.assertEqual(v["BVV.profitLoss.assetsCurrentYear"] - v["BVV.profitLoss.assetsPreviousYear.assets"]
                         - v["BVV.profitLoss.contribution"], v["ismi.netIncome"])
        self.assertIn("Einlagen im Wirtschaftsjahr", md)


class PermittedAndMussfeldTests(Fixture):
    def test_a_value_on_a_not_permitted_position_is_refused(self):
        line = "4980,is.netIncome.regular.operatingTC.otherCost.miscellaneous"
        mapping = self.mapping_with(line, "4980,is.netIncome.regular.operatingTC.otherCost.addPreTaxRes.EStG6b_10")
        self.assertIn("may carry no value in a HAOE balance sheet", self.refusal(mapping_path=mapping))

    def test_not_permitted_and_partnership_mussfelder_are_nil_only(self):
        xml, _, f = self.generate()
        facts, nils, _, _ = parse(xml)
        not_permitted = {n for n, g in self.gaap.items() if g["not_permitted"].strip()}
        partnership = {n for n, g in self.gaap.items() if g["kst"] != "1"}
        self.assertTrue(nils & not_permitted and nils & partnership)
        self.assertEqual(set(facts) & not_permitted, set())
        self.assertEqual(set(facts) & partnership, set())

    def test_every_mussfeld_is_present_once(self):
        xml, _, _ = self.generate()
        facts, nils, elements, root = parse(xml)
        required = []
        for n, g in self.gaap.items():
            if g["requirement"] not in ("M", "MK", "S") or g["abstract"] == "true":
                continue
            chain = [n] + ebilanz.ebilanz_ancestors(self.gaap, n) + ([g["pres_parent"]] if g["pres_parent"] else [])
            if any("Einreichung an Finanzverwaltung" in self.gaap.get(c, {}).get("not_permitted", "") for c in chain):
                continue
            required.append(n)
        self.assertGreater(len(required), 100)
        self.assertEqual([n for n in required if n not in facts and n not in nils], [])
        twice = [k for k, c in Counter((n, e.get("contextRef")) for n, e in elements).items() if c > 1]
        self.assertEqual(twice, [])
        for tup in root.iter():                       # no element twice inside one GCD tuple
            kids = Counter(c.tag for c in tup if c.tag.startswith(GCD_NS))
            self.assertEqual([t for t, c in kids.items() if c > 1], [], tup.tag)


class CalculationAndFormatTests(Fixture):
    def foots(self, accounts):
        xml, _, _ = self.generate(accounts)
        facts, _, _, _ = parse(xml)
        children = defaultdict(list)
        for n, g in self.gaap.items():
            if g["parent"]:
                children[g["parent"]].append(n)
        checked = 0
        for parent, kids in children.items():
            reported = [k for k in kids if k in facts]
            if parent in facts and reported:
                self.assertEqual(facts[parent], sum(int(self.gaap[k]["weight"]) * facts[k] for k in reported), parent)
                checked += 1
        self.assertGreater(checked, 10)
        return facts

    def test_every_total_is_the_weighted_sum_of_its_parts_in_a_profit_year(self):
        facts = self.foots(PROFIT_YEAR)
        self.assertEqual(facts["bs.eqLiab.equity"], D("500.00"))
        self.assertNotIn("bs.ass.deficitNotCoveredByCapital", facts)

    def test_every_total_is_the_weighted_sum_of_its_parts_with_a_negative_equity(self):
        facts = self.foots(loss_year())
        self.assertEqual(facts["bs.eqLiab.equity"], D("0.00"))
        self.assertEqual(facts["bs.ass.deficitNotCoveredByCapital"], D("4000.00"))
        self.assertEqual(facts["bs.eqLiab.equity.deficitNotCoveredByCapital"], D("4000.00"))
        self.assertEqual(facts["bs.ass"], facts["bs.eqLiab"])

    def test_contexts_units_and_decimals(self):
        xml, _, _ = self.generate()
        _, _, elements, root = parse(xml)
        contexts = {c.get("id"): c for c in root.iter(XBRLI + "context")}
        self.assertIsNotNone(contexts["I"].find(f"{XBRLI}period/{XBRLI}instant"))
        self.assertIsNotNone(contexts["D"].find(f"{XBRLI}period/{XBRLI}startDate"))
        self.assertEqual(root.find(f"{XBRLI}unit/{XBRLI}measure").text, "iso4217:EUR")
        parts = Counter()
        for name, e in elements:
            g = self.gaap[name]
            parts[g["part"]] += 1
            self.assertEqual(e.get("contextRef"), "I" if g["part"] == "B" else "D", name)
            self.assertEqual(e.get("contextRef"), "I" if g["period"] == "instant" else "D", name)
            self.assertEqual(e.get("unitRef"), "EUR")
            if e.get(XSI_NIL) == "true":
                self.assertIsNone(e.get("decimals"), name)
                self.assertFalse((e.text or "").strip())
            else:
                self.assertEqual(e.get("decimals"), "2")
                self.assertRegex(e.text, r"^-?\d+\.\d\d$")
        self.assertTrue(parts["B"] and parts["GuV"] and parts["BVV"])


class GcdTests(Fixture):
    def gcd(self, xml):
        root = ET.fromstring(xml.encode("utf-8"))
        return {e.tag[len(GCD_NS):]: e for e in root.iter() if e.tag.startswith(GCD_NS)}

    def test_master_data_of_a_draft(self):
        xml, md, f = self.generate()
        g = self.gcd(xml)
        self.assertEqual(g["genInfo.company.id.name"].text, "Muster Tech UG (haftungsbeschränkt)")
        self.assertIn("genInfo.company.id.legalStatus.legalStatus.UG", g)
        self.assertEqual(g["genInfo.company.id.idNo.type.companyId.ST13"].text, "1127061234567")
        self.assertEqual(g["genInfo.company.id.idNo.type.companyId.BF4"].text, "1127")
        self.assertEqual(g["genInfo.company.id.idNo.type.companyId.UID"].get(XSI_NIL), "true")    # empty: NIL
        self.assertEqual(g["genInfo.report.period.fiscalYearBegin"].text, "2025-01-01")
        self.assertEqual(g["genInfo.report.period.balSheetClosingDate"].text, "2025-12-31")
        self.assertEqual(g["genInfo.report.period.fiscalPreviousYearEnd"].text, "2024-12-31")
        self.assertEqual(g["genInfo.doc.id.generationDate"].text, "2026-01-15")
        self.assertIn("genInfo.report.id.reportStatus.reportStatus.V", g)
        self.assertNotIn("genInfo.report.id.reportStatus.reportStatus.E", g)
        self.assertNotIn("genInfo.report.id.reportStatus.reportStatus.dateofapproval", g)
        self.assertIn("vorläufig", md)
        self.assertIn('scheme="http://www.rzf-nrw.de/Steuernummer">1127061234567<', xml)

    def test_master_data_of_the_final_file(self):
        xml, md, f = self.generate(preliminary=False, adopted_on=date(2025, 11, 30))
        g = self.gcd(xml)
        self.assertEqual(f["status"], "E")
        self.assertIn("genInfo.report.id.reportStatus.reportStatus.E", g)
        self.assertNotIn("genInfo.report.id.reportStatus.reportStatus.V", g)
        self.assertEqual(g["genInfo.report.id.reportStatus.reportStatus.dateofapproval"].text, "2025-11-30")
        self.assertIn("festgestellt am 30.11.2025", md)

    def test_the_gcd_elements_exist_in_the_module(self):
        xml, _, _ = self.generate()
        gcd = ebilanz.ebilanz_taxonomy(2025)[3]
        self.assertEqual([n for n in self.gcd(xml) if n not in gcd], [])


class DeterminismAndRoundTripTests(Fixture):
    def test_the_same_books_give_the_same_bytes(self):
        a, md_a, _ = self.generate()
        b, md_b, _ = self.generate()
        self.assertEqual((a, md_a), (b, md_b))
        c, _, _ = self.generate(today=date(2026, 2, 1))
        diff = [(x, y) for x, y in zip(a.splitlines(), c.splitlines()) if x != y]
        self.assertEqual(len(diff), 1)
        self.assertIn("generationDate", diff[0][0])

    def test_the_file_read_back_gives_the_ledger(self):
        for accounts in (PROFIT_YEAR, loss_year()):
            ledger = Ledger(accounts)
            t = ledger.totals(2025)
            xml, _, _ = self.generate(accounts)
            facts, _, _, _ = parse(xml)
            mapping = ebilanz.read_mapping()
            by_element = defaultdict(Decimal)
            for a, (_, line, _, _, closing) in accounts.items():
                anchor = ebilanz.EBILANZ_ANCHOR[line]
                element = next(e for e in ebilanz.Mapping.candidates(mapping[a], closing)
                               if e == anchor or anchor in ebilanz.ebilanz_ancestors(self.gaap, e))
                by_element[element] += closing if self.gaap[element]["balance"] == "debit" else -closing
            for element, amount in by_element.items():
                self.assertEqual(facts[element], amount, element)
            self.assertEqual(facts["bs.ass"], t["aktiva"])
            self.assertEqual(facts["bs.eqLiab"], t["passiva"])
            self.assertEqual(facts["ismi.netIncome"], t["result"])
            lines = defaultdict(Decimal)
            for code, amount in t["by_position"].items():
                lines[ebilanz.EBILANZ_ANCHOR[code]] += amount
            for anchor, amount in lines.items():
                self.assertEqual(facts.get(anchor, D(0)), amount, anchor)
            start = -(accounts["0800"][3] + accounts["0868"][3])
            self.assertEqual(facts["BVV.profitLoss.assetsPreviousYear.assets"], start)
            self.assertEqual(facts["BVV.profitLoss.assetsCurrentYear"], t["equity"])
            self.assertEqual(facts["BVV.profitLoss"], t["equity"] - start)


class EnvelopeTests(Fixture):
    def test_the_envelope_carries_the_testmerker_unless_production(self):
        xml, _, _ = self.generate()
        test = eric_send.envelope(xml, "00000")
        self.assertIn("<Testmerker>700000004</Testmerker>", test)
        self.assertIn("<ebilanz:stichtag>20251231</ebilanz:stichtag>", test)
        self.assertIn('<Empfaenger id="F">1127</Empfaenger>', test)
        self.assertNotIn("<Testmerker>", eric_send.envelope(xml, "00000", production=True))
        ET.fromstring(test.encode("utf-8"))

    def test_a_herstellerid_is_required(self):
        xml, _, _ = self.generate()
        for bad in (None, "", "1234", "abcde", "123456"):
            with self.assertRaises(SystemExit):
                eric_send.envelope(xml, bad)

    def test_the_datenlieferant(self):
        s = ebilanz.read_stammdaten(self.stammdaten)
        self.assertEqual(eric_send.datenlieferant(dict(s, contact_email="a@b.de")),
                         "Muster Tech UG (haftungsbeschränkt); Beispielweg; 1; ; ; 10115; Berlin; Deutschland; ; a@b.de")
        self.assertTrue(eric_send.datenlieferant({"company_name": "A; B & C"}).startswith("A, B &amp; C; "))
        with self.assertRaises(SystemExit):
            eric_send.datenlieferant(dict(s, company_name="x" * 250))

    def test_a_file_that_is_not_an_e_bilanz_is_refused(self):
        with self.assertRaises(SystemExit):
            eric_send.envelope("<xml/>", "00000")


class EricWithoutLibraryTests(Fixture):
    PIN = "PIN-must-never-appear-4711"

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = eric_send.main(list(argv))
        return code, out.getvalue()

    def setUp(self):
        super().setUp()
        xml, _, _ = self.generate()
        self.xbrl = str(self.write("E-Bilanz-2025.xbrl", xml))
        self.cert = str(self.write("cert.pfx", "not a certificate"))
        self.nolib = str(self.tmp / "no-eric")

    def test_every_action_refuses_cleanly_and_never_asks_for_the_pin(self):
        with mock.patch.object(eric_send.getpass, "getpass", side_effect=AssertionError("PIN asked")) as asked, \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ERIC_HOME", None)
            for argv in (["info", self.xbrl, "--eric", self.nolib],
                         ["validate", self.xbrl, "--stammdaten", str(self.stammdaten), "--hersteller-id", "00000", "--eric", self.nolib],
                         ["send", self.xbrl, "--stammdaten", str(self.stammdaten), "--hersteller-id", "00000",
                          "--certificate", self.cert, "--i-mean-it", "--eric", self.nolib],
                         ["validate", self.xbrl, "--stammdaten", str(self.stammdaten), "--hersteller-id", "00000"]):
                code, out = self.run_main(*argv)
                self.assertEqual(code, 2, argv)
                self.assertIn("nothing was done", out)
            asked.assert_not_called()

    def test_send_refuses_without_i_mean_it_or_a_certificate(self):
        with mock.patch.object(eric_send.getpass, "getpass", side_effect=AssertionError("PIN asked")):
            base = ["send", self.xbrl, "--stammdaten", str(self.stammdaten), "--hersteller-id", "00000", "--eric", self.nolib]
            self.assertEqual(self.run_main(*base, "--certificate", self.cert)[0], 2)
            self.assertEqual(self.run_main(*base, "--certificate", str(self.tmp / "none.pfx"), "--i-mean-it")[0], 2)

    def test_envelope_without_stammdaten_is_refused(self):
        with self.assertRaises(SystemExit) as refused:
            self.run_main("envelope", self.xbrl, "--hersteller-id", "00000")
        self.assertIn("no Stammdaten file", str(refused.exception))
        code, out = self.run_main("envelope", self.xbrl, "--hersteller-id", "00000", "--stammdaten", str(self.stammdaten),
                                  "--out", str(self.tmp / "env.xml"))
        self.assertEqual(code, 0)
        self.assertIn("Muster Tech UG", (self.tmp / "env.xml").read_text(encoding="utf-8"))

    def test_the_pin_is_never_written_anywhere(self):
        seen = {}

        class FakeEric:
            def __init__(self, folder, log_dir):
                self.log_dir = log_dir

            def process(self, doc, datenart, flags, certificate=None, pin=None):
                seen["pin"], seen["flags"] = pin, flags
                (self.log_dir / "eric.log").write_text("log without secrets", encoding="utf-8")
                return 0, "", "<answer/>", "<reply/>"

            def close(self):
                pass
        logs = self.tmp / "logs"
        logs.mkdir()
        with mock.patch.object(eric_send, "library_path", return_value=Path("libericapi.dylib")), \
                mock.patch.object(eric_send, "Eric", FakeEric), \
                mock.patch.object(eric_send.tempfile, "mkdtemp", return_value=str(logs)), \
                mock.patch.object(eric_send.getpass, "getpass", return_value=self.PIN) as asked:
            code, out = self.run_main("send", self.xbrl, "--stammdaten", str(self.stammdaten), "--hersteller-id", "00000",
                                      "--certificate", self.cert, "--i-mean-it", "--eric", str(self.tmp))
        self.assertEqual(code, 0)
        asked.assert_called_once()
        self.assertEqual(seen["pin"], self.PIN)
        self.assertEqual(seen["flags"], eric_send.ERIC_VALIDIERE | eric_send.ERIC_SENDE)
        self.assertNotIn(self.PIN, out)
        for path in self.tmp.rglob("*"):
            if path.is_file():
                self.assertNotIn(self.PIN.encode(), path.read_bytes(), path)


class EricFolderTests(unittest.TestCase):
    def test_the_option_wins_over_eric_home(self):
        with mock.patch.dict(os.environ, {"ERIC_HOME": "/from/env"}):
            self.assertEqual(eric_send.eric_dir("/from/option"), Path("/from/option"))
            self.assertEqual(eric_send.eric_dir(None), Path("/from/env"))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(eric_send.eric_dir(None))          # no default path is built in
            self.assertIsNone(eric_send.library_path(None))


@unittest.skipUnless(os.environ.get("ERIC_HOME") and os.environ.get("EBILANZ_HERSTELLER_ID"),
                     "ERiC validation: set ERIC_HOME and EBILANZ_HERSTELLER_ID to run it (it never sends)")
class EricValidationTests(Fixture):
    def test_eric_validates_the_fixture_file(self):
        xml, _, _ = self.generate()
        path = self.write("E-Bilanz-2025.xbrl", xml)
        with mock.patch.object(eric_send.getpass, "getpass", side_effect=AssertionError("PIN asked")):
            code = eric_send.main(["validate", str(path), "--stammdaten", str(self.stammdaten),
                                   "--hersteller-id", os.environ["EBILANZ_HERSTELLER_ID"]])
        self.assertEqual(code, 0)


class ExtractTests(unittest.TestCase):
    def test_the_extracts_name_their_source(self):
        for name in ("taxonomy-6.8.csv", "gcd-6.8.csv"):
            first = (HERE / name).read_text(encoding="utf-8").splitlines()[0]
            self.assertTrue(first.startswith("# ") and "XBRL Deutschland" in first and "sha256" in first, name)

    def test_the_skr03_mapping_names_only_taxonomy_positions(self):
        mapping = ebilanz.read_mapping()
        for shell in ebilanz.SHELLS:
            gaap = ebilanz.ebilanz_taxonomy(2025, shell)[2]
            self.assertEqual(sorted(e for e in mapping.elements() if e not in gaap), [], shell)
        self.assertTrue(all(re.fullmatch(r"\d{4}(-\d{4})?", line["key"]) for line in mapping.lines()))


if __name__ == "__main__":
    unittest.main()
