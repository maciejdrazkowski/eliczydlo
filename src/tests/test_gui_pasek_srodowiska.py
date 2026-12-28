"""Nagłówek programu ma stałą, niską wysokość niezależnie od zawartości ekranu
poniżej i pokazuje środowisko KSeF. Test mechaniczny: porównuje wysokość nagłówka
na ekranie z krótką treścią (Faktury sprzedaży — `EkranNiegotowy`) i na ekranie
z długą tabelą (Księga), obie muszą być identyczne i niskie.

Środowisko KSeF jest w pigułce nagłówka; reguła „nieznane środowisko wygląda jak
produkcja” trzyma się tam, bo pomyłka w nazwie nie może wyglądać jak test."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

from PySide6.QtWidgets import QLabel

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.szkielet import NaglowekProgramu
from eliczydlo.gui.watek_bazy import WatekBazy

#: Wysokość nagłówka programu musi zostać niska i stała — 60 px to zapas nad
#: jednowierszowym tekstem z paddingiem.
_MAKSYMALNA_WYSOKOSC_NAGLOWKA_PX = 60


def _cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {
            "nazwa": "Testowa Firma",
            "nip": "1111111111",
            "forma_prawna": "jdg",
        },
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek_gotowy(qtbot, tmp_path):
    cfg = _cfg(tmp_path)
    watek = WatekBazy(cfg, tmp_path / "test.db")
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def test_naglowek_ma_ta_sama_wysokosc_na_krotkim_i_dlugim_ekranie(qtbot, watek_gotowy):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    okno.resize(1100, 700)
    okno.show()

    # Indeks 1 = Księga (długa tabela), indeks 2 = Faktury sprzedaży
    # (EkranNiegotowy — krótka treść: nagłówek + jeden opis).
    okno._nawigacja.setCurrentRow(1)
    qtbot.wait(50)
    wysokosc_dlugi_ekran = okno._naglowek.height()

    okno._nawigacja.setCurrentRow(2)
    qtbot.wait(50)
    wysokosc_krotki_ekran = okno._naglowek.height()

    assert wysokosc_krotki_ekran == wysokosc_dlugi_ekran, (
        f"nagłówek programu zmienia wysokość zależnie od zawartości ekranu "
        f"({wysokosc_krotki_ekran}px na krótkim vs {wysokosc_dlugi_ekran}px "
        "na długim) — ma być stała, niezależna od treści poniżej"
    )
    assert wysokosc_krotki_ekran <= _MAKSYMALNA_WYSOKOSC_NAGLOWKA_PX, (
        f"nagłówek programu ma {wysokosc_krotki_ekran}px — to nie jest cienki pasek"
    )


def _teksty(widget) -> list[str]:
    return [etykieta.text() for etykieta in widget.findChildren(QLabel)]


def test_nieznane_srodowisko_wyglada_jak_produkcja(qtbot):
    """Kierunek domyślności jest gwarancją, nie szczegółem: pomyłka
    „produkcja wygląda na test” kończy się nieodwracalną wysyłką."""
    naglowek = NaglowekProgramu("Firma", (("1122003017", "NIP 1122003017 — Firma"),), "test")
    qtbot.addWidget(naglowek)

    naglowek.ustaw_srodowisko("cos-czego-nie-znamy")

    teksty = _teksty(naglowek.pigulka_srodowiska)
    assert any("prawdziwe faktury" in t for t in teksty), teksty
    assert not any("próbny" in t for t in teksty), teksty


def test_test_srodowisko_mowi_probny(qtbot):
    naglowek = NaglowekProgramu("Firma", (("1122003017", "NIP 1122003017 — Firma"),), "prod")
    qtbot.addWidget(naglowek)

    naglowek.ustaw_srodowisko("test")

    assert any("próbny" in t for t in _teksty(naglowek.pigulka_srodowiska))


def test_stan_pigulki_produkcja_zablokowane_test_zakonczono(qtbot):
    """Wariant pigułki niesie znaczenie: produkcja jest zablokowana (czerwona), próbny KSeF zakończony."""
    from eliczydlo.gui.powloka import STAN_ZABLOKOWANE, STAN_ZAKONCZONO

    prod = NaglowekProgramu("Firma", (("1122003017", "NIP 1122003017 — Firma"),), "prod")
    qtbot.addWidget(prod)
    assert prod.pigulka_srodowiska.stan() == STAN_ZABLOKOWANE

    prod.ustaw_srodowisko("test")
    assert prod.pigulka_srodowiska.stan() == STAN_ZAKONCZONO

    prod.ustaw_srodowisko("cos-czego-nie-znamy")
    assert prod.pigulka_srodowiska.stan() == STAN_ZABLOKOWANE


def test_podpowiedz_pigulki_produkcji_mowi_o_nieodwracalnosci(qtbot):
    """Zdanie o nieodwracalnych wysyłkach ma odbiorcę: podpowiedź pigułki produkcji, a nie martwy wpis."""
    from eliczydlo.gui.pasek_srodowiska import OPIS_SRODOWISKA, SRODOWISKO_PROD

    naglowek = NaglowekProgramu("Firma", (("1122003017", "NIP 1122003017 — Firma"),), "prod")
    qtbot.addWidget(naglowek)
    naglowek.ustaw_srodowisko("prod")

    assert naglowek.pigulka_srodowiska.toolTip() == OPIS_SRODOWISKA[SRODOWISKO_PROD]
    assert naglowek.pigulka_srodowiska.toolTip() != ""
