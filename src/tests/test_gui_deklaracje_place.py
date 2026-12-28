"""Ekran „Płace — PIT-4R i PIT-11" na prawdziwym `WatekBazy`.

Odczyty i zapisy idą przez watek roboczy, więc test łapie zły podpis adaptera.
Dialogi plików i pytań są podstawiane; skutek sprawdzany jest w bazie (rejestr
złożeń) i na dysku (plik PIT-4R w katalogu programu).
"""

from __future__ import annotations

import hashlib
import inspect
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE, Konfiguracja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.gui.screens import deklaracje_place as modul_ekranu
from eliczydlo.gui.screens.deklaracje_place import EkranDeklaracjePlace, _AdresDialog
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import PlikZLaptopa
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import pcc, pit4r, urzedy
from eliczydlo.podatki import pit11 as podatki_pit11
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi.place import WierszPit11, WynikPit11, WynikWystawieniaPit11, ZablokowanaPit11
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.podatki.pcc import KIERUNKI
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.estonski_pomocnicze import ryczalt_z_podzialem_2027, spolka_pozostala_do_2025
from tests.test_place_lista import PESEL_PRACOWNIK, PESEL_ZLECENIUSZ, _lista, _stopa
from tests.test_place_lista import _umowa as _umowa_placowa
from tests.test_place_pit11 import (
    KATALOG_XSD,
    _adres_pracownika,
    _wartosc,
    _wyplata_60000_z_zasilkiem,
    zasiej_osobe_blokowana_ppk,
)
from tests.test_place_pit4r import _pola as _pola_pit4r
from tests.test_place_pit4r import _rok_2026
from tests.test_pit8ar_xml import _pola as _pola_pit8ar


def _cfg(tmp_path, forma_prawna: str) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa sp. z o.o.", "nip": NIP_TESTOWY, "forma_prawna": forma_prawna},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {"kod_urzedu_skarbowego": "1472"},
        },
    )


@pytest.fixture
def forma_prawna() -> str:
    """Ekran płatnika pokazuje kartę wspólnika tylko spółce; testy JDG nadpisują tę wartość."""
    return "sp_zoo"


@pytest.fixture
def watek(qtbot, tmp_path, pomost_zadan, forma_prawna):
    cfg = _cfg(tmp_path, forma_prawna)
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    kolejka = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(kolejka)
    with qtbot.waitSignal(kolejka.gotowy, timeout=5000):
        kolejka.start()
    yield cfg, kolejka, sciezka_bazy
    kolejka.zatrzymaj()
    kolejka.wait()


def _czekaj(qtbot, ekran: EkranDeklaracjePlace) -> None:
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)


def test_okno_bez_roku_nie_wysyla_odczytu(qtbot, watek, monkeypatch):
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)

    assert ekran._zajety is False
    assert ekran._tabela_pit11.rowCount() == 0
    assert ekran._werdykt_roku.text() == modul_ekranu._UWAGA_ROK
    assert ekran._przycisk_zapisz.isEnabled()

    # Pusty i nieliczbowy rok: ani odczyt roku, ani zapis PIT-4R nie idą do kontekstu.
    wyslano: list[dict] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslano.append(k))
    for napis in ("", "   ", "dwa", "2026x"):
        ekran._pole_rok.setText(napis)
        ekran._pokaz_rok()
        ekran._zapisz_pit4r()
        assert ekran._zajety is False
        assert ekran._werdykt_roku.text() == modul_ekranu._UWAGA_ROK
    assert wyslano == []


def test_pokaz_rok_czyta_stan_i_pokazuje_brak_wyplat(qtbot, watek):
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")

    ekran._pokaz_rok()
    _czekaj(qtbot, ekran)

    assert ekran._tabela_pit11.rowCount() == 0
    assert ekran._werdykt_roku.text() == "Brak osób z zatwierdzonymi wypłatami w tym roku."


def test_odnotowanie_bez_daty_zlozenia_to_uzupelnij_bez_wyslania(qtbot, watek, monkeypatch, tmp_path):
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    plik = tmp_path / "PIT-4R_2026.xml"
    plik.write_bytes(b"<x/>")
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(plik), ""))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("   ", True))
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *a, **k: ostrzezenia.append(tekst)
    )

    ekran._odnotuj_pit4r()

    assert ostrzezenia == ["Uzupełnij: kiedy złożono."]
    assert ekran._zajety is False


def test_odnotowanie_zapisuje_wpis_w_rejestrze_zlozen(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    katalog = cfg.sciezka("biezace") / "2026" / "pit4r"
    katalog.mkdir(parents=True, exist_ok=True)
    plik = katalog / "PIT-4R_2026.xml"
    plik.write_bytes(b"<x/>")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(plik), ""))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("2027-01-20 10:15", True))

    ekran._odnotuj_pit4r()
    _czekaj(qtbot, ekran)

    assert "wpis rejestru nr" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wpisy = conn.execute("SELECT rodzaj, okres, zrodlo FROM zlozenie").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wpisy] == [("PIT-4R", "2026", "recznie")]


def test_odnotowanie_pit4r_w_trybie_zdalnym_wysyla_plik_jako_plik_z_laptopa(qtbot, watek, monkeypatch, tmp_path):
    cfg, kolejka, _sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    plik = tmp_path / "PIT-4R_2026.xml"
    plik.write_bytes(b"<x/>")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(plik), ""))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("2027-01-20 10:15", True))
    monkeypatch.setattr(ekran._watek, "tryb_zdalny", True)
    wyslano: list[dict] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslano.append(k))

    ekran._odnotuj_pit4r()

    # Serwer nie widzi ścieżki laptopa: zwykła ścieżka w trybie zdalnym odmawiałaby w wykonawcy.
    assert len(wyslano) == 1
    przeslany = wyslano[0]["plik"]
    assert isinstance(przeslany, PlikZLaptopa) and przeslany.sciezka == plik


def test_adres_pit11_bez_wymaganego_pola_nie_akceptuje(qtbot, monkeypatch):
    dialog = _AdresDialog()
    qtbot.addWidget(dialog)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *a, **k: ostrzezenia.append(tekst)
    )
    dialog._pola["PESEL"].setText("90010100009")
    dialog._pola["kod pocztowy"].setText("00-950")
    dialog._pola["kod urzędu"].setText("0202")

    dialog._zatwierdz()

    assert ostrzezenia == ["Uzupełnij: miejscowość."]
    assert not dialog.result()


def test_adres_pit11_z_pustymi_polami_opcjonalnymi_daje_pusty_tekst(qtbot):
    """Pusty tekst w polu opcjonalnym to jawne wyczyszczenie: usługa dostaje "", a nie None (None znaczy „zostaw”)."""
    dialog = _AdresDialog()
    qtbot.addWidget(dialog)
    dialog._pola["PESEL"].setText(" 90010100009 ")
    dialog._pola["miejscowość"].setText("Warszawa")
    dialog._pola["kod pocztowy"].setText("00-950")
    dialog._pola["kod urzędu"].setText("0202")

    dane = dialog.dane()

    assert dane["pesel"] == "90010100009"
    assert dane["kod_urzedu"] == "0202"
    assert dane["wojewodztwo"] == ""
    assert dane["nr_lokalu"] == ""


def _stan_adresu(**zmiany) -> dict[str, str]:
    stan = {
        "miejscowosc": "Warszawa",
        "kod_pocztowy": "00-950",
        "kod_urzedu": "0202",
        "wojewodztwo": "",
        "powiat": "",
        "gmina": "",
        "ulica": "Testowa",
        "nr_domu": "1",
        "nr_lokalu": "",
    }
    stan.update(zmiany)
    return stan


def test_adres_pit11_okno_wczytuje_zapisany_adres_i_blokuje_pesel(qtbot):
    dialog = _AdresDialog(pesel=PESEL_PRACOWNIK, stan=_stan_adresu())
    qtbot.addWidget(dialog)

    assert dialog._pola["PESEL"].text() == PESEL_PRACOWNIK
    assert dialog._pola["PESEL"].isReadOnly()
    assert dialog._pola["ulica"].text() == "Testowa"
    assert dialog._pola["kod urzędu"].text() == "0202"


