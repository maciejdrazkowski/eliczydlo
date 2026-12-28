"""Formularz wpłaty ewidencji PIT: rodzaj `zaliczka_cit` pojawia się tylko dla podmiotu, który płaci CIT.

Pole „Okres obrotowy (zaliczka CIT)” w oknie i na stronie wybiera okres dla tego rodzaju. Bez rodzaju w liście
pole było martwe, a JDG nie może dostać rodzaju, którego nie płaci."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.conftest import oznacz_profil_vat
from tests.test_uslugi_podatki_skladka_i_platnosci import _cfg, conn  # noqa: F401 — fikstura `conn`
from tests.test_uslugi_rozliczenie_spolka import spolka  # noqa: F401 — fikstura `spolka`


def test_ewidencja_spolki_ma_zaliczke_cit_w_formularzu(spolka):  # noqa: F811 — fikstura z importu
    dane = uslugi_podatki.dane_ewidencji_wplat(spolka.cfg, spolka.conn, 2026)

    assert wplaty.RODZAJ_ZALICZKA_CIT in {kod for kod, _nazwa in dane.rodzaje}


def test_ewidencja_jdg_nie_oferuje_zaliczki_cit(tmp_path, conn):  # noqa: F811 — fikstura z importu
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2026, 7, 14))

    dane = uslugi_podatki.dane_ewidencji_wplat(cfg, conn, 2026)

    assert wplaty.RODZAJ_ZALICZKA_CIT not in {kod for kod, _nazwa in dane.rodzaje}


@pytest.mark.parametrize("rodzaj", [wplaty.RODZAJ_ZALICZKA_PIT])
def test_ewidencja_z_filtrem_rodzaju_nie_dopisuje_zaliczki_cit(rodzaj, spolka):  # noqa: F811
    dane = uslugi_podatki.dane_ewidencji_wplat(spolka.cfg, spolka.conn, 2026, rodzaj=rodzaj)

    assert wplaty.RODZAJ_ZALICZKA_CIT not in {kod for kod, _nazwa in dane.rodzaje}


def test_ewidencja_spolki_ma_oba_rodzaje_po_cit8_a_jdg_nie(tmp_path, conn, spolka):  # noqa: F811
    # Formularz spółki z o.o. dostaje `doplata_cit8` i `odsetki_zaliczek_cit` pod tym samym warunkiem co zaliczka CIT.
    # JDG nie płaci CIT, więc tych rodzajów nie ma. Bez poprawki spółka nie widzi ani jednego z dwóch rodzajów.
    kody = {kod for kod, _nazwa in uslugi_podatki.dane_ewidencji_wplat(spolka.cfg, spolka.conn, 2026).rodzaje}
    assert {wplaty.RODZAJ_DOPLATA_CIT8, wplaty.RODZAJ_ODSETKI_ZALICZEK_CIT} <= kody

    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2026, 7, 14))
    jdg = {kod for kod, _nazwa in uslugi_podatki.dane_ewidencji_wplat(cfg, conn, 2026).rodzaje}
    assert wplaty.RODZAJ_DOPLATA_CIT8 not in jdg
    assert wplaty.RODZAJ_ODSETKI_ZALICZEK_CIT not in jdg
