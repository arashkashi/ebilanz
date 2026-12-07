# ebilanz

The E-Bilanz (§ 5b EStG) of a German Kleinstkapitalgesellschaft (GmbH/UG, § 267a HGB) as an XBRL
instance of the HGB taxonomy, made from the books of a bookkeeping program, checked without ERiC, and
handed to ERiC (ELSTER's library) for validation and transmission.

It keeps no books and holds no company's data. The program that calls it supplies the ledger (an
object with six methods, below) and a Stammdaten CSV, and writes the files it returns.

| File | What |
|---|---|
| `ebilanz.py` | the generator: figures, XBRL instance, readable Markdown summary |
| `validate.py` | checks an instance as far as is possible without ERiC (independent of the generator) |
| `eric_send.py` | the ELSTER envelope and ERiC via ctypes: `info`, `envelope`, `validate`, `send` |
| `taxonomy.py` | regenerates the two taxonomy extracts from the official download |
| `taxonomy-6.8.csv`, `gcd-6.8.csv` | extract of the HGB taxonomy 6.8 (Bilanz, GuV nach MicroBilG, BVV) and of the GCD module |
| `mapping-skr03.csv` | the default chart mapping: SKR03 account → taxonomy position |
| `test_ebilanz.py` | tests on a fictitious company |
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

Line codes (`EBILANZ_ANCHOR` in `ebilanz.py`): `A.I` immaterielle Vermögensgegenstände, `A.II`
Sachanlagen, `B.II` Forderungen, `B.IV` Kasse/Bank, `P.A.I` gezeichnetes Kapital, `P.A.IV`
Gewinn-/Verlustvortrag, `P.B` Rückstellungen, `P.C1` Verbindlichkeiten gegenüber Gesellschaftern,
`P.C2` sonstige Verbindlichkeiten, `G1` Umsatzerlöse, `G2` sonstige Erträge, `G3` Materialaufwand,
`G4` Personalaufwand, `G5` Abschreibungen, `G6`/`G7` sonstige Aufwendungen, `G8`/`G9` Steuern. Each
account's taxonomy position must lie below its line's anchor, so a mapping cannot move a figure from
one line to another; every total is rolled up through the taxonomy's calculation tree and compared
with `totals` line by line.

`preliminary=True` writes status *vorläufig* (V) for a year not yet adopted; otherwise the file is
*endgültig* (E) with the adoption date. `today` is the generation date written into the file; pass it
to regenerate a file byte for byte.

The Stammdaten CSV (`key,value,note`) needs `company_name, legal_status, street, house_no, zip, city,
country, steuernummer, land, income_classification, accounting_standard (HAOE, AO or HGBM),
shareholder_name, shareholder_legal_status, shareholder_share`; optional `register_number, ust_idnr,
business, shareholder_taxnumber, shareholder_taxid, contact_phone, contact_email`. Empty optional
values are sent as NIL. Only Berlin's Steuernummer conversion (FF/BBB/UUUUP → 11FF0BBBUUUUP) is
implemented; another Land is refused.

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
