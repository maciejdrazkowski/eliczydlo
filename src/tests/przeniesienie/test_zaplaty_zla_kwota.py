"""Zła kwota w każdym z czterech źródeł zapłat: odmowa z tabelą i wierszem, a reszta wierszy przechodzi.

Dane są fikcyjne. Wiersze podaje zwykły słownik zamiast pliku starej bazy, a `cast` mówi mypy,
że taki słownik czyta się jak `Zrodlo`.
"""

import sqlite3
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import cast

from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.zaplaty import Strona, StaraZaplata, ZrodloZaplaty, zbierz
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.zegar import Zegar

Wiersz = dict[str, int | str | None]

ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))
IBAN_PLN = "PL61 1090 1014 0000 0712 1981 2874"


class _ZrodloWPamieci:
    def __init__(self, tabele: dict[str, list[Wiersz]]) -> None:
        self._tabele = tabele

    def wiersze(self, tabela: str) -> Iterator[Wiersz]:
        return iter(self._tabele.get(tabela, []))


def _zrodlo(**tabele: list[Wiersz]) -> Zrodlo:
    tabele.setdefault("rachunek_bankowy", [{"id": 1, "iban": IBAN_PLN, "waluta": "PLN"}])
    return cast(Zrodlo, _ZrodloWPamieci(tabele))


def _cel() -> Cel:
    return Cel(sqlite3.connect(":memory:"), (), ZEGAR)


def _pozycja(id: int, kwota: str, *, sprzedaz: int | None = None, zakup: int | None = None) -> Wiersz:
    return {
        "id": id,
        "data_waluty": "2026-10-10",
        "kwota": kwota,
        "rachunek_wlasny": IBAN_PLN,
        "faktura_sprzedazy_id": sprzedaz,
        "faktura_zakupu_id": zakup,
    }


def _przydzial(id: int, pozycja_id: int, kwota_grosze: int | str, faktura: int) -> Wiersz:
    return {"id": id, "pozycja_id": pozycja_id, "faktura_sprzedazy_id": faktura, "kwota_grosze": kwota_grosze}


def _opisy(cel: Cel) -> list[str]:
    return [odmowa.opis for odmowa in cel.odmowy]


def test_zla_kwota_pozycji_wyciagu_odmawia_tylko_tego_wiersza() -> None:
    z = _zrodlo(
        wyciag_pozycja=[
            _pozycja(1, "1230,00", sprzedaz=1),
            _pozycja(2, "50.00", sprzedaz=1),
        ]
    )
    cel = _cel()

    zaplaty = zbierz(cel, z, Strona.SPRZEDAZ, 1)

    assert [o.zrodla for o in cel.odmowy] == [(Pochodzenie("wyciag_pozycja", "1"),)]
    assert cel.odmowy[0].kod == "przeniesienie.kwota_nieczytelna"
    assert "Wiersz wyciag_pozycja nr 1: pole kwota" in _opisy(cel)[0]
    assert [(w.rodzaj, w.zrodlo.stare_id, w.kwota_gr) for w in zaplaty] == [(ZrodloZaplaty.WYCIAG, "2", 5000)]


def test_zla_kwota_przydzialu_odmawia_jego_tabeli_a_pozycja_dalej_daje_zaplate() -> None:
    z = _zrodlo(
        wyciag_pozycja=[
            _pozycja(1, "123.00"),
            _pozycja(2, "200.00"),
        ],
        wyciag_pozycja_przypisanie=[
            _przydzial(7, 1, "12,5", 1),
            _przydzial(8, 2, 5000, 1),
        ],
    )
    cel = _cel()

    zaplaty = zbierz(cel, z, Strona.SPRZEDAZ, 1)

    assert [o.zrodla for o in cel.odmowy] == [(Pochodzenie("wyciag_pozycja_przypisanie", "7"),)]
    assert "Wiersz wyciag_pozycja_przypisanie nr 7: pole kwota_grosze" in _opisy(cel)[0]
    assert [(w.rodzaj, w.zrodlo.stare_id, w.kwota_gr) for w in zaplaty] == [
        (ZrodloZaplaty.PRZYDZIAL, "8", 5000),
    ]


def test_zla_kwota_pozycji_przy_przydziale_odmawia_pozycja_a_nie_przydzial() -> None:
    # Przydział bez zgłoszonej kwoty pozycji nie ma znaku, więc zła kwota pozycji to odmowa pozycji.
    z = _zrodlo(
        wyciag_pozycja=[_pozycja(1, "12.3x")],
        wyciag_pozycja_przypisanie=[_przydzial(7, 1, 5000, 1)],
    )
    cel = _cel()

    zaplaty = zbierz(cel, z, Strona.SPRZEDAZ, 1)

    assert zaplaty == ()
    assert [o.zrodla for o in cel.odmowy] == [(Pochodzenie("wyciag_pozycja", "1"),)]
    assert "Wiersz wyciag_pozycja nr 1: pole kwota" in _opisy(cel)[0]


def test_zla_kwota_zaplaty_bez_rachunku_odmawia_tylko_tego_wiersza() -> None:
    z = _zrodlo(
        zaplata_bez_rachunku=[
            {"id": 3, "faktura_zakupu_id": 1, "data": "2026-10-10", "kwota": "12.345"},
            {"id": 4, "faktura_zakupu_id": 1, "data": "2026-10-10", "kwota": "10.00"},
        ]
    )
    cel = _cel()

    zaplaty = zbierz(cel, z, Strona.ZAKUP, 1)

    assert [o.zrodla for o in cel.odmowy] == [(Pochodzenie("zaplata_bez_rachunku", "3"),)]
    assert "Wiersz zaplata_bez_rachunku nr 3: pole kwota" in _opisy(cel)[0]
    assert [(w.rodzaj, w.zrodlo.stare_id, w.kwota_gr) for w in zaplaty] == [
        (ZrodloZaplaty.BEZ_RACHUNKU, "4", 1000),
    ]


def test_zla_kwota_vat_kasowego_odmawia_tylko_tego_wiersza() -> None:
    z = _zrodlo(
        vat_kasowy_zaplata=[
            {"id": 5, "faktura_sprzedazy_id": 1, "data_zaplaty": "2026-10-10", "kwota_brutto": "30,00"},
            {"id": 6, "faktura_sprzedazy_id": 1, "data_zaplaty": "2026-10-10", "kwota_brutto": "20.00"},
        ]
    )
    cel = _cel()

    zaplaty: tuple[StaraZaplata, ...] = zbierz(cel, z, Strona.SPRZEDAZ, 1)

    assert [o.zrodla for o in cel.odmowy] == [(Pochodzenie("vat_kasowy_zaplata", "5"),)]
    assert "Wiersz vat_kasowy_zaplata nr 5: pole kwota_brutto" in _opisy(cel)[0]
    assert [(w.rodzaj, w.zrodlo.stare_id, w.kwota_gr) for w in zaplaty] == [
        (ZrodloZaplaty.VAT_KASOWY, "6", 2000),
    ]
