"""Wydruk PDF księgi KPiR za rok — te same 19 kolumn i te same wiersze, co
w `kpir-{rok}.csv` (`kpir.eksport.eksportuj_kpir`).

Zgodność z CSV nie jest obietnicą, tylko konstrukcją: komórki bierze to
samo zapytanie (`kpir.eksport.wiersze_ksiegi`, z którego korzysta też
`komorki_ksiegi` dla CSV), a sumy kolumn — roczne i miesięczne — liczą się
z tych komórek, nie z osobnego zapytania do bazy. Test czyta CSV i
sprawdza wiersze oraz sumy `DaneWydruku` — warstwy, z której `zbuduj_pdf`
rysuje tabelę.

Podsumowania: rozporządzenie MF w sprawie prowadzenia KPiR (Dz.U. 2025
poz. 1299), objaśnienia do wzoru, pkt 19: „Po zakończeniu miesiąca należy
zsumować dane z kolumn 9–16” (obowiązek), a podatnik „może” pod sumą
miesiąca wpisać sumy od początku roku do miesiąca poprzedniego i sumę od
początku roku (opcja); pkt 17: koszty z kolumny 18 po roku sumuje się.
Wydruk daje więc pod księgą tabelę „Podsumowanie miesięczne”: dla każdego
miesiąca wiersz sumy miesiąca (kolumny 9–16 i 18) i wiersz sumy narastająco
od początku roku, a na końcu „Razem — rok”. Osobna tabela, nie wiersze
wplecione w księgę, bo okres księgowy wpisu (`kpir_wpis.miesiac`) nie
musi rosnąć razem z Lp. (wpis wstecz do jeszcze otwartego miesiąca), a
kolejność wierszy księgi ma zostać taka sama jak w CSV.

Stan zamknięcia miesięcy (tabela `zamkniecie_miesiaca`) idzie do nagłówka
każdej strony: wydruk z otwartym miesiącem mówi wprost, że jest roboczy.

Czcionka: IBM Plex Sans z `faktury/czcionki/` (ta sama, co w PDF faktur) —
wbudowana Helvetica nie ma ą, ę, ł, ś, ź, ż, ń, ć, ó. Pliki są pakietu
`faktury`, ale `kpir` nie importuje z `faktury` (zależność w tę stronę nie
istnieje), więc ścieżka jest złożona tutaj, a rejestracja pod tymi samymi
nazwami jest idempotentna."""

from __future__ import annotations

import contextlib
import os
import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from eliczydlo.kpir import eksport, kolumny

_CZCIONKI = Path(__file__).resolve().parent.parent / "faktury" / "czcionki"
_ZWYKLA = "IBMPlexSans-Regular"
_POGRUBIONA = "IBMPlexSans-SemiBold"

#: Numery kolumn z kwotami, które się sumuje (9-16 i 18). Kolumna 17 jest
#: „wolna” w obecnym wzorze (tekst, nie kwota), więc nie ma sumy.
KOLUMNY_KWOT: tuple[int, ...] = (9, 10, 11, 12, 13, 14, 15, 16, 18)

#: Względne szerokości 19 kolumn; rozkładają się na szerokość strony.
_WAGI_KOLUMN: tuple[float, ...] = (
    7, 14, 25, 16, 15, 21, 21, 30, 14, 13, 14, 14, 12, 13, 13, 14, 7, 12, 16,
)

#: Szerokości tabeli „Podsumowanie miesięczne”: miesiąc, stan, liczba
#: wpisów, potem 9 kolumn kwot (`KOLUMNY_KWOT`).
_WAGI_MIESIECZNE: tuple[float, ...] = (14, 24, 8, *([16] * len(KOLUMNY_KWOT)))


@dataclass(frozen=True)
class SumaMiesiaca:
    """Podsumowanie jednego okresu księgowego „YYYY-MM”: `sumy` — suma
    kolumn z `KOLUMNY_KWOT` dla wpisów tego miesiąca, `narastajaco` — suma
    od początku roku włącznie z tym miesiącem, `wpisy` — liczba wpisów,
    `zamkniety` — czy jest wiersz w `zamkniecie_miesiaca`."""

    miesiac: str
    zamkniety: bool
    wpisy: int
    sumy: dict[int, Decimal]
    narastajaco: dict[int, Decimal]


