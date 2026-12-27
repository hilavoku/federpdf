# FederPDF-Testsuite: startet den gebauten Server und prueft die API
# end-to-end (Signaturen, Text, Formen, Markieren, OCR, KI, Bilder, Undo,
# Speichern, Druck). Sie erzeugt eigene Wegwerf-Signaturen und Fixtures —
# Nutzerdaten werden nie angefasst.
#
# Ausfuehrung:   py -3.14 tests/pdfwerkstatt_test.py
#   (erwartet die installierte App unter dem Standardpfad; abweichend:
#    PW_EXE=C:\Pfad\zu\FederPDFServer.exe py -3.14 tests/pdfwerkstatt_test.py)
# Benoetigt: requests, pymupdf, pillow  (pip install requests pymupdf pillow)
import os
import shutil
import subprocess
import tempfile
import time
import sys
import urllib.parse

import requests

EXE = os.environ.get("PW_EXE", r"C:\Anwendungen\FederPDF\server\FederPDFServer.exe")
DEMO = os.path.join(os.path.dirname(EXE), "demo", "demo.pdf")
PORT = 8515
BASE = f"http://127.0.0.1:{PORT}"
TMPD = tempfile.gettempdir()
FIXDIR = os.path.join(TMPD, "pw_test_fixtures")

failures = []


def check(name, cond, detail=""):
    print(("PASS" if cond else "FAIL") + f": {name}" + (f" [{detail}]" if detail and not cond else ""))
    if not cond:
        failures.append(name)


# Isolation: frisches Demo-Dokument erzwingen (alte User-Reste weg)
if os.path.isfile(DEMO):
    os.remove(DEMO)

