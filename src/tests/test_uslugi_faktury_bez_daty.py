"""Faktura bez daty wystawienia nie wywraca listy niezaksięgowanych.

Kolumna `faktura_sprzedazy.data_wystawienia` jest NULLowalna od migracji
0004 (linia 21), a `uslugi.faktury.niezaksiegowane` woła
`date.fromisoformat` na jej wartości. Przed poprawką każda faktura ze
statusem `wyslana`/`przyjeta`/`offline` i pustą datą kończyła całą
funkcję wyjątkiem:

    TypeError: fromisoformat: argument must be str

To nie jest defekt jednej funkcji. `niezaksiegowane` karmi pasek kroków
pięciu ekranów procesu (`uslugi.rozliczenie.stan_miesiaca`), bramkę
zamknięcia miesiąca i ekran Kontrola — jedna taka faktura wywracała je
wszystkie, i to błędem technicznym zamiast zdania o tym, co jest nie tak.

Dwie decyzje utrwalone tymi testami:

1. Faktura bez daty **zostaje na liście**. Wypadnięcie stąd byłoby
   gorsze niż wywrócenie: zniknęłaby po cichu dokładnie ta faktura,
   która wyszła do KSeF i nie wiadomo, do którego okresu należy.
2. `miesiac_zamkniety` dostaje `False`, co znaczy „nie twierdzę, że
   zamknięty" — nie „otwarty". Bez daty nie ma czego sprawdzić, a
   właściwa informacja idzie do użytkownika przez `czego_brakuje`.

Kontrola pozytywna (`test_faktura_z_data_zachowuje_sie_bez_zmian`) jest
konieczna: bez niej testy przechodziłyby także dla funkcji, która zwraca
pustą listę zawsze.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import rozliczenie
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

# Podmiot JDG: lista bierze gałąź KPiR. Krok 6 miesiąca (`stan_miesiaca`) liczy płatności JDG, a te czytają NIP
# firmy (mikrorachunek) i dane podatnika, więc konfiguracja ma je jak każdy wczytany config.
_CFG_JDG = Konfiguracja(
    katalog_glowny=Path("."),
    dane_surowe={
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Test", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "podatki": {},
        "jpk": {},
    },
)


@pytest.fixture
def conn(tmp_path):
    """Baza w `tmp_path`, nigdy produkcyjna — sfingowana faktura testowa
    nie ma prawa wylądować w prawdziwej księdze podatkowej.

    Remanentu początkowego tu nie ma, w odróżnieniu od
    `test_integracja_faktury_kpir.py`: te testy niczego nie księgują,
    tylko czytają listę braków."""
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

def _wstaw_fakture(
    conn: sqlite3.Connection, *, numer: str, nr_w_roku: int, data: str | None
) -> int:
    """Surowy INSERT, a nie przejście przez `faktury.wystaw`, jest tu
    celowe: `wystaw` nigdy nie zapisze faktury bez daty, więc ścieżką
    domenową tego stanu się nie osiągnie. Stan bierze się z awarii albo
    z ręcznej naprawy bazy — i program ma go przeżyć, a nie założyć, że
    nie istnieje."""
    kursor = conn.execute(
        "INSERT INTO faktura_sprzedazy "
        "(numer, rok, nr_w_roku, data_wystawienia, netto, status) "
        "VALUES (?, 2026, ?, ?, '100.00', 'wyslana')",
        (numer, nr_w_roku, data),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)

def test_faktura_bez_daty_nie_wywraca_listy(conn):
    faktura_id = _wstaw_fakture(conn, numer="FV/2026/1", nr_w_roku=1, data=None)

    braki = uslugi_faktury.niezaksiegowane(_CFG_JDG, conn)

    assert [f.faktura_id for f in braki] == [faktura_id], (
        "faktura bez daty ma zostać na liście — po cichu znikająca faktura "
        "wysłana do KSeF jest gorsza niż wywrócenie funkcji"
    )
    (f,) = braki
    assert f.data_wystawienia is None
    assert f.miesiac is None
    assert f.brak_daty_wystawienia is True
    assert f.miesiac_zamkniety is False
    assert "daty wystawienia" in f.czego_brakuje

def test_faktura_z_data_zachowuje_sie_bez_zmian(conn):
    """Kontrola pozytywna: poprawka nie mogła zmienić zachowania dla
    wierszy, które datę mają."""
    faktura_id = _wstaw_fakture(
        conn, numer="FV/2026/2", nr_w_roku=2, data="2026-08-11"
    )

    (f,) = uslugi_faktury.niezaksiegowane(_CFG_JDG, conn)

    assert f.faktura_id == faktura_id
    assert f.miesiac == "2026-08"
    assert f.brak_daty_wystawienia is False
    assert "daty wystawienia" not in f.czego_brakuje
    assert "KPiR" in f.czego_brakuje

def test_faktura_bez_daty_nie_zaslania_pozostalych(conn):
    """Jedna faktura bez daty nie może wyłączyć widoczności reszty —
    dokładnie tego skutku miał wcześniej `TypeError`, który przerywał
    pętlę na pierwszym takim wierszu."""
    bez_daty = _wstaw_fakture(conn, numer="FV/2026/1", nr_w_roku=1, data=None)
    z_data = _wstaw_fakture(conn, numer="FV/2026/2", nr_w_roku=2, data="2026-08-11")

    braki = uslugi_faktury.niezaksiegowane(_CFG_JDG, conn)

    assert sorted(f.faktura_id for f in braki) == sorted([bez_daty, z_data])

@pytest.mark.parametrize("status", ["wyslana", "przyjeta", "offline"])
def test_kazdy_status_z_zapytania_przezywa_brak_daty(conn, status):
    """Zapytanie bierze trzy statusy; defekt dotyczył każdego z nich,
    więc kontrola też musi objąć każdy."""
    conn.execute(
        "INSERT INTO faktura_sprzedazy "
        "(numer, rok, nr_w_roku, data_wystawienia, netto, status) "
        "VALUES ('FV/2026/9', 2026, 9, NULL, '100.00', ?)",
        (status,),
    )
    conn.commit()

    (f,) = uslugi_faktury.niezaksiegowane(_CFG_JDG, conn)
    assert f.status == status
    assert f.miesiac is None

def test_dokonczenie_ksiegowania_bez_daty_odmawia_przed_transakcja(
    conn, tmp_path, kontekst
):
    """Zostawanie na liście miało cenę: faktura bez daty dochodzi teraz
    do `dokoncz_ksiegowanie`, a tam `zaksieguj_przychod` chce `miesiac:
    str` i `data_zdarzenia: date`, zaś `zasilanie_sprzedaz` liczy okres
    z `date.fromisoformat(data_wystawienia)`. Bez straży to jest
    `TypeError` w środku transakcji.

    Odmowa musi paść PRZED zapisem czegokolwiek — stąd asercja o pustym
    KPiR, a nie tylko o typie wyjątku."""
    faktura_id = _wstaw_fakture(conn, numer="FV/2026/1", nr_w_roku=1, data=None)
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "podatki": {"nip_pracodawcow": []},
        },
    )

    with pytest.raises(uslugi_faktury.FakturyError) as blad:
        uslugi_faktury.dokoncz_ksiegowanie(cfg, conn, faktura_id, kontekst=kontekst)

    assert "daty wystawienia" in str(blad.value)
    assert "pliku XML" in str(blad.value), (
        "komunikat ma podawać krok, który naprawdę istnieje (przywrócenie XML-u), nie samą diagnozę"
    )
    assert "Uzupełnij datę" not in str(blad.value), "nie ma polecenia, które zmienia datę wysłanej faktury"
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 0

def test_faktura_wyslana_bez_daty_blokuje_kazdy_miesiac(conn):
    """Faktura bez daty należy do każdego miesiąca, więc blokuje zamknięcie każdego z nich (rozliczenie.py,
    `_problemy_kontrola`, gałąź KPiR). Test pilnuje tego w dwóch miesiącach naraz: zmiana warunku na
    `faktura.miesiac != okres` odsyła fakturę bez daty ze wszystkich miesięcy, a wtedy któryś z nich przechodzi."""
    _wstaw_fakture(conn, numer="FV/2026/3", nr_w_roku=3, data=None)

    for okres in ("2026-08", "2026-09"):
        stan = rozliczenie.stan_miesiaca(_CFG_JDG, conn, okres)
        problemy = [p for p in stan.problemy if p.kod == "faktura_sprzedazy_niekompletna"]
        assert len(problemy) == 1, f"faktura bez daty przepuszczona w {okres}"
        assert problemy[0].blokuje_zamkniecie is True
        assert problemy[0].numer_dokumentu == "FV/2026/3"
        assert stan.mozna_zamknac is False, f"miesiąc {okres} da się zamknąć mimo faktury bez daty"