@dataclass(frozen=True)
class DaneWydruku:
    """Wszystko, co trafia na papier. `wiersze` to napisy dokładnie takie,
    jakie zapisałby `kpir-{rok}.csv`, bez apostrofu, który eksport CSV dokłada
    przed tekstem zaczynającym się od znaku formuły (po jednym na
    kolumnę); `sumy` — suma wartości z tych wierszy per numer kolumny z
    `KOLUMNY_KWOT`; `miesiace` — podsumowania miesięczne od pierwszego
    miesiąca z wpisami do grudnia (także puste i otwarte); `rok_zamkniety`
    — czy jest wiersz w `zamkniecie_roku`."""

    rok: int
    podmiot: str
    wiersze: tuple[tuple[str, ...], ...]
    sumy: dict[int, Decimal]
    miesiace: tuple[SumaMiesiaca, ...]
    rok_zamkniety: bool


def _okresy_roku(rok: int, okresy_wpisow: list[str], zamkniete: set[str]) -> list[str]:
    """Od pierwszego miesiąca z wpisami roku do grudnia, plus każdy miesiąc,
    który ma wpis albo zamknięcie poza tym zakresem."""
    prefiks = f"{rok:04d}-"
    w_roku = [o for o in okresy_wpisow if o.startswith(prefiks)]
    pierwszy = int(min(w_roku)[5:7]) if w_roku else 1
    okresy = {f"{prefiks}{m:02d}" for m in range(pierwszy, 13)}
    return sorted(okresy | set(okresy_wpisow) | zamkniete)


def przygotuj_dane(conn: sqlite3.Connection, rok: int, *, podmiot: str) -> DaneWydruku:
    z_okresami = eksport.wiersze_ksiegi(conn, rok)
    wiersze = tuple(tuple(str(komorka) for komorka in komorki) for _, komorki in z_okresami)
    zero = Decimal("0")
    sumy = {
        nr: sum((Decimal(wiersz[nr - 1]) for wiersz in wiersze), zero)
        for nr in KOLUMNY_KWOT
    }

    zamkniete = {
        r[0]
        for r in conn.execute(
            "SELECT okres FROM zamkniecie_miesiaca WHERE okres LIKE ?", (f"{rok:04d}-%",)
        )
    }
    rok_zamkniety = (
        conn.execute("SELECT 1 FROM zamkniecie_roku WHERE rok = ?", (rok,)).fetchone()
        is not None
    )
    narastajaco = {nr: zero for nr in KOLUMNY_KWOT}
    miesiace: list[SumaMiesiaca] = []
    for okres in _okresy_roku(rok, [o for o, _ in z_okresami], zamkniete):
        wpisy = [w for (o, _), w in zip(z_okresami, wiersze, strict=True) if o == okres]
        sumy_m = {
            nr: sum((Decimal(w[nr - 1]) for w in wpisy), zero) for nr in KOLUMNY_KWOT
        }
        narastajaco = {nr: narastajaco[nr] + sumy_m[nr] for nr in KOLUMNY_KWOT}
        miesiace.append(
            SumaMiesiaca(
                miesiac=okres,
                zamkniety=okres in zamkniete,
                wpisy=len(wpisy),
                sumy=sumy_m,
                narastajaco=narastajaco,
            )
        )
    if narastajaco != sumy:
        raise RuntimeError(
            f"Sumy miesięczne KPiR {rok} nie dają sumy rocznej księgi — "
            "wydruku nie wystawiam."
        )
    return DaneWydruku(
        rok=rok,
        podmiot=podmiot,
        wiersze=wiersze,
        sumy=sumy,
        miesiace=tuple(miesiace),
        rok_zamkniety=rok_zamkniety,
    )


