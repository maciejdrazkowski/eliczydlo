"""Testy `eliczydlo.__main__._parsuj_pozycje` — `--pozycja` w dwóch zapisach.

Krótki zapis `NAZWA:ILOSC:JM:CENA_NETTO:STAWKA_VAT` zostaje dla prostych pozycji. Nowy zapis to pary
`klucz=wartość` rozbijane przez `shlex`. Dawny długi zapis z dwukropkami odmawia i podaje tę samą pozycję
w nowym zapisie, gotową do wklejenia. Oczekiwane wartości wpisane są ręcznie, nie wyliczone przez testowaną
funkcję."""

from __future__ import annotations

import argparse
import re
import shlex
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


def test_pozycja_bez_zalacznika_15_domyslnie_nie_jest_zalacznikiem_15():
    pozycje = cli._parsuj_pozycje(["Usługa testowa:1:szt:1000.00:23"])
    assert pozycje[0].zalacznik_15 is False


def test_krotki_zapis_przyjmuje_rowno_i_cudzyslow_w_nazwie():
    # Krótki zapis zaczyna się od nazwy, więc `=` i cudzysłów w niej nie zmieniają jego rozpoznania.
    pozycje = cli._parsuj_pozycje(["Kabel 3=1:1:szt:10.00:23", 'Ksero "A4":2:szt:0.50:23'])
    assert [p.nazwa for p in pozycje] == ["Kabel 3=1", 'Ksero "A4"']
    assert [p.ilosc for p in pozycje] == [Decimal("1"), Decimal("2")]


def test_krotki_zapis_z_brakiem_pola_odmawia_formatu():
    with pytest.raises(ValueError, match="zły format"):
        cli._parsuj_pozycje(["Usługa:1:szt:100.00"])


def test_pozycja_z_czescia_oss_zamiast_calej_odmawia_formatu():
    with pytest.raises(ValueError, match="zły format"):
        cli._parsuj_pozycje(["Ebook:1:szt:100.00:np I:nie:wsto:21"])


# Nowy zapis: pary klucz=wartość. Oczekiwane wartości liczone ręcznie z treści zapisu.


def test_nowy_zapis_zwyklej_pozycji_z_przecinkiem_i_spacja_w_nazwie():
    pozycje = cli._parsuj_pozycje(
        ['nazwa="Audyt strony, etap 1" ilosc=1 jm=usł. cena=5200,00 vat=23']
    )
    assert pozycje == (
        PozycjaFaktury(
            nazwa="Audyt strony, etap 1",
            ilosc=Decimal("1"),
            jm="usł.",
            cena_netto=Decimal("5200.00"),
            stawka_vat="23",
        ),
    )


def test_dwukropek_w_wartosci_nowego_zapisu_przechodzi():
    pozycje = cli._parsuj_pozycje(['nazwa="Szkolenie: dzień 1" ilosc=1 jm=szt cena=300.00 vat=23'])
    assert pozycje[0].nazwa == "Szkolenie: dzień 1"


@pytest.mark.parametrize(
    ("rodzaj", "towar"),
    [("towar", True), ("usluga", False)],
)
def test_zalacznik_15_z_rodzajem_daje_towar_albo_usluge(rodzaj, towar):
    pozycje = cli._parsuj_pozycje(
        [f'nazwa="Laptop" ilosc=1 jm=szt cena=20000.00 vat=23 zalacznik15=tak rodzaj={rodzaj}']
    )
    assert pozycje[0].zalacznik_15 is True
    assert pozycje[0].towar_zal15 is towar


def test_zalacznik_15_nie_nie_ma_rodzaju_i_nie_jest_zalacznikiem():
    pozycje = cli._parsuj_pozycje(["nazwa=Laptop ilosc=1 jm=szt cena=20000.00 vat=23 zalacznik15=nie"])
    assert pozycje[0].zalacznik_15 is False
    assert pozycje[0].towar_zal15 is None


