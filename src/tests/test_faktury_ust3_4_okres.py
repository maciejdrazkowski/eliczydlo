"""Usługa i dostawa z art. 19a ust. 3 i 4 rozliczane okresami (art. 106i ust. 8 ustawy o VAT).

Człowiek wskazuje flagę `usluga_art19a_ust3_4`. Wyjątek od 60 dni przed dostawą działa tylko z okresem od i do,
koniec okresu jest datą sprzedaży. Obowiązek podatkowy zostaje na zasadzie ogólnej (koniec okresu), a nie z terminu
płatności. Flaga wyklucza się z `usluga_art19a_5pkt4`.

Kwoty liczone ręcznie: netto 1000,00 zł x 23% = 230,00 zł VAT.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.podatki.momenty import data_obowiazku_vat, okres_miesieczny

_SPRZEDAWCA = Podmiot(nip="1122003017", nazwa="Jan Kowalski", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa")
_NABYWCA = Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo")


def _dane(
    data_wystawienia: date,
    data_sprzedazy: date,
    *,
    ust3_4: bool = True,
    okres_od: date | None = date(2026, 1, 1),
    okres_do: date | None = date(2026, 12, 31),
    ust5_pkt4: bool = False,
) -> DaneFaktury:
    return DaneFaktury(
        numer="FV/2026/7",
        data_wystawienia=data_wystawienia,
        data_sprzedazy=data_sprzedazy,
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA,
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa roczna",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="23",
            ),
        ),
        usluga_art19a_ust3_4=ust3_4,
        usluga_art19a_5pkt4=ust5_pkt4,
        okres_od=okres_od,
        okres_do=okres_do,
    )


def test_roczny_okres_wystawiony_z_flaga_przechodzi_mimo_limitu_60_dni():
    # Faktura 1.10.2026 za rok 2026: koniec okresu 31.12.2026 jest 91 dni po wystawieniu, więc bez flagi odmowa.
    # Z flagą i okresem wyjątek z ust. 8 zwalnia z limitu.
    dane = _dane(date(2026, 10, 1), date(2026, 12, 31))
    dane.sprawdz_wyprzedzenie_wystawienia()


def test_bez_flagi_roczny_okres_odmawia_przed_numerem():
    # Ten sam termin bez flagi: 91 dni po wystawieniu, zasada ogólna z ust. 7 odmawia.
    with pytest.raises(ValueError, match="60. dnia"):
        _dane(date(2026, 10, 1), date(2026, 12, 31), ust3_4=False, okres_od=None, okres_do=None).sprawdz_wyprzedzenie_wystawienia()


def test_flaga_bez_okresu_odmawia():
    with pytest.raises(ValueError, match="okresu"):
        _dane(date(2026, 10, 1), date(2026, 12, 31), okres_od=None, okres_do=None)


def test_okres_bez_flagi_odmawia():
    with pytest.raises(ValueError, match="art. 19a ust. 3 i 4 albo ust. 5 pkt 4"):
        _dane(date(2026, 10, 1), date(2026, 12, 31), ust3_4=False)


def test_obie_flagi_naraz_odmawiaja():
    with pytest.raises(ValueError, match="różne podstawy"):
        _dane(date(2026, 10, 1), date(2026, 12, 31), ust5_pkt4=True)


def test_koniec_okresu_musi_byc_data_sprzedazy():
    with pytest.raises(ValueError, match="musi być datą sprzedaży"):
        _dane(date(2026, 10, 1), date(2026, 12, 31), okres_do=date(2026, 11, 30))


def test_obowiazek_podatkowy_idzie_z_koncem_okresu_a_nie_z_terminem_platnosci():
    # Flaga ust. 3 i 4 nie wchodzi do gałęzi ust. 5 pkt 4: `data_obowiazku_vat` dostaje ją bez flagi.
    # Wynik to zasada ogólna: chwila wykonania (koniec okresu), a nie termin płatności ani wystawienie.
    obowiazek = data_obowiazku_vat(
        date(2026, 12, 31),
        date(2026, 10, 1),
        usluga_budowlana=False,
        nabywca_rodzaj_id="nip",
    )
    assert obowiazek == date(2026, 12, 31)
    assert okres_miesieczny(obowiazek) == "2026-12"
