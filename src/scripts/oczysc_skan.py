#!/usr/bin/env python
"""Oczyszczanie skanu dokumentu z artefaktów BEZ utraty koloru.

Wejście: PDF ze zeskanowanymi stronami (albo obraz PNG/JPG/TIF; wielostronicowy TIFF to wiele stron).
Wyjście: PDF (domyślnie ``<nazwa>_oczyszczony-kolor.pdf``) z białym tłem,
usuniętymi pyłkami/włóknami papieru i cieniem krawędzi skanera, ale z
zachowanym kolorem atramentu (niebieski podpis, pieczątki, kolorowe logo).

Algorytm (na każdą stronę, w kolorze):
  1. Korekcja pola płaskiego: tło strony estymowane domknięciem
     morfologicznym per kanał, obraz dzielony przez tło. Usuwa szary
     odcień papieru, winietę i cień przy krawędzi skanera.
  2. Punkt bieli: piksele jaśniejsze niż ``--bialy`` (ułamek 0–1) idą do
     czystej bieli; ciemniejsze zostają w oryginalnej barwie.
  3. Maska atramentu: piksel to atrament, gdy jest ciemny LUB nasycony
     (kolor). Składowe spójne mniejsze niż ``--min-plamka`` px wylatują,
     chyba że są bardzo ciemne (kropki, przecinki, ogonki „ą", „ę").
  4. Poza maską (rozszerzoną o 2 px, z miękką krawędzią) tło = 255.
     Wewnątrz maski zostaje znormalizowany kolor, opcjonalnie
     przyciemniony gammą ``--gamma`` (<1 = ciemniejszy atrament).
  0. (tylko z ``--prostuj``) Przed czyszczeniem strona jest prostowana:
     kąt w zakresie ±``--max-kat`` stopni wybierany po największej
     wariancji rzutu wierszy maski atramentu (linie tekstu poziome =
     rzut najostrzejszy), obrót z białym wypełnieniem narożników.
     Domyślnie wyłączone — pismo ma wyglądać jak oryginał minus brud.

Zależności: numpy, opencv-python-headless, Pillow (pip); rasteryzacja
PDF przez ``pdftoppm`` z Poppler (``winget install oschwartz10612.Poppler``);
opcjonalna warstwa tekstowa OCR przez ``tesseract`` z pakietem ``pol``.
Skrypt niczego nie zgaduje: brak narzędzia = zatrzymanie z komunikatem.

Przykłady::

    python scripts/oczysc_skan.py "pismo.pdf"
    python scripts/oczysc_skan.py "pismo.pdf" -o "pismo_czyste.pdf" --ocr
    python scripts/oczysc_skan.py skan.png --podglad podglad/ --gamma 0.85
"""

from __future__ import annotations

import argparse
import io
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

try:
    import cv2
    import numpy as np
    from PIL import Image, ImageSequence
except ImportError as exc:  # pragma: no cover - komunikat dla operatora
    sys.exit(
        f"Brak modułu: {exc.name}. Zainstaluj: "
        "pip install numpy opencv-python-headless Pillow"
    )

ROZSZERZENIA_OBRAZU = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}


@dataclass
class Parametry:
    dpi: int = 300
    bialy: float = 0.92
    min_plamka: int = 40
    min_kropka: int = 8
    prog_ciemny: int = 120
    gamma: float = 1.0
    jakosc: int = 90
    prostuj: bool = False
    max_kat: float = 3.0


@dataclass
class Dowod:
    """Liczby, które da się sprawdzić — nie „OK"."""

    strona: int
    mediana_tla_przed: float
    mediana_tla_po: float
    skladowe: int
    zachowane: int
    usuniete: int
    krawedz: int
    kat: float = 0.0


def zmierz_kat(bgr: np.ndarray, max_kat: float) -> float:
    """Kąt (stopnie, + = obrót w lewo) prostujący linie tekstu.

    Rzut wierszy maski atramentu ma największą wariancję, gdy linie leżą
    poziomo. Pomiar na obrazie ~600 px, brzeg 3% odcięty (cień skanera).
    Zgrubnie co 0.1°, potem dokładnie co 0.02° wokół najlepszego.
    """
    szary = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    skala = 600 / max(szary.shape)
    maly = cv2.resize(szary, None, fx=skala, fy=skala, interpolation=cv2.INTER_AREA)
    h, w = maly.shape
    mh, mw = int(h * 0.03), int(w * 0.03)
    maly = maly[mh : h - mh, mw : w - mw]
    _, maska = cv2.threshold(maly, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    maska = maska.astype(np.float32) / 255.0
    h, w = maska.shape
    srodek = (w / 2.0, h / 2.0)

    def ostrosc(kat: float) -> float:
        m = cv2.getRotationMatrix2D(srodek, kat, 1.0)
        obr = cv2.warpAffine(maska, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=0.0)
        return float(np.var(obr.sum(axis=1)))

    katy = np.arange(-max_kat, max_kat + 1e-9, 0.1)
    zgrubny = float(katy[int(np.argmax([ostrosc(k) for k in katy]))])
    katy = np.arange(zgrubny - 0.1, zgrubny + 0.1 + 1e-9, 0.02)
    return float(katy[int(np.argmax([ostrosc(k) for k in katy]))])


def wyprostuj(bgr: np.ndarray, kat: float) -> np.ndarray:
    """Obrót o ``kat`` stopni wokół środka, narożniki wypełnione bielą."""
    h, w = bgr.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), kat, 1.0)
    return cv2.warpAffine(
        bgr, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255)
    )


