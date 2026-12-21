"""Zlecenie z ryczałtem 12 % nie wchodzi do zaliczek PIT-4 ani do PIT-4R (C187#2).

Liczby policzone ręcznie z przepisów:
- pracownik 6000,00 z PIT-2: zaliczka 291 zł (jak w `test_place_pit4r.py`, art. 41 i 27 ust. 1);
- zlecenie 200,00 zł dla osoby spoza pracowników: należność nie przekracza progu 200 zł (włącznie),
  więc idzie ryczałtem 12 % (art. 30 ust. 1 pkt 5a ustawy o PIT): 200 × 12 % = 24 zł. To podatek
  zryczałtowany, deklarowany w PIT-8AR (art. 42 ust. 1a), a nie zaliczka PIT-4.
Lista za 2026-11, wypłata 2026-12-10. Oczekiwane: PIT-4 za 2026-12 = 291, PIT-4R wiersz XII = 291,
PIT-8AR = 24.

Dane fikcyjne: PESEL-e z poprawną sumą kontrolną, NIP testowy z `tests.conftest`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE, Konfiguracja
from eliczydlo.place import lista as place_lista
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

PESEL_PRACOWNIK = "90010100009"  # 1990-01-01
PESEL_ZLECENIUSZ = "85122000017"  # 1985-12-20
NS = "{http://crd.gov.pl/wzor/2023/11/07/12978/}"
XSD_DIR: Path = SCHEMATY_XSD_DOMYSLNE


def _cfg(tmp_path: Path) -> Konfiguracja:
    dane: dict[str, object] = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        "jpk": {"kod_urzedu_skarbowego": "1472"},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def lista_z_ryczaltem(tmp_path, kontekst):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    wspolne = {
        "imie": "Anna",
        "nazwisko": "Testowa",
        "obowiazuje_od_tekst": "2026-01-01",
        "obowiazuje_do_tekst": None,
        "wynagradzany": True,
        "ppk": "nie_uczestniczy",
        "dobrowolne_chorobowe": False,
        "zarzad_inny_platnik": None,
    }
    pracownik = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        pesel=PESEL_PRACOWNIK,
        rodzaj="umowa_o_prace",
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=True,
        wymiar_etatu="1/1",
        **wspolne,
    )
    zlecenie = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        pesel=PESEL_ZLECENIUSZ,
        rodzaj="umowa_zlecenia",
        kod_tytulu="041100",
        kup="procent20",
        pit2=False,
        wymiar_etatu=None,
        **wspolne,
    )
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=pracownik, brutto_tekst="6000,00"
    )
    # 200 zł / 5 godzin = 40 zł za godzinę, powyżej minimum z 2026 r.
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=zlecenie,
        brutto_tekst="200,00",
        godziny_tekst="5",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    yield cfg, conn
    conn.close()


def _pola(xml: bytes) -> dict[str, str]:
    root = etree.fromstring(xml)
    szczegoly = root.find(f"{NS}PozycjeSzczegolowe")
    assert szczegoly is not None
    return {el.tag.removeprefix(NS): el.text or "" for el in szczegoly}


def test_zaliczki_pit4_maja_tylko_zaliczke_pracownika(lista_z_ryczaltem):
    _, conn = lista_z_ryczaltem
    assert place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn) == {"2026-12": Decimal("291")}


def test_ryczalt_jest_przychodem_pit8ar_i_nie_zaliczka(lista_z_ryczaltem):
    _, conn = lista_z_ryczaltem
    assert place_lista.ryczalt_po_miesiacu_wyplaty(conn) == {"2026-12": Decimal("200")}


def test_pit4r_wiersz_zlecen_grudnia_bez_ryczaltu(lista_z_ryczaltem):
    cfg, conn = lista_z_ryczaltem
    xml, _wydruk = uslugi_place.zbuduj_pit4r(cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15))
    pola = _pola(xml)
    # XII: tylko zaliczka pracownika 291; zlecenie z ryczałtem nie dokłada 24 zł.
    assert pola["P_81"] == "291"
