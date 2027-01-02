"""Informacja o zakładach CIT-ST, art. 28 ust. 1 ustawy o CIT: przykłady `cit/informacja_zaklady` 001 do 003 kroku N09-1-10.

Oczekiwane wartości są przepisane z przykładów (`N09-cit-1z4.przyklady.md`), bez poprawek. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.cit import baza_zaklady, usluga_zaklady
from eliczydlo.moduly.cit.dane_zaklady import DaneZaklady, OdnotujZaklady, PokazZaklady, Zaklad, ZapiszZaklady
from eliczydlo.moduly.cit.operacje_zaklady import OPERACJE_ZAKLADY
from eliczydlo.moduly.cit.reguly_zaklady import WYBOR_ZAKLADY
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import StatusZlozenia, ZmienStatusZlozenia
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_RYCZALT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
NA_DZIEN = date(2026, 12, 31)
OKRES_2026 = Okres(date(2026, 1, 1), date(2026, 12, 31))
OKRES_2027 = Okres(date(2027, 1, 1), date(2027, 12, 31))


def _zaklad(gmina: str, zatrudnieni: int) -> Zaklad:
    return Zaklad(gmina=gmina, powiat="Powiat testowy", wojewodztwo="Województwo testowe", zatrudnieni=zatrudnieni)


def _licz(
    zaklady: tuple[Zaklad, ...], siedziba: str = "Gmina A", cechy: Cechy = SPOLKA_CIT
) -> Obliczenie:
    dane = DaneZaklady(rok_kalendarzowy=2026, gmina_siedziby=siedziba, zaklady=zaklady)
    return policz(WYBOR_ZAKLADY, dane, cechy=cechy, na_dzien=NA_DZIEN, przepisy=wczytaj_przepisy())


# Przykłady 001 do 003: obowiązek, gdy choć jeden zakład leży poza gminą siedziby, art. 28 ust. 1.
def test_przyklad_001_zaklad_w_innej_gminie_daje_obowiazek() -> None:
    wynik = _licz((_zaklad("Gmina B", 4),))
    assert wynik.ustalenie("obowiazek").wartosc is True
    assert wynik.kwota("zatrudnieni_razem").wartosc == 4


def test_przyklad_001_termin_31_marca_roku_po_stanie() -> None:
    termin = _licz((_zaklad("Gmina B", 4),)).termin("cit.informacja_zaklady_termin")
    assert termin is not None
    assert termin.dzien == date(2027, 3, 31)


def test_przyklad_002_zaklad_w_gminie_siedziby_nie_daje_obowiazku() -> None:
    wynik = _licz((_zaklad("Gmina A", 4),))
    assert wynik.ustalenie("obowiazek").wartosc is False
    assert wynik.kwota("zatrudnieni_razem").wartosc == 4


def test_przyklad_003_bez_zakladow_nie_daje_obowiazku() -> None:
    wynik = _licz(())
    assert wynik.ustalenie("obowiazek").wartosc is False
    assert wynik.kwota("zatrudnieni_razem").wartosc == 0


# Zatrudnieni razem to suma wszystkich zakładów, także tych w gminie siedziby: 3 + 4 + 6 = 13 osób.
def test_zatrudnieni_razem_sumuje_wszystkie_zaklady() -> None:
    wynik = _licz((_zaklad("Gmina A", 3), _zaklad("Gmina B", 4), _zaklad("Gmina C", 6)))
    assert wynik.kwota("zatrudnieni_razem").wartosc == 13
    assert wynik.ustalenie("obowiazek").wartosc is True


# Ryczałt od dochodów spółek ma ten sam obowiązek, bo art. 28 ust. 2 odsyła do ust. 1.
def test_ryczalt_ma_ten_sam_obowiazek() -> None:
    assert _licz((_zaklad("Gmina B", 4),), cechy=SPOLKA_RYCZALT).ustalenie("obowiazek").wartosc is True


# JDG i spółka cywilna nie mają informacji CIT-ST, więc reguła ma wiersz braku.
def test_jdg_nie_ma_informacji_zaklady() -> None:
    assert WYBOR_ZAKLADY.dostepnosc(JDG, NA_DZIEN).stan is Stan.NIE_DOTYCZY


# Usługa na bazie z migracjami. Zegar stoi po 31.03.2027, żeby złożenie z marca nie było z przyszłości.
@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "zaklady.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-zaklady",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    return replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=wczytaj_przepisy(),
        zegar=Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)),
    )


def _zapisz(k: Kontekst, rok: int, gmina: str, zaklady: tuple[Zaklad, ...]) -> None:
    usluga_zaklady.zapisz_zaklady(k, ZapiszZaklady(rok_kalendarzowy=rok, gmina_siedziby=gmina, zaklady=zaklady))


def test_przyklad_001_pozycja_w_zobowiazaniach(k: Kontekst) -> None:
    _zapisz(k, 2026, "Gmina A", (_zaklad("Gmina B", 4),))
    (pozycja,) = usluga_zaklady.zobowiazania_zaklady(k, OKRES_2027)
    assert pozycja.klucz == "cit.informacja_zaklady"
    assert pozycja.nazwa == "Informacja o zakładach CIT-ST"
    assert pozycja.kwota is None
    assert pozycja.termin.dzien == date(2027, 3, 31)
    assert pozycja.encja == "zaklady_cit"
    assert pozycja.encja_id == "2026"
    assert pozycja.zalatwiono is None


def test_przyklad_002_bez_pozycji_w_zobowiazaniach(k: Kontekst) -> None:
    _zapisz(k, 2026, "Gmina A", (_zaklad("Gmina A", 4),))
    assert usluga_zaklady.zobowiazania_zaklady(k, OKRES_2027) == ()


def test_przyklad_003_bez_zakladow_zapisana_gmina_to_brak_pozycji(k: Kontekst) -> None:
    _zapisz(k, 2026, "Gmina A", ())
    assert usluga_zaklady.zobowiazania_zaklady(k, OKRES_2027) == ()
    assert usluga_zaklady.pokaz_zaklady(k, PokazZaklady(rok_kalendarzowy=2026)).wiersze == ()


def test_zapis_zastepuje_zaklady_roku(k: Kontekst) -> None:
    _zapisz(k, 2026, "Gmina A", (_zaklad("Gmina B", 4),))
    _zapisz(k, 2026, "Gmina A", (_zaklad("Gmina C", 6),))
    assert usluga_zaklady.pokaz_zaklady(k, PokazZaklady(rok_kalendarzowy=2026)).wiersze == (_zaklad("Gmina C", 6),)


def test_dwa_zaklady_w_tej_samej_gminie_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, "Gmina A", (_zaklad("Gmina B", 4), _zaklad("Gmina B", 2)))
    assert blad.value.kod == "cit.zaklad_ta_sama_gmina"
    assert blad.value.pole == "zaklady.1.gmina"


def test_ujemne_zatrudnienie_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, "Gmina A", (_zaklad("Gmina B", -1),))
    assert blad.value.kod == "cit.zaklad_zatrudnienie"
    assert blad.value.pole == "zaklady.0.zatrudnieni"


def test_brak_gminy_siedziby_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, " ", (_zaklad("Gmina B", 4),))
    assert blad.value.kod == "cit.zaklad_brak_danych"


def test_baza_nie_przyjmie_drugiego_czynnego_zakladu_w_gminie(k: Kontekst) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="baza.jest_czynny"):
        with transakcja(k.conn):
            baza_zaklady.dodaj(k.conn, 2026, _zaklad("Gmina B", 4), k.zegar.teraz())
            baza_zaklady.dodaj(k.conn, 2026, _zaklad("Gmina B", 2), k.zegar.teraz())


def test_gmina_bez_odpowiedzi_zostaje_pozycja_z_powodem(k: Kontekst) -> None:
    with transakcja(k.conn):
        baza_zaklady.dodaj(k.conn, 2026, _zaklad("Gmina B", 4), k.zegar.teraz())
    (pozycja,) = usluga_zaklady.zobowiazania_zaklady(k, OKRES_2027)
    assert pozycja.kwota is None
    assert pozycja.powod_braku_kwoty is not None
    assert pozycja.powod_braku_kwoty.kod == "cit.brak_odpowiedzi"


def test_zlozenie_zalatwia_pozycje(k: Kontekst) -> None:
    _zapisz(k, 2026, "Gmina A", (_zaklad("Gmina B", 4),))
    usluga_zaklady.odnotuj_zlozenie_zaklady(k, OdnotujZaklady(rok_kalendarzowy=2026, dzien=date(2027, 3, 20)))
    (pozycja,) = usluga_zaklady.zobowiazania_zaklady(k, OKRES_2027)
    assert pozycja.zalatwiono == date(2027, 3, 20)


def test_odrzucone_zlozenie_nie_zalatwia_pozycji(k: Kontekst) -> None:
    _zapisz(k, 2026, "Gmina A", (_zaklad("Gmina B", 4),))
    wynik = usluga_zaklady.odnotuj_zlozenie_zaklady(k, OdnotujZaklady(rok_kalendarzowy=2026, dzien=date(2027, 3, 20)))
    usluga_zlozenia.zmien_status_zlozenia(
        k, ZmienStatusZlozenia(zlozenie_id=wynik.id, status=StatusZlozenia.ODRZUCONE)
    )
    (pozycja,) = usluga_zaklady.zobowiazania_zaklady(k, OKRES_2027)
    assert pozycja.zalatwiono is None


# Rok sprzed początku przepisów zostaje w starym programie, więc termin 31.03.2026 nie daje pozycji.
def test_stan_sprzed_przepisow_nie_daje_pozycji(k: Kontekst) -> None:
    _zapisz(k, 2025, "Gmina A", (_zaklad("Gmina B", 4),))
    assert usluga_zaklady.zobowiazania_zaklady(k, OKRES_2026) == ()


def test_jdg_nie_dostaje_pozycji(k: Kontekst) -> None:
    firma = Firma(
        id="jdg-zaklady",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=JDG),),
    )
    jdg = replace(k, firma=firma)
    _zapisz(jdg, 2026, "Gmina A", (_zaklad("Gmina B", 4),))
    assert usluga_zaklady.zobowiazania_zaklady(jdg, OKRES_2027) == ()


def test_operacje_zaklady_maja_wlasciwe_skutki_i_cofniecia() -> None:
    skutki = {operacja.klucz: operacja.skutek.name for operacja in OPERACJE_ZAKLADY}
    assert skutki == {"cit.zaklady_zapisz": "ZAPIS", "cit.zaklady_pokaz": "ODCZYT", "cit.zaklady_zlozono": "ZAPIS"}
    cofniecia = {operacja.klucz: operacja.cofniecie for operacja in OPERACJE_ZAKLADY}
    assert cofniecia["cit.zaklady_zapisz"] == "Zapisz zakłady jeszcze raz."
