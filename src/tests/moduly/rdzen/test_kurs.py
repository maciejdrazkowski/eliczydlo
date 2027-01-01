"""Kursy walut: kurs średni NBP za dzień, wpis ręczny, kursy roczne do zwolnienia SME i cofanie.

Każdy punkt przyjęcia K1 do K28 z przykładów N14 ma osobny test. Dzisiaj w teście to 8 stycznia 2027 r.
Sieci nie ma: port NBP w testach to atrapa, a test portu HTTP podmienia `urlopen`.
"""

from __future__ import annotations

import json
import sqlite3
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Self

import pytest

from eliczydlo.moduly.rdzen import port_nbp, usluga, usluga_kurs
from eliczydlo.moduly.rdzen.dane_kurs import (
    CelKursu,
    CofnijKurs,
    KursNbp,
    KursRoku,
    PobierzKurs,
    PokazKursy,
    WpiszKurs,
    ZapisanyKurs,
    ZrodloKursu,
)
from eliczydlo.silnik.baza.zapis import dodaj_zapis
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import AtrapaNbp, atrapy_portow

DZIS = date(2027, 1, 8)
ZEGAR = Zegar(datetime(2027, 1, 8, 10, 0, tzinfo=UTC))
NUMER_31_12 = "252/A/NBP/2026"
DZIEN_31_12 = date(2026, 12, 31)


def _tabela(dzien: date, *, waluta: str = "EUR", mid: str = "4.2512", numer: str = NUMER_31_12) -> bytes:
    """Odpowiedź NBP za dzień: liczba `mid` idzie jako liczba JSON, żeby Decimal zachował cyfry."""
    return (
        f'[{{"table": "A", "no": "{numer}", "effectiveDate": "{dzien.isoformat()}", '
        f'"rates": [{{"currency": "x", "code": "{waluta}", "mid": {mid}}}]}}]'
    ).encode()


def _kontekst(conn: sqlite3.Connection, nbp: AtrapaNbp | None = None) -> Kontekst:
    baza = kontekst_testowy(conn)
    return replace(baza, zegar=ZEGAR, porty=atrapy_portow(nbp=AtrapaNbp() if nbp is None else nbp))


def _nbp(*tabele: tuple[date, bytes]) -> AtrapaNbp:
    return AtrapaNbp(tabele=dict(tabele))


def _liczba_wierszy(conn: sqlite3.Connection) -> int:
    wynik: tuple[int] = conn.execute("SELECT COUNT(*) FROM kurs_waluty").fetchone()
    return wynik[0]


def _pobierz(k: Kontekst, waluta: str = "EUR", dzien: date = DZIEN_31_12) -> ZapisanyKurs:
    return usluga_kurs.pobierz_kurs(k, PobierzKurs(waluta=waluta, dzien=dzien))


def _wpisz(
    k: Kontekst,
    *,
    waluta: str = "EUR",
    dzien: date = DZIEN_31_12,
    jednostek: int = 1,
    kurs: str = "4.2512",
    tabela: str = NUMER_31_12,
    data: date = DZIEN_31_12,
) -> ZapisanyKurs:
    return usluga_kurs.wpisz_kurs(
        k,
        WpiszKurs(
            waluta=waluta,
            dzien=dzien,
            jednostek=jednostek,
            kurs=Decimal(kurs),
            tabela=tabela,
            data=data,
        ),
    )


def _kod(blad: Odmowa) -> str:
    return blad.kod


def _bez_wiersza_kurs(conn: sqlite3.Connection) -> None:
    assert _liczba_wierszy(conn) == 0


