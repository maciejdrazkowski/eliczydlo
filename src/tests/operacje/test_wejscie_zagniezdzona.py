"""Pojedyncza dataklasa z polami (np. adres) przyjmuje klucze `nazwa.pole` z konsoli, strony i zdalnie.

Lista pozycji (`tuple[X, ...]`) ma numer w kluczu, a pojedyncza dataklasa nie ma go wcale.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from eliczydlo.moduly.rdzen.dane_osoby import Adres, AdresZagraniczny, ZapiszOsobe
from eliczydlo.operacje import cli
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.operacje.wejscie_danych import na_teksty, z_tekstow
from eliczydlo.silnik.odmowa import OpisOdmowy

OSOBA = REJESTR.operacja("rdzen.osoba_zapisz")
BAZA = (
    ("imie", "Anna"),
    ("nazwisko", "Testowa"),
    ("rola", "OSOBA_WSPOLPRACUJACA"),
    ("data_urodzenia", "1980-03-10"),
    ("kobieta", "tak"),
)
ADRES = (
    ("adres.miejscowosc", "Przykładowo"),
    ("adres.ulica", "Ulica Testowa"),
    ("adres.nr_domu", "1"),
    ("adres.kod_pocztowy", "00-001"),
)


def _teksty(*dodatkowe: tuple[str, str]) -> dict[str, str]:
    return dict(BAZA + ADRES + dodatkowe)


def _kody(wynik: object) -> list[tuple[str, str | None]]:
    assert isinstance(wynik, tuple)
    odmowy: tuple[OpisOdmowy, ...] = wynik
    return [(odmowa.kod, odmowa.pole) for odmowa in odmowy]


def test_adres_z_kluczami_pol_daje_dataklase() -> None:
    wynik = z_tekstow(OSOBA, _teksty(), {})
    assert isinstance(wynik, ZapiszOsobe)
    assert wynik.adres == Adres(
        wojewodztwo=None,
        powiat=None,
        gmina=None,
        miejscowosc="Przykładowo",
        ulica="Ulica Testowa",
        nr_domu="1",
        nr_lokalu=None,
        kod_pocztowy="00-001",
    )
    assert wynik.adres_zagraniczny is None


def test_adres_zagraniczny_z_kluczami_pol() -> None:
    wynik = z_tekstow(OSOBA, _teksty(("adres_zagraniczny.ulica", "Ulica Testowa"), ("adres_zagraniczny.numer", "7")), {})
    assert isinstance(wynik, ZapiszOsobe)
    assert wynik.adres_zagraniczny == AdresZagraniczny(miejscowosc=None, kod=None, ulica="Ulica Testowa", numer="7")


def test_adres_bez_zadnego_klucza_to_brak_pola() -> None:
    assert _kody(z_tekstow(OSOBA, dict(BAZA), {})) == [("operacje.brak_pola", "adres")]


def test_goly_klucz_adres_to_nieznane_pole() -> None:
    assert _kody(z_tekstow(OSOBA, _teksty(("adres", "Ulica Testowa")), {})) == [("operacje.nieznane_pole", "adres")]


def test_nieznane_podpole_adresu_to_nieznane_pole() -> None:
    assert _kody(z_tekstow(OSOBA, _teksty(("adres.kraj", "PL")), {})) == [
        ("operacje.nieznane_pole", "adres.kraj"),
    ]


def test_zapis_pol_wraca_do_tej_samej_dataklasy() -> None:
    # Strona i zdalne wejście zapisują pola tą samą funkcją, więc para kluczy musi dać tę samą osobę
    wynik = z_tekstow(OSOBA, _teksty(), {})
    assert isinstance(wynik, ZapiszOsobe)
    tekstowo = dict(na_teksty(OSOBA, wynik))
    assert tekstowo["adres.ulica"] == "Ulica Testowa"
    assert "adres" not in tekstowo
    assert z_tekstow(OSOBA, tekstowo, {}) == wynik


def test_cli_przyjmuje_opcje_pola_adresu() -> None:
    ns = cli.zbuduj_parser(REJESTR).parse_args(
        ["rdzen", "osoba-zapisz", "--config", "firma/config.toml", "--adres.ulica", "Ulica Testowa"]
    )
    assert dict(cli._zbierz_pola(ns, OSOBA).teksty) == {"adres.ulica": "Ulica Testowa"}


@dataclass(frozen=True, slots=True)
class _AdresProbny:
    ulica: str | None
    miejscowosc: str | None


@dataclass(frozen=True, slots=True)
class _OsobaProbna:
    imie: str
    adres: _AdresProbny


def _wykonaj_probna(k: object, d: _OsobaProbna) -> int:
    return 1


def test_pojedyncza_dataklasa_bez_pola_wejscia_to_blad_deklaracji() -> None:
    # Pole adresu bez PoleWejscia dla miejscowości zatrzymuje się przy budowie, a nie przy wpisie użytkownika
    with pytest.raises(ValueError, match="miejscowosc"):
        Operacja(
            klucz="rdzen.osoba_probna",
            nazwa="Osoba próbna",
            opis="Operacja testowa.",
            skutek=Skutek.ZAPIS,
            polecenie=_OsobaProbna,
            wykonaj=_wykonaj_probna,
            pola=(
                PoleWejscia("imie", "Imię"),
                PoleWejscia("adres", "Adres", pozycje=(PoleWejscia("ulica", "Ulica", nieobowiazkowe=True),)),
            ),
            wynik=WynikKarta(zdanie=lambda _: "ok"),
        )
