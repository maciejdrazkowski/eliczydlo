"""Testy na warstwie usług: `uslugi.kpir.zapisz_remanent_i_eksportuj`
/ `zapisz_remanent_koncowy_i_eksportuj` podają `pierwszy_rok_dzialalnosci`
(z `cfg.data_rozpoczecia.year`) do sprawdzenia ciągłości remanentów
automatycznie — CLI i przyszła GUI dostają je identycznie, bez własnego
wyliczania roku startu. `WynikRemanentu`/`WynikRemanentuKoncowego.
ciaglosc` niesie wynik do wołającego bez ponownego odpytywania bazy.

Osobny plik od `test_uslugi_eksport_po_mutacji.py` — ten sam powód co
przy `test_uslugi_podatki_zapisz_wplate_vat.py` w: unikanie drugiego
pisarza na pliku należącym do innego zadania/właściciela."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.stare_fikstury import oznacz_podmiot, wstaw_rachunek_wlasny_domyslny


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    # Firma startuje w 2026 (dzien dowolny w roku — liczy sie tylko rok) —
    # 2026 jest wiec "pierwszym rokiem dzialalnosci" dla.
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _wpisy_niezgodnosci(conn) -> list[tuple]:
    return conn.execute(
        "SELECT operacja FROM dziennik_zdarzen "
        "WHERE operacja = 'remanent_niezgodnosc_ciaglosci'"
    ).fetchall()


def test_pierwszy_rok_dzialalnosci_zwraca_stan_pierwszy_rok(cfg, conn, kontekst):
    """Rok 2026 to `cfg.data_rozpoczecia.year` — pierwszy rok, brak
    poprzednika, zapis MUSI się udać niezależnie od tego, że
    `remanent(2025, 'koncowy')` fizycznie nie istnieje."""
    wynik = uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    assert wynik.ciaglosc.stan == "pierwszy_rok"
    assert _wpisy_niezgodnosci(conn) == []


def test_kolejny_rok_zgodny_nie_zostawia_sladu(cfg, conn, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("500.00"), kontekst=kontekst
    )
    wynik = uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("500.00"), kontekst=kontekst
    )
    assert wynik.ciaglosc.stan == "zgodne"
    assert _wpisy_niezgodnosci(conn) == []


def test_kolejny_rok_niezgodny_nie_blokuje_zapisu_ale_zostawia_slad(cfg, conn, kontekst):
    """ decyzja: ostrzeżenie ze śladem, nie odmowa. Zapis remanentu
    2027 musi się udać (wynik.wpis_id istnieje) mimo niezgodności z
    remanentem końcowym 2026."""
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("500.00"), kontekst=kontekst
    )
    wynik = uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("999.00"), kontekst=kontekst
    )
    assert wynik.wpis_id is not None
    assert wynik.ciaglosc.stan == "niezgodne"
    assert wynik.ciaglosc.roznica == Decimal("499.00")
    assert len(_wpisy_niezgodnosci(conn)) == 1


def test_remanent_koncowy_bez_nastepnego_roku_to_brak_danych(cfg, conn, kontekst):
    """Najczęstszy porządek — zamknięcie roku 2026 zanim ktokolwiek wpisał
    cokolwiek o roku 2027. `ciaglosc.stan == 'brak_danych'`, nie
    'niezgodne': program NIE WIE, nie zgaduje zera."""
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    wynik = uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("500.00"), kontekst=kontekst
    )
    assert wynik.remanent_id is not None
    assert wynik.ciaglosc.stan == "brak_danych"
    assert wynik.ciaglosc.remanent_poczatkowy is None
    assert _wpisy_niezgodnosci(conn) == []


def test_remanent_koncowy_sprawdza_do_przodu_gdy_nastepny_rok_juz_zapisany(cfg, conn, kontekst):
    """Odwrotny porządek: 2027 poczatkowy wpisany przed zamknieciem 2026 —
    zapis koncowego 2026 sam sprawdza zgodnosc z juz istniejacym 2027."""
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("999.00"), kontekst=kontekst
    )
    wynik = uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("500.00"), kontekst=kontekst
    )
    assert wynik.ciaglosc.stan == "niezgodne"
    assert len(_wpisy_niezgodnosci(conn)) == 1


def test_sprawdz_ciaglosc_remanentow_jest_czystym_odczytem_bez_sladu(cfg, conn, kontekst):
    """`uslugi.kpir.sprawdz_ciaglosc_remanentow` — brama do odczytu na
    żądanie (np. GUI). Nawet gdy stan jest 'niezgodne', wołanie samej tej
    funkcji NIE dopisuje śladu (to robi wyłącznie zapis remanentu) — więc
    wielokrotne odświeżenie ekranu nie zaśmieca dziennika."""
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("500.00"), kontekst=kontekst
    )
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("999.00"), kontekst=kontekst
    )
    slady_po_zapisie = len(_wpisy_niezgodnosci(conn))
    assert slady_po_zapisie == 1

    for _ in range(3):
        wynik = uslugi_kpir.sprawdz_ciaglosc_remanentow(cfg, conn, 2027)
        assert wynik.stan == "niezgodne"

    assert len(_wpisy_niezgodnosci(conn)) == slady_po_zapisie
