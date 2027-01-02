"""Zapis decyzji organu o ryczałcie z art. 17 (N02-2-9): forma firmy sprawdzana na cały rok decyzji.

Decyzja za rok wymaga ryczałtu w którymkolwiek dniu tego roku. Kwoty 900 zł i 383 zł są z przykładu operacji,
a odmowa nie zapisuje żadnego z dwóch wpisów.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.usluga_zapisy import kwota_wpisana
from eliczydlo.moduly.ryczalt.dane_sankcja import ZapiszDecyzje
from eliczydlo.moduly.ryczalt.usluga_sankcja import zapisz_decyzje
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
RODZAJ = "ryczalt.decyzja_17"
ROK_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))

JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
SPOLKA_CYWILNA_KPIR = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.ZWOLNIONY)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "firma.sqlite")
    yield baza
    baza.close()


def _kontekst(conn: sqlite3.Connection, *okresy: OkresCech, wspolnicy: tuple[Wspolnik, ...] = ()) -> Kontekst:
    firma = Firma(id="firma-testowa", nazwa="Firma testowa", okresy=okresy, wspolnicy=wspolnicy)
    return dataclasses.replace(kontekst_testowy(conn), firma=firma, przepisy=PRZEPISY)


def _zapis(rok: int = 2026, wspolnik_id: str | None = None) -> ZapiszDecyzje:
    return ZapiszDecyzje(rok=rok, wspolnik_id=wspolnik_id, przychod=Decimal("900"), ryczalt=Decimal("383"))


def _zapisane(k: Kontekst) -> tuple[Decimal | None, Decimal | None]:
    return kwota_wpisana(k, RODZAJ, "przychod", ROK_2026), kwota_wpisana(k, RODZAJ, "ryczalt", ROK_2026)


def test_decyzja_za_rok_na_ryczalcie_zapisuje_obie_kwoty(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, OkresCech(Okno(date(2026, 1, 1), None), JDG_RYCZALT))
    wynik = zapisz_decyzje(k, _zapis())
    assert _zapisane(k) == (Decimal("900"), Decimal("383"))
    assert wynik.zdanie == "Zapisano decyzję organu za 2026 rok: przychód 900,00 zł, ryczałt 383,00 zł."


def test_firma_byla_na_ryczalcie_w_roku_decyzji_a_dzis_na_skali_moze_zapisac(conn: sqlite3.Connection) -> None:
    k = _kontekst(
        conn,
        OkresCech(Okno(date(2026, 1, 1), date(2026, 12, 31)), JDG_RYCZALT),
        OkresCech(Okno(date(2027, 1, 1), None), JDG_SKALA),
    )
    zapisz_decyzje(k, _zapis())
    assert _zapisane(k) == (Decimal("900"), Decimal("383"))


def test_ryczalt_od_polowy_roku_wystarcza_do_decyzji_za_ten_rok(conn: sqlite3.Connection) -> None:
    k = _kontekst(
        conn,
        OkresCech(Okno(date(2026, 1, 1), date(2026, 6, 30)), JDG_SKALA),
        OkresCech(Okno(date(2026, 7, 1), None), JDG_RYCZALT),
    )
    zapisz_decyzje(k, _zapis())
    assert _zapisane(k) == (Decimal("900"), Decimal("383"))


def test_skala_przez_caly_rok_odmawia_i_nic_nie_zapisuje(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, OkresCech(Okno(date(2026, 1, 1), None), JDG_SKALA))
    with pytest.raises(Odmowa) as blad:
        zapisz_decyzje(k, _zapis())
    assert blad.value.kod == "ryczalt.inna_forma"
    assert _zapisane(k) == (None, None)


def test_ryczalt_tylko_w_nastepnym_roku_nie_wystarcza_do_decyzji_za_poprzedni(conn: sqlite3.Connection) -> None:
    k = _kontekst(
        conn,
        OkresCech(Okno(date(2026, 1, 1), date(2026, 12, 31)), JDG_SKALA),
        OkresCech(Okno(date(2027, 1, 1), None), JDG_RYCZALT),
    )
    with pytest.raises(Odmowa) as blad:
        zapisz_decyzje(k, _zapis())
    assert blad.value.kod == "ryczalt.inna_forma"
    assert _zapisane(k) == (None, None)


def test_rok_bez_okresu_firmy_odmawia_brakiem_cech(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, OkresCech(Okno(date(2027, 1, 1), None), JDG_RYCZALT))
    with pytest.raises(Odmowa) as blad:
        zapisz_decyzje(k, _zapis())
    assert blad.value.kod == "firma.brak_cech"
    assert _zapisane(k) == (None, None)


def test_spolka_cywilna_bez_wspolnika_odmawia_jak_przy_podgladzie(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, OkresCech(Okno(date(2026, 1, 1), None), SPOLKA_CYWILNA_KPIR))
    with pytest.raises(Odmowa) as blad:
        zapisz_decyzje(k, _zapis())
    assert blad.value.kod == "ryczalt.u_wspolnika"
    assert _zapisane(k) == (None, None)


def test_wspolnik_na_skali_odmawia_przed_szukaniem_osoby(conn: sqlite3.Connection) -> None:
    # Odmowa formy idzie przed `rdzen.usluga_osoby`, więc w tym teście nie trzeba zakładać osoby w bazie.
    wspolnik = Wspolnik(
        id="1",
        nazwa="Przykładowy wspólnik",
        udzial_licznik=1,
        udzial_mianownik=2,
        opodatkowanie=Opodatkowanie.SKALA,
        okno=Okno(date(2026, 1, 1), None),
    )
    k = _kontekst(
        conn,
        OkresCech(Okno(date(2026, 1, 1), None), SPOLKA_CYWILNA_KPIR),
        wspolnicy=(wspolnik,),
    )
    with pytest.raises(Odmowa) as blad:
        zapisz_decyzje(k, _zapis(wspolnik_id="1"))
    assert blad.value.kod == "ryczalt.inna_forma"
    assert _zapisane(k) == (None, None)