srv = subprocess.Popen([EXE, "--port", str(PORT)], creationflags=subprocess.CREATE_NO_WINDOW)
try:
    for _ in range(60):
        time.sleep(0.5)
        try:
            if requests.get(BASE + "/api/health", timeout=2).json().get("ok"):
                break
        except Exception:
            pass
    else:
        print("FAIL: Server startet nicht")
        sys.exit(1)
    check("Server hochgefahren", True)

    # Über-Dialog (Klick auf Logo/FederPDF): Versions-Endpunkt + Logo-Route
    v = requests.get(BASE + "/api/version", timeout=5).json()
    check("Versions-Endpunkt", v.get("name") == "FederPDF" and len(v.get("version", "")) >= 5 and bool(v.get("pymupdf")), str(v))
    r = requests.get(BASE + "/logo.png", timeout=5)
    check("Logo fuer Über-Dialog", r.status_code == 200 and r.headers.get("content-type") == "image/png")

    d = requests.get(BASE + "/api/demo", timeout=15).json()
    did = d["id"]
    check("Demo offen", d["pages"] == 3 and len(d["toc"]) == 4)

    # Eigene Wegwerf-Signatur anlegen (Nutzer-Signaturen werden NIE angefasst)
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", (300, 100), (20, 60, 160, 255)).save(buf, "PNG")
    r = requests.post(f"{BASE}/api/signature/upload",
                      files={"file": ("TestSig.png", buf.getvalue(), "image/png")},
                      data={"remove_bg": "0"}, timeout=10).json()
    check("Test-Signatur hochgeladen", r.get("ok"), str(r))
    ts1 = r["file"]

    sigs = requests.get(BASE + "/api/signatures", timeout=5).json()
    check("Signatur gelistet", any(s["file"] == ts1 for s in sigs), str(len(sigs)))

    # Signatur als Annotation (beweglich)
    r = requests.post(f"{BASE}/api/stamp/{did}", data={
        "page": "0", "x": "100", "y": "100", "width": "140", "fname": ts1}, timeout=10).json()
    check("Stempel-Annot angelegt", r.get("ok") and r.get("xref", 0) > 0, str(r))
    sig_xref = r.get("xref")
    annots = requests.get(f"{BASE}/api/annots/{did}/0", timeout=10).json()
    sig = next((a for a in annots if a["xref"] == sig_xref), None)
    check("Stempel gelistet als sign", sig is not None and sig["type"] == "sign", str(annots))
    r = requests.post(f"{BASE}/api/annot/move/{did}", data={
        "page": "0", "xref": str(sig_xref), "rect": "[300,200,440,260]"}, timeout=10).json()
    annots = requests.get(f"{BASE}/api/annots/{did}/0", timeout=10).json()
    sig2 = next((a for a in annots if a["xref"] == sig_xref), None)
    check("Stempel verschoben", r.get("ok") and sig2 and abs(sig2["rect"][0] - 300) < 1, str(sig2))

    # Signatur umbenennen -> Verweis in gesetzter Annotation muss mitziehen
    r = requests.post(f"{BASE}/api/signature/rename", data={
        "old": ts1, "new": "TestSig Umbenannt"}, timeout=10).json()
    check("Signatur umbenannt", r.get("ok") and r.get("file") == "TestSig Umbenannt.png", str(r))
    ts2 = r["file"]
    annots = requests.get(f"{BASE}/api/annots/{did}/0", timeout=10).json()
    sig3 = next((a for a in annots if a["xref"] == sig_xref), None)
    check("Stempel-Verweis mitumbenannt", sig3 and sig3.get("file") == ts2, str(sig3))

    # Signatur loeschen -> Verweis geleert (Platzhalter), Datei weg
    r = requests.post(f"{BASE}/api/signature/delete", data={"fname": ts2}, timeout=10).json()
    sigs_after = requests.get(f"{BASE}/api/signatures", timeout=5).json()
    annots = requests.get(f"{BASE}/api/annots/{did}/0", timeout=10).json()
    sig4 = next((a for a in annots if a["xref"] == sig_xref), None)
    check("Signatur geloescht + Verweis geleert",
          r.get("ok") and not any(s["file"] == ts2 for s in sigs_after)
          and sig4 and sig4.get("file") == "", str(sig4))

    # Freitext-Annotation mit Font/Stil/Groesse
    r = requests.post(f"{BASE}/api/annot/text/{did}", data={
        "page": "0", "rect": "[100,300,300,330]", "text": "Bemerkung in Fett",
        "size": "14", "font": "hebo", "color": "0.1,0.1,0.6"}, timeout=10).json()
    check("Freitext angelegt", r.get("ok") and r.get("xref", 0) > 0, str(r))
    txt_xref = r.get("xref")
    annots = requests.get(f"{BASE}/api/annots/{did}/0", timeout=10).json()
    txt = next((a for a in annots if a["xref"] == txt_xref), None)
    check("Freitext-Eigenschaften", txt and txt["font"] == "hebo" and txt["size"] == 14 and "Bemerkung" in txt["text"], str(txt))
    # Text aendern (re-create mit xref)
    r = requests.post(f"{BASE}/api/annot/text/{did}", data={
        "page": "0", "rect": "[100,300,300,330]", "text": "Geaendert kursiv",
        "size": "12", "font": "tiit", "color": "1,0,0", "xref": str(txt_xref)}, timeout=10).json()
    annots = requests.get(f"{BASE}/api/annots/{did}/0", timeout=10).json()
    txt2 = next((a for a in annots if a["xref"] == r.get("xref")), None)
    check("Freitext geaendert (neu erzeugt)", txt2 and "Geaendert" in txt2["text"] and txt2["font"] == "tiit", str(txt2))

    # Freitext verschieben - Position muss BLEIBEN (Regressionsbug: sprang zurueck)
    ft_xref = txt2["xref"]
    r = requests.post(f"{BASE}/api/annot/move/{did}", data={
        "page": "0", "xref": str(ft_xref), "rect": "[400,500,600,535]"}, timeout=10).json()
    annots = requests.get(f"{BASE}/api/annots/{did}/0", timeout=10).json()
    txt3 = next((a for a in annots if a["xref"] == ft_xref), None)
    check("Freitext verschoben und geblieben", r.get("ok") and txt3 and abs(txt3["rect"][0] - 400) < 1, str(txt3))

    # Formularfeld mit Rect (fuer Eingabe direkt aufs Papier)
    fields = requests.get(f"{BASE}/api/fields/{did}", timeout=10).json()
    vor = next((f for f in fields if f["name"] == "Vorname"), None)
    check("Feld mit Position", vor is not None and len(vor.get("rect", [])) == 4, str(vor))
    requests.post(f"{BASE}/api/field/{did}", data={"page": "2", "name": "Vorname", "value": "Guido"}, timeout=10)
    fields = requests.get(f"{BASE}/api/fields/{did}", timeout=10).json()
    check("Feld gesetzt", next((f for f in fields if f["name"] == "Vorname"), {}).get("value") == "Guido")

    # ---------- Rueckgaengig (vor dem Seitenloeschen: Formularfelder liegen auf Seite 3) ----------
    r = requests.post(f"{BASE}/api/annot/text/{did}", data={
        "page": "0", "rect": "[80,80,240,110]", "text": "UndoProbe", "size": "12",
        "font": "helv", "color": "0,0,0"}, timeout=10).json()
    ux = r["xref"]
    u = requests.post(f"{BASE}/api/undo/{did}", timeout=10).json()
    annots = requests.get(f"{BASE}/api/annots/{did}/0", timeout=10).json()
    check("Undo: Text entfernt", u.get("undone") and not any(a["xref"] == ux for a in annots), str(u))

    # Eigene Wegwerf-Signatur fuer Undo-Stempel
    buf = io.BytesIO()
    Image.new("RGBA", (300, 100), (160, 20, 60, 255)).save(buf, "PNG")
    r = requests.post(f"{BASE}/api/signature/upload",
                      files={"file": ("UndoSig.png", buf.getvalue(), "image/png")},
                      data={"remove_bg": "0"}, timeout=10).json()
    usig = r["file"]
    r = requests.post(f"{BASE}/api/stamp/{did}", data={
        "page": "0", "x": "500", "y": "600", "width": "120", "fname": usig}, timeout=10).json()
    s3 = r["xref"]
    orig = r["rect"]
    requests.post(f"{BASE}/api/annot/move/{did}", data={
        "page": "0", "xref": str(s3), "rect": "[50,50,190,110]"}, timeout=10)
    u = requests.post(f"{BASE}/api/undo/{did}", timeout=10).json()
    annots = requests.get(f"{BASE}/api/annots/{did}/0", timeout=10).json()
    s3b = next((a for a in annots if a["xref"] == s3), None)
    check("Undo: Verschieben zurueck", u.get("undone") and s3b and abs(s3b["rect"][0] - orig[0]) < 1, str(s3b))

    requests.post(f"{BASE}/api/field/{did}", data={"page": "2", "name": "Nachname", "value": "Temp"}, timeout=10)
    u = requests.post(f"{BASE}/api/undo/{did}", timeout=10).json()
    fields = requests.get(f"{BASE}/api/fields/{did}", timeout=10).json()
    nach = next((f for f in fields if f["name"] == "Nachname"), {})
    check("Undo: Feld zurueck", nach.get("value") == "", str(nach))

    # --- Speichern unter ---
    ziel = os.path.join(TMPD, "pw_test_saveas.pdf")
    if os.path.isfile(ziel):
        os.remove(ziel)
    r = requests.get(f"{BASE}/api/saveas/{did}", params={"path": ziel}, timeout=15)
    check("Speichern unter: Kopie erzeugt", r.ok and os.path.isfile(ziel) and os.path.getsize(ziel) > 1000,
          f"status={r.status_code}")
    curj = requests.get(f"{BASE}/api/current", timeout=5).json()
    check("Speichern unter: neue Datei ist Arbeitsdokument", curj.get("name") == "pw_test_saveas.pdf", str(curj.get("name")))
    ann_sofort = requests.get(f"{BASE}/api/annots/{did}/0", timeout=5).json()
    check("Speichern unter: Annotationen bleiben greifbar", any(a["type"] == "sign" for a in ann_sofort),
          str(len(ann_sofort)))

    # --- Passwortgeschtzte Signatur: verschluesselt gespeichert, stampbar ---
    buf2 = io.BytesIO()
    Image.new("RGBA", (200, 80), (160, 30, 30, 255)).save(buf2, "PNG")
    r = requests.post(f"{BASE}/api/signature/upload",
                      files={"file": ("PwSig.png", buf2.getvalue(), "image/png")},
                      data={"remove_bg": "0", "password": "geheim"}, timeout=10).json()
    pwfile = r.get("file", "")
    check("Geschuetzte Signatur als .pwdsig", r.get("ok") and pwfile.endswith(".pwdsig"), str(r))
    sigdir = os.path.join(os.path.dirname(EXE), "signatures")
    inhalt = open(os.path.join(sigdir, pwfile), "rb").read()
    check("Datei verschluesselt (kein Klartext-PNG)", b"\x89PNG" not in inhalt and b"token" in inhalt)
    r = requests.post(f"{BASE}/api/stamp/{did}", data={"page": "0", "x": "100", "y": "400",
                      "width": "120", "fname": pwfile}, timeout=10)
    check("Stempeln mit (frisch entsperrter) Pw-Sig", r.ok and r.json().get("xref", 0) > 0, str(r.status_code))
    pwx = r.json().get("xref")

    # --- Drehen 90 Grad + Undo ---
    an0 = next(a for a in requests.get(f"{BASE}/api/annots/{did}/0", timeout=5).json() if a["xref"] == pwx)
    r = requests.post(f"{BASE}/api/annot/rotate/{did}", data={"page": "0", "xref": str(pwx), "delta": "90"}, timeout=10)
    an1 = next((a for a in requests.get(f"{BASE}/api/annots/{did}/0", timeout=5).json() if a["xref"] == pwx), None)
    check("Signatur gedreht (Breite/Hoehe getauscht, rot=90)",
          r.ok and an1 and an1.get("rot") == 90 and abs((an1["rect"][3]-an1["rect"][1]) - (an0["rect"][2]-an0["rect"][0])) < 1,
          str(an1))
    u = requests.post(f"{BASE}/api/undo/{did}", timeout=10).json()
    an2 = next((a for a in requests.get(f"{BASE}/api/annots/{did}/0", timeout=5).json() if a["xref"] == pwx), None)
    check("Undo: Drehung zurueck", u.get("undone") and an2 and an2.get("rot") == 0, str(an2))

    # --- Freier Winkel (Zielwert) + gedrehtes Vorschaubild ---
    import math as _m
    r = requests.post(f"{BASE}/api/annot/rotate/{did}", data={"page": "0", "xref": str(pwx), "to": "37.5"}, timeout=10)
    an3 = next((a for a in requests.get(f"{BASE}/api/annots/{did}/0", timeout=5).json() if a["xref"] == pwx), None)
    # erwartete Huelle: Bild 200x80 um 37.5 Grad -> (200*c+80*s, 200*s+80*c)
    c, s = _m.cos(_m.radians(37.5)), _m.sin(_m.radians(37.5))
    erw = (200 * c + 80 * s) / (200 * s + 80 * c)      # Breite/Hoehe-Verhaeltnis
    ist = (an3["rect"][2] - an3["rect"][0]) / (an3["rect"][3] - an3["rect"][1]) if an3 else 0
    check("Freier Winkel 37.5 (rot + Huellen-Verhaeltnis)",
          r.ok and an3 and abs(an3["rot"] - 37.5) < 0.01 and abs(ist - erw) < 0.05, f"rot={an3 and an3['rot']} vh={ist:.2f}/{erw:.2f}")
    r = requests.get(f"{BASE}/api/signature/file/PwSig.pwdsig?rot=37.5", timeout=10)
    check("Gedrehtes Vorschaubild lieferbar", r.ok and r.content[:4] == b"\x89PNG", str(r.status_code))
    u = requests.post(f"{BASE}/api/undo/{did}", timeout=10).json()
    an4 = next((a for a in requests.get(f"{BASE}/api/annots/{did}/0", timeout=5).json() if a["xref"] == pwx), None)
    check("Undo: freier Winkel zurueck", u.get("undone") and an4 and an4.get("rot") == 0, str(an4 and an4.get("rot")))

    # --- Einbrennen (flatten): Annotationen weg, Formularfelder bleiben ---
    r = requests.post(f"{BASE}/api/save/{did}?flatten=1", timeout=20).json()
    check("Einbrennen-Speichern ok", r.get("ok") and r.get("flattened"), str(r))
    annots_flach = requests.get(f"{BASE}/api/annots/{did}/0", timeout=5).json()
    check("Nach Einbrennen keine beweglichen Objekte", not annots_flach, str(len(annots_flach)))
    flds = requests.get(f"{BASE}/api/fields/{did}", timeout=5).json()
    check("Formularfelder ueberleben Einbrennen", any(f["name"] == "Vorname" for f in flds), str(len(flds)))

    # --- Speichern unter MIT Einbrennen ---
    ziel2 = os.path.join(TMPD, "pw_test_saveas_burn.pdf")
    if os.path.isfile(ziel2):
        os.remove(ziel2)
    r = requests.post(f"{BASE}/api/stamp/{did}", data={"page": "0", "x": "150", "y": "500",
                      "width": "100", "fname": pwfile}, timeout=10)
    check("Stempel vor Speichern-unter gesetzt", r.ok, str(r.status_code))
    r = requests.get(f"{BASE}/api/saveas/{did}", params={"path": ziel2, "flatten": 1}, timeout=20).json()
    check("Speichern unter mit Einbrennen", r.get("ok") and r.get("flattened") and os.path.isfile(ziel2), str(r))
    check("Speichern-unter-Einbrennen: keine beweglichen Objekte",
          not requests.get(f"{BASE}/api/annots/{did}/0", timeout=5).json())

    # --- Originaltext editieren (echter Text, kein Bild) ---
    import json as _json
    alter = "FederPDF Demo-Dokument"
    zeilen0 = requests.get(f"{BASE}/api/text/{did}/0", timeout=5).json()["lines"]
    zeile = next((l for l in zeilen0 if alter in l["t"]), None)
    r = requests.get(f"{BASE}/api/textspan/{did}/0",
                     params={"x0": zeile["x0"], "y0": zeile["y0"], "x1": zeile["x1"], "y1": zeile["y1"]},
                     timeout=5).json()
    check("Textspanne erkannt (Groesse/Farbe)", abs(r.get("size", 0) - 18) < 3 and r.get("color") == [0, 0, 0], str(r))
    r = requests.post(f"{BASE}/api/text/replace/{did}", data={
        "page": "0", "rect": _json.dumps([zeile["x0"], zeile["y0"], zeile["x1"], zeile["y1"]]),
        "text": "FederPDF Demo GEANDERT"}, timeout=15)
    check("Originaltext ersetzt", r.ok and r.json().get("size", 0) > 10, str(r.status_code))
    t0 = requests.get(f"{BASE}/api/text/{did}/0", timeout=5).json()["lines"]
    check("Neuer Text im Seiteninhalt", any("GEANDERT" in l["t"] for l in t0), str(t0[:2]))
    check("Alter Text weg", not any(alter in l["t"] for l in t0))
    u = requests.post(f"{BASE}/api/undo/{did}", timeout=15).json()
    t0 = requests.get(f"{BASE}/api/text/{did}/0", timeout=5).json()["lines"]
    check("Undo: Originaltext zurueck",
          u.get("undone") and any(alter in l["t"] for l in t0) and not any("GEANDERT" in l["t"] for l in t0))

    # Seite loeschen
    r = requests.post(f"{BASE}/api/deletepage/{did}", data={"page": "2"}, timeout=10).json()
    check("Seite geloescht", r.get("ok") and r.get("pages") == 2, str(r))

    # Druckansicht (enthaelt eingebettete Seitenbilder)
    pr = requests.get(f"{BASE}/api/print/{did}", timeout=60)
    check("Druckansicht erzeugt", pr.status_code == 200 and "data:image/png;base64" in pr.text)

    save = requests.post(f"{BASE}/api/save/{did}", timeout=15).json()
    check("Speichern", save.get("ok", False))

    # ---------- v0.18: Markierungen, Formen, OCR, KI, Dokument-Schriften ----------
    # Frisches Demo als eigenes Arbeitsdokument: die v0.18-Checks duerfen den
    # obigen Ablauf (Drehen, Einbrennen, Ersetzen) nicht beeinflussen und umgekehrt.
    vdid = requests.get(BASE + "/api/demo", timeout=15).json()["id"]
    # Woerter-Quads: duennes waagerechtes Band genau auf die Zeilenmitte gelegt
    t0 = requests.get(f"{BASE}/api/text/{vdid}/0", timeout=10).json()
    zl = next((l for l in t0["lines"] if "Markiere mich" in l["t"]), None)
    ym = round((zl["y0"] + zl["y1"]) / 2, 1) if zl else 116.0
    q = requests.get(f"{BASE}/api/textquads/{vdid}/0",
                     params={"x0": 70, "y0": ym, "x1": 300, "y1": ym + 0.3}, timeout=10).json()
    check("Textquads: duennes Band erfasst Woerter", len(q.get("quads", [])) >= 3 and "Markiere" in q.get("text", ""), str(q)[:90])
    quads = str(q["quads"])
    r = requests.post(f"{BASE}/api/annot/markup/{vdid}", data={
        "page": "0", "art": "h", "quads": quads, "farbe": "FFD300",
        "deckkraft": "45", "staerke": "1"}, timeout=10).json()
    mk_x = r.get("xref", 0)
    check("Marker angelegt", r.get("ok") and mk_x > 0, str(r))
    r = requests.post(f"{BASE}/api/annot/markup/{vdid}", data={
        "page": "0", "art": "u", "quads": quads, "farbe": "0000FF",
        "deckkraft": "100", "staerke": "2.5"}, timeout=10).json()
    un_x = r.get("xref", 0)
    check("Unterstreichen angelegt", r.get("ok") and un_x > 0, str(r))
    annots = requests.get(f"{BASE}/api/annots/{vdid}/0", timeout=10).json()
    subs = sorted(a["sub"] for a in annots if a["type"] == "markup")
    check("Markierungen gelistet (h+u)", subs == ["h", "u"], str(subs))
    mke = next((a for a in annots if a.get("xref") == mk_x), {})
    check("Marker-Stil lesbar", mke.get("farbe") == "FFD300" and abs(mke.get("deckkraft", 0) - 45) < 1, str(mke)[:90])

    # Formen: Rechteck, Pfeil, Tinte
    r = requests.post(f"{BASE}/api/annot/shape/{vdid}", data={
        "page": "0", "typ": "rect", "rect": "[100,380,220,440]", "punkte": "[]",
        "breite": "2.5", "farbe": "E0242F", "fuellung": "FFFF00", "deckkraft": "100"}, timeout=10).json()
    rect_x = r.get("xref", 0)
    check("Rechteck angelegt", r.get("ok") and rect_x > 0, str(r))
    r = requests.post(f"{BASE}/api/annot/shape/{vdid}", data={
        "page": "0", "typ": "arrow", "rect": "[0,0,0,0]", "punkte": "[[100,470],[260,500]]",
        "breite": "2", "farbe": "0B6EC9"}, timeout=10).json()
    arr_x = r.get("xref", 0)
    check("Pfeil angelegt", r.get("ok") and arr_x > 0, str(r))
    r = requests.post(f"{BASE}/api/annot/shape/{vdid}", data={
        "page": "0", "typ": "ink", "rect": "[0,0,0,0]",
        "punkte": "[[[100,560],[140,575],[180,550]]]", "breite": "3", "farbe": "000000"}, timeout=10).json()
    ink_x = r.get("xref", 0)
    check("Tinte angelegt", r.get("ok") and ink_x > 0, str(r))
    annots = requests.get(f"{BASE}/api/annots/{vdid}/0", timeout=10).json()
    fsubs = sorted(a["sub"] for a in annots if a["type"] == "shape")
    check("Formen gelistet (rect/arrow/ink)", fsubs == ["arrow", "ink", "rect"], str(fsubs))

    # Form verschieben+skalieren (shapemove)
    alt_rect = next(a["rect"] for a in annots if a.get("xref") == rect_x)
    neu_rect = [alt_rect[0] + 40, alt_rect[1] + 30, alt_rect[2] + 60, alt_rect[3] + 40]
    r = requests.post(f"{BASE}/api/annot/shapemove/{vdid}", data={
        "page": "0", "xref": str(rect_x), "alt": str(alt_rect), "neu": str(neu_rect)}, timeout=10).json()
    annots = requests.get(f"{BASE}/api/annots/{vdid}/0", timeout=10).json()
    neu_gelesen = next((a["rect"] for a in annots if a.get("xref") == rect_x), None)
    check("Form verschoben+skaliert", r.get("ok") and neu_gelesen and abs(neu_gelesen[0] - neu_rect[0]) < 1.5,
          f"{neu_gelesen}")
    # Pfeil: Move synkt NM-Punkte, Flip (gespiegelter Zug) + Undo, gefuellte Spitze (/IC)
    arr_alt = next(a["rect"] for a in annots if a.get("xref") == arr_x)
    arr_punkte_vor = next(a["punkte"] for a in annots if a.get("xref") == arr_x)
    arr_neu = [arr_alt[0] + 25, arr_alt[1] + 20, arr_alt[2] + 25, arr_alt[3] + 20]   # reine Verschiebung
    requests.post(f"{BASE}/api/annot/shapemove/{vdid}", data={
        "page": "0", "xref": str(arr_x), "alt": str(arr_alt), "neu": str(arr_neu)}, timeout=10)
    annots = requests.get(f"{BASE}/api/annots/{vdid}/0", timeout=10).json()
    arr_np = next((a["punkte"] for a in annots if a.get("xref") == arr_x), None)
    check("Pfeil-Move: NM-Punkte nachgezogen", arr_np and abs(arr_np[0][0] - (arr_punkte_vor[0][0] + 25)) < 1.5, str(arr_np))
    flip_neu = [arr_neu[2] - 20, arr_neu[3] - 20, arr_neu[0] + 20, arr_neu[1] + 20]   # gespiegelt: x1<x0, y1<y0
    requests.post(f"{BASE}/api/annot/shapemove/{vdid}", data={
        "page": "0", "xref": str(arr_x), "alt": str(arr_neu), "neu": str(flip_neu)}, timeout=10)
    annots = requests.get(f"{BASE}/api/annots/{vdid}/0", timeout=10).json()
    arr_fp = next((a["punkte"] for a in annots if a.get("xref") == arr_x), None)
    check("Pfeil-Flip: Spitze folgt dem Griff", bool(arr_fp) and arr_fp[1][0] < arr_fp[0][0] and arr_fp[1][1] < arr_fp[0][1], str(arr_fp))
    requests.post(f"{BASE}/api/undo/{vdid}", timeout=10)
    annots = requests.get(f"{BASE}/api/annots/{vdid}/0", timeout=10).json()
    arr_up = next((a for a in annots if a.get("xref") == arr_x), None)
    check("Pfeil-Flip-Undo: Punkte zurueck, Rect normal",
          bool(arr_up) and abs(arr_up["punkte"][1][0] - arr_np[1][0]) < 1 and abs(arr_up["punkte"][1][1] - arr_np[1][1]) < 1
          and arr_up["rect"][2] > arr_up["rect"][0], str(arr_up)[:120])
    pdf_bytes = requests.get(f"{BASE}/api/download/{vdid}", timeout=15).content
    check("Pfeilspitze gefuellt im PDF (/LE + /IC)", b"/ClosedArrow" in pdf_bytes and b"/IC" in pdf_bytes)
    # Stil aendern
    r = requests.post(f"{BASE}/api/annot/style/{vdid}", data={
        "page": "0", "xref": str(rect_x), "farbe": "00AA00", "breite": "4"}, timeout=10).json()
    annots = requests.get(f"{BASE}/api/annots/{vdid}/0", timeout=10).json()
    gestylt = next((a for a in annots if a.get("xref") == rect_x), {})
    check("Form-Stil geaendert", r.get("ok") and gestylt.get("farbe") == "00AA00" and abs(gestylt.get("breite", 0) - 4) < 0.1, str(gestylt)[:90])
    # Loeschen + Undo legt wieder an
    requests.post(f"{BASE}/api/annot/delete/{vdid}", data={"page": "0", "xref": str(ink_x)}, timeout=10)
    annots = requests.get(f"{BASE}/api/annots/{vdid}/0", timeout=10).json()
    check("Tinte geloescht", not any(a.get("xref") == ink_x for a in annots))
    u = requests.post(f"{BASE}/api/undo/{vdid}", timeout=10).json()
    annots = requests.get(f"{BASE}/api/annots/{vdid}/0", timeout=10).json()
    check("Undo: Tinte wieder da", u.get("undone") and any(a["type"] == "shape" and a["sub"] == "ink" for a in annots))

    # OCR: Scan-PDF (Bildseite ohne Text) oeffnen, erkennen, durchsuchbar machen.
    # Fixtures erzeugt der Test selbst: Bildseite (fuer OCR) + Arial eingebettet.
    import pymupdf
    from PIL import ImageDraw, ImageFont
    os.makedirs(FIXDIR, exist_ok=True)
    scan_pfad = os.path.join(FIXDIR, "pw_test_scan.pdf")
    img = Image.new("RGB", (1240, 1754), "white")
    dr = ImageDraw.Draw(img)
    try:
        fnt = ImageFont.truetype("arial.ttf", 52)
    except Exception:
        fnt = ImageFont.load_default()
    for i in range(12):
        dr.text((100, 120 + i * 110), f"Beispieltext Zeile {i + 1}", fill="black", font=fnt)
    img_pfad = os.path.join(FIXDIR, "pw_test_scan.png")
    img.save(img_pfad)
    sdoc = pymupdf.open()
    spg = sdoc.new_page(width=595, height=842)
    spg.insert_image(spg.rect, filename=img_pfad)
    sdoc.save(scan_pfad)
    scan = requests.get(BASE + "/api/open",
                        params={"q": scan_pfad}, timeout=20).json()
    sdid = scan["id"]
    oi = requests.get(f"{BASE}/api/ocr/info/{sdid}", timeout=10).json()
    check("OCR-Info: Scan ohne Text", oi.get("seiten_ohne_text") == [0] and "deu" in oi.get("tessdata", []), str(oi)[:90])
    r = requests.post(f"{BASE}/api/ocr/{sdid}", data={"page": "0", "lang": "deu+eng", "dpi": "300"}, timeout=120).json()
    check("OCR-Seite ausgefuehrt", r.get("ok") and not r.get("skip") and r.get("zeilen", 0) >= 10, str(r))
    s = requests.get(f"{BASE}/api/search/{sdid}", params={"q": "Beispieltext"}, timeout=10).json()
    check("OCR: Scan danach durchsuchbar", len(s.get("hits", [])) >= 5, str(len(s.get("hits", []))))
    r = requests.post(f"{BASE}/api/ocr/{sdid}", data={"page": "0", "lang": "deu+eng"}, timeout=30).json()
    check("OCR: Seite mit Text wird uebersprungen", r.get("ok") and r.get("skip"), str(r))

    # KI-Endpunkte: Validierung ohne Konfiguration
    r = requests.get(f"{BASE}/api/ai/models", params={"url": "", "key": "", "art": "openai"}, timeout=10)
    check("KI-Modelle: leere URL abgewiesen", r.status_code in (400, 502), str(r.status_code))
    r = requests.post(f"{BASE}/api/ai/chat", data={"mid": "gibtsnicht", "nachrichten": "[]"}, timeout=10)
    check("KI-Chat: unbekanntes Modell 404", r.status_code == 404, str(r.status_code))
    ft = requests.get(f"{BASE}/api/fulltext/{vdid}", timeout=10).json()
    check("Volltext mit Seitenmarkern", ft.get("zeichen", 0) > 100 and "--- Seite 1 ---" in ft.get("text", ""), str(ft.get("zeichen")))

    # Dokument-Schriften: Font-PDF mit eingebettetem Arial (Fixtures s.o.)
    font_pfad = os.path.join(FIXDIR, "pw_test_font.pdf")
    fdoc = pymupdf.open()
    fpg = fdoc.new_page(width=595, height=842)
    fpg.insert_font(fontname="Arial", fontfile=r"C:\Windows\Fonts\arial.ttf")
    fpg.insert_text((72, 100), "Schriftprobe mit eingebettetem Arial", fontname="Arial", fontsize=14)
    fpg.insert_text((72, 130), "Zweite Zeile fuer die Schriftprobe", fontname="Arial", fontsize=12)
    fdoc.save(font_pfad)
    fdok = requests.get(BASE + "/api/open",
                        params={"q": font_pfad}, timeout=20).json()
    fid = fdok["id"]
    fonts = requests.get(f"{BASE}/api/fonts/{fid}", timeout=10).json()
    arial = next((f for f in fonts if "Arial" in f.get("basefont", "") and f.get("nutzbar")), None)
    check("Eingebettete Schrift erkannt (Arial)", arial is not None, str(fonts)[:90])
    if arial:
        fr = requests.get(f"{BASE}/api/font/file/{fid}/{arial['xref']}", timeout=10)
        check("Schrift extrahierbar", fr.ok and len(fr.content) > 10000, f"{len(fr.content)} Bytes")
        kodierung = f"doc~{arial['xref']}~{arial['basefont']}"
        r = requests.post(f"{BASE}/api/annot/text/{fid}", data={
            "page": "0", "rect": "[100,200,330,230]", "text": "Arial Schriftprobe",
            "size": "14", "font": kodierung, "color": "0,0,0"}, timeout=10).json()
        annots = requests.get(f"{BASE}/api/annots/{fid}/0", timeout=10).json()
        tfa = next((a for a in annots if a["type"] == "text"), {})
        check("Text in Dokument-Schrift", r.get("ok") and tfa.get("font") == kodierung, str(tfa)[:90])

    # Original-Text loeschen (Redaction)
    lines1 = requests.get(f"{BASE}/api/text/{did}/1", timeout=10).json()["lines"]
    ziel = lines1[0]
    rects = [[round(ziel["x0"], 1), round(ziel["y0"], 1), round(ziel["x1"], 1), round(ziel["y1"], 1)]]
    r = requests.post(f"{BASE}/api/delete/{did}", data={"page": "1", "rects": str(rects)}, timeout=10).json()
    lines1b = requests.get(f"{BASE}/api/text/{did}/1", timeout=10).json()["lines"]
    check("Original-Text geloescht", r.get("ok") and not any(l["t"] == ziel["t"] for l in lines1b))

    # Suche
    s = requests.get(f"{BASE}/api/search/{did}", params={"q": "Beispieltext"}, timeout=10).json()
    check("Suche findet Treffer", len(s.get("hits", [])) >= 10, str(len(s.get("hits", []))))

    # Seite drehen (Rendermass soll getauscht werden)
    png_before = requests.get(f"{BASE}/api/page/{did}/0", timeout=15).content
    w_before = int.from_bytes(png_before[16:20], "big")
    h_before = int.from_bytes(png_before[20:24], "big")
    r = requests.post(f"{BASE}/api/rotate/{did}", data={"page": "0", "delta": "90"}, timeout=10).json()
    png_after = requests.get(f"{BASE}/api/page/{did}/0", timeout=15).content
    w_after = int.from_bytes(png_after[16:20], "big")
    h_after = int.from_bytes(png_after[20:24], "big")
    check("Seite gedreht (Format getauscht)", r.get("ok") and (w_before - h_before) * (w_after - h_after) < 0,
          f"{w_before}x{h_before} -> {w_after}x{h_after}")

    # --- Eingebettete Bilder: Skalieren + Drehen (v0.19.1) ---
    import pymupdf
    tdoc = pymupdf.open()
    tpg = tdoc.new_page(width=595, height=842)
    tpg.insert_text((72, 90), "Bildtest", fontsize=14)
    ibuf = io.BytesIO()
    Image.new("RGBA", (200, 140), (200, 30, 30, 255)).save(ibuf, "PNG")
    tpg.insert_image(pymupdf.Rect(80, 120, 280, 260), stream=ibuf.getvalue())
    tb = io.BytesIO()
    tdoc.save(tb)
    r = requests.post(f"{BASE}/api/upload", files={"file": ("pw_bild_test.pdf", tb.getvalue(), "application/pdf")},
                      timeout=15).json()
    check("Bild-Test-PDF hochgeladen", r.get("id"), str(r))
    bid = r["id"]
    ii = requests.get(f"{BASE}/api/imageinfo/{bid}/0", timeout=10).json()
    bild0 = ii["bilder"][0]
    check("Bildinfo: Platzierung+xref", bild0["bbox"] == [80.0, 120.0, 280.0, 260.0] and bild0["xref"] > 0, str(ii))
    r = requests.get(f"{BASE}/api/image/file/{bid}/0/{bild0['xref']}", timeout=10)
    check("Bildbytes: PNG mit Alpha", r.status_code == 200 and r.content[:4] == b"\x89PNG", str(r.status_code))
    r = requests.post(f"{BASE}/api/image/move/{bid}", data={
        "page": "0", "xref": str(bild0["xref"]), "alt": "[80,120,280,260]", "neu": "[80,120,180,190]"},
        timeout=10).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{bid}/0", timeout=10).json()
    check("Bild skaliert (100x70)", r.get("ok") and ii["bilder"][-1]["bbox"] == [80.0, 120.0, 180.0, 190.0],
          str(ii["bilder"][-1]))
    r = requests.post(f"{BASE}/api/image/rotate/{bid}", data={
        "page": "0", "xref": str(bild0["xref"]), "alt": "[80,120,180,190]", "winkel": "90"}, timeout=10).json()
    check("Bild gedreht: Ruegabe-Rect (Huelle 100x70 -> 70x100 um Mitte 130,155)", r.get("ok") and r.get("rect") == [95.0, 105.0, 165.0, 205.0], str(r))
    ii = requests.get(f"{BASE}/api/imageinfo/{bid}/0", timeout=10).json()
    check("Bild gedreht: Huelle in der Sitzung", ii["bilder"][-1]["bbox"] == [95.0, 105.0, 165.0, 205.0],
          str(ii["bilder"][-1]))
    u = requests.post(f"{BASE}/api/undo/{bid}", timeout=10).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{bid}/0", timeout=10).json()
    check("Undo: Rotation zurueck", u.get("undone") and ii["bilder"][-1]["bbox"] == [80.0, 120.0, 180.0, 190.0],
          str(ii["bilder"][-1]))
    u = requests.post(f"{BASE}/api/undo/{bid}", timeout=10).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{bid}/0", timeout=10).json()
    check("Undo: Skalierung zurueck", u.get("undone") and ii["bilder"][-1]["bbox"] == [80.0, 120.0, 280.0, 260.0],
          str(ii["bilder"][-1]))
    # Datei-Level-Beweis: 30° drehen, speichern, frisch oeffnen (Huelle 243.2x221.2 um 180,190)
    r = requests.post(f"{BASE}/api/image/rotate/{bid}", data={
        "page": "0", "xref": str(bild0["xref"]), "alt": "[80,120,280,260]", "winkel": "30"}, timeout=10).json()
    check("Bild um 30 Grad gedreht", r.get("ok") and abs(r["rect"][0] - 58.4) < 1.5, str(r))
    bild_ziel = os.path.join(TMPD, "pw_test_bild.pdf")
    if os.path.isfile(bild_ziel):
        os.remove(bild_ziel)
    r = requests.get(f"{BASE}/api/saveas/{bid}", params={"path": bild_ziel}, timeout=15)
    check("Bild-PDF gesichert", r.ok and os.path.isfile(bild_ziel), str(r.status_code))
    frisch = pymupdf.open(bild_ziel)
    platz = [i["bbox"] for i in frisch[0].get_image_info(xrefs=True)]
    huelle = [round(v, 1) for v in [58.4, 79.4, 301.6, 300.6]]
    check("Datei-Level: 30-Grad-Huelle gespeichert",
          any(all(abs(a - b) < 1.2 for a, b in zip(p, huelle)) for p in platz), str(platz))
    frisch.close()

    # ---------- v0.21.12: Bild-Geister bei ImageMask-Briefkoepfen (Nutzer-Fund) ----------
    # Briefkopflogos bestehen oft aus gestapelten 1-bit-ImageMask-Bildern ("ING"
    # + Loewe). get_bboxlog meldet sie als "fill-imgmask" - zaehlte der Geister-
    # Filter nur "fill-image", divergierte die Zaehlung gegen get_image_info und
    # das Sicherheitsnetz schaltete ihn KOMPLETT ab: der weiss ueberdeckte Geist
    # blieb greifbar, jeder Zug erzeugte eine sichtbare Kopie (Loewe weg, ING
    # haufenweise). Der Raw-Fixture geht bewusst an PyMuPDF vorbei (insert_image
    # erzeugt nie ImageMask-Objekte).
    import io
    import json

    def _masken_pdf():
        def roh_xobj(daten):
            return (b"<< /Type /XObject /Subtype /Image /Width 8 /Height 8 /ImageMask true "
                    b"/BitsPerComponent 1 /Length " + str(len(daten)).encode() + b" >>\nstream\n"
                    + daten + b"\nendstream")
        inhalt = (b"q 0 0 0 rg 200 0 0 140 80 582 cm /MA0 Do Q\n"
                  b"q 0 0 0 rg 200 0 0 140 80 582 cm /MA1 Do Q")
        objekte = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /XObject << /MA0 5 0 R /MA1 6 0 R >> >> /Contents 4 0 R >>",
            b"<< /Length " + str(len(inhalt)).encode() + b" >>\nstream\n" + inhalt + b"\nendstream",
            roh_xobj(bytes([0b10101010] * 8)),
            roh_xobj(bytes([0b01010101] * 8)),
        ]
        out = io.BytesIO()
        out.write(b"%PDF-1.4\n%pw\n")
        offs = []
        for i, o in enumerate(objekte, start=1):
            offs.append(out.tell())
            out.write(f"{i} 0 obj\n".encode() + o + b"\nendobj\n")
        xp = out.tell()
        out.write(f"xref\n0 {len(objekte)+1}\n".encode() + b"0000000000 65535 f \n")
        for off in offs:
            out.write(f"{off:010d} 00000 n \n".encode())
        out.write(f"trailer\n<< /Size {len(objekte)+1} /Root 1 0 R >>\nstartxref\n{xp}\n%%EOF".encode())
        return out.getvalue()

    r = requests.post(f"{BASE}/api/upload", files={"file": ("pw_masken_test.pdf", _masken_pdf(), "application/pdf")},
                      timeout=15).json()
    check("Masken-PDF hochgeladen", r.get("id"), str(r))
    mid = r["id"]
    ii = requests.get(f"{BASE}/api/imageinfo/{mid}/0", timeout=10).json()
    check("Masken-Stapel: 2 Ebenen am selben Ort",
          len(ii["bilder"]) == 2 and ii["bilder"][0]["bbox"] == ii["bilder"][1]["bbox"] == [80.0, 120.0, 280.0, 260.0]
          and all(b["xref"] > 0 for b in ii["bilder"]), str(ii))
    ma, mb_ = ii["bilder"][0]["xref"], ii["bilder"][1]["xref"]
    r = requests.post(f"{BASE}/api/image/move/{mid}", data={
        "page": "0", "xref": str(ma), "xrefs": json.dumps([ma, mb_]),
        "alt": "[80,120,280,260]", "neu": "[300,150,500,290]"}, timeout=10).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{mid}/0", timeout=10).json()
    check("Ebenen-Zug: alte Stelle geisterfrei (fill-imgmask gezaehlt)",
          r.get("ok") and len(ii["bilder"]) == 2
          and all(b["bbox"] == [300.0, 150.0, 500.0, 290.0] for b in ii["bilder"]), str(ii["bilder"]))
    u = requests.post(f"{BASE}/api/undo/{mid}", timeout=10).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{mid}/0", timeout=10).json()
    check("Undo: Ebenen zurueck, Zielstelle geisterfrei",
          u.get("undone") and len(ii["bilder"]) == 2
          and all(b["bbox"] == [80.0, 120.0, 280.0, 260.0] for b in ii["bilder"]), str(ii["bilder"]))

    # ---------- v0.21.13: Masken-FARBEN + Hintergrund-Deckel (Nutzer-Fund) ----------
    # ImageMask-Bilder haben keine eigene Farbe - sie werden in der Fuellfarbe
    # des Content-Streams gemalt. Das Verschieben setzte sie farblos (schwarz)
    # wieder ein: das ING-Logo wurde s/w. Und auf farbigem Hintergrund hinterlies
    # der Weissdeckel einen weissen Fleck. Jetzt: Farb-Scan vor dem Do, Deckel in
    # gemessener Hintergrundfarbe, Verweigerung bei ungleichmaessigem Grund.
    from PIL import Image as _PILImage

    def _dunkel(did_, x0, y0, x1, y1):
        """Dunkelstes Pixel in der Region (Beweis: Text-Tinte sichtbar)."""
        png = requests.get(f"{BASE}/api/page/{did_}/0", timeout=15).content
        im = _PILImage.open(io.BytesIO(png)).convert("RGB")
        box = (int(x0 / 595 * im.width), int(y0 / 842 * im.height),
               int(x1 / 595 * im.width), int(y1 / 842 * im.height))
        klein = 255
        for px in im.crop(box).getdata():
            klein = min(klein, min(px))
        return klein

    def _farb_masken_pdf():
        def roh_xobj(daten):
            return (b"<< /Type /XObject /Subtype /Image /Width 8 /Height 8 /ImageMask true "
                    b"/BitsPerComponent 1 /Length " + str(len(daten)).encode() + b" >>\nstream\n"
                    + daten + b"\nendstream")
        # ImageMask: Sample 0 = malen. MA0 obere Haelfte (rot), MA1 untere (blau).
        ma0 = bytes([0x00] * 4 + [0xFF] * 4)
        ma1 = bytes([0xFF] * 4 + [0x00] * 4)
        inhalt = (b"q 1 1 0 rg 0 0 595 842 re f Q\n"          # gelber Hintergrund
                  b"q 1 0 0 rg 200 0 0 140 80 582 cm /MA0 Do Q\n"
                  b"q 0 0 1 rg 200 0 0 140 80 582 cm /MA1 Do Q")
        objekte = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /XObject << /MA0 5 0 R /MA1 6 0 R >> >> /Contents 4 0 R >>",
            b"<< /Length " + str(len(inhalt)).encode() + b" >>\nstream\n" + inhalt + b"\nendstream",
            roh_xobj(ma0), roh_xobj(ma1),
        ]
        out = io.BytesIO()
        out.write(b"%PDF-1.4\n%pw\n")
        offs = []
        for i, o in enumerate(objekte, start=1):
            offs.append(out.tell())
            out.write(f"{i} 0 obj\n".encode() + o + b"\nendobj\n")
        xp = out.tell()
        out.write(f"xref\n0 {len(objekte)+1}\n".encode() + b"0000000000 65535 f \n")
        for off in offs:
            out.write(f"{off:010d} 00000 n \n".encode())
        out.write(f"trailer\n<< /Size {len(objekte)+1} /Root 1 0 R >>\nstartxref\n{xp}\n%%EOF".encode())
        return out.getvalue()

    def _pixel(did_, x, y, toleranz=40):
        png = requests.get(f"{BASE}/api/page/{did_}/0", timeout=15).content
        im = _PILImage.open(io.BytesIO(png)).convert("RGB")
        px, py = int(x / 595 * im.width), int(y / 842 * im.height)
        nahe = [im.getpixel((max(0, min(im.width - 1, px + dx)), max(0, min(im.height - 1, py + dy))))
                for dx in (-2, 0, 2) for dy in (-2, 0, 2)]
        ziel = nahe[4]
        ok_ = all(all(abs(a - b) <= toleranz for a, b in zip(p, ziel)) for p in nahe)
        return ziel, ok_

    r = requests.post(f"{BASE}/api/upload", files={"file": ("pw_farb_masken.pdf", _farb_masken_pdf(), "application/pdf")},
                      timeout=15).json()
    check("Farb-Masken-PDF hochgeladen", r.get("id"), str(r))
    fid = r["id"]
    ii = requests.get(f"{BASE}/api/imageinfo/{fid}/0", timeout=10).json()
    check("Farb-Masken-Stapel erkannt",
          len(ii["bilder"]) == 2 and ii["bilder"][0]["bbox"] == ii["bilder"][1]["bbox"], str(ii))
    check("Tintenrahmen: obere Haelfte eng gemessen (v0.21.19)",
          ii["bilder"][0].get("ink") == [80.0, 120.0, 280.0, 190.0], str(ii["bilder"][0]))
    fa, fb_ = ii["bilder"][0]["xref"], ii["bilder"][1]["xref"]
    r = requests.post(f"{BASE}/api/image/move/{fid}", data={
        "page": "0", "xref": str(fa), "xrefs": json.dumps([fa, fb_]),
        "alt": "[80,120,280,260]", "neu": "[300,150,500,290]"}, timeout=15).json()
    check("Farb-Zug ok", r.get("ok"), str(r))
    ii = requests.get(f"{BASE}/api/imageinfo/{fid}/0", timeout=10).json()
    check("Farb-Deckel: alte Stelle geisterfrei (beliebige Deckfarbe)",
          len(ii["bilder"]) == 2 and all(b["bbox"] == [300.0, 150.0, 500.0, 290.0] for b in ii["bilder"]),
          str(ii["bilder"]))
    p1, o1 = _pixel(fid, 180, 190)      # alte Stelle: jetzt gelber Deckel
    check("Alte Stelle in Hintergrundfarbe (gelb)", o1 and p1[0] > 180 and p1[1] > 180 and p1[2] < 90, str(p1))
    p2, o2 = _pixel(fid, 400, 185)      # neue Stelle oben: rote Maske
    check("Maske oben bleibt rot", o2 and p2[0] > 180 and p2[1] < 90 and p2[2] < 90, str(p2))
    p3, o3 = _pixel(fid, 400, 255)      # neue Stelle unten: blaue Maske
    check("Maske unten bleibt blau", o3 and p3[2] > 180 and p3[0] < 90 and p3[1] < 90, str(p3))
    u = requests.post(f"{BASE}/api/undo/{fid}", timeout=10).json()
    p4, o4 = _pixel(fid, 180, 155)      # nach Undo: oben wieder rot am alten Ort
    p5, o5 = _pixel(fid, 180, 225)      # nach Undo: unten wieder blau
    p6, o6 = _pixel(fid, 400, 220)      # Zielstelle: gelber Deckel vom Undo
    check("Undo: Farben am alten Ort, Zielstelle hintergrundfarben",
          u.get("undone") and o4 and p4[0] > 180 and p4[1] < 90
          and o5 and p5[2] > 180 and o6 and p6[0] > 180 and p6[2] < 90, f"{p4}/{p5}/{p6}")
    # v0.21.20: Tintenrahmen ueberlebt Drehungen (Matrix-Ecken-Transformation) -
    # vorher sprang der Rahmen bei gedrehter Platzierung auf die Vollflaeche.
    # 90° im Uhrzeigersinn: obere Haelfte (Tinte) wandert auf die rechte Haelfte.
    r = requests.post(f"{BASE}/api/image/rotate/{fid}", data={
        "page": "0", "xref": str(fa), "xrefs": json.dumps([fa, fb_]),
        "alt": "[80,120,280,260]", "winkel": "90"}, timeout=15).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{fid}/0", timeout=10).json()
    check("Tintenrahmen nach 90°-Drehung (Tinte = rechte Haelfte)",
          r.get("ok") and r.get("rect") == [110.0, 90.0, 250.0, 290.0]
          and ii["bilder"][0].get("ink") == [180.0, 90.0, 250.0, 290.0], str(ii["bilder"][0]))
    u = requests.post(f"{BASE}/api/undo/{fid}", timeout=10).json()

    def _streifen_pdf():
        # gelber Streifen nur links (bis x=300), Maske schlingert darueber ->
        # Hintergrund ungleichmaessig -> Zug muss verweigert werden
        def roh_xobj(daten):
            return (b"<< /Type /XObject /Subtype /Image /Width 8 /Height 8 /ImageMask true "
                    b"/BitsPerComponent 1 /Length " + str(len(daten)).encode() + b" >>\nstream\n"
                    + daten + b"\nendstream")
        inhalt = (b"q 1 1 0 rg 0 0 300 842 re f Q\n"
                  b"q 0 0 0 rg 200 0 0 140 200 582 cm /MA0 Do Q")
        objekte = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /XObject << /MA0 5 0 R >> >> /Contents 4 0 R >>",
            b"<< /Length " + str(len(inhalt)).encode() + b" >>\nstream\n" + inhalt + b"\nendstream",
            roh_xobj(bytes([0x00] * 8)),
        ]
        out = io.BytesIO()
        out.write(b"%PDF-1.4\n%pw\n")
        offs = []
        for i, o in enumerate(objekte, start=1):
            offs.append(out.tell())
            out.write(f"{i} 0 obj\n".encode() + o + b"\nendobj\n")
        xp = out.tell()
        out.write(f"xref\n0 {len(objekte)+1}\n".encode() + b"0000000000 65535 f \n")
        for off in offs:
            out.write(f"{off:010d} 00000 n \n".encode())
        out.write(f"trailer\n<< /Size {len(objekte)+1} /Root 1 0 R >>\nstartxref\n{xp}\n%%EOF".encode())
        return out.getvalue()

    r = requests.post(f"{BASE}/api/upload", files={"file": ("pw_streifen.pdf", _streifen_pdf(), "application/pdf")},
                      timeout=15).json()
    sid = r["id"]
    ii = requests.get(f"{BASE}/api/imageinfo/{sid}/0", timeout=10).json()
    sx = ii["bilder"][0]["xref"]
    # v0.21.15 Chirurgie: auch auf ungleichmaessigem Grund (Kante gelb/weiss)
    # verschiebbar - kein Deckel mehr, der Grund bleibt unversehrt
    r = requests.post(f"{BASE}/api/image/move/{sid}", data={
        "page": "0", "xref": str(sx),
        "alt": "[200,120,400,260]", "neu": "[300,400,500,540]"}, timeout=15).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{sid}/0", timeout=10).json()
    check("Chirurgie: ungleichmaessiger Grund kein Hindernis mehr",
          r.get("ok") and len(ii["bilder"]) == 1 and ii["bilder"][0]["bbox"] == [300.0, 400.0, 500.0, 540.0],
          str(ii["bilder"]))
    p1, o1 = _pixel(sid, 250, 190)      # alte Stelle: gelber Streifen unversehrt
    p2, o2 = _pixel(sid, 350, 190)      # alter Platz rechte Haelfte: weiss unversehrt
    check("Chirurgie: Grund an alter Stelle unversehrt (gelb/weiss-Kante)",
          o1 and p1[0] > 180 and p1[2] < 90 and o2 and min(p2) > 200, f"{p1}/{p2}")

    # ---------- v0.21.15: Chirurgie = wirkliches Verschieben (PDFgear-Paritaet) ----------
    # Platzierung wird aus dem Content-Stream herausgeschnitten und anderswo
    # neu gesetzt: kein Deckel, kein Geist, Text unter dem Bild ueberlebt -
    # auch mehrfach hin- und her- und GEDREHT (Matrix statt Rasterung).
    def _text_masken_pdf():
        def roh_xobj(daten):
            return (b"<< /Type /XObject /Subtype /Image /Width 8 /Height 8 /ImageMask true "
                    b"/BitsPerComponent 1 /Length " + str(len(daten)).encode() + b" >>\nstream\n"
                    + daten + b"\nendstream")
        inhalt = (b"BT /F1 12 Tf 72 742 Td (Beispielzeile Chirurgie) Tj ET\n"
                  b"q 0 0 0 rg 100 0 0 50 80 700 cm /MA0 Do Q")
        objekte = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources "
            b"<< /Font << /F1 7 0 R >> /XObject << /MA0 5 0 R >> >> /Contents 4 0 R >>",
            b"<< /Length " + str(len(inhalt)).encode() + b" >>\nstream\n" + inhalt + b"\nendstream",
            roh_xobj(bytes([0x00] * 8)),
            b"<< >>",               # Platzhalter (xref 6 unbenutzt)
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ]
        out = io.BytesIO()
        out.write(b"%PDF-1.4\n%pw\n")
        offs = []
        for i, o in enumerate(objekte, start=1):
            offs.append(out.tell())
            out.write(f"{i} 0 obj\n".encode() + o + b"\nendobj\n")
        xp = out.tell()
        out.write(f"xref\n0 {len(objekte)+1}\n".encode() + b"0000000000 65535 f \n")
        for off in offs:
            out.write(f"{off:010d} 00000 n \n".encode())
        out.write(f"trailer\n<< /Size {len(objekte)+1} /Root 1 0 R >>\nstartxref\n{xp}\n%%EOF".encode())
        return out.getvalue()

    r = requests.post(f"{BASE}/api/upload",
                      files={"file": ("pw_text_maske.pdf", _text_masken_pdf(), "application/pdf")},
                      timeout=15).json()
    check("Text-Masken-PDF hochgeladen", r.get("id"), str(r))
    tid = r["id"]
    ii = requests.get(f"{BASE}/api/imageinfo/{tid}/0", timeout=10).json()
    tx = ii["bilder"][0]["xref"]
    text_vor = requests.get(f"{BASE}/api/text/{tid}/0", timeout=10).json()["lines"]
    # AUF die Textzeile ziehen (früher: verweigert / Deckel haette Text gefressen)
    r = requests.post(f"{BASE}/api/image/move/{tid}", data={
        "page": "0", "xref": str(tx), "alt": "[80,92,180,142]", "neu": "[70,80,170,130]"},
        timeout=15).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{tid}/0", timeout=10).json()
    check("Chirurgie: Bild AUF Text verschoben",
          r.get("ok") and len(ii["bilder"]) == 1 and ii["bilder"][0]["bbox"] == [70.0, 80.0, 170.0, 130.0],
          str(ii["bilder"]))
    # Und wieder WEG - der Text muss unversehrt zum Vorschein kommen
    r = requests.post(f"{BASE}/api/image/move/{tid}", data={
        "page": "0", "xref": str(tx), "alt": "[70,80,170,130]", "neu": "[300,300,400,350]"},
        timeout=15).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{tid}/0", timeout=10).json()
    text_nach = requests.get(f"{BASE}/api/text/{tid}/0", timeout=10).json()["lines"]
    check("Chirurgie: nach Wegziehen Text unversehrt (kein Geist, kein Fleck)",
          r.get("ok") and len(ii["bilder"]) == 1 and ii["bilder"][0]["bbox"] == [300.0, 300.0, 400.0, 350.0]
          and text_nach == text_vor and _dunkel(tid, 72, 80, 220, 100) < 120,
          f"{ii['bilder']}/{_dunkel(tid, 72, 80, 220, 100)}")
    # Drehen 90°: Huelle getauscht (100x50 -> 50x100), Farben bleiben (Maskenfarbe schwarz)
    r = requests.post(f"{BASE}/api/image/rotate/{tid}", data={
        "page": "0", "xref": str(tx), "alt": "[300,300,400,350]", "winkel": "90"}, timeout=15).json()
    pr, _r = _pixel(tid, 350, 325)
    check("Chirurgie-Rotation: Huelle 50x100 um Mitte, Maske gemalt",
          r.get("ok") and r.get("rect") == [325.0, 275.0, 375.0, 375.0] and max(pr) < 120,
          f"{r}/{pr}")
    u = requests.post(f"{BASE}/api/undo/{tid}", timeout=10).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{tid}/0", timeout=10).json()
    check("Chirurgie-Undo: Rotation zurueck (Matrix wortwörtlich)",
          u.get("undone") and ii["bilder"][0]["bbox"] == [300.0, 300.0, 400.0, 350.0], str(ii["bilder"]))
    # v0.21.16: GEDREHTES Objekt verschieben - der Winkel muss erhalten bleiben
    # (vorher: axis-aligned neu gesetzt -> 0 Grad + auf Huellenmass verzerrt).
    # Diskriminator: voll gemalte Maske bleibt ein GEDREHTES Viereck - die
    # Huellenecken bleiben weiss, die Mitte schwarz. Waere die Drehung weg,
    # waere die ganze Huelle schwarz.
    r = requests.post(f"{BASE}/api/image/rotate/{tid}", data={
        "page": "0", "xref": str(tx), "alt": "[300,300,400,350]", "winkel": "30"}, timeout=15).json()
    check("Chirurgie: 30 Grad gedreht (Huelle 111.6x93.3)",
          r.get("ok") and abs(r["rect"][0] - 294.2) < 1.5 and abs(r["rect"][1] - 278.4) < 1.5
          and abs(r["rect"][2] - 405.8) < 1.5 and abs(r["rect"][3] - 371.6) < 1.5, str(r))
    r = requests.post(f"{BASE}/api/image/move/{tid}", data={
        "page": "0", "xref": str(tx), "alt": "[294.2,278.4,405.8,371.6]",
        "neu": "[354.2,318.4,465.8,411.6]"}, timeout=15).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{tid}/0", timeout=10).json()
    pk, ok_k = _pixel(tid, 410, 365)      # Mitte: gedrehte Maske gemalt
    pe2, ok_e = _pixel(tid, 461, 407)     # Huellenecke: ausserhalb des gedrehten Vierecks
    check("Chirurgie: gedreht verschoben - Winkel erhalten (Mitte schwarz, Ecke weiss)",
          r.get("ok") and ii["bilder"][0]["bbox"][0] == 354.2
          and ok_k and max(pk) < 120 and ok_e and min(pe2) > 200, f"{ii['bilder']}/{pk}/{pe2}")
    # v0.21.17: GEDREHTES Objekt ERNEUT drehen - komponiert mit der Platzierung,
    # nicht aus der Huellbox neu gebaut (vorher: Verzerrung). 100x50-Maske bei
    # 30°, +15° mehr = 45° -> Huelle 106.1x106.1 (nicht huellen-gedreht 119.8!)
    r = requests.post(f"{BASE}/api/image/rotate/{tid}", data={
        "page": "0", "xref": str(tx), "alt": "[354.2,318.4,465.8,411.6]", "winkel": "15"}, timeout=15).json()
    check("Chirurgie: nochmals gedreht (30+15=45°, Huelle 106.1 quadratisch)",
          r.get("ok") and abs(r["rect"][0] - 357.0) < 1.5 and abs(r["rect"][1] - 312.0) < 1.5
          and abs(r["rect"][2] - 463.0) < 1.5 and abs(r["rect"][3] - 418.0) < 1.5, str(r))
    u = requests.post(f"{BASE}/api/undo/{tid}", timeout=10).json()
    u = requests.post(f"{BASE}/api/undo/{tid}", timeout=10).json()
    u = requests.post(f"{BASE}/api/undo/{tid}", timeout=10).json()
    u = requests.post(f"{BASE}/api/undo/{tid}", timeout=10).json()
    u = requests.post(f"{BASE}/api/undo/{tid}", timeout=10).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{tid}/0", timeout=10).json()
    text_end = requests.get(f"{BASE}/api/text/{tid}/0", timeout=10).json()["lines"]
    check("Chirurgie-Undo: beide Zuege zurueck, Text immer noch heil",
          ii["bilder"][0]["bbox"] == [80.0, 92.0, 180.0, 142.0] and text_end == text_vor
          and _dunkel(tid, 72, 80, 220, 100) < 120,
          f"{ii['bilder']}/{_dunkel(tid, 72, 80, 220, 100)}")


    # ---------- v0.21.21: Drehen um die Tintenmitte verschiebt nicht (Nutzer-Fund) ----------
    # 'mitte' (die UI schickt die Tintenrahmen-Mitte) muss ein FIXPUNKT der
    # Drehung sein. Vorher wurde die neue Huelle um die Mitte ZENTRIERT - bei
    # unmittiger Tinte (Briefkopf-Masken: ING-Zug/Loewe) sprang das Objekt um
    # den Abstand Tintenmitte<->Platzierungsmitte, verkettete Drehungen
    # summierten den Versatz (90° = 50pt, +30° = 73pt im schlimmsten Fall).
    def _tinten_dreh_pdf():
        def roh_xobj(daten, w=8, h=4):
            return (b"<< /Type /XObject /Subtype /Image /Width " + str(w).encode()
                    + b" /Height " + str(h).encode()
                    + b" /ImageMask true /BitsPerComponent 1 /Length " + str(len(daten)).encode()
                    + b" >>\nstream\n" + daten + b"\nendstream")
        # nur die LINKEN 3 Spalten malen (Bits 7..5 = 0): Tinte 60x100 pt
        # innerhalb der 160x100-Vollflaeche -> Tintenmitte 50pt links der Mitte.
        # Bitmap bewusst NICHT quadratisch (8x4): die ?rot=-Huelle der zweiten
        # Drehung muss das Seitenverhaeltnis tauschen (v0.21.23-Diskriminator)
        inhalt = b"q 1 0 0 rg 160 0 0 100 200 542 cm /MA0 Do Q\n"
        objekte = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /XObject << /MA0 5 0 R >> >> /Contents 4 0 R >>",
            b"<< /Length " + str(len(inhalt)).encode() + b" >>\nstream\n" + inhalt + b"\nendstream",
            roh_xobj(bytes([0x1F] * 4)),
        ]
        out = io.BytesIO()
        out.write(b"%PDF-1.4\n%pw\n")
        offs = []
        for i, o in enumerate(objekte, start=1):
            offs.append(out.tell())
            out.write(f"{i} 0 obj\n".encode() + o + b"\nendobj\n")
        xp = out.tell()
        out.write(f"xref\n0 {len(objekte)+1}\n".encode() + b"0000000000 65535 f \n")
        for off in offs:
            out.write(f"{off:010d} 00000 n \n".encode())
        out.write(f"trailer\n<< /Size {len(objekte)+1} /Root 1 0 R >>\nstartxref\n{xp}\n%%EOF".encode())
        return out.getvalue()

    r = requests.post(f"{BASE}/api/upload",
                      files={"file": ("pw_tinten_dreh.pdf", _tinten_dreh_pdf(), "application/pdf")},
                      timeout=15).json()
    check("Tinten-Dreh-PDF hochgeladen (Tinte unmittig)", r.get("id"), str(r))
    qid = r["id"]
    ii = requests.get(f"{BASE}/api/imageinfo/{qid}/0", timeout=10).json()
    qb = ii["bilder"][0]
    check("Tinten-Dreh-Fixtur: Flaeche 160x100, Tinte 60x100 links",
          qb["bbox"] == [200.0, 200.0, 360.0, 300.0] and qb["ink"] == [200.0, 200.0, 260.0, 300.0],
          str(qb))
    qx = qb["xref"]
    for winkel, name in (("90", "90 Grad"), ("30", "verkettet +30 Grad")):
        k = qb["ink"]
        mitte = json.dumps([(k[0] + k[2]) / 2, (k[1] + k[3]) / 2])   # Tintenmitte wie bildDrehMitte()
        r = requests.post(f"{BASE}/api/image/rotate/{qid}", data={
            "page": "0", "xref": str(qx), "alt": json.dumps(qb["bbox"]),
            "winkel": winkel, "mitte": mitte}, timeout=10).json()
        ii = requests.get(f"{BASE}/api/imageinfo/{qid}/0", timeout=10).json()
        qb = ii["bilder"][0]
        k = qb["ink"]
        abstand = max(abs((k[0] + k[2]) / 2 - json.loads(mitte)[0]),
                      abs((k[1] + k[3]) / 2 - json.loads(mitte)[1]))
        check(f"Tinten-Drehung {name}: Tintenmitte bleibt Fixpunkt",
              r.get("ok") and abstand <= 1.0, f"{r}/{qb} Abstand={abstand:.2f}pt")
    u = requests.post(f"{BASE}/api/undo/{qid}", timeout=10).json()
    u = requests.post(f"{BASE}/api/undo/{qid}", timeout=10).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{qid}/0", timeout=10).json()
    check("Tinten-Drehung: doppeltes Undo zurueck auf die Ausgangslage",
          u.get("undone") and ii["bilder"][0]["bbox"] == [200.0, 200.0, 360.0, 300.0]
          and ii["bilder"][0]["ink"] == [200.0, 200.0, 260.0, 300.0], str(ii["bilder"]))

    # ---------- v0.21.22: Dreh-Vorschau schwarz (Nutzer-Fund) ----------
    # /api/image/file liefert ImageMask-xrefs als RGBA-PNG in der PLACEMENT-
    # Paintfarbe (hier: 1 0 0 rg = rot), unbemalt transparent - vorher kam das
    # rohe 1-bit-Bitmap (s/w, opaque) und die Vorschau streckte es in den
    # Tintenrahmen ("Rahmen fuellt sich schwarz beim Drehen").
    r = requests.get(f"{BASE}/api/image/file/{qid}/0/{qx}", timeout=10)
    mv = _PILImage.open(io.BytesIO(r.content)).convert("RGBA")
    px_m = mv.getpixel((1, 1))    # linke 3 Spalten = gemalt
    px_f = mv.getpixel((6, 1))    # rechte Spalten = frei
    check("Masken-Vorschau-PNG: gemalt in Paintfarbe rot, frei transparent",
          r.status_code == 200 and px_m[0] > 200 and px_m[1] < 60 and px_m[2] < 60
          and px_f[3] < 20, f"HTTP {r.status_code}/{px_m}/{px_f}")

    # ---------- v0.21.23: zweite Drehung verzerrt nicht (Nutzer-Fund Loewe) ----------
    # Bei schon gedrehten Objekten ist die imageinfo-bbox die HUELLE (groesser
    # als das Bild) - das Vorschau-Bitmap auf Huellenmass strecken verzerrt.
    # Jetzt: /api/imageinfo meldet 'winkel' (Gesamtwinkel), /api/image/file
    # nimmt ?rot= und liefert das VORGEDREHTE Bitmap auf Huellen-Seitenver-
    # haeltnis (wie die Signatur-Vorschau).
    ii = requests.get(f"{BASE}/api/imageinfo/{qid}/0", timeout=10).json()
    check("imageinfo: Gesamtwinkel 0 vor der Drehung",
          abs(ii["bilder"][0].get("winkel", 999)) < 0.5, str(ii["bilder"][0]))
    r = requests.post(f"{BASE}/api/image/rotate/{qid}", data={
        "page": "0", "xref": str(qx), "alt": json.dumps(ii["bilder"][0]["bbox"]),
        "winkel": "30"}, timeout=10).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{qid}/0", timeout=10).json()
    check("imageinfo: Gesamtwinkel 30 nach der Drehung",
          r.get("ok") and abs(ii["bilder"][0].get("winkel", -1) - 30) < 0.5,
          str(ii["bilder"][0]))
    r = requests.get(f"{BASE}/api/image/file/{qid}/0/{qx}?rot=90", timeout=10)
    mv = _PILImage.open(io.BytesIO(r.content)).convert("RGBA")
    p_o, p_u = mv.getpixel((1, 1)), mv.getpixel((1, 6))
    check("Vorschau-Bitmap ?rot=90: 8x4-Canvas wird 4x8-Huelle, oben rot, unten frei",
          mv.size == (4, 8) and p_o[0] > 200 and p_o[3] > 200 and p_u[3] < 20,
          f"{mv.size}/{p_o}/{p_u}")
    u = requests.post(f"{BASE}/api/undo/{qid}", timeout=10).json()
    ii = requests.get(f"{BASE}/api/imageinfo/{qid}/0", timeout=10).json()
    check("Dreh-Undo: Winkel zurueck auf 0",
          u.get("undone") and abs(ii["bilder"][0].get("winkel", -1)) < 0.5, str(ii["bilder"][0]))


    # ---------- v0.21.11: Textfarbe (Nutzer-Fund: gruener Text wurde schwarz) ----------
    # Zwei Fallen: Das Farbfeld des PDFW-TXT-Markers wurde hinter spacing/leading
    # nicht mehr geparst (seit v0.14.4), und der AP-Builder teilte die 0-1-Farbe
    # zusaetzlich durch 255. Beides endete in stillem Schwarz.
    import pymupdf
    farbe_pfad = os.path.join(FIXDIR, "pw_test_farbe.pdf")
    fsrc = pymupdf.open()
    fsrc.new_page().insert_text((72, 90), "Farbprobe", fontsize=12)
    fsrc.save(farbe_pfad)
    fsrc.close()
    rd = requests.get(f"{BASE}/api/open", params={"q": farbe_pfad}, timeout=10).json()
    fdid = rd["id"]
    r = requests.post(f"{BASE}/api/annot/text/{fdid}", data={
        "page": "0", "rect": "[100,100,260,132]", "text": "gruen bezahlt",
        "size": "16", "font": "helv", "color": "0,0.6,0"}, timeout=10).json()
    gruen_xref = r.get("xref")
    lann = requests.get(f"{BASE}/api/annots/{fdid}/0", timeout=10).json()
    ltxt = next((a for a in lann if a.get("xref") == gruen_xref), None)
    check("Textfarbe in der Eigenschaftenliste",
          ltxt and len(ltxt.get("color") or []) == 3
          and all(abs(ltxt["color"][i] - v) < 0.01 for i, v in enumerate([0, 0.6, 0])), str(ltxt))
    requests.post(f"{BASE}/api/save/{fdid}", timeout=15)
    fdoc = pymupdf.open(farbe_pfad)
    ap_streams = []
    for fpg in fdoc:
        for fa in fpg.annots() or []:
            if fa.type[1] == "FreeText":
                _t, apw = fdoc.xref_get_key(fa.xref, "AP/N")
                ap_streams.append(fdoc.xref_stream(int(apw.split()[0])) or b"")
    fdoc.close()
    check("Textfarbe im Appearance-Stream (0 0.6 0 rg)",
          any(b"0 0.6 0 rg" in s for s in ap_streams), str(ap_streams[:1]))
    # Bestands-Heilung: Datei im Alt-Zustand (Marker gruen, AP schwarz) oeffnen -
    # der Server baut den AP beim Oeffnen aus der Markerfarbe neu.
    kaputt_pfad = os.path.join(FIXDIR, "pw_test_farbe_kaputt.pdf")
    bsrc = pymupdf.open()
    bpg = bsrc.new_page()
    ba = bpg.add_freetext_annot(pymupdf.Rect(100, 100, 260, 132), "alt gruen", fontsize=16,
                                fontname="Helv", text_color=(0, 0, 0))
    ba.update()
    bsrc.xref_set_key(ba.xref, "NM", "(PDFW-TXT:helv:16:0,0.6,0:0:0)")
    bsrc.save(kaputt_pfad)
    bsrc.close()
    rk = requests.get(f"{BASE}/api/open", params={"q": kaputt_pfad}, timeout=10).json()
    kid = rk["id"]
    lann2 = requests.get(f"{BASE}/api/annots/{kid}/0", timeout=10).json()
    ktxt = next((a for a in lann2 if a.get("type") == "text"), None)
    check("Altbestand: Farbe aus dem Marker gelistet",
          ktxt and abs((ktxt.get("color") or [0, 0, 0])[1] - 0.6) < 0.01, str(ktxt))
    requests.post(f"{BASE}/api/save/{kid}", timeout=15)
    kdoc = pymupdf.open(kaputt_pfad)
    geheilt = False
    for fpg in kdoc:
        for fa in fpg.annots() or []:
            if fa.type[1] == "FreeText":
                _t, apw = kdoc.xref_get_key(fa.xref, "AP/N")
                geheilt = geheilt or b"0 0.6 0 rg" in (kdoc.xref_stream(int(apw.split()[0])) or b"")
    kdoc.close()
    check("Altbestand geheilt: AP-Farbe aus Marker", geheilt, "")

    # ---------- v0.21.53: Zeichenabstand bleibt nach dem Commit (Nutzer-Fund:
    # Mausrad aendert den Abstand live, nach dem Verlassen war er weg) ----------
    # Wurzel: _txt_spacing splittete den 6-Feld-Marker (seit v0.17.0 steht das
    # Leading hinter dem Spacing) mit maxsplit=4 -> 'spacing:leading' klebte
    # als EIN Feld zusammen, float() starb still, alle Lesepfade (Eigenschaften-
    # liste, Editor-Oeffnen, Move-AP, Undo-Restore, Einbrennen) bekamen 0 -
    # gleiche Fallenklasse wie die Farb-Falle v0.21.11. Folge war auch: das
    # Wieder-Oeffnen des Editors startete bei 0 und der Folgecommit
    # ueberschrieb den gespeicherten Wert zu 0.
    sp_pfad = os.path.join(FIXDIR, "pw_test_spacing.pdf")
    ssrc = pymupdf.open()
    ssrc.new_page()
    ssrc.save(sp_pfad)
    ssrc.close()
    sd = requests.get(f"{BASE}/api/open", params={"q": sp_pfad}, timeout=10).json()
    sid = sd["id"]
    r = requests.post(f"{BASE}/api/annot/text/{sid}", data={
        "page": "0", "rect": "[100,100,300,132]", "text": "Abstandstext",
        "size": "16", "font": "helv", "color": "0,0,0", "spacing": "2.5",
        "leading": "0"}, timeout=10).json()
    sp_xref = r.get("xref")
    lann = requests.get(f"{BASE}/api/annots/{sid}/0", timeout=10).json()
    stxt = next((a for a in lann if a.get("xref") == sp_xref), None)
    check("Zeichenabstand in der Eigenschaftenliste nach dem Setzen",
          stxt and abs((stxt.get("spacing") or 0) - 2.5) < 0.01, str(stxt))
    # Move baut den AP neu - der Abstand muss die Liste ueberleben
    requests.post(f"{BASE}/api/annot/move/{sid}", data={
        "page": "0", "xref": str(sp_xref), "rect": "[120,140,320,172]"}, timeout=10)
    lann = requests.get(f"{BASE}/api/annots/{sid}/0", timeout=10).json()
    stxt = next((a for a in lann if a.get("xref") == sp_xref), None)
    check("Zeichenabstand ueberlebt Verschieben",
          stxt and abs((stxt.get("spacing") or 0) - 2.5) < 0.01, str(stxt))
    # Erneutes Editieren (xref) mit neuem Abstand: Marker traegt den NEUEN Wert
    r = requests.post(f"{BASE}/api/annot/text/{sid}", data={
        "page": "0", "rect": "[120,140,320,172]", "text": "Abstandstext",
        "size": "16", "font": "helv", "color": "0,0,0", "spacing": "4",
        "leading": "0", "xref": str(sp_xref)}, timeout=10).json()
    sp_xref2 = r.get("xref", sp_xref)
    lann = requests.get(f"{BASE}/api/annots/{sid}/0", timeout=10).json()
    stxt = next((a for a in lann if a.get("xref") == sp_xref2), None)
    check("Zeichenabstand nach erneutem Editieren (xref)",
          stxt and abs((stxt.get("spacing") or 0) - 4) < 0.01, str(stxt))
    # Der AP traegt den Abstand als Tc-Operator (Druck/Save-Ansicht, andere Viewer)
    requests.post(f"{BASE}/api/save/{sid}", timeout=15)
    adoc = pymupdf.open(sp_pfad)
    tc_ok = False
    for apg in adoc:
        for aa in apg.annots() or []:
            if aa.type[1] == "FreeText":
                _t, apw = adoc.xref_get_key(aa.xref, "AP/N")
                if b"4 Tc" in (adoc.xref_stream(int(apw.split()[0])) or b""):
                    tc_ok = True
    adoc.close()
    check("Zeichenabstand als Tc im Appearance-Stream", tc_ok, "")
    # Undo (text-restore) stellt den VORHER-Wert samt Abstand wieder her
    requests.post(f"{BASE}/api/undo/{sid}", timeout=10)
    lann = requests.get(f"{BASE}/api/annots/{sid}/0", timeout=10).json()
    stxt = next((a for a in lann if a.get("type") == "text"), None)
    check("Undo stellt den alten Zeichenabstand wieder her",
          stxt and abs((stxt.get("spacing") or 0) - 2.5) < 0.01, str(stxt))
    # Altbestand: Marker im 6-Feld-Format muss auch beim NUR-LESEN stimmen
    alt_pfad = os.path.join(FIXDIR, "pw_test_spacing_alt.pdf")
    asrc = pymupdf.open()
    apg = asrc.new_page()
    aa = apg.add_freetext_annot(pymupdf.Rect(100, 200, 300, 232), "alt", fontsize=16,
                                fontname="Helv", text_color=(0, 0, 0))
    aa.update()
    asrc.xref_set_key(aa.xref, "NM", "(PDFW-TXT:helv:16:0,0,0:1.75:20)")
    asrc.save(alt_pfad)
    asrc.close()
    ad2 = requests.get(f"{BASE}/api/open", params={"q": alt_pfad}, timeout=10).json()
    lann = requests.get(f"{BASE}/api/annots/{ad2['id']}/0", timeout=10).json()
    atxt = next((a for a in lann if a.get("type") == "text"), None)
    check("Altbestand: Spacing+Leading aus 6-Feld-Marker gelesen",
          atxt and abs((atxt.get("spacing") or 0) - 1.75) < 0.01
          and abs((atxt.get("leading") or 0) - 20) < 0.01, str(atxt))

    # ---------- v0.21.57: Einbrennen entfernt die Objekte PHYSISCH (Nutzer-Frage:
    # "Signatur nach dem Einbrennen in Acrobat noch anklickbar") ----------
    # bake zieht nur die Referenz - die Annot-Objekte blieben VERWAIST samt
    # Daten in der Datei (Signatur-NM-Marker PDFW-SIG, Bilddaten, Altrevisionen).
    # Flatten schreibt jetzt VOLLSTAENDIG mit garbage=3: nur der eingebrannte
    # Seiteninhalt bleibt, keine verschiebbare Kopie mehr auffindbar.
    orph_pfad = os.path.join(FIXDIR, "pw_test_orphan.pdf")
    osrc = pymupdf.open()
    osrc.new_page().insert_text((72, 90), "orphan probe", fontsize=12)
    osrc.save(orph_pfad)
    osrc.close()
    od = requests.get(f"{BASE}/api/open", params={"q": orph_pfad}, timeout=10).json()
    oid = od["id"]
    bufx = io.BytesIO()
    _PILImage.new("RGBA", (200, 60), (20, 60, 160, 255)).save(bufx, "PNG")
    osig = requests.post(f"{BASE}/api/signature/upload",
                         files={"file": ("OrphanSig.png", bufx.getvalue(), "image/png")},
                         data={"remove_bg": "0"}, timeout=10).json()["file"]
    requests.post(f"{BASE}/api/annot/text/{oid}", data={
        "page": "0", "rect": "[100,200,260,230]", "text": "baketext",
        "size": "14", "font": "helv", "color": "0,0,0"}, timeout=10)
    requests.post(f"{BASE}/api/stamp/{oid}", data={
        "page": "0", "x": "300", "y": "100", "width": "140", "fname": osig}, timeout=10)
    requests.post(f"{BASE}/api/save/{oid}?flatten=1", timeout=20)
    oroh = open(orph_pfad, "rb").read()
    check("Flatten (save): kein Annot-Objekt physisch (Stamp/TXT-Marker weg)",
          b"PDFW-SIG" not in oroh and b"PDFW-TXT" not in oroh
          and b"/Subtype/Stamp" not in oroh and b"/Subtype /Stamp" not in oroh,
          f"{len(oroh)} B, Stamp={oroh.count(b'/Subtype/Stamp')}")
    odoc = pymupdf.open(orph_pfad)
    o_text_ok = "baketext" in odoc[0].get_text()
    o_bilder = len(odoc[0].get_images())
    o_annots = [a.type[1] for a in odoc[0].annots()]
    odoc.close()
    check("Flatten (save): Inhalt bleibt, Annotationen weg",
          o_text_ok and o_bilder == 1 and o_annots == [],
          f"text={o_text_ok} bilder={o_bilder} annots={o_annots}")
    # saveas-Pfad mit flatten: Ziel-Datei ebenso physisch sauber
    ziel_pfad = os.path.join(FIXDIR, "pw_test_orphan_neu.pdf")
    od2 = requests.get(f"{BASE}/api/open", params={"q": orph_pfad}, timeout=10).json()
    requests.post(f"{BASE}/api/annot/text/{od2['id']}", data={
        "page": "0", "rect": "[100,200,260,230]", "text": "baketext2",
        "size": "14", "font": "helv", "color": "0,0,0"}, timeout=10)
    requests.post(f"{BASE}/api/stamp/{od2['id']}", data={
        "page": "0", "x": "300", "y": "100", "width": "140", "fname": osig}, timeout=10)
    sv = requests.get(f"{BASE}/api/saveas/{od2['id']}?" +
                      urllib.parse.urlencode({"path": ziel_pfad, "flatten": 1}), timeout=20)
    oroh2 = open(ziel_pfad, "rb").read()
    check("Flatten (saveas): Ziel-Datei ohne Annot-Reste",
          sv.ok and b"PDFW-SIG" not in oroh2 and b"PDFW-TXT" not in oroh2
          and b"/Subtype/Stamp" not in oroh2 and b"/Subtype /Stamp" not in oroh2,
          f"{len(oroh2)} B, Stamp={oroh2.count(b'/Subtype/Stamp')}")

    # ---------- v0.21.24: Druckpfad in Druckeraufloesung (Nutzer-Fund: unscharfer Ausdruck) ----------
    # Der Wrapper druckt jetzt per GDI: /api/druckinfo liefert Seitenmasse,
    # /api/druckseite rendert je Seite in Drucker-DPI (mit Annotationen) - statt
    # des alten iframe-Drucks mit 120-dpi-Bildschirm-Rastern.
    pd = requests.get(f"{BASE}/api/demo", timeout=15).json()
    pdid = pd["id"]
    pi = requests.get(f"{BASE}/api/druckinfo/{pdid}", timeout=10).json()
    check("druckinfo: Seitenzahl + Massen",
          pi.get("pages") == 3 and len(pi.get("groessen") or []) == 3
          and all(g[0] > 100 and g[1] > 100 for g in pi["groessen"]), str(pi))
    r = requests.get(f"{BASE}/api/druckseite/{pdid}?nr=0&dpi=150", timeout=30)
    drv = _PILImage.open(io.BytesIO(r.content))
    b0, h0 = pi["groessen"][0]
    check("druckseite: Pixel = Seitenmasse x dpi (150)",
          r.headers.get("content-type") == "image/png"
          and abs(drv.size[0] - b0 / 72.0 * 150) < 3 and abs(drv.size[1] - h0 / 72.0 * 150) < 3,
          f"{drv.size} vs {b0}x{h0}pt")
    r = requests.get(f"{BASE}/api/druckseite/{pdid}?nr=0&dpi=150&fmt=jpg&q=85", timeout=30)
    djv = _PILImage.open(io.BytesIO(r.content))
    check("druckseite fmt=jpg: JPEG mit gleichen Massen",
          r.headers.get("content-type") == "image/jpeg"
          and abs(djv.size[0] - b0 / 72.0 * 150) < 3 and abs(djv.size[1] - h0 / 72.0 * 150) < 3,
          f"{r.headers.get('content-type')} {djv.size}")
    r = requests.get(f"{BASE}/api/druckseite/{pdid}?nr=0&dpi=150&grau=1", timeout=30)
    dgv = _PILImage.open(io.BytesIO(r.content))
    check("druckseite grau=1: Graustufen-PNG gleicher Masse (S/W-Druck laeuft serverseitig)",
          r.headers.get("content-type") == "image/png" and dgv.mode == "L"
          and abs(dgv.size[0] - b0 / 72.0 * 150) < 3 and abs(dgv.size[1] - h0 / 72.0 * 150) < 3,
          f"{r.headers.get('content-type')} {dgv.mode} {dgv.size}")
    # Annotationen muessen im Druckbild liegen (annots=True): Stempel setzen und
    # seine Farbe an der Stempelmitte nachweisen. Eigene Wegwerf-Signatur, denn
    # ts1 wird frueher in der Suite umbenannt.
    buf2 = io.BytesIO()
    _PILImage.new("RGBA", (300, 100), (20, 60, 160, 255)).save(buf2, "PNG")
    dsig = requests.post(f"{BASE}/api/signature/upload",
                         files={"file": ("DruckSig.png", buf2.getvalue(), "image/png")},
                         data={"remove_bg": "0"}, timeout=10).json()["file"]
    r = requests.post(f"{BASE}/api/stamp/{pdid}", data={
        "page": "0", "x": "100", "y": "100", "width": "140", "fname": dsig}, timeout=10)
    assert r.ok and r.json().get("ok"), r.text
    r = requests.get(f"{BASE}/api/druckseite/{pdid}?nr=0&dpi=150", timeout=30)
    da = _PILImage.open(io.BytesIO(r.content)).convert("RGB")
    k = (int((100 + 70) / 72.0 * 150), int((100 + 23) / 72.0 * 150))
    pr = da.getpixel(k)
    check("druckseite enthaelt Annotationen (Stempel blau an der Mitte)",
          pr[0] < 100 and pr[2] > 120, f"{pr} @ {k}")
    # v0.21.26: annots=0 druckt pures Papier (Druckdialog-Option "ohne
    # Markierungen") - der Stempel muss WEG sein
    r = requests.get(f"{BASE}/api/druckseite/{pdid}?nr=0&dpi=150&annots=0", timeout=30)
    oh = _PILImage.open(io.BytesIO(r.content)).convert("RGB")
    pr2 = oh.getpixel(k)
    check("druckseite annots=0: Stempel weg (weiss)",
          r.headers.get("content-type") == "image/png" and pr2[0] > 230 and pr2[1] > 230,
          f"{pr2} @ {k}")

    # ---------- v0.21.29: Doppel-Save-Korruption (Nutzer-Fund 23.10.2026:
    # PDF nach Signatur + Speichern unlesbar, "Seite 1 von 0", PDFgear liest es) ----------
    # PyMuPDF 1.28.2: der ZWEITE inkrementelle Save am selben Document schreibt
    # dem neuen xref einen /Prev-SELBSTverweis - die Kette laeuft im Kreis,
    # MuPDF sieht 0 Seiten. Der Server oeffnet deshalb nach JEDEM Speichern
    # neu (der naechste saveIncr ist immer wieder der erste) und heilt
    # Bestandsdateien beim Oeffnen per xref-Byte-Patch.
    import re as _re
    import pymupdf as _pm
    r = requests.post(f"{BASE}/api/save/{pdid}", timeout=15).json()
    pdfpfad = r.get("path", "")
    r = requests.post(f"{BASE}/api/save/{pdid}", timeout=15).json()
    dd = _pm.open(pdfpfad)
    doppel_ok = dd.page_count == pd["pages"] and r.get("ok")
    dseiten = dd.page_count
    dd.close()
    check("Doppel-Save: Plattendatei bleibt lesbar (kein /Prev-Selbstverweis)",
          doppel_ok, f"pages={dseiten}")

    # Korruption gezielt nachbauen (Byte-Ebene, unabhaengig von der Server-
    # PyMuPDF-Version): /Prev des LETZTEN xref auf dessen eigene Position
    data = open(pdfpfad, "rb").read()
    starts = [int(m.group(1)) for m in _re.finditer(rb"startxref\s+(\d+)", data)]
    block = data[starts[-1]:starts[-1] + 600]
    pm_ = _re.search(rb"/Prev\s+(\d+)", block)
    if pm_:
        a, b = pm_.span(1)
        open(pdfpfad, "wb").write(data[:starts[-1] + a] + str(starts[-1]).encode()
                                  + data[starts[-1] + b:])
        rk = requests.get(f"{BASE}/api/open", params={"q": pdfpfad}, timeout=10).json()
        check("Korrupte Datei (/Prev-Selbstverweis) beim Oeffnen geheilt",
              rk.get("pages") == pd["pages"], str(rk.get("pages")))
        requests.post(f"{BASE}/api/save/{rk['id']}", timeout=15)
        dd = _pm.open(pdfpfad)
        check("Nach Speichern ist die Datei dauerhaft geheilt",
              dd.page_count == pd["pages"], f"pages={dd.page_count}")
        dd.close()
    else:
        check("Korruptions-Nachbau moeglich (letztes xref hat /Prev)", False, "")

    # --- v0.21.51: Speichern auf schreibgeschuetztem Ziel (Mail-Anhang-Falle) ---
    # Repro: aus einer Mail geoeffnetes PDF liegt read-only/gesperrt im Temp-
    # Ordner. Frueher: saveIncr-Fehler -> neu_schreiben schloss das Dokument,
    # das move aufs Ziel schlug fehl -> GESCHLOSSENES Doc im Store, danach
    # starben alle Folgerequests mit 500 (in der UI kippte sogar "Speichern
    # unter" still beim .json()-Parse der Text-500). Jetzt: 423 zielgesperrt,
    # Dokument bleibt unangetastet funktionsfaehig.
    import pymupdf as _pm
    ro_pfad = os.path.join(FIXDIR, "pw_test_readonly.pdf")
    rsrc = _pm.open()
    rsrc.new_page().insert_text((72, 90), "Mail-Anhang", fontsize=12)
    rsrc.save(ro_pfad)
    rsrc.close()
    rod = requests.get(BASE + "/api/open", params={"q": ro_pfad}, timeout=10).json()
    roid = rod["id"]
    requests.post(f"{BASE}/api/annot/text/{roid}", data={
        "page": "0", "rect": "[100,100,260,132]", "text": "Anmerkung",
        "size": "16", "font": "helv", "color": "0,0,0"}, timeout=10)
    os.chmod(ro_pfad, 0o444)   # Windows: setzt das read-only-Attribut
    r = requests.post(f"{BASE}/api/save/{roid}", timeout=15)
    check("Save auf read-only-Ziel: 423 statt Kollaps", r.status_code == 423,
          f"{r.status_code} {r.text[:80]}")
    h = requests.get(f"{BASE}/api/hasannots/{roid}", timeout=10)
    check("Nach 423 lebt das Dokument (hasannots 200, any=true)",
          h.status_code == 200 and h.json().get("any") is True, f"{h.status_code} {h.text[:80]}")
    os.chmod(ro_pfad, 0o666)   # Schreibschutz aufheben: gleicher did speichert normal
    r = requests.post(f"{BASE}/api/save/{roid}", timeout=15)
    check("Nach Aufheben: normales Speichern ok", r.ok and r.json().get("ok"),
          f"{r.status_code} {r.text[:80]}")
    vdoc = _pm.open(ro_pfad)
    check("Anmerkung steht danach in der Datei",
          any(a.type[1] == "FreeText" for p in vdoc for a in (p.annots() or [])), "")
    vdoc.close()

    # ---------- v0.21.60: Freitext-Kasten folgt dem Text (Nutzer-Fund: im Editor
    # um eine Zeile ergaenzter Text zeigte nach dem Verlassen nur noch Zeile 1) ----------
    # Wurzel: annot_text behielt bei xref>0 stur das Rect der ALTEN Annotation
    # ("Groesse via Move aendern") - zugefuegte Zeile, groessere Schrift oder
    # laengere Zeile fielen aus dem Kasten (Overlay overflow:hidden, der AP clippt
    # an seiner BBox). Jetzt: das GESENDETE Rect gilt, der Server hebt es nie
    # unter den Platzbedarf (_txt_bedarf, echte Schriftmetriken), und der
    # Undo-Eintrag merkt den wahren Vorher-Zustand. Zweiter Fund derselben
    # Familie: das Undo einer Text-Verschiebung liess MuPDFs Standard-AP stehen
    # (Zeichenabstand weg, fremdes Zeilenraster - im Overlay unsichtbar).
    kx_pfad = os.path.join(FIXDIR, "pw_test_kasten.pdf")
    kx = _pm.open()
    kx.new_page()
    kx.save(kx_pfad)
    kx.close()
    kxd = requests.get(BASE + "/api/open", params={"q": kx_pfad}, timeout=10).json()
    kdid = kxd["id"]

    def ktext(xref, rect, txt, size=11, **mehr):
        data = {"page": "0", "rect": str(rect), "text": txt, "size": str(size), "xref": str(xref),
                "font": "helv", "color": "0,0,0"}
        data.update({k: str(v) for k, v in mehr.items()})
        return requests.post(f"{BASE}/api/annot/text/{kdid}", data=data, timeout=10).json()

    def kinfo(xref):
        return next((a for a in requests.get(f"{BASE}/api/annots/{kdid}/0", timeout=10).json()
                     if a["xref"] == xref), {})

    # Nutzerablauf: Einzeiler (Klick-Pfad 140x16) -> Doppelklick -> Zeile dazu -> verlassen
    r = ktext(0, [100, 100, 240, 116], "Dies ist ein Text.")
    kx1 = r.get("xref")
    i1 = kinfo(kx1)
    check("Kasten: Einzeiler angelegt (140x16)",
          r.get("ok") and abs(i1.get("rect", [0] * 4)[3] - 116) < 0.01, str(i1))
    r = ktext(kx1, [100, 100, 240, 128.6], "Dies ist ein Text.\r\nTest 1234")   # wie FormData liefert: CRLF
    kx2 = r.get("xref")
    i2 = kinfo(kx2)
    check("Kasten: Re-Edit + Zeile -> Hoehe 28.6, 2 Zeilen, einheitlich LF",
          abs(i2.get("rect", [0] * 4)[3] - 128.6) < 0.01 and i2.get("rect", [0] * 4)[:2] == [100.0, 100.0]
          and i2.get("text") == "Dies ist ein Text.\nTest 1234", str(i2))
    # Sicherheitsnetz fuer alle Aufrufer (alter Client, Formatleiste): zu kleines Rect
    r = ktext(kx2, [100, 100, 240, 116], "Eins\nZwei\nDrei")
    kx3 = r.get("xref")
    i3 = kinfo(kx3)
    check("Kasten: zu kleines gesendetes Rect wird auf den Bedarf gehoben (3 Zeilen >= 42.9)",
          i3.get("rect", [0] * 4)[3] - i3.get("rect", [9] * 4)[1] >= 42.9 - 0.01, str(i3))
    klang = "Dies ist eine sehr viel laengere Zeile als der Kasten urspruenglich breit war."
    r = ktext(kx3, [100, 100, 240, 128.6], klang)
    kx4 = r.get("xref")
    i4 = kinfo(kx4)
    kbreite = _pm.get_text_length(klang, fontname="helv", fontsize=11)
    check("Kasten: laengere Zeile -> Breite waechst auf Messung+12",
          i4.get("rect", [0] * 4)[2] - i4.get("rect", [9] * 4)[0] >= kbreite + 12 - 0.01 and kbreite + 12 > 140,
          f"{i4.get('rect')} messung={kbreite:.1f}")
    r = ktext(kx4, [100, 100, i4["rect"][2] - i4["rect"][0] + 100, 128.6], "Gross", size=40)
    kx5 = r.get("xref")
    i5 = kinfo(kx5)
    check("Kasten: Schrift 40 pt -> Hoehe >= 52",
          i5.get("size") == 40 and i5.get("rect", [0] * 4)[3] - i5.get("rect", [9] * 4)[1] >= 52 - 0.01, str(i5))
    # Kuerzer wieder: die Hoehe darf schrumpfen (gesendetes Rect gilt), nie unter den Bedarf
    r = ktext(kx5, [100, 100, 240, 116], "Kurz")
    kx6 = r.get("xref")
    i6 = kinfo(kx6)
    check("Kasten: kuerzerer Text -> gesendetes 140x16 gilt (kein Zwangs-Alt-Rect)",
          abs(i6.get("rect", [0] * 4)[3] - 116) < 0.01 and abs(i6.get("rect", [0] * 4)[2] - 240) < 0.01, str(i6))
    r = ktext(kx6, [100, 100, 150, 116], "Kurz\nZwei")
    kx7 = r.get("xref")
    i7 = kinfo(kx7)
    check("Kasten: unter dem Bedarf liegendes Rect -> Server hebt an (2 Zeilen >= 28.6)",
          i7.get("rect", [0] * 4)[3] - i7.get("rect", [9] * 4)[1] >= 28.6 - 0.01, str(i7))
    u = requests.post(f"{BASE}/api/undo/{kdid}", timeout=10).json()
    kliste = requests.get(f"{BASE}/api/annots/{kdid}/0", timeout=10).json()
    kalt = next((a for a in kliste if a.get("text") == "Kurz"), {})
    check("Kasten: Undo stellt den wahren Vorher-Zustand wieder (Text + Rect 140x16), neuer xref weg",
          u.get("undone") and not any(a["xref"] == kx7 for a in kliste)
          and abs(kalt.get("rect", [0] * 4)[3] - 116) < 0.01 and abs(kalt.get("rect", [0] * 4)[2] - 240) < 0.01,
          f"{u} {kalt}")
    # Zeilenraster eines ersetzten Originaltexts (leading) bei 3 Zeilen: das Overlay
    # braucht n x leading, der AP 1,15 Groesse + (n-1) x leading
    r = ktext(0, [300, 300, 440, 334], "Eins\nZwei\nDrei", size=12, spacing="2.5", leading="16")
    kg = r.get("xref")
    ig = kinfo(kg)
    check("Kasten: Leading 16 bei 3 Zeilen -> Hoehe >= 49.5, leading + spacing bleiben",
          ig.get("leading") == 16 and abs(ig.get("spacing", 0) - 2.5) < 0.01
          and ig.get("rect", [0] * 4)[3] - ig.get("rect", [9] * 4)[1] >= 49.5 - 0.01, str(ig))
    # Undo einer Verschiebung: vorher stand danach MuPDFs Standard-AP im Objekt
    requests.post(f"{BASE}/api/annot/move/{kdid}", data={
        "page": "0", "xref": str(kg), "rect": "[310,310,450,344]"}, timeout=10)
    requests.post(f"{BASE}/api/undo/{kdid}", timeout=10)
    ig = kinfo(kg)
    check("Kasten: Undo Verschiebung - Rect zurueck", abs(ig.get("rect", [9] * 4)[0] - 300) < 0.01, str(ig))
    # Datei-Blick: Nutzerablauf nochmal (Einzeiler -> +Zeile) und SPEICHERN
    r = ktext(0, [100, 600, 240, 616], "Zeile eins")
    kp1 = r.get("xref")
    r = ktext(kp1, [100, 600, 240, 628.6], "Zeile eins\nZeile zwei")
    kp2 = r.get("xref")
    ip2 = kinfo(kp2)
    requests.post(f"{BASE}/api/save/{kdid}", timeout=15)
    kdoc = _pm.open(kx_pfad)
    khoch = 0.0
    kdunkel = 0
    kbbox_h = 0.0
    kap_ok = False
    kundo_ap = None
    for ka in kdoc[0].annots() or []:
        if ka.type[1] != "FreeText":
            continue
        _t, kapw = kdoc.xref_get_key(ka.xref, "AP/N")
        kapx = int(kapw.split()[0])
        kst = kdoc.xref_stream(kapx) or b""
        if "Zeile zwei" in (ka.info.get("content") or ""):
            khoch = ka.rect.height
            # Pruefband UNABHAENGIG vom (evtl. zu kleinen) Kasten, aus der Textmetrik:
            # unter Zeile 1 (14,3) bis Kastenende (28,6) ab Seitenkante 600 - dort
            # stehen die Buchstaben der 2. Zeile. Aus dem Kasten abgeleitet mass der
            # Check am alten Stand Zeile-1-Reste im 16-pt-Kasten und passte zufaellig.
            kband = _pm.Rect(ka.rect.x0, 614.5, ka.rect.x1, 628.6)
            kpm = kdoc[0].get_pixmap(dpi=150, clip=kband, annots=True)
            kdunkel = sum(1 for i in range(1, len(kpm.samples), 3) if kpm.samples[i] < 128)
        if "Eins" in (ka.info.get("content") or ""):
            kobj = kdoc.xref_object(kapx, compressed=False)
            try:
                kz = [float(v) for v in kobj.split("/BBox [")[1].split("]")[0].split()]
                kbbox_h = kz[3] - kz[1]
            except Exception:
                kbbox_h = 0.0
            kap_ok = b"2.5 Tc" in kst and kst.count(b" Tm") == 3   # Abstand + 3 Zeilen im Raster
            kundo_ap = (b"2.5 Tc" in kst, b"/Helv" not in kst)
    kdoc.close()
    check("Kasten: Datei-Blick - Zeile 2 hat Farbe dort, wo sie steht (annots=True, 614,5-628,6)",
          abs(khoch - 28.6) < 0.05 and kdunkel > 200, f"h={khoch:.1f} dunkel={kdunkel}")
    check("Kasten: AP-BBox im gespeicherten Objekt so hoch wie der Bedarf (alle Zeilen darin)",
          kbbox_h >= 49.5 - 0.01, f"bbox_h={kbbox_h:.1f}")
    check("Kasten: AP traegt Tc 2.5 und 3 Zeilen im Raster 16", kap_ok, "")
    check("Kasten: Undo Verschiebung - eigener AP bleibt (Tc 2.5, kein Standard-/Helv-AP)",
          kundo_ap == (True, True), str(kundo_ap))
    # Einbrennen: Zeile 2 ist dann Seiteninhalt (Raster ohne Annotationen) - dasselbe
    # metrische Pruefband wie oben
    requests.post(f"{BASE}/api/save/{kdid}?flatten=1", timeout=20)
    kdoc = _pm.open(kx_pfad)
    kr = ip2["rect"]
    kband = _pm.Rect(kr[0], kr[1] + 14.5, kr[2], kr[1] + 28.6)
    kpm = kdoc[0].get_pixmap(dpi=150, clip=kband, annots=False)
    kdunkel2 = sum(1 for i in range(1, len(kpm.samples), 3) if kpm.samples[i] < 128)
    kdoc.close()
    check("Kasten: Einbrennen - Zeile 2 ist Seiteninhalt (Farbe im Pruefband)", kdunkel2 > 200,
          f"dunkel={kdunkel2}")

    # ---------- v0.22.0: PDF komprimieren (Nutzer-Wunsch: Datei verkleinern) ----------
    # Kompression arbeitet NUR auf einer Kopie im Temp: das Original bleibt bytegleich,
    # read-only-Originale sind kein Hindernis, ohne Ersparnis wird nichts geschrieben.
    # Stufenwerte gemessen an PyMuPDF 1.28.2 (siehe KOMP_STUFEN in server.py).
    import io as _io, re as _re, hashlib as _hl, glob as _gl, random as _rnd
    import pymupdf as _pm
    from PIL import Image as _PILImage, ImageDraw as _PILD, ImageFont as _PILF
    kp_out = os.path.join(FIXDIR, "komp_" + time.strftime("%H%M%S"))   # je Lauf eindeutig (Server haelt Dateien offen)
    os.makedirs(kp_out, exist_ok=True)
    kp_t0 = time.time()

    def kp_mb(n):
        return "%.2f MB" % (n / 1e6)

    def kp_md5(p):
        with open(p, "rb") as f:
            return _hl.md5(f.read()).hexdigest()

    def kp_rausch(w, h, seed):
        rng = _rnd.Random(seed)
        return _PILImage.merge("RGB", [_PILImage.frombytes("L", (w, h), rng.randbytes(w * h)) for _ in range(3)])

    def kp_foto(w=2480, h=3508):
        """Dokument im Foto: Farbverlauf + Korn + weisses Blatt mit Text (300 dpi)."""
        verl = _PILImage.new("RGB", (w, h)); dv = _PILD.Draw(verl)
        for y in range(0, h, 64):
            t = y / h
            dv.rectangle([0, y, w, y + 64], fill=(int(40 + 180 * t), int(90 + 60 * (1 - t)), int(160 - 120 * t)))
        dv.rectangle([300, 600, 2180, 2900], fill=(250, 250, 250))
        f = _PILF.load_default(size=40)
        for i in range(28):
            dv.text((420, 700 + i * 70), "Dokument-Zeile %02d - lesbar bis zur letzten Feinheit rnrm il1" % (i + 1),
                    fill=(10, 10, 10), font=f)
        return _PILImage.blend(verl, kp_rausch(w, h, 11), 0.12)

    def kp_sw(w=2480, h=3508):
        """Schwarz-weiss-Textscan 300 dpi mit Koernung (1-bit): darf nie unter 150 dpi fallen."""
        rng = _rnd.Random(5)
        im = _PILImage.new("L", (w, h), 255); d = _PILD.Draw(im)
        f34, f22 = _PILF.load_default(size=34), _PILF.load_default(size=22)
        y = 260
        for i in range(46):
            d.text((200, y), "Zeile %02d: Sehr feiner Scanner-Text mit duennen Strichen, rnrm il1 . : ; O0" % (i + 1),
                   fill=0, font=f34 if i % 3 else f22)
            y += 66
        px = im.load()
        for _ in range(int(w * h * 0.003)):
            px[rng.randrange(w), rng.randrange(h)] = rng.randrange(0, 40)
        d.ellipse([1500, 2200, 2200, 2900], outline=90, width=9)
        return im.convert("1")

    def kp_bauen(pfad):
        d = _pm.open()
        pg = d.new_page(width=595, height=842); b = _io.BytesIO(); kp_foto().save(b, "PNG"); pg.insert_image(pg.rect, stream=b.getvalue())
        pg = d.new_page(width=595, height=842); b = _io.BytesIO(); kp_sw().save(b, "PNG"); pg.insert_image(pg.rect, stream=b.getvalue())
        pg = d.new_page(width=595, height=842)
        im = _PILImage.new("RGB", (1240, 1754), (255, 255, 255)); dd = _PILD.Draw(im)
        dd.rectangle([0, 0, 1240, 80], fill=(32, 64, 120))
        f18 = _PILF.load_default(size=18)
        for i in range(22):
            dd.rectangle([30, 120 + i * 70, 430 + (i * 53 % 500), 150 + i * 70], fill=(230, 236, 245), outline=(120, 140, 170))
            dd.text((44, 125 + i * 70), "Zeile %d - Schriftzug im Bild, fein: rnrm il1 0O" % (i + 1), fill=(20, 20, 20), font=f18)
        b = _io.BytesIO(); im.save(b, "JPEG", quality=60); pg.insert_image(pg.rect, stream=b.getvalue())
        w = _pm.Widget(); w.field_type = _pm.PDF_WIDGET_TYPE_TEXT; w.field_name = "Name"
        w.rect = _pm.Rect(60, 420, 260, 440); w.field_value = "Guido"
        d[0].add_widget(w)
        d.set_toc([[1, "Erste Seite", 1], [1, "Zweite", 2]])
        d.save(pfad, deflate=True); d.close()

    def kp_ann_seite(pfad):
        d = _pm.open(pfad)
        r = [sum(1 for _ in (d[i].annots() or [])) for i in range(d.page_count)]
        d.close()
        return r

    def kp_blick(pfad):
        """Datei-Blick (nicht Server-Sicht): Annotationen mit Marker, /C und AP-Text, Felder, Bilder."""
        d = _pm.open(pfad)
        ann, felder = [], []
        for i in range(d.page_count):
            pg = d[i]
            for a in (pg.annots() or []):
                ap = ""
                try:
                    m = _re.search(r"(\d+) 0 R", d.xref_get_key(a.xref, "AP")[1])
                    if m:
                        ap = d.xref_stream(int(m.group(1))).decode("latin-1")
                except Exception:
                    pass
                ann.append({"typ": a.type[1], "nm": a.info.get("id") or "", "C": d.xref_get_key(a.xref, "C")[1],
                            "ap": ap, "text": a.info.get("content") or ""})
            for w in (pg.widgets() or []):
                felder.append((w.field_name, w.field_value))
        r = {"pages": d.page_count, "toc": d.get_toc(), "ann": ann, "felder": felder,
             "bilder": [(im[2], im[3], im[4], im[8]) for i in range(d.page_count) for im in d.get_page_images(i, full=True)]}
        d.close()
        return r

    def kp_offnen(pfad):
        return requests.get(f"{BASE}/api/open", params={"q": pfad}, timeout=60).json()["id"]

    def kp_komp(did, **daten):
        return requests.post(f"{BASE}/api/compress/{did}", data=daten, timeout=600)

    def kp_objekte(did):
        """Freetext (gruen), Form (rot/gelb), Markierung (gelb), Stempel - ungespeichert im RAM."""
        requests.post(f"{BASE}/api/annot/text/{did}", data={"page": 0, "rect": "[60,60,260,80]", "text": "Komprimier-Test",
                                                            "size": 12, "font": "helv", "color": "0,0.6,0"}, timeout=15)
        requests.post(f"{BASE}/api/annot/shape/{did}", data={"page": 0, "typ": "rect", "rect": "[60,300,260,380]", "breite": 2,
                                                             "farbe": "FF0000", "fuellung": "FFFF00", "deckkraft": 100}, timeout=15)
        requests.post(f"{BASE}/api/annot/markup/{did}", data={"page": 0, "art": "h", "quads": "[[100,200,300,215]]",
                                                              "farbe": "FFD300", "deckkraft": 40}, timeout=15)
        requests.post(f"{BASE}/api/stamp/{did}", data={"page": 0, "x": 300, "y": 600, "width": 140, "fname": kp_sig}, timeout=15)

    kp_scan = os.path.join(kp_out, "komp_scan.pdf")
    kp_bauen(kp_scan)
    kp_vor = kp_md5(kp_scan)
    # Wegwerf-Signatur fuer den Stempel (faellt unten unter die Aufraeumliste)
    kp_sig_im = _PILImage.new("RGBA", (240, 90), (0, 0, 0, 0)); kp_ds = _PILD.Draw(kp_sig_im)
    kp_ds.line([(10, 60), (60, 15), (90, 70), (140, 20), (230, 55)], fill=(200, 20, 20, 255), width=5)
    kp_sb = _io.BytesIO(); kp_sig_im.save(kp_sb, "PNG")
    r = requests.post(f"{BASE}/api/signature/upload", files={"file": ("KompSig.png", kp_sb.getvalue(), "image/png")},
                      data={"remove_bg": "0", "name": "KompSig"}, timeout=20)
    check("Kompression: Wegwerf-Signatur hochgeladen", r.ok, f"status={r.status_code}")
    kp_sig = r.json().get("file") if r.ok else "KompSig.png"

    # --- Info ---
    kp_did = kp_offnen(kp_scan)
    r = requests.get(f"{BASE}/api/compress/info/{kp_did}", timeout=30)
    kpi = r.json() if r.ok else {}
    check("Kompression: Info liefert Dateigroesse", r.ok and kpi.get("bytes") == os.path.getsize(kp_scan), f"status={r.status_code} {kpi}")
    check("Kompression: Info Seiten + Bilder + Ordner", kpi.get("pages") == 3 and kpi.get("bilder") == 3 and kpi.get("ordner") == kp_out, str(kpi))
    check("Kompression: Info nicht gesperrt", r.ok and kpi.get("gesperrt") is None and kpi.get("hinweis") is None, str(kpi))
    kp_objekte(kp_did)
    r = requests.get(f"{BASE}/api/hasannots/{kp_did}", timeout=30)
    check("Kompression: 4 ungespeicherte Objekte im RAM", r.ok and r.json().get("any") is True and kp_ann_seite(kp_scan) == [0, 0, 0], r.text[:120])

    # --- Stufe Kompakt in neue Datei ---
    kp_ziel = os.path.join(kp_out, "komp_k3.pdf")
    r = kp_komp(kp_did, stufe=3, grau=0, path=kp_ziel)
    kpj = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    check("Kompression: Stufe Kompakt - 200 + geschrieben", r.status_code == 200 and kpj.get("geschrieben") is True, f"status={r.status_code} {str(kpj)[:200]}")
    check("Kompression: Groessen gemeldet (Original/Ergebnis)", kpj.get("alt_bytes") == os.path.getsize(kp_scan) and kpj.get("neu_bytes") == os.path.getsize(kp_ziel), str(kpj))
    check("Kompression: Ergebnis deutlich kleiner", kpj.get("geschrieben") is True and 0 < kpj.get("neu_bytes", 1) < os.path.getsize(kp_scan) * 0.2, f"{kp_mb(kpj.get('neu_bytes', 0))} von {kp_mb(os.path.getsize(kp_scan))}")
    check("Kompression: Original bytegleich (MD5)", kp_md5(kp_scan) == kp_vor)
    check("Kompression: Stufe/Graustufen/Ziel gemeldet", kpj.get("stufe") == 3 and kpj.get("grau") is False and kpj.get("ziel_erreicht") is None, str(kpj))
    check("Kompression: Prozent plausibel", 80 < float(kpj.get("prozent", 0)) <= 100, str(kpj.get("prozent")))
    check("Kompression: neue Datei ist Arbeitsdokument", requests.get(f"{BASE}/api/current", timeout=15).json().get("name") == "komp_k3.pdf")
    kp_nach = kp_blick(kp_ziel)
    check("Kompression: Seitenzahl + Lesezeichen erhalten", kp_nach["pages"] == 3 and len(kp_nach["toc"]) == 2, str(kp_nach["toc"]))
    check("Kompression: ungespeicherte Objekte sind in der Datei", kp_ann_seite(kp_ziel) == [4, 0, 0], str(kp_ann_seite(kp_ziel)))
    check("Kompression: Formularfeld-Wert erhalten", kp_nach["felder"] == [("Name", "Guido")], str(kp_nach["felder"]))
    kp_ft = [a for a in kp_nach["ann"] if a["typ"] == "FreeText"]
    check("Kompression: Freitext-Marker + Text unveraendert", bool(kp_ft) and kp_ft[0]["nm"].split(":")[3] == "0.0,0.6,0.0" and kp_ft[0]["text"] == "Komprimier-Test", str(kp_ft[:1]))
    check("Kompression: Bilder umkodiert (JPEG/FAX)", all(b[3] in ("DCTDecode", "CCITTFaxDecode") for b in kp_nach["bilder"]), str(kp_nach["bilder"]))
    check("Kompression: Foto auf 72 dpi (595x842)", any(b[0] == 595 and b[1] == 842 for b in kp_nach["bilder"]), str(kp_nach["bilder"]))
    check("Kompression: Schwarz-weiss-Scan nie unter 150 dpi", any(b[2] == 1 and b[0] >= 1240 for b in kp_nach["bilder"]), str(kp_nach["bilder"]))
    kp_st = [a for a in kp_nach["ann"] if a["typ"] == "Stamp"]
    check("Kompression: Stempel-Bild aus der PNG (kein JPEG-Umkodieren)", bool(kp_st) and "/Img0 Do" in kp_st[0]["ap"], str([a["ap"][:60] for a in kp_st]))
    r = requests.get(f"{BASE}/api/page/{kp_did}/0", params={"dpi": 50}, timeout=60)
    check("Kompression: Server rendert nach Dokumentwechsel", r.status_code == 200 and r.content[:4] == b"\x89PNG", f"status={r.status_code}")
    r = requests.get(f"{BASE}/api/annots/{kp_did}/0", timeout=30)
    kpa = r.json() if r.ok else []
    kp_te = [a for a in kpa if a["type"] == "text"]
    check("Kompression: Overlay-Liste komplett (4 Objekte)", r.ok and len(kpa) == 4, f"status={r.status_code} {str(kpa)[:160]}")
    check("Kompression: Freitext-Farbe aus dem Marker", bool(kp_te) and all(abs(kp_te[0]["color"][k] - [0, 0.6, 0][k]) < 1e-6 for k in range(3)), str(kp_te[:1]))
    check("Kompression: Stempel in Overlay-Liste", any(a["type"] == "sign" and a["file"] == kp_sig for a in kpa), str(kpa)[:160])
    r = requests.post(f"{BASE}/api/undo/{kp_did}", timeout=30)
    check("Kompression: Undo-Stapel geleert", r.ok and r.json().get("undone") is False, r.text[:100])
    kpi2 = requests.get(f"{BASE}/api/compress/info/{kp_did}", timeout=30).json()
    check("Kompression: Info zeigt die neue Datei", kpi2.get("bytes") == os.path.getsize(kp_ziel) and kpi2.get("ordner") == kp_out, str(kpi2))

    # --- keine Ersparnis: nichts schreiben ---
    kp_kein = os.path.join(kp_out, "komp_keine.pdf")
    r = kp_komp(kp_did, stufe=0, grau=0, path=kp_kein)
    kpj = r.json()
    check("Kompression: Verlustfrei auf kompakter Datei - geschrieben=false", r.ok and kpj.get("geschrieben") is False and kpj.get("grund") == "keine_ersparnis", f"status={r.status_code} {str(kpj)[:160]}")
    check("Kompression: keine Ersparnis - KEINE Zieldatei", not os.path.exists(kp_kein))
    check("Kompression: keine Ersparnis - Arbeitsdokument unveraendert", requests.get(f"{BASE}/api/current", timeout=15).json().get("name") == "komp_k3.pdf")

    # --- Zielgroesse ---
    kp_d2 = kp_offnen(kp_scan)
    r = kp_komp(kp_d2, ziel_mb=100, path=os.path.join(kp_out, "komp_ziel_gross.pdf"))
    kpj = r.json()
    check("Kompression: Ziel weit ueber Original - bereits klein, nichts geschrieben", kpj.get("geschrieben") is False and kpj.get("grund") == "bereits_klein" and kpj.get("ziel_erreicht") is True, str(kpj))
    kp_z20 = os.path.join(kp_out, "komp_ziel_20.pdf")
    r = kp_komp(kp_d2, ziel_mb=20, path=kp_z20)
    kpj = r.json()
    check("Kompression: Ziel 20 MB - mildeste Stufe (Hohe Qualität) gewaehlt", kpj.get("geschrieben") is True and kpj.get("stufe") == 1 and kpj.get("grau") is False and kpj.get("ziel_erreicht") is True, str(kpj))
    check("Kompression: Ziel 20 MB - Ergebnis unter Limit, Foto auf 150 dpi", os.path.getsize(kp_z20) <= 20e6 and any(b[0] == 1240 for b in kp_blick(kp_z20)["bilder"]), kp_mb(os.path.getsize(kp_z20)))
    kp_d3 = kp_offnen(kp_scan)
    r = kp_komp(kp_d3, ziel_mb=0.05, path=os.path.join(kp_out, "komp_ziel_klein.pdf"))
    kpj = r.json()
    check("Kompression: unerreichbares Ziel - kleinste Stufe, gemeldet", kpj.get("stufe") == 3 and kpj.get("ziel_erreicht") is False and kpj.get("geschrieben") is True, str(kpj))

    # --- Graustufen: Farbquellen der eigenen Objekte folgen ---
    kp_d4 = kp_offnen(kp_scan)
    kp_objekte(kp_d4)
    kp_grau = os.path.join(kp_out, "komp_grau.pdf")
    r = kp_komp(kp_d4, stufe=2, grau=1, path=kp_grau)
    kpj = r.json()
    check("Kompression: Graustufen - 200 + geschrieben + grau", r.ok and kpj.get("geschrieben") is True and kpj.get("grau") is True, f"status={r.status_code} {str(kpj)[:160]}")
    kpg = kp_blick(kp_grau)
    kp_ftg = [a for a in kpg["ann"] if a["typ"] == "FreeText"][0]
    kp_grau_farbe = kp_ftg["nm"].split(":")[3]
    check("Kompression: Graustufen - Freitext-Marker grau (r=g=b)", len(set(kp_grau_farbe.split(","))) == 1, kp_ftg["nm"])
    kp_m = _re.search(r"([\d.]+) ([\d.]+) ([\d.]+) rg", kp_ftg["ap"])
    check("Kompression: Graustufen - Freitext-AP traegt dieselbe Graufarbe", bool(kp_m) and all(abs(float(kp_m.group(k)) - float(kp_grau_farbe.split(",")[0])) < 1e-3 for k in (1, 2, 3)), kp_ftg["ap"][:100])
    kp_sh = [a for a in kpg["ann"] if a["typ"] == "Square"][0]
    kp_shteile = kp_sh["nm"].split(":")
    check("Kompression: Graustufen - Form-Marker (Strich + Fuellung) grau", len(kp_shteile) >= 5 and len({kp_shteile[3][j:j + 2] for j in (0, 2, 4)}) == 1 and len({kp_shteile[4][j:j + 2] for j in (0, 2, 4)}) == 1, kp_sh["nm"])
    kp_mc = _re.search(r"\[([\d.]+) ([\d.]+) ([\d.]+)\]", kp_sh["C"] or "")
    check("Kompression: Graustufen - Form-/C grau", bool(kp_mc) and len(set(kp_mc.groups())) == 1, kp_sh["C"])
    kp_mk = [a for a in kpg["ann"] if a["typ"] == "Highlight"][0]
    kp_mkc = _re.search(r"\[([\d.]+) ([\d.]+) ([\d.]+)\]", kp_mk["C"])
    check("Kompression: Graustufen - Markierungs-/C grau + AP grau", bool(kp_mkc) and len(set(kp_mkc.groups())) == 1 and " rg" in kp_mk["ap"], f"{kp_mk['C']} | {kp_mk['ap'][:80]}")
    kp_stg = [a for a in kpg["ann"] if a["typ"] == "Stamp"]
    check("Kompression: Graustufen - Stempel aus der PNG (bild behalten)", bool(kp_stg) and "/Img0 Do" in kp_stg[0]["ap"], str([a["ap"][:60] for a in kp_stg]))
    kd = _pm.open(kp_grau)
    kpix = kd[0].get_pixmap(dpi=40, annots=False)
    kp_farbe = max(abs(kpix.samples[i] - kpix.samples[i + 1]) + abs(kpix.samples[i + 1] - kpix.samples[i + 2]) for i in range(0, len(kpix.samples), 3 * 997))
    kpix2 = kd[0].get_pixmap(dpi=40, annots=True, clip=_pm.Rect(300, 600, 440, 652))
    kp_stempel = max(abs(kpix2.samples[i] - kpix2.samples[i + 1]) for i in range(0, len(kpix2.samples), 3))
    kd.close()
    check("Kompression: Graustufen - Seiteninhalt (Foto) ist grau", kp_farbe <= 6, str(kp_farbe))
    check("Kompression: Graustufen - Stempel bleibt bewusst farbig", kp_stempel > 100, str(kp_stempel))
    kp_grau_md5 = kp_md5(kp_grau)
    kp_d5 = kp_offnen(kp_grau)      # _txt_ap_auffrischen beim Oeffnen darf nicht wieder farbig bauen
    check("Kompression: Graustufen - beim Oeffnen stabil (Datei unveraendert)", kp_md5(kp_grau) == kp_grau_md5)
    kpa = requests.get(f"{BASE}/api/annots/{kp_d5}/0", timeout=30).json()
    kp_teg = [a for a in kpa if a["type"] == "text"][0]
    check("Kompression: Graustufen - Server meldet Freitext grau", len(set(round(c, 4) for c in kp_teg["color"])) == 1, str(kp_teg["color"]))

    # --- Browser-Fallback (ohne path) ---
    kp_d6 = kp_offnen(kp_scan)
    r = kp_komp(kp_d6, stufe=3)
    check("Kompression: ohne Pfad kommt application/pdf", r.status_code == 200 and r.headers.get("content-type", "").startswith("application/pdf"), f"status={r.status_code} {r.headers.get('content-type')}")
    check("Kompression: Fallback ist ein gueltiges PDF (3 Seiten)", r.content[:4] == b"%PDF" and _pm.open(stream=r.content, filetype="pdf").page_count == 3)
    kp_d6b = kp_offnen(kp_ziel)      # bereits kompakt: Stufe 0 bringt nichts -> JSON-Meldung statt Datei
    r = requests.post(f"{BASE}/api/compress/{kp_d6b}", data={"stufe": 0}, timeout=600)
    check("Kompression: ohne Ersparnis im Fallback: JSON statt Datei", r.headers.get("content-type", "").startswith("application/json") and r.json().get("geschrieben") is False, r.text[:120])

    # --- Ausschluesse ---
    r = kp_komp(kp_d6, stufe=3, path=kp_scan)
    check("Kompression: Ziel = Original -> 400 (Original bleibt als Sicherung)", r.status_code == 400 and "Sicherung" in r.text, f"status={r.status_code} {r.text[:120]}")
    check("Kompression: Original trotz Versuch bytegleich", kp_md5(kp_scan) == kp_vor)
    r = kp_komp(kp_d6, stufe=9, path=os.path.join(kp_out, "komp_x.pdf"))
    check("Kompression: unbekannte Stufe -> 400", r.status_code == 400, str(r.status_code))
    check("Kompression: keine Datei bei abgelehntem Auftrag", not os.path.exists(os.path.join(kp_out, "komp_x.pdf")))

    # --- read-only Original (Mail-Anhang) ---
    kp_ro = os.path.join(kp_out, "komp_ro.pdf")
    shutil.copy(kp_scan, kp_ro)
    os.chmod(kp_ro, 0o444)
    try:
        kp_dr = kp_offnen(kp_ro)
        r = kp_komp(kp_dr, stufe=3, path=os.path.join(kp_out, "komp_ro_ziel.pdf"))
        check("Kompression: read-only Original - neue Datei klappt trotzdem", r.ok and r.json().get("geschrieben") is True, f"status={r.status_code} {r.text[:160]}")
        check("Kompression: read-only Original unveraendert", kp_md5(kp_ro) == kp_vor)
    finally:
        os.chmod(kp_ro, 0o666)

    # --- Ausschluss: digital signiert (Signaturfeld MIT Unterschrift, /V != null) ---
    # Das Neuschreiben wuerde eine kryptografische Unterschrift entwerten -> verweigern. Leere
    # Signaturfelder und FederPDF-Bild-Stempel (kein /V) muessen komprimierbar bleiben.
    def kp_signiert(pfad, modus):
        """Rauschbild-Seite + Signaturfeld; modus 'xref' (Sig-Objekt per Referenz, wie in echt
        signierten Dateien), 'inline' (Dictionary im Feld) oder 'leer' (Kontrolle)."""
        d = _pm.open(); pg = d.new_page(width=595, height=842); b = _io.BytesIO()
        kp_rausch(1240, 1754, 7).save(b, "JPEG", quality=92); pg.insert_image(pg.rect, stream=b.getvalue())
        w = _pm.Widget(); w.field_type = _pm.PDF_WIDGET_TYPE_SIGNATURE; w.field_name = "Unterschrift"
        w.rect = _pm.Rect(60, 760, 300, 800)
        pg.add_widget(w)
        wx = next(iter(d[0].widgets()))      # das uebergebene Widget-Objekt kennt seinen xref nicht
        sig = ("/Type /Sig /Filter /Adobe.PPKLite /SubFilter /adbe.pkcs7.detached "
               "/ByteRange [0 100 200 300] /Contents <414243444546>")
        if modus == "xref":
            sx = d.get_new_xref(); d.update_object(sx, f"<< {sig} >>"); d.xref_set_key(wx.xref, "V", f"{sx} 0 R")
        elif modus == "inline":
            d.xref_set_key(wx.xref, "V", f"<< {sig} >>")
        d.save(pfad, garbage=3, deflate=True); d.close()

    for kp_modus in ("xref", "inline"):
        kp_sp = os.path.join(kp_out, f"komp_signiert_{kp_modus}.pdf")
        kp_signiert(kp_sp, kp_modus)
        kp_sv = kp_md5(kp_sp)
        kp_dsig = kp_offnen(kp_sp)
        kpi = requests.get(f"{BASE}/api/compress/info/{kp_dsig}", timeout=30).json()
        check(f"Kompression: signiert ({kp_modus}) - Info gesperrt=signiert", kpi.get("gesperrt") == "signiert" and "Unterschrift" in str(kpi.get("hinweis")), str(kpi))
        kp_sz = os.path.join(kp_out, f"komp_signiert_{kp_modus}_neu.pdf")
        r = kp_komp(kp_dsig, stufe=2, path=kp_sz)
        check(f"Kompression: signiert ({kp_modus}) - verweigert (400 mit Meldung)", r.status_code == 400 and "Unterschrift" in r.text, f"status={r.status_code} {r.text[:120]}")
        check(f"Kompression: signiert ({kp_modus}) - nichts geschrieben, Original bytegleich", not os.path.exists(kp_sz) and kp_md5(kp_sp) == kp_sv)
    kp_lp = os.path.join(kp_out, "komp_feld_leer.pdf")
    kp_signiert(kp_lp, "leer")
    kp_dleer = kp_offnen(kp_lp)
    kpi = requests.get(f"{BASE}/api/compress/info/{kp_dleer}", timeout=30).json()
    check("Kompression: leeres Signaturfeld - nicht gesperrt", kpi.get("gesperrt") is None, str(kpi))
    kp_lz = os.path.join(kp_out, "komp_feld_leer_neu.pdf")
    r = kp_komp(kp_dleer, stufe=2, path=kp_lz)
    kpj = r.json() if r.ok else {}
    check("Kompression: leeres Signaturfeld - komprimierbar", r.ok and kpj.get("geschrieben") is True, f"status={r.status_code} {str(kpj)[:160]}")
    check("Kompression: leeres Signaturfeld bleibt in der Datei", any(f[0] == "Unterschrift" for f in kp_blick(kp_lz)["felder"]), str(kp_blick(kp_lz)["felder"]))

    # --- Temp-Reste + UI ---
    time.sleep(0.5)
    check("Kompression: kein pw_komp_-Rest im Temp", not _gl.glob(os.path.join(TMPD, "pw_komp_*")), str(_gl.glob(os.path.join(TMPD, "pw_komp_*"))))
    kp_html = requests.get(BASE + "/", timeout=15).text
    check("Kompression: UI-Token in der ausgelieferten Seite (Knopf, Dialog, Rueckruf)",
          all(t in kp_html for t in ('id="btnKomp"', 'id="kompBox"', "function kompDialogOeffnen", "window.pwCompressDone", "pwCompressLaeuft")))
    print(f"   (Kompressionsblock: {kp_mb(os.path.getsize(kp_scan))} Original, {kp_mb(os.path.getsize(kp_ziel))} kompakt, {time.time() - kp_t0:.1f}s)")

    # ---------- v0.22.1: Formularfelder treu - mehrzeilig, Ausrichtung, echte Schrift ----------
    # Nutzer-Fund 27.12.2026 (DAK-Formular, 'Absender' 138x50 pt in Arial 10, mehrzeilig):
    # "nur eine Zeile, mittig zentriert". Bis v0.22.0 war jedes Textfeld ein einzeiliges
    # <input> fester 11-px-Schrift, und der Appearance-Stream kam aus PyMuPDFs update() -
    # das ersetzt die Feldschrift durch Helvetica und schreibt /DA um (Comb, /Q und
    # Auto-Groesse kann es sehr wohl - seine Masse kannte die UI nur nicht). Jetzt:
    # /api/fields liefert die Felddefinition, der Server baut den AP selbst mit DERSELBEN
    # Schrift und denselben Massen, die das Overlay zeigt.
    import re as _re_f
    fx_out = os.path.join(FIXDIR, "felder_" + time.strftime("%H%M%S"))   # je Lauf eindeutig (Server haelt Dateien offen)
    os.makedirs(fx_out, exist_ok=True)
    fx_pdf = os.path.join(fx_out, "formular.pdf")
    fx_t0 = time.time()
    fx_arial = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arial.ttf")
    fx_times = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "times.ttf")
    fx_hat = os.path.isfile(fx_arial) and os.path.isfile(fx_times)   # die Schrift-Checks brauchen Windows-Schriften

    def fx_bauen(pfad):
        d = _pm.open()
        d.new_page(width=595, height=842)
        d.new_page(width=595, height=842)
        fx = d[0].insert_font(fontname="FeldArial", fontfile=fx_arial) if fx_hat else 0
        tx = d[1].insert_font(fontname="TeilArial", fontfile=fx_times) if fx_hat else 0
        if fx_hat:
            d[1].insert_text((72, 100), "ABC", fontsize=12, fontname="TeilArial", fontfile=fx_times)

        def einfach():
            """DAK-artige Feldschrift: einfaches TrueType mit WinAnsi (FirstChar 0, LastChar 255, FontFile2)."""
            with open(fx_arial, "rb") as fh:
                ttf = fh.read()
            ff = d.get_new_xref(); d.update_object(ff, "<< >>"); d.update_stream(ff, ttf)
            fd = d.get_new_xref()
            d.update_object(fd, "<< /Type /FontDescriptor /FontName /ArialMT /Flags 32 /FontBBox [-665 -325 2000 1006] "
                             f"/ItalicAngle 0 /Ascent 905 /Descent -212 /CapHeight 716 /StemV 80 /FontFile2 {ff} 0 R >>")
            helv = _pm.Font("helv")   # Arial und Helvetica haben dieselbe Breitenmasse
            widths = []
            for code in range(256):
                try:
                    zeichen = bytes([code]).decode("cp1252")
                    widths.append(int(round(helv.text_length(zeichen, fontsize=1) * 1000)))
                except UnicodeDecodeError:
                    widths.append(750)
            sx = d.get_new_xref()
            d.update_object(sx, "<< /Type /Font /Subtype /TrueType /BaseFont /ArialMT /FirstChar 0 /LastChar 255 "
                             f"/Widths [{' '.join(map(str, widths))}] /Encoding /WinAnsiEncoding /FontDescriptor {fd} 0 R >>")
            return sx

        ex = einfach() if fx_hat else 0

        def feld(name, re, typ=_pm.PDF_WIDGET_TYPE_TEXT, wert=None, **schluessel):
            w = _pm.Widget()
            w.field_type = typ
            w.field_name = name
            w.rect = _pm.Rect(re)
            w.border_width = 0
            if wert is not None:
                w.field_value = wert
            if typ == _pm.PDF_WIDGET_TYPE_COMBOBOX:
                w.choice_values = ["a", "b", "c"]
            # PyMuPDF-Falle 1: doc[page] liefert ein neues Page-Objekt - frische Seite ziehen und
            # fuer add_widget UND widgets() dieselbe Referenz halten.
            seite = d[0]
            seite.add_widget(w)
            x = next(k.xref for k in seite.widgets() if k.field_name == name and k.field_type == typ)
            for k, v in schluessel.items():
                d.xref_set_key(x, k, v)
            return x

        x_ref = {}
        x_ref["Absender"] = feld("Absender", (50, 60, 250, 120), Ff="4096", DA="(/Einfach 10 Tf 0 0 0 rg)",
                                 MK="<< /BC [0 0 0] /BG [1 1 1] >>", BS="<< /W 1 /S /S >>")
        x_ref["Mitte"] = feld("Mitte", (50, 140, 250, 160), Q="1", DA="(1 0 0 rg /Helv 12 Tf)")
        x_ref["Rechts"] = feld("Rechts", (50, 170, 250, 190), Q="2", DA="(/Helv 12 Tf 0 0 0 rg)")
        x_ref["PLZ"] = feld("PLZ", (50, 200, 200, 220), Ff=str(1 << 24), MaxLen="5", DA="(/Helv 12 Tf 0 0 0 rg)")
        x_ref["Kurz"] = feld("Kurz", (50, 230, 200, 250), MaxLen="4", DA="(/Helv 12 Tf 0 0 0 rg)")
        x_ref["Gesperrt"] = feld("Gesperrt", (50, 260, 200, 280), wert="fest", Ff="1", DA="(/Helv 12 Tf 0 0 0 rg)")
        x_ref["Geheim"] = feld("Geheim", (50, 290, 200, 310), Ff="8192", DA="(/Helv 12 Tf 0 0 0 rg)")
        x_ref["Auto"] = feld("Auto", (50, 320, 200, 340), DA="(/Helv 0 Tf 0 0 0 rg)")
        x_ref["Versteckt"] = feld("Versteckt", (50, 350, 200, 370), F="2", DA="(/Helv 12 Tf 0 0 0 rg)")
        x_ref["Haken"] = feld("Haken", (50, 390, 64, 404), typ=_pm.PDF_WIDGET_TYPE_CHECKBOX)
        x_ref["Auswahl"] = feld("Auswahl", (50, 450, 200, 468), typ=_pm.PDF_WIDGET_TYPE_COMBOBOX, DA="(/Helv 12 Tf 0 0 0 rg)")
        x_ref["TypNull"] = feld("TypNull", (300, 60, 500, 120), Ff="4096", DA="(/FeldArial 10 Tf 0 0 0 rg)")
        x_ref["Teil"] = feld("Teil", (300, 140, 500, 160), DA="(/TeilArial 12 Tf 0 0 0 rg)")
        # Radiogruppe roh: PyMuPDFs add_widget stolpert ueber den zweiten Radioknopf desselben
        # Namens (das Widget-Objekt kennt seinen xref nicht). Zwei Checkbox-Widgets liefern
        # die AP-Stroeme, dann Parent mit /Ff Radio + Kids + eigene On-Zustandsnamen.
        ra = feld("WahlA", (50, 420, 64, 434), typ=_pm.PDF_WIDGET_TYPE_CHECKBOX)
        rb = feld("WahlB", (110, 420, 124, 434), typ=_pm.PDF_WIDGET_TYPE_CHECKBOX)
        parent = d.get_new_xref()
        d.update_object(parent, f"<< /FT /Btn /Ff 32768 /T (Wahl) /Kids [ {ra} 0 R {rb} 0 R ] /V /Off >>")
        for x, on in ((ra, "Ja"), (rb, "Nein")):
            off, yes = d.xref_get_key(x, "AP/N/Off")[1], d.xref_get_key(x, "AP/N/Yes")[1]
            d.xref_set_key(x, "AP", f"<< /N << /Off {off} /{on} {yes} >> >>")
            for k in ("T", "Ff", "V"):
                d.xref_set_key(x, k, "null")
            d.xref_set_key(x, "AS", "/Off")
            d.xref_set_key(x, "Parent", f"{parent} 0 R")
        liste = d.xref_get_key(d.pdf_catalog(), "AcroForm/Fields")[1]
        liste = liste.replace(f"{ra} 0 R", "").replace(f"{rb} 0 R", "").strip("[]").split()
        d.xref_set_key(d.pdf_catalog(), "AcroForm/Fields", "[" + " ".join(liste) + f" {parent} 0 R ]")
        # gedrehte Seite mit einem Feld
        pg3 = d.new_page(width=595, height=842)
        w = _pm.Widget(); w.field_type = _pm.PDF_WIDGET_TYPE_TEXT; w.field_name = "Gedreht"
        w.rect = _pm.Rect(50, 60, 250, 80); w.border_width = 0
        pg3.add_widget(w)
        pg3.set_rotation(90)
        if fx_hat:
            d.subset_fonts()   # aus TeilArial wird eine Teilmenge ohne die meisten Glyphen
            for pno, name in ((0, "FeldArial"), (1, "TeilArial")):
                t, v = d.xref_get_key(d[pno].xref, f"Resources/Font/{name}")
                if t == "xref":
                    d.xref_set_key(d.pdf_catalog(), f"AcroForm/DR/Font/{name}", v)
        if ex:
            d.xref_set_key(d.pdf_catalog(), "AcroForm/DR/Font/Einfach", f"{ex} 0 R")
        d.save(pfad, garbage=3, deflate=True)
        d.close()

    fx_bauen(fx_pdf)
    fx_did = requests.get(BASE + "/api/open", params={"q": fx_pdf}, timeout=30).json()["id"]

    def fx_felder():
        return requests.get(f"{BASE}/api/fields/{fx_did}", timeout=30).json()

    def fx_eins(name):
        return next((f for f in fx_felder() if f["name"] == name), {})

    def fx_set(name, wert, page=0):
        return requests.post(f"{BASE}/api/field/{fx_did}", data={"page": str(page), "name": name, "value": wert}, timeout=30)

    fx_alle = fx_felder()
    fx_by = {f["name"]: f for f in fx_alle}

    # --- Beschreibung (/api/fields) ---
    check("Felder: mehrzeiliges Feld erkannt (/Ff 4096)", fx_by.get("Absender", {}).get("multiline") is True and fx_by.get("Mitte", {}).get("multiline") is False, str(fx_by.get("Absender")))
    check("Felder: Ausrichtung aus /Q", fx_by.get("Mitte", {}).get("align") == 1 and fx_by.get("Rechts", {}).get("align") == 2 and fx_by.get("Absender", {}).get("align") == 0,
          str({k: fx_by.get(k, {}).get("align") for k in ("Mitte", "Rechts", "Absender")}))
    check("Felder: Farbe aus /DA", fx_by.get("Mitte", {}).get("color") == "#ff0000" and fx_by.get("Rechts", {}).get("color") == "#000000",
          str(fx_by.get("Mitte", {}).get("color")))
    check("Felder: Comb + Maximallaenge", fx_by.get("PLZ", {}).get("comb") is True and fx_by.get("PLZ", {}).get("maxlen") == 5
          and fx_by.get("Kurz", {}).get("comb") is False and fx_by.get("Kurz", {}).get("maxlen") == 4, str(fx_by.get("PLZ")))
    check("Felder: schreibgeschuetzt / Passwort / Auto-Groesse", fx_by.get("Gesperrt", {}).get("readonly") is True
          and fx_by.get("Geheim", {}).get("password") is True and fx_by.get("Auto", {}).get("fontsize") == 0, str(fx_by.get("Gesperrt")))
    check("Felder: verstecktes Feld wird nicht gelistet", "Versteckt" not in fx_by, str(sorted(fx_by)))
    check("Felder: Knopf traegt seinen Zustandsnamen", fx_by.get("Haken", {}).get("onstate") == "Yes" and fx_by.get("Haken", {}).get("an") is False,
          str(fx_by.get("Haken")))
    fx_wahl = sorted(f.get("onstate", "") for f in fx_alle if f["name"] == "Wahl")
    check("Felder: Radiogruppe - je Knopf ein eigener Zustand", fx_wahl == ["Ja", "Nein"], str(fx_wahl))
    check("Felder: Auswahlliste mit Optionen", fx_by.get("Auswahl", {}).get("options") == [["a", "a"], ["b", "b"], ["c", "c"]]
          and fx_by.get("Auswahl", {}).get("editable") is False, str(fx_by.get("Auswahl")))
    fx_gedreht = fx_by.get("Gedreht", {})
    _fg = _pm.Rect(fx_gedreht.get("rect", []))
    check("Felder: gedrehte Seite - Rechteck im gedrehten Seitenbild", fx_gedreht.get("page") == 2 and abs(_fg.x0 - 762) < 1 and abs(_fg.y0 - 50) < 1,
          str(fx_gedreht.get("rect")))
    if fx_hat:
        check("Felder: Schrift aus /DA (eingebettet, Arial 10, FontFace-Name)",
              fx_by.get("Absender", {}).get("fontsize") == 10 and fx_by.get("Absender", {}).get("basefont") == "ArialMT"
              and fx_by.get("Absender", {}).get("fontxref", 0) > 0 and str(fx_by.get("Absender", {}).get("css", "")).startswith("'pwdoc-")
              and abs(fx_by.get("Absender", {}).get("pitch", 0) - 1.117) < 0.005, str(fx_by.get("Absender")))
        check("Felder: Type0-Schrift erkannt", "Arial" in str(fx_by.get("TypNull", {}).get("basefont")) and fx_by.get("TypNull", {}).get("fontxref", 0) > 0,
              str(fx_by.get("TypNull")))
        _fr = requests.get(f"{BASE}/api/font/file/{fx_did}/{fx_by.get('Absender', {}).get('fontxref')}", timeout=30)
        check("Felder: Font-Endpunkt liefert die Feldschrift", _fr.status_code == 200 and _fr.content[:4] in (b"\x00\x01\x00\x00", b"true", b"OTTO", b"ttcf"),
              f"status={_fr.status_code} {len(_fr.content)} B")
    else:
        print("   (Feldschrift-Checks uebersprungen: keine Windows-Schriften gefunden)")

    # --- Werte setzen ---
    fx_text = "Max Mustermann\nMusterstraße 12, 12345 Musterstadt"
    check("Absender: mehrzeiliger Wert gesetzt", fx_set("Absender", fx_text).status_code == 200 and fx_eins("Absender").get("value") == fx_text, str(fx_eins("Absender").get("value")))
    check("Kurz: Maximallaenge schneidet auch serverseitig ab", fx_set("Kurz", "abcdef").status_code == 200 and fx_eins("Kurz").get("value") == "abcd", str(fx_eins("Kurz").get("value")))
    check("Geheim: Passwortfeld nimmt einen Wert", fx_set("Geheim", "geheim").status_code == 200 and fx_eins("Geheim").get("value") == "geheim")
    _fs = fx_set("Gesperrt", "versuch")
    check("Gesperrt: schreibgeschuetzt -> 403, Wert unveraendert", _fs.status_code == 403 and fx_eins("Gesperrt").get("value") == "fest", f"status={_fs.status_code} {fx_eins('Gesperrt').get('value')}")
    check("Auswahl: Wert ausserhalb der Liste -> 400", fx_set("Auswahl", "zzz").status_code == 400)
    check("Auswahl: gueltiger Wert", fx_set("Auswahl", "b").status_code == 200 and fx_eins("Auswahl").get("value") == "b", str(fx_eins("Auswahl").get("value")))
    check("Unbekanntes Feld -> 404", fx_set("GibtEsNicht", "x").status_code == 404)
    for _n, _v in (("Mitte", "Mitte"), ("Rechts", "Rechts"), ("PLZ", "12345"), ("Auto", "Automatisch"), ("TypNull", "Typ Null"), ("Teil", "Abcü"), ("Gedreht", "gedreht")):
        fx_set(_n, _v, page=2 if _n == "Gedreht" else 0)
    fx_lang = "Dies ist eine sehr lange Zeile, die im Feld umbrechen muss, damit man sie komplett lesen kann, und noch ein Satz hinter dem Punkt."
    fx_set("Absender", fx_lang)

    # --- Datei-Blick (Speichern unter; das gespeicherte Dokument ist danach das Arbeitsdokument) ---
    fx_blick_pdf = os.path.join(fx_out, "formular_gefuellt.pdf")
    _r = requests.get(BASE + f"/api/saveas/{fx_did}", params={"path": fx_blick_pdf, "flatten": "0"}, timeout=60)
    check("Felder: Speichern unter ok", _r.status_code == 200, f"status={_r.status_code} {_r.text[:120]}")

    def fx_speichern():
        _s = requests.post(BASE + f"/api/save/{fx_did}", timeout=60)
        return _s.status_code == 200

    def fx_blick(name):
        """Datei-Sicht eines Feldes: dict(V, DA, Stream, FontXrefs, rect)."""
        dd = _pm.open(fx_blick_pdf)
        out = {}
        for pg in dd:
            for w in pg.widgets():
                if w.field_name == name and "rect" not in out:
                    out["rect"] = tuple(w.rect)
                    out["wert"] = "" if w.field_value is None else str(w.field_value)
                    out["DA"] = dd.xref_get_key(w.xref, "DA")[1]
                    out["AS"] = dd.xref_get_key(w.xref, "AS")[1]
                    t_n, v_n = dd.xref_get_key(w.xref, "AP/N")
                    out["stream"] = ""
                    out["fonts"] = []
                    if t_n == "xref":
                        ax = int(v_n.split()[0])
                        out["stream"] = (dd.xref_stream(ax) or b"").decode("latin-1")
                        out["fonts"] = _re_f.findall(r"(\d+) 0 R", dd.xref_get_key(ax, "Resources")[1])
                    if "Parent" in dd.xref_object(w.xref, compressed=False):
                        px = int(dd.xref_get_key(w.xref, "Parent")[1].split()[0])
                        out["V_parent"] = dd.xref_get_key(px, "V")[1]
        dd.close()
        return out

    def fx_tinte(name, rand_pt=2.5):
        """Umschliessendes Rechteck der Tinte (Pixel < 128) INNERHALB des Feldes in pt, relativ zur Feld-Oberkante links."""
        dd = _pm.open(fx_blick_pdf)
        w = next(k for k in dd[0].widgets() if k.field_name == name)
        r = _pm.Rect(w.rect)
        innen = _pm.Rect(r.x0 + rand_pt, r.y0 + rand_pt, r.x1 - rand_pt, r.y1 - rand_pt)
        # RGB messen: MuPDF macht aus reinem Rot in DeviceGray ein Grau 129 - eine
        # Grau-Schwelle wuerde farbigen Text uebersehen. Tinte = irgendein Kanal < 128.
        pix = dd[0].get_pixmap(matrix=_pm.Matrix(4, 4), clip=innen, annots=True)
        dd.close()
        x0, y0, x1, y1 = 10 ** 6, 10 ** 6, -1, -1
        for yy in range(pix.height):
            zeile = pix.samples[yy * pix.width * 3:(yy + 1) * pix.width * 3]
            dunkel = [xx for xx in range(pix.width) if min(zeile[3 * xx:3 * xx + 3]) < 128]
            if dunkel:
                y0 = min(y0, yy); y1 = max(y1, yy)
                x0 = min(x0, dunkel[0]); x1 = max(x1, dunkel[-1] + 1)
        if x1 < 0:
            return None
        return (rand_pt + x0 / 4, rand_pt + y0 / 4, rand_pt + (x1 + 1) / 4, rand_pt + (y1 + 1) / 4)

    fx_tm = lambda s: [(float(a), float(b)) for a, b in _re_f.findall(r"1 0 0 1 ([\d.-]+) ([\d.-]+) Tm", s)]
    fx_a = fx_blick("Absender")
    check("Absender: /V steht in der Datei", fx_a.get("wert") == fx_lang, str(fx_a.get("wert"))[:80])
    check("Absender: /DA unveraendert - die Feldschrift bleibt", fx_a.get("DA") == "/Einfach 10 Tf 0 0 0 rg", str(fx_a.get("DA")))
    if fx_hat:
        _d0 = _pm.open(fx_pdf)
        _ex = int(_d0.xref_get_key(_d0.pdf_catalog(), "AcroForm/DR/Font/Einfach")[1].split()[0])
        _d0.close()
        check("Absender: AP zeichnet in der Feldschrift (kein Helvetica-Tausch)", str(_ex) in (fx_a.get("fonts") or []) and "/Helv" not in fx_a.get("stream", "") and "(Dies ist" in fx_a.get("stream", ""),
              f"fonts={fx_a.get('fonts')} soll={_ex}")
    fx_zeilen = fx_tm(fx_a.get("stream", ""))
    check("Absender: langer Text bricht um - mindestens 3 Zeilen", len(fx_zeilen) >= 3, str(fx_zeilen))
    _h = fx_a["rect"][3] - fx_a["rect"][1]
    check("Absender: Zeilen beginnen OBEN (erste Grundlinie 2 pt + Aufstieg unter der Oberkante, Raster 11,17 pt)",
          len(fx_zeilen) >= 2 and abs((_h - fx_zeilen[0][1]) - (2 + 0.905 * 10)) < 0.35 and abs((fx_zeilen[0][1] - fx_zeilen[1][1]) - 11.17) < 0.2,
          f"h={_h} tm={fx_zeilen[:2]}")
    fx_tms = _re_f.findall(r"\((.*?)\) Tj", fx_a.get("stream", ""))
    check("Absender: jede AP-Zeile passt in die Feldbreite", all(_pm.get_text_length(t, fontname="helv", fontsize=10) <= (fx_a["rect"][2] - fx_a["rect"][0]) - 4 + 0.05 for t in fx_tms),
          str([round(_pm.get_text_length(t, fontname="helv", fontsize=10), 1) for t in fx_tms]))

    fx_set("Absender", "Nur eine Zeile")
    fx_speichern()   # in place: die Blick-Datei ist seit Speichern-unter das Arbeitsdokument
    fx_a = fx_blick("Absender")
    _ti = fx_tinte("Absender")
    check("Absender: Pixel - eine Zeile sitzt oben, der Rest des Felds ist frei", _ti is not None and _ti[1] < 5 and _ti[3] < 16 and (_h - 2.5) - _ti[3] > 30,
          f"tinte={_ti} hoehe={_h}")

    fx_m = fx_blick("Mitte")
    _tw = _pm.get_text_length("Mitte", fontname="helv", fontsize=12)
    fx_mt = fx_tm(fx_m.get("stream", ""))
    check("Mitte: /Q=1 - Text in der Feldmitte", len(fx_mt) == 1 and abs(fx_mt[0][0] - (2 + (196 - _tw) / 2)) < 0.3, f"tm={fx_mt} erwartet={2 + (196 - _tw) / 2:.2f}")
    _ti = fx_tinte("Mitte")
    check("Mitte: Pixel - Tinte mittig", _ti is not None and abs((_ti[0] + _ti[2]) / 2 - 100) < 2.5, f"tinte={_ti}")
    check("Mitte: Textfarbe aus /DA (rot)", "1 0 0 rg" in fx_m.get("stream", ""), fx_m.get("stream", "")[:80])
    fx_r = fx_blick("Rechts")
    _tw = _pm.get_text_length("Rechts", fontname="helv", fontsize=12)
    fx_rt = fx_tm(fx_r.get("stream", ""))
    check("Rechts: /Q=2 - Text am rechten Rand", len(fx_rt) == 1 and abs(fx_rt[0][0] - (2 + 196 - _tw)) < 0.3, f"tm={fx_rt}")
    _ti = fx_tinte("Rechts")
    check("Rechts: Pixel - Tinte rechts", _ti is not None and abs(_ti[2] - 198) < 2.5, f"tinte={_ti}")

    fx_p = fx_blick("PLZ")
    fx_pt = fx_tm(fx_p.get("stream", ""))
    _zelle = 146 / 5   # Feldbreite 150 - 2 x 2 pt Rand
    check("PLZ: Comb - ein Zeichen je Zelle ueber die ganze Breite", len(fx_pt) == 5 and all(abs((fx_pt[i + 1][0] - fx_pt[i][0]) - _zelle) < 1.2 for i in range(4)),
          f"tm={[round(t[0], 1) for t in fx_pt]} zelle={_zelle:.1f}")
    _ti = fx_tinte("PLZ")
    # Zelle 29,2 pt breit, Ziffer 6,67 pt: erstes Zeichen zentriert in Zelle 1 (Tinte ab ~13,3), letztes endet bei ~136,7
    check("PLZ: Pixel - Zeichen verteilt statt links gestaucht", _ti is not None and 10 < _ti[0] < 17 and 132 < _ti[2] < 140, f"tinte={_ti}")

    fx_k = fx_blick("Kurz")
    check("Kurz: /V abgeschnitten auf MaxLen", fx_k.get("wert") == "abcd", str(fx_k.get("wert")))
    fx_g = fx_blick("Gesperrt")
    check("Gesperrt: Wert in der Datei unveraendert", fx_g.get("wert") == "fest", str(fx_g.get("wert")))
    fx_au = fx_blick("Auto")
    _tf = _re_f.findall(r"/F ([\d.]+) Tf", fx_au.get("stream", ""))
    check("Auto: Schriftgroesse 0 wird zur Pasform (passt in Hoehe und Breite)", len(_tf) >= 1 and 0 < float(_tf[0]) <= 16 / 1.117 + 0.01
          and _pm.get_text_length("Automatisch", fontname="helv", fontsize=float(_tf[0])) <= 196.05, str(_tf))
    if fx_hat:
        fx_tn = fx_blick("TypNull")
        check("TypNull: Type0-Schrift als Glyph-ID-Hexstrings", bool(_re_f.search(r"/F [\d.]+ Tf <[0-9A-F]{4,}> Tj", fx_tn.get("stream", ""))) and "(Typ Null)" not in fx_tn.get("stream", ""),
              fx_tn.get("stream", "")[-160:])
        # Die per subset_fonts erzeugte Teilmenge hat keine brauchbare cmap mehr: Feldschrift gilt als
        # nicht eingebettet -> AP und Overlay zeigen denselben Familien-Ersatz (Times), kein Tofu.
        _d1 = _pm.open(fx_pdf)
        _tx = _d1.xref_get_key(_d1.pdf_catalog(), "AcroForm/DR/Font/TeilArial")[1].split()[0]
        _d1.close()
        fx_tl = fx_blick("Teil")
        check("Teil: unbrauchbare Teilmenge -> Familien-Ersatz in AP und Beschreibung (kein Tofu)",
              _tx not in (fx_tl.get("fonts") or []) and "(Abc" in fx_tl.get("stream", "") and fx_tinte("Teil") is not None
              and fx_by.get("Teil", {}).get("fontxref") == 0 and "Times" in str(fx_by.get("Teil", {}).get("css")),
              f"fonts={fx_tl.get('fonts')} teil={_tx} css={fx_by.get('Teil', {}).get('css')}")
    fx_gd = fx_blick("Gedreht")
    check("Gedreht: Feld auf gedrehter Seite gesetzt", fx_gd.get("wert") == "gedreht" and "(gedreht)" in fx_gd.get("stream", ""), str(fx_gd.get("wert")))

    # --- Knöpfe, Undo, leeren ---
    check("Haken: an ueber Zustandsnamen", fx_set("Haken", "Yes").status_code == 200 and fx_eins("Haken").get("an") is True)
    check("Haken: aus ueber 'Off'", fx_set("Haken", "Off").status_code == 200 and fx_eins("Haken").get("an") is False)
    fx_set("Wahl", "Ja")
    _wa = {f.get("onstate"): f.get("an") for f in fx_felder() if f["name"] == "Wahl"}
    check("Wahl: Radiogruppe - 'Ja' waehlt genau diesen Knopf", _wa == {"Ja": True, "Nein": False}, str(_wa))
    fx_set("Wahl", "Nein")
    _wa = {f.get("onstate"): f.get("an") for f in fx_felder() if f["name"] == "Wahl"}
    check("Wahl: Radiogruppe - 'Nein' wechselt den Knopf", _wa == {"Ja": False, "Nein": True}, str(_wa))
    fx_speichern()   # in place: die Blick-Datei ist seit Speichern-unter das Arbeitsdokument
    _wb = fx_blick("Wahl")
    check("Wahl: Datei - /V am Elternfeld, /AS je Knopf", str(_wb.get("V_parent")).lstrip("/") == "Nein" and str(_wb.get("AS")).lstrip("/") == "Off",
          str({k: v for k, v in _wb.items() if k in ("V_parent", "AS")}))
    check("Wahl: ungueltiger Zustandsname aendert nichts", fx_set("Wahl", "Vielleicht").status_code == 200 and {f.get("onstate"): f.get("an") for f in fx_felder() if f["name"] == "Wahl"} == {"Ja": False, "Nein": True})
    _u = requests.post(f"{BASE}/api/undo/{fx_did}", timeout=30).json()
    check("Undo: Radiognopf zurueck", _u.get("undone") and {f.get("onstate"): f.get("an") for f in fx_felder() if f["name"] == "Wahl"} == {"Ja": True, "Nein": False}, str(_u))

    fx_set("Mitte", "Eins")
    fx_set("Mitte", "Zwei")
    check("Undo: Feldwert zurueck", requests.post(f"{BASE}/api/undo/{fx_did}", timeout=30).json().get("undone") and fx_eins("Mitte").get("value") == "Eins", str(fx_eins("Mitte").get("value")))
    fx_speichern()   # in place: die Blick-Datei ist seit Speichern-unter das Arbeitsdokument
    check("Undo: AP zeigt wieder den alten Text", "(Eins)" in fx_blick("Mitte").get("stream", "") and "Zwei" not in fx_blick("Mitte").get("stream", ""), fx_blick("Mitte").get("stream", "")[-120:])
    fx_set("Mitte", "")
    fx_speichern()   # in place: die Blick-Datei ist seit Speichern-unter das Arbeitsdokument
    _leer = fx_blick("Mitte")
    check("Leeren: /V leer, AP ohne Text", _leer.get("wert") in ("", None) and " Tj" not in _leer.get("stream", ""), str({k: _leer.get(k) for k in ("wert", "stream")}))
    check("Teil: Wert mit Umlaut in /V", fx_blick("Teil").get("wert") == "Abcü" and fx_eins("Teil").get("value") == "Abcü", str(fx_blick("Teil").get("wert")))

    # --- UI ---
    fx_html = requests.get(BASE + "/", timeout=15).text
    check("Felder: UI-Token in der ausgelieferten Seite (Textarea, Feldstil, Schrift-Laden mit url())",
          all(t in fx_html for t in ("function feldStilAnwenden", "function feldFontsLaden", "f.multiline ? 'textarea' : 'input'",
                                     "url(/api/font/file/", "function feldGroesse", "inp.readOnly = true")))
    print(f"   (Formularfeld-Block: {len(fx_alle)} Felder, {time.time() - fx_t0:.1f}s)")

    # --- Sperrzustand nach Server-Neustart (zweiter Prozess, anderer Port) ---
    PORT2 = PORT + 1
    srv2 = subprocess.Popen([EXE, "--port", str(PORT2)], creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(40):
            time.sleep(0.5)
            try:
                if requests.get(f"http://127.0.0.1:{PORT2}/api/health", timeout=2).json().get("ok"):
                    break
            except Exception:
                pass
        B2 = f"http://127.0.0.1:{PORT2}"
        from urllib.parse import quote
        r = requests.get(B2 + f"/api/signature/file/{quote(pwfile)}", timeout=5)
        check("Nach Neustart: Abruf gesperrt (401)", r.status_code == 401, str(r.status_code))
        r = requests.post(B2 + "/api/signature/unlock", data={"fname": pwfile, "password": "falsch"}, timeout=20)
        check("Falsches Passwort abgewiesen", r.status_code == 401, str(r.status_code))
        r = requests.post(B2 + "/api/signature/unlock", data={"fname": pwfile, "password": "geheim"}, timeout=20)
        check("Richtiges Passwort entsperrt", r.ok and r.json().get("ok"), str(r.status_code))
        r = requests.get(B2 + f"/api/signature/file/{quote(pwfile)}", timeout=5)
        check("Entsperrt liefert PNG", r.status_code == 200 and r.content[:4] == b"\x89PNG", str(r.status_code))
    finally:
        srv2.kill()
except Exception as e:
    failures.append("Ausnahme: " + repr(e)[:200])
finally:
    srv.kill()
    # Aufgeraeumt: Wegwerf-Signaturen loeschen, damit nichts uebrig bleibt
    # (OrphanSig fehlte bis v0.21.60 in der Liste - die Suite liess ihr blaues
    # Testrechteck dauerhaft im Signatur-Ordner des Server-Verzeichnisses liegen)
    sigdir = os.path.join(os.path.dirname(EXE), "signatures")
    try:
        for fn in os.listdir(sigdir):
            if fn.startswith(("TestSig", "UndoSig", "TestSig Umbenannt", "PwSig", "DruckSig", "OrphanSig", "KompSig")):
                os.remove(os.path.join(sigdir, fn))
    except Exception:
        pass
    for tmpf in (os.path.join(TMPD, "pw_test_saveas.pdf"), os.path.join(TMPD, "pw_test_saveas_burn.pdf"),
                 os.path.join(TMPD, "pw_test_bild.pdf")):
        try:
            os.remove(tmpf)
        except Exception:
            pass
    try:
        shutil.rmtree(FIXDIR, ignore_errors=True)
    except Exception:
        pass
    print("Testserver gestoppt")
    print("ERGEBNIS: " + ("ALLE PASS" if not failures else "FEHLER: " + ", ".join(failures)))
