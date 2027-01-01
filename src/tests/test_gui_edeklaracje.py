"""Okno: wysyłka zeznania do TESTOWEJ bramki e-Deklaracji z ekranu Podatki
Prawdziwy `WatekBazy` i prawdziwy przycisk; bramka
to atrapa transportu httpx (`test_edeklaracje_bramka.Atrapa`), nigdy sieć.
Formularz zastępuje w teście dialog z gotowymi polami, bo modalny `exec`
zatrzymałby test; sam dialog ma osobne testy niżej."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import hashlib
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.edeklaracje import bramka
from eliczydlo.gui.dialogi_edeklaracje import NIE_JEST_ZLOZENIEM, WysylkaTestowaEDeklaracjiDialog, opis_wyniku
from eliczydlo.gui.pliki_zdalne import opis_pliku
from eliczydlo.gui.screens import podatki as podatki_modul
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import edeklaracje as uslugi_edeklaracje
from tests.stare_fikstury import NIP_TESTOWY
from tests.test_edeklaracje_bramka import _IMIE, _KWOTA, _NAZWISKO, _REF, _UPO, _URODZONY, _XML_ZEZNANIA, Atrapa


def _cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
        "podatnik": {"imie": _IMIE, "nazwisko": _NAZWISKO, "data_urodzenia": _URODZONY},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


@pytest.fixture
def plik_xml(tmp_path) -> Path:
    katalog = tmp_path / "biezace" / "2026" / "deklaracje"
    katalog.mkdir(parents=True)
    plik = katalog / "PIT-36L_2026.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    return plik


def _formularz(
    monkeypatch, plik: Path, kwota: str = _KWOTA, okres: str = "2026", argumenty: list[dict] | None = None
) -> list[str]:
    """Dialog z wypełnionymi polami, przyjęty od razu; zwraca kwoty, które
    ekran odebrał (i wyczyścił), do sprawdzenia, że nie zostają w ekranie.
    `argumenty` zbiera nazwane argumenty, z którymi ekran zbudował dialog."""
    wyczyszczone: list[str] = []

    class Formularz:
        def __init__(self, **kw) -> None:
            if argumenty is not None:
                argumenty.append(kw)
            self._kwota = kwota

        def exec(self) -> QDialog.DialogCode:
            return QDialog.DialogCode.Accepted

        def sciezka_xml(self) -> Path:
            return plik

        def kwota_przychodu(self) -> str:
            return self._kwota

        def okres(self) -> str:
            return okres

        def wyczysc_kwote(self) -> None:
            wyczyszczone.append(self._kwota)
            self._kwota = ""

    monkeypatch.setattr(podatki_modul, "WysylkaTestowaEDeklaracjiDialog", Formularz)
    return wyczyszczone


def _bramka(monkeypatch, atrapa: Atrapa) -> None:
    prawdziwy = httpx.Client
    monkeypatch.setattr(bramka.httpx, "Client", lambda **_kw: prawdziwy(transport=httpx.MockTransport(atrapa)))
    # Bez czekania 3 s między próbami `requestUPO` (domyślny `spij` usługi).
    monkeypatch.setitem(uslugi_edeklaracje.wyslij_zeznanie.__kwdefaults__, "spij", lambda _s: None)


def _ekran(qtbot, cfg, watek) -> EkranPodatki:
    ekran = EkranPodatki(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._selektor_rok_pit36l.setValue(2026)
    return ekran


def test_wysylka_z_okna_pokazuje_upo_testowe_i_nie_jest_zlozeniem(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, plik_xml
):
    cfg, watek = watek_gotowy
    wyczyszczone = _formularz(monkeypatch, plik_xml)
    _bramka(monkeypatch, Atrapa((301, "w trakcie"), [(200, "pobierz UPO", _UPO)]))
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_EDEKLARACJE_WYSLIJ, timeout=10000):
        ekran._przycisk_edeklaracje_wyslij.click()

    tekst = ekran._etykieta_edeklaracje.text()
    assert f"Bramka testowa przyjęła dokument (numer referencyjny {_REF})" in tekst
    assert NIE_JEST_ZLOZENIEM in tekst
    upo = plik_xml.with_name(f"PIT-36L_2026-UPO-test-{_REF}.xml")
    assert upo.read_bytes() == _UPO.encode()
    assert opis_pliku(upo, tryb_zdalny=watek.tryb_zdalny) in tekst
    assert not ekran._przycisk_edeklaracje_status.isEnabled()
    assert wyczyszczone == [_KWOTA]
    assert watek.conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
    dziennik = " ".join(str(w) for w in watek.conn.execute("SELECT * FROM dziennik_zdarzen").fetchall())
    for wartosc in (_KWOTA, _IMIE, _NAZWISKO):
        assert wartosc not in dziennik and wartosc not in tekst


def test_przycisk_przy_pliku_xml_otwiera_ten_sam_dialog_z_plikiem_i_wysyla_tak_samo(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, plik_xml
):
    """F-C: przycisk panelu F-B jest nieaktywny do chwili, gdy plik jest gotowy;
    klik otwiera dialog z wpisanym plikiem i dalej idzie ścieżką zwykłego
    przycisku (atrapa bramki, kwota tylko w dialogu, wyczyszczona po zleceniu)."""
    cfg, watek = watek_gotowy
    argumenty: list[dict] = []
    wyczyszczone = _formularz(monkeypatch, plik_xml, argumenty=argumenty)
    _bramka(monkeypatch, Atrapa((301, "w trakcie"), [(200, "pobierz UPO", _UPO)]))
    ekran = _ekran(qtbot, cfg, watek)
    przycisk = ekran._przycisk_wyslij_xml
    assert przycisk.text() == "Wyślij ten plik do bramki testowej…"
    assert not przycisk.isEnabled() and ekran._przycisk_edeklaracje_wyslij.isEnabled()

    ekran.panel_xml_pit36l.plik_gotowy.emit(
        SimpleNamespace(rok=2026, sciezka=plik_xml, sha256=hashlib.sha256(plik_xml.read_bytes()).hexdigest())
    )
    assert przycisk.isEnabled()

    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_EDEKLARACJE_WYSLIJ, timeout=10000):
        przycisk.click()

    assert len(argumenty) == 1
    assert argumenty[0]["plik_startowy"] == plik_xml and argumenty[0]["rok_zeznania"] == 2026
    assert argumenty[0]["katalog_startowy"] == plik_xml.parent
    tekst = ekran._etykieta_edeklaracje.text()
    assert f"Bramka testowa przyjęła dokument (numer referencyjny {_REF})" in tekst
    assert NIE_JEST_ZLOZENIEM in tekst
    assert plik_xml.with_name(f"PIT-36L_2026-UPO-test-{_REF}.xml").read_bytes() == _UPO.encode()
    assert wyczyszczone == [_KWOTA]
    assert watek.conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
    assert przycisk.isEnabled() and ekran._przycisk_edeklaracje_wyslij.isEnabled()

    ekran.panel_xml_pit36l.plik_uniewazniony.emit()
    assert not przycisk.isEnabled() and ekran._przycisk_edeklaracje_wyslij.isEnabled()


def test_plik_zmieniony_po_wygenerowaniu_blokuje_wysylke_z_przycisku_przy_pliku_xml(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, plik_xml
):
    """FC-2: skrót z panelu idzie do polecenia; plik wygenerowany ponownie poza
    panelem (inny skrót) nie jest wysyłany, a okno pokazuje powód i oddaje przyciski."""
    cfg, watek = watek_gotowy
    _formularz(monkeypatch, plik_xml)
    atrapa = Atrapa((301, "w trakcie"), [(200, "pobierz UPO", _UPO)])
    _bramka(monkeypatch, atrapa)
    komunikaty: list[str] = []
    monkeypatch.setattr(podatki_modul, "pokaz_blad_domenowy", lambda _r, wyjatek: komunikaty.append(str(wyjatek)))
    ekran = _ekran(qtbot, cfg, watek)
    przycisk = ekran._przycisk_wyslij_xml
    ekran.panel_xml_pit36l.plik_gotowy.emit(SimpleNamespace(rok=2026, sciezka=plik_xml, sha256="0" * 64))

    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        przycisk.click()
    qtbot.waitUntil(lambda: len(komunikaty) >= 1, timeout=5000)

    assert len(komunikaty) == 1 and "zmienił się od wygenerowania" in komunikaty[0]
    assert atrapa.zadania == []
    assert not list(plik_xml.parent.glob("PIT-36L_2026-UPO-*.xml"))
    assert przycisk.isEnabled() and ekran._przycisk_edeklaracje_wyslij.isEnabled()
    assert ekran._etykieta_edeklaracje.text() == NIE_JEST_ZLOZENIEM


def test_zmiana_sciezki_w_dialogu_wylacza_sprawdzenie_skrotu_z_panelu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, plik_xml, tmp_path
):
    """FC-2: skrót dotyczy pliku z panelu; inny plik wybrany w dialogu idzie bez niego."""
    cfg, watek = watek_gotowy
    inny = tmp_path / "inny.xml"
    inny.write_bytes(plik_xml.read_bytes())
    _formularz(monkeypatch, inny)
    ekran = _ekran(qtbot, cfg, watek)
    wywolania: list[dict] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *_a, **kw: wywolania.append(kw))
    ekran.panel_xml_pit36l.plik_gotowy.emit(SimpleNamespace(rok=2026, sciezka=plik_xml, sha256="0" * 64))

    ekran._przycisk_wyslij_xml.click()

    assert len(wywolania) == 1 and wywolania[0]["sha256"] is None


def test_wlaczenie_wysylki_nie_czyta_isenabled_przy_wylaczonym_przodku(qtbot, watek_gotowy, plik_xml):
    """FC-6: stan „wysyłka wolna” to flaga, nie `isEnabled` (fałsz też, gdy ekran jest wyłączony)."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    ekran.setEnabled(False)
    ekran.panel_xml_pit36l.plik_gotowy.emit(SimpleNamespace(rok=2026, sciezka=plik_xml, sha256="0" * 64))
    ekran.setEnabled(True)

    assert ekran._przycisk_wyslij_xml.isEnabled()
    ekran._wlacz_wysylke_edeklaracji(False)
    ekran.panel_xml_pit36l.plik_uniewazniony.emit()
    ekran.panel_xml_pit36l.plik_gotowy.emit(SimpleNamespace(rok=2026, sciezka=plik_xml, sha256="0" * 64))
    assert not ekran._przycisk_wyslij_xml.isEnabled()


