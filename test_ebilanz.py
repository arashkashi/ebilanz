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
        if e.tag.startswith(GAAP_NS) and e.tag != GAAP_NS + ebilanz.KONTENNACHWEIS:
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
            if g["dimensional"] == "1" or n in ebilanz.ERIC_NOT_VALID["6.8"]:
                continue                              # a table's position; not valid for the year in ERiC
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
            if g["dimensional"] == "1":               # the Anlagenspiegel's NIL total, in its table context
                self.assertEqual((name, e.get("contextRef")), ebilanz.ANLAGENSPIEGEL[1::-1])
                continue
            if g["part"] in ("B", "GuV", "BVV"):
                self.assertEqual(e.get("contextRef"), "I" if g["part"] == "B" else "D", name)
            self.assertEqual(e.get("contextRef"), "I" if g["period"] == "instant" else "D", name)
            self.assertEqual(e.get("unitRef"), "EUR" if g["type"] == "xbrli:monetaryItemType" else None, name)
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


# ---------------------------------------------------------------------------------------------------
# Generic companies: three fictitious Kapitalgesellschaften with their own charts, lines and Stammdaten
# ---------------------------------------------------------------------------------------------------

def stammdaten(name, legal, **extra):
    rows = {"company_name": name, "legal_status": legal, "street": "Musterstraße", "house_no": "7", "zip": "80331",
            "city": "München", "country": "Deutschland", "steuernummer": "9143012345677", "land": "Bayern",
            "register_number": "HRB 000001", "ust_idnr": "", "business": "Handel und Dienstleistungen",
            "income_classification": "trade", "accounting_standard": "HAOE", "shareholder_name": "Max Muster",
            "shareholder_legal_status": "NPP", "shareholder_share": "1/1"}
    rows.update(extra)
    return "key,value,note\n" + "".join(f'{k},"{v}",\n' for k, v in rows.items())


def balanced(accounts, plug="1200"):
    """The accounts with the plug account's opening and closing set so that each column sums to zero."""
    out = dict(accounts)
    name, line, kind, _, _ = out[plug]
    opening = -sum((o for a, (_, _, _, o, _) in out.items() if a != plug), D(0))
    closing = -sum((c for a, (_, _, _, _, c) in out.items() if a != plug), D(0))
    out[plug] = (name, line, kind, opening, closing)
    return out


class GenericLedger(Ledger):
    """The interface with any line codes; the Jahresabschluss totals computed from the lines alone."""

    def __init__(self, accounts, movements=None, **kw):
        super().__init__(accounts, **kw)
        if movements is not None:
            self.equity_movements = lambda year: movements

    def totals(self, year, tb=None):
        tb = tb or self.trial_balance(year)
        by, result = defaultdict(Decimal), D(0)
        for a, r in tb.items():
            _, line, kind, _, _ = self.accounts[a]
            if r.closing == 0:
                continue
            if line.startswith("P."):
                by[line] += -r.closing
            elif line.startswith("G"):
                by[line] += -r.closing if kind == "ertrag" else r.closing
                result -= r.closing
            else:
                by[line] += r.closing
        equity = sum((v for k, v in by.items() if k.startswith("P.A")), D(0)) + result
        deficit = -equity if equity < 0 else D(0)
        aktiva = sum((v for k, v in by.items() if not k.startswith(("P.", "G"))), D(0)) + deficit
        passiva = max(equity, D(0)) + sum((v for k, v in by.items() if k.startswith("P.") and not k.startswith("P.A")), D(0))
        return {"by_position": dict(by), "result": result, "equity": equity, "deficit": deficit,
                "aktiva": aktiva, "passiva": passiva}


# A trading GmbH (Kleinstkapitalgesellschaft, MicroBilG GuV): sales at 19 %, 7 % and to the EU, goods in
# stock, staff, a profit. Vorsteuer is a receivable; the liabilities are one line (P.C).
TRADING_GMBH = balanced({
    "0420": ("Büroeinrichtung", "A.II", "aktiva", D("8000.00"), D("6500.00")),
    "3980": ("Bestand Waren", "B.I", "aktiva", D("12000.00"), D("15000.00")),
    "1400": ("Forderungen aus L+L", "B.II", "aktiva", D("9000.00"), D("14280.00")),
    "1576": ("Vorsteuer 19 %", "B.II", "aktiva", D("0.00"), D("950.00")),
    "1200": ("Bank", "B.IV", "aktiva", D("0"), D("0")),
    "0800": ("Gezeichnetes Kapital", "P.A.I", "passiva", D("-25000.00"), D("-25000.00")),
    "0860": ("Gewinnvortrag", "P.A.IV", "passiva", D("-6000.00"), D("-6000.00")),
    "0963": ("Körperschaftsteuerrückstellung", "P.B", "passiva", D("0.00"), D("-2400.00")),
    "0977": ("Rückstellungen für Abschluss", "P.B", "passiva", D("-1500.00"), D("-1800.00")),
    "1600": ("Verbindlichkeiten aus L+L", "P.C", "passiva", D("-7000.00"), D("-9500.00")),
    "1741": ("Lohn- und Kirchensteuer", "P.C", "passiva", D("-600.00"), D("-650.00")),
    "1742": ("Sozialversicherung", "P.C", "passiva", D("-900.00"), D("-950.00")),
    "1776": ("Umsatzsteuer 19 %", "P.C", "passiva", D("-1100.00"), D("-3100.00")),
    "8400": ("Erlöse 19 %", "G1", "ertrag", D("0"), D("-160000.00")),
    "8300": ("Erlöse 7 %", "G1", "ertrag", D("0"), D("-30000.00")),
    "8125": ("Steuerfreie igL", "G1", "ertrag", D("0"), D("-25000.00")),
    "8700": ("Erlösschmälerungen", "G1", "ertrag", D("0"), D("2000.00")),
    "2700": ("Sonstige Erträge", "G2", "ertrag", D("0"), D("-500.00")),
    "3400": ("Wareneingang 19 %", "G3", "aufwand", D("0"), D("98000.00")),
    "3300": ("Wareneingang 7 %", "G3", "aufwand", D("0"), D("18000.00")),
    "3950": ("Bestandsveränderungen Waren", "G3", "aufwand", D("0"), D("-3000.00")),
    "4120": ("Gehälter", "G4", "aufwand", D("0"), D("42000.00")),
    "4130": ("Gesetzliche soziale Aufwendungen", "G4", "aufwand", D("0"), D("8600.00")),
    "4830": ("Abschreibungen", "G5", "aufwand", D("0"), D("1500.00")),
    "4210": ("Miete", "G6", "aufwand", D("0"), D("12000.00")),
    "4360": ("Versicherungen", "G6", "aufwand", D("0"), D("900.00")),
    "4980": ("Sonstiger Betriebsbedarf", "G6", "aufwand", D("0"), D("1300.00")),
    "2200": ("Körperschaftsteuer", "G8", "aufwand", D("0"), D("2400.00")),
    "4320": ("Gewerbesteuer", "G8", "aufwand", D("0"), D("2600.00")),
    "4510": ("Kfz-Steuer", "G9", "aufwand", D("0"), D("200.00")),
})

# A service UG with a loss in the year its capital was paid in: the 1.000 subscribed in the founding year
# were not called (0820 deducted from the capital) and are paid in this year: an Einlage of 1.000.
SERVICE_UG = balanced({
    "0027": ("EDV-Software", "A.I", "aktiva", D("0.00"), D("800.00")),
    "1200": ("Bank", "B.IV", "aktiva", D("0"), D("0")),
    "0800": ("Gezeichnetes Kapital", "P.A.I", "passiva", D("-1000.00"), D("-1000.00")),
    "0820": ("Ausstehende Einlagen, nicht eingefordert", "P.A.I", "passiva", D("1000.00"), D("0.00")),
    "0868": ("Verlustvortrag", "P.A.IV", "passiva", D("400.00"), D("400.00")),
    "0977": ("Rückstellungen", "P.B", "passiva", D("-500.00"), D("-700.00")),
    "0730": ("Gesellschafterdarlehen", "P.C1", "passiva", D("-2000.00"), D("-5000.00")),
    "1576": ("Vorsteuer 19 %", "P.C2", "passiva", D("0.00"), D("210.00")),
    "1776": ("Umsatzsteuer 19 %", "P.C2", "passiva", D("0.00"), D("-570.00")),
    "8400": ("Erlöse 19 %", "G1", "ertrag", D("0"), D("-3000.00")),
    "8338": ("Erlöse Drittland, nicht steuerbar", "G1", "ertrag", D("0"), D("-1200.00")),
    "4822": ("Abschreibungen auf immaterielle VG", "G5", "aufwand", D("0"), D("200.00")),
    "4950": ("Rechts- und Beratungskosten", "G6", "aufwand", D("0"), D("4500.00")),
    "4925": ("Internetkosten", "G6", "aufwand", D("0"), D("600.00")),
    "4970": ("Nebenkosten des Geldverkehrs", "G6", "aufwand", D("0"), D("120.00")),
    "2100": ("Zinsen", "G7", "aufwand", D("0"), D("80.00")),
})

