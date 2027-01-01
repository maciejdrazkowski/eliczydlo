"""Operacje zakresu PROGRAM i FIRMA: CLI bez configu, odmowa operacji firmy bez firmy, osobny proces na stronie.

Operacje są próbne i zapisują wywołania w `_SLAD`. Baza firmy nie powstaje, więc test sprawdza też,
że katalog danych zostaje pusty.
"""

from __future__ import annotations

import types
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.operacje import cli
from eliczydlo.operacje.deklaracja import KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, StanWykonania, WynikKarta, Zakres
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.operacje.wykonanie import przygotuj, wykonaj, zlec
from eliczydlo.operacje.wykonanie import Zlecenie
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import sciezka_starej

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
ID = "0123456789abcdef0123456789abcdef"
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
WYKONAWCA_STRONY = Wykonawca(osoba="Test", wejscie=Wejscie.STRONA)

# Wywołania funkcji próbnych w kolejności. Każdy test zaczyna od pustego śladu.
_SLAD: list[object] = []


@pytest.fixture(autouse=True)
def _pusty_slad() -> None:
    _SLAD.clear()


@dataclass(frozen=True, slots=True)
class Zaloz:
    nazwa: str


@dataclass(frozen=True, slots=True)
class Rachunek:
    nazwa: str


def _zaloz(k: KontekstProgramu, d: Zaloz) -> str:
    _SLAD.append(k)
    return f"Założono {d.nazwa}."


def _zaloz_po_potwierdzeniu(k: KontekstProgramu, d: Zaloz) -> str:
    _SLAD.append(k)
    return f"Założono {d.nazwa} po potwierdzeniu."


def _podglad_zalozenia(k: KontekstProgramu, d: Zaloz) -> str:
    return f"Założenie {d.nazwa}"


def _rachunek(k: Kontekst, d: Rachunek) -> str:
    _SLAD.append(k)
    return f"Dodano {d.nazwa}."


PROGRAM_ZALOZ = Operacja(
    klucz="rdzen.zaloz",
    nazwa="Załóż",
    opis="Zakłada firmę bez otwartej bazy.",
    skutek=Skutek.ZAPIS,
    polecenie=Zaloz,
    wykonaj=_zaloz,
    pola=(PoleWejscia("nazwa", "Nazwa firmy"),),
    wynik=WynikKarta(zdanie=lambda w: w),
    cofniecie="Firmę usuwa się ręcznie z katalogu danych.",
    zakres=Zakres.PROGRAM,
)

PROGRAM_Z_POTWIERDZENIEM = Operacja(
    klucz="rdzen.zaloz_potw",
    nazwa="Załóż po potwierdzeniu",
    opis="Zakłada firmę po potwierdzeniu podglądu.",
    skutek=Skutek.ZAPIS,
    polecenie=Zaloz,
    wykonaj=_zaloz_po_potwierdzeniu,
    pola=(PoleWejscia("nazwa", "Nazwa firmy"),),
    wynik=WynikKarta(zdanie=lambda w: w),
    cofniecie="Firmę usuwa się ręcznie z katalogu danych.",
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad_zalozenia,
        pytanie=lambda p: f"Potwierdzić: {p}?",
        dane=(),
        przycisk="Załóż",
    ),
    zakres=Zakres.PROGRAM,
)

PROGRAM_OSOBNY = Operacja(
    klucz="rdzen.zaloz_osobno",
    nazwa="Załóż w osobnym procesie",
    opis="Zakłada firmę w osobnym procesie programu.",
    skutek=Skutek.ZAPIS,
    polecenie=Zaloz,
    wykonaj=_zaloz,
    pola=(PoleWejscia("nazwa", "Nazwa firmy"),),
    wynik=WynikKarta(zdanie=lambda w: w),
    cofniecie="Firmę usuwa się ręcznie z katalogu danych.",
    zakres=Zakres.PROGRAM,
    osobny_proces=True,
)

FIRMOWA = Operacja(
    klucz="rdzen.rachunek",
    nazwa="Dodaj rachunek",
    opis="Dodaje rachunek do firmy.",
    skutek=Skutek.ZAPIS,
    polecenie=Rachunek,
    wykonaj=_rachunek,
    pola=(PoleWejscia("nazwa", "Nazwa rachunku"),),
    wynik=WynikKarta(zdanie=lambda w: w),
    cofniecie="Rachunek usuwa się w kartotece.",
)


