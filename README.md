# ebilanz

The E-Bilanz (§ 5b EStG) of a German Kapitalgesellschaft (GmbH, UG, AG, SE, ...) or of a sole owner's
business on the Bilanz (Einzelkaufmann, Einzelunternehmen, Freiberufler) as an XBRL instance of the HGB
taxonomy, made from the books of a bookkeeping program, checked without ERiC, and handed to
ERiC (ELSTER's library) for validation and transmission. The GuV is either the short form of a
Kleinstkapitalgesellschaft (§ 275 Abs. 5 HGB, MicroBilG) or the full GuV nach dem
Gesamtkostenverfahren (§ 275 Abs. 2 HGB) of a small, medium or large company; the account-level
Kontennachweis can be sent with it.

It keeps no books and holds no company's data. The program that calls it supplies the ledger (an
object with six methods, below) and a Stammdaten CSV, and writes the files it returns.

| File | What |
|---|---|
| `ebilanz.py` | the generator: figures, XBRL instance, readable Markdown summary |
| `saldenliste.py` | the command: the E-Bilanz from a trial balance CSV (Quick start) |
| `examples/` | a fictitious UG's Stammdaten and Saldenliste to start from |
| `validate.py` | checks an instance as far as is possible without ERiC (independent of the generator) |
| `eric_send.py` | the ELSTER envelope and ERiC via ctypes: `info`, `envelope`, `validate`, `send` |
| `taxonomy.py` | regenerates the two taxonomy extracts from the official download |
| `taxonomy-6.8.csv`, `taxonomy-6.8-gkv.csv`, `gcd-6.8.csv` | extracts of the HGB taxonomy 6.8: the fiscal MicroBilG shell and the full fiscal shell (Bilanz, GuV, BVV and the other report parts whose Mussfelder ERiC asks for), and the GCD module |
| `mapping-skr03.csv` | the default chart mapping: SKR03 accounts and ranges → taxonomy position |
| `test_ebilanz.py` | tests on fictitious companies |
| `docs.md` | the rules, the sources, what the file contains, ERiC, open questions |

Python 3.9+, standard library only. Tests: `python3 -m unittest test_ebilanz`.

## Quick start

Free software for the German **E-Bilanz** (§ 5b EStG) of a **UG or GmbH**: it turns a trial balance
(Saldenliste) into the XBRL file the Finanzamt expects, checks it, and hands it to ELSTER's ERiC library for
validation and transmission. Python 3.9+, standard library only, nothing to install.

1. **Download** the latest release (ZIP) or `git clone` this repository, and unpack it anywhere.
2. **Fill in two CSV files**, starting from the examples in `examples/`:
   - `muster-stammdaten.csv`: the company's master data (name, legal form, address, Steuernummer, …);
   - `muster-saldenliste.csv`: one line per account with its line in the Jahresabschluss and its opening
     and closing balance (columns `account,name,line,opening,closing`; see `saldenliste.py` for the rules).
3. **Generate** the file:

       python3 -I saldenliste.py examples/muster-saldenliste.csv examples/muster-stammdaten.csv 2025
       python3 -I saldenliste.py saldenliste.csv stammdaten.csv 2025 --adopted 2026-06-30   # final file

