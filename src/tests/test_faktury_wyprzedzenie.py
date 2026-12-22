"""Data sprzedaży względem daty wystawienia (art. 106i ust. 7 ustawy o VAT).

Faktury nie wystawia się wcześniej niż 60. dnia przed dostawą albo przed otrzymaniem zapłaty.
Odmowa idzie przy wystawianiu (`DaneFaktury.sprawdz_wyprzedzenie_wystawienia`, przed nadaniem numeru), więc literówka w roku daty sprzedaży
nie trafia do KSeF."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury

_SPRZEDAWCA = Podmiot(nip="1122003017", nazwa="Jan Kowalski", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa")
_NABYWCA = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")


def _dane(data_wystawienia: date, data_sprzedazy: date) -> DaneFaktury:
    return DaneFaktury(
        numer="FV/2026/3",
        data_wystawienia=data_wystawienia,
        data_sprzedazy=data_sprzedazy,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("100.00"),
                stawka_vat="23",
            ),
        ),
    )


def test_sprzedaz_60_dni_po_wystawieniu_przechodzi():
    # 2026-08-05 + 60 dni = 2026-10-04: 26 dni do końca sierpnia, 30 dni września, 4 października.
    assert _dane(date(2026, 8, 5), date(2026, 10, 4)).data_sprzedazy == date(2026, 10, 4)


def test_sprzedaz_61_dni_po_wystawieniu_to_odmowa():
    dane = _dane(date(2026, 8, 5), date(2026, 10, 5))
    with pytest.raises(ValueError, match="60. dnia"):
        dane.sprawdz_wyprzedzenie_wystawienia()


def test_literowka_w_roku_daty_sprzedazy_to_odmowa():
    # Wystawiono 2026-08-05, wpisano sprzedaż 2027-08-01 zamiast 2026-08-01: różnica 361 dni.
    dane = _dane(date(2026, 8, 5), date(2027, 8, 1))
    with pytest.raises(ValueError, match="361 dni"):
        dane.sprawdz_wyprzedzenie_wystawienia()
