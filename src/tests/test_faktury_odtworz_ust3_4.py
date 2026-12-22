"""Odtworzenie faktury z XML nie zamienia usługi z art. 19a ust. 3 i 4 w usługę z ust. 5 pkt 4 (I-4).

Faktura ust. 3 i 4 niesie `OkresFa` tak samo jak ust. 5 pkt 4, więc sama obecność okresu nie rozstrzyga podstawy.
Test buduje XML przez `buduj_fa3` (ten sam format co produkcja). Bez flagi odtworzenie przez `dane_z_fa3` odmawia,
bo program nie zgaduje podstawy z samego `OkresFa`; z flagą z kolumny bazy wraca ta sama podstawa.

Ręcznie: najem za I-III 2027, 1000,00 zł netto, 23% VAT, koniec okresu 31.03.2027.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.faktury.odtworz import dane_z_fa3

_SPRZEDAWCA = Podmiot(nip="1122003017", nazwa="Jan Kowalski", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa")
_NABYWCA = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")


def _dane_ust3_4() -> DaneFaktury:
    return DaneFaktury(
        numer="FV/2027/3",
        jst=False,
        gv=False,
        data_wystawienia=date(2027, 3, 20),
        data_sprzedazy=date(2027, 3, 31),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Najem I-III 2027",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="23",
            ),
        ),
        usluga_art19a_ust3_4=True,
        okres_od=date(2027, 1, 1),
        okres_do=date(2027, 3, 31),
    )


def test_odtworzenie_okresu_bez_flagi_odmawia_zamiast_zgadywac_podstawe():
    xml = buduj_fa3(_dane_ust3_4(), data_wytworzenia=None)
    with pytest.raises(ValueError, match="dotyczy wyłącznie usługi z art. 19a ust. 3 i 4 albo ust. 5 pkt 4"):
        dane_z_fa3(xml, zalacznik_15_wierszy=[False], usluga_budowlana=False)


def test_odtworzenie_z_flaga_ust3_4_z_kolumny_zachowuje_flage():
    # Flaga z kolumny `faktura_sprzedazy.usluga_art19a_ust3_4` wraca jako ust. 3 i 4, nie jako ust. 5 pkt 4.
    xml = buduj_fa3(_dane_ust3_4(), data_wytworzenia=None)
    odtworzone = dane_z_fa3(
        xml, zalacznik_15_wierszy=[False], usluga_budowlana=False, usluga_art19a_ust3_4=True,
    )
    assert odtworzone.usluga_art19a_ust3_4 is True
    assert odtworzone.usluga_art19a_5pkt4 is False
    assert odtworzone.okres_od == date(2027, 1, 1)
    assert odtworzone.okres_do == date(2027, 3, 31)
