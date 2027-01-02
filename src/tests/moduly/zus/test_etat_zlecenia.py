"""Etat i zlecenia u innych płatników (N07-1-2a): testy z bazą. Dane są fikcyjne."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, RodzajWplaty
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.rdzen.usluga_zapisy import zapisz_wplate
from eliczydlo.moduly.zus import usluga_kartoteka
from eliczydlo.moduly.zus.dane_kartoteka import (
    ZapiszPodstaweEtatu,
    ZapiszZlecenieObce,
    ZlecenieObce,
    ZmienPodstaweZlecenia,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
NIP_WLASCICIELA = "5260250274"
PESEL_WLASCICIELA = "85030700009"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "etat_zlecenia.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR)
    conn.close()


def _jdg(k: Kontekst) -> tuple[Kontekst, int]:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    k = replace(k, firma=firma)
    wlasciciel = zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Jan",
            nazwisko="Testowa",
            pesel=PESEL_WLASCICIELA,
            data_urodzenia=None,
            kobieta=None,
            nip=NIP_WLASCICIELA,
            rola=Rola.WLASCICIEL,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )
    return k, wlasciciel


def _potwierdzony(k: Kontekst, podglad: object) -> Kontekst:
    return replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))


def _zapisz_etat(k: Kontekst, p: ZapiszPodstaweEtatu) -> int:
    podglad = usluga_kartoteka.podglad_zapisz_podstawe_etatu(k, p)
    return usluga_kartoteka.zapisz_podstawe_etatu(_potwierdzony(k, podglad), p).id


def _zapisz_zlecenie(k: Kontekst, p: ZapiszZlecenieObce) -> int:
    podglad = usluga_kartoteka.podglad_zapisz_zlecenie_obce(k, p)
    return usluga_kartoteka.zapisz_zlecenie_obce(_potwierdzony(k, podglad), p).id


def _zmien_podstawe(k: Kontekst, p: ZmienPodstaweZlecenia) -> int:
    podglad = usluga_kartoteka.podglad_zmien_podstawe_zlecenia(k, p)
    return usluga_kartoteka.zmien_podstawe_zlecenia(_potwierdzony(k, podglad), p).id


def test_etat_zapis_i_poprawka_od_tego_samego_miesiaca(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    grudzien = Okres.miesiac(2026, 12)
    etat_id = _zapisz_etat(
        k,
        ZapiszPodstaweEtatu(
            id=None, osoba_id=wlasciciel, miesiac_od=grudzien, miesiac_do=None, kwota=Decimal("4805.00")
        ),
    )
    assert usluga_kartoteka.podstawa_etatu(k, wlasciciel, grudzien) == Decimal("4805.00")
    poprawiony_id = _zapisz_etat(
        k,
        ZapiszPodstaweEtatu(
            id=etat_id, osoba_id=wlasciciel, miesiac_od=grudzien, miesiac_do=None, kwota=Decimal("4806.00")
        ),
    )
    assert poprawiony_id == etat_id
    assert usluga_kartoteka.podstawa_etatu(k, wlasciciel, grudzien) == Decimal("4806.00")
    assert usluga_kartoteka.podstawa_etatu(k, wlasciciel, Okres.miesiac(2026, 11)) is None


def test_etat_nakladajacy_sie_okres_jest_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _zapisz_etat(
        k,
        ZapiszPodstaweEtatu(
            id=None,
            osoba_id=wlasciciel,
            miesiac_od=Okres.miesiac(2026, 12),
            miesiac_do=None,
            kwota=Decimal("4805.00"),
        ),
    )
    with pytest.raises(Odmowa) as blad:
        usluga_kartoteka.podglad_zapisz_podstawe_etatu(
            k,
            ZapiszPodstaweEtatu(
                id=None,
                osoba_id=wlasciciel,
                miesiac_od=Okres.miesiac(2027, 1),
                miesiac_do=Okres.miesiac(2027, 3),
                kwota=Decimal("4807.00"),
            ),
        )
    assert blad.value.kod == "zus.okres_nachodzi"


def test_ponowny_zapis_umowy_z_tym_samym_od_zastepuje_wpis(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    _zapisz_zlecenie(
        k,
        ZapiszZlecenieObce(
            osoba_id=wlasciciel,
            od=date(2026, 3, 1),
            do=date(2026, 12, 31),
            podstawa=Decimal("5651.00"),
            wybrany_tytul=False,
        ),
    )
    _zapisz_zlecenie(
        k,
        ZapiszZlecenieObce(
            osoba_id=wlasciciel,
            od=date(2026, 3, 1),
            do=date(2026, 12, 31),
            podstawa=Decimal("5653.00"),
            wybrany_tytul=True,
        ),
    )
    umowy = usluga_kartoteka.zlecenia_obce(k, wlasciciel, Okres.miesiac(2026, 6))
    assert umowy == (
        ZlecenieObce(od=date(2026, 3, 1), do=date(2026, 12, 31), podstawa=Decimal("5653.00"), wybrany_tytul=True),
    )


def test_o10_zmiana_podstawy_od_czerwca(k: Kontekst) -> None:
    # O-10 z przykładów: umowa 1.03 do 31.12.2026, podstawa 5652,00, od czerwca 6000,00.
    k, wlasciciel = _jdg(k)
    _zapisz_zlecenie(
        k,
        ZapiszZlecenieObce(
            osoba_id=wlasciciel,
            od=date(2026, 3, 1),
            do=date(2026, 12, 31),
            podstawa=Decimal("5652.00"),
            wybrany_tytul=False,
        ),
    )
    _zmien_podstawe(
        k,
        ZmienPodstaweZlecenia(
            osoba_id=wlasciciel,
            umowa_od=date(2026, 3, 1),
            od_miesiaca=Okres.miesiac(2026, 6),
            podstawa=Decimal("6000.00"),
        ),
    )
    czerwiec = usluga_kartoteka.zlecenia_obce(k, wlasciciel, Okres.miesiac(2026, 6))
    assert len(czerwiec) == 1
    assert czerwiec[0].od == date(2026, 3, 1)
    assert czerwiec[0].podstawa == Decimal("6000.00")
    assert czerwiec[0].wybrany_tytul is False
    maj = usluga_kartoteka.zlecenia_obce(k, wlasciciel, Okres.miesiac(2026, 5))
    assert maj[0].podstawa == Decimal("5652.00")


def test_zmiana_podstawy_bez_umowy_jest_odmowa(k: Kontekst) -> None:
    k, wlasciciel = _jdg(k)
    with pytest.raises(Odmowa) as blad:
        usluga_kartoteka.podglad_zmien_podstawe_zlecenia(
            k,
            ZmienPodstaweZlecenia(
                osoba_id=wlasciciel,
                umowa_od=date(2026, 4, 1),
                od_miesiaca=Okres.miesiac(2026, 6),
                podstawa=Decimal("6000.00"),
            ),
        )
    assert blad.value.kod == "zus.zlecenie_brak_umowy"


def test_podglad_zlecenia_pokazuje_do_korekty_dla_rozliczonego_miesiaca(k: Kontekst) -> None:
    # Wpłata za czerwiec 2026 oznacza, że zmiana umowy wymaga korekty tego miesiąca.
    k, wlasciciel = _jdg(k)
    zapisz_wplate(
        k,
        NowaWplata(
            rodzaj=RodzajWplaty.ZUS_SPOLECZNE.value,
            data=date(2026, 6, 15),
            okres="2026-06",
            kwota=Decimal("100.00"),
            osoba_id=wlasciciel,
        ),
    )
    podglad = usluga_kartoteka.podglad_zapisz_zlecenie_obce(
        k,
        ZapiszZlecenieObce(
            osoba_id=wlasciciel,
            od=date(2026, 3, 1),
            do=date(2026, 12, 31),
            podstawa=Decimal("5652.00"),
            wybrany_tytul=False,
        ),
    )
    assert podglad.do_korekty == (Okres.miesiac(2026, 6),)
    assert usluga_kartoteka.zlecenia_obce(k, wlasciciel, Okres.miesiac(2026, 6)) == ()
