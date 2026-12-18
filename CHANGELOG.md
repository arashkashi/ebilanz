# Changelog

## 0.3.1 (2026-12-18)

Corrections for a sole owner's E-Bilanz, from a review of the GCD texts and the statutes. A corporation's
file is byte-identical to 0.3.0 (the fixture companies and every scenario, preliminary and final, compared
file by file).

- **Accounting standard**: an Einzelunternehmen without register entry (EUN) or a Freiberufler (FB) is no
  Kaufmann and keeps no Handelsbilanz, so `accounting_standard` defaults to AO ("deutsches Steuerrecht");
  an e.K. or e.Kfr. defaults to HAOE. For a sole owner the key is optional. An explicit value still wins;
  HAOE or HGBM for EUN/FB is kept with a warning (on stderr, in the summary and from `validate.py`), not
  refused: ERiC accepts it and the Finanzverwaltung processes AO and HAOE alike (Leitfaden 6.9, B.13).
- **No Feststellung for a sole owner**: `dateofapproval` (the date of a Feststellung or Billigung, § 328
  Abs. 1a HGB) is sent for a corporation only; status E alone makes a sole owner's file final. The
  summary says "Jahresabschluss aufgestellt und unterzeichnet am … (§ 245 HGB)" for an e.K. and "Bilanz
  und GuV (Gewinnermittlung nach § 4 Abs. 1 EStG) erstellt am …" for EUN and FB, never "festgestellt".
  `validate.py` warns on a sole owner's `dateofapproval`.
- **Bürobedarf**: SKR03 4930-4944 go for a sole owner to `otherCost.otherOrdinary` (andere ordentliche
  sonstige betriebliche Aufwendungen); the default `otherCost.administration` is not marked for an
  Einzelunternehmen, so an e.K. that booked office supplies was refused.
- **A line that does not fit**: the refusal now names the line the account's element lies under, e.g.
  SKR03 class 3 (Wareneingang) on G6: "put the account on line GKV5 or G3" (Materialaufwand).
- ERiC 45.2.6.0 validates the e.K., the Freiberufler and an Einzelunternehmen without register, final and
  preliminary, and an e.K. with Bürobedarf and Wareneingang: no errors, no hints (validation only).

## 0.3.0 (2026-12-18)

The E-Bilanz of a sole owner's business on the Bilanz: Einzelkaufmann (e.K.), Einzelkauffrau, Einzelunternehmen,
Freiberufler. A corporation's file is byte-identical to 0.2.2 (the fixture companies and the profit year
compared file by file).

- **Legal form**: `legal_status` EU, EUF, EUN, FB (GCD codes; spellings such as e.K., Einzelunternehmen,
  Freiberufler). No shareholder keys and no size class; the full GuV (the MicroBilG positions are not marked
  for an Einzelunternehmen); the ledger may keep the short lines G1 … G9.
- **Equity**: the line `P.A.K` (capital and Privat accounts) on `bs.eqLiab.equity.subscribed.privateAccountSP`,
  with `mapping-skr03-einzelunternehmen.csv` (0870-0899 Anfangskapital, 1800-1889 Entnahmen, 1890-1899
  Einlagen); the result is its `netIncome`. The Privat accounts are the Einlagen and Entnahmen of the
  Betriebsvermögensvergleich.
- **Steuerliche Gewinnermittlung** (SGE): announced; `fpl.netIncome` is the result, `fpl.additions` what
  the ledger's new optional `fiscal_additions(year)` names (Gewerbesteuer, nicht abziehbare Ausgaben).
- **GCD**: ERiC 45 asks for the shareholder tuple whatever the legal form; a sole owner's is sent with
  every fact NIL. Tried: without it ERiC reports twelve missing Mussfelder (170155092).
- **Checks**: every value against the taxonomy's legalFormEU marking (new `eu` column, extracted by
  `taxonomy.py` from the same 6.8 files; no other cell changed); `validate.py` knows a sole owner's result
  position and its legal-form column.
