# ebilanz

The E-Bilanz (§ 5b EStG) of a German Kapitalgesellschaft (GmbH, UG, AG, SE, ...) as an XBRL instance
of the HGB taxonomy, made from the books of a bookkeeping program, checked without ERiC, and handed to
ERiC (ELSTER's library) for validation and transmission. The GuV is either the short form of a
Kleinstkapitalgesellschaft (§ 275 Abs. 5 HGB, MicroBilG) or the full GuV nach dem
Gesamtkostenverfahren (§ 275 Abs. 2 HGB) of a small, medium or large company; the account-level
Kontennachweis can be sent with it.

It keeps no books and holds no company's data. The program that calls it supplies the ledger (an
object with six methods, below) and a Stammdaten CSV, and writes the files it returns.

| File | What |
|---|---|
| `ebilanz.py` | the generator: figures, XBRL instance, readable Markdown summary |
| `validate.py` | checks an instance as far as is possible without ERiC (independent of the generator) |
| `eric_send.py` | the ELSTER envelope and ERiC via ctypes: `info`, `envelope`, `validate`, `send` |
| `taxonomy.py` | regenerates the two taxonomy extracts from the official download |
| `taxonomy-6.8.csv`, `taxonomy-6.8-gkv.csv`, `gcd-6.8.csv` | extracts of the HGB taxonomy 6.8: the fiscal MicroBilG shell and the full fiscal shell (Bilanz, GuV, BVV and the other report parts whose Mussfelder ERiC asks for), and the GCD module |
| `mapping-skr03.csv` | the default chart mapping: SKR03 accounts and ranges → taxonomy position |
| `test_ebilanz.py` | tests on fictitious companies |
| `docs.md` | the rules, the sources, what the file contains, ERiC, open questions |

Python 3.9+, standard library only. Tests: `python3 -m unittest test_ebilanz`.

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
| `adopted_on(year)` | the date the shareholders adopted (festgestellt) the accounts; raises `SystemExit` if they have not (used for the final file) |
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
  Materialaufwand, `G4` Personalaufwand, `G5` Abschreibungen, `G6`/`G7` sonstige Aufwendungen (incl.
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
*endgültig* (E) with the adoption date. `today` is the generation date written into the file; pass it
to regenerate a file byte for byte.

## Setting up another company

Everything company-specific is in the Stammdaten CSV (`key,value,note`); the program keeps no company
data. Required: `company_name, legal_status, street, house_no, zip, city, country, steuernummer, land,
income_classification` (trade, selfEmployment, forestryAndAgriculture or other), `accounting_standard`
(HAOE, AO or HGBM), `shareholder_name, shareholder_legal_status` (NPP, NPB, PG or KOER),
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
gAG, SE, REIT-AG → REIT, Ltd → LTD, Komplementär-GmbH → KOG, RHRB (foreign law, HRB). Anything else
(a partnership, an Einzelunternehmen, a KGaA) is refused with the list.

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
report parts are not produced.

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

The code is private for now; no licence is granted. The taxonomy extracts are derived from the HGB
taxonomy published on <https://www.esteuer.de/>, **(c) XBRL Deutschland e.V.**; each extract names its
source files and their SHA-256 in its first line. Whether the extract may be redistributed has **not
been verified**; keep the repository private until it has.

## Versions

`VERSION` holds the version; releases are annotated tags `x.y.z`; `CHANGELOG.md` says what changed.
A program that depends on this repository should pin a version and commit and refuse any other.
