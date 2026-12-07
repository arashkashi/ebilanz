#!/usr/bin/env python3
"""
eric_send -- the seam between the E-Bilanz file and ERiC, ELSTER's own library (release 45).

    python3 eric_send.py envelope <E-Bilanz.xbrl> --stammdaten <csv> --hersteller-id <id> [--out file.xml] [--production]
        wraps the XBRL instance in the ELSTER transfer envelope (DatenArt Bilanz) and writes it;
        no library is needed. Default: a test transmission (Testmerker 700000004).

    python3 eric_send.py info <E-Bilanz.xbrl> [--stammdaten <csv>] [--eric <dir>]
        what needs no HerstellerID: the library versions, the plugin for the file's taxonomy, the
        Finanzamt behind the Bundesfinanzamtsnummer, and ERiC's own conversion of the Steuernummer
        (EricMakeElsterStnr) compared with the 13-digit number in the file.

    python3 eric_send.py validate <E-Bilanz.xbrl> --stammdaten <csv> --hersteller-id <id> [--eric <dir>]
        lets ERiC check the file locally: EricBearbeiteVorgang with ERIC_VALIDIERE | ERIC_PRUEFE_HINWEISE
        (use case EBV-8 of the Entwicklerhandbuch; Bilanz does not allow the Hinweis check alone).
        Runs the schema check and the Finanzverwaltung's plausibility rules. Sends nothing, needs no
        certificate. ERiC refuses ELSTER's illustration ID 74931 even here (610301202): it needs the
        company's own HerstellerID.

    python3 eric_send.py send <E-Bilanz.xbrl> --stammdaten <csv> --hersteller-id <id> --certificate <file.pfx> --i-mean-it
                                    [--production] [--eric <dir>]
        validates and transmits (ERIC_VALIDIERE | ERIC_SENDE, use case EBV-5). The PIN is typed when
        asked (getpass): never an argument, never stored, never written to a log. Without --production
        the envelope carries the Testmerker and ELSTER deletes the case on arrival; a real filing needs
        --production as well.

--stammdaten is the company's Stammdaten CSV (the one ebilanz.py read): the DatenLieferant of the envelope
is built from it. --eric is the folder that holds lib/libericapi.dylib (lib/plugins/ beside it); default
$ERIC_HOME; without either nothing is done. ERiC writes eric.log into a fresh temporary folder whose path is printed.

Everything below follows the ERiC 45.2.6.0 headers (include/ericapi.h, eric_types.h, eric_fehlercodes.h,
ericdef.h) and the Entwicklerhandbuch: ch. 6.2 (use cases of EricBearbeiteVorgang), 6.5.3/6.5.5
(HerstellerID, Testmerker), 9.7 (Datenart Bilanz: Empfaenger id="F" with the Bundesfinanzamtsnummer,
send-Auth only, DatenLieferant "Name; Strasse; Hausnummer; Hausnummerzusatz; Adresszusatz; PLZ; Ort;
Land; Telefon; E-Mail", at most 256 characters). The envelope matches ERiC's own example files
(Dokumentation/Datenarten/ElsterBilanz/Bilanz/Beispiele/Taxonomie_6_8): Elster XML v11, Verfahren
ElsterBilanz, Vorgang send-Auth, <ebilanz:EBilanz version="000002"> with <ebilanz:stichtag>.
"""
import argparse
import csv
import ctypes
import getpass
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSION = (HERE / "VERSION").read_text(encoding="utf-8").strip() if (HERE / "VERSION").exists() else "unknown"

# eric_types.h: eric_bearbeitung_flag_t
ERIC_VALIDIERE, ERIC_SENDE, ERIC_DRUCKE, ERIC_PRUEFE_HINWEISE = 1 << 1, 1 << 2, 1 << 5, 1 << 7
# eric_fehlercodes.h
ERIC_OK, ERIC_GLOBAL_PRUEF_FEHLER, ERIC_GLOBAL_HINWEISE = 0, 610001002, 610001003
ERIC_IO_TESTHERSTELLERID_GESPERRT = 610301202
TESTMERKER = "700000004"            # ericdef.h ERIC_TESTMERKER_CLEARINGSTELLE; as in ERiC's Bilanz examples
EBILANZ_NS = "http://rzf.fin-nrw.de/RMS/EBilanz/2016/XMLSchema"
EBILANZ_VERSION = "000002"          # Schema/ebilanz_000002.xsd; as in ERiC's Bilanz examples 6.8 to 6.10
TAXONOMY_OF_STAMP = {"2024-04-01": "6.8", "2025-04-01": "6.9"}


