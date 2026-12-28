""" i rejestr ekranów: tabela `web/ekrany_gui.py` zgadza się z oknem,
rejestr znajduje moduły `web/trasy/<klucz>.py`, menu ukrywa pozycje
drugiego toru księgowego, a etap zamknięty ma komplet odpowiedników.

Zgodność tabeli z oknem czyta `gui/okno_glowne.py` i `gui/screens/` jako
TEKST (AST, bez importu Qt) — test działa też w venv bez PySide6.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest
from fastapi import APIRouter

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config as core_config
from eliczydlo.uslugi import inicjacja
from eliczydlo.web import ekrany, ekrany_gui, trasy
from tests.conftest import (
    DATA_ROZPOCZECIA_TESTOWA,
    NIP_TESTOWY,
    NIP_TESTOWY_SPOLKA,
    kontekst_testowy,
    uzupelnij_braki_konfiguracji,
)
from tests.test_architektura import PACKAGE_ROOT, _parsuj
import sqlite3
from eliczydlo.uslugi import nawigacja

GUI = PACKAGE_ROOT / "gui"
EKRANY_PLIKI = {
    p.stem for p in (GUI / "screens").glob("*.py") if p.stem not in {"__init__", "niegotowy"}
}
# Druga oś nawigacji: pole `formy=` pozycji (JDG i spółka cywilna) mapuje na tor strony.


# --- tabela -------------------------------------------------------------


def test_tabela_obejmuje_wszystkie_pliki_ekranow_okna():
    klucze = [e.klucz for e in ekrany_gui.EKRANY]
    assert len(klucze) == len(set(klucze))
    assert set(klucze) == EKRANY_PLIKI
    assert len(klucze) == len(EKRANY_PLIKI)


def test_tabela_elementow_wskazuje_istniejace_pliki_i_unikalne_klucze():
    klucze = [e.klucz for e in ekrany_gui.ELEMENTY]
    assert len(klucze) == len(set(klucze))
    assert not set(klucze) & {e.klucz for e in ekrany_gui.EKRANY}
    for element in ekrany_gui.ELEMENTY:
        assert (PACKAGE_ROOT / element.plik).is_file(), element
        assert element.etap in ekrany_gui.ETAPY
    pliki_dialogow = {p.stem for p in GUI.glob("dialogi*.py")}
    assert pliki_dialogow == {e.klucz for e in ekrany_gui.ELEMENTY if e.rodzaj == "dialogi"}
    assert (GUI / "kreator_faktury.py").is_file()


def test_etapy_tabeli_sa_znane():
    assert {e.etap for e in ekrany_gui.EKRANY} <= set(ekrany_gui.ETAPY)
    assert ekrany_gui.ETAPY_ZAMKNIETE <= set(ekrany_gui.ETAPY)
    assert set(ekrany_gui.TYLKO_CLI) <= {e.klucz for e in ekrany_gui.EKRANY} | ekrany_gui.klucze_elementow()


# --- rejestr -----------------------------------------------------------------


def test_rejestr_laduje_moduly_ekranow_zgodnie_z_kontraktem():
    rejestr = ekrany.zaladuj()
    klucze = [w.ekran.klucz for w in rejestr]
    assert len(klucze) == len(set(klucze))
    assert "pulpit" in klucze
    assert all(isinstance(w.router, APIRouter) for w in rejestr)
    assert not {w.modul for w in rejestr} & ekrany.MODULY_INFRASTRUKTURY


def test_etapy_zamkniete_maja_ekrany_i_elementy():
    zarejestrowane = {w.ekran.klucz for w in ekrany.zaladuj()}
    pokryte = {k for w in ekrany.zaladuj() for k in w.ekran.pokrywa}
    for etap in sorted(ekrany_gui.ETAPY_ZAMKNIETE):
        brak_ekranow = [
            e.klucz for e in ekrany_gui.EKRANY if e.etap == etap and e.klucz not in zarejestrowane and e.klucz not in ekrany_gui.TYLKO_CLI
        ]
        assert not brak_ekranow, f"etap {etap} zamknięty, ale brak ekranów na stronie: {brak_ekranow}"
        brak_elementow = [
            e.klucz for e in ekrany_gui.ELEMENTY if e.etap == etap and e.klucz not in pokryte and e.klucz not in ekrany_gui.TYLKO_CLI
        ]
        assert not brak_elementow, f"etap {etap} zamknięty, ale nikt nie `pokrywa`: {brak_elementow}"


def _modul_probny(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nazwa: str, tresc: str) -> None:
    (tmp_path / f"{nazwa}.py").write_text(tresc, encoding="utf-8", newline="\n")
    monkeypatch.setattr(trasy, "__path__", [str(tmp_path), *trasy.__path__])
    monkeypatch.delitem(sys.modules, f"{trasy.__name__}.{nazwa}", raising=False)


@pytest.mark.parametrize(
    ("nazwa", "tresc", "komunikat"),
    [
        ("bez_deklaracji", "from fastapi import APIRouter\nrouter = APIRouter()\n", "nie deklaruje"),
        (
            "historia",
            "from fastapi import APIRouter\nfrom eliczydlo.web.ekrany import Ekran\n"
            'router = APIRouter()\nEKRAN = Ekran(klucz="skrzynka", sciezka="/x")\n',
            "oczekiwano 'historia'",
        ),
        (
            "nieznany_ekran",
            "from fastapi import APIRouter\nfrom eliczydlo.web.ekrany import Ekran\n"
            'router = APIRouter()\nEKRAN = Ekran(klucz="nieznany_ekran", sciezka="/x")\n',
            "nie ma w tabeli",
        ),
        (
            "ksiega",
            "from fastapi import APIRouter\nfrom eliczydlo.web.ekrany import Ekran\n"
            'router = APIRouter()\nEKRAN = Ekran(klucz="ksiega", sciezka="/ksiega", pokrywa=("nie_ma",))\n',
            "nieznane elementy",
        ),
    ],
)
def test_rejestr_odmawia_modulu_lamiacego_kontrakt(tmp_path, monkeypatch, nazwa, tresc, komunikat):
    _modul_probny(tmp_path, monkeypatch, nazwa, tresc)
    try:
        with pytest.raises(KonfiguracjaError, match=komunikat):
            ekrany.zaladuj()
    finally:
        sys.modules.pop(f"{trasy.__name__}.{nazwa}", None)


def test_rejestr_odmawia_dwoch_limitow_dla_tej_samej_trasy():
    a = ekrany.Zarejestrowany(ekrany.Ekran("bank", "/bank", limity_wgrywania={"/x": 1}), APIRouter(), "bank")
    b = ekrany.Zarejestrowany(ekrany.Ekran("podatki", "/podatki", limity_wgrywania={"/x": 2}), APIRouter(), "podatki")
    with pytest.raises(KonfiguracjaError):
        ekrany.limity_wgrywania((a, b))


# --- menu i tor księgowy -----------------------------------------------------


def _rejestr_wszystkich() -> tuple[ekrany.Zarejestrowany, ...]:
    return tuple(
        ekrany.Zarejestrowany(ekrany.Ekran(e.klucz, "/" if e.klucz == "pulpit" else f"/{e.klucz}"), APIRouter(), e.klucz)
        for e in ekrany_gui.EKRANY
    )


NIP_TESTOWY_CYWILNA = "6312000059"


@pytest.fixture
def trzy_formy(tmp_path, _rejestr_podmiotow_pod_tmp) -> dict[str, core_config.Konfiguracja]:
    """JDG, spółka z o.o. (`sp_zoo`) i spółka cywilna, każda założona procedurą `zaloz_podmiot`
    w osobnym katalogu, z jednym rejestrem i jednym katalogiem sekretów."""
    sekrety = tmp_path / "sekrety-trzy-formy"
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


OKRES = "2026-11"


def _etykiety_menu(menu) -> set[str]:
    return {z.etykieta for p in menu for z in p.zakladki}


def _widoczny_w_formie(tor: str, forma: str) -> bool:
    """Oczekiwany predykat toru zakładki dla formy prawnej (lustro `uslugi.nawigacja.dostepny`)."""
    return {
        nawigacja.TOR_OBA: True,
        nawigacja.TOR_JDG: forma == "jdg",
        nawigacja.TOR_SPOLKA_CYWILNA: forma == "sp_cywilna",
        nawigacja.TOR_KPIR: forma in ("jdg", "sp_cywilna"),
        nawigacja.TOR_KSIEGI_HANDLOWE: forma == "sp_zoo",
    }[tor]


@pytest.mark.parametrize("forma", ["jdg", "sp_cywilna", "sp_zoo"])
def test_menu_pokazuje_dokladnie_ekrany_toru_formy(trzy_formy, forma):
    cfg = trzy_formy[forma]
    menu = ekrany.menu_dla(cfg, sqlite3.connect(":memory:"), "/ksiegi_dziennik", _rejestr_wszystkich(), okres=OKRES)
    oczekiwane = {z.etykieta for p in nawigacja.MENU for z in p.zakladki if _widoczny_w_formie(z.tor, forma)}
    assert _etykiety_menu(menu) == oczekiwane
    aktywne = [z.etykieta for p in menu for z in p.zakladki if z.aktywna]
    assert aktywne == (["Dziennik"] if forma == "sp_zoo" else [])


def test_menu_rozdziela_pit_jdg_od_wspolnikow_spolki_cywilnej(trzy_formy):
    """PIT osoby fizycznej jest tylko w menu JDG, a wspólnicy tylko w menu spółki cywilnej.
    Spółka cywilna prowadzi KPiR jak JDG, więc `KPiR` i `Remanenty` zostają jej obu."""
    menu = {
        forma: _etykiety_menu(ekrany.menu_dla(trzy_formy[forma], sqlite3.connect(":memory:"), "/", _rejestr_wszystkich(), okres=OKRES))
        for forma in ("jdg", "sp_cywilna", "sp_zoo")
    }
    for etykieta in ("Podatki", "Ryczałt", "Podsumowanie", "Rozliczenie roczne", "PIT-11 i danina"):
        assert etykieta in menu["jdg"], etykieta
        assert etykieta not in menu["sp_cywilna"], etykieta
        assert etykieta not in menu["sp_zoo"], etykieta
    # Podatki lokalne i PCC płaci spółka cywilna jak JDG (podatnik bez osobowości prawnej), więc są w obu menu.
    for etykieta in ("Podatki lokalne", "Czynności cywilnoprawne (PCC)"):
        assert etykieta in menu["jdg"], etykieta
        assert etykieta in menu["sp_cywilna"], etykieta
        assert etykieta not in menu["sp_zoo"], etykieta
    assert "Wspólnicy spółki cywilnej" in menu["sp_cywilna"]
    assert "Wspólnicy spółki cywilnej" not in menu["jdg"]
    assert "Wspólnicy spółki cywilnej" not in menu["sp_zoo"]
    assert {"KPiR", "Remanenty"} <= menu["jdg"] & menu["sp_cywilna"]
    assert {"KPiR", "Remanenty"}.isdisjoint(menu["sp_zoo"])
    assert {"Dziennik", "Plan kont"} <= menu["sp_zoo"]
    assert {"Dziennik", "Plan kont"}.isdisjoint(menu["sp_cywilna"])


def test_menu_pokazuje_tylko_zarejestrowane_ekrany_w_kolejnosci_menu(dwa_podmioty_jdg_i_spolka):
    cfg = core_config.wczytaj(sciezka_config=dwa_podmioty_jdg_i_spolka.jdg.plik_config)
    rejestr = tuple(w for w in _rejestr_wszystkich() if w.ekran.klucz in {"historia", "pulpit", "faktury_zakup"})
    menu = ekrany.menu_dla(cfg, sqlite3.connect(":memory:"), "/", rejestr, okres=OKRES)
    assert [(p.etykieta, [z.etykieta for z in p.zakladki]) for p in menu] == [
        ("Miesiąc", ["Pulpit"]),
        ("Zakupy", ["Faktury zakupu"]),
        ("Firma", ["Historia"]),
    ]
    assert [p.aktywna for p in menu] == [True, False, False]


def test_sprawdz_tor_daje_404_dla_ekranu_drugiego_toru(dwa_podmioty_jdg_i_spolka):
    spolka = core_config.wczytaj(sciezka_config=dwa_podmioty_jdg_i_spolka.spolka.plik_config)
    jdg = core_config.wczytaj(sciezka_config=dwa_podmioty_jdg_i_spolka.jdg.plik_config)
    kpir = ekrany.Ekran("ksiega", "/ksiega")
    handlowy = ekrany.Ekran("ksiegi_dziennik", "/ksiegi_dziennik")
    ekrany.sprawdz_tor(kpir, jdg)
    ekrany.sprawdz_tor(handlowy, spolka)
    for ekran, cfg in ((kpir, spolka), (handlowy, jdg)):
        with pytest.raises(Exception) as blad:
            ekrany.sprawdz_tor(ekran, cfg)
        assert getattr(blad.value, "status_code", None) == 404


def test_rok_z_napisu():
    assert ekrany.rok_z_napisu(None, 2026) == 2026
    assert ekrany.rok_z_napisu(" ", 2026) == 2026
    assert ekrany.rok_z_napisu("2025", 2026) == 2025
    for zly in ("25", "20x5", "1999", "2101", "2025-01"):
        with pytest.raises(Exception) as blad:
            ekrany.rok_z_napisu(zly, 2026)
        assert getattr(blad.value, "status_code", None) == 400
