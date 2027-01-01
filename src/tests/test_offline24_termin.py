"""Termin dosyłki faktury offline24 (art. 106nda ust. 2 ustawy o VAT).

Faktura w trybie offline24 idzie do KSeF niepóźniej niż w następnym dniu roboczym po dniu
wystawienia. Dzień roboczy liczy się bez sobót, niedziel i świąt ustawowych. Wartości
oczekiwane liczone z kalendarza: 5.03.2027 to piątek, 6 i 7.03.2027 to sobota i niedziela,
a w tym tygodniu nie ma świąt (Wielkanoc 2027 to 28.03)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.ksef.dosylka import termin_dosylki_offline24
from eliczydlo.uslugi import ksef as uslugi_ksef
from tests.stare_fikstury import oznacz_podmiot


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _faktura(conn, *, numer: str, data: str, tryb: str, status: str, przypadek: str | None) -> int:
    kursor = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia, "
        "nabywca_nip, nabywca_nazwa, status, tryb_wystawienia, offline_przypadek) "
        "VALUES (?, 2027, ?, ?, '1111111111', 'Nabywca testowy', ?, ?, ?)",
        (numer, int(numer.split("/")[1]), data, status, tryb, przypadek),
    )
    conn.commit()
    return int(kursor.lastrowid)


def test_piatek_5_03_2027_ma_termin_poniedzialek_8_03_2027():
    assert date(2027, 3, 5).weekday() == 4  # piątek
    assert termin_dosylki_offline24(date(2027, 3, 5)) == date(2027, 3, 8)


def test_termin_faktury_offline24_z_bazy(conn):
    id_offline = _faktura(
        conn, numer="FV/1/03/2027", data="2027-03-05", tryb="offline", status="offline", przypadek=None
    )

    assert uslugi_ksef.termin_dosylki_faktury(conn, id_offline) == date(2027, 3, 8)


def test_faktura_online_i_awaryjna_nie_maja_terminu_offline24(conn):
    id_online = _faktura(
        conn, numer="FV/2/03/2027", data="2027-03-05", tryb="online", status="przyjeta", przypadek=None
    )
    id_awaria = _faktura(
        conn, numer="FV/3/03/2027", data="2027-03-05", tryb="offline", status="offline", przypadek="awaria"
    )

    assert uslugi_ksef.termin_dosylki_faktury(conn, id_online) is None
    assert uslugi_ksef.termin_dosylki_faktury(conn, id_awaria) is None