def _wiersze_kursu(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    return conn.execute("SELECT id, cel, waluta, w_walucie, na, kurs, cofa_id FROM kurs_waluty ORDER BY id").fetchall()


# K1: EUR, dzień 31.12.2026, tabela jest.
def test_k1_pobranie_z_dnia_z_tabela(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    zapisany = _pobierz(_kontekst(conn, nbp))
    assert zapisany.kurs.kurs == Decimal("4.2512")
    assert zapisany.kurs.data == date(2026, 12, 31)
    assert zapisany.kurs.tabela == NUMER_31_12
    assert zapisany.zrodlo is ZrodloKursu.NBP
    assert nbp.zapytania == [DZIEN_31_12]


# K2: EUR, dzień 03.01.2027 (niedziela); brak tabel 3, 2 i 1 stycznia.
def test_k2_niedziela_cofa_sie_do_ostatniej_tabeli(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    zapisany = _pobierz(_kontekst(conn, nbp), dzien=date(2027, 1, 3))
    assert zapisany.kurs.data == date(2026, 12, 31)
    assert zapisany.dzien == date(2027, 1, 3)
    assert nbp.zapytania == [date(2027, 1, 3), date(2027, 1, 2), date(2027, 1, 1), DZIEN_31_12]


# K3: ponowne K2 daje ten sam wiersz bez zapytań.
def test_k3_ponowne_pobranie_nie_pyta_sieci(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    k = _kontekst(conn, nbp)
    pierwszy = _pobierz(k, dzien=date(2027, 1, 3))
    zapytania = len(nbp.zapytania)
    drugi = _pobierz(k, dzien=date(2027, 1, 3))
    assert drugi.id == pierwszy.id
    assert len(nbp.zapytania) == zapytania
    assert _liczba_wierszy(conn) == 1


# K4: tabela jest dopiero 19 dni przed pytanym dniem, więc 20. zapytanie trafia.
def test_k4_tabela_19_dni_wstecz_trafia_w_dwudzieste_zapytanie(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    dzien = date(2027, 1, 3)
    tabela_dzien = date(2026, 12, 15)
    nbp = _nbp((tabela_dzien, _tabela(tabela_dzien)))
    zapisany = _pobierz(_kontekst(conn, nbp), dzien=dzien)
    assert len(nbp.zapytania) == 20
    assert zapisany.kurs.data == tabela_dzien
    assert _liczba_wierszy(conn) == 1


# K5: tabela jest 20 dni przed pytanym dniem, więc po 20 zapytaniach brak kursu.
def test_k5_tabela_20_dni_wstecz_to_brak_kursu(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    dzien = date(2027, 1, 3)
    tabela_dzien = date(2026, 12, 14)
    nbp = _nbp((tabela_dzien, _tabela(tabela_dzien)))
    with pytest.raises(Odmowa) as info:
        _pobierz(_kontekst(conn, nbp), dzien=dzien)
    assert _kod(info.value) == "rdzen.brak_kursu"
    assert len(nbp.zapytania) == 20
    _bez_wiersza_kurs(conn)


# K6: dzień 08.01.2027, dzisiejszej tabeli nie ma: odmowa bez cofania się.
def test_k6_dzisiejsza_tabela_jeszcze_nie_istnieje(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    with pytest.raises(Odmowa) as info:
        _pobierz(_kontekst(conn, nbp), dzien=DZIS)
    assert _kod(info.value) == "rdzen.kurs_jeszcze_nie"
    assert nbp.zapytania == [DZIS]
    _bez_wiersza_kurs(conn)


# K7: dzień 09.01.2027 jest z przyszłości: odmowa bez zapytania.
def test_k7_dzien_z_przyszlosci_bez_zapytania(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = AtrapaNbp()
    with pytest.raises(Odmowa) as info:
        _pobierz(_kontekst(conn, nbp), dzien=date(2027, 1, 9))
    assert _kod(info.value) == "rdzen.kurs_z_przyszlosci"
    assert nbp.zapytania == []


# K8: waluta PLN, eu i EURO nie są kodami walut obcych.
@pytest.mark.parametrize("waluta", ["PLN", "eu", "EURO"])
def test_k8_kod_waluty_poza_trzema_wielkimi_literami(tmp_path: Path, waluta: str) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = AtrapaNbp()
    with pytest.raises(Odmowa) as info:
        _pobierz(_kontekst(conn, nbp), waluta=waluta)
    assert _kod(info.value) == "rdzen.kurs_waluta"
    assert info.value.pole == "waluta"
    assert nbp.zapytania == []


# K9: tabela bez kodu XTS, waluta XTS.
def test_k9_tabela_bez_waluty(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    with pytest.raises(Odmowa) as info:
        _pobierz(_kontekst(conn, nbp), waluta="XTS")
    assert _kod(info.value) == "rdzen.kurs_waluty_brak_w_tabeli"
    _bez_wiersza_kurs(conn)


# K10: przerwane połączenie: brak wiersza, nic nie zapisano.
def test_k10_przerwane_polaczenie_nic_nie_zapisuje(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = AtrapaNbp(blad=Odmowa(kod="rdzen.nbp_nie_odpowiada", komunikat="NBP nie odpowiedział.", co_dalej="Ponów."))
    with pytest.raises(Odmowa) as info:
        _pobierz(_kontekst(conn, nbp))
    assert _kod(info.value) == "rdzen.nbp_nie_odpowiada"
    _bez_wiersza_kurs(conn)


# K11: odpowiedź bez mid, bez no albo z inną datą.
@pytest.mark.parametrize(
    "odpowiedz",
    [
        pytest.param(
            f'[{{"no": "{NUMER_31_12}", "effectiveDate": "2026-12-31", "rates": [{{"code": "EUR"}}]}}]'.encode(),
            id="bez-mid",
        ),
        pytest.param(
            '[{"effectiveDate": "2026-12-31", "rates": [{"code": "EUR", "mid": 4.2512}]}]'.encode(),
            id="bez-no",
        ),
        pytest.param(
            f'[{{"no": "{NUMER_31_12}", "effectiveDate": "2026-12-30", "rates": [{{"code": "EUR", "mid": 4.2512}}]}}]'.encode(),
            id="inna-data",
        ),
    ],
)
def test_k11_odpowiedz_nieczytelna(tmp_path: Path, odpowiedz: bytes) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, odpowiedz))
    with pytest.raises(Odmowa) as info:
        _pobierz(_kontekst(conn, nbp))
    assert _kod(info.value) == "rdzen.nbp_nieczytelna_odpowiedz"
    _bez_wiersza_kurs(conn)


# K12: `kurs_nbp_dnia` na 03.01.2027 po K2 daje inny dzień, na 31.12.2026 po K1 daje 4.2512.
def test_k12_kurs_nbp_dnia_wymaga_tego_samego_dnia(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    k = _kontekst(conn, nbp)
    _pobierz(k, dzien=DZIEN_31_12)
    _pobierz(k, dzien=date(2027, 1, 3))
    with pytest.raises(Odmowa) as info:
        usluga_kurs.kurs_nbp_dnia(k, "EUR", date(2027, 1, 3))
    assert _kod(info.value) == "rdzen.kurs_inny_dzien"
    assert usluga_kurs.kurs_nbp_dnia(k, "EUR", DZIEN_31_12).kurs == Decimal("4.2512")


# K13: wpis ręczny za 1 jednostkę: kurs 0, kurs 0,0001, data po dniu, data 19 dni przed, data 20 dni przed.
def test_k13_wpis_reczny_kurs_i_data(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as zero:
        _wpisz(k, dzien=date(2027, 1, 6), data=date(2027, 1, 5), kurs="0")
    assert _kod(zero.value) == "rdzen.kurs_niepoprawny"
    zapis = _wpisz(k, dzien=date(2027, 1, 6), data=date(2027, 1, 5), kurs="0.0001")
    assert zapis.zrodlo is ZrodloKursu.RECZNY
    with pytest.raises(Odmowa) as po_dniu:
        _wpisz(k, dzien=date(2027, 1, 7), data=date(2027, 1, 8))
    assert _kod(po_dniu.value) == "rdzen.kurs_zla_data"
    dziewietnascie = _wpisz(k, dzien=DZIS, data=date(2026, 12, 20))
    assert dziewietnascie.kurs.data == date(2026, 12, 20)
    with pytest.raises(Odmowa) as dwadziescia:
        _wpisz(k, dzien=date(2027, 1, 5), data=date(2026, 12, 16))
    assert _kod(dwadziescia.value) == "rdzen.kurs_zla_data"


# K14: `kurs_nbp` na 31.12.2026 bez wiersza, po K1, po cofnięciu K1.
def test_k14_kurs_nbp_po_pobraniu_i_cofnieciu(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    k = _kontekst(conn, nbp)
    with pytest.raises(Odmowa) as bez:
        usluga_kurs.kurs_nbp(k, "EUR", DZIEN_31_12)
    assert _kod(bez.value) == "rdzen.brak_kursu"
    zapisany = _pobierz(k, dzien=DZIEN_31_12)
    assert usluga_kurs.kurs_nbp(k, "EUR", DZIEN_31_12).kurs == Decimal("4.2512")
    usluga_kurs.cofnij_kurs_nbp(k, CofnijKurs(kurs_id=zapisany.id, powod="Pomyłka w tabeli."))
    with pytest.raises(Odmowa) as po_cofnieciu:
        usluga_kurs.kurs_nbp(k, "EUR", DZIEN_31_12)
    assert _kod(po_cofnieciu.value) == "rdzen.brak_kursu"


# K15: wpis JPY, jednostek 100, kurs 2,5765 daje 0.025765.
def test_k15_jpy_za_100_jednostek(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    zapisany = _wpisz(_kontekst(conn), waluta="JPY", jednostek=100, kurs="2.5765", data=DZIEN_31_12)
    assert zapisany.kurs.kurs == Decimal("0.025765")
    assert str(zapisany.kurs.kurs) == "0.025765"


# K16: jednostek 0, 7 i 10 to błąd kursu za jednostki.
@pytest.mark.parametrize("jednostek", [0, 7, 10])
def test_k16_jednostki_poza_lista(tmp_path: Path, jednostek: int) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    with pytest.raises(Odmowa) as info:
        _wpisz(_kontekst(conn), jednostek=jednostek)
    assert _kod(info.value) == "rdzen.kurs_jednostki"
    assert info.value.pole == "jednostek"


# K17: po K1 `kurs_nbp` na 08.01.2027 nie bierze kursu z 31.12.2026.
def test_k17_kurs_nbp_nie_bierze_starszego_dnia(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    k = _kontekst(conn, nbp)
    _pobierz(k, dzien=DZIEN_31_12)
    with pytest.raises(Odmowa) as info:
        usluga_kurs.kurs_nbp(k, "EUR", DZIS)
    assert _kod(info.value) == "rdzen.brak_kursu"


# K18: wpis HUF, jednostek 100, kurs 1,1836; faktura 100 000 HUF daje 1 183,60 zł.
def test_k18_huf_za_100_jednostek_i_faktura(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    zapisany = _wpisz(_kontekst(conn), waluta="HUF", jednostek=100, kurs="1.1836", data=DZIEN_31_12)
    assert zapisany.kurs.kurs == Decimal("0.011836")
    assert Decimal("100000") * zapisany.kurs.kurs == Decimal("1183.60")


# K19: wpis IDR, jednostek 10000, kurs 2,1234 daje 0.00021234, bez zaokrąglenia.
def test_k19_idr_za_10000_jednostek_bez_zaokraglenia(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    zapisany = _wpisz(_kontekst(conn), waluta="IDR", jednostek=10000, kurs="2.1234", data=DZIEN_31_12)
    assert zapisany.kurs.kurs == Decimal("0.00021234")
    assert str(zapisany.kurs.kurs) == "0.00021234"


# K20: drugi wpis EUR na 31.12.2026 po K1 odmawia, a wiersz z K1 zostaje bez zmian.
def test_k20_drugi_wpis_na_ten_sam_dzien_odmawia(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    k = _kontekst(conn, nbp)
    _pobierz(k, dzien=DZIEN_31_12)
    przed = _wiersze_kursu(conn)
    with pytest.raises(Odmowa) as info:
        _wpisz(k, kurs="4.3000")
    assert _kod(info.value) == "rdzen.kurs_juz_jest"
    assert info.value.pole == "dzien"
    assert _wiersze_kursu(conn) == przed


# K21: cofnięcie z nieznanym id, z wierszem cel='oss' i z powodem ze spacji.
def test_k21_cofniecie_nieznane_id_cel_i_powod(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as nieznane:
        usluga_kurs.cofnij_kurs_nbp(k, CofnijKurs(kurs_id=999, powod="Pomyłka."))
    assert _kod(nieznane.value) == "rdzen.kurs_nieznany"
    with transakcja(conn):
        oss = dodaj_zapis(
            conn,
            "kurs_waluty",
            {
                "cel": "oss",
                "waluta": "EUR",
                "w_walucie": "PLN",
                "na": "2026-12-31",
                "data_kursu": "2026-12-31",
                "kurs": "4.2512",
                "tabela": None,
                "data_publikacji": None,
                "zrodlo": "test",
            },
            teraz=ZEGAR.teraz(),
        )
    with pytest.raises(Odmowa) as cel:
        usluga_kurs.cofnij_kurs_nbp(k, CofnijKurs(kurs_id=oss, powod="Pomyłka."))
    assert _kod(cel.value) == "rdzen.kurs_nieznany"
    zapisany = _pobierz(_kontekst(conn, _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))), dzien=DZIEN_31_12)
    with pytest.raises(Odmowa) as powod:
        usluga_kurs.cofnij_kurs_nbp(k, CofnijKurs(kurs_id=zapisany.id, powod="   "))
    assert _kod(powod.value) == "rdzen.brak_powodu"


# K22: zapis kursu rocznego SME_EURO, potem odczyt.
def test_k22_kurs_roczny_sme_euro(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    k = _kontekst(conn)
    kurs_id = usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_EURO, "PLN", 2027, date(2027, 1, 4), Decimal("4.2512"))
    assert isinstance(kurs_id, int)
    roczny = usluga_kurs.kurs_roku(k, CelKursu.SME_EURO, "PLN", 2027)
    assert roczny == KursRoku(
        id=kurs_id,
        rok=2027,
        cel=CelKursu.SME_EURO,
        w_walucie="PLN",
        data_kursu=date(2027, 1, 4),
        kurs=Decimal("4.2512"),
    )
    waluta: tuple[str, str] = conn.execute("SELECT waluta, na FROM kurs_waluty WHERE id = ?", (kurs_id,)).fetchone()
    assert waluta == ("EUR", "2027")


# K23: SME_WALUTA, CZK, 2027, 25.0000; drugi raz odmawia, pole waluta.
def test_k23_kurs_roczny_waluty_drugi_raz_odmawia(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    k = _kontekst(conn)
    kurs_id = usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_WALUTA, "CZK", 2027, date(2027, 1, 4), Decimal("25.0000"))
    assert kurs_id > 0
    with pytest.raises(Odmowa) as info:
        usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_WALUTA, "CZK", 2027, date(2027, 1, 4), Decimal("25.0000"))
    assert _kod(info.value) == "rdzen.kurs_juz_jest"
    assert info.value.pole == "waluta"


# K24: rok 2027: data z 2026 roku, data 09.01.2027 przy dniu 08.01.2027, kurs 0.
def test_k24_kurs_roczny_daty_i_kurs(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    k = _kontekst(conn)
    with pytest.raises(Odmowa) as rok:
        usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_EURO, "PLN", 2027, DZIEN_31_12, Decimal("4.2512"))
    assert _kod(rok.value) == "rdzen.kurs_zly_rok"
    with pytest.raises(Odmowa) as przyszlosc:
        usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_EURO, "PLN", 2027, date(2027, 1, 9), Decimal("4.2512"))
    assert _kod(przyszlosc.value) == "rdzen.kurs_data_z_przyszlosci"
    with pytest.raises(Odmowa) as zero:
        usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_EURO, "PLN", 2027, date(2027, 1, 4), Decimal("0"))
    assert _kod(zero.value) == "rdzen.kurs_niepoprawny"


# K25: SME_EURO z CZK i SME_WALUTA z PLN albo EUR to ValueError; SME_WALUTA z `cz` to odmowa o kodzie waluty.
def test_k25_para_celu_i_waluty(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    k = _kontekst(conn)
    with pytest.raises(ValueError):
        usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_EURO, "CZK", 2027, date(2027, 1, 4), Decimal("25"))
    with pytest.raises(ValueError):
        usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_WALUTA, "PLN", 2027, date(2027, 1, 4), Decimal("1"))
    with pytest.raises(ValueError):
        usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_WALUTA, "EUR", 2027, date(2027, 1, 4), Decimal("1"))
    with pytest.raises(Odmowa) as info:
        usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_WALUTA, "cz", 2027, date(2027, 1, 4), Decimal("25"))
    assert _kod(info.value) == "rdzen.kurs_waluta"
    assert info.value.pole == "waluta"


# K26: cofnięcie kursu z K23 oddaje CZK 2027; potem `kurs_roku` nic nie znajduje i zapis przechodzi ponownie.
def test_k26_cofniecie_kursu_rocznego_i_ponowny_zapis(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    k = _kontekst(conn)
    kurs_id = usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_WALUTA, "CZK", 2027, date(2027, 1, 4), Decimal("25.0000"))
    cofniety = usluga_kurs.cofnij_kurs(k, kurs_id, "Pomyłka w kursie.")
    assert cofniety.w_walucie == "CZK"
    assert cofniety.rok == 2027
    assert cofniety.kurs == Decimal("25.0000")
    assert usluga_kurs.kurs_roku(k, CelKursu.SME_WALUTA, "CZK", 2027) is None
    assert usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_WALUTA, "CZK", 2027, date(2027, 1, 4), Decimal("25.0000")) > 0


# K27: cofnięcie kursu rocznego: wiersz cel='nbp', nieznany numer i pusty powód.
def test_k27_cofnij_kurs_roczny_cel_numer_i_powod(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    k = _kontekst(conn, nbp)
    nbp_id = _pobierz(k, dzien=DZIEN_31_12).id
    with pytest.raises(Odmowa) as cel:
        usluga_kurs.cofnij_kurs(k, nbp_id, "Pomyłka.")
    assert _kod(cel.value) == "rdzen.kurs_nieznany"
    with pytest.raises(Odmowa) as nieznany:
        usluga_kurs.cofnij_kurs(k, 999, "Pomyłka.")
    assert _kod(nieznany.value) == "rdzen.kurs_nieznany"
    roczny = usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_EURO, "PLN", 2027, date(2027, 1, 4), Decimal("4.2512"))
    with pytest.raises(Odmowa) as pusty:
        usluga_kurs.cofnij_kurs(k, roczny, "   ")
    assert _kod(pusty.value) == "rdzen.brak_powodu"


# K28: `rdzen.kurs_cofnij` na wierszu sme_euro odmawia, a lista `rdzen.kursy` nie pokazuje kursów rocznych.
def test_k28_cofnij_kurs_nbp_nie_cofa_rocznego_i_lista_pokazuje_tylko_nbp(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    k = _kontekst(conn)
    roczny = usluga_kurs.zapisz_kurs_roku(k, CelKursu.SME_EURO, "PLN", 2027, date(2027, 1, 4), Decimal("4.2512"))
    with pytest.raises(Odmowa) as info:
        usluga_kurs.cofnij_kurs_nbp(k, CofnijKurs(kurs_id=roczny, powod="Pomyłka."))
    assert _kod(info.value) == "rdzen.kurs_nieznany"
    lista = usluga_kurs.kursy(k, PokazKursy(okres=Okres.rok(2027)))
    assert lista.wiersze == ()


def test_kurs_nbp_czyta_baze_bez_sieci(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    k = _kontekst(conn, nbp)
    _pobierz(k, dzien=DZIEN_31_12)
    bez_sieci = replace(k, porty=Porty.zabronione())
    assert usluga_kurs.kurs_nbp(bez_sieci, "EUR", DZIEN_31_12) == KursNbp(
        kurs=Decimal("4.2512"), tabela=NUMER_31_12, data=DZIEN_31_12
    )


def test_kursy_pokazuja_czynne_kursy_nbp_w_okresie(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    nbp = _nbp((DZIEN_31_12, _tabela(DZIEN_31_12)))
    k = _kontekst(conn, nbp)
    zapisany = _pobierz(k, dzien=DZIEN_31_12)
    lista = usluga_kurs.kursy(k, PokazKursy(okres=Okres.miesiac(2026, 12)))
    assert lista.wiersze == (zapisany,)
    assert usluga_kurs.kursy(k, PokazKursy(okres=Okres.miesiac(2027, 1))).wiersze == ()


def test_kursy_wyjsciowe_sa_reeksportowane_przez_usluge() -> None:
    assert usluga.kurs_nbp is usluga_kurs.kurs_nbp
    assert usluga.pobierz_kurs is usluga_kurs.pobierz_kurs
    assert usluga.zapisz_kurs_roku is usluga_kurs.zapisz_kurs_roku


def test_port_nbp_404_to_brak_tabeli(monkeypatch: pytest.MonkeyPatch) -> None:
    def brak(adres: str, timeout: float) -> object:
        raise urllib.error.HTTPError(adres, 404, "Nie ma", None, None)

    monkeypatch.setattr(urllib.request, "urlopen", brak)
    assert port_nbp.PortNbpHttp().tabela_a(DZIEN_31_12) is None


def test_port_nbp_blad_sieci_to_odmowa(monkeypatch: pytest.MonkeyPatch) -> None:
    def przerwane(adres: str, timeout: float) -> object:
        raise OSError("przerwane połączenie")

    monkeypatch.setattr(urllib.request, "urlopen", przerwane)
    with pytest.raises(Odmowa) as info:
        port_nbp.PortNbpHttp().tabela_a(DZIEN_31_12)
    assert _kod(info.value) == "rdzen.nbp_nie_odpowiada"


def test_port_nbp_oddaje_bajty_odpowiedzi(monkeypatch: pytest.MonkeyPatch) -> None:
    class Odpowiedz:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return _tabela(DZIEN_31_12)

    def udana(adres: str, timeout: float) -> Odpowiedz:
        assert adres.endswith("/tables/A/2026-12-31/?format=json")
        return Odpowiedz()

    monkeypatch.setattr(urllib.request, "urlopen", udana)
    assert port_nbp.PortNbpHttp().tabela_a(DZIEN_31_12) == _tabela(DZIEN_31_12)


def test_port_zabroniony_zglasza_blad_programu() -> None:
    with pytest.raises(ValueError):
        Porty.zabronione().nbp.tabela_a(DZIEN_31_12)