def test_zwykly_przycisk_wola_dialog_bez_pliku_startowego(qtbot, watek_gotowy, monkeypatch, plik_xml):
    cfg, watek = watek_gotowy
    argumenty: list[dict] = []
    _formularz(monkeypatch, plik_xml, argumenty=argumenty)
    ekran = _ekran(qtbot, cfg, watek)
    # Formularz z atrapy przyjmuje od razu, więc zlecenie byłoby prawdziwe:
    # tu tylko budowa dialogu, bez wysyłki.
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *_a, **_kw: None)

    ekran._przycisk_edeklaracje_wyslij.click()

    assert argumenty[0]["plik_startowy"] is None
    assert argumenty[0]["katalog_startowy"] == plik_xml.parent


def test_odrzucenie_pokazuje_kod_i_opis(qtbot, watek_gotowy, pomost_zadan, monkeypatch, plik_xml):
    cfg, watek = watek_gotowy
    _formularz(monkeypatch, plik_xml)
    _bramka(monkeypatch, Atrapa((301, "w trakcie"), [(412, "Niezgodność danych autoryzujących", None)]))
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_EDEKLARACJE_WYSLIJ, timeout=10000):
        ekran._przycisk_edeklaracje_wyslij.click()

    tekst = ekran._etykieta_edeklaracje.text()
    assert "ODRZUCIŁA dokument: kod 412 — Niezgodność danych autoryzujących." in tekst
    assert not list(plik_xml.parent.glob("PIT-36L_2026-UPO-*.xml"))
    assert not ekran._przycisk_edeklaracje_status.isEnabled()


