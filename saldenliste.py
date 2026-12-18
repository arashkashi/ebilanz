#!/usr/bin/env python3
"""
saldenliste -- the E-Bilanz from a trial balance (Saldenliste) in a CSV file, without a bookkeeping program.

    python3 -I saldenliste.py <saldenliste.csv> <stammdaten.csv> <year> [--adopted YYYY-MM-DD]
                              [--contributions 0.00] [--distributions 0.00] [--out <folder>]

The CSV has one line per account (comma-separated, UTF-8, a header line):

    account,name,line,opening,closing
    1200,Bank,B.IV,1000.00,6199.00
    0800,Gezeichnetes Kapital,P.A.I,-1000.00,-1000.00
    8400,Erlöse 19 %,G1,0,-5000.00

- `opening` and `closing` are the balances at the start and the end of the year, debit-positive: assets and
  expenses positive, liabilities, equity and income negative. Both columns must each sum to zero. The
  openings of the equity accounts already carry last year's result (as DATEV's EB-Werte do).
- `line` is the account's line in the Jahresabschluss, one of the codes README.md lists (A.II, B.IV, P.A.I,
  P.C, G1 … G9 for the GuV nach MicroBilG, GKV1 … GKV16 for the full GuV). A sole owner's business
  (legal_status e.K., Einzelunternehmen, Freiberufler) puts its capital and Privat accounts on P.A.K and may
  keep G1 … G9; `--fiscal-addition` names what its steuerliche Gewinnermittlung adds back, e.g.
  `--fiscal-addition fpl.additions.tradeTaxEStG4_5b=300.00` for the Gewerbesteuer (§ 4 Abs. 5b EStG).

Without `--adopted` the file is marked vorläufig (preliminary); with the date the shareholders adopted the
accounts it is endgültig. `--contributions` and `--distributions` give the year's Einlagen and
Ausschüttungen when the equity accounts alone cannot tell them apart (README.md, "Einlagen und
Ausschüttungen"). Writes E-Bilanz-<year>.xbrl and E-Bilanz-<year>.md; check them with validate.py and ERiC
(eric_send.py validate) before sending anything.
"""
import argparse
import csv
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # found also under python3 -I
import ebilanz  # noqa: E402

# The GuV lines that are income; every other G/GKV line is an expense (README.md, line codes).
INCOME_LINES = {"G1", "G2", "GKV1", "GKV2", "GKV3", "GKV4", "GKV9", "GKV10", "GKV11"}
COLUMNS = ("account", "name", "line", "opening", "closing")


@dataclass
class Row:
    opening: Decimal
    closing: Decimal


@dataclass
class Account:
    name: str
    line: str
    opening: Decimal
    closing: Decimal


