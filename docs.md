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
  Switching = run `taxonomy.py` on the 6.9 files (with `--full` for the full fiscal shell) and add the
  year to `EBILANZ_TAXONOMY` (and its stamp to `TAXONOMY_OF_STAMP` in `eric_send.py` and the version
  table in `validate.py`).
- 6.10 (2026-04-01) exists for later years.
- Downloads (esteuer.de, section Taxonomien; not committed, ~5 MB; keep them under `.vendor/`, which
  git ignores): `download/taxonomie_20240610/german-gaap-taxonomy-v6.8-2024-04-01-xbrl.zip` (the XBRL
  schemas and linkbases), `de-gaap-ci-2024-04-01-shell-fiscal.zip` (the spreadsheets that carry the
  fiscal requirement of each position: `...-shell-fiscal-microbilg.xlsx` for the MicroBilG shell,
  `...-shell-fiscal.xlsx` for the full fiscal shell), `de-gcd-2024-04-01-shell.xlsx` (the Stammdaten module),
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
  four digits), the size class (sizeClass KstK/KK/MK/GK; reportedSizeClassBs Kst/K/M/G;
  reportedSizeClassIs Kst for the MicroBilG GuV, M (§ 276 HGB, small and medium) or G (large) for the
  full GuV), the income classification, the shareholder. Values from the caller's Stammdaten CSV.
  With the full GuV the report part is **GuV** (GuVMicroBilG NIL); the allocation of the MicroBilG
  notes to the balance sheet is sent only for a Kleinstkapitalgesellschaft. With the Kontennachweis
  the report part **KS** (Kontensalden) is announced. Every report part the GCD module marks Mussfeld is
  listed, those not sent as NIL (KKE, SGE and SGEP included), and so are the GCD Mussfelder for
  partnerships (Bilanzart steuerlich, option § 1a KStG, the shareholder's group, Beteiligtennummer with
  unit `xbrli:pure`, Sonder-/Ergänzungsbilanz benötigt), as NIL, as in ERiC's 6.8 GmbH example.
- **GAAP**, `de-gaap-ci`, through the *fiscal MicroBilG shell* (`de-gaap-ci-2024-04-01-shell-fiscal-microbilg.xsd`,
  extract `taxonomy-6.8.csv`) or, for the full GuV, the *full fiscal shell* (`de-gaap-ci-2024-04-01-shell-fiscal.xsd`,
  extract `taxonomy-6.8-gkv.csv`, as 8 of ERiC's 13 example files of 6.8 do): the Bilanz positions
  (`bs.*`, context = the balance-sheet date; identical in both extracts), the GuV (`ismi.*` with the
  detailed `is.*` positions below it, or the full `is.netIncome` tree; context = the fiscal year) and the
  Betriebsvermögensvergleich (`BVV.*`, context = the fiscal year). Amounts in EUR, `decimals="2"`. The
  full shell's GuV tree holds both the Gesamt- and the Umsatzkostenverfahren; as in ERiC's GmbH example
  (GKV), the UKV Mussfelder are sent as NIL. The Mussfelder of the other report parts of the shell are
  sent as NIL too (ERiC rule 170155092 asks for them whether or not the part is announced): the
  Ergebnisverwendung (`incomeUse.*`), the Kapitalkontenentwicklung (`kke`), the **steuerliche
  Gewinnermittlung** (`fpl.*`), its form for the Feststellungsverfahren (`fplgm.*`) and for special
  cases (the detailed `is.*` positions the MicroBilG GuV does not carry).
- **Steuerliche Gewinnermittlung (fpl).** `fpl = fpl.netIncome + fpl.additions − fpl.deductions +
  fiscalCorrectonsPartPartnerships + additionDeductsTpl + fiscalCorrectonsTaxGroup` (calculation linkbase
  determinationOfTaxableIncome). `fpl.netIncome` is the Jahresüberschuss/-fehlbetrag the computation
  starts from (rule sheet: "Jahresfehlbetrag bzw. Jahresüberschuss im Berichtsbestandteil Steuerliche
  Gewinnermittlung"; rules 170205069/170205080 tie it to the GuV result for sole traders and
  partnerships), `fpl` the steuerliche Gewinn after additions such as the Gewerbesteuer (§ 4 Abs. 5b EStG,
  `fpl.additions.tradeTaxEStG4_5b`). None of these positions is marked for the legal form KSt, and ERiC
  refuses a value on them for a corporation (170185125, "rechtsformfremd"; SGE may not be announced
  either): a corporation sends them all as NIL, and its steuerliche Gewinn (the result plus the
  non-deductible Gewerbesteuer of the year and of earlier years, Körperschaftsteuer, fines, ...) belongs in
  the KSt return.
  The generator refuses a value on any position not marked for corporations. Five fpl positions ERiC
  holds not valid for 2025 (170155119; the dates are inside ERiC, not in the taxonomy) are left out
  (`ERIC_NOT_VALID`), as ERiC's GmbH example leaves them out.
- **Anlagenspiegel (brutto).** Required for every fiscal year beginning after 31.12.2016 (170405045,
  satisfied by any fact of the table). Sent as one NIL fact on its total (`all`) in a context with the
  dimensions `dim_changes.nt.ass.gross = bs.ass.fixAss` and `dim_taxTrans = dim_taxBal`, exactly as
  ERiC's 6.8 GmbH example does although that company has fixed assets. A table with values (cost,
  additions, disposals, accumulated depreciation per position) would need data the ledger interface does
  not give; the cross-checks 170185133–170185137 apply only to tables with values.
