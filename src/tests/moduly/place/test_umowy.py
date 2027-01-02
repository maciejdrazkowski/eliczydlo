"""Umowy płacowe: przykłady 1-01 do 1-09 i 1-11, 1-14 do 1-16 z opisu kroku N06-place-3-1.

Oczekiwane wartości są przepisane z opisu, a nie liczone usługą. Przykłady 1-10, 1-12 i 1-13 sprawdza ekran
i kroki, które czytają umowy, więc tu ich nie ma. Osoby i firmy są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import fields, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from eliczydlo.moduly.place import baza_umowa
from eliczydlo.moduly.place import reguly_umowa
from eliczydlo.moduly.place.dane_umowa import (
    DodajUmowe,
    InnyTytul,
    Kup,
    RodzajUmowy,
    WarunkiUmowy,
    ZmienUmowe,
)
from eliczydlo.moduly.place.usluga_umowy import (
    dodaj_umowe,
    etaty,
    tytul_umowy,
    umowa,
    umowy,
    zgloszeni_miesiaca,
    zmien_umowe,
)
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
WSZYSTKIE_SKLADKI = (Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.WYPADKOWE, Skladka.CHOROBOWE, Skladka.ZDROWOTNE)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "umowy.sqlite")
    yield kontekst_testowy(polaczenie)
    polaczenie.close()


def _osoba(k: Kontekst, imie: str, data_urodzenia: date = date(1980, 1, 1), rola: Rola = Rola.PRACOWNIK) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowy",
            pesel=None,
            data_urodzenia=data_urodzenia,
            kobieta=False,
            nip=None,
            rola=rola,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _warunki(**zmiany: Any) -> dict[str, Any]:
    """Warunki umowy zlecenia bez składek i bez oświadczeń. Zmiany nadpisują pola."""
    domyslne: dict[str, Any] = {
        "wynagradzany": True,
        "kup": Kup.BRAK,
        "pit2": False,
        "pit2_platnikow": None,
        "wniosek_31c": False,
        "inny_tytul": None,
        "inny_tytul_data": None,
        "zarzad_inny_platnik": None,
        "wymiar_licznik": None,
        "wymiar_mianownik": None,
        "norma_dobowa": None,
        "dzielo_na_rzecz_pracodawcy": None,
        "zwolnienie_fp": None,
        "zwolnienie_fp_data": None,
        "naleznosc_umowy": None,
        "naleznosc_nieokreslona": False,
        "dzialalnosc_oswiadczenie_data": None,
        "skladki": (),
    }
    return {**domyslne, **zmiany}


def _umowa_dane(osoba_id: int, rodzaj: RodzajUmowy, od: date, do: date | None = None, **zmiany: Any) -> DodajUmowe:
    return DodajUmowe(
        osoba_id=osoba_id,
        rodzaj=rodzaj,
        kontrakt_menedzerski=False,
        od=od,
        do=do,
        **_warunki(**zmiany),
    )


def _zlecenie(osoba_id: int, od: date, do: date | None = None, **zmiany: Any) -> DodajUmowe:
    return _umowa_dane(osoba_id, RodzajUmowy.UMOWA_ZLECENIA, od, do, **zmiany)


def _praca(osoba_id: int, od: date, **zmiany: Any) -> DodajUmowe:
    domyslne: dict[str, Any] = {
        "kup": Kup.PODSTAWOWE,
        "wymiar_licznik": 1,
        "wymiar_mianownik": 1,
        "skladki": WSZYSTKIE_SKLADKI,
    }
    return _umowa_dane(osoba_id, RodzajUmowy.UMOWA_O_PRACE, od, None, **{**domyslne, **zmiany})


def _zmiana(umowa_id: int, zmiana_od: date, p: DodajUmowe) -> ZmienUmowe:
    """Pełne warunki z `p` z nowym dniem zmiany. Osoba i rodzaj są stałe, więc zmiany ich nie niosą."""
    warunki = {pole.name: getattr(p, pole.name) for pole in fields(WarunkiUmowy)}
    return ZmienUmowe(umowa_id=umowa_id, zmiana_od=zmiana_od, **warunki)


def _odmowa(kod: str, wywolanie: Callable[[], object]) -> None:
    with pytest.raises(Odmowa) as blad:
        wywolanie()
    assert blad.value.kod == kod


# 1-01 do 1-04: dzień 26. urodzin względem zlecenia studenta urodzonego 10.05.2001.
def test_student_26_przed_rownoscia_i_po(k: Kontekst) -> None:
    osoba = _osoba(k, "Student", date(2001, 5, 10))

    def student(dzien: date) -> DodajUmowe:
        return _zlecenie(osoba, dzien, inny_tytul=InnyTytul.STUDENT_DO_26, inny_tytul_data=dzien)

    wynik = dodaj_umowe(k, student(date(2027, 5, 9)))
    assert any("10.05.2027" in uwaga for uwaga in wynik.uwagi)
    _odmowa("place.student_26", lambda: dodaj_umowe(k, student(date(2027, 5, 10))))
    _odmowa("place.student_26", lambda: dodaj_umowe(k, student(date(2027, 5, 11))))
    u = umowa(k, wynik.umowa_id)
    assert tytul_umowy(k, u, date(2027, 5, 9)) is None
    assert tytul_umowy(k, u, date(2027, 5, 10)) == "0411"


# 1-05: styczeń 2027. A i B się liczą, wypadkowe ma tylko A.
def test_zgloszenia_miesiaca_styczen(k: Kontekst) -> None:
    dzien = date(2026, 6, 1)
    a = _osoba(k, "A")
    dodaj_umowe(k, _praca(a, dzien))
    dodaj_umowe(k, _zlecenie(a, dzien, skladki=(Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.ZDROWOTNE)))
    b = _osoba(k, "B")
    dodaj_umowe(
        k,
        _umowa_dane(b, RodzajUmowy.POWOLANIE, dzien, wynagradzany=False, kup=Kup.PODSTAWOWE, skladki=(Skladka.ZDROWOTNE,)),
    )
    c = _osoba(k, "C")
    dodaj_umowe(
        k,
        _umowa_dane(c, RodzajUmowy.UMOWA_O_DZIELO, dzien, kup=Kup.PROCENT20, dzielo_na_rzecz_pracodawcy=False),
    )
    d = _osoba(k, "D", date(2001, 5, 10))
    dodaj_umowe(k, _zlecenie(d, dzien, inny_tytul=InnyTytul.STUDENT_DO_26, inny_tytul_data=dzien))
    e = _osoba(k, "E", rola=Rola.WLASCICIEL)
    dodaj_umowe(k, _zlecenie(e, dzien, skladki=(Skladka.EMERYTALNE, Skladka.RENTOWE, Skladka.ZDROWOTNE)))
    wynik = zgloszeni_miesiaca(k, Okres.miesiac(2027, 1))
    assert (wynik.ubezpieczeni, wynik.wypadkowe) == (2, 1)


# 1-06: umowa kończy się 1.01.2027 liczy się w styczniu, a zakończona 31.12.2026 nie.
def test_zgloszenia_koniec_pierwszego_stycznia(k: Kontekst) -> None:
    a = _osoba(k, "A")
    dodaj_umowe(k, _zlecenie(a, date(2026, 6, 1), date(2027, 1, 1), skladki=(Skladka.ZDROWOTNE,)))
    assert zgloszeni_miesiaca(k, Okres.miesiac(2027, 1)).ubezpieczeni == 1
    b = _osoba(k, "B")
    dodaj_umowe(k, _zlecenie(b, date(2026, 6, 1), date(2026, 12, 31), skladki=(Skladka.ZDROWOTNE,)))
    assert zgloszeni_miesiaca(k, Okres.miesiac(2027, 1)).ubezpieczeni == 1


# 1-07: bez umów zera.
def test_brak_umow_daje_zera(k: Kontekst) -> None:
    wynik = zgloszeni_miesiaca(k, Okres.miesiac(2027, 1))
    assert (wynik.ubezpieczeni, wynik.wypadkowe) == (0, 0)
    assert etaty(k, Okres.miesiac(2027, 1)) == (Decimal(0),)


# 1-08: tytuł ubezpieczeń dla każdego rodzaju.
def test_tytul_dla_rodzaju(k: Kontekst) -> None:
    dzien = date(2027, 3, 1)
    osoba = _osoba(k, "T")
    praca = dodaj_umowe(k, _praca(osoba, dzien)).umowa_id
    zlecenie = dodaj_umowe(k, _zlecenie(osoba, dzien)).umowa_id
    powolanie = dodaj_umowe(
        k,
        _umowa_dane(osoba, RodzajUmowy.POWOLANIE, dzien, wynagradzany=True, kup=Kup.PODSTAWOWE, skladki=(Skladka.ZDROWOTNE,)),
    ).umowa_id
    dzielo = dodaj_umowe(
        k,
        _umowa_dane(osoba, RodzajUmowy.UMOWA_O_DZIELO, dzien, kup=Kup.PROCENT20, dzielo_na_rzecz_pracodawcy=False),
    ).umowa_id
    nieodplatne = dodaj_umowe(
        k,
        _umowa_dane(osoba, RodzajUmowy.POWOLANIE, dzien, wynagradzany=False, kup=Kup.PODSTAWOWE),
    ).umowa_id
    assert tytul_umowy(k, umowa(k, praca), dzien) == "0110"
    assert tytul_umowy(k, umowa(k, zlecenie), dzien) == "0411"
    assert tytul_umowy(k, umowa(k, powolanie), dzien) == "2250"
    assert tytul_umowy(k, umowa(k, dzielo), dzien) is None
    assert tytul_umowy(k, umowa(k, nieodplatne), dzien) is None


# 1-09: każda odmowa z opisu, a norma 8 i brak normy przechodzą.
def test_odmowy_warunkow(k: Kontekst) -> None:
    osoba = _osoba(k, "O")
    dzien = date(2027, 1, 1)
    _odmowa(
        "place.umowa_kup",
        lambda: dodaj_umowe(k, _umowa_dane(osoba, RodzajUmowy.UMOWA_O_DZIELO, dzien, kup=Kup.PODSTAWOWE)),
    )
    _odmowa(
        "place.umowa_wymiar",
        lambda: dodaj_umowe(k, _praca(osoba, dzien, wymiar_licznik=None, wymiar_mianownik=None)),
    )
    _odmowa(
        "place.umowa_skladki",
        lambda: dodaj_umowe(k, _praca(osoba, dzien, skladki=(Skladka.EMERYTALNE, Skladka.ZDROWOTNE))),
    )
    _odmowa("place.umowa_norma", lambda: dodaj_umowe(k, _praca(osoba, dzien, norma_dobowa=Decimal(0))))
    _odmowa("place.umowa_norma", lambda: dodaj_umowe(k, _praca(osoba, dzien, norma_dobowa=Decimal("24.5"))))
    assert dodaj_umowe(k, _praca(osoba, dzien, norma_dobowa=Decimal(8))).umowa_id > 0
    assert dodaj_umowe(k, _praca(osoba, dzien, norma_dobowa=None)).umowa_id > 0
    _odmowa("place.brak_umowy", lambda: zmien_umowe(k, _zmiana(999, dzien, _praca(osoba, dzien))))


def test_kontrakt_menedzerski_bez_wiersza(k: Kontekst) -> None:
    osoba = _osoba(k, "M")
    p = replace(_praca(osoba, date(2027, 1, 1)), kontrakt_menedzerski=True)
    _odmowa("place.kontrakt_menedzerski", lambda: dodaj_umowe(k, p))
    with transakcja(k.conn):
        liczba: tuple[int] = k.conn.execute("SELECT COUNT(*) FROM umowa_placowa").fetchone()
    assert liczba == (0,)


# 1-11: aneks od 1.02.2027 zmienia wymiar, a numer umowy i jej początek zostają.
def test_aneks_zachowuje_numer(k: Kontekst) -> None:
    osoba = _osoba(k, "Aneks")
    p = _praca(osoba, date(2026, 9, 1))
    numer = dodaj_umowe(k, p).umowa_id
    zmien_umowe(k, _zmiana(numer, date(2027, 2, 1), replace(p, wymiar_mianownik=2)))
    przed = umowa(k, numer, date(2027, 1, 31))
    po = umowa(k, numer, date(2027, 2, 1))
    assert (przed.wymiar_licznik, przed.wymiar_mianownik) == (1, 1)
    assert (po.wymiar_licznik, po.wymiar_mianownik) == (1, 2)
    assert (umowa(k, numer).wymiar_licznik, umowa(k, numer).wymiar_mianownik) == (1, 2)
    assert przed.warunki.od == date(2026, 9, 1)
    assert umowa(k, numer).okno.od == date(2026, 9, 1)
    assert [u.id for u in umowy(k, Okres.miesiac(2027, 2))] == [numer]


# 1-14: listopad 2026, A 1/1 przez cały miesiąc, B 1/2 od 16.11: (30 + 7,5) / 30 = 1,25.
def test_etaty_listopad(k: Kontekst) -> None:
    a = _osoba(k, "EA")
    b = _osoba(k, "EB")
    dodaj_umowe(k, _praca(a, date(2026, 11, 1)))
    dodaj_umowe(k, _praca(b, date(2026, 11, 16), wymiar_licznik=1, wymiar_mianownik=2))
    assert etaty(k, Okres.miesiac(2026, 11)) == (Decimal("1.25"),)


# 1-15: luty 2027, aneks z 1/1 na 1/2 od 15.02: (14 + 7) / 28 = 0,75.
def test_etaty_aneks_w_lutym(k: Kontekst) -> None:
    osoba = _osoba(k, "LA")
    p = _praca(osoba, date(2026, 11, 1))
    numer = dodaj_umowe(k, p).umowa_id
    zmien_umowe(k, _zmiana(numer, date(2027, 2, 15), replace(p, wymiar_mianownik=2)))
    assert etaty(k, Okres.miesiac(2027, 2)) == (Decimal("0.75"),)


# 1-16: trzy umowy po 1/3 przez cały miesiąc dają dokładnie 1.
def test_etaty_trzy_trzecie(k: Kontekst) -> None:
    for imie in ("T1", "T2", "T3"):
        dodaj_umowe(k, _praca(_osoba(k, imie), date(2027, 1, 1), wymiar_licznik=1, wymiar_mianownik=3))
    assert etaty(k, Okres.miesiac(2027, 1)) == (Decimal(1),)


# 1-16: umowa o pracę przeniesiona bez wymiaru nie ma ułamka, więc etaty odmawiają.
def test_etaty_bez_wymiaru_przeniesionej(k: Kontekst) -> None:
    osoba = _osoba(k, "Przeniesiona")
    with transakcja(k.conn):
        baza_umowa.dodaj_pierwsze_okno(
            k.conn,
            k.zegar.teraz(),
            {
                "osoba_id": osoba,
                "rodzaj": "umowa_o_prace",
                "od": "2027-01-01",
                "do": None,
                "wynagradzany": 1,
                "kup": "podstawowe",
                "pit2": 0,
                "pit2_platnikow": None,
                "wniosek_31c": 0,
                "naleznosc_nieokreslona": 0,
            },
        )
    _odmowa("place.brak_wymiaru", lambda: etaty(k, Okres.miesiac(2027, 1)))


def test_regula_skladek_praca_wszystkie_ubezpieczenia() -> None:
    p = _praca(1, date(2027, 1, 1), skladki=(Skladka.EMERYTALNE, Skladka.ZDROWOTNE))
    _odmowa(
        "place.umowa_skladki",
        lambda: reguly_umowa.sprawdz(RodzajUmowy.UMOWA_O_PRACE, p),
    )