4. **Check** it without ERiC: `python3 -I validate.py E-Bilanz-2025.xbrl`
5. **Validate and send with ERiC.** ERiC is ELSTER's library and is not included: download it from the
   ELSTER developer portal and register as a software developer there to receive **your own
   HerstellerID** (never use someone else's: the HerstellerID names who made the transmitted data). Then
   `eric_send.py validate`, a test transmission, and only then the real one (section "Checking and
   sending" below; you need your ELSTER certificate and type its PIN when asked).

Scope: Kapitalgesellschaften (GmbH, UG, AG, SE …) and sole owners on the Bilanz (section "A sole owner's
business"), SKR03 mapping included (others via a mapping file), HGB taxonomy 6.8, the mandatory version for
financial years up to 2025. Not for partnerships or the EÜR (an EÜR goes to the Finanzamt as the Anlage
EÜR, not as an E-Bilanz). A bookkeeping program can call the generator directly instead of
`saldenliste.py` (section "The interface").

**No warranty.** This is not certified software and gives no tax advice. You are responsible for what you
file; check every figure against your adopted accounts before sending. See LICENSE (Apache-2.0) and NOTICE.

## The interface

```python
import ebilanz
xbrl, markdown, figures = ebilanz.generate(ledger, 2025, "stammdaten.csv", preliminary=False,
                                           today=None, mapping_path=ebilanz.MAPPING_SKR03)
```

`generate` returns text; the caller writes `E-Bilanz-<year>.xbrl` and the `.md` wherever it keeps
its produced files. Every refusal is a `SystemExit` with the reason. `ledger` is any object with:

| Method | Returns |
|---|---|
| `trial_balance(year)` | dict account → row with `.opening` and `.closing` (Decimal, debit-positive: assets and expenses positive, liabilities, equity and income negative). Its order is the order accounts are listed in the summary. |
| `totals(year, tb)` | the Jahresabschluss figures: dict with `aktiva`, `passiva`, `result`, `equity`, `deficit` (the uncovered deficit, ≥ 0) and `by_position` (line code → amount, each positive on its own side; GuV lines as positive amounts) |
| `position(account)` | the account's line in the Jahresabschluss, one of the codes below |
| `account_name(account)` | its name, for messages |
| `refuse_unless_clean(year, what)` | raises `SystemExit` unless the year's books pass every check (used for `preliminary=True`) |
| `adopted_on(year)` | the date the accounts were made final: a corporation's Feststellung by its shareholders, an Einzelkaufmann's signature (§ 245 HGB), the day a Freiberufler's or unregistered trader's Bilanz was made; raises `SystemExit` if there is none (used for the final file) |
| `fiscal_additions(year)` | *optional, a sole owner's*: `{element: Decimal}`, what the steuerliche Gewinnermittlung adds back to the result, each element below `fpl.additions` (e.g. `fpl.additions.tradeTaxEStG4_5b`, the Gewerbesteuer, § 4 Abs. 5b EStG; `fpl.additions.nonDeductableExpEStG4_5EStG4_7`) |
| `equity_movements(year)` | *optional*: `{"contributions": Decimal, "distributions": Decimal}`, the year's Einlagen and Entnahmen/Ausschüttungen, for a year whose equity movements the accounts alone cannot classify (below) |

The trial balance's openings of the equity accounts must already carry last year's result (as DATEV's
EB-Werte do): the Betriebsvermögen at the start is their sum.

Line codes (`BILANZ_ANCHOR` and `GUV_ANCHOR` in `ebilanz.py`), each with its anchor in the taxonomy:

- Bilanz (§ 266 HGB), for both GuV forms; the coarse letters or the finer numerals may be used, and a
  line is compared with the sum of every line at or below it: `A` Anlagevermögen (`A.I` immaterielle
  Vermögensgegenstände, `A.II` Sachanlagen, `A.III` Finanzanlagen), `B` Umlaufvermögen (`B.I` Vorräte,
  `B.II` Forderungen und sonstige Vermögensgegenstände, `B.III` Wertpapiere, `B.IV` Kasse/Bank), `C`
  aktive Rechnungsabgrenzung; `P.A` Eigenkapital (`P.A.I` gezeichnetes Kapital, `P.A.II`
  Kapitalrücklage, `P.A.III` Gewinnrücklagen, `P.A.IV` Gewinn-/Verlustvortrag), `P.B` Rückstellungen,
  `P.C` Verbindlichkeiten (or the short form's split: `P.C1` gegenüber Gesellschaftern, `P.C2`
  sonstige), `P.D` passive Rechnungsabgrenzung.
- GuV nach MicroBilG (§ 275 Abs. 5 HGB): `G1` Umsatzerlöse, `G2` sonstige Erträge, `G3`
  Materialaufwand (SKR03 class 3, Wareneingang and Fremdleistungen; `GKV5` in the full GuV), `G4` Personalaufwand, `G5` Abschreibungen, `G6`/`G7` sonstige Aufwendungen (incl.
  Zinsen), `G8`/`G9` Steuern.
- GuV nach dem Gesamtkostenverfahren (§ 275 Abs. 2 HGB), numbered as the law numbers it: `GKV1`
  Umsatzerlöse, `GKV2` Bestandsveränderungen, `GKV3` andere aktivierte Eigenleistungen, `GKV4`
  sonstige betriebliche Erträge, `GKV5` Materialaufwand, `GKV6` Personalaufwand, `GKV7`
  Abschreibungen, `GKV8` sonstige betriebliche Aufwendungen, `GKV9` Erträge aus Beteiligungen,
  `GKV10` Erträge aus anderen Wertpapieren und Ausleihungen, `GKV11` sonstige Zinsen und ähnliche
  Erträge, `GKV12` Abschreibungen auf Finanzanlagen, `GKV13` Zinsen und ähnliche Aufwendungen,
  `GKV14` Steuern vom Einkommen und vom Ertrag, `GKV16` sonstige Steuern.

Each account's taxonomy position must lie below its line's anchor, so a mapping cannot move a figure
from one line to another; every total is rolled up through the taxonomy's calculation tree and
compared with `totals` line by line. A line the chosen GuV form does not know is refused.

`preliminary=True` writes status *vorläufig* (V) for a year not yet adopted; otherwise the file is
*endgültig* (E), with a corporation's adoption date (`dateofapproval`, the Feststellung of § 328 Abs. 1a
HGB; a sole owner sends none). `today` is the generation date written into the file; pass it
to regenerate a file byte for byte.

## Setting up another company

Everything company-specific is in the Stammdaten CSV (`key,value,note`); the program keeps no company
data. Required: `company_name, legal_status, street, house_no, zip, city, country, steuernummer, land,
income_classification` (trade, selfEmployment, forestryAndAgriculture or other), `accounting_standard`
(HAOE, AO or HGBM; for a sole owner optional, see below), `shareholder_name, shareholder_legal_status` (NPP, NPB, PG or KOER),
`shareholder_share` (e.g. 1/1). Optional (empty optional values are sent as NIL):

| Key | Values | Default |
|---|---|---|
| `register_number`, `ust_idnr`, `business`, `shareholder_taxnumber`, `shareholder_taxid`, `contact_phone`, `contact_email` | text | NIL / empty |
| `size_class` | `KstK` (Kleinst-, § 267a HGB), `KK` (klein), `MK` (mittelgroß), `GK` (groß); also Kleinst, klein, mittel, groß, micro, small, medium, large | `KstK` |
| `income_statement` | `microbilg` (GuV nach MicroBilG, Kleinstkapitalgesellschaft only) or `gkv` (full GuV nach dem Gesamtkostenverfahren) | `microbilg` for KstK, else `gkv` |
| `kontennachweis` | yes/ja or no/nein: send every account's balance on its position (report part Kontensalden) | no |
| `mapping_overrides` | a CSV path (relative to the Stammdaten file) whose lines beat the default mapping | none |

`legal_status` accepts the GCD code or a common spelling, case-insensitively: GmbH → GMBH, gGmbH →
gGMBH, UG / UG (haftungsbeschränkt) / Unternehmergesellschaft → UG, AG / Aktiengesellschaft → AG,
gAG, SE, REIT-AG → REIT, Ltd → LTD, Komplementär-GmbH → KOG, RHRB (foreign law, HRB); for a sole owner
e.K. / Einzelkaufmann → EU, e.Kfr. / Einzelkauffrau → EUF, Einzelunternehmen → EUN, Freiberufler → FB.
Anything else (a partnership, a KGaA) is refused with the list.

### A sole owner's business

For `legal_status` EU, EUF, EUN or FB the shareholder keys and `size_class` stay empty (refused if given:
§§ 267, 267a HGB classify Kapitalgesellschaften) and the GuV is the full one (`income_statement` gkv;
the MicroBilG positions are not marked for an Einzelunternehmen in the taxonomy). The ledger's lines may be
the short G1 … G9; each goes to the line of the full GuV it is part of. The capital and Privat accounts sit
on the line `P.A.K` and are mapped by `mapping-skr03-einzelunternehmen.csv` (laid over the default
mapping): 0870-0899 to the Anfangskapital, 1800-1889 to the Entnahmen, 1890-1899 to the Einlagen of
`bs.eqLiab.equity.subscribed.privateAccountSP`, whose Jahresüberschuss is the year's result. The
Privat accounts are the year's Einlagen and Entnahmen in the Betriebsvermögensvergleich; a capital account
that moves beside them is refused. The steuerliche Gewinnermittlung (report part SGE) is announced: `fpl`
is the result plus `ledger.fiscal_additions(year)`. Every value is checked against the taxonomy's
legalFormEU marking. ERiC asks for the GCD shareholder tuple whatever the legal form; for a sole owner it is
sent with every fact empty (NIL).

The accounting standard and the date (from 0.3.1). An Einzelkaufmann (EU, EUF) keeps HGB books: his
Handelsbilanz is the Steuerbilanz, `accounting_standard` defaults to HAOE, and the summary says
"Jahresabschluss aufgestellt und unterzeichnet am …" (§§ 242, 245 HGB). An Einzelunternehmen without
register entry (EUN) or a Freiberufler (FB) is no Kaufmann and has no Handelsbilanz: the default is AO
("deutsches Steuerrecht"), and the summary says "Bilanz und GuV (Gewinnermittlung nach § 4 Abs. 1 EStG)
erstellt am …". A value given in the Stammdaten is kept; for EUN or FB anything but AO is kept with a
warning (stderr, the summary, `validate.py`), because the Finanzverwaltung treats AO and HAOE alike
(Technischer Leitfaden 6.9, B.13) but HAOE claims a Handelsbilanz. No sole owner sends `dateofapproval`:
it is the date of a Feststellung or Billigung (§ 328 Abs. 1a HGB), and status E alone makes the file final.
In `mapping-skr03-einzelunternehmen.csv` SKR03 4930-4944 (Bürobedarf, Fachliteratur) go to
`otherCost.otherOrdinary`: the default `otherCost.administration` is not marked for an Einzelunternehmen.
Not built: a negative capital (refused), the Kapitalkontenentwicklung of
a partnership. `taxonomy.py` now extracts the legalFormEU column (`eu`) beside `kst`.

`steuernummer`: the 13-digit ELSTER form is taken as it is, for every Land; from the form printed on
the Bescheid only Berlin's conversion (FF/BBB/UUUUP → 11FF0BBBUUUUP) is derived. `eric_send.py info`
shows ERiC's own conversion (EricMakeElsterStnr) to confirm it.

Steps for a new company:

1. Write the Stammdaten CSV (the table above).
2. Implement the ledger interface over the books and answer `position()` with the line codes above.
3. Run `generate`. Each refusal names the account or line: an account the default SKR03 mapping does
   not cover, covers deliberately not (an `-` line, with the reason), or places outside its line.
   Put the company's own lines in a `mapping_overrides` file (`account,element,note`; the account may
   be a range `4100-4199`); choose the element from `taxonomy-6.8.csv` (MicroBilG) or
   `taxonomy-6.8-gkv.csv` (full GuV), below the anchor of the account's line.
4. `validate.py`, then `eric_send.py validate`, then a test transmission (docs.md, section 7).

### The mapping file

`account,element,note`. `account` is one account or an inclusive range of accounts of the same length
(`4100-4199`). Precedence: the company's overrides beat the default; within a file an exact line beats
a range and a narrower range beats a wider one; ranges that overlap without nesting, and a line given
twice, are refused. `element` is a taxonomy position, or

- `D|C`: D for a debit balance, C for a credit balance (Bestandsveränderungen: decrease | increase);
- `X;Y`: alternatives, the first that lies below the account's line is used (Vorsteuer as a receivable
  on `B.II`, or netted against the VAT liability on `P.C2`);
