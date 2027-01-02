"""Poprawka, zmniejszenie i dane nabywcy w ewidencji ryczałtu (N02-1-14): przykłady F1 do F8, F15 do F27 i F30.

Oczekiwane wartości są przepisane z tabeli przykładów, a nie z kodu. Reguły czyta prawdziwy zbiór przepisów.
Dzień programu to 15.07.2027, a dokumenty są z pierwszej połowy roku, więc nie są z przyszłości.
Kwoty w zapisie są w groszach, a w nawiasie przy teście podano złote.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from eliczydlo.moduly.ryczalt import operacje_poprawki
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, PozycjaPrzychodu
from eliczydlo.moduly.ryczalt.dane_poprawki import (
    PoprawPrzychod,
    PozycjaZmniejszenia,
    UzupelnijNabywce,
    ZmniejszPrzychod,
)
from eliczydlo.moduly.ryczalt.usluga import (
    dodaj_przychod,
    popraw_przychod,
    popraw_przychod_w_transakcji,
    podglad_popraw,
    podglad_zmniejsz,
    uzupelnij_nabywce,
    zmniejsz_przychod,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN_PROGRAMU = datetime(2027, 7, 15, 10, 0, tzinfo=UTC)
DATA_WPISU = date(2027, 5, 5)
DATA_ZMNIEJSZENIA = date(2027, 6, 20)
NUMER = "FV/1/2027"
SZEROKO = Okno(date(2026, 1, 1), None)

JDG_RYCZALT_CZYNNY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
JDG_RYCZALT_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_SKALA_KPIR_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "firma.sqlite")
    yield baza
    baza.close()


def _firma(cechy: Cechy) -> Firma:
    return Firma(id="firma-testowa", nazwa="Firma testowa", okresy=(OkresCech(okno=SZEROKO, cechy=cechy),))


def _kontekst(conn: sqlite3.Connection, firma: Firma) -> Kontekst:
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma, zegar=Zegar(DZIEN_PROGRAMU))


def _wpis(
    *pozycje: PozycjaPrzychodu,
    data: date = DATA_WPISU,
    zrodlo: ZrodloPrzychodu = ZrodloPrzychodu.DZIALALNOSC,
    numer: str = NUMER,
) -> DodajPrzychod:
    return DodajPrzychod(
        data_uzyskania=data,
        numer_dowodu=numer,
        zrodlo=zrodlo,
        bez_kontrahenta=None,
        nr_ksef=None,
        kontrahent_kraj=None,
        kontrahent_numer=None,
        data_otrzymania=None,
        uwagi=None,
        pozycje=pozycje,
    )


def _poz(punkt: Punkt, kwota: str, vat: str | None = None, powiazany: bool | None = None) -> PozycjaPrzychodu:
    return PozycjaPrzychodu(
        punkt=punkt,
        kwota=Decimal(kwota),
        vat_nalezny=None if vat is None else Decimal(vat),
        powiazany=powiazany,
    )


def _popraw(
    wpis_id: int,
    *,
    kwota: Decimal | None = None,
    punkt: Punkt | None = None,
    zrodlo: ZrodloPrzychodu | None = None,
) -> PoprawPrzychod:
    return PoprawPrzychod(
        wpis_id=wpis_id,
        powod="Omyłka",
        kwota=kwota,
        vat_nalezny=None,
        punkt=punkt,
        powiazany=None,
        zrodlo=zrodlo,
        kontrahent_kraj=None,
        kontrahent_numer=None,
    )


def _zmniejsz(*pozycje: PozycjaZmniejszenia, numer: str = "RAB/1", dzien: date = DATA_ZMNIEJSZENIA) -> ZmniejszPrzychod:
    return ZmniejszPrzychod(numer_dokumentu=numer, dzien_dokumentu=dzien, pozycje=pozycje)


def _rabat(wpis_id: int, kwota: str, vat: str | None = None, punkt_reszty: Punkt | None = None) -> PozycjaZmniejszenia:
    return PozycjaZmniejszenia(
        wpis_id=wpis_id,
        kwota=Decimal(kwota),
        vat_nalezny=None if vat is None else Decimal(vat),
        punkt_reszty=punkt_reszty,
    )


def _wiersze(conn: sqlite3.Connection, rodzaj: str = "przychod") -> list[tuple[int, str, str]]:
    # Wszystkie wiersze danego rodzaju wpisu, w kolejności zapisu: kwota w groszach, rodzaj zapisu, data.
    wiersze: list[tuple[int, str, str]] = conn.execute(
        "SELECT kwota_gr, rodzaj_zapisu, data_uzyskania FROM ryczalt_przychod WHERE rodzaj_wpisu = ? ORDER BY id",
        (rodzaj,),
    ).fetchall()
    return wiersze


def _suma_czynnych(conn: sqlite3.Connection, rodzaj: str = "przychod") -> int:
    # Czynny wiersz nie jest storno i nie ma storna, które wskazuje go przez `koryguje_id`.
    wynik: tuple[int] = conn.execute(
        "SELECT COALESCE(SUM(r.kwota_gr), 0) FROM ryczalt_przychod AS r "
        "WHERE r.rodzaj_wpisu = ? AND r.rodzaj_zapisu <> 'storno' AND NOT EXISTS "
        "(SELECT 1 FROM ryczalt_przychod AS s WHERE s.koryguje_id = r.id AND s.rodzaj_zapisu = 'storno')",
        (rodzaj,),
    ).fetchone()
    return wynik[0]


def _odmowa_popraw(k: Kontekst, p: PoprawPrzychod) -> Odmowa:
    with pytest.raises(Odmowa) as info:
        popraw_przychod(k, p)
    return info.value


def _odmowa_zmniejsz(k: Kontekst, p: ZmniejszPrzychod) -> Odmowa:
    with pytest.raises(Odmowa) as info:
        zmniejsz_przychod(k, p)
    return info.value


def _wpis_5000_z_rabatem_400(conn: sqlite3.Connection) -> tuple[Kontekst, int, int]:
    # Wspólny stan F3 do F5, F20 do F22: wpis 5 000 zł w firmie zwolnionej i rabat 400 zł z 20.06.
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "5000"))).wpisy[0]
    zmn_id = zmniejsz_przychod(k, _zmniejsz(_rabat(wpis_id, "400"))).wpisy[0]
    return k, wpis_id, zmn_id


# F1: wpis 10 000, poprawka na 1 000 daje storno -1 000 000 gr i nową kwotę 100 000 gr z tą samą datą; czynne 1 000 zł.
def test_f1_poprawka_storno_i_nowa_kwota(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "10000"))).wpisy[0]
    popraw_przychod(k, _popraw(wpis_id, kwota=Decimal("1000")))
    assert _wiersze(conn) == [
        (1000000, "pierwotny", "2027-05-05"),
        (-1000000, "storno", "2027-05-05"),
        (100000, "poprawka", "2027-05-05"),
    ]
    assert _suma_czynnych(conn) == 100000


# F2: samo storno wpisu 10 000 daje sumę 0.
def test_f2_samo_storno_daje_sume_zero(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "10000"))).wpisy[0]
    popraw_przychod(k, _popraw(wpis_id, kwota=None))
    assert _suma_czynnych(conn) == 0


# F2a: druga pełna korekta tego samego wpisu to odmowa `ryczalt.brak_wpisu`, a nie drugie storno z kwotą ujemną.
def test_f2a_druga_pelna_korekta_tego_samego_wpisu_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "10000"))).wpisy[0]
    popraw_przychod(k, _popraw(wpis_id, kwota=None))
    blad = _odmowa_popraw(k, _popraw(wpis_id, kwota=None))
    assert blad.kod == "ryczalt.brak_wpisu"
    assert blad.komunikat == "Nie ma takiego czynnego wpisu."
    assert _suma_czynnych(conn) == 0
    assert len(_wiersze(conn)) == 2


# F2b: pusta kwota pozycji zmniejszenia nie idzie do polecenia, a pozycja z kwotą zostaje.
# Formularz podaje pusty wiersz jako None, a typ pola tego nie oddaje, więc wartość wstawia się jawnie.
def test_f2b_pozycja_zmniejszenia_bez_kwoty_jest_odfiltrowana() -> None:
    pusta = PozycjaZmniejszenia(wpis_id=2, kwota=cast("Decimal", None), vat_nalezny=None, punkt_reszty=None)
    dokument = _zmniejsz(_rabat(1, "300"), pusta)
    wynik = operacje_poprawki._bez_pustych(dokument)
    assert [poz.wpis_id for poz in wynik.pozycje] == [1]


# F3: wpis 5 000 z 5.05, rabat 400 z 20.06 to zmniejszenie −40 000 gr z datą 20.06.
def test_f3_rabat_zapisuje_ujemny_wiersz_z_data_dokumentu(conn: sqlite3.Connection) -> None:
    _, _, zmn_id = _wpis_5000_z_rabatem_400(conn)
    assert _wiersze(conn, "zmniejszenie") == [(-40000, "pierwotny", "2027-06-20")]
    assert zmn_id > 0


# F4: po rabacie 400 rabat 4 601 jest za duży, a 4 600 mieści się w wpisie 5 000.
def test_f4_rabat_na_granicy_wpisu(conn: sqlite3.Connection) -> None:
    k, wpis_id, _ = _wpis_5000_z_rabatem_400(conn)
    blad = _odmowa_zmniejsz(k, _zmniejsz(_rabat(wpis_id, "4601"), numer="RAB/2"))
    assert blad.kod == "ryczalt.zmniejszenie_za_duze"
    assert blad.pole == "pozycje.0.kwota"
    zmniejsz_przychod(k, _zmniejsz(_rabat(wpis_id, "4600"), numer="RAB/3"))
    # Z wpisu nic nie zostaje: przychód minus wszystkie czynne zmniejszenia.
    assert _suma_czynnych(conn) + _suma_czynnych(conn, "zmniejszenie") == 0


# F5: poprawka wpisu, który ma zmniejszenia, to `ryczalt.wpis_ma_zmniejszenia`.
def test_f5_poprawka_wpisu_z_zmniejszeniem_odmawia(conn: sqlite3.Connection) -> None:
    k, wpis_id, _ = _wpis_5000_z_rabatem_400(conn)
    blad = _odmowa_popraw(k, _popraw(wpis_id, kwota=Decimal("4000")))
    assert blad.kod == "ryczalt.wpis_ma_zmniejszenia"
    assert _suma_czynnych(conn) + _suma_czynnych(conn, "zmniejszenie") == 460000


# F6: rabat do najmu prywatnego to `ryczalt.najem_bez_zmniejszen`.
def test_f6_rabat_do_najmu_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    najem_id = dodaj_przychod(
        k, _wpis(_poz(Punkt.P4, "2000", powiazany=False), zrodlo=ZrodloPrzychodu.NAJEM_PRYWATNY)
    ).wpisy[0]
    blad = _odmowa_zmniejsz(k, _zmniejsz(_rabat(najem_id, "100")))
    assert blad.kod == "ryczalt.najem_bez_zmniejszen"


# F7: dokument z 4.05 do wpisu z 5.05 to `ryczalt.data_dokumentu`.
def test_f7_dokument_wczesniejszy_niz_wpis_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "5000"))).wpisy[0]
    blad = _odmowa_zmniejsz(k, _zmniejsz(_rabat(wpis_id, "100"), dzien=date(2027, 5, 4)))
    assert blad.kod == "ryczalt.data_dokumentu"
    assert blad.pole == "dzien_dokumentu"


# F8: wpis z 2026 r., od 1.01.2027 skala, rabat z 10.02.2027 dostaje datę 31.12.2026, bo tego dnia była ewidencja.
def test_f8_rabat_po_zmianie_formy_wpada_na_koniec_ewidencji(conn: sqlite3.Connection) -> None:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(
            OkresCech(okno=Okno(date(2026, 1, 1), date(2026, 12, 31)), cechy=JDG_RYCZALT_CZYNNY),
            OkresCech(okno=Okno(date(2027, 1, 1), None), cechy=JDG_SKALA_KPIR_ZWOLNIONY),
        ),
    )
    k = _kontekst(conn, firma)
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "2000", "230"), data=date(2026, 11, 10))).wpisy[0]
    zmniejsz_przychod(k, _zmniejsz(_rabat(wpis_id, "123", "23"), dzien=date(2027, 2, 10)))
    assert _wiersze(conn, "zmniejszenie") == [(-10000, "pierwotny", "2026-12-31")]


# F15: wpis już wycofany to `ryczalt.brak_wpisu`.
def test_f15_wycofany_wpis_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "10000"))).wpisy[0]
    popraw_przychod(k, _popraw(wpis_id, kwota=None))
    blad = _odmowa_zmniejsz(k, _zmniejsz(_rabat(wpis_id, "100")))
    assert blad.kod == "ryczalt.brak_wpisu"


# F16: JDG czynna, rabat 123 z VAT 23 to −10 000 gr.
def test_f16_rabat_czynnego_podatnika_odejmuje_vat(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_CZYNNY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "2000", "230"))).wpisy[0]
    zmniejsz_przychod(k, _zmniejsz(_rabat(wpis_id, "123", "23")))
    assert _wiersze(conn, "zmniejszenie") == [(-10000, "pierwotny", "2027-06-20")]


# F17: faktura z E3 (P5 100 i P7 200), jeden dokument z rabatem 10 i 20, to dwa wiersze z jednym numerem.
def test_f17_jeden_dokument_dwa_wiersze_wspolny_numer(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpisy = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "100"), _poz(Punkt.P7, "200"))).wpisy
    zmniejsz_przychod(k, _zmniejsz(_rabat(wpisy[0], "10"), _rabat(wpisy[1], "20"), numer="RAB/17"))
    numery: list[tuple[int, str, int | None]] = conn.execute(
        "SELECT kwota_gr, numer_dowodu, dotyczy_id FROM ryczalt_przychod WHERE rodzaj_wpisu = 'zmniejszenie' ORDER BY id"
    ).fetchall()
    assert numery == [(-1000, "RAB/17", wpisy[0]), (-2000, "RAB/17", wpisy[1])]


# F18: faktura z E3, poprawka P5 ze 100 na 90 to −10 000 i 9 000 gr; P7 bez zmian; numer dowodu nie odmawia.
def test_f18_poprawka_pozycji_nie_sprawdza_numeru(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpisy = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "100"), _poz(Punkt.P7, "200"))).wpisy
    popraw_przychod(k, _popraw(wpisy[0], kwota=Decimal("90")))
    assert _wiersze(conn) == [
        (10000, "pierwotny", "2027-05-05"),
        (20000, "pierwotny", "2027-05-05"),
        (-10000, "storno", "2027-05-05"),
        (9000, "poprawka", "2027-05-05"),
    ]
    assert _suma_czynnych(conn) == 29000


# F19: wpis zapisany w ryczałcie, potem skala od 1.01.2027. Samo storno daje sumę 0, poprawka kwoty to `tylko_najem`.
def test_f19_po_zmianie_formy_storno_przechodzi_poprawka_odmawia(conn: sqlite3.Connection) -> None:
    wpis_id = dodaj_przychod(
        _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY)), _wpis(_poz(Punkt.P5, "10000"))
    ).wpisy[0]
    k_skala = _kontekst(conn, _firma(JDG_SKALA_KPIR_ZWOLNIONY))
    blad = _odmowa_popraw(k_skala, _popraw(wpis_id, kwota=Decimal("1000")))
    assert blad.kod == "ryczalt.tylko_najem"
    assert _suma_czynnych(conn) == 1000000
    popraw_przychod(k_skala, _popraw(wpis_id, kwota=None))
    assert _suma_czynnych(conn) == 0


# F20: po rabacie 400 poprawka na 300 daje 40 000 i −30 000 gr; z wpisu 5 000 zostaje 4 700 zł.
def test_f20_poprawka_rabatu_zmienia_tylko_zmniejszenie(conn: sqlite3.Connection) -> None:
    k, wpis_id, zmn_id = _wpis_5000_z_rabatem_400(conn)
    popraw_przychod(k, _popraw(zmn_id, kwota=Decimal("300")))
    assert _wiersze(conn, "zmniejszenie") == [
        (-40000, "pierwotny", "2027-06-20"),
        (40000, "storno", "2027-06-20"),
        (-30000, "poprawka", "2027-06-20"),
    ]
    assert _suma_czynnych(conn) + _suma_czynnych(conn, "zmniejszenie") == 470000


# F21: po rabacie 400 poprawka na 5 000 jest zapisem, a 5 001 to `ryczalt.zmniejszenie_za_duze`.
def test_f21_poprawka_rabatu_do_granicy_wpisu(conn: sqlite3.Connection) -> None:
    k, _, zmn_id = _wpis_5000_z_rabatem_400(conn)
    blad = _odmowa_popraw(k, _popraw(zmn_id, kwota=Decimal("5001")))
    assert blad.kod == "ryczalt.zmniejszenie_za_duze"
    assert blad.pole == "kwota"
    popraw_przychod(k, _popraw(zmn_id, kwota=Decimal("5000")))
    assert _suma_czynnych(conn, "zmniejszenie") == -500000


# F22: poprawka rabatu z podanym punktem to `ryczalt.zmniejszenie_dziedziczy`.
def test_f22_zmniejszenie_nie_zmienia_punktu(conn: sqlite3.Connection) -> None:
    k, _, zmn_id = _wpis_5000_z_rabatem_400(conn)
    blad = _odmowa_popraw(k, _popraw(zmn_id, kwota=Decimal("300"), punkt=Punkt.P4))
    assert blad.kod == "ryczalt.zmniejszenie_dziedziczy"
    assert blad.pole == "punkt"


# F23: najem P4 2 000 zmieniony na działalność, kwota 2 000: −200 000 gr najmu i 200 000 gr działalności, ta sama data.
def test_f23_zmiana_zrodla_przenosi_kwote_jednym_zapisem(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    najem_id = dodaj_przychod(
        k, _wpis(_poz(Punkt.P4, "2000", powiazany=False), zrodlo=ZrodloPrzychodu.NAJEM_PRYWATNY)
    ).wpisy[0]
    popraw_przychod(k, _popraw(najem_id, kwota=Decimal("2000"), zrodlo=ZrodloPrzychodu.DZIALALNOSC))
    wiersze: list[tuple[int, str, str, str]] = conn.execute(
        "SELECT kwota_gr, rodzaj_zapisu, zrodlo, data_uzyskania FROM ryczalt_przychod ORDER BY id"
    ).fetchall()
    assert wiersze == [
        (200000, "pierwotny", "najem_prywatny", "2027-05-05"),
        (-200000, "storno", "najem_prywatny", "2027-05-05"),
        (200000, "poprawka", "dzialalnosc", "2027-05-05"),
    ]


# F24: nabywca uzupełniony przy pustych danych nie zmienia kwoty ani liczby wierszy; drugi raz to `ryczalt.nabywca_juz_ustalony`.
def test_f24_nabywca_uzupelniany_raz(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "10000"))).wpisy[0]
    uzupelnij_nabywce(k, UzupelnijNabywce(wpis_id=wpis_id, kontrahent_kraj="PL", kontrahent_numer="5260001246", nr_ksef=None))
    assert _wiersze(conn) == [(1000000, "pierwotny", "2027-05-05")]
    wiersz: tuple[str, str, int] = conn.execute(
        "SELECT kontrahent_kraj, kontrahent_numer, bez_kontrahenta FROM ryczalt_przychod WHERE id = ?", (wpis_id,)
    ).fetchone()
    assert wiersz == ("PL", "5260001246", 0)
    blad = _odmowa_popraw_nabywcy(k, UzupelnijNabywce(wpis_id=wpis_id, kontrahent_kraj="PL", kontrahent_numer="5260001246", nr_ksef=None))
    assert blad.kod == "ryczalt.nabywca_juz_ustalony"
    assert _wiersze(conn) == [(1000000, "pierwotny", "2027-05-05")]


def _odmowa_popraw_nabywcy(k: Kontekst, p: UzupelnijNabywce) -> Odmowa:
    with pytest.raises(Odmowa) as info:
        uzupelnij_nabywce(k, p)
    return info.value


# F25: dokument o numerze już użytym to `ryczalt.dowod_juz_jest`, a dokument bez pozycji to `ryczalt.brak_pozycji`.
def test_f25_numer_dokumentu_i_brak_pozycji(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "5000"))).wpisy[0]
    blad = _odmowa_zmniejsz(k, _zmniejsz(_rabat(wpis_id, "100"), numer=NUMER))
    assert blad.kod == "ryczalt.dowod_juz_jest"
    assert blad.pole == "numer_dokumentu"
    blad = _odmowa_zmniejsz(k, _zmniejsz())
    assert blad.kod == "ryczalt.brak_pozycji"
    assert blad.pole == "pozycje"


# F26: JDG czynna do 31.12.2026, od 1.01.2027 zwolniona. Wpis z 2026 r., rabat 123 z VAT 23 z 10.02.2027: −10 000 gr z datą 10.02.2027.
def test_f26_rabat_po_zmianie_vat_liczy_sie_z_wpisu(conn: sqlite3.Connection) -> None:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(
            OkresCech(okno=Okno(date(2025, 1, 1), date(2026, 12, 31)), cechy=JDG_RYCZALT_CZYNNY),
            OkresCech(okno=Okno(date(2027, 1, 1), None), cechy=JDG_RYCZALT_ZWOLNIONY),
        ),
    )
    k = _kontekst(conn, firma)
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "2000", "230"), data=date(2026, 6, 1))).wpisy[0]
    zmniejsz_przychod(k, _zmniejsz(_rabat(wpis_id, "123", "23"), dzien=date(2027, 2, 10)))
    assert _wiersze(conn, "zmniejszenie") == [(-10000, "pierwotny", "2027-02-10")]


# F27: jeden dokument, dwie pozycje po 60 do wpisu 100: `ryczalt.zmniejszenie_za_duze` na `pozycje.1.kwota`.
def test_f27_dwie_pozycje_do_jednego_wpisu_przekraczaja_wpis(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "100"))).wpisy[0]
    blad = _odmowa_zmniejsz(k, _zmniejsz(_rabat(wpis_id, "60"), _rabat(wpis_id, "60")))
    assert blad.kod == "ryczalt.zmniejszenie_za_duze"
    assert blad.pole == "pozycje.1.kwota"
    assert _wiersze(conn, "zmniejszenie") == []


# F30: `popraw_przychod_w_transakcji` w transakcji wołającego: wpis 1 000, kwota pusta. Po cofnięciu transakcji czynne 1 000 zł.
def test_f30_poprawka_w_cudzej_transakcji_cofa_sie_razem_z_nia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "1000"))).wpisy[0]
    w_transakcji: list[tuple[int, int]] = []
    with pytest.raises(RuntimeError), transakcja(conn):
        popraw_przychod_w_transakcji(k, _popraw(wpis_id, kwota=None))
        w_transakcji.append((_suma_czynnych(conn), len(_wiersze(conn))))
        raise RuntimeError("Wołający cofa swoją transakcję.")
    assert w_transakcji == [(0, 2)]
    assert _suma_czynnych(conn) == 100000
    assert len(_wiersze(conn)) == 1


# Podgląd zmniejszenia nie zapisuje niczego i pokazuje wpisy, których dotyczy.
def test_podglad_zmniejszenia_nie_zapisuje(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "5000"))).wpisy[0]
    podglad = podglad_zmniejsz(k, _zmniejsz(_rabat(wpis_id, "400")))
    assert podglad.razem == Decimal("-400")
    assert [w.id for w in podglad.wpisy] == [wpis_id]
    assert _wiersze(conn, "zmniejszenie") == []


# F31: dowód wpisany z błędną datą, storno i ponowne wpisanie z dobrą datą. Numer nie jest już zajęty po storno.
def test_f31_dowod_po_storno_wpisuje_sie_od_nowa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "5000"), data=date(2027, 5, 4))).wpisy[0]
    popraw_przychod(k, _popraw(wpis_id, kwota=None))
    dodaj_przychod(k, _wpis(_poz(Punkt.P5, "5000"), data=DATA_WPISU))
    assert _suma_czynnych(conn) == 500000


# F32: zmniejszenie z 2.01.2027 poprawione na 246 zł z VAT 46. VAT z dnia sprzedaży 10.11.2026 (firma czynna).
# Zapis to −200 zł, a nie odmowa `vat_u_zwolnionego` z dnia zmniejszenia.
def test_f32_poprawka_zmniejszenia_bierze_vat_z_dnia_sprzedazy(conn: sqlite3.Connection) -> None:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(
            OkresCech(okno=Okno(date(2026, 1, 1), date(2026, 12, 31)), cechy=JDG_RYCZALT_CZYNNY),
            OkresCech(okno=Okno(date(2027, 1, 1), None), cechy=JDG_RYCZALT_ZWOLNIONY),
        ),
    )
    k = _kontekst(conn, firma)
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "2000", "230"), data=date(2026, 11, 10))).wpisy[0]
    zmn_id = zmniejsz_przychod(k, _zmniejsz(_rabat(wpis_id, "123", "23"), dzien=date(2027, 1, 2))).wpisy[0]
    assert _suma_czynnych(conn, "zmniejszenie") == -10000
    popraw = PoprawPrzychod(
        wpis_id=zmn_id,
        powod="Omyłka",
        kwota=Decimal("246"),
        vat_nalezny=Decimal("46"),
        punkt=None,
        powiazany=None,
        zrodlo=None,
        kontrahent_kraj=None,
        kontrahent_numer=None,
    )
    popraw_przychod(k, popraw)
    assert _suma_czynnych(conn, "zmniejszenie") == -20000


# F33: poprawka wpisu działalności na najem prywatny w punkcie 5 to `ryczalt.najem_zly_punkt`, a wpis zostaje bez zmian.
def test_f33_poprawka_na_najem_w_zlym_punkcie_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    wpis_id = dodaj_przychod(k, _wpis(_poz(Punkt.P5, "3000"))).wpisy[0]
    blad = _odmowa_popraw(k, _popraw(wpis_id, kwota=Decimal("3000"), zrodlo=ZrodloPrzychodu.NAJEM_PRYWATNY))
    assert blad.kod == "ryczalt.najem_zly_punkt"
    assert _wiersze(conn) == [(300000, "pierwotny", "2027-05-05")]


# F34: firma przeszła na podatek liniowy wstecz. Podgląd storna pokazuje punkt wpisu, a samo storno przechodzi.
def test_f34_podglad_po_zmianie_formy_wstecz_pokazuje_punkt(conn: sqlite3.Connection) -> None:
    wpis_id = dodaj_przychod(_kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY)), _wpis(_poz(Punkt.P5, "10000"))).wpisy[0]
    liniowy = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.ZWOLNIONY)
    k_liniowy = _kontekst(conn, _firma(liniowy))
    podglad = podglad_popraw(k_liniowy, _popraw(wpis_id, kwota=None))
    assert podglad.wpis.stawka == "punkt 5"
    popraw_przychod(k_liniowy, _popraw(wpis_id, kwota=None))
    assert _suma_czynnych(conn) == 0
