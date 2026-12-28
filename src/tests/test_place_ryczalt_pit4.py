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

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE, Konfiguracja
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import lista as place_lista
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, oznacz_podmiot
from tests.test_pit8ar_xml import TERMINOWO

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
        naleznosc_umowy_tekst="200,00",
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
    xml, _wydruk = uslugi_place.zbuduj_pit4r(
        cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=",".join(f"{miesiac:02d}:tak" for miesiac in range(1, 13))
    )
    pola = _pola(xml)
    # XII: tylko zaliczka pracownika 291; zlecenie z ryczałtem nie dokłada 24 zł.
    assert pola["P_81"] == "291"


def test_ryczalt_zapisany_przy_liczeniu_nie_przenosi_sie_po_umowie_o_prace(tmp_path, kontekst):
    """Zlecenie cały listopad 2026 na 200 zł idzie ryczałtem 12 %: 200 × 12 % = 24 zł, zatwierdzone przed
    umową o pracę. Pozycja listy płac liczy się tylko za pełny miesiąc umowy (`uslugi.place`, odmowa
    niepełnego miesiąca), więc zlecenie obejmuje cały listopad. Od 1 grudnia ta sama osoba ma umowę o pracę
    obejmującą cały miesiąc należności, więc bieżąca kartoteka mówi już „pracownik płatnika”.
    Ryczałt zostaje przy pozycji: 24 zł idzie do PIT-8AR (wiersz 6), a zaliczki PIT-4 go nie zawierają.
    Bez zapisu flagi przy liczeniu PIT-8AR traci 24 zł, a PIT-4 dostaje je jako zaliczkę."""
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
        naleznosc_umowy_tekst="200,00",
        **{**wspolne, "obowiazuje_do_tekst": "2026-11-30"},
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
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=zlecenie, brutto_tekst="200,00", godziny_tekst="5",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    assert conn.execute(
        "SELECT ryczalt_zlecenia FROM pozycja_listy_plac WHERE umowa_placowa_id = ?", (zlecenie,)
    ).fetchone()[0] == 1

    uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        pesel=PESEL_ZLECENIUSZ,
        rodzaj="umowa_o_prace",
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=True,
        wymiar_etatu="1/1",
        **{**wspolne, "obowiazuje_od_tekst": "2026-12-01"},
    )

    assert place_lista.ryczalt_po_miesiacu_wyplaty(conn) == {"2026-12": Decimal("200")}
    assert place_lista.podatek_ryczaltu_po_miesiacu_wyplaty(conn) == {"2026-12": Decimal("24")}
    assert place_lista.zaliczki_pit4_po_miesiacu_wyplaty(conn) == {}
    _xml, wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)
    assert "razem: podatek 24.00 zł" in wydruk
    conn.close()


# Osoba do 26. roku życia bez etatu u płatnika (ur. 2005-06-15, PESEL z poprawną sumą kontrolną, jak w
# test_place_lista.py). Zlecenie 200 zł idzie ryczałtem, więc art. 30 ust. 10 ustawy o PIT wyłącza pkt 148.
PESEL_MLODY_ZLECENIOBIORCA = "05261500209"


@pytest.fixture
def lista_zlecenia_mlodego(tmp_path, kontekst):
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
    zlecenie = uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        pesel=PESEL_MLODY_ZLECENIOBIORCA,
        rodzaj="umowa_zlecenia",
        kod_tytulu="041100",
        kup="procent20",
        pit2=False,
        naleznosc_umowy_tekst="200,00",
        wymiar_etatu=None,
        imie="Ola",
        nazwisko="Testowa",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        zarzad_inny_platnik=None,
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


def test_zlecenie_ryczaltem_nie_zwalnia_sie_z_pkt_148_u_osoby_do_26_lat(lista_zlecenia_mlodego):
    # Art. 30 ust. 10 ustawy o PIT: pkt 148 nie stosuje się do przychodu z ryczałtem 12 % (art. 30 ust. 1 pkt 5a).
    # Ręcznie: 200 zł × 12 % = 24 zł. Przed poprawką zwolnienie zjadało całe 200 zł, zaliczka wychodziła 0,
    # a wiersz 6 PIT-8AR i płatność znikały.
    cfg, conn = lista_zlecenia_mlodego
    zaliczka, zwolniony = conn.execute("SELECT zaliczka, zwolniony_art21 FROM pozycja_listy_plac").fetchone()
    assert (Decimal(str(zaliczka)), Decimal(str(zwolniony))) == (Decimal("24"), Decimal("0"))
    assert place_lista.podatek_ryczaltu_po_miesiacu_wyplaty(conn) == {"2026-12": Decimal("24")}
    _xml, wydruk = uslugi_place.zbuduj_pit8ar(cfg, conn, rok=2026, dzisiaj=date(2027, 1, 15), terminowosc=TERMINOWO)
    assert "razem: podatek 24.00 zł" in wydruk