def opis_stanu(dane: DaneWydruku) -> str:
    """Jedno zdanie do nagłówka strony: które miesiące są zamknięte, a
    które otwarte. Otwarty miesiąc = wydruk roboczy (sumy mogą się zmienić)."""
    otwarte = [m.miesiac for m in dane.miesiace if not m.zamkniety]
    zamkniete = [m.miesiac for m in dane.miesiace if m.zamkniety]
    czesci: list[str] = []
    if otwarte:
        czesci.append(
            "WYDRUK ROBOCZY, sumy mogą się zmienić. Miesiące otwarte: " + ", ".join(otwarte)
        )
    else:
        czesci.append("Wszystkie miesiące zamknięte")
    if zamkniete and otwarte:
        czesci.append("zamknięte: " + ", ".join(zamkniete))
    czesci.append("rok zamknięty" if dane.rok_zamkniety else "rok niezamknięty")
    return "; ".join(czesci)


def _kwota(wartosc: Decimal) -> str:
    """`1234.5` -> `1 234,50` (spacja niełamliwa jako separator tysięcy)."""
    return f"{wartosc:,.2f}".replace(",", " ").replace(".", ",")


def _zarejestruj_czcionki() -> None:
    zarejestrowane = pdfmetrics.getRegisteredFontNames()
    for nazwa in (_ZWYKLA, _POGRUBIONA):
        if nazwa not in zarejestrowane:
            pdfmetrics.registerFont(TTFont(nazwa, str(_CZCIONKI / f"{nazwa}.ttf")))


def _styl(nazwa: str, font: str, wyrownanie: int, rozmiar: float = 5.6) -> ParagraphStyle:
    return ParagraphStyle(
        nazwa,
        fontName=font,
        fontSize=rozmiar,
        leading=rozmiar + 1.6,
        alignment=wyrownanie,
        splitLongWords=1,
    )