def test_adres_pit11_wyczyszczone_pole_idzie_jako_pusty_tekst_a_zostawione_jako_zapisane(qtbot):
    dialog = _AdresDialog(pesel=PESEL_PRACOWNIK, stan=_stan_adresu())
    qtbot.addWidget(dialog)
    dialog._pola["ulica"].setText("")

    dane = dialog.dane()

    assert dane["ulica"] == ""
    assert dane["nr_domu"] == "1"


def test_adres_pit11_pusty_pesel_nie_otwiera_okna_ani_odczytu(qtbot, watek, monkeypatch):
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    wyslane: list[object] = []
    monkeypatch.setattr(ekran, "_rok_albo_komunikat", lambda: 2026)
    monkeypatch.setattr(modul_ekranu.QInputDialog, "getText", lambda *a, **k: ("   ", True))
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda _watek, _pol, polecenie, opis="", **kw: wyslane.append(polecenie))
    monkeypatch.setattr(_AdresDialog, "exec", lambda self: pytest.fail("okno bez PESEL-u nie powinno się otwierać"))

    ekran._ustaw_adres()

    assert wyslane == []


def test_adres_pit11_odmowa_odczytu_odblokowuje_przyciski(qtbot, watek, monkeypatch):
    """Odczyt adresu osoby spoza kartoteki wraca odmową z komunikatem i zwalnia przyciski, bez zostawiania zajętości."""
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    blady: list[str] = []
    monkeypatch.setattr(ekran, "_rok_albo_komunikat", lambda: 2026)
    monkeypatch.setattr(modul_ekranu.QInputDialog, "getText", lambda *a, **k: ("90010100009", True))
    monkeypatch.setattr(modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, blad: blady.append(str(blad)))

    ekran._ustaw_adres()
    _czekaj(qtbot, ekran)

    assert blady == ["Nie ma takiej osoby w kartotece."]
    assert ekran._przycisk_adres.isEnabled()


def test_pokaz_wystawione_wymienia_pominiete_osoby_z_powodem(qtbot, watek):
    cfg, kolejka, _sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pokaz_wystawione(
        WynikWystawieniaPit11(
            wyniki=(WynikPit11(ubezpieczony_id=1, sciezka=Path("PIT-11.xml"), sha256="abc"),),
            pominiete=(
                WierszPit11(
                    ubezpieczony_id=3,
                    imie="Ola",
                    nazwisko="Próbna",
                    pesel_zamaskowany="900******",
                    adres_wpisany=True,
                    kod_urzedu="1001",
                    wydana=True,
                ),
            ),
            zablokowane=(
                ZablokowanaPit11(
                    ubezpieczony_id=2,
                    imie="Ewa",
                    nazwisko="Testowa",
                    pesel_zamaskowany="850******",
                    powod="PIT-11 za 2026 r. dla tej osoby nie powstaje: dzieło z przeniesieniem praw autorskich",
                ),
            ),
        )
    )
    tekst = ekran._werdykt_wyniku.text()
    assert "Wystawiono PIT-11: 1 plik(ów)." in tekst
    assert "PIT-11.xml, SHA-256 abc" in tekst
    assert "Pominięto Ola Próbna (PESEL 900******): informacja już wydana." in tekst
    assert "Nie wystawiono PIT-11 dla Ewa Testowa (PESEL 850******): PIT-11 za 2026 r. dla tej osoby" in tekst


def test_wystaw_pit11_w_oknie_zapisuje_plik_i_pokazuje_informacje_wydana(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        _wyplata_60000_z_zasilkiem(cfg, conn, kontekst_testowy(), kod="313")
        _adres_pracownika(cfg, conn, kontekst_testowy())
        conn.execute(
            "INSERT INTO wniosek_pit11 (rok, ubezpieczony_id, data_wniosku) SELECT 2026, id, '2026-12-20' FROM ubezpieczony"
        )
        conn.commit()
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    panel: list[list[str]] = []
    monkeypatch.setattr(ekran._panel_pit11, "ustaw_pliki", lambda sciezki: panel.append([str(s) for s in sciezki]))

    ekran._wystaw_pit11()
    _czekaj(qtbot, ekran)

    pliki = list((cfg.sciezka("biezace") / "2026" / "pit11").glob("PIT-11_2026_*.xml"))
    assert len(pliki) == 1
    assert [Path(p).name for p in panel[-1]] == [pliki[0].name]
    assert ekran._tabela_pit11.item(0, 4).text() == "tak"


def test_zaznaczenie_wiersza_pit11_wybiera_osobe_do_zapisu(qtbot, watek, monkeypatch):
    # Przycisk zapisu PIT-11 bierze osobę z zaznaczonego wiersza. Przy NoSelection wiersza nie dało się zaznaczyć,
    # więc przycisk zawsze odmawiał „Zaznacz osobę”.
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        _wyplata_60000_z_zasilkiem(cfg, conn, kontekst_testowy(), kod="313")
        conn.commit()
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    ekran._pokaz_rok()
    _czekaj(qtbot, ekran)
    assert ekran._tabela_pit11.rowCount() == 1

    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *a, **k: ostrzezenia.append(tekst))
    ekran._zapisz_plik_pit11()
    assert ostrzezenia == ["Zaznacz osobę w tabeli PIT-11."]

    ekran._tabela_pit11.selectRow(0)
    assert ekran._tabela_pit11.currentRow() == 0
    wysylki: list[dict] = []
    monkeypatch.setattr(
        ekran._kontekst, "wyslij", lambda _watek, _pol, polecenie, opis="", **kw: wysylki.append({"polecenie": polecenie, **kw})
    )
    ekran._zapisz_plik_pit11()
    assert len(wysylki) == 1
    assert wysylki[0]["ubezpieczony_id"] == ekran._stan[0].ubezpieczony_id


def test_wystaw_pit11_w_oknie_pokazuje_zablokowana_osobe_obok_wystawionej(qtbot, watek, monkeypatch):
    """Okno wypisuje osobę zablokowaną z powodem i PESEL-em zamaskowanym, a pozostała osoba dostaje plik."""
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        zasiej_osobe_blokowana_ppk(cfg, conn, kontekst_testowy())
        conn.execute(
            "INSERT INTO wniosek_pit11 (rok, ubezpieczony_id, data_wniosku) SELECT 2026, id, '2026-12-20' FROM ubezpieczony"
        )
        conn.commit()
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)

    ekran._wystaw_pit11()
    _czekaj(qtbot, ekran)

    werdykt = ekran._werdykt_wyniku.text()
    assert "Wystawiono PIT-11: 1 plik(ów)." in werdykt
    assert (
        "Nie wystawiono PIT-11 dla Jan Drugi (PESEL 850202" + "•" * 5 + "): PIT-11 za 2026 r. dla tej osoby nie powstaje"
        in werdykt
    )


def test_wniosek_pit11_w_oknie_zapisuje_wniosek_i_pokazuje_termin(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        _wyplata_60000_z_zasilkiem(cfg, conn, kontekst_testowy(), kod="313")
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    odpowiedzi = iter([(PESEL_PRACOWNIK, True), ("2026-11-20", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))

    ekran._wniosek_pit11()
    _czekaj(qtbot, ekran)

    assert "Informacja do 04.12.2026" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT rok, data_wniosku FROM wniosek_pit11").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(2026, "2026-11-20")]


def test_dywidenda_w_oknie_zapisuje_wplate_i_pokazuje_pit_i_termin(qtbot, watek, monkeypatch):
    # Uchwała 30.06.2027, wypłata 15.07.2027, 10 000 zł: PIT 1 900 zł, wpłata do 20.08.2027.
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    odpowiedzi = iter(
        [
            ("2026", True),
            ("dywidenda", True),
            ("Wspólnik Pierwszy", True),
            ("2027-06-30", True),
            ("2027-07-01", True),
            ("10000", True),
            ("2027-07-15", True),
            ("", True),
        ]
    )
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))

    ekran._dywidenda()
    _czekaj(qtbot, ekran)

    tekst = ekran._werdykt_wyniku.text()
    assert "podatek 19 % 1900 zł" in tekst
    assert "wpłata do 20.08.2027" in tekst
    assert "wpis nr 1" in tekst
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT pit_grosze FROM dywidenda").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(190000,)]


