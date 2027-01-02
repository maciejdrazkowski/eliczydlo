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
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import (
    ustaw_wspolnikow,
    wspolnicy,
    zamknij_okno_wspolnika,
    zapisz_osobe,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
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


SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.ZWOLNIONY,
)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
PESEL_ANNY = "85030700009"
PESEL_BEATY = "44051401458"


def _odswiez(k: Kontekst) -> Kontekst:
    # Firma wczytuje wspólników z bazy, tak jak przy każdym poleceniu programu.
    wiersze = k.conn.execute(
        'SELECT id, nazwa, udzial_licznik, udzial_mianownik, forma, od, "do" FROM wspolnik ORDER BY id'
    ).fetchall()
    wspolnicy_firmy = tuple(
        Wspolnik(
            id=str(wid),
            nazwa=nazwa,
            udzial_licznik=licznik,
            udzial_mianownik=mianownik,
            opodatkowanie=Opodatkowanie[forma],
            okno=Okno(date.fromisoformat(od), None if do is None else date.fromisoformat(do)),
        )
        for wid, nazwa, licznik, mianownik, forma, od, do in wiersze
    )
    return replace(k, firma=replace(k.firma, wspolnicy=wspolnicy_firmy))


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


# Decyzja PSI wszczęta i wydana w 2027 r. bez dnia startu pomocy nie zapisuje się: nowe zasady liczyłyby zwolnienie od startu.
def test_zapis_psi_wszczetej_od_2027_bez_startu_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_inwestycje(
            k,
            podstawa=PodstawaZwolnienia.PSI,
            numer="PSI-1/2027",
            dzien_wszczecia=date(2027, 1, 4),
            dzien_wydania=date(2027, 3, 10),
            dzien_konca=date(2045, 12, 31),
            rodzaj_pomocy=RodzajPomocy.INWESTYCJA,
            dzien_startu_pomocy=None,
            max_pomoc=Decimal("100000"),
        )
    assert blad.value.kod == "pit.psi_brak_startu"
    assert blad.value.pole == "dzien_startu_pomocy"


# Decyzja PSI wszczęta w 2026 r., a wydana w 2027 r., zostaje przy dawnym brzmieniu (art. 26 ust. 3 DU/2026/1542),
# więc dzień startu nie jest wymagany i zapis przechodzi.
def test_zapis_psi_wszczetej_w_2026_bez_startu_przechodzi(k: Kontekst) -> None:
    inwestycja_id = usluga.dodaj_inwestycje(
        k,
        podstawa=PodstawaZwolnienia.PSI,
        numer="PSI-2/2026",
        dzien_wszczecia=date(2026, 11, 1),
        dzien_wydania=date(2027, 3, 10),
        dzien_konca=date(2037, 12, 31),
        rodzaj_pomocy=RodzajPomocy.INWESTYCJA,
        dzien_startu_pomocy=None,
        max_pomoc=Decimal("100000"),
    )
    assert inwestycja_id > 0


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
# Przypadek z uwagi r033 W2 i r034 W3: wspólnik B odszedł 30.06.2026. Jego zwolnienie za 2026 liczy się z cech na dzień
# członkostwa, a nie na 31.12, i bierze jego udział 1/2 w kwotach firmy z lutego i marca (10 000 i 4 000 zł na miesiąc).
def _spolka_b_odszedl(k: Kontekst, ostatni_dzien_b: date) -> tuple[Kontekst, str]:
    # Spółka cywilna z dwoma wspólnikami po 1/2 od 2026 r.; wspólnik B ma koniec okna na podany dzień.
    spolka = replace(
        k,
        firma=Firma(
            id="spolka-testowa",
            nazwa="Spółka testowa",
            okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CYWILNA),),
        ),
    )
    anna = zapisz_osobe(spolka, _osoba("Anna", PESEL_ANNY))
    beata = zapisz_osobe(spolka, _osoba("Beata", PESEL_BEATY))
    ustaw_wspolnikow(
        spolka,
        UstawWspolnikow(
            od=date(2026, 1, 1),
            wspolnicy=(
                UdzialWspolnika(osoba_id=anna, licznik=1, mianownik=2, forma=Opodatkowanie.SKALA),
                UdzialWspolnika(osoba_id=beata, licznik=1, mianownik=2, forma=Opodatkowanie.SKALA),
            ),
        ),
    )
    spolka = _odswiez(spolka)
    id_beaty = next(w.id for w in wspolnicy(spolka, date(2026, 12, 31)) if w.osoba_id == beata)
    zamknij_okno_wspolnika(spolka, id_beaty, ostatni_dzien_b)
    return _odswiez(spolka), id_beaty


def test_wspolnik_ktory_odszedl_w_roku_dostaje_zwolnienie(k: Kontekst) -> None:
    spolka, id_beaty = _spolka_b_odszedl(k, date(2026, 6, 30))
    inwestycja_id = _sse_2026(spolka)
    _wpisz_luty_i_marzec(spolka, inwestycja_id)
    usluga.zapisz_pomoc(spolka, inwestycja_id, 2026, Decimal("50000"))
    wynik = usluga.dochod_zwolniony_inwestycje(spolka, Okres.rok(2026), id_beaty)
    assert wynik == (
        DochodZwolniony(
            podstawa=PodstawaZwolnienia.SSE,
            przychod=Decimal("10000"),
            koszty=Decimal("4000"),
            dochod=Decimal("6000"),
        ),
    )


# Przypadek z uwagi r034 W3: wspólnik odszedł 15.06, więc czerwiec liczy się z okna, które obejmuje jego początek (1/2),
# a lipiec jest już poza oknem (0/1). Przed poprawką czerwiec dostawał 0/1.
def test_udzial_miesiaca_gdy_wspolnik_odszedl_w_polowie_miesiaca(k: Kontekst) -> None:
    spolka, id_beaty = _spolka_b_odszedl(k, date(2026, 6, 15))
    udzial = usluga._udzial_na(spolka, id_beaty, 2026)
    assert udzial(date(2026, 6, 30)) == (1, 2)
    assert udzial(date(2026, 7, 31)) == (0, 1)


def _osoba(imie: str, pesel: str) -> ZapiszOsobe:
    return ZapiszOsobe(
        id=None,
        imie=imie,
        nazwisko="Testowa",
        pesel=pesel,
        data_urodzenia=None,
        kobieta=None,
        nip=None,
        rola=Rola.WSPOLNIK,
        adres=BRAK_ADRESU,
        kod_urzedu_skarbowego=None,
    )


def test_drugie_cofniecie_kwoty_odmawia(k: Kontekst) -> None:
    inwestycja_id = _sse_2026(k)
    luty, _ = _wpisz_luty_i_marzec(k, inwestycja_id)
    usluga.cofnij_kwoty_inwestycji(k, luty, "Zły wpis.")
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_kwoty_inwestycji(k, luty, "Jeszcze raz.")
    assert blad.value.kod == "pit.inwestycja_brak_wpisu"
