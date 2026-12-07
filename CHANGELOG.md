# Changelog

## 0.2.0 (2026-12-07)

Generic for other Kapitalgesellschaften: other charts of accounts, revenue and cost structures,
legal forms and sizes. For a company whose Stammdaten and ledger 0.1.0 accepted, the output is the
same except for the mapping changes listed below.

- **Einlagen and Ausschüttungen** (fix): a year in which capital is paid in, the capital or the
  Kapitalrücklage is increased or repaid, or profit is distributed, now ties. The Betriebs-
  vermögensvergleich's `contribution` and `withdrawalDistrib` are computed from the equity accounts'
  movements by their taxonomy position; a movement that cannot be classified (reserves rising, a
  capital increase from own funds) is still refused, unless the ledger answers the new optional
  `equity_movements(year)`. The start is the openings of every equity account (also one cleared in
  the year).
- **Legal form** (fix): common spellings, case-insensitive (GmbH, UG (haftungsbeschränkt),
  Aktiengesellschaft, ...), map to the GCD codes of Kapitalgesellschaften (GMBH, gGMBH, UG, AG, gAG,
  SE, REIT, LTD, KOG, RHRB); anything else is refused with that list.
- **Full GuV**: Stammdaten `size_class` (KstK, KK, MK, GK) and `income_statement` (microbilg or gkv).
  The full GuV nach dem Gesamtkostenverfahren uses the full fiscal shell and its new extract
  `taxonomy-6.8-gkv.csv` (`taxonomy.py --full`), GuV line codes GKV1-GKV16, and the size class in
  the GCD. New Bilanz line codes A, A.III, B, B.I, B.III, C, P.A, P.A.II, P.A.III, P.C, P.D.
- **Kontennachweis**: Stammdaten `kontennachweis,yes` sends every account's balance on its position
  (`detailedInformation.accountBalances`, report part KS). Mandatory from taxonomy 6.10 by ERiC rule
  170405002; docs.md 3b says what 6.10 will need beyond this.
- **Mapping**: `mapping-skr03.csv` covers the common SKR03 chart (about 4,100 accounts; ranges such as
  `4100-4199`, `debit|credit` elements, alternatives chosen by the account's line, `-` for accounts
  deliberately not mapped), checked against DATEV's SKR03 (docs.md 3a). A company's own lines go in a
  `mapping_overrides` file named in its Stammdaten; they win.
  Changes to the 42 accounts of 0.1.0 (totals unchanged):
  - 2281 Gewerbesteuer Vorjahre: `is.netIncome.tax.gewst` -> `is.netIncome.tax.prevPeriodPaid.gewst`;
  - 2650 stays on `is.netIncome.regular.fin.netInterest.income.other`; § 233a AO interest is
    mapped on its own SKR03 accounts 2653/2657/2658 (`...income.deposits.AO233a`). A company that
    books it on 2650 adds `2650,is.netIncome.regular.fin.netInterest.income.deposits.AO233a` to its
    overrides.
  - 1571/1572/1575/1576 may also sit on the receivable side if the Jahresabschluss shows them there.
- **Steuernummer**: the 13-digit ELSTER form is accepted for every Land.
- `validate.py`: picks the extract by the instance's shell; rule 170405109; Kontennachweis checks.
- `taxonomy.py`: `--full`; the extract headers now name taxonomy.py (data rows unchanged).
- Tests: three fictitious companies (trading GmbH, service UG, small GmbH with the full GuV), equity
  movements, legal forms, mapping precedence and a check of every mapping line in both GuV forms.

## 0.1.0 (2026-12-07)

First release as its own repository. The code was written inside a company's bookkeeping program
and moved out unchanged in what it produces: for the same books it writes the same XBRL and
Markdown, byte for byte.

- `ebilanz.py`: the generator, now behind a small ledger interface (README.md) instead of the
  bookkeeping program's internals; returns text, the caller writes the files; takes the Stammdaten
  and mapping files as paths; `today` sets the generation date for reproducible output.
- `mapping-skr03.csv`: the SKR03 mapping, with company-neutral notes.
- `eric_send.py`: `--stammdaten` is required for envelope, validate and send (no silent empty
  DatenLieferant); no built-in ERiC path (only `--eric` or `ERIC_HOME`); send checks
  `--certificate`/`--i-mean-it` before loading ERiC; ProduktName `ebilanz`, version from `VERSION`.
- `validate.py`, `taxonomy.py`: read and write the extracts beside themselves. The extracts are
  unchanged; their header still names the script by its earlier path (tools/ebilanz_taxonomy.py).
- `test_ebilanz.py`: tests on a fictitious company (BVV, not-permitted positions, Mussfelder,
  calculation tree, contexts, GCD, envelope, ERiC without the library, PIN handling, determinism,
  round trip); an ERiC validation test runs when ERIC_HOME and EBILANZ_HERSTELLER_ID are set.
