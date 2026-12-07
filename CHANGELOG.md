# Changelog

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