- **`saldenliste.py`**: `--fiscal-addition ELEMENT=AMOUNT`; the e.K.'s file from a CSV is byte-identical
  to the ledger interface's.
- ERiC 45.2.6.0 validates the fixture e.K. and Freiberufler with no errors and no hints (validation only).
- Not built: a sole owner's negative capital (refused), partnerships.

## 0.2.2 (2026-12-18)

The first public release, under the Apache License 2.0. Generator, checker and ERiC sender unchanged:
the files they write are byte-identical to 0.2.1.

- **`saldenliste.py`** (new): the E-Bilanz from a trial balance CSV (`account,name,line,opening,closing`),
  without a bookkeeping program; refuses an unbalanced list, a missing column, a bad amount or an account
  listed twice. Its file is byte-identical to the one the ledger interface gives for the same figures
  (test_saldenliste.py, 12 tests).
- **`examples/`**: a fictitious UG's Stammdaten and Saldenliste to start from; they validate.
- **README**: a Quick start, the scope, and that every user needs their own HerstellerID and ERiC.
- **LICENSE** (Apache-2.0) and **NOTICE**: the taxonomy extracts are (c) XBRL Deutschland e.V. and not
  under the Apache licence.

## 0.2.1 (2026-12-08)

The first version ERiC 45 accepts: a company's real 2025 file, the three fixture companies and ten scenarios
validate with return code 0 (no errors, no hints). 0.2.0 was never valid: ERiC stops after 20 messages,
and the 20 it named first (fpl Mussfelder, rule 170155092) hid the rest.

- **Every report part's Mussfelder** (fix): ERiC asks for the Mussfelder of every report part of the
  shell, announced or not. Sent as NIL now: the steuerliche Gewinnermittlung (`fpl.*`), the
  Feststellungsverfahren (`fplgm.*`), the Ergebnisverwendung (`incomeUse.*`), the Kapitalkontenentwicklung
  (`kke`) and the special cases (the detailed `is.*` positions the MicroBilG GuV does not carry). Not
  sent: the primary items of dimensional tables, and five positions ERiC holds not valid for 2025
  (`ERIC_NOT_VALID`, rule 170155119).
- **fpl.netIncome** is the Jahresüberschuss the steuerliche Gewinnermittlung starts from, and `fpl` the
  steuerliche Gewinn after additions such as the Gewerbesteuer (§ 4 Abs. 5b EStG). For a corporation
  every fpl position is rechtsformfremd (rule 170185125): all NIL, SGE not announced; the steuerliche
  Gewinn belongs in the KSt return. A value on any position not marked for corporations is refused.
- **GCD Mussfelder for partnerships** (fix): report parts KKE, SGE, SGEP, Bilanzart steuerlich, option
  § 1a KStG, the shareholder's group, Beteiligtennummer (unit `PURE`), Sonder-/Ergänzungsbilanz benötigt:
  sent as NIL, as in ERiC's 6.8 GmbH example.
- **Anlagenspiegel** (fix, rule 170405045): one NIL fact on its total in the table's dimensional context,
  as ERiC's 6.8 GmbH example sends it.
- A NIL fact of a non-monetary position carries no unit.
- `taxonomy.py`: the extracts append, after the unchanged rows of Bilanz, GuV and BVV, the positions of
  EV, KKE, SGE, SGEP, SGEB and the Anhang, the calculation trees of fpl/fplgm and incomeUse, and a column
  `dimensional`.
- `validate.py`: every report part's and every GCD Mussfeld (170155092), the positions not valid for the
  year (170155119), values a corporation may not send (170185125), the Anlagenspiegel (170405045), table
  positions and dimensional contexts, `fpl.netIncome` = GuV result (170205069).
- The readable document lists the NIL Mussfelder of every part and says what is left empty and why.
- Tests: the fpl, each validate rule on a broken file, a scenario per row of the matrix in docs.md
  section 9, and ERiC on every fixture company and scenario. The fixture Steuernummer is one ERiC accepts.

For a company's books the change is in what is sent, not in any figure: the values are the same, about
300 NIL facts, eleven GCD elements and the Anlagenspiegel context are added.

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
