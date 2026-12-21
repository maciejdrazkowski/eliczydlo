"""Okresy obowiązywania udziałów wspólników spółki cywilnej (usługa `uslugi.spolka_cywilna`).

Art. 8 ust. 1 ustawy o PIT dzieli przychód według prawa do udziału w zysku, ale nie mówi, który udział
obowiązuje, gdy zestaw wspólników zmienia się w roku. Program więc nie liczy zaliczek przez taką zmianę
i odmawia. Oczekiwane kwoty liczone ręcznie: przychód 30 000,00 zł, trzy udziały po 1/3, dochód udziału
10 000,00 zł, zaliczka 19 % = 1 900,00 zł każdemu.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from tests.conftest import kontekst_testowy
from tests.test_spolka_cywilna_zaliczki import _przychod, cfg, conn  # noqa: F401  (fixtury)


def _dodaj(cfg, conn, nazwa: str, udzial: str, od: str = "2027-01-01"):
    return uslugi_spolka.dodaj_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        nazwa=nazwa,
        udzial=udzial,
        forma_opodatkowania="liniowy",
        obowiazuje_od=od,
    )


def _policz(cfg, conn, miesiac: str = "2027-01"):
    return uslugi_spolka.policz_zaliczki(
        cfg, conn, kontekst=kontekst_testowy("test okresów wspólników"), miesiac=miesiac
    )


def _koniec_udzialu(conn, wspolnik_id: int) -> str | None:
    return conn.execute("SELECT obowiazuje_do FROM wspolnik_spolki WHERE id = ?", (wspolnik_id,)).fetchone()[0]


def test_wspolnik_bez_okresu_odmawia_liczenia_bez_zapisu(cfg, conn):
    _przychod(conn, "2027-01", "20000.00")
    conn.execute(
        "INSERT INTO wspolnik_spolki (nazwa, udzial_licznik, udzial_mianownik, forma_opodatkowania) "
        "VALUES ('Stary wiersz', 1, 2, 'liniowy')"
    )
    _dodaj(cfg, conn, "Wspólnik B", "1/2")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _policz(cfg, conn)

    assert blad.value.kod == "spolka.wspolnik_bez_okresu"
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 0


def test_zmiana_zestawu_w_roku_przed_koncem_miesiaca_odmawia(cfg, conn):
    _przychod(conn, "2027-01", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/2", od="2027-03-01")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _policz(cfg, conn, "2027-03")

    assert blad.value.kod == "spolka.zmiana_wspolnikow_w_okresie"
    assert conn.execute("SELECT COUNT(*) FROM zaliczka_wspolnika").fetchone()[0] == 0


def test_miesiac_przed_zmiana_zestawu_liczy_tylko_gdy_udzialy_daja_1(cfg, conn):
    # Wspólnik B wchodzi 1.03, więc za luty obowiązuje sam A z 1/2: suma nie daje 1, zaliczki nie idą.
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/2", od="2027-03-01")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _policz(cfg, conn, "2027-02")

    assert blad.value.kod == "spolka.udzialy_nie_sumuja_sie"


def test_koniec_udzialu_w_roku_blokuje_zaliczki_po_nim(cfg, conn):
    _przychod(conn, "2027-07", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/2")
    uslugi_spolka.zakoncz_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        wspolnik_id=1,
        obowiazuje_do="2027-06-30",
    )
    assert _koniec_udzialu(conn, 1) == "2027-06-30"

    with pytest.raises(NieprawidloweDaneError) as blad:
        _policz(cfg, conn, "2027-07")

    assert blad.value.kod == "spolka.zmiana_wspolnikow_w_okresie"


def test_zakonczenie_w_roku_z_zaliczkami_odmawia_i_nic_nie_zapisuje(cfg, conn):
    _przychod(conn, "2027-01", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/2")
    _policz(cfg, conn, "2027-01")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.zakoncz_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=kontekst_testowy("test okresów wspólników"),
            wspolnik_id=1,
            obowiazuje_do="2027-06-30",
        )

    assert blad.value.kod == "spolka.zaliczka_juz_policzona"
    assert _koniec_udzialu(conn, 1) is None


def test_trzech_wspolnikow_po_jednej_trzeciej_po_poprawce_pierwszego(cfg, conn):
    # Pierwszemu wpisano omyłkowo 1/2. Trzeci wspólnik odmawia, a poprawka naprawia wpis i zaliczki się liczą.
    _przychod(conn, "2027-01", "30000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/3")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, "Wspólnik C", "1/3")
    assert blad.value.kod == "spolka.udzialy_przekraczaja_calosc"

    uslugi_spolka.popraw_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        wspolnik_id=1,
        udzial="1/3",
        forma_opodatkowania="liniowy",
        obowiazuje_od="2027-01-01",
    )
    _dodaj(cfg, conn, "Wspólnik C", "1/3")

    wynik = _policz(cfg, conn, "2027-01")

    assert [z.zaliczka for z in wynik] == [Decimal("1900.00")] * 3


def test_poprawka_po_zaliczkach_tego_roku_odmawia(cfg, conn):
    _przychod(conn, "2027-01", "20000.00")
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    _dodaj(cfg, conn, "Wspólnik B", "1/2")
    _policz(cfg, conn, "2027-01")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.popraw_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=kontekst_testowy("test okresów wspólników"),
            wspolnik_id=1,
            udzial="1/3",
            forma_opodatkowania="liniowy",
            obowiazuje_od="2027-01-01",
        )

    assert blad.value.kod == "spolka.zaliczka_juz_policzona"
    udzial = conn.execute("SELECT udzial_licznik, udzial_mianownik FROM wspolnik_spolki WHERE id = 1").fetchone()
    assert tuple(udzial) == (1, 2)


def test_poprawka_zapisuje_udzial_przed_i_po_w_dzienniku(cfg, conn):
    _dodaj(cfg, conn, "Wspólnik A", "1/2")
    uslugi_spolka.popraw_wspolnika_z_napisu(
        cfg,
        conn,
        kontekst=kontekst_testowy("test okresów wspólników"),
        wspolnik_id=1,
        udzial="1/3",
        forma_opodatkowania="liniowy",
        obowiazuje_od="2027-01-01",
    )

    przed, po = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'spolka.wspolnik.popraw'"
    ).fetchone()
    assert json.loads(przed)["udzial"] == "1/2"
    assert json.loads(po)["udzial"] == "1/3"


def test_data_bez_wartosci_i_koniec_przed_poczatkiem_odmawiaja(cfg, conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, "Wspólnik A", "1/2", od="")
    assert blad.value.kod == "spolka.data_zla"

    _dodaj(cfg, conn, "Wspólnik A", "1/2", od="2027-03-01")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_spolka.zakoncz_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=kontekst_testowy("test okresów wspólników"),
            wspolnik_id=1,
            obowiazuje_do="2027-02-28",
        )
    assert blad.value.kod == "spolka.okres_zly"
    assert _koniec_udzialu(conn, 1) is None