# A small GmbH (kleine Kapitalgesellschaft, § 267 HGB) with the full GuV nach dem Gesamtkostenverfahren:
# production with work in progress, a managing shareholder, interest, and a distribution of 15.000
# from the profit carried forward.
SMALL_GMBH = balanced({
    "0027": ("EDV-Software", "A.I", "aktiva", D("6000.00"), D("4000.00")),
    "0210": ("Maschinen", "A.II", "aktiva", D("90000.00"), D("80000.00")),
    "7050": ("Unfertige Erzeugnisse", "B.I", "aktiva", D("10000.00"), D("16000.00")),
    "1400": ("Forderungen aus L+L", "B.II", "aktiva", D("30000.00"), D("42000.00")),
    "1576": ("Vorsteuer 19 %", "B.II", "aktiva", D("0.00"), D("1900.00")),
    "1200": ("Bank", "B.IV", "aktiva", D("0"), D("0")),
    "0800": ("Gezeichnetes Kapital", "P.A.I", "passiva", D("-50000.00"), D("-50000.00")),
    "0840": ("Kapitalrücklage", "P.A.II", "passiva", D("-10000.00"), D("-10000.00")),
    "0860": ("Gewinnvortrag", "P.A.IV", "passiva", D("-40000.00"), D("-25000.00")),
    "0956": ("Gewerbesteuerrückstellung", "P.B", "passiva", D("-3000.00"), D("-4100.00")),
    "0963": ("Körperschaftsteuerrückstellung", "P.B", "passiva", D("-3500.00"), D("-4600.00")),
    "0640": ("Bankdarlehen", "P.C", "passiva", D("-40000.00"), D("-30000.00")),
    "1600": ("Verbindlichkeiten aus L+L", "P.C", "passiva", D("-12000.00"), D("-15500.00")),
    "1776": ("Umsatzsteuer 19 %", "P.C", "passiva", D("-2500.00"), D("-6400.00")),
    "8400": ("Erlöse 19 %", "GKV1", "ertrag", D("0"), D("-420000.00")),
    "8125": ("Steuerfreie igL", "GKV1", "ertrag", D("0"), D("-60000.00")),
    "8960": ("Bestandsveränderungen unfertige Erzeugnisse", "GKV2", "ertrag", D("0"), D("-6000.00")),
    "2742": ("Versicherungsentschädigungen", "GKV4", "ertrag", D("0"), D("-1500.00")),
    "3000": ("Roh-, Hilfs- und Betriebsstoffe", "GKV5", "aufwand", D("0"), D("150000.00")),
    "3106": ("Fremdleistungen 19 %", "GKV5", "aufwand", D("0"), D("30000.00")),
    "4120": ("Gehälter", "GKV6", "aufwand", D("0"), D("140000.00")),
    "4124": ("Geschäftsführergehalt Gesellschafter", "GKV6", "aufwand", D("0"), D("72000.00")),
    "4130": ("Gesetzliche soziale Aufwendungen", "GKV6", "aufwand", D("0"), D("29000.00")),
    "4822": ("Abschreibungen auf immaterielle VG", "GKV7", "aufwand", D("0"), D("2000.00")),
    "4830": ("Abschreibungen auf Sachanlagen", "GKV7", "aufwand", D("0"), D("10000.00")),
    "4210": ("Miete", "GKV8", "aufwand", D("0"), D("24000.00")),
    "4950": ("Rechts- und Beratungskosten", "GKV8", "aufwand", D("0"), D("6000.00")),
    "2650": ("Sonstige Zinsen", "GKV11", "ertrag", D("0"), D("-300.00")),
    "2100": ("Zinsen", "GKV13", "aufwand", D("0"), D("1900.00")),
    "2200": ("Körperschaftsteuer", "GKV14", "aufwand", D("0"), D("4600.00")),
    "2208": ("Solidaritätszuschlag", "GKV14", "aufwand", D("0"), D("253.00")),
    "4320": ("Gewerbesteuer", "GKV14", "aufwand", D("0"), D("4100.00")),
    "4510": ("Kfz-Steuer", "GKV16", "aufwand", D("0"), D("300.00")),
})

# An Einzelkaufmann (e.K.): the owner's capital 5.000, Privatentnahmen 2.000, Privateinlagen 500; sales
# 10.000, depreciation 400, Gewerbesteuer 300 and non-deductible Bewirtung 100: a result of 9.200 and a
# steuerlicher Gewinn of 9.600. The engine's short GuV lines (G1-G9) in the full GuV.
TRADER_EK = balanced({
    "0420": ("Büroeinrichtung", "A.II", "aktiva", D("0.00"), D("800.00")),
    "1200": ("Bank", "B.IV", "aktiva", D("0"), D("0")),
    "0881": ("Kapital", "P.A.K", "passiva", D("-5000.00"), D("-5000.00")),
    "1801": ("Privatentnahmen allgemein", "P.A.K", "passiva", D("0.00"), D("2000.00")),
    "1891": ("Privateinlagen", "P.A.K", "passiva", D("0.00"), D("-500.00")),
    "1576": ("Vorsteuer 19 %", "P.C2", "passiva", D("0.00"), D("228.00")),
    "1776": ("Umsatzsteuer 19 %", "P.C2", "passiva", D("0.00"), D("-1900.00")),
    "8400": ("Erlöse 19 %", "G1", "ertrag", D("0"), D("-10000.00")),
    "4830": ("Abschreibungen", "G5", "aufwand", D("0"), D("400.00")),
    "4654": ("Nicht abzugsfähige Bewirtungskosten", "G6", "aufwand", D("0"), D("100.00")),
    "4320": ("Gewerbesteuer", "G8", "aufwand", D("0"), D("300.00")),
})
# The e.K. with office supplies (4930) and goods bought (3400, Wareneingang: Materialaufwand, G3)
TRADER_EK_SHOP = balanced({**TRADER_EK, "4930": ("Bürobedarf", "G6", "aufwand", D("0"), D("150.00")),
                           "3400": ("Wareneingang 19 % Vorsteuer", "G3", "aufwand", D("0"), D("1000.00"))})
TRADER_EK_ADDITIONS = {"fpl.additions.tradeTaxEStG4_5b": D("300.00"),
                       "fpl.additions.nonDeductableExpEStG4_5EStG4_7": D("100.00")}
SOLE_OWNER = dict(shareholder_name="", shareholder_legal_status="", shareholder_share="", register_number="HRA 000001")

COMPANIES = {
    "trading GmbH": (TRADING_GMBH, stammdaten("Muster Handels GmbH", "GmbH")),
    "service UG": (SERVICE_UG, stammdaten("Muster Service UG (haftungsbeschränkt)", "UG (haftungsbeschränkt)")),
    "small GmbH": (SMALL_GMBH, stammdaten("Muster Technik GmbH", "gmbh", size_class="klein", kontennachweis="ja")),
}
# The sole owners: not in COMPANIES, whose tests are a corporation's, but in EricCompaniesTests too.
SOLE_OWNERS = {
    "trader e.K.": (TRADER_EK, stammdaten("Erika Muster e.K.", "e.K.", **SOLE_OWNER)),
    # no Kaufmann: no register entry, and the accounting standard left to the default (AO)
    "freelancer": (TRADER_EK, stammdaten("Erika Muster", "Freiberufler", income_classification="selfEmployment",
                                         **{**SOLE_OWNER, "register_number": "", "accounting_standard": ""})),
    "small trader": (TRADER_EK, stammdaten("Erika Muster Werkstatt", "Einzelunternehmen",
                                           **{**SOLE_OWNER, "register_number": "", "accounting_standard": ""})),
}
ADOPTED = date(2026, 5, 20)


class GenericFixture(Fixture):
    def company(self, name, accounts=None, stamm=None, movements=None, today=TODAY, additions=None, adopted=None):
        """The company's E-Bilanz: preliminary, or final when `adopted` gives the date its accounts were made final."""
        default_accounts, default_stamm = {**COMPANIES, **SOLE_OWNERS}[name]
        path = self.write(f"{name}.csv", stamm or default_stamm)
        ledger = GenericLedger(accounts or default_accounts, movements=movements, adopted_on=adopted)
        if name in SOLE_OWNERS:
            ledger.fiscal_additions = lambda year: TRADER_EK_ADDITIONS if additions is None else additions
        return ebilanz.generate(ledger, 2025, path, preliminary=adopted is None, today=today), ledger

    def company_refusal(self, name, **kw):
        with self.assertRaises(SystemExit) as refused:
            self.company(name, **kw)
        return str(refused.exception)