def test_dokument_w_toku_wlacza_sprawdzenie_statusu_ktore_odbiera_upo(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, plik_xml
):
    cfg, watek = watek_gotowy
    _formularz(monkeypatch, plik_xml)
    # 20 prób `requestUPO` przy wysyłce dostaje 301, potem bramka wydaje UPO.
    _bramka(
        monkeypatch,
        Atrapa((301, "w trakcie"), [(301, "w trakcie", None)] * 20 + [(200, "pobierz UPO", _UPO)]),
    )
    ekran = _ekran(qtbot, cfg, watek)

    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_EDEKLARACJE_WYSLIJ, timeout=10000):
        ekran._przycisk_edeklaracje_wyslij.click()
    assert f"Numer referencyjny: {_REF}." in ekran._etykieta_edeklaracje.text()
    assert ekran._przycisk_edeklaracje_status.isEnabled()

    with pomost_zadan.czekaj_na(qtbot, podatki_modul._POL_EDEKLARACJE_STATUS, timeout=10000):
        ekran._przycisk_edeklaracje_status.click()
    assert "Bramka testowa przyjęła dokument" in ekran._etykieta_edeklaracje.text()
    assert plik_xml.with_name(f"PIT-36L_2026-UPO-test-{_REF}.xml").read_bytes() == _UPO.encode()
    assert not ekran._przycisk_edeklaracje_status.isEnabled()


def test_blad_odpytywania_upo_zostawia_numer_do_sprawdzenia_statusu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, plik_xml
):
    """Bramka przyjmuje dokument, a `requestUPO` pada na sieci. Numer z wyjątku ma zostać w stanie
    „w toku”, żeby „Sprawdź status” działał. Bez poprawki przycisk zostaje wyłączony, a numer przepada."""
    cfg, watek = watek_gotowy
    _formularz(monkeypatch, plik_xml)
    przyjecie = Atrapa((301, "w trakcie"), [])

    def pada_przy_upo(request: httpx.Request) -> httpx.Response:
        if "requestUPO" in request.headers["SOAPAction"]:
            raise httpx.ConnectError("brak sieci")
        return przyjecie(request)

    _bramka(monkeypatch, pada_przy_upo)
    komunikaty: list[str] = []
    monkeypatch.setattr(podatki_modul, "pokaz_blad_domenowy", lambda _r, wyjatek: komunikaty.append(str(wyjatek)))
    ekran = _ekran(qtbot, cfg, watek)

    # Odpowiedź to błąd (`blad`), a `czekaj_na` czeka tylko na wynik, więc czekamy na komunikat.
    ekran._przycisk_edeklaracje_wyslij.click()
    qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=10000)

    assert len(komunikaty) == 1
    assert ekran._edeklaracje_w_toku is not None and ekran._edeklaracje_w_toku[0] == _REF
    assert ekran._przycisk_edeklaracje_status.isEnabled()


