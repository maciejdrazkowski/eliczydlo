"""Testy `kpir.stan` — stan księgi jako dane, nie wydruk (sekcja
2). CLI (`kpir status`) ma dawać identyczne wyjście co przed
 — to sprawdza `test_entrypoint.py`/`test_cli_faktury_pozycje.py`
uruchamiające cały `main`; tu testujemy samą funkcję domenową i
formater z osobna."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir.stan import StanKsiegi, StanMiesiaca, formatuj_stan_ksiegi, stan_ksiegi


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_stan_ksiegi_bez_remanentu_i_bez_wpisow(conn):
    stan = stan_ksiegi(conn, 2026)
    assert stan == StanKsiegi(rok=2026, remanent_istnieje=False, miesiace=())


def test_stan_ksiegi_z_remanentem_bez_dalszych_wpisow(conn):
    # Remanent SAM jest wpisem kpir_wpis (Lp. 1), więc miesiąc spisu
    # pojawia się na liście miesięcy — to samo zachowanie co przed.
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    stan = stan_ksiegi(conn, 2026)
    assert stan.remanent_istnieje is True
    assert stan.miesiace == (
        StanMiesiaca(
            miesiac="2026-07", zamkniety=False, przychod=Decimal("0"), koszty=Decimal("0")
        ),
    )


def test_stan_ksiegi_z_wpisami_otwarty_miesiac(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura testowa",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
    )

    stan = stan_ksiegi(conn, 2026)
    assert stan.remanent_istnieje is True
    assert stan.miesiace == (
        StanMiesiaca(
            miesiac="2026-07", zamkniety=False, przychod=Decimal("0"), koszty=Decimal("0")
        ),
        StanMiesiaca(
            miesiac="2026-08",
            zamkniety=False,
            przychod=Decimal("1000.00"),
            koszty=Decimal("0"),
        ),
    )


def test_stan_ksiegi_miesiac_zamkniety(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura testowa",
        kwota_netto=Decimal("500.00"),
        nip_pracodawcow=[],
    )
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")

    stan = stan_ksiegi(conn, 2026)
    stany = {m.miesiac: m.zamkniety for m in stan.miesiace}
    assert stany["2026-08"] is True
    assert stany["2026-07"] is False


def test_stan_ksiegi_wiele_miesiecy_posortowane(conn):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    for miesiac, data in (("2026-09", date(2026, 9, 5)), ("2026-08", date(2026, 8, 20))):
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac=miesiac,
            data_zdarzenia=data,
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Testowa",
            opis="Faktura testowa",
            kwota_netto=Decimal("100.00"),
            nip_pracodawcow=[],
        )

    stan = stan_ksiegi(conn, 2026)
    assert [m.miesiac for m in stan.miesiace] == ["2026-07", "2026-08", "2026-09"]


def test_formatuj_stan_ksiegi_brak_remanentu_brak_wpisow():
    stan = StanKsiegi(rok=2026, remanent_istnieje=False, miesiace=())
    tekst = formatuj_stan_ksiegi(stan)
    assert tekst == (
        "kpir status: rok=2026\n"
        "  remanent początkowy: BRAK — wymagany przed jakimkolwiek "
        "wpisem (`kpir remanent`)\n"
        "  brak wpisów KPIR w tym roku."
    )


def test_formatuj_stan_ksiegi_z_miesiacami():
    stan = StanKsiegi(
        rok=2026,
        remanent_istnieje=True,
        miesiace=(
            StanMiesiaca("2026-07", zamkniety=True, przychod=Decimal("0"), koszty=Decimal("0")),
            StanMiesiaca(
                "2026-08", zamkniety=False, przychod=Decimal("1000.00"), koszty=Decimal("200.00")
            ),
        ),
    )
    tekst = formatuj_stan_ksiegi(stan)
    linie = tekst.splitlines()
    assert linie[0] == "kpir status: rok=2026"
    assert linie[1] == "  remanent początkowy: TAK"
    assert linie[2] == "  2026-07: ZAMKNIĘTY  przychód=0 zł, koszty=0 zł"
    assert linie[3] == "  2026-08: otwarty    przychód=1000.00 zł, koszty=200.00 zł"