def test_pelna_pozycja_oss_daje_dane_dawnego_zapisu_dziesiecioczlonowego():
    # Dawny zapis: Ebook:1:szt:100.00:np I:nie::wsto:21:art. 1: UE (pusty człon rodzaju towaru).
    pozycje = cli._parsuj_pozycje(
        ['nazwa=Ebook ilosc=1 jm=szt cena=100.00 vat="np I" zalacznik15=nie '
         'oss-rodzaj=wsto oss-stawka=21 oss-zrodlo="art. 1: UE"']
    )
    assert pozycje == (
        PozycjaFaktury(
            nazwa="Ebook",
            ilosc=Decimal("1"),
            jm="szt",
            cena_netto=Decimal("100.00"),
            stawka_vat="np I",
            zalacznik_15=False,
            oss=OssPozycja("wsto", Decimal("21"), "art. 1: UE"),
        ),
    )


def test_towar_i_oss_w_jednej_pozycji_tej_samej_skladni():
    pozycje = cli._parsuj_pozycje(
        ['nazwa=Ebook ilosc=1 jm=szt cena=100.00 vat="np I" zalacznik15=tak rodzaj=towar '
         'oss-rodzaj=wsto oss-stawka=21 oss-zrodlo="art. 1"']
    )
    assert pozycje[0].zalacznik_15 is True
    assert pozycje[0].towar_zal15 is True
    assert pozycje[0].oss == OssPozycja("wsto", Decimal("21"), "art. 1")


def test_pozycja_poza_oss_z_pustymi_polami_oss():
    pozycje = cli._parsuj_pozycje(
        ["nazwa=Usługa ilosc=1 jm=szt cena=100.00 vat=23 zalacznik15=nie oss-rodzaj=poza_oss oss-stawka= oss-zrodlo="]
    )
    assert pozycje[0].oss == OssPozycja("poza_oss")


def test_pozycja_bez_oss_ma_oss_none():
    pozycje = cli._parsuj_pozycje(["nazwa=Usługa ilosc=1 jm=szt cena=100.00 vat=23 zalacznik15=nie"])
    assert pozycje[0].oss is None


@pytest.mark.parametrize(
    ("wpis", "komunikat"),
    [
        ('nazwa="X" ilosc=1 jm=szt cena=1 vat=23 wat=5', "nieznany klucz 'wat'"),
        ('nazwa="X" ilosc=1 jm=szt cena=1 vat=23 vat=8', "klucz 'vat' podano dwa razy"),
        ('nazwa="X" ilosc=1 jm=szt cena=1', "brak wymaganego klucza 'vat'"),
        ('nazwa="X" ilosc=1 jm=szt cena=1 vat=', "brak wymaganego klucza 'vat'"),
        ('nazwa="X" ilosc=1 jm=szt cena=1 vat=23 tanio', "'tanio' nie ma znaku"),
        ('nazwa="X ilosc=1 jm=szt cena=1 vat=23', "niedomknięty cudzysłów"),
        ("nazwa=X ilosc=1 jm=szt cena=1 vat=23 oss-rodzaj=wsto oss-stawka=21", "brak: oss-zrodlo"),
        ("nazwa=X ilosc=1 jm=szt cena=1 vat=23 oss-stawka=21 oss-zrodlo=art", "brak: oss-rodzaj"),
        ("nazwa=X ilosc=1 jm=szt cena=1 vat=23 zalacznik15=moze", "klucz 'zalacznik15'"),
        ("nazwa=X ilosc=1 jm=szt cena=1 vat=23 zalacznik15=nie rodzaj=towar", "klucz 'rodzaj'"),
        ("nazwa=X ilosc=abc jm=szt cena=1 vat=23", "klucz 'ilosc'"),
    ],
)
def test_odmowa_nowego_zapisu_nazywa_pozycje_i_klucz(wpis, komunikat):
    with pytest.raises(ValueError, match=re.escape(komunikat)) as blad:
        cli._parsuj_pozycje([wpis])
    assert "--pozycja" in str(blad.value)
    assert repr(wpis) in str(blad.value)


