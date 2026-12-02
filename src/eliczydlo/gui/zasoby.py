"""Jedyne miejsce w programie, w którym wolno wczytać BITMAPĘ z dysku.

Ten moduł jest do bitmap tym, czym `styl.py` jest do kolorów: nie po to,
żeby było elegancko, tylko po to, żeby reguła użycia dała się sprawdzić w
jednym pliku zamiast w dwudziestu ekranach.

## Co tu jest i skąd

Sześć plików w `gui/zasoby/`, skopiowanych bez zmiany bajtów z
Wszystkie mają kanał alfa.

## Reguła użycia — wąska i celowa

`wytyczne interfejsu` propozycji pozwala na bitmapę WYŁĄCZNIE w
czterech sytuacjach: pusty stan, awaria startu i odtworzenie, usługa
zewnętrzna chwilowo niedostępna, bezpiecznie zamknięty okres. Poza nimi
grafika w tym programie jest KODOWA (`ikony.py`, QPainter).

Powód jest funkcjonalny, nie estetyczny, i `TOKENS.json` zapisuje go
wprost jako regułę `bitmap_assets_are_optional_state_illustrations_only`:
bitmapa nie skaluje się z czcionką systemu, nie zmienia koloru razem z
paletą, nie da się jej przeczytać czytnikiem ekranu i nie da się jej
przetłumaczyć. Ilustracja stanu może sobie na to pozwolić, bo NIC nie
niesie — całą treść niosą stojące obok niej napis i przycisk. Ikona w
nawigacji, sygnalizacja stanu, kontrolka i tabela pozwolić sobie nie
mogą, i dlatego `piktogram` z `ikony.py` rysuje je kodem.

Stąd `ILUSTRACJE` niżej jest słownikiem ZAMKNIĘTYM, a `ilustracja`
odmawia nieznanej nazwy wyjątkiem: dopisanie siódmej bitmapy wymaga
dopisania jej tutaj, czyli świadomej decyzji w pliku, który tę regułę
cytuje — a nie `QPixmap("cokolwiek.png")` w ekranie.

## Dlaczego skalowanie ma własną funkcję

`wytyczne interfejsu`: „należy skalować z zachowaniem proporcji i
`SmoothTransformation`; nie wolno rozciągać ich do wypełnienia całej
karty". To są dwa osobne wymagania i oba łatwo złamać przez pomyłkę:
`QPixmap.scaled(w, h)` bez trybu aspektu rozciąga, a bez trybu
transformacji daje schodki na skosach (domyślny `FastTransformation`).

Bitmapy źródłowe mają ok. 1536 × 1024 px, a stoją w karcie o szerokości
`SZEROKOSC_ILUSTRACJI_STANU` (390 px) — czyli są skalowane ~4×. Przy
`FastTransformation` widać to natychmiast, bo wszystkie sześć ilustracji
ma miękkie cienie i skośne krawędzie.

## Pamięć

Wczytany `QPixmap` jest zapamiętywany (`_PAMIEC`), bo ten sam pusty stan
potrafi wrócić na ekran kilka razy w jednej sesji, a plik ma ponad
megabajt. Kluczem jest nazwa i docelowa szerokość: przeskalowana kopia
jest tym, czego ekran naprawdę używa, więc skalowanie też płaci się raz.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap

from eliczydlo.gui import styl

#: Katalog z bitmapami — ścieżka WZGLĘDNA od tego modułu, nie od katalogu
#: roboczego. Program uruchamiany skrótem z pulpitu (`pythonw.exe -m
#: eliczydlo.gui`) ma katalog roboczy ustawiony przez Windows i nie ma
#: powodu, żeby to był katalog pakietu.
KATALOG = Path(__file__).with_name("zasoby")

#: Nazwa logiczna -> plik. Nazwy są po polsku i opisują SYTUACJĘ, nie
#: obrazek: ekran prosi o „pusty-dokumenty", a nie o „skrzynkę z lupą" —
#: gdyby ilustracja kiedyś się zmieniła, ekran nie ma prawa tego
#: zauważyć.
ILUSTRACJE: dict[str, str] = {
    "pusty-dokumenty": "stan-pusty-dokumenty.png",
    "pusty-bank": "stan-pusty-bank.png",
    "usluga-niedostepna": "stan-usluga-niedostepna.png",
    "awaria-odzyskiwanie": "stan-awaria-odzyskiwanie.png",
    "rozliczenie-zakonczone": "stan-rozliczenie-zakonczone.png",
}

#: Znak aplikacji. NIE jest w `ILUSTRACJE`, bo nie jest ilustracją stanu i
#: nie wolno go stawiać w karcie pustego stanu — to ikona okna i nic poza
# tym. `wytyczne interfejsu` zaleca przy małych rozmiarach
#: przygotować z niego uproszczony wariant rysowany kodem; dopóki to nie
#: powstanie, plik leży tu jako źródło, a nie jako gotowa ikona.
ZNAK_APLIKACJI = "znak-aplikacji.png"

_PAMIEC: dict[tuple[str, int], QPixmap] = {}
_PAMIEC_ZNAKU: dict[tuple[int, str], QPixmap] = {}


def znak_aplikacji(
    rozmiar: int = styl.SREDNICA_ZNAKU, litera: str = "D"
) -> QPixmap:
    """Kafelek ze znakiem aplikacji do paska górnego — kobaltowy kwadrat
    o zaokrąglonych rogach z jasną literą, rysowany KODEM.

    ## Dlaczego nie przeskalowany `znak-aplikacji.png`

    Bo `wytyczne interfejsu` mówi to wprost („do małych rozmiarów
    lepiej przygotować uproszczony wariant SVG/QPainter na podstawie
    sylwetki"), a obejrzenie pliku potwierdza powód. Znak źródłowy to
    ilustracja 1254 × 1254 px: otwarta księga, nad nią dokument z
    wykresem słupkowym, obok kalkulator z szesnastoma klawiszami i zielony
    znacznik. Przy boku {SREDNICA_ZNAKU} px, czyli skali 1:37, klawisze
    kalkulatora mają po pół piksela. `SmoothTransformation` zamienia to w
    równomierną niebieską plamę — nie w znak.

    Bitmapa zostaje więc tym, czym jest: ŹRÓDŁEM (ikona okna, przyszły
    instalator), a pasek górny dostaje wariant, który przy 34 px ma
    kształt. Kobaltowy kafelek z literą jest dokładnie tym, co rysują
    makiety (`.brand-mark`), i jest odporny na skalowanie systemu.

    ## Dlaczego to nie łamie reguły „kolor tylko w `styl.py`"

    Bo kolory są tu WZIĘTE z `styl.py` (`AKCENT`, `TLO`), a nie zapisane.
    Ten moduł nie zna ani jednego literału hex — pilnuje tego ta sama
    zapadka `test_zero_hex_poza_styl_py`, co wszędzie indziej.
    """
    klucz = (rozmiar, litera)
    zapamietany = _PAMIEC_ZNAKU.get(klucz)
    if zapamietany is not None:
        return zapamietany

    # Rendering w rozdzielczości FIZYCZNEJ, potem deklaracja rozmiaru
    # logicznego — ta sama sztuczka i ten sam powód, co w
    # `ikony._pixmapa`: przy skalowaniu Windows 125%/150% kafelek
    # renderowany w rozmiarze logicznym wychodzi rozmyty.
    # Skala z EKRANU, nie z `QApplication.instance` — dokładnie tak, jak
    # robi to `ikony._pixmapa`. `instance` oddaje `QCoreApplication`,
    # który `devicePixelRatio` w ogóle nie ma (program bez GUI nie ma
    # ekranu), więc pytanie o skalę jego trzeba zadać ekranowi.
    from PySide6.QtWidgets import QApplication

    ekran = QApplication.primaryScreen()
    skala = ekran.devicePixelRatio() if ekran is not None else 1.0
    bok = max(1, int(round(rozmiar * skala)))

    plotno = QPixmap(bok, bok)
    plotno.fill(QColor(Qt.GlobalColor.transparent))

    malarz = QPainter(plotno)
    try:
        malarz.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        malarz.setPen(Qt.PenStyle.NoPen)
        malarz.setBrush(QColor(styl.AKCENT))
        promien = styl.PROMIEN_ZNAKU * skala
        malarz.drawRoundedRect(QRectF(0, 0, bok, bok), promien, promien)

        czcionka = QFont(malarz.font())
        czcionka.setBold(True)
        # Litera zajmuje ok. 55% boku kafelka — dobrane tak, żeby przy
        # zaokrągleniu {PROMIEN_ZNAKU} nie dotykała łuku rogu.
        czcionka.setPixelSize(max(1, int(bok * 0.55)))
        malarz.setFont(czcionka)
        malarz.setPen(QColor(styl.TLO))
        malarz.drawText(
            QRectF(0, 0, bok, bok), Qt.AlignmentFlag.AlignCenter, litera[:1].upper()
        )
    finally:
        # `end` w `finally`, nie na końcu bloku: `QPainter` trzymający
        # otwarte urządzenie po wyjątku wywraca kolejne malowanie na
        # „QPaintDevice: Cannot destroy paint device that is being
        # painted", czyli komunikat mówiący o zupełnie innym miejscu.
        malarz.end()

    plotno.setDevicePixelRatio(skala)
    _PAMIEC_ZNAKU[klucz] = plotno
    return plotno


def sciezka(nazwa_pliku: str) -> Path:
    """Pełna ścieżka do pliku w `gui/zasoby/`."""
    return KATALOG / nazwa_pliku


def ilustracja(
    nazwa: str,
    szerokosc: int = styl.SZEROKOSC_ILUSTRACJI_STANU,
    wysokosc: int = styl.WYSOKOSC_ILUSTRACJI_STANU,
) -> QPixmap:
    """Ilustracja stanu, przeskalowana PROPORCJONALNIE tak, żeby zmieścić
    się w prostokącie `szerokosc` × `wysokosc`.

    `KeepAspectRatio` (nie `IgnoreAspectRatio`, nie
    `KeepAspectRatioByExpanding`) plus `SmoothTransformation` — oba
    wymagane wprost przez `wytyczne interfejsu`, patrz docstring
    modułu. Wynik bywa węższy albo niższy od podanego prostokąta i to
    jest poprawne: „mieści się w" nie znaczy „wypełnia".

    Nieznana nazwa kończy się `KeyError` z listą znanych, a nie pustym
    `QPixmap`. Pusty `QPixmap` byłby niewidoczny, więc pomyłka w nazwie
    objawiłaby się jako karta bez ilustracji — czyli jako decyzja
    projektowa, a nie jako błąd.
    """
    if nazwa not in ILUSTRACJE:
        raise KeyError(
            f"Nieznana ilustracja stanu {nazwa!r}. Znane: "
            f"{', '.join(sorted(ILUSTRACJE))}. Bitmapa wolno użyć wyłącznie "
            "dla pustego stanu, awarii startu, niedostępnej usługi "
            "zewnętrznej i zamkniętego okresu — patrz docstring modułu."
        )

    klucz = (nazwa, szerokosc)
    zapamietana = _PAMIEC.get(klucz)
    if zapamietana is not None:
        return zapamietana

    plik = sciezka(ILUSTRACJE[nazwa])
    zrodlo = QPixmap(str(plik))
    if zrodlo.isNull():
        # Ten sam rodzaj awarii, co brak `styl.qss` w kole — i ten sam
        # powód, dla którego komunikat mówi, co dopisać: `pip wheel`
        # bierze do koła wyłącznie to, co wymienia `package-data`.
        raise FileNotFoundError(
            f"Nie udało się wczytać bitmapy {plik}. Jeśli program działa z "
            "koła (wheel) albo z instalatora, to znaczy, że zasób nie "
            "został spakowany — dopisz do pyproject.toml:\n"
            "    [tool.setuptools.package-data]\n"
            '    eliczydlo = ["gui/zasoby/*.png"]'
        )

    przeskalowana = zrodlo.scaled(
        szerokosc,
        wysokosc,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    _PAMIEC[klucz] = przeskalowana
    return przeskalowana