_ODPOWIEDZI_DYWIDENDY = [
    ("2026", True),
    ("dywidenda", True),
    ("Wspólnik Pierwszy", True),
    ("2027-06-30", True),
    ("2027-07-01", True),
    ("100000", True),
    ("2027-07-15", True),
    ("", True),
]


def test_dywidenda_w_oknie_pyta_o_rok_konca_roku_obrotowego_i_pokazuje_okres(qtbot, watek, monkeypatch):
    """Okres 1.07.2026 do 30.06.2027 wpisany jako 2026 (pierwszy rok spółki). Okno pyta o rok, w którym kończy się
    rok obrotowy, a uchwała 1.07.2027 (dzień po końcu okresu) zapisuje wypłatę i pokazuje, za który okres."""
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst_testowy("okres", nip=NIP_TESTOWY), nazwa="2026/2027",
            data_od=date(2026, 7, 1), data_do=date(2027, 6, 30),
        )
        conn.commit()
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    etykiety: list[str] = []
    odpowiedzi = iter(
        [
            ("2026", True),
            ("dywidenda", True),
            ("Wspólnik Pierwszy", True),
            ("2027-07-01", True),
            ("2027-07-01", True),
            ("10000", True),
            ("2027-07-15", True),
            ("", True),
        ]
    )

    def odpowiedz(*a, **k):
        etykiety.append(a[2])
        return next(odpowiedzi)

    monkeypatch.setattr(QInputDialog, "getText", odpowiedz)

    ekran._dywidenda()
    _czekaj(qtbot, ekran)

    assert etykiety[0] == "Rok, w którym kończy się rok obrotowy (RRRR):"
    tekst = ekran._werdykt_wyniku.text()
    assert "podatek 19 % 1900 zł" in tekst
    assert "Rok obrotowy 2026 to okres od 01.07.2026 do 30.06.2027." in tekst


def test_dywidenda_na_ryczalcie_w_oknie_pyta_o_podzial_i_udzial(qtbot, watek, monkeypatch):
    # Ryczałt 10 000 zł z podziału 100 000 zł: PIT 19 000 zł minus 90 % ryczałtu (9 000 zł) = 10 000 zł.
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        podzial = ryczalt_z_podzialem_2027(conn)
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    odpowiedzi = iter([*_ODPOWIEDZI_DYWIDENDY, ("100", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))
    opisy_wyboru: list[list[str]] = []

    def wybierz_podzial(*a, **k):
        opisy_wyboru.append(a[3])
        return a[3][1], True

    monkeypatch.setattr(QInputDialog, "getItem", wybierz_podzial)

    ekran._dywidenda()
    _czekaj(qtbot, ekran)

    assert f"nr {podzial}, uchwała 2027-06-30" in opisy_wyboru[0][1]
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT pit_grosze, podzial_id, udzial_bps FROM dywidenda").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(1000000, podzial, 10000)]


def test_dywidenda_na_ryczalcie_bez_wyboru_podzialu_odmawia_bez_wiersza(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        ryczalt_z_podzialem_2027(conn)
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    odpowiedzi = iter([*_ODPOWIEDZI_DYWIDENDY, ("", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))
    # Pierwsza pozycja listy to „(bez wyboru)”: zapis bez podziału odmawia usługa.
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: (a[3][0], True))
    bledy: list[str] = []
    monkeypatch.setattr(modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(str(wyjatek)))

    ekran._dywidenda()
    _czekaj(qtbot, ekran)

    assert any("wymaga podziału" in tekst for tekst in bledy), bledy
    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute("SELECT count(*) FROM dywidenda").fetchone()[0]
    finally:
        conn.close()
    assert liczba == 0


def test_dywidenda_poza_ryczaltem_nie_pyta_o_podzial(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        spolka_pozostala_do_2025(conn)
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    odpowiedzi = iter(_ODPOWIEDZI_DYWIDENDY)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))

    def nie_pytaj(*a, **k):
        raise AssertionError("spółka poza ryczałtem nie wybiera podziału")

    monkeypatch.setattr(QInputDialog, "getItem", nie_pytaj)

    ekran._dywidenda()
    _czekaj(qtbot, ekran)

    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT podzial_id, udzial_bps FROM dywidenda").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(None, None)]


def test_dywidenda_bierze_rok_obrotowy_z_pytania_a_nie_z_karty(qtbot, watek, monkeypatch):
    # Karta roku pokazuje 2027 (rok wypłaty), a dywidenda jest za zysk 2026: zapis niesie 2026.
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2027")
    odpowiedzi = iter(
        [
            ("2026", True),
            ("dywidenda", True),
            ("Wspólnik Pierwszy", True),
            ("2027-06-30", True),
            ("2027-07-01", True),
            ("10000", True),
            ("2027-07-15", True),
            ("", True),
        ]
    )
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))
    avisy: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *a, **k: avisy.append(tekst))

    ekran._dywidenda()
    _czekaj(qtbot, ekran)

    assert avisy == []
    assert "za rok obrotowy 2026" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT rok_obrotowy, pit_grosze FROM dywidenda").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(2026, 190000)]


def test_dywidenda_bez_roku_obrotowego_odmawia_przed_zapisem(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    odpowiedzi = iter(
        [
            ("", True),
            ("dywidenda", True),
            ("Wspólnik Pierwszy", True),
            ("2027-06-30", True),
            ("2027-07-01", True),
            ("10000", True),
            ("2027-07-15", True),
            ("", True),
        ]
    )
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))
    avisy: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *a, **k: avisy.append(tekst))

    ekran._dywidenda()

    assert avisy == ["Rok, w którym kończy się rok obrotowy: podaj cztery cyfry, np. 2026. Program nie wybiera roku za ciebie."]
    assert ekran._zajety is False
    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute("SELECT count(*) FROM dywidenda").fetchone()[0]
    finally:
        conn.close()
    assert liczba == 0