class ThreeCompaniesTests(GenericFixture):
    """Each company: ties to its totals, validates, reads back to its ledger, and is deterministic."""

    def check(self, name):
        (xml, md, f), ledger = self.company(name)
        t = ledger.totals(2025)
        v, root = f["values"], f["root"]
        gaap = f["gaap"]
        self.assertEqual((v["bs.ass"], v["bs.eqLiab"]), (t["aktiva"], t["passiva"]))
        self.assertEqual(v[root], t["result"])
        self.assertEqual(v["bs.eqLiab.equity.netIncome"], t["result"])
        self.assertEqual(v["BVV.profitLoss"], t["result"])
        self.assertEqual(v["BVV.profitLoss.assetsCurrentYear"], t["equity"])
        errors, _ = validate.validate(self.write(f"{name}.xbrl", xml))
        self.assertEqual(errors, [], name)
        # read back: every account on the element under its line's anchor, every line on its anchor
        facts, nils, _, root_el = parse(xml)
        anchors = {**ebilanz.BILANZ_ANCHOR, **ebilanz.GUV_ANCHOR[f["shell"]]}
        mapping = ebilanz.read_mapping()
        by_element = defaultdict(Decimal)
        for a, (_, line, _, _, closing) in ledger.accounts.items():
            if closing == 0:
                continue
            element = next(e for e in ebilanz.Mapping.candidates(mapping[a], closing)
                           if e == anchors[line] or anchors[line] in ebilanz.ebilanz_ancestors(gaap, e))
            by_element[element] += closing if gaap[element]["balance"] == "debit" else -closing
        for element, amount in by_element.items():
            self.assertEqual(facts[element], amount, element)
        lines = defaultdict(Decimal)                   # G6/G7 and G8/G9 share one line of the MicroBilG GuV
        for line, amount in t["by_position"].items():
            lines[anchors[line]] += amount
        for anchor, amount in lines.items():
            self.assertEqual(facts.get(anchor, D(0)), amount, anchor)
        start = -sum((o for a, (_, line, _, o, _) in ledger.accounts.items() if line.startswith("P.A")), D(0))
        self.assertEqual(facts["BVV.profitLoss.assetsPreviousYear.assets"], start)
        self.assertEqual(facts["BVV.profitLoss"], facts["BVV.profitLoss.assetsCurrentYear"] - start
                         + facts.get("BVV.profitLoss.withdrawalDistrib", D(0)) - facts.get("BVV.profitLoss.contribution", D(0)))
        # deterministic: the same books give the same bytes
        (xml2, md2, _), _ = self.company(name)
        self.assertEqual((xml, md), (xml2, md2))
        return xml, md, f, facts, nils

    def test_a_trading_gmbh_with_stock_staff_and_a_profit(self):
        xml, md, f, facts, _ = self.check("trading GmbH")
        P = "is.netIncome.regular.operatingTC.grossTradingProfit."
        self.assertGreater(facts["ismi.netIncome"], 0)
        self.assertEqual(facts[P + "totalOutput.netSales.grossSales.generalRateVAT"], D("160000.00"))
        self.assertEqual(facts[P + "totalOutput.netSales.grossSales.reducedRateVAT"], D("30000.00"))
        self.assertEqual(facts[P + "totalOutput.netSales.grossSales.taxExemptUStG4_1b.VIES_ID"], D("25000.00"))
        self.assertEqual(facts["ismi.netIncome.netSales"], D("213000.00"))
        self.assertEqual(facts[P + "materialServices.material.purchased.inventoryChange"], D("-3000.00"))
        self.assertEqual(facts["bs.ass.currAss.inventory.finishedAndMerch.merchandise.new"], D("15000.00"))
        self.assertEqual(facts["bs.ass.currAss.receiv.other.vat"], D("950.00"))           # Vorsteuer as a receivable
        self.assertEqual(facts["ismi.netIncome.staff"], D("50600.00"))
        self.assertIn("genInfo.company.id.legalStatus.legalStatus.GMBH", xml)
        self.assertIn("shell-fiscal-microbilg.xsd", xml)
        self.assertNotIn("BVV.profitLoss.contribution\" contextRef=\"D\" unitRef=\"EUR\" decimals", xml)

    def test_a_service_ug_with_a_loss_and_its_capital_paid_in(self):
        xml, md, f, facts, nils = self.check("service UG")
        self.assertLess(facts["ismi.netIncome"], 0)
        self.assertEqual(facts["BVV.profitLoss.contribution"], D("1000.00"))
        self.assertIn("BVV.profitLoss.withdrawalDistrib", nils)
        self.assertEqual(facts["BVV.profitLoss.assetsPreviousYear.assets"], D("-400.00"))
        self.assertEqual(facts["bs.ass.deficitNotCoveredByCapital"], D("700.00"))      # 1.000 - 400 - 1.300
        self.assertEqual(facts["BVV.profitLoss.assetsCurrentYear"], D("-700.00"))
        self.assertIn("genInfo.company.id.legalStatus.legalStatus.UG", xml)
        self.assertIn(">9143012345677<", xml)                       # the 13-digit form, Bayern
        self.assertIn("Einlagen im Wirtschaftsjahr", md)

    def test_a_small_gmbh_with_the_full_guv_and_a_kontennachweis(self):
        xml, md, f, facts, nils = self.check("small GmbH")
        self.assertEqual(f["shell"], "gkv")
        self.assertIn("de-gaap-ci-2024-04-01-shell-fiscal.xsd", xml)
        self.assertNotIn("ismi.", xml)
        T = "is.netIncome.regular.operatingTC."
        self.assertEqual(facts[T + "grossTradingProfit.totalOutput.netSales"], D("480000.00"))
        self.assertEqual(facts[T + "grossTradingProfit.totalOutput.inventoryChange.increaseGoodsInProgress"], D("6000.00"))
        self.assertEqual(facts[T + "grossTradingProfit.materialServices"], D("180000.00"))
        self.assertEqual(facts[T + "staff"], D("241000.00"))
        self.assertEqual(facts[T + "staff.salaries.managerPartner"], D("72000.00"))
        self.assertEqual(facts["is.netIncome.regular.fin.netInterest.expenses"], D("1900.00"))
        self.assertEqual(facts["is.netIncome.tax"], D("8953.00"))
        self.assertEqual(facts["is.netIncome.otherTaxes"], D("300.00"))
        self.assertEqual(facts["BVV.profitLoss.withdrawalDistrib"], D("15000.00"))       # the distribution
        self.assertIn("BVV.profitLoss.contribution", nils)
        g = {e.tag.split("}")[1]: e for e in ET.fromstring(xml.encode()).iter() if e.tag.startswith(GCD_NS)}
        for name in ("reportElements.GuV", "reportElements.KS", "sizeClass.sizeClass.KK", "reportedSizeClassBs.K",
                     "reportedSizeClassIs.M"):
            key = next(k for k in g if k.endswith(name))
            self.assertNotEqual(g[key].get(XSI_NIL), "true", name)
        self.assertEqual(g["genInfo.report.id.reportElement.reportElements.GuVMicroBilG"].get(XSI_NIL), "true")
        self.assertNotIn("notesMicroBilG", xml)
        entries = re.findall(r"<de-gaap-ci:detailedInformation\.accountBalances>", xml)
        self.assertEqual(len(entries), sum(1 for _, _, _, _, c in SMALL_GMBH.values() if c != 0))
        self.assertIn(">de-gaap-ci:is.netIncome.regular.operatingTC.staff.salaries.managerPartner<", xml)
        self.assertIn("## Kontennachweis", md)

    def test_the_three_validate_against_the_full_schema_files(self):
        folder = os.environ.get("EBILANZ_TAXONOMY_DIR")
        if not folder:
            self.skipTest("set EBILANZ_TAXONOMY_DIR to the unzipped taxonomy to check against its .xsd files")
        for name in COMPANIES:
            (xml, _, _), _ = self.company(name)
            errors, notes = validate.validate(self.write(f"{name}.xbrl", xml), folder)
            self.assertEqual(errors, [], name)
            self.assertIn("checked against the full schema files", notes[0])


class EquityMovementTests(GenericFixture):
    def bvv(self, name, **kw):
        (_, _, f), _ = self.company(name, **kw)
        v = f["values"]
        return v.get("BVV.profitLoss.contribution", D(0)), v.get("BVV.profitLoss.withdrawalDistrib", D(0)), v

    def test_capital_paid_in_during_the_year(self):
        self.assertEqual(self.bvv("service UG")[:2], (D("1000.00"), D(0)))

    def test_a_capital_increase_with_a_premium(self):
        accounts = dict(SMALL_GMBH)
        accounts["0800"] = ("Gezeichnetes Kapital", "P.A.I", "passiva", D("-50000.00"), D("-60000.00"))
        accounts["0840"] = ("Kapitalrücklage", "P.A.II", "passiva", D("-10000.00"), D("-15000.00"))
        accounts["0860"] = ("Gewinnvortrag", "P.A.IV", "passiva", D("-40000.00"), D("-40000.00"))     # no distribution
        contribution, withdrawal, v = self.bvv("small GmbH", accounts=balanced(accounts))
        self.assertEqual((contribution, withdrawal), (D("15000.00"), D(0)))
        self.assertEqual(v["BVV.profitLoss"], v["is.netIncome"])

    def test_a_distribution(self):
        self.assertEqual(self.bvv("small GmbH")[:2], (D(0), D("15000.00")))

    def test_a_movement_that_cannot_be_classified_is_refused(self):
        # a capital increase from the company's own funds (0809 up, Gewinnvortrag down): no Einlage, no
        # distribution, but the books alone cannot tell it from an Einlage plus a distribution
        accounts = dict(TRADING_GMBH)
        accounts["0809"] = ("Kapitalerhöhung aus Gesellschaftsmitteln", "P.A.I", "passiva", D("0.00"), D("-5000.00"))
        accounts["0860"] = ("Gewinnvortrag", "P.A.IV", "passiva", D("-6000.00"), D("-1000.00"))
        message = self.company_refusal("trading GmbH", accounts=accounts)
        self.assertIn("capital increase from the company's own funds", message)
        self.assertIn("equity_movements", message)
        # the ledger that knows says so, and the year ties
        contribution, withdrawal, _ = self.bvv("trading GmbH", accounts=accounts,
                                               movements={"contributions": D(0), "distributions": D(0)})
        self.assertEqual((contribution, withdrawal), (D(0), D(0)))
        # what the ledger says must add up to the movement of the equity accounts
        message = self.company_refusal("trading GmbH", accounts=accounts,
                                       movements={"contributions": D("100"), "distributions": D(0)})
        self.assertIn("equity accounts moved by", message)

    def test_reserves_rising_within_the_year_are_refused(self):
        accounts = dict(TRADING_GMBH)
        accounts["0860"] = ("Gewinnvortrag", "P.A.IV", "passiva", D("-6000.00"), D("-8000.00"))
        message = self.company_refusal("trading GmbH", accounts=balanced(accounts))
        self.assertIn("rose by 2.000,00", message)

    def test_an_equity_account_cleared_in_the_year_still_counts(self):
        # 0820 closes at zero; without its opening the Betriebsvermögen at the start would be wrong
        _, _, v = self.bvv("service UG")
        self.assertEqual(v["BVV.profitLoss.assetsPreviousYear.assets"], D("-400.00"))


class LegalFormAndStammdatenTests(GenericFixture):
    def test_common_spellings_map_to_the_gcd_codes(self):
        for spelling, code in (("GmbH", "GMBH"), ("gmbh", "GMBH"), ("GMBH", "GMBH"),
                               ("Gesellschaft mit beschränkter Haftung", "GMBH"), ("gGmbH", "gGMBH"),
                               ("UG", "UG"), ("UG (haftungsbeschränkt)", "UG"), ("ug  (Haftungsbeschränkt)", "UG"),
                               ("Unternehmergesellschaft (haftungsbeschraenkt)", "UG"), ("AG", "AG"),
                               ("Aktiengesellschaft", "AG"), ("SE", "SE"), ("Ltd.", "LTD"), ("REIT-AG", "REIT")):
            self.assertEqual(ebilanz.legal_form(spelling), code, spelling)

    def test_every_code_is_a_corporation_in_the_gcd_module(self):
        gcd = ebilanz.ebilanz_taxonomy(2025)[3]
        for code in ebilanz.LEGAL_FORMS:
            row = gcd[f"genInfo.company.id.legalStatus.legalStatus.{code}"]
            self.assertEqual(row["kst"], "1", code)

    def test_an_unknown_or_non_corporate_form_is_refused_with_the_allowed_ones(self):
        for spelling in ("KG", "GmbH & Co. KG", "Verein"):
            message = self.company_refusal("trading GmbH", stamm=stammdaten("X", spelling))
            self.assertIn("legal_status", message)
            self.assertIn("GMBH, gGMBH, UG, AG", message)

    def test_size_class_and_guv_form(self):
        message = self.company_refusal("small GmbH", stamm=stammdaten("X", "GmbH", size_class="KK",
                                                                       income_statement="microbilg"))
        self.assertIn("only for a Kleinstkapitalgesellschaft", message)
        self.assertIn("size_class", self.company_refusal("small GmbH", stamm=stammdaten("X", "GmbH", size_class="riesig")))
        self.assertIn("kontennachweis", self.company_refusal("small GmbH", stamm=stammdaten("X", "GmbH", size_class="KK",
                                                                                              kontennachweis="vielleicht")))
        # a Kleinstkapitalgesellschaft may file the full GuV
        accounts = SMALL_GMBH
        (xml, _, f), _ = self.company("small GmbH", accounts=accounts,
                                      stamm=stammdaten("X", "GmbH", income_statement="gkv"))
        self.assertEqual(f["shell"], "gkv")
        self.assertIn("sizeClass.sizeClass.KstK", xml)
        self.assertIn("notesMicroBilG", xml)

    def test_a_line_of_the_other_guv_form_is_refused(self):
        message = self.company_refusal("trading GmbH", stamm=stammdaten("X", "GmbH", size_class="KK"))
        self.assertIn("does not know", message)
        self.assertIn("GKV1", message)