def _zlecenie_z_rata(tmp_path, kontekst, *, naleznosc_umowy_tekst: str | None):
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
        imie="Anna",
        nazwisko="Testowa",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        zarzad_inny_platnik=None,
        naleznosc_umowy_tekst=naleznosc_umowy_tekst,
    )
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
    )
    return cfg, conn, zlecenie, lista_id


def test_rata_zlecenia_nie_idzie_ryczaltem_gdy_naleznosc_umowy_przekracza_prog(tmp_path, kontekst):
    # Art. 30 ust. 1 pkt 5a PIT: próg 200 zł dotyczy kwoty należności z UMOWY. Umowa na 600 zł w ratach po 200 zł
    # nie idzie ryczałtem w żadnej racie: 600 > 200. Przed poprawką rata 200 ≤ 200 dawała ryczałt 24 zł.
    cfg, conn, zlecenie, lista_id = _zlecenie_z_rata(tmp_path, kontekst, naleznosc_umowy_tekst="600,00")
    try:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=zlecenie,
            brutto_tekst="200,00", godziny_tekst="5",
        )
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
        assert place_lista.ryczalt_po_miesiacu_wyplaty(conn) == {}
        assert place_lista.podatek_ryczaltu_po_miesiacu_wyplaty(conn) == {}
    finally:
        conn.close()


def test_zlecenie_bez_kwoty_naleznosci_odmawia_pozycji_zamiast_zgadywac_stawki(tmp_path, kontekst):
    # Bez kwoty z umowy i bez odpowiedzi „nieokreślona” program nie wie, czy ryczałt 12 % się należy, więc odmawia.
    cfg, conn, zlecenie, lista_id = _zlecenie_z_rata(tmp_path, kontekst, naleznosc_umowy_tekst=None)
    try:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_place.dodaj_pozycje_listy_plac(
                cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=zlecenie,
                brutto_tekst="200,00", godziny_tekst="5",
            )
        assert blad.value.kod == "place.naleznosc"
    finally:
        conn.close()


def test_korekta_bez_wartosci_zostawia_naleznosc_a_nieokreslona_dziala_przy_zapisanej_kwocie(tmp_path, kontekst):
    # Korekta bez kwoty (także z pustym tekstem) zostawia zapisaną należność; odpowiedź „nieokreślona” czyści kwotę
    # i działa przy zapisanej kwocie. Ten test sprawdza usługę; mapowanie flag i pól na nią pilnują testy CLI,
    # okna i strony (`--naleznosc-nieokreslona`, pole „nieokreślona”).
    cfg, conn, zlecenie, _ = _zlecenie_z_rata(tmp_path, kontekst, naleznosc_umowy_tekst="600,00")

    def skoryguj(**kwargs) -> None:
        uslugi_place.skoryguj_umowe_placowa(
            cfg, conn, kontekst=kontekst, umowa_id=zlecenie, rodzaj="umowa_zlecenia",
            obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst=None, wynagradzany=True,
            kod_tytulu="041100", kup="procent20", pit2=False, ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False, pit2_platnikow=1, wniosek_31c=False, **kwargs,
        )

    try:
        skoryguj()
        umowa = place_kartoteka.pobierz_umowe(conn, zlecenie)
        assert umowa.naleznosc_umowy == Decimal("600")
        assert umowa.naleznosc_nieokreslona is False

        skoryguj(naleznosc_umowy_tekst="")
        assert place_kartoteka.pobierz_umowe(conn, zlecenie).naleznosc_umowy == Decimal("600")

        skoryguj(naleznosc_nieokreslona=True)
        umowa = place_kartoteka.pobierz_umowe(conn, zlecenie)
        assert umowa.naleznosc_umowy is None
        assert umowa.naleznosc_nieokreslona is True

        skoryguj(naleznosc_umowy_tekst="200,00")
        umowa = place_kartoteka.pobierz_umowe(conn, zlecenie)
        assert umowa.naleznosc_umowy == Decimal("200")
        assert umowa.naleznosc_nieokreslona is False
    finally:
        conn.close()
