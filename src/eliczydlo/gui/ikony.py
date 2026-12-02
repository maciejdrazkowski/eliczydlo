"""Ikony interfejsu — kreska rysowana ścieżką SVG, kolor podawany z
`gui.styl`, nigdy zapisany tutaj.

## Dlaczego ścieżki, a nie pliki graficzne ani znaki Unicode

Makiety rysują ikonę
przy KAŻDEJ pozycji nawigacji, przy każdym kroku procesu, przy każdym
statusie i na każdym kafelku KPI. Bez nich układ jest wierny, a wygląd
nie — ikona niesie tu połowę rozpoznawalności pozycji.

Trzy drogi odpadły, każda z osobnego powodu:

- **Pliki PNG/SVG na dysku.** `pyproject.toml` nie pakuje dziś zasobów
  nie-`.py` z `gui/` (to samo ustalenie, które opisuje `styl.arkusz`
  w komentarzu przy `FileNotFoundError`) — ikony jechałyby z repozytorium
  i znikały z koła. Ścieżka w kodzie tego problemu nie ma.
- **Znaki Unicode (`⚠`, `✓`, `🏦`).** Kształt zależy wtedy od tego, jaki
  font systemowy złapie dany znak; część z nich Windows renderuje jako
  kolorowe emoji, których koloru nie da się nadpisać, część zastępuje
  prostokątem. Ikona, która na jednej maszynie jest ostrzeżeniem, a na
  drugiej pustym kwadratem, jest gorsza niż jej brak.
- **Font ikonowy.** To ten sam problem co pliki, plus zależność.

## Dlaczego kolor jest argumentem, a nie stałą w tym module

`test_gui_styl.py::test_zero_hex_poza_styl_py` zabrania literału hex w
każdym pliku `gui/` poza `styl.py` i ma rację również tutaj: ikona
pomalowana własnym, lokalnie wpisanym szarym byłaby dokładnie tym
dziewiątym kolorem wynalezionym przy innej okazji, przed którym broni
się `styl.py`. Dlatego `ikona` PRZYJMUJE kolor, a wołający podaje
token. Szablon SVG niżej nie zawiera ani jednej wartości koloru — jest w
nim wyłącznie `{kolor}`, podstawiane z argumentu.

Same dane ścieżek (`_SCIEZKI`) są geometrią w układzie 24×24 i żadnego
koloru nie niosą.

## Dlaczego `devicePixelRatio`

Program działa na Windows, gdzie skalowanie 125% i 150% jest ustawieniem
domyślnym na sporej części laptopów. Renderowanie SVG do bitmapy o
rozmiarze logicznym daje na takim ekranie ikonę rozmytą — bitmapa jest
rozciągana. `_pixmapa` renderuje w rozdzielczości FIZYCZNEJ (rozmiar ×
`devicePixelRatio`) i dopiero potem deklaruje Qt logiczny rozmiar przez
`setDevicePixelRatio`, więc kreska zostaje ostra.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from eliczydlo.gui import styl

#: Geometria ikon w układzie 24×24, jako lista poleceń `d` ścieżki SVG.
#: Wyłącznie kształt — kolor dokłada `ikona` z tokenu podanego przez
#: wołającego. Nazwy są polskie i opisują ROLĘ, nie rysunek ("kontrola",
#: nie "lupa"): gdy kiedyś zmieni się rysunek kroku Kontrola, zmieni się
#: ścieżka, a nie wszystkie wywołania.
_SCIEZKI: dict[str, tuple[str, ...]] = {
    # --- nawigacja boczna ---
    "pulpit": ("M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z",),
    "dokumenty": ("M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z", "M14 3v5h5"),
    # Skrzynka pracy — kuweta z przegrodą, kształt z makiety `02`. Rola,
    # nie rysunek (patrz komentarz nad tym słownikiem): to jest ikona
    # KOLEJKI WYJĄTKÓW, a nie poczty, i gdyby kiedyś przestała być
    # kuwetą, zmieni się ścieżka, nie nazwa.
    "skrzynka": (
        "M4 13h4l1.5 3h5L16 13h4",
        "M6.2 5h11.6a2 2 0 0 1 1.9 1.4L21 13v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"
        "l1.3-6.6A2 2 0 0 1 6.2 5z",
    ),
    "bank": ("M12 3 21 8H3z", "M6 11v7M10 11v7M14 11v7M18 11v7", "M3 21h18"),
    "rozliczenie": (
        "M9 4H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-2",
        "M9 3h6v3H9z",
        "m9 13 2 2 4-4",
    ),
    "eliczydlo": ("M4 5a2 2 0 0 1 2-2h13v18H6a2 2 0 0 1-2-2z", "M8 3v18"),
    "podatki": (
        "M19 5 5 19",
        "M6.5 4.5a2 2 0 1 0 0 4 2 2 0 0 0 0-4z",
        "M17.5 15.5a2 2 0 1 0 0 4 2 2 0 0 0 0-4z",
    ),
    "kartoteki": (
        "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2",
        "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
        "M22 21v-2a4 4 0 0 0-3-3.9",
        "M16 3.1a4 4 0 0 1 0 7.8",
    ),
    "historia": ("M3 12a9 9 0 1 0 3-6.7", "M3 4v5h5", "M12 7v5l3 2"),
    "centrum": (
        "M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z",
        "M12 2v3M12 19v3M2 12h3M19 12h3",
        "m5 5 2.1 2.1M16.9 16.9 19 19M19 5l-2.1 2.1M7.1 16.9 5 19",
    ),
    # --- kroki procesu rozliczenia (te same siedem, co ekrany) ---
    "kontrola": ("M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z", "m21 21-4.3-4.3"),
    "wyliczenia": (
        "M6 2h12a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1z",
        "M8 6h8v3H8z",
        "M9 13h.5M12 13h.5M15 13h.5M9 17h.5M12 17h.5M15 17h.5",
    ),
    "wysylki": ("m22 2-7 20-4-9-9-4z", "M22 2 11 13"),
    "platnosci": (
        "M3 7a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2",
        "M3 7v11a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7a2 2 0 0 0-2-2H5",
        "M17 14h.5",
    ),
    "zamkniecie": (
        "M5 11h14a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1z",
        "M8 11V7a4 4 0 1 1 8 0v4",
    ),
    # --- statusy ---
    "sukces": ("M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "m8.4 12 2.6 2.6 4.6-5.2"),
    "ostrzezenie": (
        "M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
        "M12 9v4",
        "M12 17h.5",
    ),
    "blad": ("M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 8v5", "M12 16h.5"),
    "oczekuje": ("M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 7v5l3 2"),
    "zablokowane": ("M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "m5.6 5.6 12.8 12.8"),
    "info": ("M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 16v-5", "M12 8h.5"),
    # --- kafelki KPI i drobnica pasków ---
    "wzrost": ("m3 17 6-6 4 4 8-8", "M15 7h6v6"),
    "spadek": ("m3 7 6 6 4-4 8 8", "M15 17h6v-6"),
    "kalendarz": (
        "M5 5h14a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z",
        "M4 10h16",
        "M8 3v4M16 3v4",
    ),
    "synchronizacja": ("M21 12a9 9 0 1 1-2.6-6.4", "M21 3v6h-6"),
    "narzedzie": (
        "M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.8-3.8a6 6 0 0 1-7.9 7.9"
        "l-6.9 6.9a2.1 2.1 0 0 1-3-3l6.9-6.9a6 6 0 0 1 7.9-7.9l-3.8 3.8z",
    ),
    "strzalka": ("m9 5 7 7-7 7",),
}

#: Szablon SVG. Ani jednej wartości koloru — `{kolor}` przychodzi
#: argumentem, `{sciezki}` to sama geometria. `fill="none"` na całości:
#: wszystkie ścieżki wyżej są konturami, nie bryłami.
_SZABLON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="{kolor}" stroke-width="{grubosc}" stroke-linecap="round" '
    'stroke-linejoin="round">{sciezki}</svg>'
)


def _svg(nazwa: str, kolor: str, grubosc: float) -> bytes:
    try:
        sciezki = _SCIEZKI[nazwa]
    except KeyError:
        raise KeyError(
            f"Nieznana ikona {nazwa!r}. Dostępne: {', '.join(sorted(_SCIEZKI))}"
        ) from None
    rysunek = "".join(f'<path d="{d}"/>' for d in sciezki)
    return _SZABLON.format(kolor=kolor, grubosc=grubosc, sciezki=rysunek).encode("utf-8")


def piktogram(
    nazwa: str,
    kolor: str,
    rozmiar: int = styl.ROZMIAR_IKONY,
    *,
    grubosc: float = 1.8,
) -> QPixmap:
    """Bitmapa ikony `nazwa` w kolorze `kolor` (podaj TOKEN z `gui.styl`,
    nie literał) o logicznym boku `rozmiar`.

    Renderowana w rozdzielczości fizycznej ekranu — patrz docstring
    modułu, sekcja o `devicePixelRatio`."""
    ekran = QApplication.primaryScreen()
    skala = ekran.devicePixelRatio() if ekran is not None else 1.0
    bok = max(1, round(rozmiar * skala))

    mapa = QPixmap(bok, bok)
    mapa.fill(Qt.GlobalColor.transparent)

    malarz = QPainter(mapa)
    malarz.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    QSvgRenderer(QByteArray(_svg(nazwa, kolor, grubosc))).render(malarz)
    # `end` jawnie, a nie na śmieciarce: `QPixmap` z niezakończonym
    # `QPainter` bywa w Qt pusty przy pierwszym odczycie, bo bufor nie
    # został jeszcze zrzucony.
    malarz.end()

    mapa.setDevicePixelRatio(skala)
    return mapa


def ikona(
    nazwa: str,
    kolor: str,
    rozmiar: int = styl.ROZMIAR_IKONY,
    *,
    grubosc: float = 1.8,
) -> QIcon:
    """To samo co `piktogram`, opakowane w `QIcon` — dla `QTreeWidgetItem`,
    `QPushButton` i innych miejsc, które przyjmują ikonę, nie bitmapę."""
    return QIcon(piktogram(nazwa, kolor, rozmiar, grubosc=grubosc))


def nazwy() -> tuple[str, ...]:
    """Wszystkie znane nazwy ikon — dla testu, który pilnuje, żeby każda
    ścieżka dawała się faktycznie wyrenderować (sam słownik nie dowodzi,
    że dane `d` są poprawną składnią SVG; nieparsowalna ścieżka daje
    pustą, przezroczystą bitmapę bez żadnego błędu)."""
    return tuple(sorted(_SCIEZKI))
