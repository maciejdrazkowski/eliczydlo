"""Usługa inwestycji zwolnionych: zapis decyzji, kwot i pomocy, cofnięcia i zwolnienie za rok na bazie SQLite."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_inwestycje as usluga
from eliczydlo.moduly.pit.dane_inwestycje import DochodZwolniony, KwotyMiesiaca, PodstawaZwolnienia, RodzajPomocy
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Przepisy
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "pit_inwestycje.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy)
    conn.close()


def _kwoty(przychod: str, koszty: str) -> KwotyMiesiaca:
    return KwotyMiesiaca(
        przychod=Decimal(przychod),
        koszty=Decimal(koszty),
        podatek_zwolniony=Decimal("0"),
        na_terenie_z_decyzji=True,
        obejscie_prawa=False,
    )


def _sse_2026(k: Kontekst) -> int:
    # Decyzja od 1.02 do 31.03.2026: zwolnione są tylko luty i marzec.
    return usluga.dodaj_inwestycje(
        k,
        podstawa=PodstawaZwolnienia.SSE,
        numer="SSE-1/2026",
        dzien_wszczecia=date(2026, 1, 10),
        dzien_wydania=date(2026, 2, 1),
        dzien_konca=date(2026, 3, 31),
        rodzaj_pomocy=RodzajPomocy.INWESTYCJA,
        dzien_startu_pomocy=None,
        max_pomoc=Decimal("1000000"),
    )


def _wpisz_luty_i_marzec(k: Kontekst, inwestycja_id: int) -> tuple[int, int]:
    luty = usluga.zapisz_kwoty_inwestycji(k, inwestycja_id, "2026-02", _kwoty("10000", "4000"))
    marzec = usluga.zapisz_kwoty_inwestycji(k, inwestycja_id, "2026-03", _kwoty("10000", "4000"))
    return luty, marzec


# Data decyzji musi iść po sobie: wszczęcie, wydanie, koniec.
def test_dodaj_z_zla_kolejnoscia_dat_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_inwestycje(
            k,
            podstawa=PodstawaZwolnienia.SSE,
            numer="SSE-2/2026",
            dzien_wszczecia=date(2026, 3, 1),
            dzien_wydania=date(2026, 2, 1),
            dzien_konca=date(2026, 3, 31),
            rodzaj_pomocy=RodzajPomocy.INWESTYCJA,
            dzien_startu_pomocy=None,
            max_pomoc=Decimal("1000"),
        )
    assert blad.value.kod == "pit.inwestycja_zle_daty"


# PSI wydana od 2027 r. bez dnia startu nie przechodzi zapisu.
def test_psi_od_2027_bez_startu_odmawia_przy_zapisie(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_inwestycje(
            k,
            podstawa=PodstawaZwolnienia.PSI,
            numer="PSI-1/2027",
            dzien_wszczecia=date(2026, 11, 1),
            dzien_wydania=date(2027, 3, 10),
            dzien_konca=date(2037, 12, 31),
            rodzaj_pomocy=RodzajPomocy.INWESTYCJA,
            dzien_startu_pomocy=None,
            max_pomoc=Decimal("1000"),
        )
    assert blad.value.kod == "pit.psi_brak_startu"


# Zwolnienie liczy się za pełne miesiące jednego roku, a okres od połowy miesiąca odmawia.
def test_okres_bez_pelnych_miesiecy_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dochod_zwolniony_inwestycje(k, Okres(date(2026, 1, 15), date(2026, 12, 31)), None)
    assert blad.value.kod == "pit.zwolnienie_czesc_miesiaca"
    assert blad.value.pole == "okres"


# Bez czynnej inwestycji nie ma wyboru reguły, więc wynik jest pusty.
def test_bez_inwestycji_pusta_krotka(k: Kontekst) -> None:
    assert usluga.dochod_zwolniony_inwestycje(k, Okres.rok(2026), None) == ()


# Luty i marzec dają 20000 zł przychodu, 8000 zł kosztów i 12000 zł dochodu zwolnionego przy pomocy 50000 zł.
def test_zwolnienie_za_rok_z_kwot_i_pomocy(k: Kontekst) -> None:
    inwestycja_id = _sse_2026(k)
    _wpisz_luty_i_marzec(k, inwestycja_id)
    usluga.zapisz_pomoc(k, inwestycja_id, 2026, Decimal("50000"))
    wynik = usluga.dochod_zwolniony_inwestycje(k, Okres.rok(2026), None)
    assert wynik == (
        DochodZwolniony(
            podstawa=PodstawaZwolnienia.SSE,
            przychod=Decimal("20000"),
            koszty=Decimal("8000"),
            dochod=Decimal("12000"),
        ),
    )


# Cofnięty miesiąc nadal należy do decyzji, więc brak jego kwot odmawia, a ponowny wpis przywraca wynik.
def test_cofniecie_kwot_zmienia_wynik(k: Kontekst) -> None:
    inwestycja_id = _sse_2026(k)
    luty, _ = _wpisz_luty_i_marzec(k, inwestycja_id)
    usluga.zapisz_pomoc(k, inwestycja_id, 2026, Decimal("50000"))
    usluga.cofnij_kwoty_inwestycji(k, luty, "Zły wpis.")
    with pytest.raises(Odmowa) as blad:
        usluga.dochod_zwolniony_inwestycje(k, Okres.rok(2026), None)
    assert blad.value.kod == "pit.zwolnienie_brak_kwot"
    usluga.zapisz_kwoty_inwestycji(k, inwestycja_id, "2026-02", _kwoty("10000", "4000"))
    assert usluga.dochod_zwolniony_inwestycje(k, Okres.rok(2026), None)[0].dochod == Decimal("12000")


# Jedna czynna kwota na miesiąc: drugi wpis za ten sam miesiąc odrzuca wyzwalacz bazy, a usługa zwraca odmowę.
def test_drugi_czynny_wpis_za_miesiac_odrzucony_przez_baze(k: Kontekst) -> None:
    inwestycja_id = _sse_2026(k)
    usluga.zapisz_kwoty_inwestycji(k, inwestycja_id, "2026-02", _kwoty("10000", "4000"))
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_kwoty_inwestycji(k, inwestycja_id, "2026-02", _kwoty("1", "1"))
    assert blad.value.kod == "baza.jest_czynny"


# Kwota nie może być ujemna, a odmowa wskazuje pole.
def test_ujemna_kwota_odmawia(k: Kontekst) -> None:
    inwestycja_id = _sse_2026(k)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_kwoty_inwestycji(k, inwestycja_id, "2026-02", _kwoty("-1", "4000"))
    assert blad.value.kod == "pit.ulga_kwota_ujemna"
    assert blad.value.pole == "przychod"


# SSE nie obowiązuje od 2027 r., więc inwestycja SSE nie wchodzi do zwolnienia tego roku.
def test_sse_nie_wchodzi_do_zwolnienia_2027(k: Kontekst) -> None:
    _sse_2026(k)
    assert usluga.dochod_zwolniony_inwestycje(k, Okres.rok(2027), None) == ()


# Wycofana inwestycja przestaje wchodzić do zwolnienia, a jej wpis zostaje w bazie.
def test_wycofana_inwestycja_nie_liczy_sie(k: Kontekst) -> None:
    inwestycja_id = _sse_2026(k)
    _wpisz_luty_i_marzec(k, inwestycja_id)
    usluga.zapisz_pomoc(k, inwestycja_id, 2026, Decimal("50000"))
    usluga.wycofaj_inwestycje(k, inwestycja_id)
    assert usluga.dochod_zwolniony_inwestycje(k, Okres.rok(2026), None) == ()


# Cofnięcie pomocy bez nowego wpisu znaczy brak pomocy, więc zwolnienie odmawia.
def test_cofniecie_pomocy_przywraca_odmowe_braku_pomocy(k: Kontekst) -> None:
    inwestycja_id = _sse_2026(k)
    _wpisz_luty_i_marzec(k, inwestycja_id)
    pomoc_id = usluga.zapisz_pomoc(k, inwestycja_id, 2026, Decimal("50000"))
    usluga.cofnij_pomoc(k, pomoc_id, "Zły rok pomocy.")
    with pytest.raises(Odmowa) as blad:
        usluga.dochod_zwolniony_inwestycje(k, Okres.rok(2026), None)
    assert blad.value.kod == "pit.zwolnienie_brak_pomocy"


# Cofnięcie tego samego wpisu drugi raz nie ma czego cofać.
def test_drugie_cofniecie_kwoty_odmawia(k: Kontekst) -> None:
    inwestycja_id = _sse_2026(k)
    luty, _ = _wpisz_luty_i_marzec(k, inwestycja_id)
    usluga.cofnij_kwoty_inwestycji(k, luty, "Zły wpis.")
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_kwoty_inwestycji(k, luty, "Jeszcze raz.")
    assert blad.value.kod == "pit.inwestycja_brak_wpisu"
