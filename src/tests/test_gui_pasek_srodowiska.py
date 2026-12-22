"""Pasek środowiska ma stałą, niską wysokość niezależnie od zawartości
ekranu poniżej (na ekranie o krótkiej treści —
np. `screens/niegotowy.py` — pasek rozciągał się do ~270px, bo
`QVBoxLayout` w `okno_glowne.py` oddawał mu wolne miejsce, którego krótki
ekran nie chciał zająć). Test mechaniczny — porównuje wysokość paska na
ekranie z krótką treścią (Faktury sprzedaży — `EkranNiegotowy`) i na
ekranie z długą tabelą (Księga), obie muszą być identyczne i niskie."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy

#: Wysokość paska musi zostać wyraźnie poniżej dawnej regresji (~270px)
#: — 60px to hojny zapas nad jednowierszowym tekstem z paddingiem.
_MAKSYMALNA_WYSOKOSC_PASKA_PX = 60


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


def test_pasek_srodowiska_ma_ta_sama_wysokosc_na_krotkim_i_dlugim_ekranie(
    qtbot, watek_gotowy
):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    okno.resize(1100, 700)
    okno.show()

    # Indeks 1 = Księga (długa tabela), indeks 2 = Faktury sprzedaży
    # (EkranNiegotowy — krótka treść: nagłówek + jeden opis).
    okno._nawigacja.setCurrentRow(1)
    qtbot.wait(50)
    wysokosc_dlugi_ekran = okno._pasek_srodowiska.height()

    okno._nawigacja.setCurrentRow(2)
    qtbot.wait(50)
    wysokosc_krotki_ekran = okno._pasek_srodowiska.height()

    assert wysokosc_krotki_ekran == wysokosc_dlugi_ekran, (
        f"pasek środowiska zmienia wysokość zależnie od zawartości ekranu "
        f"({wysokosc_krotki_ekran}px na krótkim vs {wysokosc_dlugi_ekran}px "
        "na długim) — ma być stała, niezależna od treści poniżej"
    )
    assert wysokosc_krotki_ekran <= _MAKSYMALNA_WYSOKOSC_PASKA_PX, (
        f"pasek środowiska ma {wysokosc_krotki_ekran}px — to nie jest "
        "cienki pasek stanu"
    )


def test_kazde_srodowisko_ma_swoj_kolor_w_arkuszu():
    """Pasek środowiska nie maluje się już sam (`setStyleSheet` z
    literałem `white`), tylko ustawia właściwość `srodowisko`, a kolor
    dokłada `styl.qss`. Ta zamiana przenosi gwarancję „widać, gdzie
    jesteś" do drugiego pliku — więc musi istnieć zapadka, że w tym
    drugim pliku ta gwarancja faktycznie stoi.

    MUTACJA: usuń z `styl.qss` regułę `[srodowisko="prod"]` — test spada,
    bo pasek produkcyjny przestałby być czerwony, a to jest dokładnie ta
    usterka, przed którą ten pasek istnieje."""
    import re

    from eliczydlo.gui import pasek_srodowiska, styl

    # Arkusz składany tak, jak go wczytuje program: tokeny podstawione,
    # więc porównanie jest z konkretnym kolorem, a nie z nazwą tokenu.
    arkusz = styl.arkusz()

    assert 'QLabel[rola="pasek-srodowiska"]' in arkusz
    for srodowisko, kolor in (
        (pasek_srodowiska.SRODOWISKO_TEST, styl.SUKCES),
        (pasek_srodowiska.SRODOWISKO_PROD, styl.BLAD),
    ):
        # Sprawdzana jest cała reguła tego selektora, nie sama jego obecność:
        # zielony na prod albo zamienione kolory muszą paść.
        wzorzec = (
            r'QLabel\[rola="pasek-srodowiska"\]\[srodowisko="'
            + re.escape(srodowisko)
            + r'"\]\s*\{([^}]*)\}'
        )
        regula = re.search(wzorzec, arkusz)
        assert regula is not None, f"styl.qss nie ma reguły dla środowiska {srodowisko!r}"
        assert re.search(r"background-color:\s*" + re.escape(kolor) + r";", regula.group(1)), (
            f"środowisko {srodowisko!r} nie ma tła {kolor} (reguła: {regula.group(1).strip()})"
        )


def test_nieznane_srodowisko_maluje_sie_jak_produkcja(qtbot):
    """Kierunek domyślności jest gwarancją, nie szczegółem: pomyłka
    „produkcja wygląda na test" kończy się nieodwracalną wysyłką."""
    from eliczydlo.gui.pasek_srodowiska import SRODOWISKO_PROD, PasekSrodowiska

    pasek = PasekSrodowiska("cos-czego-nie-znamy")
    qtbot.addWidget(pasek)

    assert pasek.property("srodowisko") == SRODOWISKO_PROD
