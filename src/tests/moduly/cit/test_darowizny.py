"""Darowizny CIT: przykłady DA-01 do DA-08, DU-01, DU-02 i OT-01 do OT-04 z kroku N09-2-14 oraz przypadki art. 18 ust. 1k i 1ca.

Oczekiwane wartości są przepisane z przykładów (`N09-cit-2z4.przyklady.md`), bez poprawek.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.cit import usluga_darowizny as usluga
from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.cit.dane_darowizny import (
    CelDarowizny,
    CofnijDarowizne,
    DaneDarowizn,
    DaneDarowiznOtrzymanych,
    Darowizna,
    DarowiznaOtrzymana,
    DodajDarowizne,
    KierunekDarowizny,
    RodzajDarowizny,
)
from eliczydlo.moduly.cit.reguly_darowizny import WYBOR_DAROWIZN, WYBOR_DAROWIZN_OTRZYMANYCH
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Kwota
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
_NA_DZIEN = date(2026, 12, 31)
_DOCHOD_100_000 = Decimal("100000")
PRZEPISY = wczytaj_przepisy()


def _licz(wybor, dane):  # type: ignore[no-untyped-def]
    return policz(wybor, dane, cechy=SPOLKA_CIT, na_dzien=_NA_DZIEN, przepisy=PRZEPISY)


def _dar(
    cel: CelDarowizny,
    kwota: str,
    udokumentowana: bool = True,
    wykluczony: bool = False,
    w_kosztach: bool = False,
    rodzaj: RodzajDarowizny | None = None,
    rzecz: bool | None = None,
) -> Darowizna:
    return Darowizna(cel, Decimal(kwota), udokumentowana, wykluczony, w_kosztach, rodzaj, rzecz)


def _odliczenie(wynik) -> Decimal:  # type: ignore[no-untyped-def]
    return wynik.kwota("odliczenie_darowizn").wartosc


# DA-01 do DA-08: odliczenie darowizn przekazanych w limicie 10 % dochodu.
def test_da_01_pozytek_ponizej_limitu_w_calosci() -> None:
    wynik = _licz(WYBOR_DAROWIZN, DaneDarowizn((_dar(CelDarowizny.POZYTEK_PUBLICZNY, "6000"),), _DOCHOD_100_000))
    assert wynik.kwota("darowizny.POZYTEK_PUBLICZNY").wartosc == Decimal("6000.00")


@pytest.mark.parametrize(
    ("kwota", "oczekiwana"),
    [
        pytest.param("9999", "9999.00", id="DA-02a"),
        pytest.param("10000", "10000.00", id="DA-02b"),
        pytest.param("10001", "10000.00", id="DA-02c"),
    ],
)
def test_da_02_pozytek_na_progu_limitu(kwota: str, oczekiwana: str) -> None:
    wynik = _licz(WYBOR_DAROWIZN, DaneDarowizn((_dar(CelDarowizny.POZYTEK_PUBLICZNY, kwota),), _DOCHOD_100_000))
    assert wynik.kwota("darowizny.POZYTEK_PUBLICZNY").wartosc == Decimal(oczekiwana)


def test_da_03_cele_razem_nie_ponad_limit() -> None:
    wynik = _licz(
        WYBOR_DAROWIZN,
        DaneDarowizn(
            (_dar(CelDarowizny.POZYTEK_PUBLICZNY, "6000"), _dar(CelDarowizny.KULT_RELIGIJNY, "5000")),
            _DOCHOD_100_000,
        ),
    )
    assert wynik.kwota("darowizny.POZYTEK_PUBLICZNY").wartosc == Decimal("6000.00")
    assert wynik.kwota("darowizny.KULT_RELIGIJNY").wartosc == Decimal("4000.00")
    assert _odliczenie(wynik) == Decimal("10000.00")


def test_da_04_szkola_rzecz_kompletna() -> None:
    wynik = _licz(
        WYBOR_DAROWIZN,
        DaneDarowizn(
            (_dar(CelDarowizny.KSZTALCENIE_ZAWODOWE, "3000", rodzaj=RodzajDarowizny.RZECZ, rzecz=True),),
            _DOCHOD_100_000,
        ),
    )
    assert wynik.kwota("darowizny.KSZTALCENIE_ZAWODOWE").wartosc == Decimal("3000.00")


def test_da_05_szkola_rzecz_bez_odpowiedzi_o_stanie_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(
            WYBOR_DAROWIZN,
            DaneDarowizn(
                (_dar(CelDarowizny.KSZTALCENIE_ZAWODOWE, "3000", rodzaj=RodzajDarowizny.RZECZ, rzecz=None),),
                _DOCHOD_100_000,
            ),
        )
    assert blad.value.kod == "cit.darowizna_rzecz"
    assert blad.value.pole == "rzecz_kompletna_do_12_lat"


def test_da_06_pominiete_darowizny_daja_zero() -> None:
    wynik = _licz(
        WYBOR_DAROWIZN,
        DaneDarowizn(
            (
                _dar(CelDarowizny.POZYTEK_PUBLICZNY, "2000", udokumentowana=False),
                _dar(CelDarowizny.POZYTEK_PUBLICZNY, "500", wykluczony=True),
                _dar(CelDarowizny.KSZTALCENIE_ZAWODOWE, "300", rodzaj=RodzajDarowizny.RZECZ, rzecz=False),
            ),
            _DOCHOD_100_000,
        ),
    )
    assert _odliczenie(wynik) == Decimal("0.00")


def test_da_07_kult_ponad_limit_obcieto_do_limitu() -> None:
    wynik = _licz(WYBOR_DAROWIZN, DaneDarowizn((_dar(CelDarowizny.KULT_RELIGIJNY, "12000"),), _DOCHOD_100_000))
    assert wynik.kwota("darowizny.KULT_RELIGIJNY").wartosc == Decimal("10000.00")


@pytest.mark.parametrize(
    ("dochod", "limit", "odliczenie"),
    [
        pytest.param("100.04", "10.00", "10.00", id="DA-08a"),
        pytest.param("100.05", "10.01", "10.01", id="DA-08b"),
    ],
)
def test_da_08_limit_zaokraglony_do_grosza_od_polowy(dochod: str, limit: str, odliczenie: str) -> None:
    wynik = _licz(
        WYBOR_DAROWIZN,
        DaneDarowizn((_dar(CelDarowizny.POZYTEK_PUBLICZNY, "100"),), Decimal(dochod)),
    )
    assert wynik.kwota("limit_celu").wartosc == Decimal(limit)
    assert wynik.kwota("darowizny.POZYTEK_PUBLICZNY").wartosc == Decimal(odliczenie)


def test_du_02_bez_wpisow_daje_zero() -> None:
    wynik = _licz(WYBOR_DAROWIZN, DaneDarowizn((), _DOCHOD_100_000))
    assert _odliczenie(wynik) == Decimal("0")


# Art. 18 ust. 1k: wyłączenie zaliczonej do kosztów dotyczy tylko darowizn na pożytek publiczny (ust. 1 pkt 1).
def test_1k_pozytek_zaliczony_do_kosztow_nie_jest_odliczany() -> None:
    wynik = _licz(
        WYBOR_DAROWIZN,
        DaneDarowizn((_dar(CelDarowizny.POZYTEK_PUBLICZNY, "1000", w_kosztach=True),), _DOCHOD_100_000),
    )
    assert wynik.kwota("darowizny.POZYTEK_PUBLICZNY").wartosc == Decimal("0.00")


def test_1k_kult_zaliczony_do_kosztow_nadal_odliczony() -> None:
    wynik = _licz(
        WYBOR_DAROWIZN,
        DaneDarowizn((_dar(CelDarowizny.KULT_RELIGIJNY, "3000", w_kosztach=True),), _DOCHOD_100_000),
    )
    assert wynik.kwota("darowizny.KULT_RELIGIJNY").wartosc == Decimal("3000.00")


# Art. 18 ust. 1ca: odliczenie dla szkoły tylko za materiały dydaktyczne lub środki trwałe.
def test_1ca_szkola_gotowka_bez_odliczenia() -> None:
    wynik = _licz(
        WYBOR_DAROWIZN,
        DaneDarowizn((_dar(CelDarowizny.KSZTALCENIE_ZAWODOWE, "3000", rodzaj=RodzajDarowizny.GOTOWKA),), _DOCHOD_100_000),
    )
    assert wynik.kwota("darowizny.KSZTALCENIE_ZAWODOWE").wartosc == Decimal("0.00")


def test_1ca_szkola_rzecz_niekompletna_bez_odliczenia() -> None:
    wynik = _licz(
        WYBOR_DAROWIZN,
        DaneDarowizn(
            (_dar(CelDarowizny.KSZTALCENIE_ZAWODOWE, "3000", rodzaj=RodzajDarowizny.RZECZ, rzecz=False),),
            _DOCHOD_100_000,
        ),
    )
    assert wynik.kwota("darowizny.KSZTALCENIE_ZAWODOWE").wartosc == Decimal("0.00")


def test_1ca_szkola_bez_rodzaju_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(
            WYBOR_DAROWIZN,
            DaneDarowizn((_dar(CelDarowizny.KSZTALCENIE_ZAWODOWE, "3000", rodzaj=None),), _DOCHOD_100_000),
        )
    assert blad.value.kod == "cit.darowizna_rodzaj"
    assert blad.value.pole == "rodzaj_darowizny"


# OT-01 do OT-04: darowizny otrzymane, wyszczególnienie darczyńców i publikacja.
@pytest.mark.parametrize(
    ("kwota", "wyszczegolniony"),
    [
        pytest.param("14999", False, id="OT-01a"),
        pytest.param("15000", False, id="OT-01b"),
        pytest.param("15001", True, id="OT-01c"),
    ],
)
def test_ot_01_jedna_kwota_od_osoby_prawnej(kwota: str, wyszczegolniony: bool) -> None:
    wynik = _licz(
        WYBOR_DAROWIZN_OTRZYMANYCH,
        DaneDarowiznOtrzymanych((DarowiznaOtrzymana("Fundacja", True, Decimal(kwota)),), _DOCHOD_100_000),
    )
    assert ("darczynca.0" in {u.klucz for u in wynik.ustalenia}) is wyszczegolniony


@pytest.mark.parametrize(
    ("suma", "wyszczegolniony"),
    [
        pytest.param("34999", False, id="OT-02a"),
        pytest.param("35000", False, id="OT-02b"),
        pytest.param("35001", True, id="OT-02c"),
    ],
)
def test_ot_02_suma_roku_od_jednego_darczyncy(suma: str, wyszczegolniony: bool) -> None:
    wplaty: list[DarowiznaOtrzymana] = []
    pozostalo = Decimal(suma)
    while pozostalo > 0:
        czesc = min(pozostalo, Decimal("15000"))
        wplaty.append(DarowiznaOtrzymana("Spółka", True, czesc))
        pozostalo -= czesc
    wynik = _licz(WYBOR_DAROWIZN_OTRZYMANYCH, DaneDarowiznOtrzymanych(tuple(wplaty), _DOCHOD_100_000))
    assert ("darczynca.0" in {u.klucz for u in wynik.ustalenia}) is wyszczegolniony


@pytest.mark.parametrize(
    ("dochod", "publikacja"),
    [
        pytest.param("19999", False, id="OT-03a"),
        pytest.param("20000", False, id="OT-03b"),
        pytest.param("20001", True, id="OT-03c"),
    ],
)
def test_ot_03_publikacja_powyzej_dochodu(dochod: str, publikacja: bool) -> None:
    wynik = _licz(
        WYBOR_DAROWIZN_OTRZYMANYCH,
        DaneDarowiznOtrzymanych((DarowiznaOtrzymana("Spółka", True, Decimal("100")),), Decimal(dochod)),
    )
    assert wynik.ustalenie("publikacja").wartosc is publikacja


def test_ot_04_osoba_fizyczna_nie_jest_wyszczegolniana() -> None:
    wynik = _licz(
        WYBOR_DAROWIZN_OTRZYMANYCH,
        DaneDarowiznOtrzymanych((DarowiznaOtrzymana("Jan Kowalski", False, Decimal("40000")),), _DOCHOD_100_000),
    )
    assert "darczynca.0" not in {u.klucz for u in wynik.ustalenia}


# Usługa na bazie z migracjami. Rok 2026 jest otwarty i ma odpowiedzi, a zegar stoi na 30.04.2027.
@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "darowizny.sqlite")
    yield polaczenie
    polaczenie.close()


def _otworz(k: Kontekst, nazwa: str, od: date, do: date) -> None:
    ksiegi_usluga.otworz_okres(k, OtworzOkres(nazwa, od, do, RodzajOkresu.ZWYKLY, None, None))


def _opisz(k: Kontekst, rok: date) -> None:
    usluga_rok.opisz_rok(
        k,
        OpiszRok(
            rok=rok,
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=1,
        ),
    )


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-darowizny",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=PRZEPISY,
        zegar=Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)),
    )
    _otworz(kontekst, "2026", date(2026, 1, 1), date(2026, 12, 31))
    _opisz(kontekst, date(2026, 6, 1))
    return kontekst


def _przekazana(**zmiany: object) -> DodajDarowizne:
    baza = DodajDarowizne(
        cel=CelDarowizny.POZYTEK_PUBLICZNY,
        data=date(2026, 6, 30),
        kwota=Decimal("6000"),
        obdarowany="Fundacja testowa",
        identyfikator="1234567890",
        adres="ul. Testowa 1, Warszawa",
        udokumentowana=True,
        obdarowany_wykluczony=False,
        zaliczona_do_kosztow=False,
        rodzaj_darowizny=None,
        rzecz_kompletna_do_12_lat=None,
    )
    return replace(baza, **zmiany)


def _odmowa_kod(k: Kontekst, funkcja, polecenie) -> str:  # type: ignore[no-untyped-def]
    with pytest.raises(Odmowa) as blad:
        funkcja(k, polecenie)
    return blad.value.kod


def _dochod(wartosc: str) -> Kwota:
    return Kwota("dochod_laczny", "Dochód łączny", Decimal(wartosc), Jednostka.ZL, "test", (), (), None)


def test_du_01_kwota_zero_to_odmowa(k: Kontekst) -> None:
    assert _odmowa_kod(k, usluga.dodaj_darowizne, _przekazana(kwota=Decimal("0"))) == "cit.darowizna_kwota"


def test_1ca_zapis_szkoly_bez_rodzaju_to_odmowa(k: Kontekst) -> None:
    polecenie = _przekazana(cel=CelDarowizny.KSZTALCENIE_ZAWODOWE, kwota=Decimal("3000"))
    assert _odmowa_kod(k, usluga.dodaj_darowizne, polecenie) == "cit.darowizna_rodzaj"


def test_1ca_zapis_rzeczy_bez_odpowiedzi_o_stanie_to_odmowa(k: Kontekst) -> None:
    polecenie = _przekazana(
        cel=CelDarowizny.KSZTALCENIE_ZAWODOWE,
        kwota=Decimal("3000"),
        rodzaj_darowizny=RodzajDarowizny.RZECZ,
        rzecz_kompletna_do_12_lat=None,
    )
    assert _odmowa_kod(k, usluga.dodaj_darowizne, polecenie) == "cit.darowizna_rzecz"


def test_1ca_rodzaj_poza_szkola_to_odmowa(k: Kontekst) -> None:
    polecenie = _przekazana(rodzaj_darowizny=RodzajDarowizny.GOTOWKA)
    assert _odmowa_kod(k, usluga.dodaj_darowizne, polecenie) == "cit.darowizna_rodzaj"


def test_du_02_usluga_bez_wpisow_daje_zero(k: Kontekst) -> None:
    wynik = usluga.darowizny_roku(k, Okres.rok(2026), _dochod("100000"))
    assert _odliczenie(wynik) == Decimal("0")


def test_cofniecie_zdejmuje_darowizne_z_odliczenia(k: Kontekst) -> None:
    zapisana = usluga.dodaj_darowizne(k, _przekazana())
    assert zapisana.kierunek is KierunekDarowizny.PRZEKAZANA
    assert _odliczenie(usluga.darowizny_roku(k, Okres.rok(2026), _dochod("100000"))) == Decimal("6000.00")
    usluga.cofnij_darowizne(k, CofnijDarowizne(zapisana.id, "Pomyłka przy wpisie."))
    assert _odliczenie(usluga.darowizny_roku(k, Okres.rok(2026), _dochod("100000"))) == Decimal("0")
    assert _odmowa_kod(k, usluga.cofnij_darowizne, CofnijDarowizne(zapisana.id, "Drugi raz.")) == "cit.darowizna_nieznana"