def instance_facts(xbrl):
    """What the envelope needs from the instance: the 13-digit Steuernummer, the balance-sheet date, the taxonomy."""
    st13 = re.search(r'<xbrli:identifier scheme="http://www\.rzf-nrw\.de/Steuernummer">(\d{13})<', xbrl)
    closing = re.search(r"<de-gcd:genInfo\.report\.period\.balSheetClosingDate[^>]*>(\d{4})-(\d\d)-(\d\d)<", xbrl)
    stamp = re.search(r'xmlns:de-gaap-ci="http://www\.xbrl\.de/taxonomies/de-gaap-ci-([\d-]+)"', xbrl)
    if not (st13 and closing and stamp) or stamp.group(1) not in TAXONOMY_OF_STAMP:
        raise SystemExit("the file is not an E-Bilanz instance written by ebilanz.py")
    return st13.group(1), "".join(closing.groups()), TAXONOMY_OF_STAMP[stamp.group(1)]


def stammdaten(path):
    """The Stammdaten CSV (key,value). Refuses a missing file: an envelope without its DatenLieferant is not sent."""
    if not path or not Path(path).exists():
        raise SystemExit(f"refused: no Stammdaten file {path} (--stammdaten <csv>): nothing was done")
    with open(path, newline="", encoding="utf-8") as f:
        return {r["key"]: (r["value"] or "").strip() for r in csv.DictReader(f)}


def datenlieferant(s):
    """Entwicklerhandbuch 9.7: 'Name; Strasse; Hausnummer; Hausnummerzusatz; Adresszusatz; PLZ; Ort; Land; Telefon; E-Mail'."""
    fields = [s.get("company_name", ""), s.get("street", ""), s.get("house_no", ""), "", "", s.get("zip", ""),
              s.get("city", ""), s.get("country", ""), s.get("contact_phone", ""), s.get("contact_email", "")]
    text = "; ".join(xml_text(f.replace(";", ",")) for f in fields)
    if len(text) > 256:
        raise SystemExit("the DatenLieferant is longer than 256 characters")
    return text


def xml_text(value):
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def envelope(xbrl, hersteller_id, production=False, product="ebilanz", version=VERSION, lieferant=None):
    """The ELSTER transfer document around the XBRL instance."""
    if not re.fullmatch(r"\d{5}", hersteller_id or ""):
        raise SystemExit("a HerstellerID (5 digits, from the ELSTER developer registration) is needed")
    st13, stichtag, _ = instance_facts(xbrl)
    body = re.sub(r"^<\?xml[^>]*\?>\s*", "", xbrl)
    test = "" if production else f"\n    <Testmerker>{TESTMERKER}</Testmerker>"
    lieferant = lieferant or product
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Elster xmlns="http://www.elster.de/elsterxml/schema/v11">
  <TransferHeader version="11">
    <Verfahren>ElsterBilanz</Verfahren>
    <DatenArt>Bilanz</DatenArt>
    <Vorgang>send-Auth</Vorgang>{test}
    <HerstellerID>{hersteller_id}</HerstellerID>
    <DatenLieferant>{lieferant}</DatenLieferant>
    <Datei>
      <Verschluesselung>CMSEncryptedData</Verschluesselung>
      <Kompression>GZIP</Kompression>
      <TransportSchluessel/>
    </Datei>
    <VersionClient>{version}</VersionClient>
  </TransferHeader>
  <DatenTeil>
    <Nutzdatenblock>
      <NutzdatenHeader version="11">
        <NutzdatenTicket>1</NutzdatenTicket>
        <Empfaenger id="F">{st13[:4]}</Empfaenger>
        <Hersteller>
          <ProduktName>{product}</ProduktName>
          <ProduktVersion>{version}</ProduktVersion>
        </Hersteller>
        <DatenLieferant>{lieferant}</DatenLieferant>
      </NutzdatenHeader>
      <Nutzdaten>
        <ebilanz:EBilanz version="{EBILANZ_VERSION}" xmlns:ebilanz="{EBILANZ_NS}">
          <ebilanz:stichtag>{stichtag}</ebilanz:stichtag>
{body}        </ebilanz:EBilanz>
      </Nutzdaten>
    </Nutzdatenblock>
  </DatenTeil>
