"""Usługa PCC: inna odmowa zbiorczej wychodzi z zobowiązań, a część zwolniona ma ten sam warunek co opłaty."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.pcc import usluga
from eliczydlo.moduly.pcc.dane import FormaUmowy, Rodzaj, RodzajZmiany, WybierzZbiorcza, ZapiszCzynnosc
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, firma_testowa, kontekst_testowy
from tests.moduly.pcc_przepisy import PrzepisyPcc

WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def _firma_z_okresem(cechy: Cechy, koniec: date | None) -> Firma:
    return replace(firma_testowa(), okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=koniec), cechy=cechy),))


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "usluga_odmowy.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    zegar = Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA))
    return replace(kontekst_testowy(conn), przepisy=PrzepisyPcc(), zegar=zegar)


@pytest.fixture
def k_zoo(k: Kontekst) -> Kontekst:
    return replace(k, firma=_firma_z_okresem(SPOLKA_ZOO, None))


def _zapis(k: Kontekst, dzien: date, wartosc: str) -> None:
    usluga.zapisz_czynnosc(k, ZapiszCzynnosc(Rodzaj.ZAKUP_OD_OSOBY_PRYWATNEJ, dzien, Decimal(wartosc)))


def test_inna_odmowa_na_koniec_okresu_wychodzi_z_zobowiazan(k: Kontekst) -> None:
    # Zbiorcza liczy się za cały marzec. Cechy firmy kończą się 20.03, więc na koniec okresu brakuje cech.
    _zapis(k, date(2027, 3, 1), "4000.00")
    _zapis(k, date(2027, 3, 5), "5000.00")
    _zapis(k, date(2027, 3, 10), "6000.00")
    usluga.wybierz_zbiorcza(k, WybierzZbiorcza(2027, 3))
    bez_cech_na_koniec = replace(k, firma=_firma_z_okresem(k.firma.okresy[0].cechy, date(2027, 3, 20)))
    with pytest.raises(Odmowa) as blad:
        usluga.zobowiazania(bez_cech_na_koniec, Okres.miesiac(2027, 3))
    assert blad.value.kod == "firma.brak_cech"


@pytest.mark.parametrize("czesc", [Decimal("-1.00"), Decimal("100.005")], ids=["ujemna", "ulamek_grosza"])
def test_czesc_zwolniona_ujemna_lub_z_ulamkiem_grosza_jest_odmowa(k_zoo: Kontekst, czesc: Decimal) -> None:
    zapis = ZapiszCzynnosc(
        Rodzaj.ZMIANA_UMOWY_SPOLKI,
        date(2027, 3, 1),
        Decimal("10000.00"),
        forma_umowy=FormaUmowy.S24,
        oplaty=Decimal("0.00"),
        rodzaj_zmiany=RodzajZmiany.PODWYZSZENIE_KAPITALU,
        czesc_zwolniona=czesc,
    )
    with pytest.raises(Odmowa) as blad:
        usluga.podglad_zapisz_czynnosc(k_zoo, zapis)
    assert (blad.value.kod, blad.value.pole) == ("pcc.czesc_zwolniona_ujemna", "czesc_zwolniona")