def _sr(tmp_path: Path) -> Srodowisko:
    modul = types.ModuleType("rdzen")
    setattr(modul, "OPERACJE", (PROGRAM_ZALOZ, PROGRAM_Z_POTWIERDZENIEM, PROGRAM_OSOBNY, FIRMOWA))
    return Srodowisko(
        rejestr=Rejestr(moduly=(modul,)),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: Porty.zabronione(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=sciezka_starej,
    )


def test_program_przez_cli_bez_configu_wykonuje_sie(tmp_path: Path) -> None:
    kod = cli.main(["rdzen", "zaloz", "--nazwa", "Firma testowa"], _sr(tmp_path))

    assert kod == cli.KOD_OK
    assert len(_SLAD) == 1
    k = _SLAD[0]
    assert isinstance(k, KontekstProgramu)
    assert k.config is None
    # Operacja programu nie otwiera bazy firmy, więc w katalogu danych nic nie powstaje
    assert list(tmp_path.iterdir()) == []


def test_program_z_potwierdzeniem_dostaje_potwierdzony_podglad(tmp_path: Path) -> None:
    sr = _sr(tmp_path)
    dane = Zaloz(nazwa="Firma testowa")
    przyg = przygotuj(sr, None, WYKONAWCA, PROGRAM_Z_POTWIERDZENIEM, dane)

    wynik = wykonaj(
        sr,
        Zlecenie(config=None, wykonawca=WYKONAWCA, op=PROGRAM_Z_POTWIERDZENIEM, dane=dane, id_polecenia=ID, skrot=przyg.skrot),
    )

    assert wynik.stan is StanWykonania.WYKONANE
    assert wynik.wynik == "Założono Firma testowa po potwierdzeniu."
    assert len(_SLAD) == 1
    assert isinstance(_SLAD[0], KontekstProgramu)
    assert _SLAD[0].potwierdzony_podglad == potwierdzenie.skrot(przyg.podglad)


def test_program_z_nieaktualnym_skrotem_to_odmowa_bez_wykonania(tmp_path: Path) -> None:
    sr = _sr(tmp_path)
    dane = Zaloz(nazwa="Firma testowa")

    wynik = wykonaj(
        sr,
        Zlecenie(
            config=None,
            wykonawca=WYKONAWCA,
            op=PROGRAM_Z_POTWIERDZENIEM,
            dane=dane,
            id_polecenia=ID,
            skrot="0000000000000000",
        ),
    )

    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "potwierdzenie.nieaktualne"
    assert _SLAD == []


def _podglad_z_odmowa(k: KontekstProgramu, d: Zaloz) -> str:
    raise Odmowa(kod="test.podglad_odmowa", komunikat="Nie da się.", co_dalej="Popraw dane.")


PROGRAM_Z_ODMOWA_PODGLADU = replace(
    PROGRAM_Z_POTWIERDZENIEM,
    klucz="rdzen.zaloz_odmowa",
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad_z_odmowa, pytanie=lambda p: "Potwierdzić?", dane=(), przycisk="Załóż"
    ),
)


def test_program_z_odmowa_podgladu_nie_wykonuje_sie(tmp_path: Path) -> None:
    # Bez podglądu nie ma czego potwierdzić, więc odmowa podglądu idzie przed funkcją operacji
    wynik = wykonaj(
        _sr(tmp_path),
        Zlecenie(
            config=None,
            wykonawca=WYKONAWCA,
            op=PROGRAM_Z_ODMOWA_PODGLADU,
            dane=Zaloz(nazwa="Firma testowa"),
            id_polecenia=ID,
            skrot="0000000000000000",
        ),
    )

    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "test.podglad_odmowa"
    assert _SLAD == []


def test_firma_bez_configu_w_wykonaj_to_odmowa_bez_wywolania(tmp_path: Path) -> None:
    sr = _sr(tmp_path)

    wynik = wykonaj(
        sr,
        Zlecenie(config=None, wykonawca=WYKONAWCA, op=FIRMOWA, dane=Rachunek(nazwa="Konto"), id_polecenia=ID),
    )

    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "operacje.bez_firmy"
    assert _SLAD == []
    assert list(tmp_path.iterdir()) == []


def test_firma_bez_configu_w_cli_to_skladnia(tmp_path: Path) -> None:
    kod = cli.main(["rdzen", "rachunek", "--nazwa", "Konto"], _sr(tmp_path))

    assert kod == cli.KOD_SKLADNIA
    assert _SLAD == []


def test_program_wysylany_przez_strone_z_osobnym_procesem_to_odmowa(tmp_path: Path) -> None:
    sr = _sr(tmp_path)
    dane = Zaloz(nazwa="Firma testowa")

    odmowa = wykonaj(
        sr,
        Zlecenie(config=None, wykonawca=WYKONAWCA_STRONY, op=PROGRAM_OSOBNY, dane=dane, id_polecenia=ID),
    )
    wykonana = wykonaj(
        sr,
        Zlecenie(config=None, wykonawca=WYKONAWCA, op=PROGRAM_OSOBNY, dane=dane, id_polecenia=ID),
    )

    assert odmowa.stan is StanWykonania.ODMOWA
    assert odmowa.odmowa is not None
    assert odmowa.odmowa.kod == "operacje.osobny_proces"
    assert wykonana.stan is StanWykonania.WYKONANE
    assert len(_SLAD) == 1


def test_program_w_kolejce_to_blad_programu(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        zlec(
            _sr(tmp_path),
            Zlecenie(config=None, wykonawca=WYKONAWCA, op=PROGRAM_ZALOZ, dane=Zaloz(nazwa="Firma testowa"), id_polecenia=ID),
        )