def read_saldenliste(path):
    """The accounts of the CSV, in its order; refuses a missing column, a bad amount or an unbalanced list."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(f"{path}: missing column(s) {', '.join(missing)}; expected {','.join(COLUMNS)}")
        accounts = {}
        for number, row in enumerate(reader, start=2):
            account = row["account"].strip()
            if not account:
                continue
            if account in accounts:
                raise SystemExit(f"{path}, line {number}: account {account} appears twice")
            accounts[account] = Account(row["name"].strip(), row["line"].strip(),
                                        amount(row["opening"], path, number), amount(row["closing"], path, number))
    for column in ("opening", "closing"):
        total = sum((getattr(a, column) for a in accounts.values()), Decimal(0))
        if total != 0:
            raise SystemExit(f"{path}: the {column} balances sum to {total}, not 0; a trial balance must balance")
    return accounts


def amount(text, path, number):
    try:
        return Decimal((text or "0").strip().replace(" ", ""))
    except InvalidOperation:
        raise SystemExit(f"{path}, line {number}: {text!r} is not an amount (use 1234.56, debit-positive)")


class SaldenlisteLedger:
    """The ledger interface of README.md over a trial balance: one year, the lines given per account."""

    def __init__(self, accounts, adopted_on=None, contributions=None, distributions=None, fiscal_additions=None):
        self.accounts, self._adopted = accounts, adopted_on
        if contributions is not None or distributions is not None:
            movements = {"contributions": contributions or Decimal(0), "distributions": distributions or Decimal(0)}
            self.equity_movements = lambda year: movements
        if fiscal_additions:
            self.fiscal_additions = lambda year: dict(fiscal_additions)

    def trial_balance(self, year):
        return {number: Row(a.opening, a.closing) for number, a in self.accounts.items()}

    def position(self, account):
        return self.accounts[account].line

    def account_name(self, account):
        return self.accounts[account].name

    def refuse_unless_clean(self, year, what):
        """A trial balance carries no checks of its own beyond balancing, which reading it enforced."""

    def adopted_on(self, year):
        if self._adopted is None:
            raise SystemExit(f"no adoption date for {year}: pass --adopted YYYY-MM-DD for the final file")
        return self._adopted

    def totals(self, year, tb=None):
        """The Jahresabschluss figures from the lines alone: each line positive on its own side."""
        tb = tb or self.trial_balance(year)
        by, result = defaultdict(Decimal), Decimal(0)
        for number, row in tb.items():
            line = self.accounts[number].line
            if row.closing == 0:
                continue
            if line.startswith("P."):
                by[line] += -row.closing
            elif line.startswith("G"):
                by[line] += -row.closing if line in INCOME_LINES else row.closing
                result -= row.closing
            else:
                by[line] += row.closing
        equity = sum((v for k, v in by.items() if k.startswith("P.A")), Decimal(0)) + result
        deficit = -equity if equity < 0 else Decimal(0)
        aktiva = sum((v for k, v in by.items() if not k.startswith(("P.", "G"))), Decimal(0)) + deficit
        passiva = max(equity, Decimal(0)) + sum(
            (v for k, v in by.items() if k.startswith("P.") and not k.startswith("P.A")), Decimal(0))
        return {"by_position": dict(by), "result": result, "equity": equity, "deficit": deficit,
                "aktiva": aktiva, "passiva": passiva}


def main(argv=None):
    p = argparse.ArgumentParser(description="The E-Bilanz from a trial balance CSV.")
    p.add_argument("saldenliste")
    p.add_argument("stammdaten")
    p.add_argument("year", type=int)
    p.add_argument("--adopted", type=date.fromisoformat, help="date the accounts were adopted (final file)")
    p.add_argument("--contributions", type=Decimal, help="the year's Einlagen, if the accounts cannot tell")
    p.add_argument("--distributions", type=Decimal, help="the year's Ausschüttungen/Entnahmen")
    p.add_argument("--fiscal-addition", action="append", default=[], metavar="ELEMENT=AMOUNT",
                   help="a sole owner's addition in the steuerliche Gewinnermittlung (fpl.additions...); repeatable")
    p.add_argument("--out", default=".", help="folder for the .xbrl and .md (default: here)")
    a = p.parse_args(argv)
    additions = {}
    for given in a.fiscal_addition:
        element, _, amount = given.partition("=")
        try:
            additions[element.strip()] = Decimal(amount)
        except InvalidOperation:
            raise SystemExit(f"--fiscal-addition {given!r}: give ELEMENT=AMOUNT, e.g. fpl.additions.tradeTaxEStG4_5b=300.00")
    ledger = SaldenlisteLedger(read_saldenliste(a.saldenliste), a.adopted, a.contributions, a.distributions, additions)
    xbrl, md, _ = ebilanz.generate(ledger, a.year, a.stammdaten, preliminary=a.adopted is None)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"E-Bilanz-{a.year}.xbrl").write_text(xbrl, encoding="utf-8")
    (out / f"E-Bilanz-{a.year}.md").write_text(md, encoding="utf-8")
    status = "final (endgültig)" if a.adopted else "preliminary (vorläufig)"
    print(f"wrote {out / f'E-Bilanz-{a.year}.xbrl'} and .md, {status}; next: python3 -I validate.py on it")


if __name__ == "__main__":
    sys.exit(main())