- `-`: deliberately not mapped; an account with a balance is refused with the note as the reason.

### Einlagen and Ausschüttungen

The Betriebsvermögensvergleich needs the year's Einlagen and Entnahmen/Ausschüttungen. They come from
the movements (closing less opening) of the equity accounts, classified by their taxonomy position:
subscribed capital (net of the unpaid part), Kapitalrücklage and payments for a resolved capital
increase rise by an Einlage and fall by a repayment; Gewinn-/Verlustvortrag and Gewinnrücklagen fall
by a distribution. Movements within one group net. Refused: reserves or the amount carried forward
rising within the year, and capital rising while the amount carried forward or the reserves fall (a
capital increase from the company's own funds looks like an Einlage plus a distribution). For such a
year the ledger answers `equity_movements(year)`; its figures must add up to the movement.

### Limits

One shareholder (the GCD shareholder tuple is written once); a fiscal year equal to the calendar year;
the Gesamtkostenverfahren only (no Umsatzkostenverfahren); no Ergebnisverwendung (the result is
the Jahresüberschuss, `incomeStatementendswithBalProfit` false; so a UG that books its § 5a Abs. 3
GmbHG Rücklage within the closing year, 2496 against 0846, is refused twice: 2496 is not mapped and
0846 rises; book it in the following year, when the result is appropriated); no Überleitungsrechnung (an HGBM
balance sheet that differs from the tax one); the steuerliche Gewinnermittlung and Anlagenspiegel
report parts are not produced for a corporation (a sole owner's Gewinnermittlung is, from 0.3.0).

## Checking and sending

    python3 -I validate.py E-Bilanz-2025.xbrl [--taxonomy <unzipped taxonomy>] [--corporation-only]
    python3 eric_send.py info     E-Bilanz-2025.xbrl [--stammdaten s.csv]
    python3 eric_send.py validate E-Bilanz-2025.xbrl --stammdaten s.csv --hersteller-id <id>
    python3 eric_send.py send     E-Bilanz-2025.xbrl --stammdaten s.csv --hersteller-id <id> --certificate <file.pfx> --i-mean-it [--production]

## ERiC

ERiC is ELSTER's C library, downloadable only by registered developers (docs.md, section 7). It is
licensed to whoever registers and is **never** put into this repository. Unzip it anywhere and say
where: `--eric <folder>` or the environment variable `ERIC_HOME`, the folder that holds
`lib/libericapi.dylib` (`.so` on Linux, `ericapi.dll` on Windows) with `lib/plugins/` beside it. There
is no built-in default; without either, every ERiC action stops and does nothing. The certificate's PIN
is typed when asked, never an argument, never stored or logged. Without `--production` a transmission
carries the Testmerker and is deleted by ELSTER on arrival.

## Licence and the taxonomy

The code is licensed under the **Apache License 2.0** (LICENSE). The taxonomy extracts
(`taxonomy-6.8.csv`, `taxonomy-6.8-gkv.csv`, `gcd-6.8.csv`) are **not** covered by that licence: they are
derived from the HGB taxonomy published by the Finanzverwaltung on <https://www.esteuer.de/>,
**(c) XBRL Deutschland e.V.**; each extract names its source files and their SHA-256 in its first line, and
`taxonomy.py` rebuilds them from the official download. See NOTICE.

## Versions

`VERSION` holds the version; releases are annotated tags `x.y.z`; `CHANGELOG.md` says what changed.
A program that depends on this repository should pin a version and commit and refuse any other.
