"""Kreator faktury: komunikat o terminie zapisu przychodu w KPiR po wystawieniu (K2.19).

Ostrzeżenie liczy usługa (`uslugi.faktury._ostrzezenie_zapisu_przychodu`, test w
`test_faktury_ostrzezenie_zapisu_przychodu.py`). Ten test sprawdza, że okno pokazuje je po
udanym wystawieniu jako osobne ostrzeżenie, a nie gubi go, i że bez wpisu w KPiR nic nie pokazuje.
Wystawienie idzie przez wątek roboczy, więc test woła `_pokaz_sukces` na obiekcie-atrapie
z prawdziwą metodą okna i przechwyconymi oknami komunikatów.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from types import SimpleNamespace

from eliczydlo.gui import kreator_faktury as kreator_modul
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog

_TYTUL_TERMINU = "Faktura wystawiona: termin zapisu w KPiR"
_OSTRZEZENIE = "Przychód za 2026-11 zapisano po terminie: do 21.12.2026."


_TYTUL_UPO = "Faktura wystawiona: plik UPO nie zapisany"
_OSTRZEZENIE_UPO = "Zapis pliku UPO nie powiódł się: brak miejsca na dysku."


class _Wynik:
    """Atrapa `WynikWystawieniaIZaksiegowania`: podmiana klasy w module, żeby `isinstance` okna działał."""

    def __init__(self, ostrzezenie_zapisu: str | None, ostrzezenie_pliku_upo: str | None = None) -> None:
        self.wystawienie = SimpleNamespace(
            numer="FV/1/2026",
            status="przyjeta",
            nr_ksef="KSEF-1",
            ostrzezenie_pliku_upo=ostrzezenie_pliku_upo,
            ostrzezenia_bialej_listy=(),
            ostrzezenia_vat_ue=(),
            ostrzezenia_bezpieczenstwa=(),
            ostrzezenia_limitu_vat=(),
            ostrzezenia_terminu=(),
        )
        self.ostrzezenie_zapisu = ostrzezenie_zapisu
        self.odmowa_kpir = None


class _Okno:
    """Atrapa okna: metoda `_pokaz_sukces` z prawdziwej klasy, reszta jako proste atrybuty."""

    _tresc_wystawienia = staticmethod(KreatorFakturyDialog._tresc_wystawienia)

    def __init__(self) -> None:
        self.faktura_wystawiona = SimpleNamespace(emit=lambda: None)
        self.zamkniete = False

    def accept(self) -> None:
        self.zamkniete = True


@pytest.fixture
def komunikaty(monkeypatch):
    ostrzezenia: list[tuple[str, str]] = []
    monkeypatch.setattr(kreator_modul, "WynikWystawieniaIZaksiegowania", _Wynik)
    monkeypatch.setattr(kreator_modul.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(
        kreator_modul.QMessageBox,
        "warning",
        lambda _okno, tytul, tekst, *a, **k: ostrzezenia.append((tytul, tekst)),
    )
    return ostrzezenia


def test_po_wystawieniu_z_terminem_zapisu_pokazuje_ostrzezenie(komunikaty):
    okno = _Okno()

    KreatorFakturyDialog._pokaz_sukces(okno, _Wynik(_OSTRZEZENIE))

    assert (_TYTUL_TERMINU, _OSTRZEZENIE) in komunikaty
    assert okno.zamkniete


def test_bez_wpisu_kpir_albo_terminu_nie_ma_ostrzezenia_o_zapisie(komunikaty):
    okno = _Okno()

    KreatorFakturyDialog._pokaz_sukces(okno, _Wynik(None))

    assert all(tytul != _TYTUL_TERMINU for tytul, _ in komunikaty)
    assert okno.zamkniete


def test_niezapisany_plik_upo_pokazuje_ostrzezenie_na_torze_kpir(komunikaty):
    okno = _Okno()

    KreatorFakturyDialog._pokaz_sukces(okno, _Wynik(None, ostrzezenie_pliku_upo=_OSTRZEZENIE_UPO))

    assert (_TYTUL_UPO, _OSTRZEZENIE_UPO) in komunikaty
    assert okno.zamkniete


class _WynikSpolki:
    """Atrapa `WynikWystawieniaIZadekretowania` (tor ksiąg handlowych): nie jest `WynikWystawieniaIZaksiegowania`."""

    def __init__(self, ostrzezenie_pliku_upo: str | None) -> None:
        self.wystawienie = SimpleNamespace(
            numer="FV/2/2026",
            status="przyjeta",
            nr_ksef="KSEF-2",
            ostrzezenie_pliku_upo=ostrzezenie_pliku_upo,
            ostrzezenia_bialej_listy=(),
            ostrzezenia_vat_ue=(),
            ostrzezenia_bezpieczenstwa=(),
            ostrzezenia_limitu_vat=(),
            ostrzezenia_terminu=(),
        )
        self.odmowa_kpir = None
        self.nie_dokonczono = None


def test_niezapisany_plik_upo_pokazuje_ostrzezenie_na_torze_ksiag(komunikaty):
    okno = _Okno()

    KreatorFakturyDialog._pokaz_sukces(okno, _WynikSpolki(_OSTRZEZENIE_UPO))

    assert (_TYTUL_UPO, _OSTRZEZENIE_UPO) in komunikaty
    assert okno.zamkniete
