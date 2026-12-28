"""Wizualizacja PDF faktury sprzedaży — `reportlab`, NIE `weasyprint`
(weasyprint ciągnie zależność GTK, problematyczną
na Windows). Kod QR — `segno`.

KOD I (weryfikacja faktury) jest generowany zawsze — reguła i format URL
w pełni rozpoznane w patrz `eliczydlo/ksef/README.md` sekcja
"Kody QR KOD I / KOD II". Etykieta pod kodem to numer KSeF, jeśli już
nadany, w przeciwnym razie `"OFFLINE"` dla faktury offline i `"BEZ NUMERU"` dla wysłanej online.

KOD II (weryfikacja wystawcy certyfikatem offline) dotyczy WYŁĄCZNIE
faktur wystawionych w trybie offline. Podpisuje go klucz certyfikatu
offline KSeF z `core.sekrety`, a sam kod liczy `ksef.kody_qr`. Bez tego
certyfikatu faktura offline bez numeru KSeF nie dostaje PDF-u (`generuj_pdf`
odmawia), bo KOD II jest jej częścią. Faktura z numerem KSeF ma PDF z
samym KOD I.

Szata graficzna (logo, znak wodny, barwy, kontakt w nagłówku) należy do
podmiotu, nie do programu: sekcja `[faktura]` w config.toml, czytana
przez `marka_z_konfiguracji`. Bez niej faktura wychodzi w tym samym
układzie, tylko bez logo i w czerni. Układ wzorowany na papierze
firmowym kowalski.example: logo z lewej, kontakt z prawej, pasek gradientu
pod nagłówkiem i nad stopką, blady sygnet wychodzący za prawy dolny róg.

Faktura korygująca (`DaneFaktury.korekta`, FA(3) `RodzajFaktury=KOR`) ma
ten sam układ z czterema różnicami: tytuł „Faktura korygująca", blok z
danymi faktury korygowanej i przyczyną korekty pod stronami transakcji,
tabela pozycji „przed korektą / po korekcie / różnica" (te same wiersze co
`FaWiersz` w XML, `StanPrzed`) oraz kwota różnicy jako dopłata albo zwrot.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
from pathlib import Path

import segno
from reportlab.lib.colors import Color, HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from eliczydlo.bledy import FakturyError, KonfiguracjaError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.sekrety import CertyfikatOffline
from eliczydlo.core.kwoty import kwota_slownie
from eliczydlo.faktury.model import (

    PODSTAWA_ZWOLNIENIA_SME,
    ROLA_PODMIOT3_GV,
    ROLA_PODMIOT3_JST,
    STAWKI_DOPUSZCZONE,
    TEKST_ADNOTACJI_POSREDNIKA,
    TEKST_STWIERDZENIA_POSREDNIKA,
    DaneFaktury,
    Podmiot,
    PozycjaFaktury,
    podsumuj_pozycje,
    prefiks_vat_ue,
)
from eliczydlo.ksef.kody_qr import kod_i_url, kod_ii_url, skrot_faktury

_ROZMIAR_QR_MM = 32.0

# Wbudowane czcionki reportlab (Helvetica) mają kodowanie WinAnsi — bez
# ą, ę, ł, ś, ź, ż, ń, ć, ó. Pierwsza faktura (FV/2026/1) wyszła z pustymi
# kwadratami zamiast polskich liter. IBM Plex Sans (github.com/IBM/plex,
# @ibm/plex-sans 1.1.0, SIL OFL 1.1) leży w pakiecie (`faktury/czcionki/`,
# licencja obok), nie w systemie: ta sama czcionka na laptopie z Windows
# i na serwerze. Plex, nie Inter: cyfry Plexa mają domyślnie równą
# szerokość, więc kwoty w kolumnach równają się co do przecinka —
# reportlab nie włącza cech OpenType (`tnum`), Inter miałby cyfry
# proporcjonalne. Light — tylko numer faktury, duży stopień.
_CZCIONKI = Path(__file__).parent / "czcionki"
_ZWYKLA = "IBMPlexSans-Regular"
_POGRUBIONA = "IBMPlexSans-SemiBold"
_POCHYLA = "IBMPlexSans-Italic"
_CIENKA = "IBMPlexSans-Light"

# Barwy układu, nie marki: tekst, tekst drugorzędny (kontrast AA na
# bieli), linie tabeli.
_ATRAMENT = HexColor("#111318")
_SZARY = HexColor("#4A4F5A")
_LINIA = HexColor("#E3E6EA")

_LEWY = 20 * mm
_PRAWY = A4[0] - 20 * mm
_GORA = A4[1] - 14 * mm
#: Najniżej położony dół wiersza tabeli — niżej jest już stopka.
_DOL_TRESCI = 24 * mm
#: Na ostatniej stronie podsumowanie kończy się nad strefą kodu QR.
_GORA_STREFY_KSEF = 62 * mm
#: Początek tabeli na stronie drugiej i dalszych (pod małym nagłówkiem).
_GORA_KOLEJNEJ = A4[1] - 38 * mm
_ODSTEP_LITER = 0.9  # pt, etykiety wersalikami

#: Kolumny pozycji: nagłówek (1–2 linie), krawędź w mm od lewego
#: marginesu, wyrównanie. Liczby do prawej krawędzi kolumny.
_KOLUMNY: tuple[tuple[tuple[str, ...], float, str], ...] = (
    (("LP",), 0, "L"),
    (("NAZWA TOWARU LUB USŁUGI",), 7, "L"),
    (("ILOŚĆ",), 79, "P"),
    (("J.M.",), 83, "L"),
    (("CENA", "NETTO"), 114, "P"),
    (("WARTOŚĆ", "NETTO"), 136, "P"),
    (("VAT",), 148, "P"),
    (("WARTOŚĆ", "BRUTTO"), 170, "P"),
)
_SZEROKOSC_NAZWY = 58 * mm

#: Rola Podmiot3 po polsku dla wydruku (roli 8 i 10 dotyczą tylko JST i grupy VAT, jak w `faktury.model`).
_OPIS_ROLI_PODMIOT3 = {
    ROLA_PODMIOT3_JST: "jednostka podrzędna JST",
    ROLA_PODMIOT3_GV: "członek grupy VAT",
}

#: `Fa/TypKorekty` słownie — dokumentacja `TTypKorekty` w schemie FA(3).
_OPIS_TYPU_KOREKTY = {
    1: "skutek w dacie ujęcia faktury pierwotnej",
    2: "skutek w dacie wystawienia faktury korygującej",
    3: "skutek w dacie innej",
}


def _zarejestruj_czcionki() -> None:
    zarejestrowane = pdfmetrics.getRegisteredFontNames()
    for nazwa in (_ZWYKLA, _POGRUBIONA, _POCHYLA, _CIENKA):
        if nazwa not in zarejestrowane:
            pdfmetrics.registerFont(TTFont(nazwa, str(_CZCIONKI / f"{nazwa}.ttf")))


@dataclass(frozen=True)
class Marka:
    """Szata graficzna PDF faktury jednego podmiotu. Wartość domyślna to
    faktura bez logo, w czerni."""

    logo: Path | None = None
    #: Blady znak w tle, wychodzący za prawy dolny róg strony — jak na
    #: papierze firmowym. Obraz ma mieć własną przezroczystość.
    znak_wodny: Path | None = None
    #: Jedna albo dwie barwy `#RRGGBB`. Pierwsza akcentuje (etykiety,
    #: linia sprzedawcy); dwie dają gradient paska i pola „Do zapłaty”.
    kolory: tuple[str, ...] = ("#111318",)
    #: Wiersze kontaktu w prawym górnym rogu (telefon, e-mail, www).
    kontakt: tuple[str, ...] = ()
    regon: str | None = None


def marka_z_konfiguracji(cfg: Konfiguracja) -> Marka:
    """Czyta `[faktura]` z config.toml; ścieżki względem katalogu configu,
    jak `[sciezki]`. Wołane PRZED wysyłką do KSeF: brakujący plik albo
    zła barwa to odmowa przed nieodwracalnym krokiem, a nie faktura w
    rejestrze krajowym bez wizualizacji."""
    sekcja = cfg.dane_surowe.get("faktura", {})

    def odmowa(klucz: str, co: str) -> KonfiguracjaError:
        return KonfiguracjaError(f"config.toml [faktura] {klucz} = {sekcja[klucz]!r}: {co}")

    def obraz(klucz: str) -> Path | None:
        # Pusty wpis to brak obrazu, a nie błąd: wzór serwera zostawia logo i znak wodny do uzupełnienia,
        # a faktura bez nich to zwykła faktura w czerni.
        if klucz not in sekcja or sekcja[klucz] == "":
            return None
        if not isinstance(sekcja[klucz], str):
            raise odmowa(klucz, "podaj ścieżkę do pliku obrazu w cudzysłowie.")
        sciezka = cfg.katalog_glowny / sekcja[klucz]
        if not sciezka.is_file():
            raise odmowa(klucz, f"nie ma pliku {sciezka}.")
        try:
            ImageReader(str(sciezka)).getSize()
        except (OSError, ValueError) as blad:
            raise odmowa(klucz, f"plik {sciezka} nie jest obrazem, który da się wczytać.") from blad
        return sciezka

    def napisy(klucz: str, domyslne: tuple[str, ...]) -> tuple[str, ...]:
        wartosc = sekcja.get(klucz, domyslne)
        # Sam napis zamiast listy rozpadłby się po cichu na pojedyncze znaki.
        if not isinstance(wartosc, (list, tuple)) or not all(isinstance(w, str) for w in wartosc):
            raise odmowa(klucz, 'podaj listę napisów, np. ["…", "…"].')
        return tuple(wartosc)

    kolory = napisy("kolory", Marka.kolory)
    if not 1 <= len(kolory) <= 2 or not all(re.fullmatch(r"#[0-9A-Fa-f]{6}", k) for k in kolory):
        raise odmowa("kolory", 'podaj jedną albo dwie barwy w zapisie "#RRGGBB".')
    regon = cfg.dane_surowe.get("firma", {}).get("regon") or None
    return Marka(
        logo=obraz("logo"),
        znak_wodny=obraz("znak_wodny"),
        kolory=kolory,
        kontakt=napisy("kontakt", ()),
        regon=str(regon) if regon else None,
    )


def pdf_bez_kodu_ii(*, offline: bool, nr_ksef: str | None, kod_ii: CertyfikatOffline | None) -> bool:
    """Faktura offline bez numeru KSeF i bez certyfikatu offline: PDF nie powstaje,
    bo KOD II jest jego częścią, a numeru KSeF jeszcze nie ma."""
    return offline and nr_ksef is None and kod_ii is None


def _qr_reader(url: str) -> ImageReader:
    qr = segno.make(url, error="m")
    bufor = BytesIO()
    qr.save(bufor, kind="png", scale=6, border=2)
    bufor.seek(0)
    return ImageReader(bufor)


# --- Zapis liczb, dat i rachunku tak, jak czyta je człowiek -----------

_SPACJA_TYSIECY = " "  # wąska niełamliwa — „1 234,50” nie rozpadnie się na dwie linie


def _liczba(wartosc: Decimal, miejsc_min: int = 0) -> str:
    """Bez zbędnych zer po przecinku, ale co najmniej `miejsc_min`
    miejsc: ilość „1”, „2,5”; cena „600,00”, „0,125”."""
    wykladnik = wartosc.normalize().as_tuple().exponent
    miejsc = max(miejsc_min, -wykladnik if isinstance(wykladnik, int) else 0)
    return f"{wartosc:,.{miejsc}f}".replace(",", _SPACJA_TYSIECY).replace(".", ",")


def _kwota(wartosc: Decimal) -> str:
    return _liczba(wartosc.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), 2)


def _data(dzien: date) -> str:
    return dzien.strftime("%d.%m.%Y")


def _zaplacona_paragonem(d: DaneFaktury) -> bool:
    """Faktura do paragonu jest zapłacona przy kasie tylko wtedy, gdy nie niesie terminu płatności. Termin
    trafia do XML (`Platnosc/TerminPlatnosci`), więc PDF pokazuje go i kwotę do zapłaty jak XML. Termin oznacza,
    że zapłata przyjdzie później, a paragon tego nie potwierdza."""
    return d.faktura_do_paragonu and d.korekta is None and d.termin_platnosci is None


def _rachunek(numer: str) -> str:
    """Grupy po cztery znaki: IBAN „PL61 1090 …”, NRB „61 1090 …”."""
    zwarty = numer.replace(" ", "")
    glowa, reszta = (zwarty[:4], zwarty[4:]) if zwarty[:2].isalpha() else (zwarty[:2], zwarty[2:])
    return " ".join([glowa, *(reszta[i:i + 4] for i in range(0, len(reszta), 4))])


def _stawka(stawka: str) -> str:
    return f"{stawka}%" if stawka.isdigit() else stawka


def _stawka_pozycji(poz: PozycjaFaktury) -> str:
    """Stawka, którą nabywca naprawdę płaci: przy OSS i IOSS stawka jego państwa, a nie „np I”."""
    if poz.oss is None or poz.oss.stawka_panstwa is None:
        return _stawka(poz.stawka_vat)
    return f"{poz.oss.stawka_panstwa}%".replace(".", ",")


def _identyfikator(podmiot: Podmiot) -> tuple[str, str] | None:
    """Etykieta i wartość identyfikatora na PDF. Nabywca z UE ma numer VAT UE z
    prefiksem kraju (jak `KodUE`), spoza UE identyfikator podatkowy bez prefiksu.
    Nabywca `brak_id` nie ma numeru do wydrukowania: `None`, a wiersz się nie rysuje."""
    if podmiot.rodzaj_id == "brak_id":
        return None
    if podmiot.rodzaj_id == "nip":
        return "NIP", podmiot.nip
    if podmiot.rodzaj_id == "vat_ue":
        return "NR VAT UE", f"{prefiks_vat_ue(podmiot.kod_kraju)}{podmiot.nip}"
    return "NR ID", podmiot.nip


def _z_waluta(nazwa: str, waluta: str) -> str:
    """Nagłówek kwoty z kodem waluty; dla PLN bez kodu, jak dotąd."""
    return nazwa if waluta == "PLN" else f"{nazwa} {waluta}"


def _przyciemnij(kolor: Color, o: float = 0.18) -> Color:
    """Barwa marki na drobny tekst: czysta barwa marki ma na bieli
    niższy kontrast niż barwa ciemniejsza o 18%."""
    return Color(kolor.red * (1 - o), kolor.green * (1 - o), kolor.blue * (1 - o))


class _Uklad:
    """Jedna faktura na jednym płótnie. Trzyma stan układu (płótno,
    barwy, numer strony), żeby kroki nie nosiły go w parametrach."""

    def __init__(
        self,
        c: canvas.Canvas,
        dane: DaneFaktury,
        marka: Marka,
        *,
        url_kod_i: str,
        url_kod_ii: str | None = None,
        nr_ksef: str | None,
        liczba_stron: int | None,
    ) -> None:
        self.c = c
        self.dane = dane
        self.marka = marka
        self.url_kod_i = url_kod_i
        self.url_kod_ii = url_kod_ii
        self.nr_ksef = nr_ksef
        self.liczba_stron = liczba_stron
        self.strona = 1
        self.kolory = tuple(HexColor(k) for k in marka.kolory)
        self.akcent = _przyciemnij(self.kolory[0])
        if dane.korekta is not None:
            self.tytul = "Faktura korygująca"
        elif dane.rozliczone_zaliczki:
            self.tytul = "Faktura rozliczeniowa"
        elif dane.zaliczka is not None:
            self.tytul = "Faktura zaliczkowa"
        else:
            self.tytul = "Faktura VAT" if dane.tryb_vat == "vat" else "Faktura"

    # --- Prymitywy ---------------------------------------------------

    def _etykieta(self, c: canvas.Canvas, x: float, y: float, tekst: str, *,
                  kolor: Color | None = None, prawa: bool = False, rozmiar: float = 6.5) -> None:
        c.setFont(_POGRUBIONA, rozmiar)
        c.setFillColor(kolor or _SZARY)
        if prawa:
            c.drawRightString(x, y, tekst, charSpace=_ODSTEP_LITER)
        else:
            c.drawString(x, y, tekst, charSpace=_ODSTEP_LITER)

    def _wypelnij(self, c: canvas.Canvas, x: float, y: float, szer: float, wys: float,
                  promien: float = 0.0) -> None:
        """Prostokąt w barwach marki: gradient od pierwszej do drugiej
        barwy, z lewej do prawej; przy jednej barwie — jednolity."""
        c.saveState()
        sciezka = c.beginPath()
        if promien:
            sciezka.roundRect(x, y, szer, wys, promien)
        else:
            sciezka.rect(x, y, szer, wys)
        if len(self.kolory) > 1:
            c.clipPath(sciezka, stroke=0, fill=0)
            c.linearGradient(x, y, x + szer, y, self.kolory, extend=False)
        else:
            c.setFillColor(self.kolory[0])
            c.drawPath(sciezka, stroke=0, fill=1)
        c.restoreState()

    def _akapit(self, c: canvas.Canvas, x: float, y: float, tekst: str, czcionka: str,
                rozmiar: float, szer: float, interlinia: float) -> float:
        """Tekst łamany do szerokości; zwraca linię bazową PO ostatnim wierszu."""
        c.setFont(czcionka, rozmiar)
        for linia in simpleSplit(tekst, czcionka, rozmiar, szer) or [""]:
            c.drawString(x, y, linia)
            y -= interlinia
        return y

    # --- Elementy każdej strony --------------------------------------

    def _tlo_i_stopka(self) -> None:
        c = self.c
        if self.marka.znak_wodny is not None:
            obraz = ImageReader(str(self.marka.znak_wodny))
            szer_px, wys_px = obraz.getSize()
            szer = 156 * mm
            wys = szer * wys_px / szer_px
            c.drawImage(obraz, A4[0] + 7 * mm - szer, -3 * mm, width=szer, height=wys, mask="auto")

        self._wypelnij(c, _LEWY, 14 * mm, _PRAWY - _LEWY, 0.6 * mm)
        nazwa = self.dane.sprzedawca.nazwa
        prefiks = "PL" if self.dane.wymaga_prefiksu_pl else ""
        reszta = f"  ·  NIP {prefiks}{self.dane.sprzedawca.nip}"
        if self.marka.regon:
            reszta += f"  ·  REGON {self.marka.regon}"
        szer_nazwy = c.stringWidth(nazwa, _POGRUBIONA, 7)
        x = (A4[0] - szer_nazwy - c.stringWidth(reszta, _ZWYKLA, 7)) / 2
        c.setFillColor(_SZARY)
        c.setFont(_POGRUBIONA, 7)
        c.drawString(x, 9.5 * mm, nazwa)
        c.setFont(_ZWYKLA, 7)
        c.drawString(x + szer_nazwy, 9.5 * mm, reszta)
        if self.liczba_stron and self.liczba_stron > 1:
            c.drawRightString(_PRAWY, 9.5 * mm, f"strona {self.strona} z {self.liczba_stron}")

    def _logo(self, gora: float, wysokosc: float) -> None:
        c = self.c
        if self.marka.logo is not None:
            obraz = ImageReader(str(self.marka.logo))
            szer_px, wys_px = obraz.getSize()
            c.drawImage(obraz, _LEWY, gora - wysokosc, width=wysokosc * szer_px / wys_px,
                        height=wysokosc, mask="auto")
        else:
            c.setFillColor(_ATRAMENT)
            c.setFont(_POGRUBIONA, 13 if wysokosc > 12 * mm else 10)
            c.drawString(_LEWY, gora - 6 * mm, self.dane.sprzedawca.nazwa)

    def _naglowek(self) -> float:
        c = self.c
        self._logo(_GORA, 18 * mm)
        c.setFont(_ZWYKLA, 8)
        c.setFillColor(_SZARY)
        y = _GORA - 17.5 * mm + 4 * mm * (len(self.marka.kontakt) - 1)
        for wiersz in self.marka.kontakt:
            c.drawRightString(_PRAWY, y, wiersz)
            y -= 4 * mm
        pasek = _GORA - 24 * mm
        self._wypelnij(c, _LEWY, pasek, _PRAWY - _LEWY, 0.9 * mm)
        return pasek

    def _nowa_strona(self) -> None:
        c = self.c
        c.showPage()
        self.strona += 1
        self._tlo_i_stopka()
        self._logo(_GORA, 10 * mm)
        c.setFont(_ZWYKLA, 8.5)
        c.setFillColor(_SZARY)
        c.drawRightString(_PRAWY, _GORA - 8.5 * mm, f"{self.tytul} {self.dane.numer} — ciąg dalszy")
        self._wypelnij(c, _LEWY, _GORA - 15 * mm, _PRAWY - _LEWY, 0.6 * mm)

    # --- Strona pierwsza: tytuł i strony transakcji ------------------

    def _tytul(self, y: float) -> float:
        c = self.c
        d = self.dane
        self._etykieta(c, _LEWY, y, self.tytul.upper(), kolor=self.akcent, rozmiar=8)
        c.setFont(_CIENKA, 26)
        c.setFillColor(_ATRAMENT)
        c.drawString(_LEWY - 0.6 * mm, y - 11 * mm, d.numer)

        x_etykiety = _PRAWY - 64 * mm
        naglowek_pola = [
            ("Data wystawienia", _data(d.data_wystawienia)),
            # Na zaliczce P_6 to dzień otrzymania zapłaty (art. 106e ust. 1 pkt 6 ustawy o VAT).
            ("Data sprzedaży" if d.zaliczka is None else "Data otrzymania zapłaty", _data(d.data_sprzedazy)),
            ("Miejsce wystawienia", d.miejsce_wystawienia),
        ]
        # Okres z art. 19a ust. 5 pkt 4 zastępuje P_6 w XML, więc na wydruku idzie w jego miejsce.
        if d.okres_od is not None and d.okres_do is not None:
            naglowek_pola.append(("Okres rozliczeniowy", f"{_data(d.okres_od)} do {_data(d.okres_do)}"))
        for i, (etykieta, wartosc) in enumerate(naglowek_pola):
            yy = y - i * 5.5 * mm
            c.setFont(_ZWYKLA, 8)
            c.setFillColor(_SZARY)
            c.drawString(x_etykiety, yy, etykieta)
            c.setFont(_POGRUBIONA, 9)
            c.setFillColor(_ATRAMENT)
            c.drawRightString(_PRAWY, yy, wartosc)
        return y - 11 * mm

    def _podmiot(self, x: float, y: float, etykieta: str, kolor: Color, podmiot_nazwa: str,
                 adres: tuple[str, str], identyfikator: tuple[str, str] | None) -> float:
        c = self.c
        szer = 80 * mm
        self._etykieta(c, x, y, etykieta)
        c.setStrokeColor(kolor)
        c.setLineWidth(0.7)
        c.line(x, y - 2.2 * mm, x + szer, y - 2.2 * mm)
        c.setFillColor(_ATRAMENT)
        y = self._akapit(c, x, y - 8 * mm, podmiot_nazwa, _POGRUBIONA, 10, szer, 4.6 * mm)
        for wiersz in adres:
            y = self._akapit(c, x, y, wiersz, _ZWYKLA, 9, szer, 4.3 * mm)
        if identyfikator is not None:
            etykieta_id, wartosc_id = identyfikator
            c.setFillColor(_SZARY)
            c.drawString(x, y, etykieta_id)
            c.setFillColor(_ATRAMENT)
            c.drawString(x + c.stringWidth(f"{etykieta_id} ", _ZWYKLA, 9), y, wartosc_id)
        return y

    def _podmioty(self, y: float) -> float:
        s, n = self.dane.sprzedawca, self.dane.nabywca
        dol_s = self._podmiot(_LEWY, y, "SPRZEDAWCA", self.kolory[0], s.nazwa,
                              (s.adres_l1, s.adres_l2), _identyfikator(s))
        dol_n = self._podmiot(_LEWY + 90 * mm, y, "NABYWCA", self.kolory[-1], n.nazwa,
                              (n.adres_l1, n.adres_l2), _identyfikator(n))
        return min(dol_s, dol_n)

    def _podmioty_trzecie(self, y: float) -> float:
        """Podmioty trzecie z XML (Podmiot3): rola, nazwa i NIP pod stronami faktury, bo bez nich wydruk nie mówi,
        czyja to sprzedaż, choć XML ją niesie. Zwraca linię bazową pod ostatnim wierszem; reszta układu zaczyna się
        od niej, więc przesuwa się razem z blokiem."""
        c = self.c
        for podmiot in self.dane.podmiot3:
            self._etykieta(c, _LEWY, y, "PODMIOT TRZECI", kolor=self.akcent)
            y = self._akapit(
                c, _LEWY, y - 5 * mm,
                f"{_OPIS_ROLI_PODMIOT3.get(podmiot.rola, 'podmiot trzeci')}: {podmiot.nazwa}, NIP {podmiot.nip}",
                _POGRUBIONA, 9, _PRAWY - _LEWY, 4.3 * mm,
            )
            y -= 3 * mm
        return y

    def _dane_korekty(self, y: float) -> float:
        """Faktura korygowana (numer, data, numer KSeF) i przyczyna korekty
        — art. 106j ust. 2 ustawy o VAT. Wołane tylko dla korekty."""
        c = self.c
        korekta = self.dane.korekta
        assert korekta is not None
        szer = 80 * mm
        self._etykieta(c, _LEWY, y, "DOTYCZY FAKTURY", kolor=self.akcent)
        self._etykieta(c, _LEWY + 90 * mm, y, "PRZYCZYNA KOREKTY", kolor=self.akcent)
        c.setStrokeColor(_LINIA)
        c.setLineWidth(0.5)
        c.line(_LEWY, y - 2.2 * mm, _LEWY + szer, y - 2.2 * mm)
        c.line(_LEWY + 90 * mm, y - 2.2 * mm, _PRAWY, y - 2.2 * mm)

        lewa = y - 7 * mm
        for etykieta, wartosc in (
            ("Numer", korekta.numer_korygowanej),
            ("Data wystawienia", _data(korekta.data_wystawienia_korygowanej)),
        ):
            c.setFont(_ZWYKLA, 8.5)
            c.setFillColor(_SZARY)
            c.drawString(_LEWY, lewa, etykieta)
            c.setFont(_POGRUBIONA, 9)
            c.setFillColor(_ATRAMENT)
            c.drawString(_LEWY + 30 * mm, lewa, wartosc)
            lewa -= 5 * mm
        # Numer KSeF (35 znaków) nie mieści się obok etykiety w kolumnie
        # 80 mm — idzie w osobnej linii, jak na stopce w bloku KSeF.
        c.setFont(_ZWYKLA, 8.5)
        c.setFillColor(_SZARY)
        c.drawString(_LEWY, lewa, "Numer KSeF")
        lewa -= 4.6 * mm
        c.setFont(_POGRUBIONA, 9)
        c.setFillColor(_ATRAMENT)
        c.drawString(_LEWY, lewa, korekta.nr_ksef_korygowanej)
        lewa -= 5 * mm

        c.setFillColor(_ATRAMENT)
        prawa = self._akapit(c, _LEWY + 90 * mm, y - 7 * mm, korekta.przyczyna,
                             _ZWYKLA, 9, _PRAWY - _LEWY - 90 * mm, 4.3 * mm)
        c.setFillColor(_SZARY)
        prawa = self._akapit(
            c, _LEWY + 90 * mm, prawa - 1 * mm,
            f"Typ korekty {korekta.typ}: {_OPIS_TYPU_KOREKTY[korekta.typ]}",
            _POCHYLA, 8, _PRAWY - _LEWY - 90 * mm, 3.8 * mm,
        )
        return min(lewa, prawa)

    # --- Pozycje -----------------------------------------------------

    def _naglowek_tabeli(self, y: float) -> float:
        c = self.c
        for linie, krawedz, wyrownanie in _KOLUMNY:
            x = _LEWY + krawedz * mm
            if linie[-1] in ("NETTO", "BRUTTO"):
                linie = (*linie[:-1], _z_waluta(linie[-1], self.dane.waluta))
            for i, linia in enumerate(linie):
                yy = y - (2.4 if len(linie) == 2 and i == 0 else 5.2) * mm
                self._etykieta(c, x, yy, linia, prawa=wyrownanie == "P", rozmiar=6)
        y -= 7.4 * mm
        c.setStrokeColor(_ATRAMENT)
        c.setLineWidth(0.8)
        c.line(_LEWY, y, _PRAWY, y)
        return y

    @staticmethod
    def _wysokosc_wiersza(linii: int) -> float:
        return (5.0 + (linii - 1) * 4.2 + 2.9) * mm

    @staticmethod
    def _komorki(lp: int, poz: PozycjaFaktury, na_dzien: date) -> tuple[str, ...]:
        return (
            str(lp), "", _liczba(poz.ilosc), poz.jm, _liczba(poz.cena_netto, 2),
            _kwota(poz.wartosc_netto), _stawka_pozycji(poz), _kwota(poz.wartosc_brutto(na_dzien)),
        )

    def _wiersz(self, y: float, komorki: tuple[str, ...], nazwa: list[str], ostatni: bool,
                *, podpis: str | None = None) -> float:
        """`podpis` — drobna linia pod nazwą (w korekcie: „przed korektą”,
        „po korekcie”); wiersz rośnie o nią tak samo jak o linię nazwy."""
        c = self.c
        baza = y - 5 * mm
        for i, (tekst, (_, krawedz, wyrownanie)) in enumerate(zip(komorki, _KOLUMNY)):
            c.setFont(_POGRUBIONA if i == 7 else _ZWYKLA, 9)
            c.setFillColor(_SZARY if i == 0 else _ATRAMENT)
            x = _LEWY + krawedz * mm
            if wyrownanie == "P":
                c.drawRightString(x, baza, tekst)
            else:
                c.drawString(x, baza, tekst)
        c.setFont(_ZWYKLA, 9)
        c.setFillColor(_ATRAMENT)
        for i, linia in enumerate(nazwa):
            c.drawString(_LEWY + _KOLUMNY[1][1] * mm, baza - i * 4.2 * mm, linia)
        linii = len(nazwa)
        if podpis is not None:
            c.setFont(_POCHYLA, 7.5)
            c.setFillColor(_SZARY)
            c.drawString(_LEWY + _KOLUMNY[1][1] * mm, baza - linii * 4.2 * mm, podpis)
            linii += 1
        dol = y - self._wysokosc_wiersza(linii)
        c.setStrokeColor(_ATRAMENT if ostatni else _LINIA)
        c.setLineWidth(0.8 if ostatni else 0.5)
        c.line(_LEWY, dol, _PRAWY, dol)
        return dol

    def _zaliczki_rozliczone(self, y: float) -> float:
        """Zaliczki odliczone fakturą ROZ (art. 106f ust. 3): numer, data otrzymania i
        kwota brutto każdej, żeby nabywca widział, skąd biorą się sumy pozostałe."""
        c = self.c
        self._etykieta(c, _LEWY, y, "ODLICZONE ZALICZKI", kolor=self.akcent, rozmiar=7)
        y -= 5 * mm
        for rozliczana in self.dane.rozliczone_zaliczki:
            zaliczka = rozliczana.zaliczka
            c.setFont(_ZWYKLA, 9)
            c.setFillColor(_ATRAMENT)
            c.drawString(_LEWY, y, f"{rozliczana.numer} z dnia {_data(zaliczka.data_otrzymania)}")
            c.drawRightString(_PRAWY, y, f"{_kwota(zaliczka.kwota_zaplaty)} PLN")
            y -= 4.5 * mm
            # Art. 106f ust. 3: faktura rozliczeniowa podaje numer KSeF każdej zaliczki, gdy jest nadany.
            if rozliczana.nr_ksef is not None:
                c.drawString(_LEWY, y, f"Nr KSeF: {rozliczana.nr_ksef}")
                y -= 4.5 * mm
        return y

    def _wartosc_zamowienia(self, y: float) -> float:
        """Suma zamówienia pod tabelą zaliczki. Kafel obok pokazuje tylko otrzymaną zapłatę."""
        c = self.c
        sumy = podsumuj_pozycje(
            self.dane.pozycje,
            self.dane.data_sprzedazy,
            nabywca_podatnik=self.dane.nabywca.czy_podatnik,
        )
        c.setFont(_POGRUBIONA, 9)
        c.setFillColor(_ATRAMENT)
        c.drawString(_LEWY, y, "Wartość zamówienia")
        c.drawRightString(
            _PRAWY, y, f"netto {_kwota(sumy.netto)}, podatek {_kwota(sumy.vat)}, brutto {_kwota(sumy.brutto)} PLN"
        )
        return y - 4.5 * mm

    def _tabela(self, y: float) -> float:
        y = self._naglowek_tabeli(y)
        # Wiersze tabeli: (komórki, nazwa, podpis pod nazwą). Faktura
        # korygująca pokazuje każdą korygowaną pozycję trzy razy — stan przed
        # korektą, stan po korekcie (numeracja jak `NrWierszaFa` w XML) i
        # różnicę, z której biorą się sumy faktury.
        wiersze: list[tuple[tuple[str, ...], list[str], str | None]] = []
        pozycje = self.dane.pozycje
        for lp, poz in enumerate(pozycje, start=1):
            nazwa = simpleSplit(poz.nazwa, _ZWYKLA, 9, _SZEROKOSC_NAZWY) or [""]
            if self.dane.korekta is None:
                # Kwotę podatku pozycji zamówienia podaje się osobno (art. 106f ust. 1 pkt 4 ustawy o VAT).
                podpis = (
                    None
                    if self.dane.zaliczka is None
                    else f"kwota podatku {_kwota(poz.kwota_vat(self.dane.data_sprzedazy))} PLN"
                )
                wiersze.append((self._komorki(lp, poz, self.dane.data_sprzedazy), nazwa, podpis))
                continue
            wiersze.append((
                self._komorki(lp, poz, self.dane.data_sprzedazy),
                nazwa,
                "przed korektą" if poz.stan_przed else "po korekcie",
            ))
            if not poz.stan_przed and lp > 1 and pozycje[lp - 2].stan_przed:
                przed = pozycje[lp - 2]
                netto = poz.wartosc_netto - przed.wartosc_netto
                brutto = (
                    poz.wartosc_brutto(self.dane.data_sprzedazy)
                    - przed.wartosc_brutto(self.dane.data_sprzedazy)
                )
                wiersze.append((
                    ("", "", "", "", "", _kwota(netto), _stawka(poz.stawka_vat), _kwota(brutto)),
                    ["Różnica"],
                    None,
                ))
        na_stronie = 0
        for i, (komorki, nazwa, podpis) in enumerate(wiersze):
            linii = len(nazwa) + (1 if podpis else 0)
            if na_stronie and y - self._wysokosc_wiersza(linii) < _DOL_TRESCI:
                self._nowa_strona()
                y = self._naglowek_tabeli(_GORA_KOLEJNEJ)
                na_stronie = 0
            y = self._wiersz(y, komorki, nazwa, ostatni=i == len(wiersze) - 1, podpis=podpis)
            na_stronie += 1
        return y

    # --- Podsumowanie, płatność, KSeF --------------------------------

    def _podsumowanie(self, c: canvas.Canvas, y: float) -> float:
        """Rysuje na `c` i zwraca dół bloku. `c` jest parametrem, bo ten
        sam kod mierzy blok na płótnie roboczym, zanim `rysuj` zdecyduje,
        czy zmieści się nad strefą KSeF."""
        return min(self._platnosc(c, y), self._sumy(c, y))

    def _platnosc(self, c: canvas.Canvas, y: float) -> float:
        d = self.dane
        szer = 80 * mm
        self._etykieta(c, _LEWY, y, "PŁATNOŚĆ")
        c.setStrokeColor(_LINIA)
        c.setLineWidth(0.5)
        c.line(_LEWY, y - 2.2 * mm, _LEWY + szer, y - 2.2 * mm)
        y -= 7 * mm
        wiersze: list[tuple[str, str]] = []
        # Zaliczka potwierdza zapłatę, która już wpłynęła, a faktura do paragonu wystawiana jest za sprzedaż zapłaconą
        # przy kasie: bez formy, terminu i rachunku do przelewu.
        otrzymana = d.zaliczka is not None and d.korekta is None
        zaplacona_paragonem = _zaplacona_paragonem(d)
        zaplacona = otrzymana or zaplacona_paragonem
        if otrzymana:
            wiersze.append(("Zapłata", "otrzymana"))
        elif zaplacona_paragonem:
            wiersze.append(("Zapłata", "paragonem"))
        elif d.rachunek_iban:
            wiersze.append(("Forma płatności", "przelew"))
        if d.termin_platnosci is not None and not zaplacona:
            termin = _data(d.termin_platnosci)
            dni = (d.termin_platnosci - d.data_wystawienia).days
            if dni > 0:
                termin += f" ({dni} {'dzień' if dni == 1 else 'dni'})"
            wiersze.append(("Nowy termin" if d.korekta is not None else "Termin płatności", termin))
        for etykieta, wartosc in wiersze:
            c.setFont(_ZWYKLA, 8.5)
            c.setFillColor(_SZARY)
            c.drawString(_LEWY, y, etykieta)
            c.setFont(_POGRUBIONA, 9)
            c.setFillColor(_ATRAMENT)
            c.drawString(_LEWY + 30 * mm, y, wartosc)
            y -= 5 * mm

        # Rachunek do zapłaty — snapshot z chwili wystawienia,
        # patrz `DaneFaktury.rachunek_iban` i migracja 0027. `None` na
        # fakturze wystawionej PRZED tą migracją oznacza "nie wiadomo",
        # NIGDY "nie było" — PDF musi to powiedzieć wprost, nie zostawić
        # pustej linijki i nie dopisać rachunku, którego zapisany wiersz nie
        # ma (przedruk starej faktury nie ma prawa wiedzieć więcej niż ona).
        if not zaplacona:
            c.setFont(_ZWYKLA, 8.5)
            c.setFillColor(_SZARY)
            c.drawString(_LEWY, y, "Numer rachunku")
            y -= 5.2 * mm
            c.setFillColor(_ATRAMENT)
        if d.rachunek_iban and not zaplacona:
            c.setFont(_POGRUBIONA, 10.5)
            c.drawString(_LEWY, y, _rachunek(d.rachunek_iban))
            y -= 4.4 * mm
            if d.rachunek_bank:
                c.setFillColor(_SZARY)
                y = self._akapit(c, _LEWY, y, d.rachunek_bank, _ZWYKLA, 8.5, szer, 4 * mm)
        elif not zaplacona:
            y = self._akapit(
                c, _LEWY, y, "nie zapisano (faktura sprzed wprowadzenia tego pola)",
                _ZWYKLA, 9, szer, 4.2 * mm,
            )

        if d.czy_mpp_obowiazkowy:
            # Adnotacja wymagana art. 106e ust. 1 pkt 18a ustawy o VAT —
            # obowiązkowy mechanizm podzielonej płatności (zadanie,
            # odpowiednik P_18A="1" w XML FA(3)).
            tekst = "mechanizm podzielonej płatności"
            y -= 2.5 * mm
            szer_tekstu = c.stringWidth(tekst, _POGRUBIONA, 8.5)
            c.setStrokeColor(self.kolory[0])
            c.setLineWidth(0.8)
            c.roundRect(_LEWY, y - 2.2 * mm, szer_tekstu + 6 * mm, 7 * mm, 1.5 * mm, stroke=1, fill=0)
            c.setFont(_POGRUBIONA, 8.5)
            c.setFillColor(self.akcent)
            c.drawString(_LEWY + 3 * mm, y, tekst)
            y -= 9 * mm

        if d.metoda_kasowa:
            # Wyrazy wymagane art. 106e ust. 1 pkt 16 ustawy o VAT: nabywca odliczy VAT dopiero po zapłacie.
            y -= 1.5 * mm
            y = self._akapit(c, _LEWY, y, "metoda kasowa", _POGRUBIONA, 8.5, szer, 4 * mm)

        if d.czy_odwrotne_obciazenie:
            # Napis wymagany art. 106e ust. 1 pkt 18 ustawy o VAT: np II, albo np I z wskazaniem nabywcy.
            y -= 1.5 * mm
            y = self._akapit(
                c, _LEWY, y, "odwrotne obciążenie", _POGRUBIONA, 8.5, szer, 4 * mm,
            )

        for tekst_adnotacji in (*self._adnotacje_posrednika(d), *self._adnotacje_oss(d)):
            y -= 1.5 * mm
            y = self._akapit(c, _LEWY, y, tekst_adnotacji, _POGRUBIONA, 8.5, szer, 4 * mm)

        if d.tryb_vat == "zwolniony_113":
            y -= 1.5 * mm
            c.setFillColor(_SZARY)
            if d.zwolnienie_sme_kraj is not None:
                # Ta sama podstawa, numer EX i państwo co w P_19C: wydruk nie może mówić czegoś innego niż XML wysłany do KSeF.
                tekst_zwolnienia = (
                    f"Sprzedaż zwolniona z VAT na podstawie {PODSTAWA_ZWOLNIENIA_SME}, "
                    f"numer EX {d.zwolnienie_sme_ex}, państwo {d.zwolnienie_sme_kraj}."
                )
            else:
                podstawa = "art. 113 ust. 9" if d.zwolnienie_ust_9 else "art. 113 ust. 1"
                tekst_zwolnienia = f"Sprzedaż zwolniona z VAT na podstawie {podstawa} ustawy o VAT."
            y = self._akapit(c, _LEWY, y, tekst_zwolnienia, _POCHYLA, 8.5, szer, 4 * mm)
        return y

    @staticmethod
    def _adnotacje_oss(d: DaneFaktury) -> tuple[str, ...]:
        """Podatek państwa konsumenta osobno dla każdej stawki: nie jest polskim VAT, więc nie stoi w jego kolumnie."""
        stawki = sorted(
            {p.oss.stawka_panstwa for p in d.pozycje if p.oss is not None and p.oss.stawka_panstwa is not None}
        )
        linie = []
        for stawka in stawki:
            pozycje = [p for p in d.pozycje if p.oss is not None and p.oss.stawka_panstwa == stawka]
            netto = sum((p.wartosc_netto for p in pozycje), Decimal("0.00"))
            podatek = sum((p.vat_panstwa for p in pozycje), Decimal("0.00"))
            procent = f"{stawka}%".replace(".", ",")
            linie.append(
                f"Podatek od wartości dodanej państwa konsumenta ({d.nabywca.kod_kraju}), stawka {procent}: "
                f"netto {_kwota(netto)} {d.waluta}, podatek {_kwota(podatek)} {d.waluta}"
            )
        return tuple(linie)

    @staticmethod
    def _adnotacje_posrednika(d: DaneFaktury) -> tuple[str, ...]:
        """Teksty na wydruku dla pośrednika w procedurze trójstronnej (art. 136 ust. 1 pkt 1, 2 i 4)."""
        if not d.vat_ue_posrednik:
            return ()
        return (
            TEKST_ADNOTACJI_POSREDNIKA,
            TEKST_STWIERDZENIA_POSREDNIKA,
            f"Numer VAT UE ostatniego w kolejności podatnika: {d.vat_ue_ostatni}",
        )

    def _sumy(self, c: canvas.Canvas, y: float) -> float:
        d = self.dane
        x0 = _LEWY + 92 * mm
        krawedzie = (x0, _LEWY + 128 * mm, _LEWY + 150 * mm, _PRAWY)
        pln = d.waluta == "PLN"
        etykiety = ("STAWKA", _z_waluta("NETTO", d.waluta), "VAT" if pln else "VAT PLN",
                    _z_waluta("BRUTTO", d.waluta))
        for etykieta, x in zip(etykiety, krawedzie):
            self._etykieta(c, x, y, etykieta, prawa=x != x0)
        c.setStrokeColor(_LINIA)
        c.setLineWidth(0.5)
        c.line(x0, y - 2.2 * mm, _PRAWY, y - 2.2 * mm)
        y -= 7 * mm

        # Netto i brutto w walucie faktury, VAT w złotych (art. 106e ust. 11 ustawy o VAT).
        per_stawka = d.sumy.per_stawka
        vat_pln = d.vat_pln_per_stawka()
        wiersze = [
            (_stawka(s), per_stawka[s][0], vat_pln[s], per_stawka[s][2])
            for s in STAWKI_DOPUSZCZONE if s in per_stawka
        ]
        if len(wiersze) > 1:
            wiersze.append(("Razem", d.netto, d.vat_pln, d.brutto))
        for i, (stawka, netto, vat, brutto) in enumerate(wiersze):
            razem = i == len(wiersze) - 1 and len(wiersze) > 1
            if razem:
                c.setStrokeColor(_LINIA)
                c.line(x0, y + 3.6 * mm, _PRAWY, y + 3.6 * mm)
            c.setFont(_POGRUBIONA if razem else _ZWYKLA, 9)
            c.setFillColor(_ATRAMENT)
            c.drawString(x0, y, stawka)
            for tekst, x in zip((_kwota(netto), _kwota(vat), _kwota(brutto)), krawedzie[1:]):
                c.drawRightString(x, y, tekst)
            y -= 5 * mm

        # Korekta: kwota to RÓŻNICA (P_15 korekty) — dodatnia to dopłata
        # nabywcy, ujemna to zwrot. Na kafelku stoi wartość bezwzględna z
        # nazwą kierunku, żeby „-369,00 do zapłaty” nie wymagało tłumaczenia.
        etykieta_kwoty = "OTRZYMANA ZAPŁATA" if d.zaliczka is not None else "DO ZAPŁATY"
        if _zaplacona_paragonem(d):
            etykieta_kwoty = "ZAPŁACONO"
        kwota = d.brutto
        if d.korekta is not None:
            etykieta_kwoty = "DO ZWROTU" if d.brutto < 0 else "DO DOPŁATY"
            kwota = abs(d.brutto)
        wys = 19 * mm
        dol = y - wys + 1 * mm
        self._wypelnij(c, x0, dol, _PRAWY - x0, wys, promien=2 * mm)
        self._etykieta(c, x0 + 5 * mm, dol + wys - 6.5 * mm, etykieta_kwoty, kolor=white, rozmiar=7)
        c.setFillColor(white)
        c.setFont(_POGRUBIONA, 9)
        c.drawRightString(_PRAWY - 5 * mm, dol + 5.2 * mm, d.waluta)
        c.setFont(_POGRUBIONA, 20)
        c.drawRightString(_PRAWY - 5 * mm - c.stringWidth(f" {d.waluta}", _POGRUBIONA, 9) - 0.5 * mm,
                          dol + 5.2 * mm, _kwota(kwota))
        c.setFillColor(_SZARY)
        if not pln:
            # `kwota_slownie` zna tylko złote; kwota w walucie obcej bez słownie.
            return dol - 4.5 * mm
        y = self._akapit(c, x0, dol - 4.5 * mm, f"słownie: {kwota_slownie(kwota)}",
                         _POCHYLA, 8, _PRAWY - x0, 3.7 * mm)
        przed = d.kwota_przed_korekty
        if przed is None:
            return y
        # Korekta zaliczki (KOR_ZAL) i rozliczenia (KOR_ROZ): sama kwota to RÓŻNICA, więc
        # obok stoi kwota przed korektą (`P_15ZK` z XML) i po niej.
        opis = "zaliczka" if d.korekta and d.korekta.rodzaj_korygowanej == "ZAL" else "pozostało do zapłaty"
        return self._akapit(
            c, x0, y - 1.5 * mm,
            f"{opis} przed korektą: {_kwota(przed)} PLN, po korekcie: {_kwota(przed + d.brutto)} PLN",
            _ZWYKLA, 8, _PRAWY - x0, 3.7 * mm)

    def _ksef(self) -> None:
        c = self.c
        bok = _ROZMIAR_QR_MM * mm
        dol = 23 * mm
        c.drawImage(_qr_reader(self.url_kod_i), _LEWY, dol, width=bok, height=bok)
        c.setFont(_POGRUBIONA, 7)
        # Offline to faktura z KOD II (`url_kod_ii`). Bez numeru faktura offline jest OFFLINE, a wysłana online
        # czeka na numer, więc taka dostaje BEZ NUMERU.
        offline = self.url_kod_ii is not None
        c.setFillColor(_ATRAMENT)
        c.drawString(_LEWY + 1.2 * mm, dol - 3 * mm,
                     self.nr_ksef if self.nr_ksef else ("OFFLINE" if offline else "BEZ NUMERU"))

        x = _LEWY + bok + 6 * mm
        if self.url_kod_ii is not None:
            c.drawImage(_qr_reader(self.url_kod_ii), x, dol, width=bok, height=bok)
            c.setFont(_POGRUBIONA, 7)
            c.setFillColor(_ATRAMENT)
            c.drawString(x + 1.2 * mm, dol - 3 * mm, "CERTYFIKAT")
            x += bok + 6 * mm
        y = dol + bok - 4 * mm
        self._etykieta(c, x, y, "WERYFIKACJA W KSEF", kolor=self.akcent)
        c.setFont(_ZWYKLA, 8)
        c.setFillColor(_SZARY)
        c.drawString(x, y - 6 * mm, "Numer KSeF")
        c.setFont(_POGRUBIONA, 9)
        c.setFillColor(_ATRAMENT)
        c.drawString(x, y - 10.5 * mm,
                     self.nr_ksef if self.nr_ksef else ("nadawany po przesłaniu (tryb offline)" if offline
                                                        else "wysłana, numer KSeF jeszcze nienadany"))
        c.setFillColor(_SZARY)
        self._akapit(
            c, x, y - 16.5 * mm,
            "Zeskanuj kod QR, aby sprawdzić fakturę w Krajowym Systemie e-Faktur. "
            "Ten dokument jest wizualizacją faktury ustrukturyzowanej.",
            _ZWYKLA, 7.5, min(80 * mm, _PRAWY - x), 3.6 * mm,
        )

    # --- Całość ------------------------------------------------------

    def rysuj(self) -> int:
        """Rysuje całą fakturę i zwraca liczbę stron."""
        self.c.setTitle(f"{self.tytul} {self.dane.numer}")
        self.c.setAuthor(self.dane.sprzedawca.nazwa)
        self._tlo_i_stopka()
        y = self._naglowek()
        y = self._tytul(y - 11 * mm)
        y = self._podmioty(y - 14 * mm)
        if self.dane.podmiot3:
            y = self._podmioty_trzecie(y - 8 * mm)
        if self.dane.korekta is not None:
            y = self._dane_korekty(y - 10 * mm)
        if self.dane.rozliczone_zaliczki:
            y = self._zaliczki_rozliczone(y - 10 * mm)
        y = self._tabela(y - 11 * mm)
        if self.dane.zaliczka is not None and self.dane.korekta is None:
            y = self._wartosc_zamowienia(y - 6 * mm)
        y -= 10 * mm
        robocze = canvas.Canvas(BytesIO(), pagesize=A4, initialFontName=_ZWYKLA)
        if self._podsumowanie(robocze, y) < _GORA_STREFY_KSEF:
            self._nowa_strona()
            y = _GORA_KOLEJNEJ
        self._podsumowanie(self.c, y)
        self._ksef()
        self.c.showPage()
        return self.strona


def generuj_pdf(
    dane: DaneFaktury,
    xml_bytes: bytes,
    *,
    srodowisko: str,
    nr_ksef: str | None,
    sciezka_wyjsciowa: Path,
    marka: Marka | None = None,
    offline: bool = False,
    kod_ii: CertyfikatOffline | None = None,
) -> Path:
    """Renderuje wizualizację PDF faktury (nagłówek, pozycje, sumy, KOD
    I). Zwraca `sciezka_wyjsciowa` po zapisaniu.

    Faktura `offline` dostaje KOD II, gdy podano certyfikat. Bez numeru KSeF
    i bez certyfikatu PDF nie powstaje (`FakturyError`), a nie jest rysowany
    bez KOD II.

    Dwa przebiegi: pierwszy, na płótnie roboczym, liczy strony, żeby
    stopka mogła napisać „strona 1 z 2”. Układ jest deterministyczny,
    więc drugi przebieg łamie strony dokładnie tak samo."""
    if pdf_bez_kodu_ii(offline=offline, nr_ksef=nr_ksef, kod_ii=kod_ii):
        raise FakturyError(
            "Faktura offline bez numeru KSeF nie ma PDF-u bez certyfikatu offline "
            f"(ksef-offline-{srodowisko}.p12): KOD II nie ma czym się podpisać. "
            "PDF powstanie po dosłaniu faktury do KSeF.",
            kod="faktury.pdf_bez_kodu_ii",
        )
    _zarejestruj_czcionki()
    marka = marka or Marka()
    url_kod_i = kod_i_url(srodowisko, dane.sprzedawca.nip, dane.data_wystawienia, xml_bytes)
    url_kod_ii: str | None = None
    if offline and kod_ii is not None:
        url_kod_ii = kod_ii_url(
            srodowisko, dane.sprzedawca.nip, kod_ii.numer_seryjny, skrot_faktury(xml_bytes), kod_ii.klucz
        )

    def przebieg(cel: BytesIO | str, liczba_stron: int | None) -> int:
        c = canvas.Canvas(cel, pagesize=A4, initialFontName=_ZWYKLA)
        strony = _Uklad(c, dane, marka, url_kod_i=url_kod_i, url_kod_ii=url_kod_ii, nr_ksef=nr_ksef,
                        liczba_stron=liczba_stron).rysuj()
        c.save()
        return strony

    liczba_stron = przebieg(BytesIO(), None)
    sciezka_wyjsciowa.parent.mkdir(parents=True, exist_ok=True)
    przebieg(str(sciezka_wyjsciowa), liczba_stron)
    return sciezka_wyjsciowa
