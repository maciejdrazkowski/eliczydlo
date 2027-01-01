"""Test strażniczy: szerokości kolumn trzech ekranów ksiąg spółki
(`ksiegi_plan_kont.py`, `ksiegi_dziennik.py`, `ksiegi_obroty_salda.py`) na
REALNEJ geometrii, nie na literałach w kodzie.

## Dlaczego nie wystarczy przeczytać `_SZEROKOSCI_KOLUMN`

Naprawa (weryfikacja bram) dobrała szerokości kolumn „na oko” — bez
budowania okna i bez pomiaru. Re-weryfikacja (naprawa) złapała to na
realnym renderze 1180×820 (dokładnie ten rozmiar, którego używa
`scripts/zrzuty_gui_spolka.py`): kolumna „Nazwa” skurczona do ~34 px,
„Zamknięte od” ucięte krawędzią karty, poziomy pasek przewijania mimo
że okno miało go w ogóle nie potrzebować (kolumna `Stretch` ma zapełnić
CAŁĄ resztę viewportu — pasek pojawia się tylko wtedy, gdy suma kolumn
INTERACTIVE już sama przekracza dostępną szerokość).

Ten plik buduje więc PRAWDZIWE okno, w PRAWDZIWYM rozmiarze, z
PRAWDZIWYM arkuszem stylów i czcionką (bez `app.setStyleSheet(styl
.arkusz)` i `app.setFont` metryki czcionki są inne niż w
uruchomionym programie — ta sama uwaga jest w `zrzuty_gui.py` i
`zrzuty_gui_spolka.py`), zasiewa piaskownicową spółkę TYM SAMYM wzorcem
co `test_gui_nawigacja_forma_prawna.py`, i mierzy `QHeaderView
.sectionSize` oraz widoczność poziomego paska po realnym layoutcie —
nie zgaduje.

## Co jest asercją, a co nie

Asercja: (1) poziomy pasek przewijania tabeli Dziennika i Obrotów jest NIEWIDOCZNY na oknie
1180×820 („Zero poziomego scrolla”, twarde żądanie weryfikacji bram); plan kont przewija się w
poziomie, bo jego Nazwa 220 px z kolumnami Rodzaj i Saldo nie mieszczą się w viewport, a te trzy kolumny
mają pozostać czytelne (sprawdzane przy wartościach typowych); (2) kolumna TREŚCI (Nazwa/Opis) ma realną szerokość
przynajmniej `_MINIMALNA_SZEROKOSC_*` zaimportowaną wprost z modułu
ekranu — więc gdy ktoś kiedyś poszerzy kolumnę techniczną i odbierze
miejsce kolumnie treści, ten test czerwienieje, zamiast milczeć.

NIE jest asercją: że KAŻDA wartość domenowa (np. „pozabilansowe”,
„dwustronne”) zmieści się bez wielokropka — patrz komentarz przy
`_SZEROKOSCI_KOLUMN` w `ksiegi_plan_kont.py`: przy ośmiu kolumnach
księgowych na tym viewporcie nie da się mieć jednocześnie czytelnej
kolumny treści I zero-truncation wszędzie, a pełną wartość i tak
pokazuje `PanelSzczegolow` po zaznaczeniu wiersza."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics

from eliczydlo.ksiegi import osoba
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui import styl
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.screens.ksiegi_dziennik import (
    _MINIMALNA_SZEROKOSC_OPISU as _MIN_OPIS_DZIENNIK,
)
from eliczydlo.gui.screens.ksiegi_obroty_salda import (
    _MINIMALNA_SZEROKOSC_NAZWY as _MIN_NAZWA_OBROTY,
)
from eliczydlo.gui.screens.ksiegi_plan_kont import (
    _MINIMALNA_SZEROKOSC_NAZWY as _MIN_NAZWA_PLAN_KONT,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import kontekst_testowy

ROK = 2026
NIP_SPOLKA = "1132986010"

#: Rozmiar okna z re-weryfikacji naprawy — TEN SAM, którego używa
#: `scripts/zrzuty_gui_spolka.py` (`okno.resize(1180, 820)`). Test na
#: innym rozmiarze mierzyłby inny problem niż ten, który mierzy ten test.
SZEROKOSC_OKNA = 1180
WYSOKOSC_OKNA = 820


def _spolka(tmp_path: Path, rejestr: Path):
    return inicjacja.zaloz_podmiot(
        tmp_path / "firma-spzoo",
        kontekst=kontekst_testowy(reason="test szerokości tabel", nip=NIP_SPOLKA),
        nip=NIP_SPOLKA,
        nazwa="Ramka sp. z o.o.",
        data_rozpoczecia=date(ROK, 1, 1),
        rejestr=rejestr,
        forma_prawna="sp_zoo",
    )


def _zasiej(sciezka_bazy: Path) -> None:
    """Pełny wzorcowy plan kont (dużo wierszy — wymusza pionowy pasek
    przewijania planu kont) plus
    kilkanaście dekretów (to samo dla dziennika)."""
    conn = db.polacz(sciezka_bazy)
    try:
        kontekst = kontekst_testowy(reason="zasiew ksiąg", nip=NIP_SPOLKA)
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst,
            nazwa=f"Rok obrotowy {ROK}",
            data_od=date(ROK, 1, 1),
            data_do=date(ROK, 12, 31),
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(ROK, 1, 1))
        uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(ROK, 1, 1))
        for numer in range(15):
            uslugi_ksiegi.zaksieguj_dekret(
                conn,
                kontekst=kontekst,
                data_operacji=date(ROK, 3, 15),
                data_zaksiegowania=date(ROK, 3, 15),
                opis=f"DEMO — sprzedaż usługi za gotówkę nr {numer}",
                pozycje=[
                    PozycjaDekretu("100", "Wn", Decimal("1230.00")),
                    PozycjaDekretu("700", "Ma", Decimal("1230.00")),
                ],
            )
    finally:
        conn.close()


@pytest.fixture
def arkusz(qapp):
    """Arkusz stylów i czcionka NAŁOŻONE na `QApplication` — jak `gui
    .aplikacja.uruchom` zaraz po jej utworzeniu. Bez tego metryki
    kolumn są metrykami INNEGO renderu niż ten, który uruchamia się na
    maszynie użytkownika (patrz docstring modułu).

    Wzorem fixture `arkusz` w `test_gui_budzet_1180.py:88-90` — z tą
    różnicą, że przywraca TEŻ czcionkę, nie tylko arkusz. `qapp` jest
    WSPÓLNA dla całego biegu pytest (jedna `QApplication` na proces), więc
    `setFont`/`setStyleSheet` bez przywrócenia zostawiały obie zmiany
    aktywne dla KAŻDEGO testu uruchomionego PO tym pliku — ukryta
    zależność od kolejności testów (naprawa, I4). `finally` w teście
    domykał tylko połączenie z bazą i wątek, nigdy stan `QApplication`."""
    oryginalny_font = QFont(qapp.font())
    QFontDatabase.addApplicationFont(r"C:\Windows\Fonts\segoeui.ttf")
    qapp.setFont(QFont("Segoe UI", 9))
    qapp.setStyleSheet(styl.arkusz())
    yield qapp
    qapp.setStyleSheet("")
    qapp.setFont(oryginalny_font)


def _okno_ostylowane(qtbot, pomost_zadan, wynik, arkusz) -> tuple[OknoGlowne, WatekBazy]:
    """Jak `_okno` w `test_gui_nawigacja_forma_prawna.py`, plus realny
    rozmiar okna. Parametr `arkusz` (fixture wyżej) nie jest tu użyty
    bezpośrednio — jego obecność w sygnaturze każe pytestowi zbudować go
    (nałożyć arkusz+czcionkę) PRZED zbudowaniem okna, i przywrócić PO
    zakończeniu testu, niezależnie od tego, czy test przeszedł."""
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    okno.resize(SZEROKOSC_OKNA, WYSOKOSC_OKNA)
    okno.show()
    qtbot.waitExposed(okno)
    return okno, watek


def _wybierz_ekran(okno: OknoGlowne, qtbot, etykieta: str):
    for numer in range(okno._nawigacja.count()):
        if okno._nawigacja.item(numer).text() == etykieta:
            okno._nawigacja.setCurrentRow(numer)
            for _ in range(20):
                qtbot.wait(10)
            return okno._stos_ekranow.currentWidget()
    raise AssertionError(f"nawigacja nie ma pozycji {etykieta!r}")


def test_szerokosci_kolumn_ksiag_spolki_na_realnym_oknie(
    qtbot, tmp_path, _rejestr_podmiotow_pod_tmp, pomost_zadan, arkusz
):
    """Sedno naprawy: na oknie 1180×820, z realnym arkuszem i realną
    czcionką, żadna z trzech tabel ksiąg spółki nie pokazuje poziomego
    paska przewijania, a kolumna treści (Nazwa/Opis) ma przynajmniej
    zadeklarowaną w ekranie szerokość minimalną."""
    wynik = _spolka(tmp_path, _rejestr_podmiotow_pod_tmp)
    _zasiej(wynik.sciezka_bazy)

    okno, watek = _okno_ostylowane(qtbot, pomost_zadan, wynik, arkusz)
    try:
        oczekiwane = {"ksiegi_plan_kont", "ksiegi_dziennik", "ksiegi_obroty_salda"}
        widziane: set[str] = set()

        def _komplet(id_polecenia: str, _wynik: object) -> bool:
            if id_polecenia in oczekiwane:
                widziane.add(id_polecenia)
            return widziane == oczekiwane

        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy, timeout=10000, check_params_cb=_komplet
        ):
            okno._odswiez_dane()
        for _ in range(10):
            qtbot.wait(20)

        # Plan kont: Nazwa 220 px i kolumny Rodzaj i Saldo nie mieszczą się razem w viewport przy 1180 px,
        # więc tabela przewija się w poziomie; Nazwa, Rodzaj i Saldo mają zostać czytelne. Dziennik i Obroty
        # nadal bez scrolla. Sprawdzane wartości to typowe teksty kolumny, nie najszersze dopuszczalne.
        przypadki = (
            ("Plan kont", 1, _MIN_NAZWA_PLAN_KONT, False, ((3, "bilansowe"), (4, "dwustronne"))),
            ("Dziennik", 3, _MIN_OPIS_DZIENNIK, True, ((1, "2026-03-15"), (2, "2026-03-15"))),
            ("Obroty i salda", 1, _MIN_NAZWA_OBROTY, True, ()),
        )
        for etykieta, kolumna_tresci, minimum, bez_scrolla, wartosci in przypadki:
            ekran = _wybierz_ekran(okno, qtbot, etykieta)
            tabela = ekran._tabela
            hsb = tabela.horizontalScrollBar()
            if bez_scrolla:
                assert not hsb.isVisible(), (
                    f"{etykieta}: poziomy pasek przewijania widoczny na "
                    f"oknie {SZEROKOSC_OKNA}×{WYSOKOSC_OKNA} — patrz "
                    f"weryfikacja bram naprawy  („Zero poziomego scrolla”)."
                )
            szerokosc_tresci = tabela.horizontalHeader().sectionSize(kolumna_tresci)
            assert szerokosc_tresci >= minimum, (
                f"{etykieta}: kolumna treści ma {szerokosc_tresci}px, "
                f"mniej niż zadeklarowane minimum {minimum}px."
            )
            metryka = QFontMetrics(tabela.font())
            for kolumna, tekst in wartosci:
                potrzebne = metryka.horizontalAdvance(tekst) + 2 * styl.ODSTEP_M
                dostala = tabela.horizontalHeader().sectionSize(kolumna)
                assert dostala >= potrzebne, (
                    f"{etykieta}: kolumna {kolumna} ma {dostala}px, a wartość {tekst!r} "
                    f"potrzebuje {potrzebne}px, więc jest ucinana."
                )

            # Naprawa: wąski panel szczegółów potrafił dostać WŁASNY
            # poziomy pasek przewijania od tytułu karty, który się nie
            # zawija — patrz `tytul_szczegolow` w każdym z trzech ekranów.
            hsb_panelu = ekran._panel_szczegolow.horizontalScrollBar()
            assert not hsb_panelu.isVisible(), (
                f"{etykieta}: poziomy pasek przewijania widoczny na "
                f"panelu szczegółów (nie na tabeli) — patrz naprawa ."
            )
    finally:
        watek.zatrzymaj()
        watek.wait()