class SoleOwnerTests(GenericFixture):
    """An Einzelkaufmann and a Freiberufler on the Bilanz: legal form, equity, Gewinnermittlung, Stammdaten."""

    def test_the_spellings_of_a_sole_owners_form(self):
        for spelling, code in (("e.K.", "EU"), ("Einzelkaufmann", "EU"), ("e.Kfr.", "EUF"), ("Einzelkauffrau", "EUF"),
                               ("Einzelunternehmen", "EUN"), ("Freiberufler", "FB")):
            self.assertEqual(ebilanz.legal_form(spelling), code, spelling)

    def test_every_sole_owner_code_is_an_einzelunternehmen_in_the_gcd_module(self):
        gcd = ebilanz.ebilanz_taxonomy(2025)[3]
        for code in ebilanz.SOLE_OWNER_FORMS:
            self.assertIn(f"genInfo.company.id.legalStatus.legalStatus.{code}", gcd)
            self.assertEqual(gcd[f"genInfo.company.id.legalStatus.legalStatus.{code}"]["eu"], "1", code)

    def test_the_equity_is_the_owners_capital_account(self):
        (xml, md, f), ledger = self.company("trader e.K.")
        v = f["values"]
        p = "bs.eqLiab.equity.subscribed.privateAccountSP"
        # 5.000 capital, 500 Einlagen, 2.000 Entnahmen, 9.200 result: 12.700
        self.assertEqual((v[f"{p}.beginYear"], v[f"{p}.incomeUseDeposits"], v[f"{p}.incomeUseWithdrawals"], v[f"{p}.netIncome"]),
                         (D("5000.00"), D("500.00"), D("2000.00"), D("9200.00")))
        self.assertEqual((v[p], v["bs.eqLiab.equity"]), (D("12700.00"), D("12700.00")))
        self.assertNotIn("bs.eqLiab.equity.netIncome", v)
        # bank: 5.000 + 10.000 + 1.900 - 1.200 - 228 - 100 - 300 - 2.000 + 500 = 13.572; computer 800: Aktiva 14.372
        self.assertEqual((v["bs.ass"], v["bs.eqLiab"]), (D("14372.00"), D("14372.00")))     # 12.700 + VAT 1.672
        self.assertEqual(v["is.netIncome"], D("9200.00"))

    def test_the_betriebsvermoegensvergleich_counts_the_privat_accounts(self):
        (_, _, f), _ = self.company("trader e.K.")
        v = f["values"]
        self.assertEqual((f["contributions"], f["withdrawals"]), (D("500.00"), D("2000.00")))
        # 12.700 - 5.000 + 2.000 Entnahmen - 500 Einlagen = 9.200
        self.assertEqual((v["BVV.profitLoss.assetsCurrentYear"], v["BVV.profitLoss.assetsPreviousYear.assets"],
                          v["BVV.profitLoss"]), (D("12700.00"), D("5000.00"), D("9200.00")))

    def test_the_steuerliche_gewinnermittlung_adds_back_what_is_not_deductible(self):
        (xml, md, f), _ = self.company("trader e.K.")
        v = f["values"]
        self.assertEqual((v["fpl.netIncome"], v["fpl.additions"], v["fpl"]), (D("9200.00"), D("400.00"), D("9600.00")))
        facts, nils, _, _ = parse(xml)
        self.assertEqual(facts["fpl.additions.tradeTaxEStG4_5b"], D("300.00"))
        self.assertIn("steuerlicher Gewinn 9.600,00", md)

    def test_the_stammdaten_have_no_shareholder_and_announce_the_gewinnermittlung(self):
        (xml, _, _), _ = self.company("trader e.K.")
        self.assertIn("legalStatus.legalStatus.EU ", xml)
        # the shareholder tuple ERiC asks for whatever the form: every fact in it without a value
        shareholder = re.search(r"<de-gcd:genInfo.company.id.shareholder>(.*?)</de-gcd:genInfo.company.id.shareholder>",
                                xml, re.S).group(1)
        self.assertNotRegex(shareholder, r'contextRef="D"(?: unitRef="PURE")?>[^<]')
        self.assertNotIn("Max Muster", xml)
        self.assertNotIn("sizeClass", xml)
        self.assertRegex(xml, r'reportElements\.SGE contextRef="D"/>')
        self.assertEqual(validate.validate(self.write("ek.xbrl", xml))[0], [])

    def test_a_freelancer_is_fb_with_income_from_self_employment(self):
        (xml, _, f), _ = self.company("freelancer")
        self.assertIn("legalStatus.legalStatus.FB ", xml)
        self.assertIn("incomeClassification.selfEmployment", xml)
        self.assertEqual(validate.validate(self.write("fb.xbrl", xml))[0], [])

    def test_an_unregistered_trader_is_eun_with_income_from_trade(self):
        (xml, _, _), _ = self.company("small trader")
        self.assertIn("legalStatus.legalStatus.EUN ", xml)
        self.assertIn("incomeClassification.trade", xml)
        self.assertEqual(validate.validate(self.write("eun.xbrl", xml))[0], [])

    def test_the_accounting_standard_follows_the_legal_form(self):
        # a Kaufmann's Handelsbilanz is his Steuerbilanz (HAOE); a business that is no Kaufmann has only a
        # Steuerbilanz (AO, deutsches Steuerrecht)
        for name, standard in (("trader e.K.", "HAOE"), ("freelancer", "AO"), ("small trader", "AO")):
            with self.subTest(name):
                (xml, md, f), _ = self.company(name)
                self.assertEqual(f["stammdaten"]["accounting_standard"], standard)
                self.assertIn(f"accountingStandard.accountingStandard.{standard} ", xml)
                errors, notes = validate.validate(self.write(f"{name}.xbrl", xml))
                self.assertEqual(errors, [])
                self.assertEqual([n for n in notes if n.startswith("warning")], [])
                self.assertNotIn("Warnung", md)
        (xml, md, _), _ = self.company("freelancer")
        self.assertIn("Bilanzierungsstandard AO (deutsches Steuerrecht): die Bilanz ist eine Steuerbilanz", md)
        # an Einzelkauffrau is a Kaufmann too
        stamm = stammdaten("Erika Muster e.Kfr.", "Einzelkauffrau", **{**SOLE_OWNER, "accounting_standard": ""})
        (xml, _, _), _ = self.company("trader e.K.", stamm=stamm)
        self.assertIn("accountingStandard.accountingStandard.HAOE ", xml)

    def test_an_explicit_handelsbilanz_standard_for_no_kaufmann_is_kept_with_a_warning(self):
        stamm = stammdaten("Erika Muster", "Freiberufler", income_classification="selfEmployment",
                           **{**SOLE_OWNER, "register_number": "", "accounting_standard": "HAOE"})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            (xml, md, _), _ = self.company("freelancer", stamm=stamm)
        self.assertIn("accountingStandard.accountingStandard.HAOE ", xml)
        self.assertIn("warning: accounting_standard HAOE for legal_status FB", err.getvalue())
        self.assertIn("- Warnung: accounting_standard HAOE for legal_status FB", md)
        errors, notes = validate.validate(self.write("fb-haoe.xbrl", xml))
        self.assertEqual(errors, [])
        self.assertTrue(any(n.startswith("warning: accounting standard HAOE for legal form FB") for n in notes), notes)
        # an e.K. with HAOE, or any sole owner with an unknown standard: no warning, or the old refusal
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.company("trader e.K.")
        self.assertEqual(err.getvalue(), "")
        odd = stammdaten("Erika Muster", "Freiberufler", **{**SOLE_OWNER, "accounting_standard": "IFRS"})
        self.assertIn("accounting_standard IFRS", self.company_refusal("freelancer", stamm=odd))

    def test_a_sole_owners_final_ebilanz_has_no_feststellung(self):
        # dateofapproval is the date of a Feststellung or Billigung (§ 328 Abs. 1a HGB), which a sole owner does
        # not have; the status E alone makes the file final. The summary names what he did instead.
        words = {"trader e.K.": "endgültig, Jahresabschluss aufgestellt und unterzeichnet am 20.05.2026 (§ 245 HGB)",
                 "freelancer": "endgültig, Bilanz und GuV (Gewinnermittlung nach § 4 Abs. 1 EStG) erstellt am 20.05.2026",
                 "small trader": "endgültig, Bilanz und GuV (Gewinnermittlung nach § 4 Abs. 1 EStG) erstellt am 20.05.2026"}
        for name, said in words.items():
            with self.subTest(name):
                (xml, md, f), _ = self.company(name, adopted=ADOPTED)
                self.assertEqual(f["status"], "E")
                self.assertIn("reportStatus.reportStatus.E ", xml)
                self.assertNotIn("dateofapproval", xml)
                self.assertIn(said, md)
                self.assertNotIn("festgestellt", md)
                errors, notes = validate.validate(self.write(f"{name}-final.xbrl", xml))
                self.assertEqual(errors, [])
                self.assertEqual([n for n in notes if n.startswith("warning")], [])
        # a corporation keeps its Feststellung
        (xml, md, _), _ = self.company("service UG", adopted=ADOPTED)
        self.assertIn("dateofapproval", xml)
        self.assertIn("endgültig, Jahresabschluss festgestellt am 20.05.2026", md)

    def test_office_supplies_of_a_sole_owner_are_other_ordinary_expenses(self):
        # SKR03 4930-4944 go to otherCost.administration by default, which the taxonomy does not mark for an
        # Einzelunternehmen (legalFormEU): ERiC refuses it (rechtsformfremd). A sole owner's go to otherOrdinary.
        (xml, _, f), _ = self.company("trader e.K.", accounts=TRADER_EK_SHOP)
        self.assertEqual(f["values"]["is.netIncome.regular.operatingTC.otherCost.otherOrdinary"], D("150.00"))
        self.assertNotIn("is.netIncome.regular.operatingTC.otherCost.administration", f["values"])
        self.assertEqual(f["values"]["is.netIncome.regular.operatingTC.grossTradingProfit.materialServices"], D("1000.00"))
        self.assertEqual(validate.validate(self.write("ek-shop.xbrl", xml))[0], [])
        # a corporation keeps the default
        gmbh = balanced({**TRADING_GMBH, "4930": ("Bürobedarf", "G6", "aufwand", D("0"), D("150.00"))})
        (_, _, f), _ = self.company("trading GmbH", accounts=gmbh)
        self.assertEqual(f["values"]["is.netIncome.regular.operatingTC.otherCost.administration"], D("150.00"))

    def test_goods_bought_on_the_wrong_line_are_refused_with_the_right_one(self):
        wrong = balanced({**TRADER_EK_SHOP, "3400": ("Wareneingang 19 % Vorsteuer", "G6", "aufwand", D("0"), D("1000.00"))})
        message = self.company_refusal("trader e.K.", accounts=wrong)
        self.assertIn("account 3400 is on line G6", message)
        self.assertIn("put the account on line GKV5 or G3", message)

    def test_what_a_sole_owner_does_not_have_is_refused(self):
        with_shareholder = stammdaten("Erika Muster e.K.", "e.K.")
        self.assertIn("has no shareholder", self.company_refusal("trader e.K.", stamm=with_shareholder))
        micro = stammdaten("Erika Muster e.K.", "e.K.", income_statement="microbilg", **SOLE_OWNER)
        self.assertIn("full GuV", self.company_refusal("trader e.K.", stamm=micro))
        sized = stammdaten("Erika Muster e.K.", "e.K.", size_class="klein", **SOLE_OWNER)
        self.assertIn("no size class", self.company_refusal("trader e.K.", stamm=sized))

    def test_a_negative_capital_is_refused_as_not_built(self):
        poor = balanced({**TRADER_EK, "1801": ("Privatentnahmen allgemein", "P.A.K", "passiva", D("0.00"), D("20000.00"))})
        self.assertIn("not built yet", self.company_refusal("trader e.K.", accounts=poor))

    def test_an_addition_outside_the_gewinnermittlung_is_refused(self):
        message = self.company_refusal("trader e.K.", additions={"bs.ass": D("1.00")})
        self.assertIn("not below fpl.additions", message)

    def test_a_capital_account_moving_beside_the_privat_accounts_is_refused(self):
        moved = balanced({**TRADER_EK, "0881": ("Kapital", "P.A.K", "passiva", D("-5000.00"), D("-6000.00"))})
        self.assertIn("book the year's Einlagen and Entnahmen on the Privat accounts", self.company_refusal("trader e.K.", accounts=moved))


