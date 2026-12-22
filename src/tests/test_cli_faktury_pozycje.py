"""Testy `eliczydlo.__main__._parsuj_pozycje` — CLI `faktury wystaw`
przyjmuje `--pozycja` WIELOKROTNIE:
"faktura na jedną pozycję jest wyjątkiem,
nie regułą". `wystaw` samo w sobie nie miało tego ograniczenia —
ograniczenie było tylko w CLI, więc test dotyczy wyłącznie parsera CLI."""

from __future__ import annotations

import argparse
from decimal import Decimal

import pytest

from eliczydlo import __main__ as cli
from eliczydlo.faktury.model import PozycjaFaktury
from eliczydlo.oss.model import OssPozycja


def test_pojedyncza_pozycja():
    pozycje = cli._parsuj_pozycje(["Usługa testowa:1:szt:1000.00:23"])
    assert pozycje == (
        PozycjaFaktury(nazwa="Usługa testowa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="23"),
    )


def test_wiele_pozycji_jednej_faktury():
    # Usługa, licencja i szkolenie jako trzy osobne pozycje jednej
    # faktury.
    pozycje = cli._parsuj_pozycje(
        [
            "Wdrożenie:40:godz:80.00:23",
            "Licencja:1:kpl:5000.00:23",
            "Szkolenie:3:dni:300.00:23",
        ]
    )
    assert len(pozycje) == 3
    assert pozycje[0].nazwa == "Wdrożenie"
    assert pozycje[0].ilosc == Decimal("40")
    assert pozycje[1].nazwa == "Licencja"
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
    pozycje = cli._parsuj_pozycje(["Laptop:1:szt:20000.00:23:tak"])
    assert pozycje[0].zalacznik_15 is True


def test_pozycja_z_szostym_polem_nie_oznacza_brak_zalacznika_15():
    pozycje = cli._parsuj_pozycje(["Laptop:1:szt:20000.00:23:nie"])
    assert pozycje[0].zalacznik_15 is False


def test_pozycja_z_niepoprawnym_szostym_polem_rzuca_czytelny_blad():
    with pytest.raises(ValueError, match="ZALACZNIK_15"):
        cli._parsuj_pozycje(["Laptop:1:szt:20000.00:23:moze"])


# Sprzedaż OSS: trzy człony po załączniku (RODZAJ_OSS, STAWKA_PANSTWA, ZRODLO); ZRODLO jest ostatnim członem.


def test_pozycja_oss_zachowuje_dwukropek_w_zrodle_stawki():
    pozycje = cli._parsuj_pozycje(["Ebook:1:szt:100.00:np I:nie::wsto:21:art. 1: UE"])
    assert pozycje[0].oss == OssPozycja("wsto", Decimal("21"), "art. 1: UE")
    assert pozycje[0].zalacznik_15 is False


def test_pozycja_poza_oss_z_pustymi_polami_oss():
    pozycje = cli._parsuj_pozycje(["Usługa:1:szt:100.00:23:nie::poza_oss::"])
    assert pozycje[0].oss == OssPozycja("poza_oss")


def test_towar_i_oss_w_jednej_pozycji_tej_samej_skladni():
    # Siódmy człon TOWAR z scal-08 idzie przed trzema członami OSS; oba zapisy mieszczą się w jednej pozycji.
    pozycje = cli._parsuj_pozycje(["Ebook:1:szt:100.00:np I:tak:towar:wsto:21:art. 1"])
    assert pozycje[0].zalacznik_15 is True
    assert pozycje[0].towar_zal15 is True
    assert pozycje[0].oss == OssPozycja("wsto", Decimal("21"), "art. 1")


def test_towar_bez_zalacznika_15_odmawia_przy_pozycji():
    with pytest.raises(ValueError, match="--pozycja"):
        cli._parsuj_pozycje(["Usługa:1:szt:100.00:23:nie:towar"])


def test_pozycja_bez_oss_ma_oss_none():
    pozycje = cli._parsuj_pozycje(["Usługa:1:szt:100.00:23:nie"])
    assert pozycje[0].oss is None


def test_pozycja_z_czescia_oss_zamiast_calej_odmawia_formatu():
    with pytest.raises(ValueError, match="zły format"):
        cli._parsuj_pozycje(["Ebook:1:szt:100.00:np I:nie:wsto:21"])


def test_stawka_panstwa_bez_rodzaju_oss_odmawia():
    with pytest.raises(ValueError, match="bez rodzaju"):
        cli._parsuj_pozycje(["Ebook:1:szt:100.00:np I:nie:::21:art. 1"])


def test_szablon_cykliczny_odmawia_oznaczenia_oss():
    args = argparse.Namespace(
        pozycja=["Ebook:1:szt:100.00:np I:nie::wsto:21:art. 1"], z_kartoteki=None
    )
    with pytest.raises(ValueError, match="szablonu cyklicznego"):
        cli._wiersze_pozycji_szablonu(None, args)
