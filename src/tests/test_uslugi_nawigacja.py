"""Jedna tabela menu (`uslugi.nawigacja`): ekrany, widoczność według formy, zakładki i cele Skrzynki.

Okno i strona biorą menu z tego samego miejsca, więc test tu sprawdza tabelę, a nie
widżety. Wartości oczekiwane podane są ręcznie z listy pozycji w zleceniu.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.uslugi import inicjacja, nawigacja
from eliczydlo.web import ekrany_gui
from tests.conftest import (
    DATA_ROZPOCZECIA_TESTOWA,
    NIP_TESTOWY,
    NIP_TESTOWY_SPOLKA,
    kontekst_testowy,
    uzupelnij_braki_konfiguracji,
)

NIP_TESTOWY_CYWILNA = "6312000059"
SRC = Path(__file__).resolve().parents[1] / "eliczydlo"
OKRES = "2026-11"


@pytest.fixture
def trzy_formy(tmp_path, _rejestr_podmiotow_pod_tmp) -> dict[str, core_config.Konfiguracja]:
    """JDG, spółka z o.o. (`sp_zoo`) i spółka cywilna, każda założona procedurą `zaloz_podmiot`."""
    sekrety = tmp_path / "sekrety-nawigacja"
    sekrety.mkdir()
    wynik: dict[str, core_config.Konfiguracja] = {}
    for forma, nip in (("jdg", NIP_TESTOWY), ("sp_zoo", NIP_TESTOWY_SPOLKA), ("sp_cywilna", NIP_TESTOWY_CYWILNA)):
        zalozony = inicjacja.zaloz_podmiot(
            tmp_path / f"firma-{forma}",
            kontekst=kontekst_testowy(reason="menu", nip=nip),
            nip=nip,
            nazwa=f"Firma {forma}",
            data_rozpoczecia=DATA_ROZPOCZECIA_TESTOWA,
            sekrety_katalog=sekrety.as_posix(),
            rejestr=_rejestr_podmiotow_pod_tmp,
            forma_prawna=forma,
        )
        uzupelnij_braki_konfiguracji(zalozony.plik_config)
        wynik[forma] = core_config.wczytaj(sciezka_config=zalozony.plik_config)
    return wynik


@pytest.fixture
def conn() -> sqlite3.Connection:
    """Menu bez warunków nie czyta bazy; połączenie pusta baza wystarcza."""
    return sqlite3.connect(":memory:")


def _etykiety(pozycje: tuple[nawigacja.PozycjaMenu, ...]) -> set[str]:
    return {z.etykieta for p in pozycje for z in p.zakladki}


# --- tabela ekranów -----------------------------------------------------------


def test_wszystkie_ekrany_to_dokladnie_klucze_tabeli_ekranow():
    assert nawigacja.wszystkie_ekrany() == {e.klucz for e in ekrany_gui.EKRANY}


def test_kazdy_ekran_ma_jedna_zakladke_w_menu():
    klucze = [z.ekran for p in nawigacja.MENU for z in p.zakladki]
    assert len(klucze) == len(set(klucze))
    assert set(klucze) == nawigacja.wszystkie_ekrany()


def test_menu_ma_jedenascie_pozycji_w_kolejnosci_spisu():
    assert [p.etykieta for p in nawigacja.MENU] == [
        "Miesiąc",
        "Sprzedaż",
        "Zakupy",
        "Bank",
        "Dokumenty",
        "Podatki",
        "Księga",
        "Ludzie",
        "Majątek",
        "Urząd i sprawy",
        "Firma",
    ]


@pytest.mark.parametrize("klucz", sorted(e.klucz for e in ekrany_gui.EKRANY))
def test_tor_ekranu_zgadza_sie_z_zakladka(klucz):
    zakladka = next(z for p in nawigacja.MENU for z in p.zakladki if z.ekran == klucz)
    assert nawigacja.tor_ekranu(klucz) == zakladka.tor
    assert zakladka.tor in {
        nawigacja.TOR_OBA,
        nawigacja.TOR_KPIR,
        nawigacja.TOR_KSIEGI_HANDLOWE,
        nawigacja.TOR_JDG,
        nawigacja.TOR_SPOLKA_CYWILNA,
    }


def test_tor_nieznanego_ekranu_to_blad():
    with pytest.raises(KeyError):
        nawigacja.tor_ekranu("nie_ma_takiego")


# --- widoczność według formy --------------------------------------------------


@pytest.mark.parametrize("forma", ["jdg", "sp_cywilna", "sp_zoo"])
def test_widoczne_pokazuje_ekrany_wlasciwe_dla_formy(trzy_formy, conn, forma):
    widoczne = nawigacja.widoczne(trzy_formy[forma], conn, okres=OKRES)
    etykiety = _etykiety(widoczne)
    ekrany = {z.ekran for p in widoczne for z in p.zakladki}
    assert ("Rozliczenie roczne" in etykiety) == (forma == "jdg")
    assert ("Wspólnicy spółki cywilnej" in etykiety) == (forma == "sp_cywilna")
    assert ("Podatek CIT" in etykiety) == (forma == "sp_zoo")
    assert ("Dziennik" in etykiety) == (forma == "sp_zoo")
    assert ("KPiR" in etykiety) == (forma in ("jdg", "sp_cywilna"))
    assert ("Podatki lokalne" in etykiety) == (forma in ("jdg", "sp_cywilna"))
    assert ("VAT i JPK" in etykiety) is True
    assert ekrany == {e.klucz for e in ekrany_gui.EKRANY if nawigacja.dostepny(nawigacja.tor_ekranu(e.klucz), trzy_formy[forma])}


def test_zakladka_z_bledem_warunku_zostaje_w_menu(trzy_formy, conn, monkeypatch):
    def rzuca(cfg, conn_, okres):
        raise NieprawidloweDaneError("warunek nie policzony")

    probna = (
        nawigacja.PozycjaMenu(
            "probna",
            "Próbna",
            (
                nawigacja.Zakladka("pulpit", "Pulpit", "pulpit", warunek="rzuca"),
                nawigacja.Zakladka("historia", "Historia", "historia"),
            ),
        ),
    )
    monkeypatch.setattr(nawigacja, "MENU", probna)
    monkeypatch.setitem(nawigacja.WARUNKI, "rzuca", rzuca)
    widoczne = nawigacja.widoczne(trzy_formy["jdg"], conn, okres=OKRES)
    assert _etykiety(widoczne) == {"Pulpit", "Historia"}


def test_warunek_falszywy_chowa_zakladke_i_pusta_pozycje(trzy_formy, conn, monkeypatch):
    probna = (
        nawigacja.PozycjaMenu(
            "ukryta",
            "Ukryta",
            (nawigacja.Zakladka("pulpit", "Pulpit", "pulpit", warunek="nie"),),
        ),
        nawigacja.PozycjaMenu("pulpit", "Pulpit", (nawigacja.Zakladka("pulpit", "Pulpit", "pulpit"),)),
    )
    monkeypatch.setattr(nawigacja, "MENU", probna)
    monkeypatch.setitem(nawigacja.WARUNKI, "nie", lambda cfg, conn_, okres: False)
    widoczne = nawigacja.widoczne(trzy_formy["jdg"], conn, okres=OKRES)
    assert [p.klucz for p in widoczne] == ["pulpit"]


# --- cele Skrzynki -------------------------------------------------------------


def _etykiety_celow_z_uslug() -> set[str]:
    """Literalne etykiety `cel_nawigacji="…"` z usług, które je wpisują (Problem i pozycje Skrzynki)."""
    wynik: set[str] = set()
    for nazwa in ("uslugi/rozliczenie.py", "uslugi/skrzynka.py"):
        tresc = (SRC / nazwa).read_text(encoding="utf-8")
        wynik |= set(re.findall(r'cel_nawigacji\s*=\s*"([^"]+)"', tresc))
    return wynik


def test_etykiety_celow_z_uslug_sa_znane_tabeli():
    znane = set(nawigacja.CELE) | set(nawigacja.CELE_KSIEGI_HANDLOWE) | set(nawigacja.CELE_SPOLKA_CYWILNA)
    brak = sorted(_etykiety_celow_z_uslug() - znane)
    assert not brak, f"etykiety celów spoza tabeli nawigacji: {brak}"


@pytest.mark.parametrize("forma", ["jdg", "sp_cywilna", "sp_zoo"])
def test_cel_zwraca_zakladke_widoczna_dla_formy_albo_none(trzy_formy, conn, forma):
    cfg = trzy_formy[forma]
    for etykieta in sorted(_etykiety_celow_z_uslug()):
        cel = nawigacja.cel(cfg, conn, etykieta, okres=OKRES)
        ekran = nawigacja.ekran_celu(cfg, etykieta)
        if ekran is None:
            assert cel is None, etykieta
            continue
        if cel is None:
            # Ekran celu istnieje w tabeli, ale tor tej formy go nie pokazuje.
            assert not nawigacja.dostepny(nawigacja.tor_ekranu(ekran), cfg), etykieta
            continue
        assert cel.zakladka == ekran
        assert cel.okres == OKRES


def test_cel_rozliczenie_roczne_jest_tylko_dla_jdg(trzy_formy, conn):
    assert nawigacja.cel(trzy_formy["jdg"], conn, "Rozliczenie roczne") == nawigacja.Cel(
        pozycja="podatki", zakladka="rozliczenie_roczne", okres=None, encja_id=None
    )
    assert nawigacja.cel(trzy_formy["sp_zoo"], conn, "Rozliczenie roczne") is None
    assert nawigacja.cel(trzy_formy["sp_cywilna"], conn, "Rozliczenie roczne") is None


def test_cel_podatki_i_deklaracje_prowadzi_inaczej_dla_ksiag_handlowych(trzy_formy, conn):
    assert nawigacja.cel(trzy_formy["jdg"], conn, "Podatki i deklaracje").zakladka == "podatki"
    assert nawigacja.cel(trzy_formy["sp_zoo"], conn, "Podatki i deklaracje").zakladka == "vat_jpk"
    assert nawigacja.cel(trzy_formy["sp_cywilna"], conn, "Podatki i deklaracje").zakladka == "vat_jpk"


def test_cel_ksiegi_prowadzi_do_ksiegi_podmiotu(trzy_formy, conn):
    """Odsyłacz „Księgi” z miesiąca wskazuje księgę, którą podmiot prowadzi:
    KPiR dla KPiR, obroty i salda dla ksiąg handlowych."""
    assert nawigacja.cel(trzy_formy["jdg"], conn, "Księgi").zakladka == "ksiega"
    assert nawigacja.cel(trzy_formy["sp_cywilna"], conn, "Księgi").zakladka == "ksiega"
    assert nawigacja.cel(trzy_formy["sp_zoo"], conn, "Księgi").zakladka == "ksiegi_obroty_salda"


def test_cel_przenosi_okres_i_encje(trzy_formy, conn):
    cel = nawigacja.cel(trzy_formy["sp_zoo"], conn, "Dziennik", okres="2026-03", encja_id=7)
    assert cel == nawigacja.Cel(pozycja="ksiega", zakladka="ksiegi_dziennik", okres="2026-03", encja_id=7)


def test_cel_nieznanej_etykiety_to_none(trzy_formy, conn):
    assert nawigacja.cel(trzy_formy["jdg"], conn, "Nie ma takiego celu") is None


# --- adapter i kodek -----------------------------------------------------------


def test_pobierz_menu_czyta_to_samo_co_tabela(trzy_formy, conn):
    from eliczydlo.klienci import polecenia, zdalne

    cfg = trzy_formy["sp_cywilna"]
    kontekst = kontekst_testowy(reason="menu", nip=NIP_TESTOWY_CYWILNA)
    assert polecenia.pobierz_menu(cfg, conn, OKRES, kontekst=kontekst) == nawigacja.widoczne(cfg, conn, okres=OKRES)
    assert "pobierz_menu" in zdalne.ODCZYTY_LOKALNE


def test_menu_przechodzi_przez_kodek_zdalny_bez_zmiany(trzy_formy, conn):
    from eliczydlo.klienci import zdalne_kodek

    menu = nawigacja.widoczne(trzy_formy["jdg"], conn, okres=OKRES)
    wiadomosc = zdalne_kodek.do_json(zdalne_kodek.zakoduj(menu))
    assert zdalne_kodek.odkoduj(zdalne_kodek.z_json(wiadomosc)) == menu


def test_usunieta_zakladka_wychodzi_w_zbiorze_ekranow(monkeypatch):
    """Ekran z tabeli, którego zakładki brakuje w menu, wypada ze zbioru `wszystkie_ekrany()`."""
    bez_zamkniec = tuple(
        nawigacja.PozycjaMenu(
            p.klucz,
            p.etykieta,
            tuple(z for z in p.zakladki if z.ekran != "zamkniecia"),
            p.warunek,
        )
        for p in nawigacja.MENU
    )
    monkeypatch.setattr(nawigacja, "MENU", bez_zamkniec)
    assert {e.klucz for e in ekrany_gui.EKRANY} - nawigacja.wszystkie_ekrany() == {"zamkniecia"}