def test_ponowny_wpis_pit8ar_bez_zgody_zostawia_stara_kwote(qtbot, watek, monkeypatch):
    # Pierwszy wpis 100 000 zł, drugi za ten sam wiersz i miesiąc: 50 000 zł. Okno pyta o zgodę ze starą
    # i nową kwotą; odpowiedź „nie” zostawia 100 000 zł, bo ponowny wpis zastępuje kwotę po cichu.
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2025")
    wpisy = iter([("17", True), ("3", True), ("100000", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(wpisy))
    ekran._wpisz_pit8ar()
    _czekaj(qtbot, ekran)

    wpisy = iter([("17", True), ("3", True), ("50000", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(wpisy))
    pytania: list[str] = []

    def nie(_rodzic, _tytul, tekst, *a, **k):
        pytania.append(tekst)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", nie)
    ekran._wpisz_pit8ar()
    _czekaj(qtbot, ekran)

    assert len(pytania) == 1
    assert "100000,00" in pytania[0]
    assert "50000,00" in pytania[0]
    assert "zostaje 100000,00 zł" in ekran._werdykt_pit8ar.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wpisy_bazy = conn.execute("SELECT wiersz, miesiac, kwota FROM pit8ar_przychod").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wpisy_bazy] == [(17, 3, "100000.00")]


def test_ponowny_wpis_pit8ar_po_zgodzie_zastepuje_kwote_i_pokazuje_tabele(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2025")
    wpisy = iter([("17", True), ("3", True), ("100000", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(wpisy))
    ekran._wpisz_pit8ar()
    _czekaj(qtbot, ekran)

    wpisy = iter([("17", True), ("3", True), ("50000", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(wpisy))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    ekran._wpisz_pit8ar()
    _czekaj(qtbot, ekran)

    conn = db.polacz(sciezka_bazy)
    try:
        wpisy_bazy = conn.execute("SELECT wiersz, miesiac, kwota FROM pit8ar_przychod").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wpisy_bazy] == [(17, 3, "50000.00")]
    assert ekran._tabela_pit8ar.rowCount() == 1
    assert [ekran._tabela_pit8ar.item(0, k).text() for k in range(3)] == ["17", "3", "50000,00"]


def test_odsetki_wspolnika_w_oknie_zapisuja_19_procent(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    odpowiedzi = iter([("Wspólnik Pierwszy", True), ("5000", True), ("2027-03-10", True), ("", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))

    ekran._odsetki_wspolnika()
    _czekaj(qtbot, ekran)

    assert "podatek 19 % 950.00 zł" in ekran._werdykt_wyniku.text()



def test_odsetki_zla_kwota_pokazuje_komunikat_i_przyjmuje_kolejne_polecenie(qtbot, watek, monkeypatch):
    # Kwota 0 zł nie jest kwotą odsetek: usługa odmawia przed zapisem, więc nie ma wiersza.
    # Kolejne polecenie, 5 000 zł, daje 19 % = 950 zł: ekran wrócił do stanu wolnego.
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    odpowiedzi = iter(
        [
            ("Wspólnik Pierwszy", True),
            ("0", True),
            ("2027-03-10", True),
            ("", True),
            ("Wspólnik Pierwszy", True),
            ("5000", True),
            ("2027-03-10", True),
            ("", True),
        ]
    )
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))
    bledy: list[str] = []
    monkeypatch.setattr(modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(str(wyjatek)))

    ekran._odsetki_wspolnika()
    _czekaj(qtbot, ekran)

    assert bledy == ["Kwota odsetek musi być dodatnia."]
    assert ekran._zajety is False
    assert ekran._przycisk_odsetki.isEnabled()

    ekran._odsetki_wspolnika()
    _czekaj(qtbot, ekran)

    assert "podatek 19 % 950.00 zł" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT kwota_grosze, pit_grosze FROM odsetki_wspolnika").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(500000, 95000)]


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_odsetki_w_jdg_odmawiaja_komunikatem_i_przyjmuja_kolejne_polecenie(qtbot, watek, monkeypatch):
    # JDG nie ma wspólnika: odmowa idzie przed zapisem, a kolejne polecenie (odczyt roku) wraca do ekranu.
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    odpowiedzi = iter([("Wspólnik Pierwszy", True), ("5000", True), ("2027-03-10", True), ("", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))
    bledy: list[str] = []
    monkeypatch.setattr(modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(str(wyjatek)))

    ekran._odsetki_wspolnika()
    _czekaj(qtbot, ekran)

    assert len(bledy) == 1
    assert "dotyczą spółki z o.o." in bledy[0]
    assert ekran._zajety is False

    ekran._pokaz_rok()
    _czekaj(qtbot, ekran)

    assert ekran._werdykt_roku.text() == "Brak osób z zatwierdzonymi wypłatami w tym roku."
    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute("SELECT count(*) FROM odsetki_wspolnika").fetchone()[0]
    finally:
        conn.close()
    assert liczba == 0


def test_przyciski_wspolnika_sa_w_oknie(qtbot, watek):
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)

    # Przyciski spółki i wspólnika muszą być w układzie okna, a nie tylko utworzone.
    for przycisk in (
        ekran._przycisk_dywidenda,
        ekran._przycisk_odsetki,
        ekran._przycisk_pozyczka,
        ekran._przycisk_rezydencja,
        ekran._przycisk_ift,
    ):
        assert przycisk.parent() is not None
    assert not ekran._karta_wspolnika.isHidden()


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_jdg_nie_widzi_karty_spolki_i_wspolnika(qtbot, watek):
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)

    # JDG nie ma wspólników: karta z dywidendą i pożyczką jest ukryta, a odmowa usługi zostaje
    # dla CLI i strony.
    assert ekran._karta_wspolnika.isHidden()
    # Przyciski tej karty nie są widoczne, więc formularzy nie da się otworzyć kliknięciem.
    for przycisk in (ekran._przycisk_dywidenda, ekran._przycisk_odsetki, ekran._przycisk_pozyczka):
        assert not przycisk.isVisibleTo(ekran)
    # Rezydencja i IFT zostają w osobnej karcie, z której korzysta JDG.
    assert not ekran._karta_wspolnika.isAncestorOf(ekran._przycisk_rezydencja)
    assert ekran._karta_rezydencji.isAncestorOf(ekran._przycisk_rezydencja)
    assert ekran._karta_rezydencji.isAncestorOf(ekran._przycisk_ift)


def _umowa_zlecenia_jdg(cfg, sciezka_bazy) -> tuple[int, int]:
    """Zleceniobiorca JDG: stopa i umowa zlecenia, bez listy. Zwraca numer umowy i numer osoby z kartoteki."""
    kontekst = kontekst_testowy("umowa zlecenia JDG", nip=cfg.firma_nip)
    conn = db.polacz(sciezka_bazy)
    try:
        _stopa(cfg, conn, kontekst)
        umowa_id = _umowa_placowa(
            cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", naleznosc_umowy_tekst="200,00",
        )
        osoba_id = int(conn.execute("SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone()[0])
    finally:
        conn.close()
    return umowa_id, osoba_id


def _zatwierdz_liste_zlecenia_2026(cfg, sciezka_bazy, umowa_id: int) -> None:
    """Zlecenie 200 zł wypłacone 20.11.2026 na zatwierdzonej liście: JDG ma wypłatę z umowy w roku 2026."""
    kontekst = kontekst_testowy("lista zlecenia JDG", nip=cfg.firma_nip)
    conn = db.polacz(sciezka_bazy)
    try:
        lista_id = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-11-20", numer="11/2026")
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="200,00", godziny_tekst="4",
        )
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    finally:
        conn.close()


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_jdg_rezydencja_zleceniobiorcy_w_oknie_i_zestawienie_ift(qtbot, watek, monkeypatch):
    # Rezydencja idzie przed listą: podstawa zaliczki zapisuje się przy pozycji, więc późniejsza rezydencja
    # zostawiłaby wypłatę w rozbieżnościach zamiast w IFT-1R.
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    umowa_id, osoba_id = _umowa_zlecenia_jdg(cfg, sciezka_bazy)
    ekran._pole_rok.setText("2026")
    odpowiedzi = iter(["Anna Testowa", "de", "", "", str(osoba_id)])
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("fizyczna", True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (next(odpowiedzi), True))

    ekran._rezydencja_odbiorcy()
    _czekaj(qtbot, ekran)

    assert "kraj DE" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT odbiorca, osoba, kraj, ubezpieczony_id FROM rezydencja_odbiorcy").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("Anna Testowa", "fizyczna", "DE", osoba_id)]

    _zatwierdz_liste_zlecenia_2026(cfg, sciezka_bazy, umowa_id)
    ekran._zestawienie_ift()
    _czekaj(qtbot, ekran)

    tekst = ekran._werdykt_wyniku.text()
    assert "IFT-1R za 2026 r." in tekst
    assert "kraj DE" in tekst


def _dywidenda_10000_zl(cfg, sciezka_bazy) -> int:
    """Dywidenda 10 000 zł z wypłatą 15.07.2027 (PIT 19 % = 1 900 zł), zapisana tą samą usługą co okno."""
    conn = db.polacz(sciezka_bazy)
    try:
        polecenia.zapisz_dywidende(
            cfg,
            conn,
            kontekst=kontekst_testowy("dywidenda w oknie"),
            rodzaj="dywidenda",
            wspolnik="Wspólnik Pierwszy",
            rok_obrotowy=2026,
            uchwala=date(2027, 6, 30),
            dzien_dywidendy=date(2027, 7, 1),
            kwota=Decimal("10000"),
            data_wyplaty=date(2027, 7, 15),
        )
        return conn.execute("SELECT id FROM dywidenda").fetchone()[0]
    finally:
        conn.close()


def test_cofnij_dywidende_w_oknie_kasuje_wpis_i_zapisuje_dziennik_z_kwotami(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    nr = _dywidenda_10000_zl(cfg, sciezka_bazy)
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (str(nr), True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)

    ekran._cofnij_dywidende()
    _czekaj(qtbot, ekran)

    assert "Dywidenda cofnięta" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT count(*) FROM dywidenda").fetchone()[0] == 0
        przed = json.loads(
            conn.execute("SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'wyplata_wspolnika_usuniecie'").fetchone()[0]
        )
    finally:
        conn.close()
    # Kwota 10 000 zł to 1 000 000 gr; PIT 19 % to 1 900 zł, czyli 190 000 gr. Tyle wraca w dzienniku.
    assert przed["kwota_grosze"] == 1000000
    assert przed["pit_grosze"] == 190000


def test_cofnij_dywidende_w_zlozonym_pit8ar_pokazuje_odmowe_i_nic_nie_zmienia(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    nr = _dywidenda_10000_zl(cfg, sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    try:
        zlozenia_model.zapisz(
            conn, kanal="inny", rodzaj="PIT-8AR", okres="2027", zlozono="2028-01-20", status="przyjete"
        )
        conn.commit()
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (str(nr), True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    bledy: list[str] = []
    monkeypatch.setattr(modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(str(wyjatek)))

    ekran._cofnij_dywidende()
    _czekaj(qtbot, ekran)

    assert len(bledy) == 1
    assert "złożonego PIT-8AR za 2027" in bledy[0]
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT count(*) FROM dywidenda").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'wyplata_wspolnika_usuniecie'").fetchone()[0] == 0
    finally:
        conn.close()


def test_cofnij_dywidende_bez_potwierdzenia_nic_nie_zmienia(qtbot, watek, monkeypatch):
    """Pytanie przed cofnięciem pokazuje wspólnika, kwotę i datę wypłaty. Odpowiedź „Nie” nie zleca zapisu."""
    cfg, kolejka, sciezka_bazy = watek
    nr = _dywidenda_10000_zl(cfg, sciezka_bazy)
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (str(nr), True))
    pytania: list[str] = []

    def nie(_rodzic, _tytul, tekst, *a, **k):
        pytania.append(tekst)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", nie)

    ekran._cofnij_dywidende()
    _czekaj(qtbot, ekran)

    assert len(pytania) == 1
    assert f"Cofnąć wpis nr {nr}: wspólnik Wspólnik Pierwszy, kwota 10000 zł, wypłata 15.07.2027?" in pytania[0]
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT count(*) FROM dywidenda").fetchone()[0] == 1
    finally:
        conn.close()


def test_cofnij_dywidende_bez_liczby_odmawia_bez_odczytu(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    _dywidenda_10000_zl(cfg, sciezka_bazy)
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("siedem", True))
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *a, **k: ostrzezenia.append(tekst)
    )

    ekran._cofnij_dywidende()

    assert ostrzezenia == ["Podaj numer wpisu dywidendy z zapisu, np. 7."]
    assert not ekran._zajety


def test_pozyczka_wspolnika_zapisuje_wiersz_i_pokazuje_komunikat(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    odpowiedzi = iter(["Wspólnik Pierwszy", "2027-03-10", "20000"])
    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        lambda *a, **k: (KIERUNKI[pcc.POZYCZKA_OD_WSPOLNIKA], True),
    )
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (next(odpowiedzi), True))

    ekran._pozyczka_wspolnika()
    _czekaj(qtbot, ekran)

    assert "zwolniona z PCC" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT kierunek, kwota_grosze FROM pozyczka_wspolnika").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("od_wspolnika", 2000000)]


def test_pozyczka_dla_wspolnika_pyta_o_oprocentowanie_i_zwalnia_przy_tak(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    # Kolejno: odpowiedź o oprocentowaniu, wspólnik, data, kwota (100 000 zł = 10 000 000 gr).
    odpowiedzi = iter(["tak", "Wspólnik Pierwszy", "2027-03-10", "100000"])
    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        lambda *a, **k: (KIERUNKI[pcc.POZYCZKA_DLA_WSPOLNIKA], True),
    )
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (next(odpowiedzi), True))

    ekran._pozyczka_wspolnika()
    _czekaj(qtbot, ekran)

    assert "nie podlega PCC" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT kierunek, kwota_grosze FROM pozyczka_wspolnika").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("dla_wspolnika", 10000000)]


def test_pozyczka_dla_wspolnika_bez_odpowiedzi_o_oprocentowaniu_nic_nie_zapisuje(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: (KIERUNKI[pcc.POZYCZKA_DLA_WSPOLNIKA], True))
    # Pusta odpowiedź to samo Enter: okno nie ma odpowiedzi domyślnej, więc odmawia przed kolejnymi pytaniami.
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", True))
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *a, **k: ostrzezenia.append(tekst))

    ekran._pozyczka_wspolnika()

    assert ostrzezenia == ["Popraw pole: wpisz tak albo nie."]
    assert ekran._zajety is False
    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute("SELECT count(*) FROM pozyczka_wspolnika").fetchone()[0]
    finally:
        conn.close()
    assert liczba == 0


def test_adres_pit11_w_oknie_idzie_przez_adapter_z_kluczami_dialogu(qtbot, watek, monkeypatch):
    """Klucze `_AdresDialog.dane()` muszą mieścić się w sygnaturze `polecenia.ustaw_adres_pit11`, inaczej
    błąd wychodzi dopiero przy zapisie. Dialog jest podstawiony, zapis idzie przez `_kontekst.wyslij`."""
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    wpisane = {
        "PESEL": "44051401458",
        "miejscowość": "Warszawa",
        "kod pocztowy": "00-950",
        "kod urzędu": "0202",
        "nr lokalu": "5",
    }

    def _wypelnij_i_zatwierdz(self):
        for etykieta, tekst in wpisane.items():
            self._pola[etykieta].setText(tekst)
        return QDialog.DialogCode.Accepted

    wyslane: list[tuple[object, dict]] = []
    monkeypatch.setattr(_AdresDialog, "exec", _wypelnij_i_zatwierdz)
    monkeypatch.setattr(modul_ekranu.QInputDialog, "getText", lambda *a, **k: ("44051401458", True))
    monkeypatch.setattr(ekran, "_rok_albo_komunikat", lambda: 2026)
    monkeypatch.setattr(
        ekran._kontekst, "wyslij", lambda _watek, _pol, polecenie, opis="", **kw: wyslane.append((polecenie, kw))
    )

    ekran._ustaw_adres()
    assert [polecenie for polecenie, _ in wyslane] == [polecenia.adres_podatnika_stan]
    ekran._pokaz_adres({})

    assert len(wyslane) == 2
    polecenie, kw = wyslane[1]
    assert polecenie is polecenia.ustaw_adres_pit11
    inspect.signature(polecenie).bind(cfg, None, kontekst=None, **kw)  # TypeError przy rozjazdzie kluczy
    assert kw["nr_lokalu"] == "5"
    assert kw["kod_urzedu"] == "0202"
    assert kw["nr_domu"] == ""


def test_korekta_pit11_w_oknie_idzie_przez_wystaw_z_korekta(qtbot, watek, monkeypatch):
    """Przycisk „Korekta PIT-11” musi wysłać `wystaw_pit11` z `korekta=True` i PESEL osoby. Bez tej flagi
    druga wystawiona informacja nie jest korektą."""
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    wyslane: list[tuple[object, dict]] = []
    monkeypatch.setattr(ekran, "_rok_albo_komunikat", lambda: 2026)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("44051401458", True))
    monkeypatch.setattr(
        ekran._kontekst, "wyslij", lambda _watek, _pol, polecenie, opis="", **kw: wyslane.append((polecenie, kw))
    )

    ekran._koryguj_pit11()

    assert len(wyslane) == 1
    polecenie, kw = wyslane[0]
    assert polecenie is polecenia.wystaw_pit11
    inspect.signature(polecenie).bind(cfg, None, kontekst=None, **kw)
    assert kw["korekta"] is True
    assert kw["pesel"] == "44051401458"
    assert kw["rok"] == 2026


def test_rezydencja_odbiorcy_w_oknie_zapisuje_wiersz_i_zestawienie_ift(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    odpowiedzi = iter(["Wspólnik Pierwszy", "de", "", "", ""])
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("fizyczna", True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (next(odpowiedzi), True))

    ekran._rezydencja_odbiorcy()
    _czekaj(qtbot, ekran)

    assert "kraj DE" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT odbiorca, osoba, kraj FROM rezydencja_odbiorcy").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("Wspólnik Pierwszy", "fizyczna", "DE")]

    ekran._zestawienie_ift()
    _czekaj(qtbot, ekran)

    # Zestawienie nie czyta płatności dla kontrahentów, więc tekst mówi, że ich trzeba sprawdzić osobno.
    assert "nie znalazło wypłat" in ekran._werdykt_wyniku.text()
    assert "sprawdź je osobno" in ekran._werdykt_wyniku.text()


def test_rezydencja_ponowny_zapis_bez_dat_pokazuje_certyfikat_z_zapisu(qtbot, watek, monkeypatch):
    """Drugi zapis tej samej osoby i kraju bez dat: okno pokazuje certyfikat zapisany wcześniej, a nie „certyfikat brak”.
    Przed poprawką `uslugi.rezydencja.ustaw` daty kasowały się do NULL, więc zdanie w oknie miało „certyfikat brak”,
    a w bazie zostały puste pola. Oczekiwane: w bazie 2026-01-10 i 2027-01-09, zdanie „certyfikat od 2026-01-10 do 2027-01-09”."""
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    odpowiedzi = iter(
        ["Wspólnik Drugi", "de", "2026-01-10", "2027-01-09", "", "Wspólnik Drugi", "de", "", "", ""]
    )
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("fizyczna", True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (next(odpowiedzi), True))

    ekran._rezydencja_odbiorcy()
    _czekaj(qtbot, ekran)
    ekran._rezydencja_odbiorcy()
    _czekaj(qtbot, ekran)

    assert "certyfikat od 2026-01-10 do 2027-01-09" in ekran._werdykt_wyniku.text()
    assert "certyfikat brak" not in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT cert_data, cert_wazny_do FROM rezydencja_odbiorcy").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("2026-01-10", "2027-01-09")]


def test_rezydencja_odbiorcy_w_oknie_odrzuca_numer_kartoteki_bez_liczby(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    odpowiedzi = iter(["Wspólnik Pierwszy", "de", "", "", "trzy"])
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: ("fizyczna", True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (next(odpowiedzi), True))
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *a, **k: ostrzezenia.append(tekst)
    )

    ekran._rezydencja_odbiorcy()

    assert ostrzezenia == ["Popraw pole: numer osoby z kartoteki to liczba, np. 3"]
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT count(*) FROM rezydencja_odbiorcy").fetchone()[0] == 0
    finally:
        conn.close()


def test_wpis_pit8ar_w_oknie_zapisuje_kwote_w_bazie(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2025")
    odpowiedzi = iter([("17", True), ("3", True), ("126,32", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))

    ekran._wpisz_pit8ar()
    _czekaj(qtbot, ekran)

    assert "Przychód PIT-8AR zapisany" in ekran._werdykt_pit8ar.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wpisy = conn.execute("SELECT wiersz, miesiac, kwota FROM pit8ar_przychod").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wpisy] == [(17, 3, "126.32")]


def test_usun_pit8ar_w_oknie_kasuje_reczny_wpis(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2025")
    wpisy = iter([("17", True), ("3", True), ("126,32", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(wpisy))
    ekran._wpisz_pit8ar()
    _czekaj(qtbot, ekran)

    usuniecia = iter([("17", True), ("3", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(usuniecia))
    monkeypatch.setattr(
        "eliczydlo.gui.screens.deklaracje_place.potwierdz_nieodwracalne", lambda *a, **k: True, raising=False
    )
    ekran._usun_pit8ar()
    _czekaj(qtbot, ekran)

    assert "Ręczny wpis PIT-8AR usunięty" in ekran._werdykt_pit8ar.text()
    conn = db.polacz(sciezka_bazy)
    try:
        pozostale = conn.execute("SELECT count(*) FROM pit8ar_przychod").fetchone()[0]
    finally:
        conn.close()
    assert pozostale == 0


def test_usun_pit8ar_bez_zgody_zostawia_wpis_a_skutki_pokazuja_kwote(qtbot, watek, monkeypatch):
    """Wpis 1234,00 za wiersz 14 i miesiąc 3. Potwierdzenie pokazuje kwotę w skutkach, a odmowa zostawia wpis."""
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2025")
    wpisy = iter([("14", True), ("3", True), ("1234,00", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(wpisy))
    ekran._wpisz_pit8ar()
    _czekaj(qtbot, ekran)

    zapytania: list[str] = []

    def odmowa(rodzic, tytul, podtytul="", skutki="", napis_potwierdzenia=""):
        zapytania.append(skutki)
        return False

    usuniecia = iter([("14", True), ("3", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(usuniecia))
    monkeypatch.setattr("eliczydlo.gui.screens.deklaracje_place.potwierdz_nieodwracalne", odmowa, raising=False)
    ekran._usun_pit8ar()
    _czekaj(qtbot, ekran)

    # 1234,00 zł z odstępem tysięcy (niełamliwa spacja), czyli „1 234,00”.
    assert len(zapytania) == 1
    assert "1\u00a0234,00" in zapytania[0]
    # Kwota z ręcznego wpisu zniknie, ale zapis odsetek albo dywidendy za ten miesiąc zostaje i PIT-8AR weźmie z niego kwotę.
    assert "zostanie usunięty" in zapytania[0]
    assert "zniknie z PIT-8AR" not in zapytania[0]
    assert "Jeśli za ten miesiąc jest zapis odsetek albo dywidendy" in zapytania[0]
    conn = db.polacz(sciezka_bazy)
    try:
        pozostale = conn.execute("SELECT count(*) FROM pit8ar_przychod").fetchone()[0]
    finally:
        conn.close()
    assert pozostale == 1


def test_usun_pit8ar_bez_wpisu_nie_pyta_i_nie_wysyla_usuniecia(qtbot, watek, monkeypatch):
    """Brak wpisu za wiersz i miesiąc to komunikat bez potwierdzenia i bez zlecenia usunięcia."""
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2025")
    usuniecia = iter([("14", True), ("3", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(usuniecia))
    zapytania: list[tuple] = []

    def odmowa(*a, **k):
        zapytania.append(a)
        return False

    monkeypatch.setattr("eliczydlo.gui.screens.deklaracje_place.potwierdz_nieodwracalne", odmowa, raising=False)
    ekran._usun_pit8ar()
    _czekaj(qtbot, ekran)

    assert zapytania == []
    assert "nie ma wpisanej kwoty" in ekran._werdykt_pit8ar.text()


def _zapisz_pozyczke_od_wspolnika(qtbot, ekran: EkranDeklaracjePlace, monkeypatch) -> None:
    """Pożyczka 5000,00 od wspólnika Jan Testowy, potrzebna testom usuwania pożyczki."""
    odpowiedzi = iter(["Jan Testowy", "2027-03-10", "5000"])
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: (KIERUNKI[pcc.POZYCZKA_OD_WSPOLNIKA], True))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (next(odpowiedzi), True))
    ekran._pozyczka_wspolnika()
    _czekaj(qtbot, ekran)


def test_usun_pozyczke_bez_zgody_pokazuje_wspolnika_i_kwote_i_zostawia_wiersz(qtbot, watek, monkeypatch):
    """Wybór pożyczki z listy idzie przez potwierdzenie z wspólnikiem i kwotą. Odmowa nie usuwa wiersza."""
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    _zapisz_pozyczke_od_wspolnika(qtbot, ekran, monkeypatch)
    # Numer i pytanie systemowe są zatrzymane, żeby test nie czekał na okno, gdyby ścieżka wróciła do starego pytania.
    monkeypatch.setattr(QInputDialog, "getInt", lambda *a, **k: (1, True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    # Lista pozycji idzie do wyboru: pierwsza pozycja to jedyna pożyczka. Zapamiętujemy opcje, żeby sprawdzić kierunek.
    opcje: list[list[str]] = []

    def wybor(*a, **k):
        opcje.append(a[3])
        return (a[3][0], True)

    monkeypatch.setattr(QInputDialog, "getItem", wybor)
    zapytania: list[tuple[str, str]] = []

    def odmowa(rodzic, tytul, podtytul="", skutki="", napis_potwierdzenia=""):
        zapytania.append((podtytul, skutki))
        return False

    monkeypatch.setattr("eliczydlo.gui.screens.deklaracje_place.potwierdz_nieodwracalne", odmowa, raising=False)
    ekran._usun_pozyczke()
    _czekaj(qtbot, ekran)

    # 5000,00 zł z odstępem tysięcy: „5 000,00” z niełamliwą spacją.
    assert len(zapytania) == 1
    podtytul, skutki = zapytania[0]
    assert "Jan Testowy" in podtytul + skutki
    # Kierunek jest w opcji listy i w podtytule, bo dwie pożyczki o tej samej kwocie różnią się tylko kierunkiem.
    assert "wspólnik pożycza spółce" in opcje[0][0]
    assert "wspólnik pożycza spółce" in podtytul
    assert "5\u00a0000,00" in podtytul + skutki
    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute("SELECT count(*) FROM pozyczka_wspolnika").fetchone()[0]
    finally:
        conn.close()
    assert liczba == 1


def test_usun_pozyczke_po_zgodzie_kasuje_wiersz(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    _zapisz_pozyczke_od_wspolnika(qtbot, ekran, monkeypatch)
    monkeypatch.setattr(QInputDialog, "getInt", lambda *a, **k: (1, True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: (a[3][0], True))
    monkeypatch.setattr(
        "eliczydlo.gui.screens.deklaracje_place.potwierdz_nieodwracalne", lambda *a, **k: True, raising=False
    )
    ekran._usun_pozyczke()
    _czekaj(qtbot, ekran)

    assert "Usunięto pożyczkę z wspólnikiem" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute("SELECT count(*) FROM pozyczka_wspolnika").fetchone()[0]
    finally:
        conn.close()
    assert liczba == 0


class _DzisiajPoKoncuRoku(date):
    @classmethod
    def today(cls) -> date:
        return date(2027, 1, 15)


def test_zapis_pit4r_w_oknie_zapisuje_plik_za_zakonczony_rok(qtbot, watek, monkeypatch, tmp_path):
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        _rok_2026(tmp_path, conn, kontekst_testowy(reason="zasiew okna PIT-4R"), z_zleceniem=False)
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    # Zapis idzie z dzisiejszej daty w adapterze; rok 2026 jest wtedy zakończony.
    monkeypatch.setattr(polecenia, "date", _DzisiajPoKoncuRoku)
    panel: list[list[str]] = []
    monkeypatch.setattr(ekran._panel_pit4r, "ustaw_pliki", lambda sciezki: panel.append([str(s) for s in sciezki]))

    ekran._zapisz_pit4r()
    _czekaj(qtbot, ekran)

    assert "Zapisano PIT-4R za 2026 r." in ekran._werdykt_wyniku.text()
    pliki = sorted((cfg.sciezka("biezace") / "2026" / "pit4r").glob("*-PIT-4R_2026.xml"))
    assert len(pliki) == 1
    # Plik zapisany na serwerze trafia do panelu, żeby okno zdalne mogło go pobrać.
    assert [Path(p).name for p in panel[-1]] == [pliki[0].name]
    xml = pliki[0].read_bytes()
    wynik = WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / pit4r.PLIK_XSD).waliduj(xml)
    assert wynik.ok, wynik.bledy
    assert _pola_pit4r(xml)["P_33"] == "291"
    conn = db.polacz(sciezka_bazy)
    try:
        wpisy = conn.execute("SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'pit4r_zapisany'").fetchall()
    finally:
        conn.close()
    assert [json.loads(w[0])["sha256"] for w in wpisy] == [hashlib.sha256(xml).hexdigest()]


def test_zapis_pit8ar_w_oknie_zapisuje_plik_za_zakonczony_rok(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_place.wpisz_przychod_pit8ar(
            conn,
            kontekst=kontekst_testowy(reason="zasiew okna PIT-8AR"),
            rok=2026,
            wiersz=17,
            miesiac=3,
            kwota=Decimal("126.32"),
        )
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    monkeypatch.setattr(polecenia, "date", _DzisiajPoKoncuRoku)
    panel: list[list[str]] = []
    monkeypatch.setattr(ekran._panel_pit8ar, "ustaw_pliki", lambda sciezki: panel.append([str(s) for s in sciezki]))

    ekran._terminowosc_pit8ar.setText("03:tak")
    ekran._zapisz_pit8ar()
    _czekaj(qtbot, ekran)

    assert "Zapisano PIT-8AR za 2026 r." in ekran._werdykt_pit8ar.text()
    pliki = sorted((cfg.sciezka("biezace") / "2026" / "pit8ar").glob("*-PIT-8AR_2026.xml"))
    assert len(pliki) == 1
    assert [Path(p).name for p in panel[-1]] == [pliki[0].name]
    xml = pliki[0].read_bytes()
    wynik = WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / "PIT-8AR(14)_v1-0E_schemat.xsd").waliduj(xml)
    assert wynik.ok, wynik.bledy
    # Wiersz 17, marzec: 19 % z 126,32 zł to 24 zł (art. 63 § 1 OP).
    assert _pola_pit8ar(xml)[204] == "24"
    conn = db.polacz(sciezka_bazy)
    try:
        wpisy = conn.execute("SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'pit8ar_zapisany'").fetchall()
    finally:
        conn.close()
    assert [json.loads(w[0])["sha256"] for w in wpisy] == [hashlib.sha256(xml).hexdigest()]


def test_wpis_pit8ar_wiersz_6_w_oknie_zapisuje_kwote_bez_listy(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2025")
    odpowiedzi = iter([("6", True), ("3", True), ("100", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))

    ekran._wpisz_pit8ar()
    _czekaj(qtbot, ekran)

    assert "Przychód PIT-8AR zapisany" in ekran._werdykt_pit8ar.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wpisy = conn.execute("SELECT wiersz, miesiac, kwota FROM pit8ar_przychod").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wpisy] == [(6, 3, "100.00")]


def test_odpowiedzi_o_terminowosci_znikaja_po_zmianie_roku_i_podmiotu(qtbot, watek):
    # Odpowiedź „03:tak” dotyczy PIT-8AR za 2026 r. i tego podmiotu. Po zmianie roku albo podmiotu pole jest puste,
    # więc nie trafi do zapisu innego roku ani innej firmy: program znów pyta o każdy miesiąc z wpłatą do potwierdzenia.
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    ekran._terminowosc_pit8ar.setText("03:tak")

    ekran._pole_rok.setText("2027")
    assert ekran._terminowosc_pit8ar.text() == ""

    ekran._terminowosc_pit8ar.setText("03:tak")
    ekran._podmiot_zmieniony("inny-podmiot")
    assert ekran._terminowosc_pit8ar.text() == ""


def _kod_urzedu_przyjmowany() -> str:
    """Kod urzędu z wykazu, który dziś obowiązuje i przyjmuje PIT-11; ten sam wybór co `_adres_pracownika`."""
    przyjmowane = podatki_pit11.kody_urzedow(KATALOG_XSD)
    return next(
        w.kod for w in urzedy.wczytaj_wykaz(KATALOG_XSD) if w.obowiazuje(date.today()) and w.kod in przyjmowane
    )


def test_adres_pit11_w_oknie_zapisuje_wiersz_osoby_w_bazie(qtbot, watek, monkeypatch):
    """Adres z okna idzie przez prawdziwą usługę do wiersza osoby. Sprawdzane w bazie, bez podstawionego wyślij."""
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        _wyplata_60000_z_zasilkiem(cfg, conn, kontekst_testowy(), kod="313")
        conn.commit()
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    kod_urzedu = _kod_urzedu_przyjmowany()
    wpisane = {
        "PESEL": PESEL_PRACOWNIK,
        "miejscowość": "Warszawa",
        "kod pocztowy": "00-950",
        "kod urzędu": kod_urzedu,
        "nr lokalu": "5",
    }

    def _wypelnij_i_zatwierdz(self):
        for etykieta, tekst in wpisane.items():
            self._pola[etykieta].setText(tekst)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_AdresDialog, "exec", _wypelnij_i_zatwierdz)
    monkeypatch.setattr(modul_ekranu.QInputDialog, "getText", lambda *a, **k: (PESEL_PRACOWNIK, True))

    ekran._ustaw_adres()
    _czekaj(qtbot, ekran)

    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT adres_miejscowosc, adres_kod_pocztowy, adres_nr_lokalu, kod_urzedu_skarbowego "
            "FROM ubezpieczony WHERE pesel = ?",
            (PESEL_PRACOWNIK,),
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("Warszawa", "00-950", "5", kod_urzedu)]


def test_korekta_pit11_w_oknie_po_wystawieniu_daje_plik_z_celem_korekty(qtbot, watek, monkeypatch):
    """Po „Wystaw PIT-11” i zmianie danych „Korekta PIT-11” zapisuje osobny plik z CelZlozenia 2.
    Pierwotny plik z CelZlozenia 1 zostaje bajt w bajt."""
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        _wyplata_60000_z_zasilkiem(cfg, conn, kontekst_testowy(), kod="313")
        _adres_pracownika(cfg, conn, kontekst_testowy())
        conn.execute(
            "INSERT INTO wniosek_pit11 (rok, ubezpieczony_id, data_wniosku) SELECT 2026, id, '2026-12-20' FROM ubezpieczony"
        )
        conn.commit()
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(ekran._panel_pit11, "ustaw_pliki", lambda sciezki: None)

    ekran._wystaw_pit11()
    _czekaj(qtbot, ekran)

    katalog = cfg.sciezka("biezace") / "2026" / "pit11"
    (pierwszy,) = katalog.glob("PIT-11_2026_*.xml")
    bajty_pierwszego = pierwszy.read_bytes()
    assert _wartosc(bajty_pierwszego, "CelZlozenia") == "1"

    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute("UPDATE ubezpieczony SET adres_miejscowosc = 'Kraków'")
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (PESEL_PRACOWNIK, True))

    ekran._koryguj_pit11()
    _czekaj(qtbot, ekran)

    (korekta,) = katalog.glob("PIT-11_2026_*_korekta1.xml")
    assert _wartosc(korekta.read_bytes(), "CelZlozenia") == "2"
    assert pierwszy.read_bytes() == bajty_pierwszego


def test_zmiana_firmy_nie_zapisuje_wpisu_pit8ar_poprzedniej_firmy(qtbot, watek, monkeypatch):
    """Wpis PIT-8AR czeka na odczyt kwot za wiersz i miesiąc. Jeśli firma zmieni się, zanim ten odczyt
    wróci, wpis poprzedniej firmy nie może zapisać się w nowej przy najbliższym odczycie roku.
    Bez zerowania `_wpis_pit8ar` ten test kończy się wierszem w `pit8ar_przychod`."""
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2025")
    odpowiedzi = iter([("17", True), ("3", True), ("126,32", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))
    # Odczyt kwot zostaje zlecony, ale jego odpowiedź nie wraca przed zmianą firmy: zatrzymujemy go tutaj.
    prawdziwe_wyslij = ekran._kontekst.wyslij
    wstrzymane: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wstrzymane.append(a))

    ekran._wpisz_pit8ar()
    assert len(wstrzymane) == 1, "odczyt kwot PIT-8AR nie został zlecony"

    ekran._podmiot_zmieniony("9999999999")
    monkeypatch.setattr(ekran._kontekst, "wyslij", prawdziwe_wyslij)
    ekran._pole_rok.setText("2025")
    ekran._pokaz_rok()
    _czekaj(qtbot, ekran)

    assert ekran._wpis_pit8ar is None
    conn = db.polacz(sciezka_bazy)
    try:
        wpisy = conn.execute("SELECT wiersz, miesiac, kwota FROM pit8ar_przychod").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wpisy] == []


def test_odsetki_w_oknie_druga_wyplata_bez_potwierdzenia_odmawia_a_z_potwierdzeniem_zapisuje(
    qtbot, watek, monkeypatch
):
    # Odsetki 5 000 zł, wypłata 10.03.2027, PIT 950 zł. Drugi wpis tego samego dnia i kwoty bez potwierdzenia to
    # odmowa; z potwierdzeniem („tak”) idzie. Razem dwa wiersze po 950 zł.
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    pierwsza = [("Wspólnik Pierwszy", True), ("5000", True), ("2027-03-10", True), ("", True)]
    bez_potwierdzenia = [("Wspólnik Pierwszy", True), ("5000", True), ("2027-03-10", True), ("", True)]
    z_potwierdzeniem = [("Wspólnik Pierwszy", True), ("5000", True), ("2027-03-10", True), ("tak", True)]
    odpowiedzi = iter([*pierwsza, *bez_potwierdzenia, *z_potwierdzeniem])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))
    bledy: list[str] = []
    monkeypatch.setattr(modul_ekranu, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(str(wyjatek)))

    ekran._odsetki_wspolnika()
    _czekaj(qtbot, ekran)
    assert "podatek 19 % 950.00 zł" in ekran._werdykt_wyniku.text()

    ekran._odsetki_wspolnika()
    _czekaj(qtbot, ekran)
    assert len(bledy) == 1
    assert "już jest w rejestrze" in bledy[0]

    ekran._odsetki_wspolnika()
    _czekaj(qtbot, ekran)
    assert "podatek 19 % 950.00 zł" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT pit_grosze FROM odsetki_wspolnika ORDER BY id").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(95000,), (95000,)]


def test_zaliczka_po_wyjsciu_z_ryczaltu_w_oknie_nie_pyta_o_podzial(qtbot, watek, monkeypatch):
    # Spółka wyszła z ryczałtu 1.08.2027, a w bazie jest podział zysku z ryczałtu. Zaliczka nie ma podziału,
    # więc okno nie pyta o podział ani udział i zapisuje. Ręcznie: zaliczka 10 000 zł przy podstawie 20 000 zł, PIT 1 900 zł.
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        ryczalt_z_podzialem_2027(conn)
        uslugi_cit.ustal_profil(
            conn,
            kontekst=kontekst_testowy("wyjście z ryczałtu"),
            obowiazuje_od=date(2027, 8, 1),
            status_podatnika="pozostaly",
            czestotliwosc_zaliczek="miesieczna",
            podstawa="Testowa podstawa: spółka wyszła z ryczałtu",
        )
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    odpowiedzi = iter(
        [
            ("2026", True),
            ("zaliczka", True),
            ("Wspólnik Pierwszy", True),
            ("2027-06-30", True),
            ("", True),
            ("10000", True),
            ("2027-09-15", True),
            ("20000", True),
        ]
    )
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))

    def nie_pytaj(*a, **k):
        raise AssertionError("zaliczka nie wybiera podziału zysku")

    monkeypatch.setattr(QInputDialog, "getItem", nie_pytaj)

    ekran._dywidenda()
    _czekaj(qtbot, ekran)

    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT rodzaj, pit_grosze, podzial_id FROM dywidenda").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("zaliczka", 190000, None)]

