"""Zamknięcia ksiąg rdzenia: przykłady Z1 do Z10, granica transakcji, CHECK zgodny z Enumem, zakaz zapisu spoza kroku.

Wartości w testach są przepisane z opisu kroku i z przykładów. Oczekiwanego wyniku nie liczy kod.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.moduly.rdzen.dane_zamkniecie import KsiegaZamykana, Zamkniecie
from eliczydlo.moduly.rdzen.usluga_zamkniecie import (
    czy_zamknieta,
    otworz_ksiege_w_transakcji,
    zamkniecia,
    zamknij_ksiege_w_transakcji,
)
from eliczydlo.silnik.dziennik import wpisy_polecenia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import BladTransakcji, transakcja
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, ZEGAR_TESTOWY, baza_testowa, kontekst_testowy

STYCZEN_2025 = Okres(date(2025, 1, 1), date(2025, 1, 31))
ROK_2025 = Okres(date(2025, 1, 1), date(2025, 12, 31))
SUMA_KONTROLNA = "c3d4"
WERSJA_DANYCH = "2026.1"
# Wiersz przeniesiony ze starego programu ma czas zapisu w tym samym formacie co nowy zapis.
CHWILA = "2026-12-31T22:30:00.000Z"
MIGRACJA_RDZENIA = Path(eliczydlo.__file__).resolve().parents[1] / "eliczydlo" / "silnik" / "baza" / "migracje"
MIGRACJA_RDZENIA_PLIK = MIGRACJA_RDZENIA / "0001_rdzen.sql"
SRC = Path(eliczydlo.__file__).resolve().parents[1]
MODULY = SRC / "eliczydlo" / "moduly"
# Trzy pliki tego kroku są jedynym miejscem, gdzie wolno pisać do tabeli `zamkniecie`.
SWOJE_PLIKI = frozenset(
    {
        MODULY / "rdzen" / "dane_zamkniecie.py",
        MODULY / "rdzen" / "baza_zamkniecie.py",
        MODULY / "rdzen" / "usluga_zamkniecie.py",
    }
)
_TABELA_ZAMKNIECIE = re.compile(r"CREATE TABLE zamkniecie \((.*?)\) STRICT;", re.DOTALL)
_CHECK_KSIEGI = re.compile(r"ksiega TEXT NOT NULL CHECK \(ksiega IN \(([^)]*)\)\)")
# Zapis do tabeli `zamkniecie`: wywołanie funkcji zapisu albo polecenie SQL z tą nazwą tabeli.
_ZAPIS_ZAMKNIECIA = re.compile(
    r"\b(?P<funkcja>dodaj_zapis|stornuj|cofnij|cofnij_wiersz|dopnij|zmien_od)\(\s*[\w.]+\s*,\s*[\"']zamkniecie[\"']"
    r"|\b(?P<sql>INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+[\"']?zamkniecie[\"']?\b"
)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "zamkniecie.sqlite")
    yield polaczenie
    polaczenie.close()


def _zamknij(k: Kontekst, ksiega: str, okres: Okres) -> int:
    with transakcja(k.conn):
        return zamknij_ksiege_w_transakcji(k, ksiega, okres, SUMA_KONTROLNA, WERSJA_DANYCH, None)


def _otworz(k: Kontekst, zamkniecie_id: int, powod: str) -> int:
    with transakcja(k.conn):
        return otworz_ksiege_w_transakcji(k, zamkniecie_id, powod)


def _odmowa(blad: pytest.ExceptionInfo[Odmowa]) -> tuple[str, str | None, str, str]:
    return (blad.value.kod, blad.value.pole, blad.value.komunikat, blad.value.co_dalej)


@pytest.mark.parametrize("ksiega", ["kpir", "ryczalt", "vat"])
def test_z1_dzien_konca_okresu_jest_zamkniety(conn: sqlite3.Connection, ksiega: str) -> None:
    k = kontekst_testowy(conn)
    _zamknij(k, ksiega, STYCZEN_2025)
    assert czy_zamknieta(k, ksiega, date(2025, 1, 31)) is True


@pytest.mark.parametrize("ksiega", ["kpir", "ryczalt", "vat"])
def test_z2_dzien_po_okresie_jest_otwarty(conn: sqlite3.Connection, ksiega: str) -> None:
    k = kontekst_testowy(conn)
    _zamknij(k, ksiega, STYCZEN_2025)
    assert czy_zamknieta(k, ksiega, date(2025, 2, 1)) is False


@pytest.mark.parametrize("ksiega", ["kpir", "ryczalt", "vat"])
def test_z3_dzien_przed_okresem_jest_otwarty(conn: sqlite3.Connection, ksiega: str) -> None:
    k = kontekst_testowy(conn)
    _zamknij(k, ksiega, STYCZEN_2025)
    assert czy_zamknieta(k, ksiega, date(2024, 12, 31)) is False


def test_z4_zamkniecie_kpir_nie_zamyka_vat(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zamknij(k, "kpir", STYCZEN_2025)
    assert czy_zamknieta(k, "vat", date(2025, 1, 15)) is False


def test_z5_drugie_zamkniecie_tego_samego_okresu_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zamknij(k, "kpir", STYCZEN_2025)
    with pytest.raises(Odmowa) as blad:
        _zamknij(k, "kpir", STYCZEN_2025)
    assert _odmowa(blad) == (
        "rdzen.okres_juz_zamkniety",
        "okres",
        "Ten okres jest już zamknięty.",
        "Odśwież stronę, żeby zobaczyć zamknięcie.",
    )
    # Odmowa wycofuje transakcję, więc drugi wiersz nie powstaje.
    assert len(zamkniecia(k, "kpir", STYCZEN_2025)) == 1


def test_z6_otwarcie_z_powodem_pozwala_zamknac_ponownie(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    pierwsze = _zamknij(k, "kpir", STYCZEN_2025)
    cofniecie = _otworz(k, pierwsze, "Poprawka po kontroli")
    assert cofniecie > pierwsze
    assert czy_zamknieta(k, "kpir", date(2025, 1, 15)) is False
    drugie = _zamknij(k, "kpir", STYCZEN_2025)
    assert drugie != pierwsze
    assert czy_zamknieta(k, "kpir", date(2025, 1, 15)) is True


def test_z7_zamknietej_ksiegi_handlowej_nie_otwiera_sie(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zamkniecie_id = _zamknij(k, "handlowe", ROK_2025)
    with pytest.raises(Odmowa) as blad:
        _otworz(k, zamkniecie_id, "Błąd w zapisie")
    assert _odmowa(blad) == (
        "rdzen.zamkniecie_handlowe",
        "zamkniecie_id",
        "Zamkniętych ksiąg handlowych nie otwiera się ponownie.",
        "Popraw błąd zapisem w bieżącym roku.",
    )
    assert czy_zamknieta(k, "handlowe", date(2025, 6, 30)) is True


def test_z8_otwarcie_nieznanego_numeru_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        _otworz(k, 999, "Powód")
    assert _odmowa(blad) == (
        "rdzen.zamkniecie_nieznane",
        "zamkniecie_id",
        "Nie ma czynnego zamknięcia o tym numerze.",
        "Odśwież listę zamknięć.",
    )


def test_z8_otwarcie_juz_otwartego_zamkniecia_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zamkniecie_id = _zamknij(k, "kpir", STYCZEN_2025)
    _otworz(k, zamkniecie_id, "Pierwsze otwarcie")
    with pytest.raises(Odmowa) as blad:
        _otworz(k, zamkniecie_id, "Drugie otwarcie")
    assert _odmowa(blad) == (
        "rdzen.zamkniecie_nieznane",
        "zamkniecie_id",
        "Nie ma czynnego zamknięcia o tym numerze.",
        "Odśwież listę zamknięć.",
    )


def test_z9_powod_ze_spacji_odmawia_i_nic_nie_otwiera(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zamkniecie_id = _zamknij(k, "kpir", STYCZEN_2025)
    with pytest.raises(Odmowa) as blad:
        _otworz(k, zamkniecie_id, "   ")
    assert _odmowa(blad) == ("rdzen.brak_powodu", "powod", "Brakuje powodu.", "Wpisz krótki powód.")
    assert czy_zamknieta(k, "kpir", date(2025, 1, 15)) is True


def test_z10_otwarcie_miesiaca_nie_otwiera_roku(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    miesiac = _zamknij(k, "kpir", STYCZEN_2025)
    _zamknij(k, "kpir", ROK_2025)
    # Miesiąc i rok zachodzą na siebie, a odczyt sortuje je po początku, potem po końcu.
    assert [zamkniety.okres for zamkniety in zamkniecia(k, "kpir", STYCZEN_2025)] == [STYCZEN_2025, ROK_2025]
    _otworz(k, miesiac, "Korekta stycznia")
    assert czy_zamknieta(k, "kpir", date(2025, 1, 15)) is True
    assert [zamkniety.okres for zamkniety in zamkniecia(k, "kpir", STYCZEN_2025)] == [ROK_2025]


def test_zamkniecia_oddaja_wiersz_z_polami(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zamkniecie_id = _zamknij(k, "kpir", STYCZEN_2025)
    assert zamkniecia(k, "kpir", STYCZEN_2025) == (
        Zamkniecie(
            id=zamkniecie_id,
            ksiega=KsiegaZamykana.KPIR,
            okres=STYCZEN_2025,
            suma_kontrolna=SUMA_KONTROLNA,
            wersja_danych=WERSJA_DANYCH,
            obliczenie_id=None,
            utworzono=ZEGAR_TESTOWY.teraz(),
        ),
    )


def test_wiersz_przeniesiony_ma_puste_trzy_pola(conn: sqlite3.Connection) -> None:
    conn.execute(
        'INSERT INTO zamkniecie (ksiega, od, "do", utworzono) VALUES (?, ?, ?, ?)',
        ("kpir", "2025-01-01", "2025-01-31", CHWILA),
    )
    conn.commit()
    k = kontekst_testowy(conn)
    (wiersz,) = zamkniecia(k, "kpir", STYCZEN_2025)
    assert (wiersz.suma_kontrolna, wiersz.wersja_danych, wiersz.obliczenie_id) == (None, None, None)
    # Z2 na takim wierszu daje ten sam wynik co na zwykłym zamknięciu.
    assert czy_zamknieta(k, "kpir", date(2025, 2, 1)) is False


def test_zapis_bez_transakcji_to_blad_transakcji(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(BladTransakcji):
        zamknij_ksiege_w_transakcji(k, "kpir", STYCZEN_2025, SUMA_KONTROLNA, WERSJA_DANYCH, None)
    assert zamkniecia(k, "kpir", STYCZEN_2025) == ()


def test_otwarcie_bez_transakcji_to_blad_transakcji(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zamkniecie_id = _zamknij(k, "kpir", STYCZEN_2025)
    with pytest.raises(BladTransakcji):
        otworz_ksiege_w_transakcji(k, zamkniecie_id, "Powód")
    assert czy_zamknieta(k, "kpir", date(2025, 1, 15)) is True


def test_nieznana_ksiega_to_blad_programu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(ValueError, match="'pit'"):
        _zamknij(k, "pit", STYCZEN_2025)
    with pytest.raises(ValueError, match="'pit'"):
        czy_zamknieta(k, "pit", date(2025, 1, 15))


def test_zamkniecie_i_otwarcie_ida_do_dziennika(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    zamkniecie_id = _zamknij(k, "kpir", STYCZEN_2025)
    _otworz(k, zamkniecie_id, "Korekta stycznia")
    wpisy = wpisy_polecenia(conn, ID_POLECENIA_TESTOWY)
    assert [(wpis.operacja, wpis.tabela, wpis.wiersz_id, wpis.powod) for wpis in wpisy] == [
        ("rdzen.zamkniecie", "zamkniecie", zamkniecie_id, None),
        ("rdzen.otwarcie", "zamkniecie", zamkniecie_id + 1, "Korekta stycznia"),
    ]


def test_check_ksiegi_ma_te_same_wartosci_co_enum() -> None:
    tekst = MIGRACJA_RDZENIA_PLIK.read_text(encoding="utf-8")
    (tabela,) = _TABELA_ZAMKNIECIE.findall(tekst)
    (lista,) = _CHECK_KSIEGI.findall(tabela)
    wartosci = {wartosc.strip().strip("'") for wartosc in lista.split(",")}
    assert wartosci == {ksiega.value for ksiega in KsiegaZamykana}


def test_zapisy_do_zamkniecia_sa_tylko_w_tym_kroku_albo_dopnij() -> None:
    obce: list[str] = []
    for plik in sorted(MODULY.rglob("*.py")):
        if plik in SWOJE_PLIKI:
            continue
        tekst = plik.read_text(encoding="utf-8")
        for dopasowanie in _ZAPIS_ZAMKNIECIA.finditer(tekst):
            funkcja = dopasowanie.group("funkcja")
            if funkcja != "dopnij":
                obce.append(f"{plik.relative_to(SRC)}: {dopasowanie.group(0)}")
    assert obce == []


@pytest.mark.parametrize(
    ("tekst", "oczekiwane"),
    [
        ('dodaj_zapis(conn, "zamkniecie", {})', ["dodaj_zapis"]),
        ('dopnij(\n    k.conn,\n    "zamkniecie",\n', ["dopnij"]),
        ("UPDATE zamkniecie SET powod = 1", ["UPDATE"]),
        ('INSERT INTO "zamkniecie" (ksiega)', ["INSERT INTO"]),
        ('zamkniecia(k.conn, "kpir", okres)', []),
        ('dodaj_zapis(conn, "zamkniecie_miesiaca", {})', []),
    ],
)
def test_wzor_zapisu_rozpoznaje_zapis_i_omija_odczyt(tekst: str, oczekiwane: list[str]) -> None:
    # Bez tego testu skaner mógłby przejść pusto i nic by nie pilnował.
    wynik = [
        dopasowanie.group("funkcja") or dopasowanie.group("sql") for dopasowanie in _ZAPIS_ZAMKNIECIA.finditer(tekst)
    ]
    assert wynik == oczekiwane