# --- sam dialog ---------------------------------------------------------


def test_dialog_z_plikiem_startowym_ma_go_w_polu_a_bez_niego_pole_jest_puste(qtbot, tmp_path):
    z_plikiem = WysylkaTestowaEDeklaracjiDialog(
        rok_zeznania=2026, rok_kwoty=2025, katalog_startowy=tmp_path, plik_startowy=tmp_path / "2026-pit36l.xml"
    )
    bez_pliku = WysylkaTestowaEDeklaracjiDialog(rok_zeznania=2026, rok_kwoty=2025, katalog_startowy=tmp_path)
    qtbot.addWidget(z_plikiem)
    qtbot.addWidget(bez_pliku)

    assert z_plikiem.sciezka_xml() == tmp_path / "2026-pit36l.xml"
    assert z_plikiem._pole_kwota.text() == ""
    assert bez_pliku._pole_plik.text() == ""


def test_dialog_kwota_pusta_maskowana_i_obowiazkowa(qtbot, monkeypatch, tmp_path):
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _r, _t, tekst: ostrzezenia.append(tekst))
    dialog = WysylkaTestowaEDeklaracjiDialog(rok_zeznania=2026, rok_kwoty=2025, katalog_startowy=tmp_path)
    qtbot.addWidget(dialog)

    assert dialog._pole_kwota.text() == ""
    assert dialog._pole_kwota.echoMode() == QLineEdit.EchoMode.Password
    assert "za rok 2025" in dialog.findChild(QLabel, "edeklaracje_podpowiedz_kwoty").text()
    assert dialog.findChild(QLabel, "edeklaracje_baner_test").text() == NIE_JEST_ZLOZENIEM

    dialog._pole_plik.setText(str(tmp_path / "z.xml"))
    dialog._przyjmij()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert ostrzezenia and "kwota przychodu" in ostrzezenia[-1]

    dialog._pole_kwota.setText("0")
    dialog._przyjmij()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert (dialog.sciezka_xml(), dialog.kwota_przychodu(), dialog.okres()) == (tmp_path / "z.xml", "0", "2026")
    dialog.wyczysc_kwote()
    assert dialog.kwota_przychodu() == ""


@pytest.mark.parametrize(
    ("pola", "oczekiwane"),
    [
        ({"blad_zadania": True, "status": 101, "status_opis": "Błąd serwera"},
         ["błąd komunikatu albo serwera (kod 101 — Błąd serwera); to nie jest odrzucenie dokumentu.",
          "Numer referencyjny: REF1. Sprawdź status przyciskiem „Sprawdź status w bramce testowej”."]),
        ({"upo_niedostepne": True, "status": 200, "status_opis": "pobierz UPO"},
         ["Przetwarzanie zakończone, ale UPO jeszcze niedostępne: kod 200 — pobierz UPO."]),
        ({"status": 300, "status_opis": "Wielokrotne wybory"},
         ["Bramka zwróciła status 300 — Wielokrotne wybory, którego program nie obsługuje."]),
        ({"w_trakcie": True, "status": 301, "status_opis": "w trakcie"},
         ["Dokument jest jeszcze przetwarzany: kod 301 — w trakcie."]),
        ({"przyjete": True, "status": 200, "blad_zapisu_upo": "brak miejsca"},
         ["Bramka testowa przyjęła dokument (numer referencyjny REF1), ale pliku UPO nie zapisano: brak miejsca."]),
    ],
)
def test_opis_wyniku_ma_osobny_tekst_dla_kazdego_stanu_jak_cli(pola, oczekiwane):
    baza = {
        "srodowisko": "test", "ref_id": "REF1", "status": 0, "status_opis": "", "przyjete": False,
        "odrzucone": False, "sciezka_upo": None, "odnotowano_zlozenie": False, **pola,
    }
    wynik = uslugi_edeklaracje.WynikWyslania(**baza)
    tekst = opis_wyniku(wynik, tryb_zdalny=False)

    for fragment in oczekiwane:
        assert fragment in tekst
    assert tekst.endswith(NIE_JEST_ZLOZENIEM)
    if not pola.get("w_trakcie"):
        assert "jeszcze przetwarzany" not in tekst
