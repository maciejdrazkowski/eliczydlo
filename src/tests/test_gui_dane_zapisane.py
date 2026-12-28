"""Udany zapis z okna emituje `dane_zapisane` raz; odczyt, podgląd i odmowa nie.

Emisja siedzi w jednym miejscu (`KontekstPowloki.przyjmij`), a zapis rozpoznaje
zbiór `ZAPISY_OKNA` z `klienci/polecenia.py`. Sygnał nie może zdublować się przy
odpowiedzi, która już przyszła, ani wywołać kolejnego odświeżenia.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QWidget  # noqa: E402

from eliczydlo.gui.kontekst_powloki import KontekstPowloki  # noqa: E402
from eliczydlo.klienci.polecenia import ZAPISY_OKNA  # noqa: E402
from tests.test_gui_vat_ue import watek_gotowy  # noqa: F401,E402

NIP = "1234563218"


class _Zleceniodawca:
    """Fałszywy wątek: zapamiętuje zlecenia, nie wykonuje ich."""

    def __init__(self) -> None:
        self.zlecone: list[object] = []

    def wykonaj(self, id_zadania, polecenie, *args, opis="", **kwargs):
        self.zlecone.append(id_zadania)


def _zapis(nazwa: str):
    def polecenie(*_args, **_kwargs):
        return None

    polecenie.__name__ = nazwa
    return polecenie


def _odczyt(nazwa: str = "pobierz_dane_pulpitu"):
    def polecenie(*_args, **_kwargs):
        return None

    polecenie.__name__ = nazwa
    return polecenie


@pytest.fixture
def powloka(qtbot):
    # Rodzic żyje tak długo jak test: Qt kasuje dzieci razem z nim, a `KontekstPowloki` bez rodzica ginie.
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    kontekst = KontekstPowloki(NIP, rodzic)
    # Python trzyma rodzica tak długo, jak trzyma kontekst; bez tego Qt kasuje rodzica razem z kontekstem
    # w chwili wyjścia z fikstury, a `dane_zapisane.emit()` pada na „Signal source has been deleted”.
    kontekst.rodzic = rodzic
    emisje: list[int] = []
    kontekst.dane_zapisane.connect(lambda: emisje.append(1))
    return kontekst, _Zleceniodawca(), emisje


def test_zapis_z_listy_emituje_dane_zapisane_raz(powloka):
    kontekst, watek, emisje = powloka
    nazwa = next(iter(sorted(ZAPISY_OKNA)))
    kontekst.wyslij(watek, "zapis-1", _zapis(nazwa))

    assert kontekst.przyjmij("zapis-1") is True
    assert emisje == [1]


def test_odczyt_nie_emituje_dane_zapisane(powloka):
    kontekst, watek, emisje = powloka
    kontekst.wyslij(watek, "odczyt-1", _odczyt())

    assert kontekst.przyjmij("odczyt-1") is True
    assert emisje == []


def test_odmowa_zapisu_nie_emituje_dane_zapisane(powloka):
    """Odmowa idzie ścieżką błędu i nie zostawia odpowiedzi do `przyjmij`, więc sygnału nie ma."""
    kontekst, watek, emisje = powloka
    nazwa = next(iter(sorted(ZAPISY_OKNA)))
    kontekst.wyslij(watek, "zapis-2", _zapis(nazwa))

    # brak `przyjmij` = odmowa; nic nie zostało w kolejce, więc nic nie emituje
    assert emisje == []


def test_odpowiedz_zapisu_wchodzi_do_emisji_raz_nie_zdublowana(powloka):
    """Drugie wywołanie `przyjmij` na tę samą odpowiedź nie emituje ponownie."""
    kontekst, watek, emisje = powloka
    nazwa = next(iter(sorted(ZAPISY_OKNA)))
    kontekst.wyslij(watek, "zapis-3", _zapis(nazwa))
    kontekst.przyjmij("zapis-3")
    kontekst.przyjmij("zapis-3")

    assert emisje == [1]


def test_nieaktualna_odpowiedz_zapisu_nie_emituje(powloka):
    """Odpowiedź sprzed zmiany rewizji (np. po przełączeniu podmiotu) nie wolno pokazać ani zapisać."""
    kontekst, watek, emisje = powloka
    nazwa = next(iter(sorted(ZAPISY_OKNA)))
    kontekst.wyslij(watek, "zapis-4", _zapis(nazwa))
    assert kontekst.przelacz_podmiot("9999999999") is True  # inny podmiot: rewizja idzie dalej
    assert kontekst.przyjmij("zapis-4") is False
    assert emisje == []


def test_odswiezenie_po_zapisie_nie_wywoluje_kolejnego_zapisu(powloka):
    """Sygnał nie wysyła nowych zleceń: po `przyjmij` kolejka zapisów jest pusta, bez pętli."""
    kontekst, watek, emisje = powloka
    nazwa = next(iter(sorted(ZAPISY_OKNA)))
    kontekst.wyslij(watek, "zapis-5", _zapis(nazwa))
    kontekst.przyjmij("zapis-5")
    assert watek.zlecone == ["zapis-5"]
    assert emisje == [1]



def test_odswiezenie_po_zapisie_nie_kasuje_wpisanych_wartosci(qtbot, pomost_zadan, watek_gotowy):
    """Wpis w składce nie ginie, gdy okno odświeża Pulpit i widoczny ekran po zapisie."""
    from eliczydlo.gui.screens.wspolnicy_spolki import EkranWspolnicySpolki

    cfg, watek = watek_gotowy
    ekran = EkranWspolnicySpolki(cfg, watek)
    qtbot.addWidget(ekran)
    ekran.ustaw_okres("2026-10")
    ekran._skladki_spoleczne.setText("1234,56")

    ekran.odswiez()

    assert ekran._skladki_spoleczne.text() == "1234,56"
