"""Testy `eliczydlo.__main__._parsuj_pozycje` — CLI `faktury wystaw`
przyjmuje `--pozycja` WIELOKROTNIE:
"przy robotach budowlanych faktura na jedną pozycję jest wyjątkiem,
nie regułą". `wystaw` samo w sobie nie miało tego ograniczenia —
ograniczenie było tylko w CLI, więc test dotyczy wyłącznie parsera CLI."""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo import __main__ as cli
from eliczydlo.faktury.model import PozycjaFaktury


def test_pojedyncza_pozycja():
    pozycje = cli._parsuj_pozycje(["Usługa testowa:1:szt:1000.00:23"])
    assert pozycje == (
        PozycjaFaktury(nazwa="Usługa testowa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="23"),
    )


def test_wiele_pozycji_roboty_budowlane():
    # Dokładnie przykład z wymagań: robocizna,
    # materiał, sprzęt jako trzy osobne pozycje jednej faktury.
    pozycje = cli._parsuj_pozycje(
        [
            "Robocizna:40:godz:80.00:23",
            "Materiał budowlany:1:kpl:5000.00:23",
            "Wynajem sprzętu:3:dni:300.00:23",
        ]
    )
    assert len(pozycje) == 3
    assert pozycje[0].nazwa == "Robocizna"
    assert pozycje[0].ilosc == Decimal("40")
    assert pozycje[1].nazwa == "Materiał budowlany"
    assert pozycje[2].wartosc_netto == Decimal("900.00")


def test_zly_format_rzuca_czytelny_blad():
    with pytest.raises(ValueError, match="zły format"):
        cli._parsuj_pozycje(["Usługa bez wszystkich pól:1:szt"])


def test_nieliczbowa_ilosc_rzuca_czytelny_blad():
    with pytest.raises(ValueError, match="liczbami"):
        cli._parsuj_pozycje(["Usługa:abc:szt:100.00:23"])


def test_pozycja_bez_szostego_pola_domyslnie_nie_jest_zalacznikiem_15():
    pozycje = cli._parsuj_pozycje(["Usługa testowa:1:szt:1000.00:23"])
    assert pozycje[0].zalacznik_15 is False


def test_pozycja_z_szostym_polem_tak_oznacza_zalacznik_15():
    pozycje = cli._parsuj_pozycje(["Roboty budowlane:1:szt:20000.00:23:tak"])
    assert pozycje[0].zalacznik_15 is True


def test_pozycja_z_szostym_polem_nie_oznacza_brak_zalacznika_15():
    pozycje = cli._parsuj_pozycje(["Roboty budowlane:1:szt:20000.00:23:nie"])
    assert pozycje[0].zalacznik_15 is False


def test_pozycja_z_niepoprawnym_szostym_polem_rzuca_czytelny_blad():
    with pytest.raises(ValueError, match="ZALACZNIK_15"):
        cli._parsuj_pozycje(["Roboty budowlane:1:szt:20000.00:23:moze"])
