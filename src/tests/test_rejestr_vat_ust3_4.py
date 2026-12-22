"""Rejestr VAT dla usługi z art. 19a ust. 3 i 4 rozliczanej okresami (I-2, I-3).

Okres w rejestrze to miesiąc końca okresu (data sprzedaży), bo obowiązek podatkowy zostaje na zasadzie ogólnej.
Flaga ust. 3 i 4 nie uruchamia reguły ust. 5 pkt 4 (wystawienie albo termin płatności), więc ta sama faktura
z flagą ust. 5 pkt 4 dałaby inny miesiąc. Kontrola na tej różnicy dowodzi, że flagi nie wolno mylić.

Dane ręczne: wystawienie 01.10.2026, koniec okresu 31.12.2026, termin płatności 10.11.2026 (używany tylko przez
ust. 5 pkt 4). Ust. 3 i 4 -> miesiąc 2026-12. Ust. 5 pkt 4 -> min(01.10, 10.11) = 01.10 -> miesiąc 2026-10.
"""

from __future__ import annotations

import pytest

from eliczydlo.core import db
from eliczydlo.rejestr_vat import model as rv

_NIP_SPRZEDAWCY = "1122003017"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wstaw_fakture(conn, *, nr_w_roku: int, ust3_4: int, ust5_pkt4: int, termin: str | None) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef, termin_platnosci,
            okres_od, okres_do, usluga_art19a_ust3_4, usluga_art19a_5pkt4
        ) VALUES (?, 2026, ?, '2026-10-01', '2026-12-31', ?, '1112223344',
                  'Najemca Testowy', 'ul. Testowa 1', 'vat', '1000', '230', '1230',
                  'przyjeta', ?, ?, '2026-01-01', '2026-12-31', ?, ?)
        """,
        (
            f"FV/2026/{nr_w_roku}",
            nr_w_roku,
            _NIP_SPRZEDAWCY,
            f"1234567890-20261001-ABCDEF{nr_w_roku:06d}-A1",
            termin,
            ust3_4,
            ust5_pkt4,
        ),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Najem roczny', '1', 'szt', '1000', '1000', '23', '230', '1230')
        """,
        (faktura_id,),
    )
    return faktura_id


def test_ust3_4_okres_w_rejestrze_to_miesiac_konca_okresu(conn):
    faktura_id = _wstaw_fakture(conn, nr_w_roku=1, ust3_4=1, ust5_pkt4=0, termin=None)
    assert rv.okres_sprzedazy(conn, faktura_id) == "2026-12"


def test_ust3_4_zasilenie_zapisuje_wiersz_w_miesiacu_konca_okresu(conn):
    faktura_id = _wstaw_fakture(conn, nr_w_roku=1, ust3_4=1, ust5_pkt4=0, termin=None)
    rv.zasilanie_sprzedaz(conn, faktura_id)
    okres = conn.execute(
        "SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()[0]
    assert okres == "2026-12"


def test_ust5_pkt4_z_tymi_samymi_datami_idzie_z_wystawienia_a_nie_z_konca_okresu(conn):
    faktura_id = _wstaw_fakture(conn, nr_w_roku=2, ust3_4=0, ust5_pkt4=1, termin="2026-11-10")
    assert rv.okres_sprzedazy(conn, faktura_id) == "2026-10"
