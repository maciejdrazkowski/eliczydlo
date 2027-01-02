"""Przelew na rachunek spoza wykazu VAT (N04-4-9): ryzyko za VAT dostawcy, dzień wykazu i oświadczenie banku.

Daty i progi są z tekstu art. 117ba Ordynacji i art. 96b ust. 2 ustawy o VAT oraz z terminu zawiadomienia z rdzenia.
Oczekiwane wyniki są wpisane ręcznie w testach, a nie wyliczone funkcjami testowanymi.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_usluga_zapisy
from eliczydlo.moduly.vat import usluga_przelew
from eliczydlo.moduly.vat.dane_przelew import DaneDniaWykazu, DaneRachunku, WynikWykazu, ZapiszRachunekBanku
from eliczydlo.moduly.vat.operacje import OPERACJE
from eliczydlo.moduly.vat.reguly_przelew import WYBOR_PRZELEW, WYBOR_WYKAZ_DZIEN
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
CECHY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
ZLECENIE = date(2027, 1, 5)
# Zawiadomienie składa się w 7 dni od pierwszej zapłaty: 5.01.2027 daje 12.01.2027 włącznie.
TERMIN_ZAWIADOMIENIA = date(2027, 1, 12)
DZIEN_ZAPYTANIA = date(2027, 1, 2)
RACHUNEK = "11111111111111111111111111"

BAZA = DaneRachunku(
    dostawca_czynny=True,
    kontrahent_przedsiebiorca=True,
    wartosc_transakcji=Decimal("20000"),
    wykaz=WynikWykazu.NIE_MA,
    mpp=False,
    rozlicza_nabywca=False,
    rachunek_banku_z_informacja=False,
    zlecenie=ZLECENIE,
    pierwsza_zaplata=ZLECENIE,
    zawiadomienie=None,
)


def _ocen(dane: DaneRachunku) -> Obliczenie:
    return policz(WYBOR_PRZELEW, dane, cechy=CECHY, na_dzien=dane.zlecenie, przepisy=PRZEPISY)


def _ryzyko(dane: DaneRachunku) -> bool:
    wartosc = _ocen(dane).ustalenie("ryzyko").wartosc
    assert isinstance(wartosc, bool)
    return wartosc


def _wykaz(dzien: date) -> Obliczenie:
    polecenie = DaneDniaWykazu(dzien=dzien, zapytanie=DZIEN_ZAPYTANIA)
    return policz(WYBOR_WYKAZ_DZIEN, polecenie, cechy=CECHY, na_dzien=DZIEN_ZAPYTANIA, przepisy=PRZEPISY)


def test_bez_wylaczenia_i_bez_zawiadomienia_jest_ryzyko() -> None:
    assert _ryzyko(BAZA) is True


def test_ryzyko_nosi_nazwe_z_opisu_kroku() -> None:
    assert _ocen(BAZA).ustalenie("ryzyko").nazwa == "Możesz odpowiadać za VAT dostawcy"


def test_termin_zawiadomienia_liczy_sie_od_pierwszej_zaplaty() -> None:
    # Ślad zapisuje termin pod krokiem `termin`, bo reguła podaje `jako="termin"`.
    termin = _ocen(BAZA).termin("termin")
    assert termin is not None
    assert termin.dzien == TERMIN_ZAWIADOMIENIA


@pytest.mark.parametrize(
    ("zawiadomienie", "ryzyko"),
    [
        (date(2027, 1, 5), False),
        (TERMIN_ZAWIADOMIENIA, False),
        (date(2027, 1, 13), True),
    ],
)
def test_zawiadomienie_w_terminie_wylacza_ryzyko(zawiadomienie: date, ryzyko: bool) -> None:
    assert _ryzyko(replace(BAZA, zawiadomienie=zawiadomienie)) is ryzyko


@pytest.mark.parametrize(
    ("wartosc", "ryzyko"),
    [
        (Decimal("15000"), False),
        (Decimal("15001"), True),
    ],
)
def test_prog_wartosci_transakcji_15000(wartosc: Decimal, ryzyko: bool) -> None:
    assert _ryzyko(replace(BAZA, wartosc_transakcji=wartosc)) is ryzyko


@pytest.mark.parametrize(
    ("zmiana",),
    [
        ({"dostawca_czynny": False},),
        ({"kontrahent_przedsiebiorca": False},),
        ({"mpp": True},),
        ({"rozlicza_nabywca": True},),
        ({"rachunek_banku_z_informacja": True},),
        ({"wykaz": WynikWykazu.JEST},),
    ],
)
def test_kazde_wylaczenie_konczy_bez_ryzyka(zmiana: dict[str, object]) -> None:
    assert _ryzyko(replace(BAZA, **zmiana)) is False


def test_wykaz_nieznany_to_odmowa_z_polem_wykaz() -> None:
    with pytest.raises(Odmowa) as blad:
        _ocen(replace(BAZA, wykaz=WynikWykazu.NIE_SPRAWDZONO))
    assert blad.value.kod == "vat.wykaz_nieznany"
    assert blad.value.pole == "wykaz"


def test_najwczesniejszy_dzien_wykazu_to_1_stycznia_piec_lat_wstecz() -> None:
    wynik = _wykaz(date(2022, 1, 1))
    assert wynik.ustalenie("dozwolony").wartosc is True


def test_dzien_przed_najwczesniejszym_to_odmowa_z_data_w_dalej() -> None:
    with pytest.raises(Odmowa) as blad:
        _wykaz(date(2021, 12, 31))
    assert blad.value.kod == "vat.wykaz_za_dawno"
    assert blad.value.pole == "dzien"
    assert blad.value.co_dalej == "Wybierz dzień od 01.01.2022."


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "firma.sqlite")
    yield kontekst_testowy(conn)
    conn.close()


def test_zapis_tak_obowiazuje_od_dnia_bez_konca(k: Kontekst) -> None:
    zapisane = usluga_przelew.zapisz_rachunek_banku(k, ZapiszRachunekBanku(RACHUNEK, date(2027, 1, 5), True))
    wpisy = rdzen_usluga_zapisy.oswiadczenia(k, "vat_rachunek_banku", Okres(date(2027, 1, 5), date(2027, 1, 5)))
    assert [(w.id, w.kod, w.od, w.wartosc) for w in wpisy] == [(zapisane.id, RACHUNEK, date(2027, 1, 5), "tak")]
    assert usluga_przelew.rachunek_banku(k, RACHUNEK, date(2027, 1, 4)) is None
    assert usluga_przelew.rachunek_banku(k, RACHUNEK, date(2027, 1, 5)) is True
    assert usluga_przelew.rachunek_banku(k, RACHUNEK, date(2040, 12, 31)) is True


def test_zapis_nie_daje_fałsz(k: Kontekst) -> None:
    usluga_przelew.zapisz_rachunek_banku(k, ZapiszRachunekBanku(RACHUNEK, date(2027, 1, 5), False))
    assert usluga_przelew.rachunek_banku(k, RACHUNEK, date(2027, 2, 1)) is False


def test_oswiadczenie_innego_rachunku_nie_wchodzi(k: Kontekst) -> None:
    usluga_przelew.zapisz_rachunek_banku(k, ZapiszRachunekBanku(RACHUNEK, date(2027, 1, 5), True))
    assert usluga_przelew.rachunek_banku(k, "22222222222222222222222222", date(2027, 1, 5)) is None


def test_dwa_oswiadczenia_na_ten_sam_dzien_to_odmowa(k: Kontekst) -> None:
    # Baza nie przyjmuje drugiego czynnego oświadczenia na ten sam rachunek, dopóki pierwsze nie zostanie cofnięte,
    # więc niejednoznaczny odczyt nie może powstać. Drugi zapis odmawia wyzwalaczem.
    usluga_przelew.zapisz_rachunek_banku(k, ZapiszRachunekBanku(RACHUNEK, date(2027, 1, 5), True))
    with pytest.raises(Odmowa) as blad:
        usluga_przelew.zapisz_rachunek_banku(k, ZapiszRachunekBanku(RACHUNEK, date(2027, 1, 5), False))
    assert blad.value.kod == "baza.jest_czynny"


def test_operacje_oceny_i_zapisu_maja_wlasciwy_skutek() -> None:
    po_kluczu = {operacja.klucz: operacja for operacja in OPERACJE}
    assert po_kluczu["vat.przelew_ocen"].skutek is Skutek.ODCZYT
    assert po_kluczu["vat.rachunek_banku_zapisz"].skutek is Skutek.ZAPIS
    assert po_kluczu["vat.rachunek_banku_zapisz"].cofniecie == "Cofnij oświadczenie na liście wpisów."
