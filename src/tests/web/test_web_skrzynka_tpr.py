"""Strona skrzynki: informacja TPR spółki w liście terminów.

Strona czyta tę samą funkcję co CLI (`rozliczenie skrzynka`), więc test
sprawdza tekst, który dostaje przeglądarka, a nie wewnętrzne struktury.
Dane wpisuje się wprost do bazy: sprzedaż z `tp = 1` w rejestrze VAT i okres
obrotowy, tak jak po zapisie przez program.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import kontekst_testowy


def _sprzedaz_z_tp(conn: Any, okres: str) -> None:
    rok = int(okres[:4])
    nr = conn.execute(
        "SELECT COUNT(*) + 1 FROM faktura_sprzedazy WHERE seria = 'FV' AND rok = ?", (rok,)
    ).fetchone()[0]
    numer = f"FV/{rok}/{nr}"
    fid = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, seria) VALUES (?, ?, ?, 'FV')",
        (numer, rok, nr),
    ).lastrowid
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, tp) "
        "VALUES (?, ?, '1111111111', 'Nabywca', ?, ?, 1)",
        (okres, fid, numer, f"{okres}-15"),
    )
    conn.commit()


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_skrzynka_spolki_pokazuje_informacje_tpr_za_okres_obrotowy(
    klient, csrf_sesji, baza_ksiegowa: Any
) -> None:
    """Okres 2027 i sprzedaż z TP w marcu 2027: skrzynka na stronie niesie termin 30.11.2028."""
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa,
        kontekst=kontekst_testowy("przygotowanie ksiąg"),
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )
    _sprzedaz_z_tp(baza_ksiegowa, "2027-03")

    strona = klient.get("/skrzynka")

    assert strona.status_code == 200
    assert "Informacja TPR za okres obrotowy „2027”" in strona.text
    assert "30.11.2028" in strona.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_skrzynka_spolki_bez_sprzedazy_tp_nie_pokazuje_informacji_tpr(
    klient, csrf_sesji, baza_ksiegowa: Any
) -> None:
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa,
        kontekst=kontekst_testowy("przygotowanie ksiąg"),
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )

    strona = klient.get("/skrzynka")

    assert strona.status_code == 200
    assert "Informacja TPR" not in strona.text
