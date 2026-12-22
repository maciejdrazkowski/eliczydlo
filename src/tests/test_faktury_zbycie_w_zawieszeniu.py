"""Sprzedaż w zawieszeniu działalności (art. 25 ust. 1 i 2 pkt 3 ustawy Prawo przedsiębiorców).

W okresie zawieszenia faktura sprzedaży datowana w zawieszeniu odmawia, a zbycie własnego środka trwałego
albo wyposażenia przechodzi tylko z jawną flagą wystawiającego. Korekta (seria FK) nie ma tej blokady.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import FakturyError
from eliczydlo.core import db
from eliczydlo.faktury import wystaw


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zawieszenie_luty_marzec(conn) -> None:
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2027-02-01', '2027-03-31', 'wpis CEIDG 1/2027')"
    )
    conn.commit()


def test_sprzedaz_w_zawieszeniu_odmawia_bez_flagi(conn):
    _zawieszenie_luty_marzec(conn)
    with pytest.raises(FakturyError) as blad:
        wystaw._sprawdz_sprzedaz_poza_zawieszeniem(conn, "FV", date(2027, 2, 10), False)
    assert blad.value.kod == "faktury.sprzedaz_w_zawieszeniu"
    assert "pkt 3" in str(blad.value)


def test_zbycie_srodka_trwalego_w_zawieszeniu_przechodzi_z_flaga(conn):
    _zawieszenie_luty_marzec(conn)
    wystaw._sprawdz_sprzedaz_poza_zawieszeniem(conn, "FV", date(2027, 2, 10), True)


def test_korekta_i_dzien_po_zawieszeniu_przechodza_bez_flagi(conn):
    _zawieszenie_luty_marzec(conn)
    wystaw._sprawdz_sprzedaz_poza_zawieszeniem(conn, "FK", date(2027, 2, 10), False)
    wystaw._sprawdz_sprzedaz_poza_zawieszeniem(conn, "FV", date(2027, 4, 1), False)