class MappingTests(GenericFixture):
    def mapping(self, text, overrides=None):
        path = self.write("m.csv", "account,element,note\n" + text)
        return ebilanz.read_mapping(path, self.write("o.csv", "account,element,note\n" + overrides) if overrides else None)

    def test_an_exact_line_beats_a_narrow_range_beats_a_wide_range(self):
        m = self.mapping("4000-4999,a.wide,\n4900-4999,a.narrow,\n4970,a.exact,\n")
        self.assertEqual((m["4100"], m["4910"], m["4970"]), ("a.wide", "a.narrow", "a.exact"))
        self.assertIsNone(m.get("5000"))
        self.assertIsNone(m.get("49700"))                    # a range covers accounts of its own length only

    def test_overlapping_ranges_and_doubles_are_refused(self):
        for text in ("4000-4500,a,\n4400-4999,b,\n", "4000-4999,a,\n4000-4999,b,\n", "4970,a,\n4970,b,\n",
                     "4999-4000,a,\n", "49-4999,a,\n", "abc,a,\n"):
            with self.assertRaises(SystemExit):
                self.mapping(text)

    def test_the_company_overrides_win(self):
        m = self.mapping("2650,a.default,\n2600-2699,a.range,\n", overrides="2650,a.company,\n2600-2649,a.companyrange,\n")
        self.assertEqual((m["2650"], m["2610"], m["2690"]), ("a.company", "a.companyrange", "a.range"))

    def test_mapping_overrides_from_the_stammdaten(self):
        override = self.write("overrides.csv", "account,element,note\n"
                              "2650,is.netIncome.regular.fin.netInterest.income.deposits.AO233a,refund interest\n")
        stamm = stammdaten("Muster Technik GmbH", "GmbH", size_class="KK", mapping_overrides=str(override))
        (_, _, f), _ = self.company("small GmbH", stamm=stamm)
        self.assertEqual(f["accounts_of"]["is.netIncome.regular.fin.netInterest.income.deposits.AO233a"], ["2650"])

    def test_a_deliberately_unmapped_account_is_refused_with_its_reason(self):
        accounts = dict(TRADING_GMBH)
        accounts["1800"] = ("Privatentnahmen", "P.A.I", "passiva", D("0"), D("100.00"))
        message = self.company_refusal("trading GmbH", accounts=balanced(accounts))
        self.assertIn("deliberately not mapped", message)
        self.assertIn("a corporation has none", message)

    def test_vorsteuer_follows_its_line(self):
        (xml, _, f), _ = self.company("trading GmbH")                  # B.II: a receivable
        self.assertEqual(f["accounts_of"]["bs.ass.currAss.receiv.other.vat"], ["1576"])
        (_, _, f), _ = self.company("service UG")                       # P.C2: netted against the VAT liability
        self.assertIn("1576", f["accounts_of"]["bs.eqLiab.liab.other.theroffTax.vat"])

    def test_debit_and_credit_elements(self):
        accounts = dict(SMALL_GMBH)
        accounts["8960"] = ("Bestandsveränderungen", "GKV2", "ertrag", D("0"), D("2000.00"))   # a decrease
        accounts["7050"] = ("Unfertige Erzeugnisse", "B.I", "aktiva", D("10000.00"), D("8000.00"))
        (_, _, f), _ = self.company("small GmbH", accounts=balanced(accounts))
        P = "is.netIncome.regular.operatingTC.grossTradingProfit.totalOutput.inventoryChange"
        self.assertEqual(f["values"][P + ".decreaseGoodsInProgress"], D("2000.00"))
        self.assertEqual(f["values"][P], D("-2000.00"))

    def test_every_default_line_is_a_usable_position_in_both_guv_forms(self):
        mapping = ebilanz.read_mapping()
        for shell in ebilanz.SHELLS:
            gaap = ebilanz.ebilanz_taxonomy(2025, shell)[2]
            children = {g["parent"] for g in gaap.values() if g["parent"]}
            roots = {"bs.ass", "bs.eqLiab", ebilanz.SHELLS[shell]["root"]}
            for line in mapping.lines():
                for element in Mapping_elements(line):
                    g = gaap[element]
                    where = f"{shell} {line['key']} {element}"
                    self.assertEqual(g["abstract"], "false", where)
                    self.assertTrue(g["parent"], where)                         # it rolls up ...
                    self.assertIn(([element] + ebilanz.ebilanz_ancestors(gaap, element))[-1], roots, where)
                    self.assertEqual(g["kst"], "1", where)                      # ... for a corporation
                    self.assertEqual(g["not_permitted"].strip(), "", where)    # ... in a tax balance sheet
                    if not element.startswith("bs.eqLiab.equity"):             # equity: its children are the
                        self.assertNotIn(element, children, where)              # capital-account movements
                    balance_sheet = line["key"][:1] in "0179" or "3970" <= line["key"][:4] <= "3989"
                    self.assertEqual(element.startswith("bs."), balance_sheet, where)


def Mapping_elements(line):
    if line["element"] == "-":
        return []
    return [e.strip() for alt in line["element"].split(";") for e in alt.split("|")]


class ExtractTests(unittest.TestCase):
    def test_the_extracts_name_their_source(self):
        for name in ("taxonomy-6.8.csv", "taxonomy-6.8-gkv.csv", "gcd-6.8.csv"):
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


# ---------------------------------------------------------------------------------------------------
# 0.2.1: the report parts ERiC asks for besides Bilanz, GuV and BVV; the steuerliche Gewinnermittlung (fpl)
# ---------------------------------------------------------------------------------------------------

# The 20 positions ERiC 45 named first (its answer stops at 20 messages) on a company's 2025 file of 0.2.0.
ERIC_2025_MISSING = (
    "fpl.netIncome", "fpl.deductions.InvestmentDeductionEStG7g._3_1follYear",
    "fpl.deductions.InvestmentDeductionEStG7g._3_2follYear", "fpl.deductions.InvestmentDeductionEStG7g._3_3follYear",
    "fpl.deductions.InvestmentDeductionEStG7g.currYear", "fpl.deductions.deductionsEStG4d_3",
    "fpl.deductions.deductionsEStG4e_3", "fpl.deductions.deductionsEStG4f",
    "fpl.deductions.nonTaxableProfitsIncomeTax.investmentGrant", "fpl.deductions.nonTaxableProfitsIncomeTax.other",
    "fpl.deductions.taxFreeProfitsDBA", "fpl.deductions.taxFreeProfitsEStG3_40",
    "fpl.deductions.taxFreeProfitsKStG8b.KStG8b_3sent8", "fpl.deductions.taxFreeProfitsKStG8b.TakeoverUmwStG4_7sent2",
    "fpl.deductions.taxFreeProfitsKStG8b.add5ptSub3_5", "fpl.deductions.taxFreeProfitsKStG8b.addNonDeductKStG8b_10",
    "fpl.deductions.taxFreeProfitsKStG8b.sub1_2", "fpl.deductions.taxFreeProfitsTakeoverUmwStG4_7sent2",
    "fpl.deductions.taxFreeRecapitalisationGainsEStG3a", "fpl.deductions.taxFrerProfitsOther")
# What ERiC asked for behind those 20 (the GCD fields of partnerships among them), each found by a run.
ERIC_2025_HIDDEN = ("fplgm.net", "incomeUse.gainLoss.netIncome", "incomeUse.gainLoss.accumLossPrevYear")
GCD_FOR_PARTNERSHIPS = ("genInfo.report.id.reportElement.reportElements.KKE", "genInfo.report.id.reportElement.reportElements.SGE",
                        "genInfo.report.id.reportElement.reportElements.SGEP", "genInfo.report.id.statementType.tax",
                        "genInfo.company.id.optionKStGs1a", "genInfo.company.id.shareholder.group",
                        "genInfo.company.id.shareholder.currentnumber", "genInfo.company.id.shareholder.SpecialBalanceRequired",
                        "genInfo.company.id.shareholder.extensionRequired")


def fpl_mussfelder(gaap):
    return [n for n, g in gaap.items() if n.startswith("fpl") and not n.startswith("fplgm")
            and g["requirement"] in ("M", "MK", "S") and g["abstract"] != "true" and g["dimensional"] != "1"
            and n not in ebilanz.ERIC_NOT_VALID["6.8"]]


def set_fact(xml, name, value):
    """The fact `name` (NIL or not) given the amount `value` in the duration context."""
    out, n = re.subn(rf'<de-gaap-ci:{re.escape(name)} (?:xsi:nil="true" )?contextRef="D" unitRef="EUR"(?: decimals="2")?'
                     rf'(?:/>|>[^<]*</de-gaap-ci:{re.escape(name)}>)',
                     f'<de-gaap-ci:{name} contextRef="D" unitRef="EUR" decimals="2">{value}</de-gaap-ci:{name}>', xml)
    assert n == 1, name
    return out