def test_odmowa_wskazuje_numer_pozycji_w_wielu():
    wadliwa = "nazwa=X ilosc=1 jm=szt cena=1 vat=23 zalacznik15=moze"
    with pytest.raises(ValueError) as blad:
        cli._parsuj_pozycje(["Usługa:1:szt:100.00:23", wadliwa])
    assert repr(wadliwa) in str(blad.value)
    assert "Usługa:1" not in str(blad.value)


def test_stawka_panstwa_bez_rodzaju_oss_odmawia():
    with pytest.raises(ValueError, match="bez rodzaju"):
        cli._parsuj_pozycje(['nazwa=Ebook ilosc=1 jm=szt cena=100.00 vat="np I" zalacznik15=nie '
                             'oss-rodzaj= oss-stawka=21 oss-zrodlo="art. 1"'])


# Dawny długi zapis z dwukropkami znika: odmowa podaje tę samą pozycję w nowym zapisie.


@pytest.mark.parametrize(
    ("stary", "oczekiwana"),
    [
        (
            "Laptop:1:szt:20000.00:23:tak",
            PozycjaFaktury(
                nazwa="Laptop", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("20000.00"),
                stawka_vat="23", zalacznik_15=True,
            ),
        ),
        (
            "Doradztwo:2:godz:100,00:23:tak:usluga",
            PozycjaFaktury(
                nazwa="Doradztwo", ilosc=Decimal("2"), jm="godz", cena_netto=Decimal("100.00"),
                stawka_vat="23", zalacznik_15=True, towar_zal15=False,
            ),
        ),
        (
            "Ebook:1:szt:100.00:np I:tak:towar:wsto:21:art. 1",
            PozycjaFaktury(
                nazwa="Ebook", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("100.00"),
                stawka_vat="np I", zalacznik_15=True, towar_zal15=True,
                oss=OssPozycja("wsto", Decimal("21"), "art. 1"),
            ),
        ),
        (
            'Kabel 3=1 "A":1:szt:10.00:23:nie',
            PozycjaFaktury(
                nazwa='Kabel 3=1 "A"', ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("10.00"),
                stawka_vat="23", zalacznik_15=False,
            ),
        ),
    ],
)
def test_dlugi_zapis_odmawia_a_wklejona_podpowiedz_daje_ta_sama_pozycje(stary, oczekiwana):
    with pytest.raises(ValueError, match="dawny zapis z dwukropkami") as blad:
        cli._parsuj_pozycje([stary])
    wklejone = shlex.split(str(blad.value).rpartition("--pozycja ")[2])
    assert len(wklejone) == 1
    assert cli._parsuj_pozycje(wklejone) == (oczekiwana,)


def test_szablon_cykliczny_odmawia_oznaczenia_oss():
    args = argparse.Namespace(
        pozycja=['nazwa=Ebook ilosc=1 jm=szt cena=100.00 vat="np I" zalacznik15=nie '
                 'oss-rodzaj=wsto oss-stawka=21 oss-zrodlo="art. 1"'],
        z_kartoteki=None,
    )
    with pytest.raises(ValueError, match="szablonu cyklicznego"):
        cli._wiersze_pozycji_szablonu(None, args)


@pytest.mark.parametrize(
    "sciezka",
    [
        ["faktury", "wystaw"],
        ["faktury", "zaliczka"],
        ["faktury", "rozliczenie"],
        ["faktury", "cykliczne", "dodaj"],
    ],
)
def test_pomoc_pozycji_podaje_oba_zapisy_i_przyklad(sciezka, capsys):
    with pytest.raises(SystemExit) as wyjscie:
        cli.main([*sciezka, "--help"])
    assert wyjscie.value.code == 0
    pomoc = capsys.readouterr().out
    assert "NAZWA:ILOSC:JM:CENA_NETTO:STAWKA_VAT" in pomoc
    assert "zalacznik15=tak" in pomoc
    assert "rodzaj=usluga" in pomoc
