"""Kolumna 5 KPiR przy zakupie spoza KSeF: kod kraju dostawcy plus numer bez kodu, tak jak w JPK_PKPiR.

Dawna reguła sprawdzała tylko, czy dwa pierwsze znaki numeru są literami. Numer dostawcy z innego kraju, który
zaczyna się od dwóch liter (tu AB), traciłby kod kraju (US), a w JPK ten sam wiersz miał go zawsze.
"""

from __future__ import annotations

import pytest

from eliczydlo.uslugi import zakupy_zagraniczne
from tests.stare_fikstury import kontekst_testowy, oznacz_profil_vat
from tests.test_zakupy_zagraniczne import cfg, conn  # noqa: F401 (fixtury tego modułu)


def _zakup(cfg, conn, kraj: str, nr_vat: str):
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
        cfg,
        conn,
        kontekst=kontekst_testowy("zakup spoza KSeF"),
        numer_faktury="ZAG-0001",
        nazwa_dostawcy="Dostawca Testowy",
        kraj_dostawcy=kraj,
        nr_vat_dostawcy=nr_vat,
        adres_dostawcy="Testowa 1, Miasto",
        data_wystawienia="2026-10-31",
        data_wykonania="2026-10-31",
        data_zaplaty="2026-10-31",
        waluta="USD",
        kwota_netto="10.00",
        kurs_nbp="3.9251",
        tabela_nbp="212/A/NBP/2026",
        kurs_vat="3.9251",
        tabela_vat="212/A/NBP/2026",
        odliczenie="pelne",
        stawka_vat="23",
        potwierdzam_art_28b=True,
    )


@pytest.mark.parametrize(
    ("kraj", "nr_vat", "oczekiwana_kol5"),
    [
        # Dwie litery numeru to nie prefiks kraju: kod kraju dostawcy zostaje z przodu.
        ("US", "AB1234", "USAB1234"),
        # Numer z prefiksem kraju zostaje jak był.
        ("DE", "DE123456789", "DE123456789"),
        # Grecja ma prefiks VAT UE EL, a nie GR.
        ("GR", "EL123456789", "EL123456789"),
    ],
)
def test_kol5_niesie_kod_kraju_dostawcy(cfg, conn, kraj, nr_vat, oczekiwana_kol5):
    oznacz_profil_vat(conn, status_vat="czynny")
    _zakup(cfg, conn, kraj, nr_vat)

    (kol5,) = conn.execute(
        "SELECT kol5_id_podatkowy_kraj FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()
    assert kol5 == oczekiwana_kol5
