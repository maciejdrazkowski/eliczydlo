"""Kreator faktury: rozpoznanie stanu polecenia po wysyłce, gdy KPiR odmówił wpisu.

Wpis `faktura_zaksiegowanie.odmowa_kpir` zostawia `uslugi.faktury._zapisz_odmowe_kpir` po udanej wysyłce
do KSeF. Bez tego wpisu w odpowiedzi „Sprawdź stan polecenia” okno pokazywało zwykły sukces, a przychodu
w KPiR nie było. Test woła prawdziwą metodę `_stan_polecenia_gotowy` na atrapie okna i łapie komunikat.

Liczby i daty nie występują: test sprawdza tylko treść zdania i to, że okno nie idzie drogą „wystawiona”.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from types import SimpleNamespace

from eliczydlo.gui import kreator_faktury as kreator_modul
from eliczydlo.gui.kreator_faktury import (
    _POL_STAN_POLECENIA,
    _ZDANIE_ODMOWA_KPIR,
    KreatorFakturyDialog,
)


class _Przycisk:
    def setEnabled(self, _wlaczony: bool) -> None:
        pass

    def setVisible(self, _widoczny: bool) -> None:
        pass


class _Etykieta:
    def __init__(self) -> None:
        self.tekst = ""

    def setText(self, tekst: str) -> None:
        self.tekst = tekst


class _Okno:
    """Atrapa okna: `_stan_polecenia_gotowy` i `_pokaz_niedokonczony_zapis` z prawdziwej klasy."""

    _stan_polecenia_gotowy = KreatorFakturyDialog._stan_polecenia_gotowy
    _pokaz_niedokonczony_zapis = KreatorFakturyDialog._pokaz_niedokonczony_zapis

    def __init__(self) -> None:
        self._nierozstrzygniete = SimpleNamespace(command_id="cmd-1")
        self._watek = object()
        self._przycisk_sprawdz_stan = _Przycisk()
        self._etykieta_status = _Etykieta()
        self._etykieta_siec = _Etykieta()
        self._kontekst_wyslano: list[str] = []
        self._kontekst = SimpleNamespace(wyslij=lambda *a, **k: self._kontekst_wyslano.append("wyslano"))
        self.faktura_wystawiona = SimpleNamespace(emit=lambda: None)
        self.zamkniete = False

    def accept(self) -> None:
        self.zamkniete = True


@pytest.fixture
def ostrzezenia(monkeypatch):
    komunikaty: list[tuple[str, str]] = []
    monkeypatch.setattr(
        kreator_modul.QMessageBox,
        "warning",
        lambda _okno, tytul, tekst, *a, **k: komunikaty.append((tytul, tekst)),
    )
    return komunikaty


def test_odmowa_kpir_po_wysylce_nie_pokazuje_zwyklego_sukcesu(ostrzezenia):
    okno = _Okno()
    wpisy = [
        {"operacja": "faktura_wyslana_ksef", "id": 7},
        {"operacja": "faktura_zaksiegowanie.odmowa_kpir", "id": 8},
    ]

    okno._stan_polecenia_gotowy(_POL_STAN_POLECENIA, {"stan": "wykonane", "wpisy": wpisy})

    assert okno._kontekst_wyslano == []
    assert len(ostrzezenia) == 1
    _tytul, tekst = ostrzezenia[0]
    assert tekst == _ZDANIE_ODMOWA_KPIR
    assert "wpisu w KPiR NIE MA" in tekst
    assert "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE" in tekst
    assert okno.zamkniete


def test_wpis_wystawienia_bez_odmowy_nadal_odczytuje_numer(ostrzezenia):
    okno = _Okno()
    wpisy = [{"operacja": "faktura_wyslana_ksef", "id": 7}]

    okno._stan_polecenia_gotowy(_POL_STAN_POLECENIA, {"stan": "wykonane", "wpisy": wpisy})

    assert okno._kontekst_wyslano == ["wyslano"]
    assert ostrzezenia == []
    assert not okno.zamkniete
