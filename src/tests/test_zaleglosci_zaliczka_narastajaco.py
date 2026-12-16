"""Zaległość zaliczki PIT w `uslugi.zaleglosci` to podatek należny od dochodu od
początku roku z ostatniego miesiąca, którego termin minął (art. 44 ust. 15
ustawy o PIT, t.j. Dz.U. 2026 poz. 592), pomniejszony o zaliczki wpłacone.

Ręcznie, liniowy 19 % (art. 30c ust. 1), bez wpłat:
- styczeń 2027: dochód 10 000 zł, podatek narastająco 1 900,00 zł, termin
  20.02.2027 (sobota) przesunięty na 22.02.2027;
- luty 2027: strata 2 000 zł, dochód narastająco 8 000 zł, podatek narastająco
  8 000 × 19 % = 1 520,00 zł, termin 20.03.2027 (sobota) przesunięty na 22.03.2027.
Suma zaliczek należnych za oba miesiące (1 900 zł) nie jest tu kwotą do zapłaty:
wpłacie podlega różnica między podatkiem od dochodu od początku roku a sumą
zaliczek wpłaconych.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from tests.conftest import zasiej_koszt_kpir, zasiej_zbieg_tytulow

NIP = "1122003017"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2027, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _przygotuj_rok(conn: sqlite3.Connection, koszt_lutego: int) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
    )
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2027,
        miesiac="2027-01",
        data_zdarzenia=date(2027, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura",
        kwota_netto=Decimal("10000"),
        nip_pracodawcow=[],
    )
    zasiej_koszt_kpir(conn, "2027-02", koszt_lutego)


def _zaliczki(wynik: uslugi_zaleglosci.Zaleglosci) -> list[uslugi_zaleglosci.Zaleglosc]:
    return [p for p in wynik.pozycje if p.obowiazek.startswith("Zaliczka PIT")]


def test_zaliczka_po_stracie_w_lutym_spada_do_podatku_narastajaco(tmp_path, conn):
    _przygotuj_rok(conn, koszt_lutego=2000)
    cfg = _cfg(tmp_path)

    przed_terminem_lutowym = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 2, 23))
    assert [
        (p.okres, p.termin, p.brakuje) for p in _zaliczki(przed_terminem_lutowym)
    ] == [("2027-01", date(2027, 2, 22), Decimal("1900"))]

    po_terminie_lutowym = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 3, 23))
    # Okres i termin pozycji to pierwszy miesiąc z przekroczonym progiem (styczeń),
    # kwota to podatek narastająco z ostatniego miesiąca z minionym terminem (luty).
    assert [
        (p.okres, p.termin, p.brakuje, p.dni_po_terminie)
        for p in _zaliczki(po_terminie_lutowym)
    ] == [("2027-01", date(2027, 2, 22), Decimal("1520"), 29)]


def test_zaliczka_ponizej_progu_w_ostatnim_terminie_nie_jest_zaleglosc(tmp_path, conn):
    # Strata 9 000 zł w lutym: dochód narastająco 1 000 zł, podatek 190 zł.
    # Zaległość to podatek narastająco na termin minus wpłaty (nie suma zaliczek
    # miesięcznych), więc 190 zł nie przekracza 1 000 zł: wpłacie nic nie podlega.
    _przygotuj_rok(conn, koszt_lutego=9000)

    wynik = uslugi_zaleglosci.zaleglosci(_cfg(tmp_path), conn, dzisiaj=date(2027, 3, 23))

    assert _zaliczki(wynik) == []