def drop(xml, pattern):
    out, n = re.subn(pattern, "", xml)
    assert n >= 1, pattern
    return out


class FplTests(GenericFixture):
    """The steuerliche Gewinnermittlung: every Mussfeld sent, NIL for a corporation; its tree in the extract."""

    def test_every_fpl_mussfeld_is_sent_as_nil_in_both_guv_forms(self):
        for name, shell in (("trading GmbH", "microbilg"), ("small GmbH", "gkv")):
            with self.subTest(name):
                (xml, _, f), _ = self.company(name)
                self.assertEqual(f["shell"], shell)
                facts, nils, _, _ = parse(xml)
                required = fpl_mussfelder(f["gaap"])
                self.assertGreater(len(required), 60)
                self.assertEqual([n for n in required if n not in nils], [])
                self.assertEqual([n for n in facts if n.startswith("fpl")], [])
                self.assertEqual([n for n in ebilanz.ERIC_NOT_VALID["6.8"] if n in nils or n in facts], [])

    def test_the_twenty_positions_eric_reported_are_sent(self):
        for name in ("trading GmbH", "small GmbH", "service UG"):
            (xml, _, _), _ = self.company(name)
            _, nils, _, _ = parse(xml)
            with self.subTest(name):
                self.assertEqual([n for n in ERIC_2025_MISSING + ERIC_2025_HIDDEN if n not in nils], [])
                for gcd_name in GCD_FOR_PARTNERSHIPS:
                    self.assertRegex(xml, rf'<de-gcd:{re.escape(gcd_name)}(>| xsi:nil="true")', gcd_name)
                for code in ("KKE", "SGE", "SGEP"):
                    self.assertIn(f'reportElements.{code} xsi:nil="true"', xml)

    def test_fpl_net_income_is_nil_without_and_with_non_deductible_expenses(self):
        # A UG without any tax expense, and the trading GmbH with KSt, Gewerbesteuer of the year (4320) and
        # Gewerbesteuer of an earlier year (2281): § 4 Abs. 5b EStG would add the latter two back in a
        # partnership's fpl; for a corporation fpl.netIncome and the additions stay NIL, and the result is
        # the BVV's and the GuV's.
        trading = dict(TRADING_GMBH)
        trading["2281"] = ("Gewerbesteuer Vorjahre", "G8", "aufwand", D("0"), D("184.50"))
        for name, accounts, result in (("service UG", None, D("-1300.00")),
                                       ("trading GmbH", balanced(trading), D("28815.50"))):
            with self.subTest(name):
                (xml, md, f), _ = self.company(name, accounts=accounts)
                facts, nils, _, _ = parse(xml)
                self.assertEqual(facts["ismi.netIncome"], result)
                self.assertEqual(facts["BVV.profitLoss"], result)
                for n in ("fpl", "fpl.netIncome", "fpl.additions", "fpl.additions.tradeTaxEStG4_5b",
                          "fpl.additions.otherPersonalTax", "fpl.deductions"):
                    self.assertIn(n, nils)
                self.assertIn("der steuerliche Gewinn steht in der Körperschaftsteuererklärung", md)

    def test_a_value_on_a_position_not_for_corporations_is_refused(self):
        gaap = ebilanz.ebilanz_taxonomy(2025)[2]
        foreign = next(n for n, g in gaap.items() if g["kst"] != "1" and not g["not_permitted"].strip()
                       and g["abstract"] != "true" and g["type"] == "xbrli:monetaryItemType"
                       and ebilanz.below(gaap, n, "ismi.netIncome.otherCost") and n != "ismi.netIncome.otherCost")
        overrides = self.write("overrides.csv", f"account,element,note\n4980,{foreign},test\n")
        stamm = stammdaten("Muster Handels GmbH", "GmbH", mapping_overrides=str(overrides))
        message = self.company_refusal("trading GmbH", stamm=stamm)
        self.assertIn(foreign, message)
        self.assertIn("170185125", message)
        # a fpl position is outside every line of the Jahresabschluss
        overrides = self.write("fpl.csv", "account,element,note\n4320,fpl.additions.tradeTaxEStG4_5b,test\n")
        message = self.company_refusal("trading GmbH", stamm=stammdaten("Muster Handels GmbH", "GmbH",
                                                                         mapping_overrides=str(overrides)))
        self.assertIn("is not below ismi.netIncome.tax", message)

    def test_the_fpl_tree_in_both_extracts(self):
        for shell in ("microbilg", "gkv"):
            gaap = ebilanz.ebilanz_taxonomy(2025, shell)[2]
            with self.subTest(shell):
                weight = {n: (g["parent"], g["weight"]) for n, g in gaap.items()
                          if n.startswith("fpl") and not n.startswith("fplgm")}
                self.assertEqual(weight["fpl.netIncome"], ("fpl", "1"))
                self.assertEqual(weight["fpl.additions"], ("fpl", "1"))
                self.assertEqual(weight["fpl.deductions"], ("fpl", "-1"))
                self.assertEqual(weight["fpl.additions.tradeTaxEStG4_5b"], ("fpl.additions", "1"))
                self.assertEqual(weight["fpl.deductions.taxFreeProfitsKStG8b.add5ptSub3_5"],
                                 ("fpl.deductions.taxFreeProfitsKStG8b", "-1"))
                self.assertEqual(weight["fpl.deductions.InvestmentDeductionEStG7g._3_1follYear"],
                                 ("fpl.deductions.InvestmentDeductionEStG7g", "-1"))
                self.assertEqual([n for n, (p, _) in weight.items() if p and p not in gaap], [])
                self.assertEqual({gaap[n]["part"] for n in weight}, {"SGE"})
                self.assertEqual({gaap[n]["kst"] for n in weight}, {""})          # none is for a corporation
                self.assertEqual(gaap["incomeUse.gainLoss.netIncome"]["part"], "EV")
                self.assertEqual(gaap["all"]["dimensional"], "1")

    def partnership_file(self, fpl_total=D("31600.00"), net_income=None):
        """The trading GmbH's file turned into a partnership's (OHG) with the fpl filled: as ERiC rules 170205069
        and the calculation network require, fpl.netIncome is the GuV result and fpl adds up."""
        (xml, _, f), _ = self.company("trading GmbH")
        result = f["values"]["ismi.netIncome"]
        xml = xml.replace("legalStatus.legalStatus.GMBH", "legalStatus.legalStatus.OHG")
        xml = xml.replace('reportElements.SGE xsi:nil="true"', "reportElements.SGE")
        for name, value in (("fpl.netIncome", net_income if net_income is not None else result),
                            ("fpl.additions.tradeTaxEStG4_5b", D("2600.00")), ("fpl.additions", D("2600.00")),
                            ("fpl", fpl_total)):
            xml = set_fact(xml, name, value)
        return xml, result

    def test_the_fpl_tree_foots_and_starts_from_the_result(self):
        xml, result = self.partnership_file()
        self.assertEqual(result + D("2600.00"), D("31600.00"))
        errors, _ = validate.validate(self.write("ohg.xbrl", xml))
        self.assertEqual([e for e in errors if "fpl" in e], [])
        errors, _ = validate.validate(self.write("ohg-sum.xbrl", self.partnership_file(fpl_total=D("30000.00"))[0]))
        self.assertIn("fpl = 30000.00, but its parts sum to 31600.00", errors)
        errors, _ = validate.validate(self.write("ohg-net.xbrl",
                                                 self.partnership_file(D("30000.00"), net_income=D("27400.00"))[0]))
        self.assertIn(f"fpl.netIncome 27400.00 != GuV result {result} (ERiC 170205069)", errors)

    def test_a_corporation_may_not_fill_the_fpl(self):
        xml, _ = self.partnership_file()
        xml = xml.replace("legalStatus.legalStatus.OHG", "legalStatus.legalStatus.GMBH")
        errors, _ = validate.validate(self.write("gmbh-fpl.xbrl", xml))
        for name in ("fpl", "fpl.netIncome", "fpl.additions", "genInfo.report.id.reportElement.reportElements.SGE"):
            self.assertIn(f"{name} carries a value but is not for the legal form GMBH (rechtsformfremd, ERiC 170185125)", errors)


