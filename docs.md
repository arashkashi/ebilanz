# E-Bilanz (§ 5b EStG): the rules, the file, the way to the Finanzamt

## 1. The obligation

- § 5b EStG: whoever determines profit by balance sheet (a GmbH or UG always does) transmits the
  Bilanz and the GuV electronically in the official format. There is **no exemption for micro
  companies**; only a hardship waiver on application (§ 5b Abs. 2 EStG, § 150 Abs. 8 AO), which a
  company with internet access and its own accounting software will not get. The E-Bilanz belongs to
  the KSt return (same deadline).
- Format: XBRL, the "HGB-Taxonomie" (core taxonomy, *Kerntaxonomie*), published by the
  Finanzverwaltung on [esteuer.de](https://www.esteuer.de/). Transmission only through ERiC.
- Rules for filling it: BMF-Schreiben vom 28.09.2011 (the file number was not checked against a
  source), amended by the BMF-Schreiben vom 28.10.2024 (IV C 6 - S 2133-b/24/10002 :001), Rn. 16:
  - positions marked **Mussfeld** must be sent; one the books do not have is sent **without a value
    (technically NIL)**;
  - for a **Summenmussfeld** the same holds for the levels below it;
  - from taxonomy 6.9 on, only the Mussfelder valid for the company's legal form are required
    ([Otto Schmidt, 31.10.2024](https://www.otto-schmidt.de/news/steuerrecht/elektronische-ubermittlung-von-bilanzen-sowie-gewinn-und-verlustrechnungen-2024-10-31.html));
  - "**Mussfeld, Kontennachweis erwünscht**": a Mussfeld for which the Finanzverwaltung would like the
    account details as well (optional). "**Rechnerisch notwendig, soweit vorhanden**": a position
    needed only so that a reported total adds up.

## 2. Which taxonomy

- **6.8** (2024-04-01), BMF-Schreiben vom 27.05.2024 (BStBl 2024 I S. 928): for fiscal years beginning
  after 31.12.2024, i.e. 2025. Set in `EBILANZ_TAXONOMY` in `ebilanz.py`.
  [DATEV magazin](https://www.datev-magazin.de/nachrichten-steuern-recht/steuern/e-bilanz-veroeffentlichung-der-taxonomien-6-8-vom-01-04-2024-126029)
- **6.9** (2025-04-01), BMF-Schreiben vom 10.06.2025: for 2026; using it for 2025 is not objected to
  ([KPMG](https://kpmg.com/de/de/home/themen/2025/06/bmf-e-bilanz-2025-.html),
  [Otto Schmidt](https://www.otto-schmidt.de/news/steuerrecht/e-bilanz-veroffentlichung-der-taxonomien-6-9-vom-1-4-2025-2025-06-23.html)).
  Switching = run `taxonomy.py` on the 6.9 files and add the year to `EBILANZ_TAXONOMY`
  (and its stamp to `TAXONOMY_OF_STAMP` in `eric_send.py`).
- 6.10 (2026-04-01) exists for later years.
- Downloads (esteuer.de, section Taxonomien; not committed, ~5 MB; keep them under `.vendor/`, which
  git ignores): `download/taxonomie_20240610/german-gaap-taxonomy-v6.8-2024-04-01-xbrl.zip` (the XBRL
  schemas and linkbases), `de-gaap-ci-2024-04-01-shell-fiscal.zip` (the spreadsheets that carry the
  fiscal requirement of each position), `de-gcd-2024-04-01-shell.xlsx` (the Stammdaten module),
  `Änderungsnachweis_Tax_6.8.pdf`. Every file says "(c) XBRL Deutschland e.V."; the terms for
  redistributing them were **not checked**. Only the extract (about 650 KB of CSV) is committed, with
  the source and the spreadsheet's SHA-256 in its first line.

## 3. What the file contains

An XBRL instance with two modules:

- **GCD (Stammdaten)**, `de-gcd`: report type Jahresabschluss, status *endgültig* (E) with the date of
  the Feststellung or *vorläufig* (V), revision *erstmalig*, report parts **Bilanz**, **GuV nach
  MicroBilG** and **steuerlicher Betriebsvermögensvergleich** (all others NIL), Bilanzart Jahresabschluss, Einzelabschluss,
  the Bilanzierungsstandard from the Stammdaten (HAOE "deutsches Handelsrecht, sog. Einheitsbilanz",
  AO or HGBM), Kerntaxonomie, GKV, fiscal year and previous year, name, legal form, seat, register
  number, USt-IdNr, the Steuernummer in its 13-digit form and the Bundesfinanzamtsnummer (its first
  four digits), size class Kleinstkapitalgesellschaft (§ 267a HGB), the income classification, the
  shareholders. Values from the caller's Stammdaten CSV.
- **GAAP**, `de-gaap-ci`, through the *fiscal MicroBilG shell* (`de-gaap-ci-2024-04-01-shell-fiscal-microbilg.xsd`):
  the Bilanz positions (`bs.*`, context = the balance-sheet date), the GuV nach MicroBilG (`ismi.*`, its
  lines broken down into the detailed `is.*` positions, context = the fiscal year) and the
  Betriebsvermögensvergleich (`BVV.*`, context = the fiscal year). Amounts in EUR, `decimals="2"`.
- The entity identifier is the 13-digit Steuernummer, scheme `http://www.rzf-nrw.de/Steuernummer`.

How the figures are made (`ebilanz_figures`):

1. Each account with a closing balance goes to the position the mapping names (`mapping-skr03.csv`
   by default). An account without a line is a refusal. The position must lie, in the taxonomy's
   calculation tree, below the taxonomy line of the account's line in the Jahresabschluss
   (`EBILANZ_ANCHOR`: A.II → Sachanlagen, P.C1 → Verbindlichkeiten gegenüber Gesellschaftern,
   G6 → sonstige Aufwendungen, ...): a mapping cannot move a figure from one line to another.
2. The result goes to `bs.eqLiab.equity.netIncome`; a negative equity is shown as *nicht durch
   Eigenkapital gedeckter Fehlbetrag* on the asset side and, as the balancing item, in the equity
   (`bs.eqLiab.equity.deficitNotCoveredByCapital`), so equity = 0 (§ 268 Abs. 3 HGB).
3. Every total is the weighted sum of its parts through the taxonomy's calculation linkbases
   (balance sheet; MicroBilG GuV and its subsidiary classification; BVV). No total is typed in.
4. The Betriebsvermögensvergleich: Betriebsvermögen at the end = equity less the uncovered deficit
   (ERiC rule 170405114); at the start = the opening of the capital and the profit or loss carried
   forward; Einlagen, Entnahmen and Kapitalanpassung are not booked to equity and are sent as NIL; its
   result must equal the GuV result (170405110). An equity movement other than the result (an Einlage
   booked to capital) therefore makes the year refuse until the generator learns to report it.
5. Cross-checks, else refusal: Aktiva = Passiva = the Bilanzsumme of the Jahresabschluss; GuV result =
   result in the Bilanz = BVV result; every line of the Jahresabschluss equals its taxonomy line.
6. A final ("endgültig") file only for adopted accounts (`ledger.adopted_on`); a preliminary file
   only for books that pass every check (`ledger.refuse_unless_clean`).
7. NIL: every Mussfeld / Summenmussfeld of the report parts that has no value is sent as NIL. With
   `EBILANZ_ONLY_CORPORATION_MUSSFELDER = False` (the default) that includes the partnership-only ones
   and those not permitted in the declared balance sheet, as ERiC's own 6.8 example of a GmbH does
   (HandelsbilanzLandwirt_GmbH.xml, listed as valid in ERiC's E-Bilanz_Taxonomie_6_8.pdf, ch. 5).
   A *value* on a position the declared Bilanzierungsstandard does not permit is always refused.

**Tax balance sheet = commercial balance sheet (HAOE).** Declare HAOE only when nothing is valued
differently for tax (no § 6b reserve, no special depreciation, no provision the tax law forbids);
non-deductible expenses added back outside the balance sheet do not count. Otherwise the choice is
HGBM + an Überleitungsrechnung (report part STU, not implemented), or a separate Steuerbilanz (AO).

## 4. Validation without ERiC

`python3 -I validate.py <E-Bilanz.xbrl> [--taxonomy <unzipped 6.8 folder>]` — independent of the
generator; checks well-formedness, every element name (extract; with `--taxonomy` the full .xsd files),
the GCD tuples' content and order against the schema, nil only where nillable, period type against
context, EUR/decimals, every calculation of the taxonomy, every Mussfeld present, Aktiva = Passiva,
GuV result = Bilanz result, and ERiC's BVV rules 170205066, 170405110, 170405114, 170405164.

The Mussfeld check uses the same rule and extract as the generator: it guards against regressions, it
is not independent proof. Only ERiC can check the Finanzverwaltung's own plausibility rules, the exact
NIL rule it applies for 6.8, and the envelope. `eric_send.py validate` does that locally — **run it
before any send**.

## 5. ERiC: how the file is transmitted

- ERiC is a C library (macOS: `lib/libericapi.dylib`, plugins in `lib/plugins`) with a documented API
  (`ericapi.h`). Only registered developers can download it: registration form
  <https://www.elster.de/elsterweb/registrierung-entwickler/form>, then the developer area
  <https://www.elster.de/elsterweb/entwickler/login>. The registration gives a **HerstellerID**
  (5 digits) that every transmission carries; ERiC refuses the public illustration ID even for a
  local validation (610301202).
- Data type and version: **`Bilanz_6.8`**. The XBRL goes inside the ELSTER transfer envelope
  (Elster XML v11: `TransferHeader` with Verfahren `ElsterBilanz`, DatenArt `Bilanz`, Vorgang
  `send-Auth`, HerstellerID, optional Testmerker `700000004`; `Nutzdaten` → `ebilanz:EBilanz`
  version `000002` (namespace `http://rzf.fin-nrw.de/RMS/EBilanz/2016/XMLSchema`) with `stichtag` and
  the `xbrli:xbrl`). Recipient = the Bundesfinanzamtsnummer (`Empfaenger id="F"`). DatenLieferant
  "Name; Strasse; Hausnummer; Hausnummerzusatz; Adresszusatz; PLZ; Ort; Land; Telefon; E-Mail", at
  most 256 characters (Entwicklerhandbuch 9.7). This matches ERiC 45's own example files
  (`Dokumentation/Datenarten/ElsterBilanz/Bilanz/Beispiele/Taxonomie_6_8`).
- Calls: `EricInitialisiere(plugins, log)` → `EricGetHandleToCertificate(&h, NULL, "x.pfx")` →
  `EricBearbeiteVorgang(xml, "Bilanz_6.8", ERIC_VALIDIERE|ERIC_SENDE, druck, {version 3, h, PIN},
  result, server)` → read both buffers → `EricCloseHandleToCertificate` → `EricEntladePlugins` →
  `EricBeende`. Flags: VALIDIERE 2, SENDE 4, DRUCKE 32, PRUEFE_HINWEISE 128. Validation needs no
  certificate.
- Certificate: the ELSTER software certificate (.pfx) and its PIN — the one used to log in to
  Mein ELSTER, or an organisation certificate of the company. The PIN is typed when sending, never
  stored.
- Test vs. production: a transmission with the Testmerker is processed as a test case and does not
  reach the tax file; without it (`--production`), it is the real filing.
- Further sources: the open-source eric-rs (<https://github.com/quambene/eric-rs>, Apache-2.0) and
  erica (<https://github.com/digitalservicebund/erica>).

## 6. Files

| File | What |
|---|---|
| `taxonomy-6.8.csv` | extract of the taxonomy (Bilanz, GuV nach MicroBilG, BVV; fiscal view): element, calculation parent and weight, presentation parent, balance, period, requirement (M, MK, S, R), legalFormKSt, notPermittedFor, abstract, nillable, type, label |
| `gcd-6.8.csv` | extract of the GCD module: substitution group, type, nillable, tuple content model, requirement |
| `mapping-skr03.csv` | SKR03 account → taxonomy position, with the reason |
| `taxonomy.py` | regenerates the two extracts from the download |
| `validate.py` | the checks of section 4 |
| `eric_send.py` | envelope + ERiC via ctypes (section 5) |

## 7. Steps to the first transmission

1. Register as a developer (section 5) and wait for the HerstellerID.
2. Download ERiC for the platform and its documentation; unzip it outside every repository and set
   `ERIC_HOME` (or pass `--eric`) to the folder that contains `lib/`.
3. Have the ELSTER certificate (.pfx) at hand — outside every repository.
4. Fill the Stammdaten (including `business`, the Geschäftstätigkeit, a Mussfeld) and regenerate.
5. `eric_send.py info` (no HerstellerID needed) and `eric_send.py validate`; fix what ERiC reports.
6. A test transmission: `send ... --i-mean-it` (Testmerker by default).
7. The real one: the same with `--production`. Keep ERiC's answer (Transferticket).

## 8. Open questions and risks

- **NIL rule for 6.8.** The default follows ERiC's own GmbH example and sends every Mussfeld as NIL,
  partnership-only ones included. If ERiC objects, `EBILANZ_ONLY_CORPORATION_MUSSFELDER = True` sends
  only those for corporations and permitted in the declared balance sheet (validate with
  `--corporation-only`), or switch to taxonomy 6.9, where the legal-form rule is documented.
- **HAOE and the not-permitted positions**: whether ERiC treats HAOE like a tax balance sheet here is
  to be seen in its validation; AO is the fallback.
- **Report part for the micro GuV**: `GuVMicroBilG` declared as included and `GuV` as not; to be
  confirmed by ERiC.
- **Vorsteuer netted into the VAT liability** (SKR03 1571–1576 → `theroffTax.vat`), as many micro
  accounts show it; ERiC may answer with a hint.
- **Kontennachweis** ("erwünscht") is not sent; it is optional. The Markdown lists the accounts per position.
- Only Berlin's Steuernummer conversion is implemented; ERiC's `EricMakeElsterStnr` (`eric_send.py info`)
  confirms it.
- ERiC's messages may concern details no public source documents; that is why the first transmission
  is a test.
