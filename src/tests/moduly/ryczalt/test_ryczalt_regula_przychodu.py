"""Reguła nabywcy ryczałtu (N02-1-22): przykłady RN1 do RN9 z opisu kroku, a dodatkowo normalizacja, dziennik i odczyt.

Oczekiwane wartości są przepisane z tabeli przykładów, a nie z kodu. Dzień programu to 15.07.2027, a wpisy są
z 5.05.2027, więc nie są z przyszłości.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, PozycjaPrzychodu
from eliczydlo.moduly.ryczalt.dane_reguly import (
    PokazReguly,
    RegulaPrzychodu,
    UsunRegule,
    ZapiszRegule,
    ZmienRegule,
)
from eliczydlo.moduly.ryczalt.usluga import (
    dodaj_przychod,
    pokaz_reguly,
    regula_nabywcy,
    usun_regule,
    zapisz_regule,
    zmien_regule,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN_PROGRAMU = datetime(2027, 7, 15, 10, 0, tzinfo=UTC)
SZEROKO = Okno(date(2026, 1, 1), None)
JDG_RYCZALT_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "firma.sqlite")
    yield baza
    baza.close()


def _kontekst(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=SZEROKO, cechy=JDG_RYCZALT_ZWOLNIONY),),
    )
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma, zegar=Zegar(DZIEN_PROGRAMU))


def _zapisz(
    k: Kontekst,
    *,
    kraj: str = "PL",
    numer: str = "526-000-12-46",
    zrodlo: ZrodloPrzychodu = ZrodloPrzychodu.DZIALALNOSC,
    punkt: Punkt = Punkt.P5,
    powiazany: bool | None = None,
) -> RegulaPrzychodu:
    return zapisz_regule(
        k,
        ZapiszRegule(nabywca_kraj=kraj, nabywca_numer=numer, zrodlo=zrodlo, punkt=punkt, powiazany=powiazany),
    )


def _kod_odmowy(wykonaj: Callable[[], object]) -> str:
    with pytest.raises(Odmowa) as info:
        wykonaj()
    return info.value.kod


def _liczba_regul(conn: sqlite3.Connection) -> int:
    wynik: tuple[int] = conn.execute("SELECT COUNT(*) FROM regula_przychodu").fetchone()
    return wynik[0]


def _liczba_dziennika(conn: sqlite3.Connection, operacja: str) -> int:
    wynik: tuple[int] = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)
    ).fetchone()
    return wynik[0]


def _wpis_p5(k: Kontekst) -> int:
    # Wpis ewidencji z 5 000 zł w punkcie 5. Reguła go nie zmienia, więc służy do sprawdzenia, że wpis zostaje.
    wpis = DodajPrzychod(
        data_uzyskania=date(2027, 5, 5),
        numer_dowodu="FV/1/2027",
        zrodlo=ZrodloPrzychodu.DZIALALNOSC,
        bez_kontrahenta=None,
        nr_ksef=None,
        kontrahent_kraj=None,
        kontrahent_numer=None,
        data_otrzymania=None,
        uwagi=None,
        pozycje=(PozycjaPrzychodu(punkt=Punkt.P5, kwota=Decimal("5000"), vat_nalezny=None, powiazany=None),),
    )
    return dodaj_przychod(k, wpis).wpisy[0]


# RN1: PL 526-000-12-46, działalność, P5 → reguła z numerem 5260001246.
def test_rn1_zapis_zapisuje_numer_bez_kresek_i_dziennik(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    regula = _zapisz(k)
    assert regula.nabywca_kraj == "PL"
    assert regula.nabywca_numer == "5260001246"
    assert regula.zrodlo is ZrodloPrzychodu.DZIALALNOSC
    assert regula.punkt is Punkt.P5
    assert regula.czynna is True
    assert regula_nabywcy(k, "PL", "5260001246") == regula
    assert _liczba_dziennika(conn, "ryczalt.regula_zapisz") == 1


# RN2: drugi raz ten sam nabywca → ryczalt.regula_juz_jest.
def test_rn2_drugi_zapis_tego_samego_nabywcy_odmowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    _zapisz(k)
    assert _kod_odmowy(lambda: _zapisz(k)) == "ryczalt.regula_juz_jest"
    assert _liczba_regul(conn) == 1


# RN3: zmiana na P7 → jedna reguła, P7; wcześniejsze wpisy bez zmian.
def test_rn3_zmiana_na_p7_zostawia_jedna_regule_i_wpisy(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    regula = _zapisz(k)
    wpis_id = _wpis_p5(k)
    zmieniona = zmien_regule(
        k,
        ZmienRegule(regula_id=regula.id, zrodlo=ZrodloPrzychodu.DZIALALNOSC, punkt=Punkt.P7, powiazany=None),
    )
    assert zmieniona.punkt is Punkt.P7
    assert _liczba_regul(conn) == 1
    assert regula_nabywcy(k, "PL", "5260001246") == zmieniona
    wpis: tuple[str, int] = conn.execute(
        "SELECT punkt, kwota_gr FROM ryczalt_przychod WHERE id = ?", (wpis_id,)
    ).fetchone()
    assert wpis == ("5", 500000)


# RN4: usunięcie, potem zapis P5 → ten sam wiersz znów czynny, P5.
def test_rn4_usuniecie_i_ponowny_zapis_wraca_ten_sam_wiersz(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    regula = _zapisz(k)
    wycofana = usun_regule(k, UsunRegule(regula_id=regula.id))
    assert wycofana.czynna is False
    assert regula_nabywcy(k, "PL", "5260001246") is None
    ponowna = _zapisz(k, punkt=Punkt.P5)
    assert ponowna.id == regula.id
    assert ponowna.czynna is True
    assert ponowna.punkt is Punkt.P5
    assert _liczba_regul(conn) == 1


# RN5: PL i 9 cyfr → ryczalt.numer_nabywcy.
def test_rn5_polski_numer_z_dziewiecioma_cyframi_odmowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    assert _kod_odmowy(lambda: _zapisz(k, numer="526-000-12-4")) == "ryczalt.numer_nabywcy"
    assert _liczba_regul(conn) == 0


# RN6: najem prywatny, P5 → ryczalt.najem_zly_punkt; najem prywatny, P4 → zapis.
def test_rn6_najem_prywatny_tylko_p4_i_p1b(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    najem = ZrodloPrzychodu.NAJEM_PRYWATNY
    assert _kod_odmowy(lambda: _zapisz(k, zrodlo=najem, punkt=Punkt.P5)) == "ryczalt.najem_zly_punkt"
    regula = _zapisz(k, zrodlo=najem, punkt=Punkt.P4)
    assert regula.zrodlo is najem
    assert regula.punkt is Punkt.P4


# RN7: P4, powiązanie puste → zapis.
def test_rn7_punkt4_bez_odpowiedzi_o_powiazaniu_zapisuje_sie(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    regula = _zapisz(k, punkt=Punkt.P4, powiazany=None)
    assert regula.punkt is Punkt.P4
    assert regula.powiazany is None
    assert regula.czynna is True


# RN8: P1B niepowiązany → ryczalt.powiazanie_sprzeczne; P8 → ryczalt.punkt8_poza_ewidencja;
# ZBYCIE_PRAW → ryczalt.zbycie_osobno. P1B z powiązaniem zapisuje się.
def test_rn8_punkty_sprzeczne_z_powiazaniem_i_poza_ewidencja(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    assert _kod_odmowy(lambda: _zapisz(k, punkt=Punkt.P1B, powiazany=False)) == "ryczalt.powiazanie_sprzeczne"
    assert _kod_odmowy(lambda: _zapisz(k, punkt=Punkt.P8)) == "ryczalt.punkt8_poza_ewidencja"
    assert _kod_odmowy(lambda: _zapisz(k, punkt=Punkt.ZBYCIE_PRAW)) == "ryczalt.zbycie_osobno"
    assert _liczba_regul(conn) == 0
    regula = _zapisz(k, punkt=Punkt.P1B, powiazany=True)
    assert regula.powiazany is True


# RN9: zmiana reguły usuniętej → ryczalt.brak_reguly.
def test_rn9_zmiana_reguly_usunietej_brak_reguly(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    regula = _zapisz(k)
    usun_regule(k, UsunRegule(regula_id=regula.id))
    zmiana = ZmienRegule(regula_id=regula.id, zrodlo=ZrodloPrzychodu.DZIALALNOSC, punkt=Punkt.P7, powiazany=None)
    assert _kod_odmowy(lambda: zmien_regule(k, zmiana)) == "ryczalt.brak_reguly"


def test_numer_z_przedrostkiem_kraju_zapisuje_sie_bez_niego(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    regula = _zapisz(k, numer="PL 526-000-12-46")
    assert regula.nabywca_numer == "5260001246"


def test_kraj_z_malych_liter_odmowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    assert _kod_odmowy(lambda: _zapisz(k, kraj="pl")) == "ryczalt.numer_nabywcy"


def test_kraj_inny_niz_pl_nie_wymaga_dziesieciu_cyfr(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    regula = _zapisz(k, kraj="DE", numer="DE 123456789")
    assert regula.nabywca_kraj == "DE"
    assert regula.nabywca_numer == "123456789"


def test_lista_pokazuje_czynne_a_z_wycofanymi_dokada_wycofane(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    regula = _zapisz(k)
    usun_regule(k, UsunRegule(regula_id=regula.id))
    czynne = pokaz_reguly(k, PokazReguly(wycofane=False))
    assert czynne.wiersze == ()
    assert czynne.uwagi == ()
    wszystkie = pokaz_reguly(k, PokazReguly(wycofane=True))
    assert [r.czynna for r in wszystkie.wiersze] == [False]
    assert len(wszystkie.uwagi) == 1


def test_usuniecie_zapisuje_dziennik(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    regula = _zapisz(k)
    usun_regule(k, UsunRegule(regula_id=regula.id))
    assert _liczba_dziennika(conn, "ryczalt.regula_usun") == 1
    assert _liczba_regul(conn) == 1