</Elster>
"""


class DruckParameter(ctypes.Structure):          # eric_druck_parameter_t, version 4
    _fields_ = [("version", ctypes.c_uint32), ("vorschau", ctypes.c_uint32), ("duplexDruck", ctypes.c_uint32),
                ("pdfName", ctypes.c_char_p), ("fussText", ctypes.c_char_p),
                ("pdfCallback", ctypes.c_void_p), ("pdfCallbackBenutzerdaten", ctypes.c_void_p)]


class VerschluesselungsParameter(ctypes.Structure):   # eric_verschluesselungs_parameter_t, version 3
    _fields_ = [("version", ctypes.c_uint32), ("zertifikatHandle", ctypes.c_uint32), ("pin", ctypes.c_char_p)]


def eric_dir(given):
    """--eric, else $ERIC_HOME, else None (the library lives outside every repository)."""
    folder = given or os.environ.get("ERIC_HOME")
    return Path(folder) if folder else None


def library_path(folder):
    if folder is None:
        return None
    lib = Path(folder) / "lib"
    for name in ("libericapi.dylib", "libericapi.so", "ericapi.dll"):
        if (lib / name).exists():
            return lib / name
    return None


class Eric:
    """ERiC's single-thread API loaded with ctypes. Constructed only when the library is really there."""

    def __init__(self, folder, log_dir):
        path = library_path(folder)
        if path is None:
            raise SystemExit(f"no ERiC library in {Path(folder) / 'lib'}: nothing was done")
        plugins = path.parent / "plugins"
        self.api = a = ctypes.CDLL(str(path), mode=getattr(ctypes, "RTLD_GLOBAL", 0))
        P, S, U, I = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_int
        for name, args, res in (
                ("EricInitialisiere", [S, S], I),
                ("EricBearbeiteVorgang", [S, S, U, P, P, P, P], I),
                ("EricRueckgabepufferErzeugen", [], P),
                ("EricRueckgabepufferInhalt", [P], S),
                ("EricRueckgabepufferLaenge", [P], U),
                ("EricRueckgabepufferFreigeben", [P], I),
                ("EricGetHandleToCertificate", [ctypes.POINTER(U), ctypes.POINTER(U), S], I),
                ("EricCloseHandleToCertificate", [U], I),
                ("EricHoleFehlerText", [I, P], I),
                ("EricVersion", [P], I),
                ("EricMakeElsterStnr", [S, S, S, P], I),
                ("EricPruefeSteuernummer", [S], I),
                ("EricHoleFinanzamtsdaten", [S, P], I),
                ("EricEntladePlugins", [], I),
                ("EricBeende", [], I)):
            f = getattr(a, name)
            f.argtypes, f.restype = args, res
        code = a.EricInitialisiere(str(plugins).encode(), str(log_dir).encode())
        if code != ERIC_OK:
            raise SystemExit(f"EricInitialisiere failed with {code}")

    def buffer_call(self, fn, *args):
        buf = self.api.EricRueckgabepufferErzeugen()
        try:
            code = fn(*args, buf)
            return code, (self.api.EricRueckgabepufferInhalt(buf) or b"").decode("utf-8", "replace")
        finally:
            self.api.EricRueckgabepufferFreigeben(buf)

    def error_text(self, code):
        return self.buffer_call(self.api.EricHoleFehlerText, code)[1]

    def process(self, xml, datenart_version, flags, certificate=None, pin=None, pdf=None):
        result, server = self.api.EricRueckgabepufferErzeugen(), self.api.EricRueckgabepufferErzeugen()
        handle, pin_support = ctypes.c_uint32(0), ctypes.c_uint32(0)
        crypto = druck = None
        try:
            if certificate is not None:
                code = self.api.EricGetHandleToCertificate(ctypes.byref(handle), ctypes.byref(pin_support),
                                                           str(certificate).encode())
                if code != ERIC_OK:
                    raise SystemExit(f"the certificate could not be opened: {code} {self.error_text(code)}")
                crypto = VerschluesselungsParameter(3, handle.value, pin.encode())
            if pdf is not None:
                druck = DruckParameter(4, 0, 0, str(pdf).encode(), None, None, None)
                flags |= ERIC_DRUCKE
            code = self.api.EricBearbeiteVorgang(xml.encode("utf-8"), datenart_version.encode(), flags,
                                                 ctypes.byref(druck) if druck else None,
                                                 ctypes.byref(crypto) if crypto else None, result, server)
            answer = (self.api.EricRueckgabepufferInhalt(result) or b"").decode("utf-8", "replace")
            reply = (self.api.EricRueckgabepufferInhalt(server) or b"").decode("utf-8", "replace")
            return code, (self.error_text(code) if code else ""), answer, reply
        finally:
            if crypto is not None:
                crypto.pin = None                       # drop the reference to the PIN at once
            if handle.value:
                self.api.EricCloseHandleToCertificate(handle)
            self.api.EricRueckgabepufferFreigeben(result)
            self.api.EricRueckgabepufferFreigeben(server)

    def close(self):
        self.api.EricEntladePlugins()
        self.api.EricBeende()


def outcome(code):
    """How a validation ended, in the terms of ericapi.h."""
    if code == ERIC_OK:
        return "valid: no errors, no hints"
    if code == ERIC_GLOBAL_HINWEISE:
        return "valid: hints only (see above)"
    if code == ERIC_GLOBAL_PRUEF_FEHLER:
        return "not valid: plausibility errors (see above)"
    if code == ERIC_IO_TESTHERSTELLERID_GESPERRT:
        return "not checked: ERiC needs the company's own HerstellerID"
    return "not checked: ERiC stopped before the plausibility rules"


