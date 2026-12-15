"""Kolumna „Inne źródła” listy umów płacowych: NULL w starym powołaniu to brak danych.

Okno i strona biorą tekst z tej samej funkcji usługi, więc test pilnuje jednego źródła prawdy.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.place.kartoteka import UmowaPlacowa
from eliczydlo.uslugi.place import BRAK_DANYCH_INNE_ZRODLA, inne_zrodla_umowy


def _umowa(rodzaj: str, zarzad_inny_platnik: bool | None) -> UmowaPlacowa:
    return UmowaPlacowa(
        id=1,
        ubezpieczony_id=1,
        imie="Jan",
        nazwisko="Kowalski",
        pesel_zamaskowany="*******1234",
        rodzaj=rodzaj,
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        wynagradzany=rodzaj != "powolanie",
        kod_tytulu=None,
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        oswiadczenie=None,
        oswiadczenie_data=None,
        zarzad_inny_platnik=zarzad_inny_platnik,
        wymiar_etatu=None,
        ppk_rezygnacja=None,
        zakres=(),
    )


@pytest.mark.parametrize(
    ("zarzad", "oczekiwane"),
    [(None, BRAK_DANYCH_INNE_ZRODLA), (True, "tak"), (False, "nie")],
)
def test_powolanie_pokazuje_odpowiedz_albo_brak_danych(zarzad, oczekiwane):
    assert inne_zrodla_umowy(_umowa("powolanie", zarzad)) == oczekiwane


def test_brak_danych_nie_jest_odpowiedzia_nie():
    """NULL nie wolno pokazać jako „nie”: program nie zgaduje odpowiedzi."""
    assert BRAK_DANYCH_INNE_ZRODLA == "brak danych, uzupełnij"
    assert inne_zrodla_umowy(_umowa("powolanie", None)) != "nie"


@pytest.mark.parametrize("rodzaj", ["umowa_o_prace", "umowa_zlecenia"])
def test_inna_umowa_nie_ma_tej_kolumny(rodzaj):
    assert inne_zrodla_umowy(_umowa(rodzaj, None)) == "—"
