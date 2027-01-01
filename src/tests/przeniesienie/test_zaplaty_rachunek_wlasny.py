"""Zapis rachunku własnego z wyciągu i z kartoteki: ukośnik, sufiks waluty i spacje zwijają się do jednego klucza.

Dane są fikcyjne. Numery to przykładowe rachunki z dokumentacji banków, a `cast` mówi mypy, że słownik
czyta się jak `Zrodlo`.
"""

import sqlite3
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import cast

import pytest

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel
from eliczydlo.przeniesienie.zaplaty import KOD_BEZ_ZLOTYCH, KOD_BRAK_WALUTY, Strona, zbierz
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.zegar import Zegar

Wiersz = dict[str, int | str | None]

ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))
IBAN_PLN = "PL61 1090 1014 0000 0712 1981 2874"
IBAN_EUR = "DE89 3704 0044 0532 0130 00"
KLUCZ_PLN = "PL61109010140000071219812874"


class _ZrodloWPamieci:
    def __init__(self, tabele: dict[str, list[Wiersz]]) -> None:
        self._tabele = tabele

    def wiersze(self, tabela: str) -> Iterator[Wiersz]:
        return iter(self._tabele.get(tabela, []))


def _zrodlo(rachunki: list[Wiersz], pozycje: list[Wiersz]) -> Zrodlo:
    return cast(Zrodlo, _ZrodloWPamieci({"rachunek_bankowy": rachunki, "wyciag_pozycja": pozycje}))


def _rachunek(iban: str, waluta: str | None) -> Wiersz:
    return {"id": 1, "iban": iban, "waluta": waluta}


def _pozycja(rachunek: str | None, kwota: str = "1230.00") -> Wiersz:
    return {
        "id": 1,
        "data_waluty": "2026-10-10",
        "kwota": kwota,
        "rachunek_wlasny": rachunek,
        "faktura_sprzedazy_id": 1,
        "faktura_zakupu_id": None,
    }


@pytest.mark.parametrize(
    ("zapis", "klucz"),
    [
        ("PL61 1090 1014 0000 0712 1981 2874", KLUCZ_PLN),
        ("/PL61109010140000071219812874", KLUCZ_PLN),
        ("PL61109010140000071219812874/PLN", KLUCZ_PLN),
        ("61 1090 1014 0000 0712 1981 2874", KLUCZ_PLN),
        ("61-1090-1014-0000-0712-1981-2874", KLUCZ_PLN),
        ("DE89 3704 0044 0532 0130 00/EUR", "DE89370400440532013000"),
    ],
)
def test_klucz_rachunku_zbiera_zapisy_z_ukosnikiem_waluta_i_spacjami(zapis: str, klucz: str) -> None:
    assert odczyt.klucz_rachunku(zapis) == klucz
    assert odczyt.rachunek_wlasny("rachunek_wlasny", zapis) == klucz


@pytest.mark.parametrize("zapis", [None, "", "12345", "PL6110901014", "PL61 1090 1014 0000 0712 1981 28XX"])
def test_rachunek_bez_numeru_to_zla_wartosc_wiersza(zapis: str | None) -> None:
    assert odczyt.klucz_rachunku(zapis) is None
    cel = Cel(sqlite3.connect(":memory:"), (), ZEGAR)

    with odczyt.wiersz_starej(cel, "wyciag_pozycja", 1):
        odczyt.rachunek_wlasny("rachunek_wlasny", zapis)

    assert [o.kod for o in cel.odmowy] == [odczyt.KOD_ZLA_WARTOSC]
    assert "Wiersz wyciag_pozycja nr 1: pole rachunek_wlasny" in cel.odmowy[0].opis


def test_zapis_z_ukosnikiem_i_walutą_trafia_w_kartoteke_plnowa() -> None:
    # Wyciąg z sufiksem /PLN i ukośnikiem na początku dopasowuje się do kartoteki bez tych znaków.
    z = _zrodlo(
        [_rachunek(IBAN_PLN, "PLN")],
        [_pozycja("/PL61109010140000071219812874/PLN")],
    )
    cel = Cel(sqlite3.connect(":memory:"), (), ZEGAR)

    zaplaty = zbierz(cel, z, Strona.SPRZEDAZ, 1)

    assert cel.odmowy == ()
    assert [(w.kwota_gr, w.waluta) for w in zaplaty] == [(123000, "PLN")]


def test_zapis_z_sufiksem_waluty_obcej_trafia_w_kartoteke_walutowa() -> None:
    # Sufiks /EUR na wyciągu wskazuje rachunek walutowy z kartoteki, więc zapłata zostaje bez złotych.
    z = _zrodlo(
        [_rachunek(IBAN_EUR, "EUR")],
        [_pozycja("DE89370400440532013000/EUR", kwota="250.50")],
    )
    cel = Cel(sqlite3.connect(":memory:"), (), ZEGAR)

    zaplaty = zbierz(cel, z, Strona.SPRZEDAZ, 1)

    assert cel.odmowy == ()
    assert [(w.kwota_gr, w.waluta) for w in zaplaty] == [(None, "EUR")]
    assert [o.kod for o in cel.ostrzezenia] == [KOD_BEZ_ZLOTYCH]


def test_rachunek_z_kartoteki_bez_waluty_odmawia_zamiast_zgadywac() -> None:
    z = _zrodlo([_rachunek(IBAN_PLN, None)], [_pozycja("PL61109010140000071219812874/PLN")])
    cel = Cel(sqlite3.connect(":memory:"), (), ZEGAR)

    zaplaty = zbierz(cel, z, Strona.SPRZEDAZ, 1)

    assert zaplaty == ()
    assert [o.kod for o in cel.odmowy] == [KOD_BRAK_WALUTY]
