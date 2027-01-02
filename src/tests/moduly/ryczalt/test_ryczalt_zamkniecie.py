"""Zamknięcie ewidencji ryczałtu za miesiąc i rok (N02-1-21): przykłady ZM1 do ZM14 z opisu kroku i ich przyjęcie.

Oczekiwane wartości są przepisane z tabeli przykładów i z odmów w opisie kroku, a nie z kodu. Dzień programu to
10.03.2027, więc wszystkie zamykane miesiące z 2026 i 2027 są już zakończone, a marzec 2027 jeszcze trwa.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_zamkniecie import KsiegaZamykana
from eliczydlo.moduly.rdzen.usluga_zamkniecie import zamkniecia
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import DodajPrzychod, PozycjaPrzychodu, RodzajWpisu
from eliczydlo.moduly.ryczalt.dane_poprawki import UzupelnijNabywce
from eliczydlo.moduly.ryczalt.dane_zamkniecie import (
    OtworzMiesiac,
    OtworzRok,
    PodgladZamkniecia,
    WierszSumy,
    ZamknijMiesiac,
    ZamknijRok,
)
from eliczydlo.moduly.ryczalt.operacje_zamkniecie import OPERACJE_ZAMKNIECIA
from eliczydlo.moduly.ryczalt.usluga import (
    dodaj_przychod,
    miesiace_otwarte,
    otworz_miesiac,
    otworz_rok,
    podglad_zamknij_miesiac,
    rok_zamkniety,
    uzupelnij_nabywce,
    zamknij_miesiac,
    zamknij_miesiac_w_transakcji,
    zamknij_rok,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.dziennik import wpisy_polecenia
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN_PROGRAMU = datetime(2027, 3, 10, 10, 0, tzinfo=UTC)
SZEROKO = Okno(date(2026, 1, 1), None)
JDG_RYCZALT_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_SKALA_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
NUMER = "FV/1/2027"
STYCZEN_2027 = Okres.miesiac(2027, 1)
LUTY_2027 = Okres.miesiac(2027, 2)
MARZEC_2027 = Okres.miesiac(2027, 3)
ROK_2026 = Okres.rok(2026)
# Skrót pustej listy wierszy okresu: zamknięcie pustego miesiąca ma sumę z pustej listy.
SUMA_PUSTEGO = hashlib.sha256(b"[]").hexdigest()


class _Wycofaj(Exception):
    """Wyjątek, który cofa transakcję wołającego w teście."""


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "zamkniecie.sqlite")
    yield baza
    baza.close()


def _firma(cechy: Cechy, okno: Okno = SZEROKO) -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=okno, cechy=cechy),),
    )


def _kontekst(conn: sqlite3.Connection, firma: Firma) -> Kontekst:
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma, zegar=Zegar(DZIEN_PROGRAMU))


def _poz(punkt: Punkt, kwota: str) -> PozycjaPrzychodu:
    return PozycjaPrzychodu(punkt=punkt, kwota=Decimal(kwota), vat_nalezny=None, powiazany=None)


def _dowod(data: date, *pozycje: PozycjaPrzychodu, numer: str = NUMER) -> DodajPrzychod:
    return DodajPrzychod(
        data_uzyskania=data,
        numer_dowodu=numer,
        zrodlo=ZrodloPrzychodu.DZIALALNOSC,
        bez_kontrahenta=None,
        nr_ksef=None,
        kontrahent_kraj=None,
        kontrahent_numer=None,
        data_otrzymania=None,
        uwagi=None,
        pozycje=pozycje,
        korekta_zwiekszajaca=False,
    )


def _zamknij_miesiace_roku(k: Kontekst, rok: int, do_miesiaca: int) -> None:
    for miesiac in range(1, do_miesiaca + 1):
        zamknij_miesiac(k, ZamknijMiesiac(Okres.miesiac(rok, miesiac)))


def test_zm1_zamkniecie_miesiaca_z_dwiema_stawkami(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    dodaj_przychod(k, _dowod(date(2027, 1, 15), _poz(Punkt.P5, "1000"), _poz(Punkt.P7, "200")))
    podglad = podglad_zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    assert podglad.wedlug_stawek == "8,5 %: 1 000,00 zł; 3 %: 200,00 zł"
    assert podglad.suma == Decimal("1200")
    assert podglad.liczba_wpisow == 2
    wynik = zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    zamkniete = zamkniecia(k, "ryczalt", STYCZEN_2027)
    assert [zamkniecie.id for zamkniecie in zamkniete] == [wynik.id]
    assert zamkniete[0].ksiega is KsiegaZamykana.RYCZALT
    assert "ryczalt.zamknij_miesiac" in {wpis.operacja for wpis in wpisy_polecenia(conn, ID_POLECENIA_TESTOWY)}


def test_zm2_luty_gdy_styczen_jeszcze_otwarty(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    with pytest.raises(Odmowa) as blad:
        zamknij_miesiac(k, ZamknijMiesiac(LUTY_2027))
    assert blad.value.kod == "ryczalt.poprzedni_otwarty"
    assert blad.value.komunikat == "Wcześniejszy miesiąc jest otwarty: 01.2027."


def test_zm3_marzec_jeszcze_trwa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    _zamknij_miesiace_roku(k, 2027, 2)
    with pytest.raises(Odmowa) as blad:
        zamknij_miesiac(k, ZamknijMiesiac(MARZEC_2027))
    assert blad.value.kod == "ryczalt.miesiac_trwa"
    assert blad.value.co_dalej == "Zamknij go po 31.03.2027."


def test_zm4_styczen_drugi_raz_odmawia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    with pytest.raises(Odmowa) as blad:
        zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    assert blad.value.kod == "ryczalt.miesiac_juz_zamkniety"


def test_zm5_pusty_luty_po_styczniu_zamyka_sie_z_suma_pustego(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    podglad = podglad_zamknij_miesiac(k, ZamknijMiesiac(LUTY_2027))
    assert podglad.liczba_wpisow == 0
    assert podglad.suma == Decimal(0)
    zamknij_miesiac(k, ZamknijMiesiac(LUTY_2027))
    assert [zamkniecie.suma_kontrolna for zamkniecie in zamkniecia(k, "ryczalt", LUTY_2027)] == [SUMA_PUSTEGO]


def test_zm6_otwarcie_od_ostatniego_okresu(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    zamknij_miesiac(k, ZamknijMiesiac(LUTY_2027))
    with pytest.raises(Odmowa) as blad:
        otworz_miesiac(k, OtworzMiesiac(STYCZEN_2027, "Korekta stycznia"))
    assert blad.value.kod == "ryczalt.pozniejszy_zamkniety"
    assert blad.value.komunikat == "Późniejszy miesiąc albo rok jest zamknięty: 02.2027."
    otworz_miesiac(k, OtworzMiesiac(LUTY_2027, "Korekta lutego"))
    assert zamkniecia(k, "ryczalt", LUTY_2027) == ()
    with pytest.raises(Odmowa) as blad:
        otworz_miesiac(k, OtworzMiesiac(MARZEC_2027, "Korekta marca"))
    assert blad.value.kod == "ryczalt.miesiac_nie_zamkniety"


def test_zm7_otwarcie_bez_powodu_odmawia_i_nic_nie_otwiera(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    zamknij_miesiac(k, ZamknijMiesiac(LUTY_2027))
    with pytest.raises(Odmowa) as blad:
        otworz_miesiac(k, OtworzMiesiac(LUTY_2027, "   "))
    assert blad.value.kod == "rdzen.brak_powodu"
    assert len(zamkniecia(k, "ryczalt", LUTY_2027)) == 1


def test_zm8_wpis_w_zamknietym_miesiacu_odmawia_w_bazie(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    dodaj_przychod(k, _dowod(date(2027, 1, 10), _poz(Punkt.P5, "1000")))
    zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    with pytest.raises(sqlite3.IntegrityError, match="baza.okres_zamkniety"):
        dodaj_przychod(k, _dowod(date(2027, 1, 15), _poz(Punkt.P5, "1000"), numer="FV/2/2027"))


def test_zm8_uzupelnienie_nabywcy_po_zamknieciu_zapisuje_sie(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    dodaj_przychod(k, _dowod(date(2027, 1, 15), _poz(Punkt.P5, "1000")))
    zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    uzupelnij_nabywce(k, UzupelnijNabywce(wpis_id=1, kontrahent_kraj="PL", kontrahent_numer="5260001246"))
    wiersz = conn.execute("SELECT kontrahent_kraj, kontrahent_numer FROM ryczalt_przychod WHERE id = 1").fetchone()
    assert tuple(wiersz) == ("PL", "5260001246")


def test_zm8_nabywca_nie_zmienia_sumy_kontrolnej(conn: sqlite3.Connection, tmp_path: Path) -> None:
    firma = _firma(JDG_RYCZALT_ZWOLNIONY)
    k = _kontekst(conn, firma)
    dodaj_przychod(k, _dowod(date(2027, 1, 15), _poz(Punkt.P5, "1000")))
    zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    suma_bez_nabywcy = zamkniecia(k, "ryczalt", STYCZEN_2027)[0].suma_kontrolna

    druga = baza_testowa(tmp_path / "druga.sqlite")
    try:
        k2 = _kontekst(druga, firma)
        dodaj_przychod(k2, _dowod(date(2027, 1, 15), _poz(Punkt.P5, "1000")))
        uzupelnij_nabywce(k2, UzupelnijNabywce(wpis_id=1, kontrahent_kraj="PL", kontrahent_numer="5260001246"))
        zamknij_miesiac(k2, ZamknijMiesiac(STYCZEN_2027))
        suma_z_nabywca = zamkniecia(k2, "ryczalt", STYCZEN_2027)[0].suma_kontrolna
    finally:
        druga.close()
    assert suma_z_nabywca == suma_bez_nabywcy


def test_suma_kontrolna_z_wierszy_okresu_w_kolejnosci(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    dodaj_przychod(k, _dowod(date(2027, 1, 15), _poz(Punkt.P5, "1000"), _poz(Punkt.P7, "200")))
    zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    oczekiwana = hashlib.sha256(
        do_json(
            (
                WierszSumy(
                    id=1,
                    data_uzyskania=date(2027, 1, 15),
                    numer_dowodu=NUMER,
                    rodzaj_wpisu=RodzajWpisu.PRZYCHOD,
                    zrodlo=ZrodloPrzychodu.DZIALALNOSC,
                    punkt=Punkt.P5,
                    kwota=Decimal("1000.00"),
                ),
                WierszSumy(
                    id=2,
                    data_uzyskania=date(2027, 1, 15),
                    numer_dowodu=NUMER,
                    rodzaj_wpisu=RodzajWpisu.PRZYCHOD,
                    zrodlo=ZrodloPrzychodu.DZIALALNOSC,
                    punkt=Punkt.P7,
                    kwota=Decimal("200.00"),
                ),
            )
        ).encode("utf-8")
    ).hexdigest()
    assert zamkniecia(k, "ryczalt", STYCZEN_2027)[0].suma_kontrolna == oczekiwana


def test_zm9_rok_z_otwartym_grudniem_odmawia_a_po_zamknieciu_grudnia_zamyka(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY, SZEROKO))
    _zamknij_miesiace_roku(k, 2026, 11)
    with pytest.raises(Odmowa) as blad:
        zamknij_rok(k, ZamknijRok(2026))
    assert blad.value.kod == "ryczalt.miesiace_otwarte"
    assert blad.value.komunikat == "Otwarte miesiące: 12.2026."
    zamknij_miesiac(k, ZamknijMiesiac(Okres.miesiac(2026, 12)))
    zamknij_rok(k, ZamknijRok(2026))
    with pytest.raises(Odmowa) as blad:
        zamknij_rok(k, ZamknijRok(2026))
    assert blad.value.kod == "ryczalt.rok_juz_zamkniety"


def test_zm10_otwarcie_roku_2026_i_niezamknietego_2027(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY, SZEROKO))
    _zamknij_miesiace_roku(k, 2026, 12)
    zamknij_rok(k, ZamknijRok(2026))
    otworz_rok(k, OtworzRok(2026, "Korekta roku"))
    assert rok_zamkniety(k, 2026) is False
    with pytest.raises(Odmowa) as blad:
        otworz_rok(k, OtworzRok(2027, "Korekta roku"))
    assert blad.value.kod == "ryczalt.rok_nie_zamkniety"
    assert blad.value.komunikat == "Rok 2027 nie jest zamknięty."


def test_zm11_jdg_na_skali_nie_ma_ewidencji_do_zamkniecia(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_SKALA_KPIR))
    with pytest.raises(Odmowa) as blad:
        zamknij_miesiac(k, ZamknijMiesiac(STYCZEN_2027))
    assert blad.value.kod == "ryczalt.miesiac_bez_ewidencji"
    assert blad.value.pole == "miesiac"


def test_zm12_ewidencja_od_maja_ma_osiem_miesiecy(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY, Okno(date(2026, 5, 10), None)))
    otwarte = miesiace_otwarte(k, 2026)
    assert len(otwarte) == 8
    assert otwarte[0] == Okres.miesiac(2026, 5)
    assert otwarte[-1] == Okres.miesiac(2026, 12)


def test_zm13_zamkniecie_w_transakcji_ktora_sie_cofa(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY))
    numer: list[int] = []
    with pytest.raises(_Wycofaj):
        with transakcja(k.conn):
            numer.append(zamknij_miesiac_w_transakcji(k, Okres.miesiac(2026, 1)))
            assert [zamkniecie.id for zamkniecie in zamkniecia(k, "ryczalt", Okres.miesiac(2026, 1))] == numer
            raise _Wycofaj
    assert len(numer) == 1 and numer[0] > 0
    assert zamkniecia(k, "ryczalt", Okres.miesiac(2026, 1)) == ()


def test_zm14_rok_zamkniety_dopiero_po_zamknieciu_roku(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn, _firma(JDG_RYCZALT_ZWOLNIONY, SZEROKO))
    assert rok_zamkniety(k, 2026) is False
    _zamknij_miesiace_roku(k, 2026, 12)
    assert rok_zamkniety(k, 2026) is False
    zamknij_rok(k, ZamknijRok(2026))
    assert rok_zamkniety(k, 2026) is True


def test_operacje_zamkniecia_maja_cztery_klucze_i_przepisanie_roku() -> None:
    klucze = {operacja.klucz for operacja in OPERACJE_ZAMKNIECIA}
    assert klucze == {
        "ryczalt.zamknij_miesiac",
        "ryczalt.otworz_miesiac",
        "ryczalt.zamknij_rok",
        "ryczalt.otworz_rok",
    }
    zamkniecie_roku = next(operacja for operacja in OPERACJE_ZAMKNIECIA if operacja.klucz == "ryczalt.zamknij_rok")
    assert zamkniecie_roku.potwierdzenie is not None
    przepisz = zamkniecie_roku.potwierdzenie.przepisz
    assert przepisz is not None
    podglad = PodgladZamkniecia(
        okres=ROK_2026,
        liczba_wpisow=0,
        suma=Decimal(0),
        suma_najmu=Decimal(0),
        wedlug_stawek="",
        bez_stawki=Decimal(0),
        skutki=(),
    )
    assert przepisz(podglad) == "2026"
