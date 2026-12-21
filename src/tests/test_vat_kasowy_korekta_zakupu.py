"""Korekta zakupu z ujemnym brutto na metodzie kasowej (art. 86 ust. 10e ustawy o VAT).

Liczby z werdyktu C073#2, policzone ręcznie: zakup 1230,00 zł (VAT 230,00) zapłacony w maju 2027,
korekta -615,00 zł (VAT -115,00) przyjęta w czerwcu 2027. Maj: K_42 = 1000,00 i K_43 = 230,00.
Czerwiec: K_42 = -500,00 i K_43 = -115,00. Program nie odmawia JPK za żaden okres."""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.podatki import vat_kasowy
from eliczydlo.rejestr_vat import model as rv_model
from tests.conftest import oznacz_podmiot

NIP_DOSTAWCY = "1112223344"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _faktura(
    conn,
    *,
    nr: str,
    data: str,
    netto: str,
    vat: str,
    data_nadania: str,
) -> int:
    brutto = str(Decimal(netto) + Decimal(vat))
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, zrodlo, netto_pln, data_wykonania
        ) VALUES (?, ?, ?, 'Dostawca Testowy', '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN',
                  'zakup.xml', 'ksef', ?, ?)
        """,
        (
            f"KSEF-{nr}", f"FV/{nr}", NIP_DOSTAWCY, data, data_nadania, data_nadania, data_nadania,
            netto, vat, brutto, netto, data,
        ),
    )
    conn.commit()
    return db.wymagany_lastrowid(cur)


def _zakup_kasowy(conn, faktura_id: int) -> None:
    rv_model.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia="pelne")
    conn.execute("UPDATE rejestr_vat_zakup SET kasowa = 1 WHERE faktura_zakupu_id = ?", (faktura_id,))
    conn.commit()


def _kwoty_okresu(conn, okres: str) -> list[dict]:
    return [kwoty for _wiersz, kwoty in vat_kasowy.zakupy_okresu(conn, okres)]


def test_korekta_zmniejsza_odliczenie_w_okresie_przyjecia(conn):
    zakup = _faktura(
        conn, nr="C073-1", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-05-20', '1230.00')",
        (zakup,),
    )
    conn.commit()
    _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-2", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
    )
    _zakup_kasowy(conn, korekta)

    assert _kwoty_okresu(conn, "2027-05") == [
        {"k_42": Decimal("1000.00"), "k_43": Decimal("230.00")}
    ]
    assert _kwoty_okresu(conn, "2027-06") == [
        {"k_42": Decimal("-500.00"), "k_43": Decimal("-115.00")}
    ]


def test_korekta_zakupu_ze_zaplatami_odmawia(conn):
    zakup = _faktura(
        conn, nr="C073-3", data="2027-05-10", netto="1000.00", vat="230.00",
        data_nadania="2027-05-10T10:00:05+00:00",
    )
    _zakup_kasowy(conn, zakup)
    korekta = _faktura(
        conn, nr="C073-4", data="2027-06-15", netto="-500.00", vat="-115.00",
        data_nadania="2027-06-15T10:00:05+00:00",
    )
    _zakup_kasowy(conn, korekta)
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata_zakup (faktura_zakupu_id, data_zaplaty, kwota_brutto) "
        "VALUES (?, '2027-06-20', '-615.00')",
        (korekta,),
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy.zakupy_okresu(conn, "2027-06")

    assert blad.value.kod == "podatki.vat_kasowy_korekta_zaplata"