def info(eric, xbrl, s):
    st13, _, taxonomy = instance_facts(xbrl)
    _, versions = eric.buffer_call(eric.api.EricVersion)
    plugin = f"libcheckbilanz_{taxonomy.replace('.', '_')}"
    names = re.findall(r"<Name>([^<]+)</Name>\s*<Produktversion>([^<]+)<", versions)
    print("libraries: " + ", ".join(f"{n} {v.replace(', ', '.')}" for n, v in names))
    print(f"plugin for taxonomy {taxonomy}: {'loaded' if any(n.lower().startswith(plugin) for n, _ in names) else 'MISSING'}")
    code, fa = eric.buffer_call(eric.api.EricHoleFinanzamtsdaten, st13[:4].encode())
    name = re.search(r"<Name>([^<]+)</Name>", fa)
    print(f"Bundesfinanzamtsnummer {st13[:4]}: " + (f"Finanzamt {name.group(1)}" if code == ERIC_OK and name
                                                   else f"{code} {eric.error_text(code)}"))
    code = eric.api.EricPruefeSteuernummer(st13.encode())
    print(f"Steuernummer {st13} in the file: " + ("valid" if code == ERIC_OK else f"{code} {eric.error_text(code)}"))
    if s.get("steuernummer"):
        code, made = eric.buffer_call(eric.api.EricMakeElsterStnr, s["steuernummer"].encode(), None, st13[:4].encode())
        same = "matches the file" if made == st13 else "DIFFERS from the file"
        print(f"ERiC's conversion of {s['steuernummer']}: " + (f"{made}, {same}" if code == ERIC_OK
                                                                else f"{code} {eric.error_text(code)}"))
        return 0 if code == ERIC_OK and made == st13 else 1
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["envelope", "info", "validate", "send"])
    p.add_argument("xbrl")
    p.add_argument("--hersteller-id", help="the company's own HerstellerID (5 digits)")
    p.add_argument("--eric", help="the ERiC folder that holds lib/ (default: $ERIC_HOME)")
    p.add_argument("--stammdaten", help="the company's Stammdaten CSV (required except for info)")
    p.add_argument("--certificate", help="the ELSTER certificate (.pfx) for sending")
    p.add_argument("--production", action="store_true", help="a real filing: no Testmerker")
    p.add_argument("--i-mean-it", action="store_true", help="required for send")
    p.add_argument("--out", help="envelope: where to write it (default: beside the .xbrl)")
    args = p.parse_args(argv)
    xbrl = Path(args.xbrl).read_text(encoding="utf-8")
    _, _, taxonomy = instance_facts(xbrl)
    doc = None
    if args.action != "info":
        doc = envelope(xbrl, args.hersteller_id, args.production, lieferant=datenlieferant(stammdaten(args.stammdaten)))
    if args.action == "envelope":
        out = Path(args.out or Path(args.xbrl).with_suffix(".elster.xml"))
        out.write_text(doc, encoding="utf-8")
        print(f"wrote {out} ({'production' if args.production else 'test, Testmerker ' + TESTMERKER})")
        return 0
    if args.action == "send":
        if not (args.certificate and Path(args.certificate).is_file() and args.i_mean_it):
            print("send needs --certificate <file.pfx> that exists and --i-mean-it: nothing was done")
            return 2
    folder = eric_dir(args.eric)
    if library_path(folder) is None:
        where = folder / "lib" if folder else "nowhere: neither --eric nor $ERIC_HOME is set"
        print(f"no ERiC library in {where} (--eric <dir with lib/libericapi.dylib> or ERIC_HOME): nothing was done")
        return 2
    log_dir = Path(tempfile.mkdtemp(prefix="eric-log-"))
    eric = Eric(folder, log_dir)
    try:
        if args.action == "info":
            return info(eric, xbrl, stammdaten(args.stammdaten) if args.stammdaten else {})
        if args.action == "validate":
            code, text, answer, _ = eric.process(doc, f"Bilanz_{taxonomy}", ERIC_VALIDIERE | ERIC_PRUEFE_HINWEISE)
        else:
            pin = getpass.getpass("PIN of the certificate (not shown, not stored): ")
            try:
                code, text, answer, reply = eric.process(doc, f"Bilanz_{taxonomy}", ERIC_VALIDIERE | ERIC_SENDE,
                                                         certificate=args.certificate, pin=pin)
            finally:
                pin = None
            print(reply)
        print(answer)
        print(f"ERiC: {code} {text}".strip())
        if args.action == "validate":
            print(outcome(code))
        print(f"ERiC's log: {log_dir / 'eric.log'}")
        return 0 if code in (ERIC_OK, ERIC_GLOBAL_HINWEISE) else 1
    finally:
        eric.close()


if __name__ == "__main__":
    sys.exit(main())