def zbuduj_pdf(dane: DaneWydruku, sciezka: Path) -> Path:
    """Zapisuje księgę jako PDF A4 poziomo: tabela 19 kolumn z powtarzanym
    nagłówkiem na każdej stronie i wierszem „Razem” na końcu, a pod nią
    „Podsumowanie miesięczne” (suma miesiąca i narastająco od początku
    roku). W nagłówku każdej strony: stan zamknięcia miesięcy.

    Zapis jest atomowy: PDF powstaje w pliku tymczasowym obok celu i dopiero
    gotowy zastępuje cel (`os.replace`). Gdy cel jest zajęty (Windows:
    PDF otwarty w przeglądarce) albo zapis się nie uda, poprzedni dobry plik
    zostaje, a `OSError` idzie do wołającego."""
    _zarejestruj_czcionki()
    naglowek = _styl("kpir-naglowek", _POGRUBIONA, TA_CENTER)
    tekst = _styl("kpir-tekst", _ZWYKLA, TA_LEFT)
    liczba = _styl("kpir-liczba", _ZWYKLA, TA_RIGHT)
    suma = _styl("kpir-suma", _POGRUBIONA, TA_RIGHT)
    suma_opis = _styl("kpir-suma-opis", _POGRUBIONA, TA_LEFT)

    tabela: list[list[Paragraph]] = [
        [Paragraph(f"{k.nr}<br/>{escape(k.skrot)}", naglowek) for k in kolumny.KOLUMNY]
    ]
    for wiersz in dane.wiersze:
        tabela.append(
            [
                Paragraph(
                    escape(_kwota(Decimal(komorka))) if k.nr in KOLUMNY_KWOT else escape(komorka),
                    liczba if k.nr in KOLUMNY_KWOT else tekst,
                )
                for k, komorka in zip(kolumny.KOLUMNY, wiersz, strict=True)
            ]
        )
    tabela.append(
        [Paragraph(f"Razem — rok {dane.rok}", suma_opis)]
        + [Paragraph("", tekst)] * 7
        + [
            Paragraph(escape(_kwota(dane.sumy[k.nr])), suma) if k.nr in KOLUMNY_KWOT else Paragraph("", tekst)
            for k in kolumny.KOLUMNY[8:]
        ]
    )

    kwotowe = [k for k in kolumny.KOLUMNY if k.nr in KOLUMNY_KWOT]
    miesieczna: list[list[Paragraph]] = [
        [Paragraph("Miesiąc", naglowek), Paragraph("Stan", naglowek), Paragraph("Wpisy", naglowek)]
        + [Paragraph(f"{k.nr}<br/>{escape(k.skrot)}", naglowek) for k in kwotowe]
    ]
    for m in dane.miesiace:
        stan = "zamknięty" if m.zamkniety else "OTWARTY"
        miesieczna.append(
            [Paragraph(m.miesiac, tekst), Paragraph(stan, tekst), Paragraph(str(m.wpisy), liczba)]
            + [Paragraph(escape(_kwota(m.sumy[k.nr])), liczba) for k in kwotowe]
        )
        miesieczna.append(
            [Paragraph("", tekst), Paragraph("narastająco od początku roku", tekst), Paragraph("", tekst)]
            + [Paragraph(escape(_kwota(m.narastajaco[k.nr])), liczba) for k in kwotowe]
        )
    miesieczna.append(
        [Paragraph(f"Razem — rok {dane.rok}", suma_opis), Paragraph("", tekst), Paragraph("", tekst)]
        + [Paragraph(escape(_kwota(dane.sumy[k.nr])), suma) for k in kwotowe]
    )

    lewy = prawy = 8 * mm
    szerokosc = landscape(A4)[0] - lewy - prawy
    waga = sum(_WAGI_KOLUMN)
    szerokosci = [szerokosc * w / waga for w in _WAGI_KOLUMN]
    stol = Table(tabela, colWidths=szerokosci, repeatRows=1)
    stol.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#9AA0AA")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EAEE")),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#E8EAEE")),
                ("SPAN", (0, -1), (7, -1)),
                ("LINEABOVE", (0, -1), (-1, -1), 0.8, colors.black),
                ("LEFTPADDING", (0, 0), (-1, -1), 1.5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 1.5),
                ("TOPPADDING", (0, 0), (-1, -1), 1.2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.2),
            ]
        )
    )

    szerokosci_m = [szerokosc * w / sum(_WAGI_MIESIECZNE) for w in _WAGI_MIESIECZNE]
    stol_m = Table(miesieczna, colWidths=szerokosci_m, repeatRows=1)
    stol_m.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#9AA0AA")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EAEE")),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#E8EAEE")),
                ("SPAN", (0, -1), (2, -1)),
                ("LINEABOVE", (0, -1), (-1, -1), 0.8, colors.black),
                ("LEFTPADDING", (0, 0), (-1, -1), 1.5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 1.5),
                ("TOPPADDING", (0, 0), (-1, -1), 1.2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.2),
            ]
        )
    )
    tytul_m = _styl("kpir-tytul-miesiecy", _POGRUBIONA, TA_LEFT, 7.5)

    stan = opis_stanu(dane)
    tytul = f"{dane.podmiot} — Podatkowa księga przychodów i rozchodów, rok {dane.rok}"

    def _strona(plotno, dokument) -> None:
        plotno.saveState()
        plotno.setFont(_POGRUBIONA, 8)
        plotno.drawString(lewy, landscape(A4)[1] - 9 * mm, tytul)
        plotno.setFont(_POGRUBIONA if "ROBOCZY" in stan else _ZWYKLA, 6.5)
        plotno.drawString(lewy, landscape(A4)[1] - 12.5 * mm, stan)
        plotno.setFont(_ZWYKLA, 7)
        plotno.drawRightString(
            landscape(A4)[0] - prawy, 6 * mm, f"Strona {dokument.page}"
        )
        plotno.restoreState()

    sciezka.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = sciezka.with_name(sciezka.name + ".tmp")
    dokument = SimpleDocTemplate(
        str(tymczasowy),
        pagesize=landscape(A4),
        leftMargin=lewy,
        rightMargin=prawy,
        topMargin=16 * mm,
        bottomMargin=11 * mm,
        title=tytul,
        invariant=1,
    )
    try:
        dokument.build(
            [stol, Spacer(1, 4 * mm), Paragraph("Podsumowanie miesięczne", tytul_m), Spacer(1, 1.5 * mm), stol_m],
            onFirstPage=_strona,
            onLaterPages=_strona,
        )
        os.replace(tymczasowy, sciezka)
    except BaseException:
        with contextlib.suppress(OSError):
            tymczasowy.unlink(missing_ok=True)
        raise
    return sciezka
