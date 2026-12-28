"""JPK_PKPiR wygenerowany z okna zostawia ślad w dzienniku zdarzeń.

Do tego testu `gui.polecenia.generuj_jpk_pkpir` wołało `jpk.pkpir.generuj`
WPROST, z pominięciem `uslugi/`, i ignorowało przyjmowaną kopertę
kontekstu. Skutkiem był plik XML na dysku — ten sam, który idzie na
żądanie do urzędu skarbowego — bez ani jednego wiersza w bazie mówiącego,
że powstał. Reguła 1 testu architektury tego nie łapała, bo rozpoznaje
mutację po bloku `core.transakcja.transakcja`, a `jpk.pkpir.generuj`
niczego do bazy nie zapisuje: pisze wyłącznie plik.

Testy niżej sprawdzają SKUTEK, nie wywołanie. Nie „czy zawołano funkcję
z kontekstem", tylko: czy po generacji w `dziennik_zdarzen` jest wiersz,
czy niesie `command_id`/`source`/`reason` z koperty i czy wskazuje plik,
który naprawdę leży na dysku. Drugi test pilnuje strony odmownej —
koperta obcego podmiotu ma zatrzymać operację, zanim powstanie
jakikolwiek plik."""

from __future__ import annotations

import ast
import json
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError
from eliczydlo.core import db, dziennik
from eliczydlo.core import podmiot as core_podmiot
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.gui import polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.uslugi import jpk as uslugi_jpk
from tests.conftest import NIP_TESTOWY, REPO_ROOT, oznacz_podmiot
from tests.test_jpk_pkpir import _zapisz_config_pkpir

_ROK = 2026
_NIP_OBCY = "1234567890"