- **Kontennachweis** (optional): `de-gaap-ci:detailedInformation.accountBalances` tuples, one per
  account with a balance: `positionName` (the position as a QName, `de-gaap-ci:<element>`),
  `accountNumber`, `accountDescription`, `amount` (the account's share of the position, in the
  position's own sign), all in the duration context, as in ERiC's 6.8 example
  `HandelsbilanzGastronom_PersG.xml` (whose names carry no prefix; the prefix follows rule 170195098,
  which says a missing prefix may be why a position is not found).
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
   (ERiC rule 170405114); at the start = the openings of the equity accounts; its result
   `BVV.profitLoss = assetsCurrentYear − assetsPreviousYear + withdrawalDistrib − contribution`
   (the calculation linkbase; `assetsPreviousYear = assets + capAdjustments`) must equal the GuV result
   (170405110 MicroBilG, 170405109 full GuV). ERiC's rules that tie Einlagen, Entnahmen and
   Kapitalanpassung to Bilanz positions (170405118–170405127) apply only to Einzelunternehmen,
   Mitunternehmer and partnerships; for a corporation only the calculation and the rules above bind.
   Einlagen (`contribution`) and Entnahmen/Ausschüttungen (`withdrawalDistrib`) are computed from the
   equity accounts' movements by their position (README.md, "Einlagen and Ausschüttungen") and sent
   only when not zero; the Kapitalanpassung (a change of last year's closing, e.g. after a tax audit) is
   always NIL. ERiC's examples with Einlagen/Entnahmen (HandelsbilanzLandwirt_EinzelU.xml:
   349.561,04 − 360.809,39 + 39.389,66 − 10.418,18 = 17.723,13) confirm the signs.
5. Cross-checks, else refusal: Aktiva = Passiva = the Bilanzsumme of the Jahresabschluss; GuV result =
   result in the Bilanz = BVV result; every line of the Jahresabschluss equals its taxonomy line.
6. A final ("endgültig") file only for adopted accounts (`ledger.adopted_on`); a preliminary file
   only for books that pass every check (`ledger.refuse_unless_clean`).
7. NIL: every Mussfeld / Summenmussfeld of the report parts that has no value is sent as NIL. With
   `EBILANZ_ONLY_CORPORATION_MUSSFELDER = False` (the default) that includes the partnership-only ones
   and those not permitted in the declared balance sheet, as ERiC's own 6.8 example of a GmbH does
   (HandelsbilanzLandwirt_GmbH.xml, listed as valid in ERiC's E-Bilanz_Taxonomie_6_8.pdf, ch. 5).
   A *value* on a position the declared Bilanzierungsstandard does not permit is always refused, and so
   is a value on a position the taxonomy does not mark for corporations (170185125). Not sent: the
   primary items of a dimensional table (column `dimensional` of the extract) and the positions ERiC
   holds not valid for the year (`ERIC_NOT_VALID`, 170155119).

**Tax balance sheet = commercial balance sheet (HAOE).** Declare HAOE only when nothing is valued
differently for tax (no § 6b reserve, no special depreciation, no provision the tax law forbids);
non-deductible expenses added back outside the balance sheet do not count. Otherwise the choice is
HGBM + an Überleitungsrechnung (report part STU, not implemented), or a separate Steuerbilanz (AO).

## 3a. The SKR03 mapping and where its account numbers come from

`mapping-skr03.csv` covers about 4,100 four-digit accounts (238 ranges, 300 exact lines; 93 lines mark
accounts deliberately not mapped). The account numbers and names were checked against the DATEV
chart "Standardkontenrahmen SKR 03", Art.-Nr. 11174, issue 2023-01-03 (read from a copy published by a
tax-advisory firm, etl.de; DATEV's own download link was not reachable); the chart is not committed.
Corrections against the task as first written: the not-called outstanding capital is 0820–0829 (not
0801–0809; it is deducted from the subscribed capital), the called one 0830–0838 (a receivable);
0870–0929 are capital accounts of partnerships and Einzelunternehmen, not distributions; a
distribution reduces 0860 (Gewinnvortrag), the Vorabausschüttung 2870 is Ergebnisverwendung.

Choices that are not obvious:
- **Mapped to no position (`-`)**: partnership and Einzelunternehmen accounts (0870–0929, 1800–1999,
  Mitunternehmer accounts), EÜR accounts, Ergebnisverwendung below the Jahresüberschuss (2480–2499,
  2745, 2790–2899: the result this generator reports is the Jahresüberschuss), accounts on positions a
  tax balance sheet may not carry (selbst geschaffene immaterielle Vermögensgegenstände, latente
  Steuern, Drohverlust- and Aufwandsrückstellungen, steuerliche Rücklagen), technical Gegenkonten and
  cost-accounting accounts (3990, 4990–4999). A balance on any of them is refused with the reason;
  the company maps it in its overrides if it has one.
- **2650** stays "übrige sonstige Zinsen und ähnliche Erträge": in SKR03 it is the general interest
  income account; § 233a AO interest has 2653/2657/2658 (→ `deposits.AO233a`). A company that books
  § 233a interest on 2650 overrides 2650 in its own file.
- **2281** "GewSt-Nachzahlungen und -Erstattungen Vorjahre" → `tax.prevPeriodPaid.gewst` (in 0.1.0:
  `tax.gewst`); a net refund shows as a negative Nachzahlung. 2284 (Erstattungen) → `prevPeriodReceived.gewst`.
- **Sonstige Steuern for prior years** (2285, 2287): `otherTaxes.prevPeriodPaid/Received` are not
  permitted for tax, so they go to `otherTaxes.other`.
- **Vorsteuer and Umsatzsteuer** accounts offer both sides (`X;Y`); the Jahresabschluss line decides.
  1736 (Verbindlichkeiten aus Steuern und Abgaben) keeps 0.1.0's VAT position; a company that books
  other taxes there overrides it with `theroffTax.otherTaxes`.
- **Reisekosten Unternehmer** (4670–4681): in a corporation the managing director is an employee, so
  `otherCost.employee` (the taxonomy's `businessTravelOwner` is for partnerships).
- **4124/4126** (Gesellschafter-Geschäftsführer) → `staff.salaries.managerPartner`; 4127 (Geschäftsführer
  who is not a shareholder) → übrige Löhne und Gehälter.
- **8336/8337** (im anderen EU-Land steuerpflichtige Leistungen, Leistungsempfänger schuldet die Steuer)
  → `grossSales.UStG13b`; 8338/8339 (im Drittland steuerbar) → `grossSales.untaxable`. Whether the
  Finanzverwaltung prefers `untaxable` for 8336 is not documented in the taxonomy; open question.
- **Bestandsveränderungen** 8960–8989 → `decrease…|increase…` (the MicroBilG shell sorts them into
  sonstige Aufwendungen / sonstige Erträge itself). Goods: 3950–3954 → `purchased.inventoryChange`,
  RHB 3955–3969 → `rawMatConsSup.inventoryChange`.
- Equity positions (`subscribed.corp`, `capRes`, `revenueRes.*`, `retainedEarnings`) are mapped to the
  parent: their calculation children are the capital-account movements of the Eigenkapitalspiegel.

`MappingTests.test_every_default_line_is_a_usable_position_in_both_guv_forms` holds every line to:
present in both extracts, not abstract, rolls up into the Bilanz or the GuV, valid for a corporation,
permitted in a tax balance sheet, a leaf of the calculation tree (except equity), on the right side.

## 3b. The Kontennachweis and taxonomy 6.10

In 6.8 the Kontennachweis is optional ("Mussfeld, Kontennachweis erwünscht"); `kontennachweis,yes`
sends it. ERiC 45's rule sheet for 6.10 (`Jahresdokumentation_Bilanz_Taxonomie_6_10.ods`) makes it
mandatory: rule **170405002** "Der Berichtsbestandteil Kontensalden muss angekündigt werden, wenn der
Beginn des Wirtschaftsjahres nach dem 31.12.2024 liegt", and rule **170195106**: a Kontennachweis is
required for every Bilanz or GuV position "wenn sie selbst werthaltig ist und zu keiner rechnerisch
verknüpften Unterposition ein Wert übermittelt wird" (new rules 170195107–170195109 concern entries
without account information). The 6.8 rule sheet has none of these. What 6.10 will need beyond this
version: every leaf position with a value covered, including those no account holds
(`bs.eqLiab.equity.netIncome`, the uncovered deficit on both sides, the BVV figures if they count as
positions) — presumably by an entry without account information (Tz. B.12.1 of the Technischer
Leitfaden, not read); and a 6.10 extract.

## 4. Validation without ERiC

`python3 -I validate.py <E-Bilanz.xbrl> [--taxonomy <unzipped 6.8 folder>]` — independent of the
generator; checks well-formedness, every element name (extract; with `--taxonomy` the full .xsd files),
the GCD tuples' content and order against the schema, nil only where nillable, period type against
context, EUR/decimals, every calculation of the taxonomy (the fpl tree included), every Mussfeld of every
report part present (170155092) and none ERiC holds not valid (170155119), every GCD Mussfeld present, no
value a corporation may not send (170185125), an Anlagenspiegel fact in its table's context (170405045),
table positions only in dimensional contexts, `fpl.netIncome` = GuV result where it has a value
(170205069), Aktiva = Passiva, GuV result = Bilanz result, ERiC's BVV rules 170205066, 170405109,
170405110, 170405114, 170405164, and the Kontennachweis rules 170195097–170195103.

### 4a. What ERiC 45 answered (December 2026)

ERiC **stops after 20 messages**: a run's list is complete only when it holds fewer than 20. The first
run on a company's 2025 file of 0.2.0 named 20 fpl Mussfelder; behind them were the Mussfelder of the
Feststellungsverfahren (fplgm), the Ergebnisverwendung, nine GCD Mussfelder for partnerships, five
positions ERiC holds not valid for 2025, the missing Anlagenspiegel (170405045), and, once the fpl was
filled as a test, that a corporation may not fill it (170185125). 0.2.1 answers all of them; ERiC returns
0 (valid, no hints) for that company's 2025 file, the fixture companies and every scenario below.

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
| `taxonomy-6.8.csv` | extract of the taxonomy (Bilanz, GuV nach MicroBilG, BVV, then EV, KKE, SGE, SGEP, SGEB and the Anhang; fiscal view): element, part, calculation parent and weight, presentation parent, balance, period, requirement (M, MK, S, R), legalFormKSt, notPermittedFor, abstract, nillable, type, label, dimensional |
| `taxonomy-6.8-gkv.csv` | the same for the full fiscal shell (Bilanz, full GuV, BVV, the other parts), `taxonomy.py --full` |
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

- **Settled by ERiC 45 (0.2.1):** the NIL rule (every Mussfeld of every report part, partnership-only
  ones included, as NIL), HAOE with the not-permitted positions as NIL, the report part `GuVMicroBilG`,
  the Vorsteuer netted into the VAT liability, the Kontennachweis (both GuV forms), and the full GuV with
  reportedSizeClassIs M and the UKV Mussfelder as NIL: ERiC answers 0 without hints.
- **Anlagenspiegel without values.** ERiC accepts it (and its own GmbH example does it), but the
  Finanzverwaltung may still ask for the table; filling it needs the asset register (cost, additions,
  disposals, accumulated depreciation per position) through a new ledger method.
- **ERiC's validity dates** for the five positions of `ERIC_NOT_VALID` are not published; a later ERiC or
  taxonomy may change them (ERiC then names the position, 170155119 or 170155092).
- Only Berlin's Steuernummer conversion is implemented; elsewhere give the 13-digit ELSTER form. ERiC's
  `EricMakeElsterStnr` (`eric_send.py info`) confirms either.
- ERiC's messages may concern details no public source documents; that is why the first transmission
  is a test.

## 9. Scenario matrix and the tests that cover it

`python3 -m unittest test_ebilanz` runs all of it; with `ERIC_HOME` and `EBILANZ_HERSTELLER_ID` set, ERiC
validates every fixture company and every scenario (`EricCompaniesTests`, `EricValidationTests`; it never
sends), and with `EBILANZ_TAXONOMY_DIR` validate.py checks the fixtures against the full schema files.
Tests are `Class.test` in `test_ebilanz.py`; a scenario named in quotes is a row of `SCENARIOS`, run by
`ScenarioTests.test_every_scenario_ties_validates_and_repeats` and by ERiC.

| Dimension | Case | Test |
|---|---|---|
| Result | profit | ThreeCompaniesTests.test_a_trading_gmbh_with_stock_staff_and_a_profit; "profit, positive equity, MicroBilG, GmbH" |
| | loss | ThreeCompaniesTests.test_a_service_ug_with_a_loss_and_its_capital_paid_in; "loss, uncovered deficit, UG, capital paid in" |
| | zero | "zero result"; ScenarioTests.test_what_each_scenario_shows |
| Equity | positive | CalculationAndFormatTests.test_every_total_is_the_weighted_sum_of_its_parts_in_a_profit_year |
| | negative (uncovered deficit) | BetriebsvermoegensvergleichTests.test_a_loss_year_with_an_uncovered_deficit; CalculationAndFormatTests...with_a_negative_equity |
| | exactly zero | "equity exactly zero" |
| Legal form | GmbH, UG | the three companies; LegalFormAndStammdatenTests.test_common_spellings_map_to_the_gcd_codes |
| | AG | "AG, medium size, full GuV" |
| | refused form | LegalFormAndStammdatenTests.test_an_unknown_or_non_corporate_form_is_refused_with_the_allowed_ones |
| GuV form | MicroBilG / GKV | the trading GmbH / the small GmbH; LegalFormAndStammdatenTests.test_size_class_and_guv_form; test_a_line_of_the_other_guv_form_is_refused |
| Size class | micro / small / medium | trading GmbH / small GmbH / "AG, medium size, full GuV" |
| Report status | preliminary (V) | GcdTests.test_master_data_of_a_draft |
| | final (E), needs adoption | GcdTests.test_master_data_of_the_final_file; GeneratorTests.test_a_final_e_bilanz_needs_the_adopted_accounts; "final file (E) after adoption" |
| Transmission | Testmerker vs production | EnvelopeTests.test_the_envelope_carries_the_testmerker_unless_production |
| Equity movements | none | trading GmbH |
| | capital paid in | EquityMovementTests.test_capital_paid_in_during_the_year |
| | capital increase | EquityMovementTests.test_a_capital_increase_with_a_premium |
| | reduction / repayment | "capital repaid from the Kapitalrücklage" |
| | distribution | EquityMovementTests.test_a_distribution |
| | unclassifiable, refused | EquityMovementTests.test_a_movement_that_cannot_be_classified_is_refused; test_reserves_rising_within_the_year_are_refused |
| fpl | no additions/deductions | FplTests.test_fpl_net_income_is_nil_without_and_with_non_deductible_expenses (service UG) |
| | non-deductible GewSt (4320, 2281), KSt/Soli, fines, Bewirtung | same test (trading GmbH with 2281); "revenue mix, prior-year taxes, fines, non-deductibles" |
| | every fpl Mussfeld, both GuV forms; the 20 ERiC named | FplTests.test_every_fpl_mussfeld_is_sent_as_nil_in_both_guv_forms; test_the_twenty_positions_eric_reported_are_sent |
| | tree adds up, starts from the result | FplTests.test_the_fpl_tree_in_both_extracts; test_the_fpl_tree_foots_and_starts_from_the_result |
| | value refused for a corporation | FplTests.test_a_value_on_a_position_not_for_corporations_is_refused; test_a_corporation_may_not_fill_the_fpl |
| | tax-free income (§ 8b KStG, DBA) / investment deduction (§ 7g) | an fpl position lies outside every line of the Jahresabschluss, so no account can be mapped to it (FplTests.test_a_value_on_a_position_not_for_corporations_is_refused); the income itself goes to its GuV position (MappingTests.test_every_default_line_is_a_usable_position_in_both_guv_forms) and the fpl deductions, the § 7g ones included, are NIL (FplTests.test_every_fpl_mussfeld_is_sent_as_nil_in_both_guv_forms). A corporation corrects them in its KSt return |
| Mapping | default only / overrides | MappingTests.test_the_company_overrides_win; test_mapping_overrides_from_the_stammdaten |
| | unmapped / deliberately unmapped, refused | GeneratorTests.test_an_account_without_a_mapping_is_refused; MappingTests.test_a_deliberately_unmapped_account_is_refused_with_its_reason |
| | outside its line, refused | GeneratorTests.test_a_mapping_outside_the_accounts_jahresabschluss_line_is_refused |
| | range vs exact; overlapping ranges refused | MappingTests.test_an_exact_line_beats_a_narrow_range_beats_a_wide_range; test_overlapping_ranges_and_doubles_are_refused |
| | every default line usable in both GuV forms | MappingTests.test_every_default_line_is_a_usable_position_in_both_guv_forms |
| Revenue mix | 19 %, 7 %, EU, Drittland, § 13b, tax-free § 4 Nr. 8 | trading GmbH, service UG; "revenue mix, prior-year taxes, fines, non-deductibles" |
| | stock and Bestandsveränderungen; staff; interest income/expense; prior-year taxes | trading GmbH, small GmbH; the revenue-mix scenario |
| Kontennachweis | on (GKV and MicroBilG) / off | small GmbH; "Kontennachweis with the MicroBilG GuV"; the others |
| Stammdaten | every required key missing, by name | ScenarioTests.test_every_required_stammdaten_key_is_refused_by_name; GeneratorTests.test_missing_stammdaten_are_refused |
| | Steuernummer Berlin / another Land | GeneratorTests.test_the_berlin_steuernummer_in_its_13_digit_form; "Berlin Steuernummer"; Bayern in every company |
| | DatenLieferant too long, refused | EnvelopeTests.test_the_datenlieferant |
| File form | determinism, round trip | DeterminismAndRoundTripTests; ScenarioTests (each scenario twice) |
| | calculation trees, contexts, units, decimals | CalculationAndFormatTests |
| | no duplicates; every Mussfeld once | PermittedAndMussfeldTests.test_every_mussfeld_is_present_once |
| | not-permitted positions NIL only | PermittedAndMussfeldTests.test_not_permitted_and_partnership_mussfelder_are_nil_only; test_a_value_on_a_not_permitted_position_is_refused |
| | Anlagenspiegel in its table context | CalculationAndFormatTests.test_contexts_units_and_decimals; ValidateNegativeTests |
| validate.py | each check broken once: 170155092 (fpl, EV, fplgm, Bilanz, GCD, report parts), 170155119, 170185125, 170405045, table context both ways, 170205066, 170405109, 170405110, 170405114, 170405164, 170195097, 170195098, 170195099, 170195101, 170195102, KS announced without entries and entries without KS, Kontennachweis order, amount and sum, calculation, total missing though parts reported, Aktiva/Passiva, GuV result vs Bilanz result, EUR, decimals, context, duplicate, unknown element, element outside both modules, not permitted, GCD: unknown element, item with children, wrong context, tuple content, sequence, accounting standard not understood | ValidateNegativeTests.test_each_rule_catches_its_break (43 cases); test_the_fixtures_are_clean |
| | nil on a non-nillable element | not testable on 6.8: every position and GCD item of the extracts is nillable (asserted in the same test) |
| eric_send | no library, no HerstellerID, no --i-mean-it, no certificate, PIN never logged, envelope fields | EricWithoutLibraryTests; EnvelopeTests |
| ERiC (optional) | every company, every scenario, the base fixture: 0 or 610001003 | EricCompaniesTests; EricValidationTests |
| Extracts | name their source; mapping names only taxonomy positions | ExtractTests |
| Not testable without ELSTER | a real or test **send** (needs the certificate and PIN; never done by tests); ERiC's server-side checks after transmission | documented in section 7 |