class ValidateNegativeTests(GenericFixture):
    """validate.py on deliberately broken files: each rule it enforces, once."""

    def errors(self, xml, name="broken.xbrl"):
        return validate.validate(self.write(name, xml))[0]

    def assertCaught(self, xml, expected):
        errors = self.errors(xml)
        self.assertTrue(any(expected in e for e in errors), f"{expected!r} not in {errors}")

    def test_the_fixtures_are_clean(self):
        for name in COMPANIES:
            with self.subTest(name):
                (xml, _, _), _ = self.company(name)
                self.assertEqual(self.errors(xml), [])

    def test_each_rule_catches_its_break(self):
        (micro, _, _), _ = self.company("trading GmbH")
        (full, _, _), _ = self.company("small GmbH")
        (deficit, _, _) = self.generate(loss_year())
        nil = lambda name: rf'\s*<de-gaap-ci:{re.escape(name)} xsi:nil="true"[^>]*/>'
        value = lambda name: rf'(<de-gaap-ci:{re.escape(name)} contextRef="[DI]" unitRef="EUR" decimals="2">)[^<]*'
        cases = [
            ("a fpl Mussfeld missing (170155092)", micro, lambda x: drop(x, nil("fpl.netIncome")),
             "Mussfeld fpl.netIncome is missing (ERiC 170155092)"),
            ("an Ergebnisverwendung Mussfeld missing", micro, lambda x: drop(x, nil("incomeUse.gainLoss.netIncome")),
             "Mussfeld incomeUse.gainLoss.netIncome is missing"),
            ("a Feststellungsverfahren Mussfeld missing", full, lambda x: drop(x, nil("fplgm.net")),
             "Mussfeld fplgm.net is missing"),
            ("a Bilanz Mussfeld missing", micro, lambda x: drop(x, nil("bs.ass.prepaidExp")), "Mussfeld bs.ass.prepaidExp is missing"),
            ("a GCD Mussfeld for partnerships missing", micro,
             lambda x: drop(x, r'\s*<de-gcd:genInfo\.company\.id\.optionKStGs1a [^>]*/>'),
             "GCD Mussfeld genInfo.company.id.optionKStGs1a is missing"),
            ("a report part for partnerships missing", micro,
             lambda x: drop(x, r'\s*<de-gcd:genInfo\.report\.id\.reportElement\.reportElements\.SGEP [^>]*/>'),
             "GCD Mussfeld genInfo.report.id.reportElement.reportElements.SGEP is missing"),
            ("a position not valid for the year (170155119)", micro,
             lambda x: x.replace("</xbrli:xbrl>", '  <de-gaap-ci:fpl.additions.releaseInvestmentDeductionEStG7g_2.'
                                 'reversal4PrevYear xsi:nil="true" contextRef="D" unitRef="EUR"/>\n</xbrli:xbrl>'),
             "reversal4PrevYear is not valid for this fiscal year and may not be sent (ERiC 170155119)"),
            ("no Anlagenspiegel (170405045)", micro, lambda x: drop(x, r'\s*<de-gaap-ci:all [^>]*/>'),
             "no fact of the Anlagenspiegel (brutto) is sent (ERiC 170405045)"),
            ("the Anlagenspiegel outside its table", micro, lambda x: x.replace('contextRef="D-AS"', 'contextRef="D"'),
             "de-gaap-ci:all is a table position outside a dimensional context"),
            ("a Bilanz position in the table's context", micro,
             lambda x: x.replace('<de-gaap-ci:bs.ass.prepaidExp xsi:nil="true" contextRef="I"',
                                 '<de-gaap-ci:bs.ass.prepaidExp xsi:nil="true" contextRef="D-AS"'),
             "de-gaap-ci:bs.ass.prepaidExp is not a table position, but in a dimensional context"),
            ("SGE announced by a corporation (170185125)", micro,
             lambda x: x.replace('reportElements.SGE xsi:nil="true"', "reportElements.SGE"),
             "reportElements.SGE carries a value but is not for the legal form GMBH"),
            ("BVV not announced (170205066)", micro,
             lambda x: x.replace('reportElements.BVV contextRef="D"/>', 'reportElements.BVV xsi:nil="true" contextRef="D"/>'),
             "(ERiC 170205066)"),
            ("BVV result unequal to the MicroBilG GuV (170405110)", micro,
             lambda x: re.sub(value("BVV.profitLoss"), r"\g<1>1.00", x), "(ERiC 170405110)"),
            ("BVV result unequal to the full GuV (170405109)", full,
             lambda x: re.sub(value("BVV.profitLoss"), r"\g<1>1.00", x), "(ERiC 170405109)"),
            ("Betriebsvermögen unequal to the equity (170405114)", micro,
             lambda x: re.sub(value("BVV.profitLoss.assetsCurrentYear"), r"\g<1>1.00", x), "(ERiC 170405114)"),
            ("the uncovered deficit differs between the sides (170405164)", deficit,
             lambda x: re.sub(value("bs.eqLiab.equity.deficitNotCoveredByCapital"), r"\g<1>1.00", x), "(ERiC 170405164)"),
            ("KS announced, no Kontennachweis", micro,
             lambda x: x.replace('reportElements.GuVMicroBilG contextRef="D"/>',
                                 'reportElements.GuVMicroBilG contextRef="D"/>\n    '
                                 '<de-gcd:genInfo.report.id.reportElement.reportElements.KS contextRef="D"/>'),
             "the report part KS (Kontensalden) is announced but no Kontennachweis is sent"),
            ("Kontennachweis without KS", full,
             lambda x: x.replace('<de-gcd:genInfo.report.id.reportElement.reportElements.KS contextRef="D"/>', ""),
             "Kontennachweis entries are sent but the report part KS is not announced"),
            ("a Kontennachweis item empty (170195097)", full,
             lambda x: re.sub(r'(accountbalances\.accountDescription contextRef="D">)[^<]*', r"\g<1>", x, count=1),
             "(ERiC 170195097)"),
            ("a Kontennachweis position not de-gaap-ci (170195098)", full,
             lambda x: re.sub(r'(accountbalances\.positionName contextRef="D">)de-gaap-ci:', r"\g<1>gaap:", x, count=1),
             "(ERiC 170195098)"),
            ("a Kontennachweis that does not add up", full,
             lambda x: re.sub(r'(accountbalances\.amount contextRef="D" unitRef="EUR" decimals="2">)[^<]*',
                              r"\g<1>1.00", x, count=1), "the Kontennachweis of"),
            ("a total that does not foot", micro, lambda x: re.sub(value("bs.ass.currAss"), r"\g<1>1.00", x),
             "bs.ass.currAss = 1.00, but its parts sum to"),
            ("Aktiva unequal to Passiva", micro, lambda x: re.sub(value("bs.ass"), r"\g<1>1.00", x), "Aktiva 1.00 != Passiva"),
            ("an amount without two decimals", micro, lambda x: re.sub(r'(<de-gaap-ci:bs\.ass contextRef="I" unitRef="EUR" decimals="2">)'
                                                                     r'(-?\d+)\.\d\d', r"\g<1>\g<2>", x),
             "de-gaap-ci:bs.ass: "),
            ("a fact in the wrong context", micro, lambda x: x.replace('<de-gaap-ci:bs.ass contextRef="I"', '<de-gaap-ci:bs.ass contextRef="D"'),
             "de-gaap-ci:bs.ass (instant) has context D"),
            ("a position reported twice", micro, lambda x: x.replace("</xbrli:xbrl>",
                                                                     '  <de-gaap-ci:bs.ass.prepaidExp xsi:nil="true" contextRef="I" '
                                                                     'unitRef="EUR"/>\n</xbrli:xbrl>'),
             "de-gaap-ci:bs.ass.prepaidExp is reported twice"),
            ("an element the taxonomy does not have", micro,
             lambda x: x.replace("</xbrli:xbrl>", '  <de-gaap-ci:no.such.position xsi:nil="true" contextRef="D" '
                                 'unitRef="EUR"/>\n</xbrli:xbrl>'), "de-gaap-ci:no.such.position is not a position"),
            ("a value on a not permitted position", micro,
             lambda x: set_fact(x, "is.netIncome.regular.operatingTC.otherCost.addPreTaxRes.EStG6b_10", "1.00"),
             "is not for a corporation / not permitted in a HAOE balance sheet"),
            ("a GCD sequence out of order", micro,
             lambda x: re.sub(r'(\s*<de-gcd:genInfo\.company\.id\.shareholder\.SpecialBalanceRequired [^>]*/>)'
                              r'(\s*<de-gcd:genInfo\.company\.id\.shareholder\.extensionRequired [^>]*/>)', r"\2\1", x),
             "de-gcd:genInfo.company.id.shareholder: children out of the schema's sequence"),
            ("a Kontennachweis position that is not monetary (170195099)", full,
             lambda x: re.sub(r'(accountbalances\.positionName contextRef="D">)de-gaap-ci:[\w.]+', r"\g<1>de-gaap-ci:kke", x, count=1),
             "(ERiC 170195099)"),
            ("a Kontennachweis item outside the duration context (170195101)", full,
             lambda x: x.replace('accountbalances.accountNumber contextRef="D"', 'accountbalances.accountNumber contextRef="I"', 1),
             "(ERiC 170195101)"),
            ("a Kontennachweis position without a value (170195102)", full,
             lambda x: re.sub(r'(accountbalances\.positionName contextRef="D">)de-gaap-ci:[\w.]+',
                              r"\g<1>de-gaap-ci:bs.ass.prepaidExp", x, count=1), "(ERiC 170195102)"),
            ("Kontennachweis items out of order", full,
             lambda x: re.sub(r'(\s*<de-gaap-ci:detailedInformation\.accountbalances\.positionName [^\n]*)'
                              r'(\s*<de-gaap-ci:detailedInformation\.accountbalances\.accountNumber [^\n]*)', r"\2\1", x, count=1),
             "in this order"),
            ("a Kontennachweis amount without decimals=2", full,
             lambda x: x.replace('accountbalances.amount contextRef="D" unitRef="EUR" decimals="2"',
                                 'accountbalances.amount contextRef="D" unitRef="EUR" decimals="0"', 1),
             "is not EUR with decimals=2"),
            ("a monetary fact not in EUR", micro,
             lambda x: x.replace('<de-gaap-ci:bs.ass contextRef="I" unitRef="EUR"', '<de-gaap-ci:bs.ass contextRef="I" unitRef="PURE"'),
             "de-gaap-ci:bs.ass is not in EUR"),
            ("a GCD element the module does not have", micro,
             lambda x: x.replace("</xbrli:xbrl>", '  <de-gcd:genInfo.no.such contextRef="D"/>\n</xbrli:xbrl>'),
             "de-gcd:genInfo.no.such is not in the GCD module"),
            ("a GCD item with children", micro,
             lambda x: re.sub(r'<de-gcd:genInfo\.company\.id\.optionKStGs1a [^>]*/>',
                              '<de-gcd:genInfo.company.id.optionKStGs1a contextRef="D"><de-gcd:genInfo.company.id.name '
                              'contextRef="D">x</de-gcd:genInfo.company.id.name></de-gcd:genInfo.company.id.optionKStGs1a>', x),
             "de-gcd:genInfo.company.id.optionKStGs1a is an item but has children"),
            ("a GCD fact in the table's context", micro,
             lambda x: x.replace('<de-gcd:genInfo.doc.id.generationDate contextRef="D"', '<de-gcd:genInfo.doc.id.generationDate contextRef="D-AS"'),
             "de-gcd:genInfo.doc.id.generationDate has the wrong context D-AS"),
            ("a GCD tuple holding what it may not", micro,
             lambda x: re.sub(r'(<de-gcd:genInfo\.company\.id\.shareholder>)',
                              r'\1<de-gcd:genInfo.company.id.city contextRef="D">x</de-gcd:genInfo.company.id.city>', x),
             "de-gcd:genInfo.company.id.shareholder may not contain genInfo.company.id.city"),
            ("an element outside both modules", micro,
             lambda x: x.replace("</xbrli:xbrl>", '  <other xmlns="urn:example"/>\n</xbrli:xbrl>'), "unexpected element"),
            ("a total missing though its parts are reported", micro,
             lambda x: drop(x, r'\s*<de-gaap-ci:bs\.ass\.currAss contextRef="I"[^>]*>[^<]*</de-gaap-ci:bs\.ass\.currAss>'),
             "bs.ass.currAss is missing, though parts of it are reported"),
            ("GuV result unequal to the result in the Bilanz", micro,
             lambda x: re.sub(value("bs.eqLiab.equity.netIncome"), r"\g<1>1.00", x), "!= Bilanz result 1.00"),
            ("an accounting standard not understood", micro,
             lambda x: x.replace("accountingStandard.accountingStandard.HAOE", "accountingStandard.accountingStandard.XYZ"),
             "accounting standard XYZ not understood"),
        ]
        # nil on a non-nillable element: neither extract of 6.8 has one (every position and GCD item is nillable)
        self.assertEqual([n for n, g in self.gaap.items() if g["nillable"] != "true"], [])
        self.assertEqual([n for n, g in ebilanz.ebilanz_taxonomy(2025)[3].items()
                          if g["substitution"] != "tuple" and g["nillable"] != "true"], [])
        for title, base, break_it, expected in cases:
            with self.subTest(title):
                self.assertCaught(break_it(base), expected)


