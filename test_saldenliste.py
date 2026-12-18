"""
Tests of saldenliste.py: the E-Bilanz from a trial balance CSV gives exactly what the ledger interface gives.

    python3 -m unittest test_saldenliste
"""
import contextlib
import io
import unittest
from datetime import date
from decimal import Decimal

import ebilanz
import saldenliste
import validate
from test_ebilanz import (COMPANIES, PROFIT_YEAR, SMALL_GMBH, SOLE_OWNERS, TODAY, TRADER_EK, TRADER_EK_ADDITIONS,
                          Fixture, GenericLedger, Ledger, loss_year)


def csv_of(accounts):
    lines = ["account,name,line,opening,closing"]
    lines += [f'{a},"{name}",{line},{o},{c}' for a, (name, line, _, o, c) in accounts.items()]
    return "\n".join(lines) + "\n"


class SaldenlisteTests(Fixture):
    def from_csv(self, accounts, stamm=None, adopted_on=None, **movements):
        path = self.write("saldenliste.csv", csv_of(accounts))
        ledger = saldenliste.SaldenlisteLedger(saldenliste.read_saldenliste(path), adopted_on, **movements)
        return ebilanz.generate(ledger, 2025, stamm or self.stammdaten, preliminary=adopted_on is None,
                                today=TODAY)

    def refusal(self, text):
        path = self.write("bad.csv", text)
        with self.assertRaises(SystemExit) as refused:
            saldenliste.read_saldenliste(path)
        return str(refused.exception)

    # the same file as the ledger interface, byte for byte

    def test_a_microbilg_ug_gives_the_same_file_as_the_ledger_interface(self):
        for year in (PROFIT_YEAR, loss_year()):
            expected = ebilanz.generate(Ledger(year), 2025, self.stammdaten, preliminary=True, today=TODAY)[0]
            self.assertEqual(self.from_csv(year)[0], expected)

    def test_a_full_guv_gmbh_gives_the_same_file_as_the_ledger_interface(self):
        stamm = self.write("small.csv", COMPANIES["small GmbH"][1])
        expected = ebilanz.generate(GenericLedger(SMALL_GMBH), 2025, stamm, preliminary=True, today=TODAY)[0]
        self.assertEqual(self.from_csv(SMALL_GMBH, stamm)[0], expected)

    def test_an_einzelkaufmann_gives_the_same_file_as_the_ledger_interface(self):
        stamm = self.write("ek.csv", SOLE_OWNERS["trader e.K."][1])
        ledger = GenericLedger(TRADER_EK)
        ledger.fiscal_additions = lambda year: TRADER_EK_ADDITIONS
        expected = ebilanz.generate(ledger, 2025, stamm, preliminary=True, today=TODAY)[0]
        path = self.write("saldenliste.csv", csv_of(TRADER_EK))
        csv_ledger = saldenliste.SaldenlisteLedger(saldenliste.read_saldenliste(path), fiscal_additions=TRADER_EK_ADDITIONS)
        self.assertEqual(ebilanz.generate(csv_ledger, 2025, stamm, preliminary=True, today=TODAY)[0], expected)

    def test_the_command_takes_a_sole_owners_additions(self):
        stamm = self.write("ek.csv", SOLE_OWNERS["trader e.K."][1])
        path = self.write("saldenliste.csv", csv_of(TRADER_EK))
        with contextlib.redirect_stdout(io.StringIO()):
            saldenliste.main([str(path), str(stamm), "2025", "--out", str(self.tmp / "out"),
                              "--fiscal-addition", "fpl.additions.tradeTaxEStG4_5b=300.00",
                              "--fiscal-addition", "fpl.additions.nonDeductableExpEStG4_5EStG4_7=100.00"])
        xml = (self.tmp / "out" / "E-Bilanz-2025.xbrl").read_text(encoding="utf-8")
        self.assertIn('<de-gaap-ci:fpl contextRef="D" unitRef="EUR" decimals="2">9600.00<', xml)
        with self.assertRaises(SystemExit):
            saldenliste.main([str(path), str(stamm), "2025", "--fiscal-addition", "fpl.additions.tradeTaxEStG4_5b"])

    def test_the_final_file_carries_the_adoption_date(self):
        adopted = date(2026, 6, 30)
        expected = ebilanz.generate(Ledger(PROFIT_YEAR, adopted_on=adopted), 2025, self.stammdaten,
                                    preliminary=False, today=TODAY)[0]
        self.assertEqual(self.from_csv(PROFIT_YEAR, adopted_on=adopted)[0], expected)

    def test_equity_movements_given_on_the_command_line_reach_the_file(self):
        stamm = self.write("small.csv", COMPANIES["small GmbH"][1])
        moves = {"contributions": Decimal(0), "distributions": Decimal("15000.00")}
        expected = ebilanz.generate(GenericLedger(SMALL_GMBH, movements=moves), 2025, stamm, preliminary=True,
                                    today=TODAY)[0]
        self.assertEqual(self.from_csv(SMALL_GMBH, stamm, distributions=Decimal("15000.00"))[0], expected)

    def test_the_file_passes_the_independent_checker(self):
        errors, _ = validate.validate(self.write("E-Bilanz-2025.xbrl", self.from_csv(PROFIT_YEAR)[0]))
        self.assertEqual(errors, [])

    # refusals in plain words

    def test_an_unbalanced_list_is_refused(self):
        self.assertIn("closing balances sum to 1.00", self.refusal(
            "account,name,line,opening,closing\n1200,Bank,B.IV,0,1.00\n"))

    def test_a_missing_column_is_refused(self):
        self.assertIn("missing column(s) line", self.refusal("account,name,opening,closing\n1200,Bank,0,0\n"))

    def test_a_bad_amount_is_refused_with_its_line(self):
        self.assertIn("line 2", self.refusal("account,name,line,opening,closing\n1200,Bank,B.IV,0,zwölf\n"))

    def test_an_account_twice_is_refused(self):
        self.assertIn("appears twice", self.refusal(
            "account,name,line,opening,closing\n1200,Bank,B.IV,0,0\n1200,Bank,B.IV,0,0\n"))

    def test_the_final_file_without_an_adoption_date_is_refused(self):
        ledger = saldenliste.SaldenlisteLedger({})
        with self.assertRaises(SystemExit) as refused:
            ledger.adopted_on(2025)
        self.assertIn("--adopted", str(refused.exception))

    # the command

    def test_the_command_writes_the_xbrl_and_the_summary(self):
        path = self.write("saldenliste.csv", csv_of(PROFIT_YEAR))
        with contextlib.redirect_stdout(io.StringIO()):
            saldenliste.main([str(path), str(self.stammdaten), "2025", "--out", str(self.tmp / "out")])
        self.assertTrue((self.tmp / "out" / "E-Bilanz-2025.xbrl").read_text(encoding="utf-8").startswith("<?xml"))
        self.assertIn("Bilanz", (self.tmp / "out" / "E-Bilanz-2025.md").read_text(encoding="utf-8"))

    def test_the_shipped_example_validates(self):
        here = saldenliste.Path(saldenliste.__file__).parent / "examples"
        ledger = saldenliste.SaldenlisteLedger(saldenliste.read_saldenliste(here / "muster-saldenliste.csv"))
        xbrl = ebilanz.generate(ledger, 2025, here / "muster-stammdaten.csv", preliminary=True, today=TODAY)[0]
        errors, _ = validate.validate(self.write("example.xbrl", xbrl))
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
