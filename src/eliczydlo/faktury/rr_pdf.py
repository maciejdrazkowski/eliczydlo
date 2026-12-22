"""Wydruk faktury VAT RR (art. 116 ustawy o VAT) w PDF, ReportLab, A4 pionowo.

Faktura VAT RR idzie poza KSeF, więc wydruk nie ma kodu KOD I ani numeru KSeF. Treść składa
`uslugi.vat_rr`; tutaj jest tylko układ na stronie. Oświadczenie rolnika z ust. 3 drukuje się
dosłownie, bo jego brzmienie jest warunkiem ważności faktury."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

#: Art. 116 ust. 3 ustawy o VAT, w brzmieniu dosłownym.
OSWIADCZENIE_ROLNIKA = (
    "Oświadczam, że jestem rolnikiem ryczałtowym zwolnionym od podatku od towarów i usług "
    "na podstawie art. 43 ust. 1 pkt 3 ustawy o podatku od towarów i usług."
)

_CZCIONKI = os.path.join(os.path.dirname(__file__), "czcionki")
_ZWYKLA = "IBMPlexSans-Regular"
_POGRUBIONA = "IBMPlexSans-SemiBold"


@dataclass(frozen=True)
class DaneRR:
    numer: str
    data_nabycia: str
    data_wystawienia: str
    nabywca_nazwa: str
    nabywca_adres: str
    nabywca_nip: str
    dostawca_nazwa: str
    dostawca_adres: str
    dostawca_identyfikator: str
    produkt: str
    #: Klasa albo jakość produktu (art. 116 ust. 2 pkt 6). `None` dla faktur wystawionych przed tym polem.
    klasa_jakosc: str | None
    jednostka: str
    ilosc: str
    cena_jednostkowa: str
    wartosc_netto: str
    stawka_zwrotu: str
    kwota_zwrotu: str
    wartosc_brutto: str
    wartosc_brutto_slownie: str
    #: Opis zapłaty (dzień, forma, rachunek), a `None`, gdy zapłaty jeszcze nie ma.
    zaplata: str | None
    #: Tytuł wydruku: „Faktura VAT RR” albo „Faktura VAT RR KOREKTA” (art. 116 ust. 5d ustawy o VAT).
    tytul: str = "Faktura VAT RR"
    #: Korekta (art. 116 ust. 5e): faktura pierwotna, wartości przed i po, różnice i przyczyna. `None` dla faktury.
    korekta: str | None = None


def _czcionki() -> None:
    zarejestrowane = pdfmetrics.getRegisteredFontNames()
    for nazwa in (_ZWYKLA, _POGRUBIONA):
        if nazwa not in zarejestrowane:
            pdfmetrics.registerFont(TTFont(nazwa, os.path.join(_CZCIONKI, f"{nazwa}.ttf")))


def _styl(nazwa: str, czcionka: str, wyrownanie: int, rozmiar: float = 9.5) -> ParagraphStyle:
    return ParagraphStyle(nazwa, fontName=czcionka, fontSize=rozmiar, leading=rozmiar + 4, alignment=wyrownanie)


def _tabela(dane: DaneRR, style: dict[str, ParagraphStyle]) -> Table:
    naglowki = (
        "Nazwa produktu",
        "Klasa lub jakość",
        "Jm.",
        "Ilość",
        "Cena jedn. bez zwrotu",
        "Wartość netto",
        "Stawka zwrotu",
        "Kwota zwrotu",
        "Wartość z zwrotem",
    )
    wiersz = (
        dane.produkt,
        dane.klasa_jakosc or "",
        dane.jednostka,
        dane.ilosc,
        dane.cena_jednostkowa,
        dane.wartosc_netto,
        dane.stawka_zwrotu,
        dane.kwota_zwrotu,
        dane.wartosc_brutto,
    )
    komorki = [[Paragraph(escape(t), style["gruba"]) for t in naglowki]]
    komorki.append([Paragraph(escape(t), style["zwykla"]) for t in wiersz])
    stol = Table(komorki, colWidths=[30 * mm, 16 * mm, 10 * mm, 14 * mm, 20 * mm, 18 * mm, 16 * mm, 20 * mm, 22 * mm])
    stol.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#9AA0AA")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EAEE")),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return stol


def zbuduj_pdf(dane: DaneRR, sciezka: Path) -> Path:
    """Zapisuje fakturę VAT RR jako PDF. Zapis jest atomowy: plik tymczasowy obok celu
    zastępuje cel (`os.replace`), więc zajęty cel zostawia poprzedni plik i zgłasza `OSError`."""
    _czcionki()
    style = {
        "zwykla": _styl("rr-tekst", _ZWYKLA, TA_LEFT, 8.5),
        "gruba": _styl("rr-gruba", _POGRUBIONA, TA_LEFT, 8.5),
        "prawa": _styl("rr-prawa", _ZWYKLA, TA_RIGHT),
        "akapit": _styl("rr-akapit", _ZWYKLA, TA_LEFT),
        "gruby": _styl("rr-gruby", _POGRUBIONA, TA_LEFT, 10.5),
        "tytul": _styl("rr-tytul", _POGRUBIONA, TA_CENTER, 14),
    }
    tresc = [
        Paragraph(escape(f"{dane.tytul} nr {dane.numer}"), style["tytul"]),
        Spacer(1, 4 * mm),
        Paragraph(escape(f"Data nabycia: {dane.data_nabycia}   Data wystawienia: {dane.data_wystawienia}"), style["akapit"]),
        Spacer(1, 4 * mm),
        Paragraph("Dostawca (rolnik ryczałtowy)", style["gruby"]),
        Paragraph(escape(f"{dane.dostawca_nazwa}, {dane.dostawca_adres}, {dane.dostawca_identyfikator}"), style["akapit"]),
        Spacer(1, 3 * mm),
        Paragraph("Nabywca", style["gruby"]),
        Paragraph(escape(f"{dane.nabywca_nazwa}, {dane.nabywca_adres}, NIP {dane.nabywca_nip}"), style["akapit"]),
        Spacer(1, 5 * mm),
        _tabela(dane, style),
        Spacer(1, 4 * mm),
        Paragraph(
            escape(
                f"Należność ogółem wraz z kwotą zryczałtowanego zwrotu podatku: {dane.wartosc_brutto} zł, "
                f"słownie: {dane.wartosc_brutto_slownie}."
            ),
            style["gruby"],
        ),
        Spacer(1, 4 * mm),
        Paragraph(escape(OSWIADCZENIE_ROLNIKA), style["akapit"]),
        Spacer(1, 4 * mm),
        Paragraph(
            escape(dane.zaplata or "Zapłata: jeszcze nie dokonano. Zwrot podatku wpływa do podatku naliczonego dopiero po zapłacie."),
            style["akapit"],
        ),
        *([Spacer(1, 4 * mm), Paragraph(escape(dane.korekta), style["akapit"])] if dane.korekta else []),
        Spacer(1, 12 * mm),
        Table(
            [
                [
                    Paragraph("……………………………………", style["zwykla"]),
                    Paragraph("……………………………………", style["zwykla"]),
                ],
                [
                    Paragraph("Podpis osoby wystawiającej (nabywca)", style["zwykla"]),
                    Paragraph("Podpis osoby otrzymującej (rolnik)", style["zwykla"]),
                ],
            ],
            colWidths=[85 * mm, 85 * mm],
        ),
        Spacer(1, 6 * mm),
        Paragraph("Oryginał przekazywany dostawcy (art. 116 ust. 1 ustawy o VAT).", style["zwykla"]),
    ]
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = sciezka.with_name(sciezka.name + ".tmp")
    dokument = SimpleDocTemplate(
        str(tymczasowy),
        pagesize=A4,
        leftMargin=25 * mm,
        rightMargin=20 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
        title=f"{dane.tytul} {dane.numer}",
    )
    dokument.build(tresc)
    os.replace(tymczasowy, sciezka)
    return sciezka