@pytest.fixture
def cfg(tmp_path):
    from eliczydlo.core import config as core_config

    return core_config.wczytaj(sciezka_config=_zapisz_config_pkpir(tmp_path))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _rok_z_samym_remanentem(conn: sqlite3.Connection) -> None:
    """Najmniejszy rok, dla którego JPK_PKPiR w ogóle się generuje i
    przechodzi walidację XSD: jeden wiersz remanentu początkowego (bez
    kontrahenta, więc K_5B bierze adres własnej firmy z configu — nie
    trzeba zasilać cache kontrahentów), domknięte miesiące i remanent
    końcowy. Ten sam scenariusz co
    `test_jpk_pkpir.py::test_generuj_remanent_poczatkowy_...`."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=_ROK, data_spisu=date(2026, 7, 14), wartosc=Decimal("1000.00")
    )
    for miesiac_nr in range(7, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{miesiac_nr:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=_ROK, data_spisu=date(2026, 12, 31), wartosc=Decimal("200.00")
    )


def test_generacja_pkpir_z_okna_zostawia_wpis_w_dzienniku(conn, cfg):
    _rok_z_samym_remanentem(conn)
    kontekst = Kontekst.nowy(
        entity_id=NIP_TESTOWY,
        source="gui",
        reason="Ekran „VAT i JPK”: generuj JPK_PKPiR za 2026",
    )

    wynik = polecenia.generuj_jpk_pkpir(cfg, conn, _ROK, kontekst=kontekst)

    assert wynik.sciezka_xml.is_file()

    wpisy = dziennik.wpisy(conn, encja="jpk_pkpir")
    assert len(wpisy) == 1, (
        "Plik JPK_PKPiR powstał, a dziennik zdarzeń o nim nie wie — po latach "
        "nie da się odtworzyć, co poszło do urzędu."
    )
    wpis = wpisy[0]
    assert wpis["operacja"] == "generacja_jpk_pkpir"

    # Właściwy podmiot: baza należy do tego, w czyim imieniu działamy —
    # `uslugi.wejscie.operacja` porównuje jedno z drugim i bez zgodności
    # nie dopuściłaby do zapisu (drugi test niżej).
    wlasciciel = core_podmiot.wczytaj(conn)
    assert wlasciciel is not None and wlasciciel.entity_id == kontekst.entity_id

    # Koperta faktycznie ostemplowała wpis — te trzy pola to całe
    # „kto i po co" w dzienniku.
    assert wpis["command_id"] == kontekst.command_id
    assert wpis["source"] == "gui"
    assert wpis["reason"] == kontekst.reason

    dane_po = json.loads(wpis["dane_po"])
    assert dane_po["rok"] == _ROK
    assert Path(dane_po["plik_wynikowy"]["sciezka"]) == wynik.sciezka_xml
    assert dane_po["liczba_wierszy"] == len(wynik.dane.wiersze)


def test_generacja_pkpir_w_cudzej_bazie_odmowiona_bez_pliku_i_bez_wpisu(conn, cfg):
    _rok_z_samym_remanentem(conn)
    obca_koperta = Kontekst.nowy(
        entity_id=_NIP_OBCY, source="gui", reason="pomyłkowo wskazany plik bazy"
    )

    with pytest.raises(BazaError):
        polecenia.generuj_jpk_pkpir(cfg, conn, _ROK, kontekst=obca_koperta)

    assert dziennik.wpisy(conn, encja="jpk_pkpir") == []
    assert not (cfg.sciezka("biezace") / str(_ROK) / "jpk").exists(), (
        "Odmowa zadziałała za późno — plik dla urzędu zdążył powstać w bazie "
        "innego podmiotu."
    )


def test_ponowna_generacja_pkpir_zachowuje_poprzedni_plik(conn, cfg):
    """Druga generacja za ten sam rok nadpisuje JPK_PKPiR_2026.xml nową treścią, a bajty
    pierwszej zostają w `JPK_PKPiR_2026-poprzedni-1.xml`. Treść się różni przez
    `data_wytworzenia`, która trafia do nagłówka XML. Trzecia generacja z tą samą treścią
    nie tworzy kolejnej kopii."""
    _rok_z_samym_remanentem(conn)
    pierwsza = uslugi_jpk.generuj_pkpir(
        cfg,
        conn,
        _ROK,
        kontekst=Kontekst.nowy(entity_id=NIP_TESTOWY, source="gui", reason="pierwsza generacja"),
        data_wytworzenia=datetime(2027, 1, 10, 9, 0, 0),
    )
    bajty_pierwszej = pierwsza.sciezka_xml.read_bytes()
    katalog = pierwsza.sciezka_xml.parent

    druga = uslugi_jpk.generuj_pkpir(
        cfg,
        conn,
        _ROK,
        kontekst=Kontekst.nowy(entity_id=NIP_TESTOWY, source="gui", reason="druga generacja"),
        data_wytworzenia=datetime(2027, 1, 11, 9, 0, 0),
    )

    assert druga.sciezka_xml == pierwsza.sciezka_xml
    assert druga.sciezka_xml.read_bytes() != bajty_pierwszej
    assert (katalog / "JPK_PKPiR_2026-poprzedni-1.xml").read_bytes() == bajty_pierwszej

    uslugi_jpk.generuj_pkpir(
        cfg,
        conn,
        _ROK,
        kontekst=Kontekst.nowy(entity_id=NIP_TESTOWY, source="gui", reason="trzecia generacja"),
        data_wytworzenia=datetime(2027, 1, 11, 9, 0, 0),
    )
    assert not (katalog / "JPK_PKPiR_2026-poprzedni-2.xml").exists()


def _wejscia_do_generatora_pkpir(zrodlo: str) -> list[str]:
    """Importy, przez które kod dostaje `jpk.pkpir.generuj` z pominięciem `uslugi/`.

    Zakazany jest import `generuj` z pakietu pkpir (także `*` i względny) oraz każdy import
    samego modułu pkpir, bo przez moduł widać każdą jego nazwę, także `generuj`. Import typu
    wyniku (`WynikGeneracjiPKPIR`) przechodzi. Import dynamiczny (`importlib`) nie jest tu objęty."""
    trafienia: list[str] = []
    for wezel in ast.walk(ast.parse(zrodlo)):
        if isinstance(wezel, ast.ImportFrom):
            ostatni = (wezel.module or "").split(".")[-1]
            for alias in wezel.names:
                if ostatni == "pkpir" and alias.name in ("generuj", "*"):
                    trafienia.append(f"linia {wezel.lineno}: import {alias.name} z pkpir")
                elif ostatni in ("jpk", "") and alias.name == "pkpir":
                    trafienia.append(f"linia {wezel.lineno}: import modułu pkpir")
        elif isinstance(wezel, ast.Import):
            for alias in wezel.names:
                if alias.name.split(".")[-1] == "pkpir":
                    trafienia.append(f"linia {wezel.lineno}: import modułu {alias.name}")
    return trafienia


def test_polecenia_nie_wolaja_generatora_pkpir_wprost():
    """Zapadka statyczna na powrót starej drogi.

    Same testy skutku nie wystarczą: adapter mógłby wołać `jpk.pkpir.generuj` obok warstwy
    usług i nikt by tego nie zauważył, bo generacja plik i tak by zwróciła. Adaptery żyją w
    `klienci/polecenia.py`, a `gui/polecenia.py` jest jego aliasem; sprawdzam oba pliki, żeby
    kod wrócił do `gui/` także wtedy, gdy alias zniknie."""
    pliki = (
        REPO_ROOT / "src" / "eliczydlo" / "gui" / "polecenia.py",
        REPO_ROOT / "src" / "eliczydlo" / "klienci" / "polecenia.py",
    )
    for sciezka in pliki:
        trafienia = _wejscia_do_generatora_pkpir(sciezka.read_text(encoding="utf-8"))
        assert trafienia == [], (
            f"{sciezka.relative_to(REPO_ROOT)} ma drogę do `jpk.pkpir.generuj` z pominięciem `uslugi/`: "
            f"{trafienia}. Generacja pliku dla urzędu ma iść przez `uslugi.jpk.generuj_pkpir`, "
            "bo tylko tam powstaje wpis w dzienniku zdarzeń."
        )


@pytest.mark.parametrize(
    "zrodlo",
    [
        "from eliczydlo.jpk.pkpir import generuj\n",
        "from eliczydlo.jpk.pkpir import generuj as g\n",
        "from eliczydlo.jpk.pkpir import *\n",
        "from eliczydlo.jpk import pkpir\n",
        "from eliczydlo.jpk import pkpir as p\n",
        "import eliczydlo.jpk.pkpir as p\n",
        "from ..jpk.pkpir import generuj\n",
    ],
)
def test_zapadka_widzi_kazda_postac_importu_generatora(zrodlo):
    assert _wejscia_do_generatora_pkpir(zrodlo) != []


def test_zapadka_przepuszcza_import_typu_wyniku():
    assert _wejscia_do_generatora_pkpir("from eliczydlo.jpk.pkpir import WynikGeneracjiPKPIR\n") == []