# ---------------------------------------------------------------------------------------------------
# Scenarios: one fixture per row of the scenario matrix in docs.md that the three companies do not cover
# ---------------------------------------------------------------------------------------------------

def changed(accounts, **lines):
    """The accounts with some lines replaced (account=(name, line, type, opening, closing)), rebalanced on 1200."""
    out = dict(accounts)
    out.update({a.lstrip("_"): v for a, v in lines.items()})
    return balanced(out)


SCENARIOS = {
    # name: (company, accounts or None, Stammdaten overrides, adopted_on (final file) or None)
    "profit, positive equity, MicroBilG, GmbH": ("trading GmbH", None, {}, None),
    "loss, uncovered deficit, UG, capital paid in": ("service UG", None, {}, None),
    "zero result": ("trading GmbH", changed(TRADING_GMBH, _4980=("Sonstiger Betriebsbedarf", "G6", "aufwand", D("0"), D("30300.00"))), {}, None),
    "equity exactly zero": ("service UG", changed(SERVICE_UG, _4950=("Rechts- und Beratungskosten", "G6", "aufwand", D("0"), D("3800.00"))), {}, None),
    "AG, medium size, full GuV": ("small GmbH", None, {"legal_status": "Aktiengesellschaft", "size_class": "mittel",
                                                       "kontennachweis": "nein"}, None),
    "final file (E) after adoption": ("service UG", None, {}, date(2026, 6, 30)),
    "revenue mix, prior-year taxes, fines, non-deductibles": ("trading GmbH", changed(
        TRADING_GMBH,
        _8337=("Erlöse § 13b UStG (EU)", "G1", "ertrag", D("0"), D("-5000.00")),
        _8100=("Steuerfreie Umsätze § 4 Nr. 8", "G1", "ertrag", D("0"), D("-2000.00")),
        _8338=("Erlöse Drittland", "G1", "ertrag", D("0"), D("-1500.00")),
        _2281=("Gewerbesteuer Vorjahre", "G8", "aufwand", D("0"), D("184.50")),
        _2208=("Solidaritätszuschlag", "G8", "aufwand", D("0"), D("132.00")),
        _4396=("Verspätungszuschläge", "G6", "aufwand", D("0"), D("50.00")),
        _4654=("Nicht abzugsfähige Bewirtungskosten", "G6", "aufwand", D("0"), D("120.00")),
        _4655=("Nicht abzugsfähige Betriebsausgaben", "G6", "aufwand", D("0"), D("75.00"))), {}, None),
    "Kontennachweis with the MicroBilG GuV": ("trading GmbH", None, {"kontennachweis": "ja"}, None),
    "Berlin Steuernummer": ("trading GmbH", None, {"steuernummer": "27/612/34567", "land": "Berlin", "city": "Berlin",
                                                   "zip": "10115"}, None),
    "capital repaid from the Kapitalrücklage": ("small GmbH", changed(
        SMALL_GMBH, _0840=("Kapitalrücklage", "P.A.II", "passiva", D("-10000.00"), D("-4000.00")),
        _0860=("Gewinnvortrag", "P.A.IV", "passiva", D("-40000.00"), D("-40000.00"))), {}, None),
}


class ScenarioTests(GenericFixture):
    def scenario(self, title):
        company, accounts, extra, adopted = SCENARIOS[title]
        accounts = accounts or COMPANIES[company][0]
        names = {"trading GmbH": ("Muster Handels GmbH", "GmbH"), "service UG": ("Muster Service UG (haftungsbeschränkt)", "UG"),
                 "small GmbH": ("Muster Technik GmbH", "gmbh")}
        base = {"small GmbH": {"size_class": "klein", "kontennachweis": "ja"}}.get(company, {})
        name, legal = names[company]
        extra = dict(base, **extra)
        legal = extra.pop("legal_status", legal)
        stamm = stammdaten(name, legal, **extra)
        path = self.write(f"{title}.csv", stamm)
        ledger = GenericLedger(accounts, adopted_on=adopted)
        xml, md, f = ebilanz.generate(ledger, 2025, path, preliminary=adopted is None, today=TODAY)
        return xml, md, f, ledger, stamm

    def test_every_scenario_ties_validates_and_repeats(self):
        for title in SCENARIOS:
            with self.subTest(title):
                xml, md, f, ledger, _ = self.scenario(title)
                t, v = ledger.totals(2025), f["values"]
                self.assertEqual(v.get(f["root"], D(0)), t["result"])
                self.assertEqual(v.get("BVV.profitLoss", D(0)), t["result"])
                self.assertEqual(v.get("BVV.profitLoss.assetsCurrentYear", D(0)), t["equity"])
                self.assertEqual(v["bs.ass"], v["bs.eqLiab"])
                self.assertEqual(validate.validate(self.write(f"{title}.xbrl", xml))[0], [])
                self.assertEqual(self.scenario(title)[0], xml)

    def test_what_each_scenario_shows(self):
        _, _, f, _, _ = self.scenario("zero result")
        self.assertEqual(f["values"].get("ismi.netIncome", D(0)), D(0))
        _, _, f, _, _ = self.scenario("equity exactly zero")
        self.assertEqual(f["totals"]["equity"], D(0))
        self.assertNotIn("bs.ass.deficitNotCoveredByCapital", f["values"])
        xml, _, f, _, _ = self.scenario("AG, medium size, full GuV")
        self.assertIn("legalStatus.legalStatus.AG ", xml)
        self.assertIn("sizeClass.sizeClass.MK ", xml)
        self.assertIn("reportedSizeClassIs.M ", xml)
        xml, _, f, _, _ = self.scenario("final file (E) after adoption")
        self.assertIn("reportStatus.reportStatus.E ", xml)
        self.assertIn(">2026-06-30<", xml)
        xml, _, f, _, _ = self.scenario("revenue mix, prior-year taxes, fines, non-deductibles")
        v = f["values"]
        self.assertEqual(v["is.netIncome.tax.prevPeriodPaid.gewst"], D("184.50"))
        self.assertEqual(v["is.netIncome.regular.operatingTC.grossTradingProfit.totalOutput.netSales.grossSales.UStG13b"], D("5000.00"))
        self.assertEqual(v["is.netIncome.regular.operatingTC.otherCost.limitedDeductible.entertainment.nonDeductible"], D("120.00"))
        self.assertIn("fpl.additions.tradeTaxEStG4_5b", f["nil"])           # the add-back belongs to the KSt return
        xml, _, f, _, _ = self.scenario("Kontennachweis with the MicroBilG GuV")
        self.assertIn("reportElements.KS contextRef", xml)
        self.assertGreater(len(f["kontennachweis"]), 20)
        xml, _, _, _, _ = self.scenario("Berlin Steuernummer")
        self.assertIn(">1127061234567<", xml)
        _, _, f, _, _ = self.scenario("capital repaid from the Kapitalrücklage")
        self.assertEqual((f["contributions"], f["withdrawals"]), (D(0), D("6000.00")))

    def test_every_required_stammdaten_key_is_refused_by_name(self):
        for key in ebilanz.EBILANZ_STAMMDATEN:
            with self.subTest(key):
                stamm = stammdaten("Muster Handels GmbH", "GmbH", **{key: ""})
                self.assertIn(f"no value for {key}", self.company_refusal("trading GmbH", stamm=stamm))


# eric_send.main returns 0 exactly when ERiC answers 0 (valid) or 610001003 (valid with hints only).
ERIC_ACCEPTS = (0,)


@unittest.skipUnless(os.environ.get("ERIC_HOME") and os.environ.get("EBILANZ_HERSTELLER_ID"),
                     "ERiC: set ERIC_HOME and EBILANZ_HERSTELLER_ID")
class EricCompaniesTests(GenericFixture):
    """ERiC's own plausibility check of every fixture company (validation only; nothing is sent)."""

    def eric(self, name, **kw):
        (xml, _, _), _ = self.company(name, **kw)
        path = self.write(f"{name}.xbrl", xml)
        stamm = self.write(f"{name}-eric.csv", self.eric_stammdaten(name, kw))
        with mock.patch.object(eric_send.getpass, "getpass", side_effect=AssertionError("PIN asked")):
            return eric_send.main(["validate", str(path), "--stammdaten", str(stamm),
                                   "--hersteller-id", os.environ["EBILANZ_HERSTELLER_ID"]])

    def eric_stammdaten(self, name, kw):
        return kw.get("stamm") or {**COMPANIES, **SOLE_OWNERS}[name][1]

    def test_eric_validates_every_fixture_company(self):
        for name in list(COMPANIES) + list(SOLE_OWNERS):
            with self.subTest(name):
                self.assertIn(self.eric(name), ERIC_ACCEPTS)

    def test_eric_validates_a_sole_owners_final_file(self):
        # status E without dateofapproval, and AO for the businesses that are no Kaufmann
        for name in SOLE_OWNERS:
            with self.subTest(name):
                self.assertIn(self.eric(name, adopted=ADOPTED), ERIC_ACCEPTS)
        with self.subTest("e.K. with Bürobedarf and Wareneingang"):
            self.assertIn(self.eric("trader e.K.", accounts=TRADER_EK_SHOP, adopted=ADOPTED), ERIC_ACCEPTS)

    def test_eric_validates_every_scenario(self):
        runner = ScenarioTests("test_every_scenario_ties_validates_and_repeats")
        runner.setUp()
        self.addCleanup(runner.doCleanups)
        for i, title in enumerate(SCENARIOS):
            with self.subTest(title):
                xml, _, _, _, stamm = runner.scenario(title)
                path, stamm_path = self.write(f"scenario-{i}.xbrl", xml), self.write(f"scenario-{i}.csv", stamm)
                with mock.patch.object(eric_send.getpass, "getpass", side_effect=AssertionError("PIN asked")):
                    code = eric_send.main(["validate", str(path), "--stammdaten", str(stamm_path),
                                           "--hersteller-id", os.environ["EBILANZ_HERSTELLER_ID"]])
                self.assertIn(code, ERIC_ACCEPTS)
