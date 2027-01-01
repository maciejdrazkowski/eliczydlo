"""Poprawki z recenzji H05: serwer MCP (C172#1–#5) i wykaz składników (C261#1).

Oczekiwane wartości wpisane ręcznie z zapisu w testach.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.klienci import polecenia
from eliczydlo.kpir import srodki_trwale
from eliczydlo.mcp import serwer
from eliczydlo.uslugi import inicjacja
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _opisy() -> dict[str, str]:
    return {opis["name"]: opis["description"] for opis in serwer.opis_narzedzi()}


# --- C172#1 i C172#3: opisy narzędzi nie obiecują tego, czego wynik nie zawiera -----------


def test_vat_nie_udaje_rejestru_vat():
    opisy = _opisy()
    for nazwa in ("vat_sprzedaz", "vat_zakup"):
        assert "Rejestr VAT" not in opisy[nazwa]
        assert "To nie jest rejestr VAT" in opisy[nazwa]


def test_kpir_opis_nie_obiecuje_sum_miesiecy():
    opis = _opisy()["kpir_wiersze"]
    assert "takimi, jakie pokazuje ekran" not in opis
    assert "sum miesięcznych wynik nie zawiera" in opis


# --- C172#5: okres spoza RRRR-MM odmawia zanim dotknie bazy --------------------------------


@pytest.mark.parametrize("okres", ["2026-03-15", "2026-3", "2026-13", "03-2026"])
def test_zly_okres_skrzynki_odmawia_kodem(okres):
    with pytest.raises(NieprawidloweDaneError) as blad:
        serwer._argumenty(serwer._narzedzie("skrzynka_pracy"), {"okres": okres})
    assert blad.value.kod == "mcp.argument_okres"


def test_zaliczka_z_miesiacem_bez_zera_odmawia_przed_adapterem():
    with pytest.raises(NieprawidloweDaneError) as blad:
        serwer._argumenty(serwer._narzedzie("podatki_zaliczka"), {"miesiac": "2026-3"})
    assert blad.value.kod == "mcp.argument_okres"


def test_poprawny_okres_i_pusty_dla_skrzynki_przechodza():
    narzedzie = serwer._narzedzie("skrzynka_pracy")
    assert serwer._argumenty(narzedzie, {"okres": "2026-03"}) == ["2026-03"]
    assert serwer._argumenty(narzedzie, {"okres": ""}) == [""]


# --- C172#4: ścieżka w udanym wyniku nie wychodzi do klienta MCP ---------------------------


def test_sciezka_w_tekście_wyniku_jest_zastapiona():
    wynik = {
        "naprawa": "obejrzyj /home/jan/dane/plik.xml i popraw",
        "bledy_zrodel": [{"zrodlo": "Skrzynka", "blad": "brak /tmp/x/y"}],
        "okres": "2026-03",
    }
    czysty = serwer._bez_sciezek_w_wyniku(wynik, [])
    assert czysty["naprawa"] == "obejrzyj <ścieżka> i popraw"
    assert czysty["bledy_zrodel"][0]["blad"] == "brak <ścieżka>"
    assert czysty["okres"] == "2026-03"


# --- C172#2: KPiR nie wychodzi dla spółki na księgach handlowych ---------------------------


def test_kpir_dla_spolki_odmawia_zamiast_pustej_listy(tmp_path):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        with pytest.raises(KonfiguracjaError):
            polecenia.pobierz_wiersze_ksiegi(cfg, conn, 2026, kontekst=kontekst_testowy("mcp"))
    finally:
        conn.close()


# --- C261#1: wykaz na dzień zakończenia zawiera wyposażenie --------------------------------


def _wyposazenie(conn, lp, nazwa, przyjecie, cena, likwidacja=None, przyczyna=None, nabycie=None):
    conn.execute(
        "INSERT INTO wyposazenie (lp, data_nabycia, data_przyjecia, numer_dowodu_zakupu, nazwa, "
        "cena_nabycia, data_likwidacji, przyczyna_likwidacji) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (lp, nabycie or przyjecie, przyjecie, f"FV/{lp}/2026", nazwa, cena, likwidacja, przyczyna),
    )


def test_wykaz_zawiera_wyposazenie_przyjete_i_nieskreslone(conn):
    _wyposazenie(conn, 1, "Monitor", "2026-03-12", "899.00", nabycie="2026-03-05")
    _wyposazenie(conn, 2, "Biurko", "2026-04-02", "450.00", "2026-06-01", "zepsute")
    _wyposazenie(conn, 3, "Krzesło", "2027-01-06", "300.00")

    wykaz = srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 12, 31))

    assert [(w.lp, w.nazwa) for w in wykaz] == [(1, "Monitor")]
    monitor = wykaz[0]
    # Data nabycia (5.03) różni się od przyjęcia (12.03): wykaz podaje nabycie, nie przyjęcie.
    assert monitor.data_nabycia == date(2026, 3, 5)
    assert monitor.wydatki == Decimal("899.00")
    # Wyposażenie idzie w koszty w całości, więc zaliczona część i wartość początkowa to cena.
    assert monitor.zaliczone_do_kosztow == Decimal("899.00")
    assert monitor.wartosc_poczatkowa == Decimal("899.00")
    assert monitor.suma_odpisow == Decimal("0")
    assert "bez odpisów" in monitor.metoda_amortyzacji


def test_wykaz_bez_wyposazenia_jak_przedtem(conn):
    assert srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 12, 31)) == ()