def oczysc_strone(bgr: np.ndarray, p: Parametry) -> tuple[np.ndarray, dict]:
    """Zwraca oczyszczony obraz BGR i słownik z liczbami do raportu."""
    h, w = bgr.shape[:2]
    mediana_przed = float(np.median(bgr))

    # 1. Pole płaskie. Skala 1/8 wystarcza dla tła, a jest 64x tańsza.
    skala = 8
    male = cv2.resize(bgr, (max(w // skala, 1), max(h // skala, 1)), interpolation=cv2.INTER_AREA)
    jadro = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25))
    tlo = cv2.morphologyEx(male, cv2.MORPH_CLOSE, jadro)
    tlo = cv2.GaussianBlur(tlo, (0, 0), 6)
    tlo = cv2.resize(tlo, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    # Zamknięcie nie wypełnia ciemnego pola większego od jądra, więc takie pole trafiałoby do tła i zostałoby
    # wybielone. Tło schodzi więc nie niżej niż 75 % jasności papieru ze strony (95. percentyl kanału).
    # Cieniowanie skanera zwykle tego nie przekracza, a pole pod tym progiem zostaje atramentem.
    papier = np.percentile(male, 95, axis=(0, 1)).astype(np.float32)
    tlo = np.maximum(tlo, 0.75 * papier)
    norm0 = np.clip(bgr.astype(np.float32) / np.maximum(tlo, 1.0) * 255.0, 0.0, 255.0)
    norm0_8 = norm0.astype(np.uint8)

    # 2. Punkt bieli (do składania; maska liczona PRZED nim, żeby cienki,
    #    jasny długopis nie zniknął razem z tłem).
    norm = np.clip(norm0 / 255.0 / p.bialy, 0.0, 1.0) * 255.0

    # 3. Maska atramentu: ciemny LUB nasycony.
    lum = cv2.cvtColor(norm0_8, cv2.COLOR_BGR2GRAY)
    sat = cv2.cvtColor(norm0_8, cv2.COLOR_BGR2HSV)[..., 1]
    maska = ((lum < 215) | ((sat > 45) & (lum < 245))).astype(np.uint8)

    n, etykiety_cv, staty_cv, _ = cv2.connectedComponentsWithStats(maska, connectivity=8)
    etykiety = np.asarray(etykiety_cv, dtype=np.intp)
    staty = np.asarray(staty_cv, dtype=np.int64)
    pola = staty[:, cv2.CC_STAT_AREA]
    min_lum = np.full(n, 255.0, dtype=np.float32)
    np.minimum.at(min_lum, etykiety.ravel(), np.asarray(lum, dtype=np.float32).ravel())
    zachowaj = (pola >= p.min_plamka) | ((pola >= p.min_kropka) & (min_lum < p.prog_ciemny))
    # Cień krawędzi skanera: składowa dotyka brzegu strony i jest pasem przy nim
    # (szerokość albo wysokość obwiedni <= 5% wymiaru strony, czyli ok. 1 cm na A4 przy 300 dpi).
    # Przy 1% cień kilkumilimetrowy zostawał na wyniku jako szara plama.
    x0 = staty[:, cv2.CC_STAT_LEFT]
    y0 = staty[:, cv2.CC_STAT_TOP]
    sw = staty[:, cv2.CC_STAT_WIDTH]
    sh = staty[:, cv2.CC_STAT_HEIGHT]
    dotyka = (x0 == 0) | (y0 == 0) | (x0 + sw == w) | (y0 + sh == h)
    cienka = (sw <= max(w * 5 // 100, 1)) | (sh <= max(h * 5 // 100, 1))
    krawedz = dotyka & cienka
    zachowaj &= ~krawedz
    zachowaj[0] = False
    maska2 = zachowaj[etykiety].astype(np.uint8)
    maska2 = cv2.dilate(maska2, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    alfa = cv2.GaussianBlur(maska2.astype(np.float32), (0, 0), 1.0)[..., None]

    # 4. Składanie: atrament (z gammą) na czystej bieli.
    if p.gamma != 1.0:
        norm = (np.clip(norm / 255.0, 0.0, 1.0) ** (1.0 / p.gamma)) * 255.0
    wynik = norm * alfa + 255.0 * (1.0 - alfa)
    wynik8 = np.clip(wynik, 0, 255).astype(np.uint8)

    liczby = {
        "mediana_tla_przed": mediana_przed,
        "mediana_tla_po": float(np.median(wynik8)),
        "skladowe": int(n - 1),
        "zachowane": int(zachowaj.sum()),
        "usuniete": int(n - 1 - zachowaj.sum()),
        "krawedz": int(krawedz[1:].sum()),
    }
    return wynik8, liczby


def wymagaj_narzedzia(nazwa: str, podpowiedz: str) -> str:
    sciezka = shutil.which(nazwa)
    if not sciezka:
        sys.exit(f"Brak narzędzia `{nazwa}` w PATH. {podpowiedz}")
    return sciezka


def rasteryzuj_pdf(pdf: Path, dpi: int, katalog: Path) -> list[Path]:
    pdftoppm = wymagaj_narzedzia(
        "pdftoppm", "Zainstaluj Poppler: winget install oschwartz10612.Poppler"
    )
    prefiks = katalog / "strona"
    subprocess.run(
        [pdftoppm, "-r", str(dpi), "-png", str(pdf), str(prefiks)],
        check=True,
    )
    strony = sorted(katalog.glob("strona-*.png"))
    if not strony:
        sys.exit(f"pdftoppm nie wyprodukował żadnej strony z {pdf}")
    return strony


def wczytaj_bgr(sciezka: Path) -> np.ndarray:
    # cv2.imread nie radzi sobie z polskimi znakami w ścieżce na Windows —
    # dekodujemy z bufora.
    dane = np.fromfile(str(sciezka), dtype=np.uint8)
    obraz = cv2.imdecode(dane, cv2.IMREAD_COLOR)
    if obraz is None:
        sys.exit(f"Nie da się wczytać obrazu: {sciezka}")
    return obraz


def wczytaj_strony_bgr(sciezka: Path) -> list[np.ndarray]:
    """Strony obrazu w kolejności. O liczbie stron decyduje format pliku, nie rozszerzenie: wielostronicowy
    TIFF ze skanera daje stronę na każdą klatkę, a każdy inny format (w tym MPO z telefonu, gdzie druga klatka
    to podgląd tego samego ujęcia) daje jedną stronę z pierwszej klatki. `cv2.imdecode` czyta tylko pierwszą
    klatkę, więc klatki czytamy przez Pillow."""
    strony: list[np.ndarray] = []
    try:
        with Image.open(sciezka) as obraz:
            klatki: Iterable[Image.Image] = ImageSequence.Iterator(obraz) if obraz.format == "TIFF" else [obraz]
            for klatka in klatki:
                strony.append(cv2.cvtColor(np.array(klatka.convert("RGB")), cv2.COLOR_RGB2BGR))
    except Exception as exc:  # Pillow zgłasza dla uszkodzonych plików różne wyjątki
        sys.exit(f"Nie da się wczytać obrazu {sciezka}: {exc}")
    if not strony:
        sys.exit(f"Nie da się wczytać obrazu: {sciezka}")
    return strony


def zapisz_pdf_pil(obrazy_bgr: list[np.ndarray], wyjscie: Path, p: Parametry) -> None:
    strony = [Image.fromarray(cv2.cvtColor(o, cv2.COLOR_BGR2RGB)) for o in obrazy_bgr]
    strony[0].save(
        wyjscie,
        "PDF",
        resolution=p.dpi,
        quality=p.jakosc,
        save_all=True,
        append_images=strony[1:],
    )


def zapisz_pdf_ocr(obrazy_bgr: list[np.ndarray], wyjscie: Path, p: Parametry, katalog: Path) -> None:
    tesseract = wymagaj_narzedzia(
        "tesseract", "Zainstaluj Tesseract OCR z pakietem językowym `pol`."
    )
    lista = katalog / "lista.txt"
    pliki: list[str] = []
    for i, o in enumerate(obrazy_bgr, 1):
        plik = katalog / f"czysta-{i:03d}.png"
        Image.fromarray(cv2.cvtColor(o, cv2.COLOR_BGR2RGB)).save(plik, dpi=(p.dpi, p.dpi))
        pliki.append(str(plik))
    lista.write_text("\n".join(pliki) + "\n", encoding="utf-8")
    baza = katalog / "ocr"
    subprocess.run(
        [tesseract, str(lista), str(baza), "-l", "pol", "--dpi", str(p.dpi), "pdf"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    shutil.copyfile(baza.with_suffix(".pdf"), wyjscie)


def main(argv: list[str] | None = None) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wejscie", type=Path, help="PDF albo obraz (png/jpg/tif)")
    ap.add_argument("-o", "--wyjscie", type=Path, help="plik PDF wyjściowy")
    ap.add_argument("--dpi", type=int, default=300, help="rozdzielczość rasteryzacji PDF (domyślnie 300)")
    ap.add_argument("--bialy", type=float, default=0.92, help="punkt bieli 0–1 (domyślnie 0.92; mniej = agresywniej)")
    ap.add_argument("--min-plamka", type=int, default=40, help="min. pole składowej w px, poniżej = pyłek (domyślnie 40)")
    ap.add_argument("--gamma", type=float, default=1.0, help="gamma atramentu, <1 przyciemnia (domyślnie 1.0)")
    ap.add_argument("--jakosc", type=int, default=90, help="jakość JPEG w PDF (domyślnie 90)")
    ap.add_argument("--ocr", action="store_true", help="dodaj warstwę tekstową OCR (tesseract, język pol)")
    ap.add_argument("--podglad", type=Path, help="katalog na PNG oczyszczonych stron do obejrzenia")
    ap.add_argument("--prostuj", action="store_true", help="wyprostuj przekrzywiony skan przed czyszczeniem")
    ap.add_argument("--max-kat", type=float, default=3.0, help="maks. kąt prostowania w stopniach (domyślnie 3.0)")
    a = ap.parse_args(argv)

    if not a.wejscie.is_file():
        sys.exit(f"Nie ma pliku: {a.wejscie}")
    if not 0.5 <= a.bialy <= 1.0:
        sys.exit("--bialy musi być w przedziale 0.5–1.0")
    if not 0.0 < a.max_kat <= 45.0:
        sys.exit("--max-kat musi być w przedziale (0, 45]")
    p = Parametry(
        dpi=a.dpi, bialy=a.bialy, min_plamka=a.min_plamka, gamma=a.gamma, jakosc=a.jakosc,
        prostuj=a.prostuj, max_kat=a.max_kat,
    )
    wyjscie = a.wyjscie or a.wejscie.with_name(a.wejscie.stem + "_oczyszczony-kolor.pdf")
    if wyjscie.resolve() == a.wejscie.resolve():
        sys.exit("Wyjście nie może nadpisać wejścia.")

    with tempfile.TemporaryDirectory(prefix="oczysc_skan_") as tmp:
        katalog = Path(tmp)
        if a.wejscie.suffix.lower() == ".pdf":
            obrazy = [wczytaj_bgr(s) for s in rasteryzuj_pdf(a.wejscie, p.dpi, katalog)]
        elif a.wejscie.suffix.lower() in ROZSZERZENIA_OBRAZU:
            obrazy = wczytaj_strony_bgr(a.wejscie)
        else:
            sys.exit(f"Nieobsługiwane rozszerzenie: {a.wejscie.suffix}")

        wyniki: list[np.ndarray] = []
        dowody: list[Dowod] = []
        for i, bgr in enumerate(obrazy, 1):
            kat = 0.0
            if p.prostuj:
                kat = zmierz_kat(bgr, p.max_kat)
                bgr = wyprostuj(bgr, kat)
            obraz, liczby = oczysc_strone(bgr, p)
            wyniki.append(obraz)
            dowody.append(Dowod(strona=i, kat=kat, **liczby))
            if a.podglad:
                a.podglad.mkdir(parents=True, exist_ok=True)
                Image.fromarray(cv2.cvtColor(obraz, cv2.COLOR_BGR2RGB)).save(a.podglad / f"strona-{i:03d}.png")

        if a.ocr:
            zapisz_pdf_ocr(wyniki, wyjscie, p, katalog)
        else:
            zapisz_pdf_pil(wyniki, wyjscie, p)

    print(f"Wejście:  {a.wejscie}  ({a.wejscie.stat().st_size:,} B)")
    print(f"Wyjście:  {wyjscie}  ({wyjscie.stat().st_size:,} B), stron: {len(wyniki)}, dpi: {p.dpi}, OCR: {'tak' if a.ocr else 'nie'}")
    print("strona  mediana_tla przed->po   skladowe  zachowane  usuniete(pylki)  cien_krawedzi  kat_prostowania")
    for d in dowody:
        print(f"{d.strona:>6}  {d.mediana_tla_przed:6.1f} -> {d.mediana_tla_po:5.1f}   {d.skladowe:8}  {d.zachowane:9}  {d.usuniete:15}  {d.krawedz:13}  {d.kat:+14.2f}°")
    print("Dowód: `pdfimages -list wyjscie.pdf` ma pokazać `rgb` (kolor zachowany), nie `gray`.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
