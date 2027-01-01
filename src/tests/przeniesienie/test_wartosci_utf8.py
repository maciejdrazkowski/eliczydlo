"""Bajty UTF-8 w wartościach starej bazy: poprawne dekodują się do tekstu, uszkodzone to odmowa z nazwą pola.

Dane są fikcyjne. Bajty BLOB pochodzą z prostych napisów, a uszkodzone mają bajt 0xFF, którego UTF-8 nie zna.
"""

import sqlite3
from datetime import date, datetime, timezone

import pytest

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))
USZKODZONE = b"2026-10-1\xff"


def _cel() -> Cel:
    return Cel(sqlite3.connect(":memory:"), (), ZEGAR)


def test_poprawne_bajty_utf8_dekoduja_sie_do_tekstu() -> None:
    assert odczyt.tekst("Zażółć".encode("utf-8")) == "Zażółć"
    assert odczyt.tekst(None) is None


def test_poprawne_bajty_utf8_z_data_daja_date() -> None:
    assert odczyt.data("data_waluty", b"2026-10-10") == date(2026, 10, 10)
    assert odczyt.kwota_gr_lub_brak("kwota", b"12.30") == 1230


@pytest.mark.parametrize(
    ("funkcja", "pole"),
    [
        (lambda: odczyt.tekst(USZKODZONE), "tekst"),
        (lambda: odczyt.data("data_waluty", USZKODZONE), "data_waluty"),
        (lambda: odczyt.data_konfiguracji("data_startu", USZKODZONE), "data_startu"),
        (lambda: odczyt.kwota_gr_lub_brak("kwota", b"12\xff"), "kwota"),
        (lambda: odczyt.kurs("kurs", b"4\xff"), "kurs"),
    ],
)
def test_uszkodzone_bajty_to_zla_wartosc_z_nazwa_pola(funkcja, pole: str) -> None:
    with pytest.raises(odczyt.ZlaWartosc) as blad:
        funkcja()

    assert blad.value.pole == pole
    assert blad.value.oczekiwano == "tekst w UTF-8"


def test_uszkodzone_bajty_w_wierszu_daja_odmowe_z_nazwa_pola() -> None:
    cel = _cel()

    with odczyt.wiersz_starej(cel, "wyciag_pozycja", 9):
        odczyt.data("data_waluty", USZKODZONE)

    assert [o.zrodla for o in cel.odmowy] == [(Pochodzenie("wyciag_pozycja", "9"),)]
    assert "Wiersz wyciag_pozycja nr 9: pole data_waluty" in cel.odmowy[0].opis
