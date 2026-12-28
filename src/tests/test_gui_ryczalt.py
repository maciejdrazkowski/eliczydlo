"""Ekran „Podatki > Ryczałt" okna: odczyt ewidencji roku przez wątek bazy
pokazuje wpisy z bazy. Dopisanie, korektę i JPK_EWP testy wykonują przyciskiem ekranu,
a usługi są te same co na stronie (`tests/web/test_web_ryczalt.py`)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QDialog, QMessageBox, QPushButton

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.gui.screens import ryczalt as ekran_ryczalt
from eliczydlo.gui.screens.ryczalt import (
    _POL_DODAJ,
    _POL_JPK,
    _POL_KORYGUJ,
    _POL_LISTA,
    _POL_PIT28_XML,
    _POL_ZALICZKA,
    _POL_ZDROWOTNA,
    EkranRyczalt,
    _KorektaDialog,
    _KwartalnaDialog,
    _MiesiacDialog,
    _OkresJpkDialog,
    _PitDialog,
    _PrzychodDialog,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import pit28_xml
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import XSD_DIR, kontekst_testowy, oznacz_podmiot, zasiej_zus_wlasciciela
from tests.test_uslugi_ryczalt import _dodaj, _zbuduj_baze
from tests.test_gui_pliki_zdalne import _plik_serwera, okno, otwarte  # noqa: F401 — fikstury okna zdalnego
from tests.test_uslugi_ryczalt_pit28_xml import _ADRES


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "baza_danych": "dane/test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    from eliczydlo.gui.watek_bazy import WatekBazy

    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def test_ekran_pokazuje_wpis_roku_z_bazy(qtbot, watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date.today(),
        kwota=Decimal("1000"),
        punkt="1",
        numer_dowodu="FV/2026/1",
        data_wpisu=date.today(),
        dzisiaj=date.today(),
    )
    conn.close()

    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranRyczalt(cfg, watek, stan)
    ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    assert ekran._tabela.item(0, 3).text() == "1"
    assert ekran._tabela.item(0, 4).text() == ""
    assert ekran._tabela.item(0, 5).text() == "17 %"
    assert ekran._tabela.item(0, 7).text() == "FV/2026/1"
    assert "Wpisów: 1" in ekran._suma.text()


def test_ekran_podaza_za_rokiem_z_naglowka(qtbot, watek_gotowy):
    """Zmiana miesiąca w nagłówku (`ustaw_okres`) i `odswiez` pokazują ewidencję tego roku.
    Wpis z 2026 nie jest widoczny przy roku 2027 i wraca po przełączeniu na 2026.
    Najpierw czeka na wynik roku 2027 (pusty), żeby późna odpowiedź nie nadpisała roku 2026."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 2),
        kwota=Decimal("1000"),
        punkt="1",
        numer_dowodu="FV/2026/1",
        data_wpisu=date(2026, 3, 2),
        dzisiaj=date(2026, 3, 2),
    )
    conn.close()

    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranRyczalt(cfg, watek, stan)
    ekran.ustaw_okres("2027-06")
    ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._suma.text().startswith("Wpisów: 0"), timeout=5000)
    assert ekran.tytul_karty.text() == "Ewidencja 2027"
    assert ekran._tabela.rowCount() == 0

    ekran.ustaw_okres("2026-06")
    ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    assert ekran.tytul_karty.text() == "Ewidencja 2026"
    assert ekran._tabela.item(0, 7).text() == "FV/2026/1"
    assert "Suma przychodów 2026: 1000,00." in ekran._suma.text()


def test_dialog_jpk_bierze_rok_z_naglowka(qtbot):
    """Rok okna to rok z nagłówka, nie rok systemowy: domyślny okres to 1 stycznia tego roku
    i koniec roku (albo dziś, gdy rok trwa). Dialog nie wywołuje `exec`, więc test go nie blokuje."""
    from PySide6.QtCore import QDate

    from eliczydlo.gui.screens.ryczalt import _OkresJpkDialog

    dialog = _OkresJpkDialog(2025)
    qtbot.addWidget(dialog)
    assert dialog._od.date() == QDate(2025, 1, 1)
    assert dialog._do.date() == QDate(2025, 12, 31)
    assert "2025" in dialog.windowTitle()
    assert dialog.pierwsze_zlozenie() is False


def test_komunikat_jpk_podaje_cel_zlozenia(tmp_path):
    """LOW 3: po zapisie pliku użytkownik widzi CelZlozenia, tak jak na stronie i w CLI."""
    from eliczydlo.gui.screens.ryczalt import tekst_jpk_zapisany
    from eliczydlo.uslugi.ryczalt import WynikJpkEwp

    wynik = WynikJpkEwp(
        sciezka=tmp_path / "JPK_EWP_2026-01-01_2026-12-31_cel1.xml",
        liczba_wierszy=2,
        suma=Decimal("1250.50"),
        sha256="0" * 64,
        cel_zlozenia=1,
    )
    tekst = tekst_jpk_zapisany(wynik, miejsce=str(wynik.sciezka))
    assert "CelZlozenia 1" in tekst
    assert "1250,50" in tekst
    assert "nie został wysłany" in tekst


def test_dialog_korekty_zwraca_nr_kwote_dowod_i_date_wpisu(qtbot):
    """LOW 3: `_KorektaDialog` oddaje nr wpisu bez spacji, kwotę jak wpisano, dowód i datę wpisu.
    Domyślnie wpis jest dzisiejszy (`data_wpisu` to None), a zaznaczenie pola daje podaną datę."""
    from PySide6.QtCore import QDate

    from eliczydlo.gui.screens.ryczalt import _KorektaDialog

    dialog = _KorektaDialog()
    qtbot.addWidget(dialog)
    dialog._nr.setText(" 12 ")
    dialog._kwota.setText("250,50")
    dialog._dowod.setText(" FV/K/1 ")
    assert dialog.nr() == "12"
    assert dialog.kwota() == "250,50"
    assert dialog.dowod() == "FV/K/1"
    assert dialog.data_wpisu() is None
    dialog._wpis_inny.setChecked(True)
    dialog._data_wpisu.setDate(QDate(2026, 3, 2))
    assert dialog.data_wpisu() == date(2026, 3, 2)


def test_dialog_przychodu_zwraca_punkt_z_odmowa_kwote_i_date_wpisu(qtbot):
    """LOW 3: punkt 1b, 4 i 8 są na liście wyboru (odmowa ma wyjść z usługi, nie z okna),
    a kwota i dowód wracają tak, jak wpisano."""
    from PySide6.QtCore import QDate

    from eliczydlo.gui.screens.ryczalt import _PrzychodDialog

    dialog = _PrzychodDialog()
    qtbot.addWidget(dialog)
    for punkt in ("1b", "4", "8"):
        assert dialog._punkt.findData(punkt) >= 0, punkt
    dialog._punkt.setCurrentIndex(dialog._punkt.findData("1b"))
    dialog._kwota.setText("1234,56")
    dialog._dowod.setText(" FV/2026/9 ")
    assert dialog.punkt() == "1b"
    assert dialog.kwota() == "1234,56"
    assert dialog.dowod() == "FV/2026/9"
    assert dialog.data_wpisu() is None
    dialog._wpis_inny.setChecked(True)
    dialog._data_wpisu.setDate(QDate(2026, 3, 2))
    assert dialog.data_wpisu() == date(2026, 3, 2)


def test_dialog_jpk_korekta_domyslnie_wylaczona_i_zwracana(qtbot):
    from eliczydlo.gui.screens.ryczalt import _OkresJpkDialog

    dialog = _OkresJpkDialog(2025)
    qtbot.addWidget(dialog)
    assert dialog.korekta() is False
    dialog._korekta.setChecked(True)
    assert dialog.korekta() is True


def test_przycisk_zeznania_pit28_xml_jest_obok_wydruku(qtbot, watek_gotowy):
    cfg, watek, _sciezka_bazy = watek_gotowy
    stan = StanAplikacji(srodowisko_domyslne="test")
    ekran = EkranRyczalt(cfg, watek, stan)
    assert ekran._przycisk_pit28.text() == "Wydruk PIT-28…"
    assert ekran._przycisk_pit28_xml.text() == "Zeznanie PIT-28 (XML)…"
    assert ekran._przycisk_pit28_xml.isEnabled()


def test_zeznanie_pit28_xml_z_okna_zapisuje_plik(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Zeznanie PIT-28 (XML) z okna idzie przez `zeznanie_pit28_ryczalt_xml` i zapisuje plik w `eksport`, który
    przechodzi schemat wzoru. Przychód 10 000 zł w pkt 2b, stawka 12 % (ta sama baza co w testach usługi)."""
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        zasiej_zus_wlasciciela(conn, rok=2026)
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, 2026, adres=_ADRES, malzonek=None)
    finally:
        conn.close()

    watek = WatekBazy(cfg, tmp_path / "test.db")
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        stan = StanAplikacji(srodowisko_domyslne="test")
        ekran = EkranRyczalt(cfg, watek, stan)
        qtbot.addWidget(ekran)
        monkeypatch.setattr(_PitDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
        monkeypatch.setattr(_PitDialog, "rok", lambda self: "2026")

        with pomost_zadan.czekaj_na(qtbot, _POL_PIT28_XML, timeout=10000):
            ekran._pit28_xml()
    finally:
        watek.zatrzymaj()
        watek.wait()

    plik = cfg.sciezka("eksport") / "2026-pit28.xml"
    assert plik.is_file()
    assert WalidatorXSD(XSD_DIR / pit28_xml.PLIK_XSD).waliduj(plik.read_bytes()).ok


# --- akcje ekranu (C122#8): wpis w bazie, dziennik, bajty pliku; C122#5: data nie jest zgadywana ---


@pytest.fixture
def ekran_z_baza(qtbot, tmp_path, pomost_zadan):
    """Ekran na lokalnej bazie z podmiotem i profilem ryczałtu od 1.01.2025 (`_zbuduj_baze`)."""
    cfg, conn = _zbuduj_baze(tmp_path)
    conn.close()
    watek = WatekBazy(cfg, tmp_path / "test.db")
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranRyczalt(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    yield cfg, watek, ekran
    watek.zatrzymaj()
    watek.wait()


def _komunikaty(monkeypatch: pytest.MonkeyPatch) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Komunikaty okna nie blokują testu: zbierane są (tytuł, tekst) w dwóch listach."""
    informacje: list[tuple[str, str]] = []
    ostrzezenia: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        staticmethod(lambda rodzic, tytul, tekst, *a, **k: informacje.append((tytul, tekst))),
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda rodzic, tytul, tekst, *a, **k: ostrzezenia.append((tytul, tekst))),
    )
    return informacje, ostrzezenia


def _dopisz_wpis(tmp_path: Path, **pola) -> int:
    conn = db.polacz(tmp_path / "test.db")
    try:
        return _dodaj(_cfg(tmp_path), conn, **pola).id
    finally:
        conn.close()


def _wiersze_roku(tmp_path: Path) -> tuple:
    conn = db.polacz(tmp_path / "test.db")
    try:
        return uslugi_ryczalt.ewidencja(conn, 2026).wiersze
    finally:
        conn.close()


def _dziennik(tmp_path: Path, operacja: str) -> int:
    conn = db.polacz(tmp_path / "test.db")
    try:
        return int(
            conn.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]
        )
    finally:
        conn.close()


def test_dopisz_przychod_z_okna_zapisuje_wpis_i_dziennik(qtbot, ekran_z_baza, tmp_path, pomost_zadan, monkeypatch):
    _cfg, _watek, ekran = ekran_z_baza
    informacje, ostrzezenia = _komunikaty(monkeypatch)

    def wypelnij(self) -> QDialog.DialogCode:
        self._data.setText("2026-03-02")
        self._kwota.setText("1234,56")
        self._dowod.setText("FV/2026/9")
        self._punkt.setCurrentIndex(self._punkt.findData("2b"))
        self._wpis_inny.setChecked(True)
        self._data_wpisu.setDate(QDate(2026, 3, 5))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_PrzychodDialog, "exec", wypelnij)
    with pomost_zadan.czekaj_na(qtbot, _POL_DODAJ, timeout=10000):
        ekran._przycisk_przychod.click()

    wiersze = _wiersze_roku(tmp_path)
    assert len(wiersze) == 1
    assert wiersze[0].kwota == Decimal("1234.56")
    assert wiersze[0].punkt == "2b"
    assert wiersze[0].numer_dowodu == "FV/2026/9"
    assert wiersze[0].data_uzyskania == date(2026, 3, 2)
    assert wiersze[0].data_wpisu == date(2026, 3, 5)
    assert _dziennik(tmp_path, "ryczalt_przychod_dodaj") == 1
    assert informacje[0][0] == "Zapisano przychód"
    assert ostrzezenia == []


def test_dopisz_przychod_bez_daty_odmawia_bez_wpisu(ekran_z_baza, tmp_path, monkeypatch):
    """C122#5: pole daty startuje puste, więc okno nie zapisuje wpisu z dzisiejszą datą."""
    _cfg, _watek, ekran = ekran_z_baza
    _informacje, ostrzezenia = _komunikaty(monkeypatch)

    def wypelnij(self) -> QDialog.DialogCode:
        self._kwota.setText("1234,56")
        self._dowod.setText("FV/2026/9")
        self._punkt.setCurrentIndex(self._punkt.findData("2b"))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_PrzychodDialog, "exec", wypelnij)
    ekran._przycisk_przychod.click()

    assert [tytul for tytul, _ in ostrzezenia] == ["Dopisz przychód"]
    assert _wiersze_roku(tmp_path) == ()


def _zaladuj_ewidencje(qtbot, pomost_zadan, ekran: EkranRyczalt) -> None:
    """Lista wpisów okna powstaje z odpowiedzi na `odswiez`: korekta ufa tylko numerom z tej listy."""
    with pomost_zadan.czekaj_na(qtbot, _POL_LISTA, timeout=10000):
        ekran.odswiez()


def _zgoda_na_potwierdzenie(monkeypatch: pytest.MonkeyPatch, odpowiedz: bool) -> list[tuple[str, str, str]]:
    """Podmienia pytanie nieodwracalne okna i zbiera (tytuł, podtytuł, skutki); `odpowiedz` to decyzja użytkownika."""
    pytania: list[tuple[str, str, str]] = []

    def _pytaj(_rodzic, tytul, podtytul="", skutki="", *_a, **_k) -> bool:
        pytania.append((tytul, podtytul, skutki))
        return odpowiedz

    monkeypatch.setattr(ekran_ryczalt, "potwierdz_nieodwracalne", _pytaj)
    return pytania


def test_skoryguj_z_okna_zapisuje_korekte_ze_znakiem_minus(ekran_z_baza, tmp_path, qtbot, pomost_zadan, monkeypatch):
    _cfg, _watek, ekran = ekran_z_baza
    informacje, _ostrzezenia = _komunikaty(monkeypatch)
    id_wpisu = _dopisz_wpis(tmp_path, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _zaladuj_ewidencje(qtbot, pomost_zadan, ekran)
    pytania = _zgoda_na_potwierdzenie(monkeypatch, odpowiedz=True)

    def wypelnij(self) -> QDialog.DialogCode:
        self._nr.setText(str(id_wpisu))
        self._kwota.setText("250,50")
        self._dowod.setText("KFV/1")
        self._data.setText("2026-03-01")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_KorektaDialog, "exec", wypelnij)
    with pomost_zadan.czekaj_na(qtbot, _POL_KORYGUJ, timeout=10000):
        ekran._przycisk_korekta.click()

    korekty = [w for w in _wiersze_roku(tmp_path) if w.korygowany_id == id_wpisu]
    assert len(korekty) == 1
    # Kwotę korekty wpisuje się dodatnią, program zapisuje ją ze znakiem minus: 10 000 zł - 250,50 zł.
    assert korekty[0].kwota == Decimal("-250.50")
    assert korekty[0].data_uzyskania == date(2026, 3, 1)
    assert _dziennik(tmp_path, "ryczalt_przychod_skoryguj") == 1
    assert informacje[0][0] == "Zapisano korektę"
    # Komunikat pokazuje kwotę korekty jako dodatnią wielkość (`-korekta.kwota`), jak we wpisie.
    assert "na kwotę 250,50." in informacje[0][1]
    assert len(pytania) == 1


def test_korekta_pokazuje_wpis_przed_zapisem_i_bez_zgody_nic_nie_zapisuje(
    ekran_z_baza, tmp_path, qtbot, pomost_zadan, monkeypatch
):
    """Korekta jest nieodwracalna, więc przed zapisem pytanie mówi, którego wpisu dotyczy: datę uzyskania, dowód,
    kwotę i stawkę. Ręcznie: wpis 1000,00 zł z dowodem FV/1 w punkcie 2b, czyli stawka 12 %. Odpowiedź Nie
    zostawia ewidencję bez nowego wiersza i nie wysyła korekty do usługi.
    MUTACJA: usuń `potwierdz_nieodwracalne` z `_skoryguj` — test czerwienieje."""
    _cfg, _watek, ekran = ekran_z_baza
    _informacje, ostrzezenia = _komunikaty(monkeypatch)
    id_wpisu = _dopisz_wpis(tmp_path, kwota="1000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _zaladuj_ewidencje(qtbot, pomost_zadan, ekran)
    pytania = _zgoda_na_potwierdzenie(monkeypatch, odpowiedz=False)
    zlecone: list[tuple] = []
    monkeypatch.setattr(polecenia, "skoryguj_przychod_ryczalt", lambda *a, **k: zlecone.append(a))

    def wypelnij(self) -> QDialog.DialogCode:
        self._nr.setText(str(id_wpisu))
        self._kwota.setText("250")
        self._dowod.setText("KFV/1")
        self._data.setText("2026-03-02")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_KorektaDialog, "exec", wypelnij)
    ekran._przycisk_korekta.click()

    assert len(pytania) == 1
    _tytul, _podtytul, skutki = pytania[0]
    assert _podtytul == "Korekta to nowy wiersz z kwotą ujemną. Wpis pierwotny zostaje bez zmian, a korekty nie da się cofnąć."
    assert "FV/1" in skutki and "1000,00" in skutki and "12 %" in skutki and "2026-03-01" in skutki
    # Odmowa ustawia stan synchronicznie: po „Nie” przycisk zostaje aktywny, a zlecenie nie wychodzi.
    assert ekran._przycisk_korekta.isEnabled()
    assert zlecone == []
    assert ostrzezenia == []
    assert len(_wiersze_roku(tmp_path)) == 1


def test_korekta_numeru_spoza_ewidencji_to_ostrzezenie_bez_pytania(
    ekran_z_baza, tmp_path, qtbot, pomost_zadan, monkeypatch
):
    """Numer, którego nie ma na liście okna (inny rok albo zły numer), odmawia przed pytaniem: nic nie zostaje zlecone.
    MUTACJA: usuń sprawdzenie `self._wpisy.get(nr)` w `_skoryguj` — pytanie pada, test czerwienieje."""
    _cfg, _watek, ekran = ekran_z_baza
    _informacje, ostrzezenia = _komunikaty(monkeypatch)
    _dopisz_wpis(tmp_path, kwota="1000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _zaladuj_ewidencje(qtbot, pomost_zadan, ekran)
    pytania = _zgoda_na_potwierdzenie(monkeypatch, odpowiedz=True)

    def wypelnij(self) -> QDialog.DialogCode:
        self._nr.setText("999")
        self._kwota.setText("250")
        self._dowod.setText("KFV/1")
        self._data.setText("2026-03-02")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_KorektaDialog, "exec", wypelnij)
    ekran._przycisk_korekta.click()

    assert pytania == []
    assert len(ostrzezenia) == 1 and "999" in ostrzezenia[0][1]
    assert len(_wiersze_roku(tmp_path)) == 1


def test_jpk_ewp_z_okna_zapisuje_plik_i_dziennik(ekran_z_baza, tmp_path, qtbot, pomost_zadan, monkeypatch):
    _cfg, _watek, ekran = ekran_z_baza
    informacje, _ostrzezenia = _komunikaty(monkeypatch)
    _dopisz_wpis(tmp_path, kwota="1000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))

    def wypelnij(self) -> QDialog.DialogCode:
        self._od.setDate(QDate(2026, 3, 1))
        self._do.setDate(QDate(2026, 3, 31))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_OkresJpkDialog, "exec", wypelnij)
    with pomost_zadan.czekaj_na(qtbot, _POL_JPK, timeout=20000):
        ekran._przycisk_jpk.click()

    pliki = list(tmp_path.rglob("JPK_EWP_*"))
    assert len(pliki) == 1
    # Plik to poprawny XML z korzeniem JPK; zawartość i sumę sprawdza test usługi.
    assert etree.fromstring(pliki[0].read_bytes()).tag.endswith("}JPK")
    assert _dziennik(tmp_path, "ryczalt_jpk_ewp_zapisz") == 1
    assert informacje[0][0] == "JPK_EWP(4) zapisany"
    assert str(pliki[0]) in informacje[0][1]


class _DzisiajDate(date):
    """Dzisiejsza data dla usługi JPK_EWP: `klienci.polecenia` bierze ją z `date.today()`, a rok 2026 musi być zakończony."""

    @classmethod
    def today(cls) -> _DzisiajDate:
        return cls(2027, 1, 10)


def _cel_zlozenia_w_pliku(sciezka: Path) -> str:
    return etree.fromstring(sciezka.read_bytes()).xpath("string(//*[local-name()='CelZlozenia'])")


def test_przycisk_jpk_wysyla_cel_zlozenia_z_zaznaczenia(ekran_z_baza, tmp_path, qtbot, pomost_zadan, monkeypatch):
    """R074#3: przycisk „JPK_EWP(4)…” otwiera dialog z rokiem z nagłówka, a zaznaczone „Pierwsze złożenie” i
    „Korekta” trafiają do usługi jako CelZlozenia 1 i 2 w pliku. Zamiana tych flag miejscami odmawia: korekta
    bez pierwszego pliku w dzienniku nie zapisuje pliku, więc drugi plik z CelZlozenia 2 by nie powstał."""
    _cfg, _watek, ekran = ekran_z_baza
    _informacje, _ostrzezenia = _komunikaty(monkeypatch)
    monkeypatch.setattr(polecenia, "date", _DzisiajDate)
    _dopisz_wpis(tmp_path, kwota="1000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    zaznaczenia = {"pierwsze": True, "korekta": False}
    roki_dialogu: list[int] = []

    def wypelnij(self) -> QDialog.DialogCode:
        roki_dialogu.append(self._od.date().year())
        self._od.setDate(QDate(2026, 1, 1))
        self._do.setDate(QDate(2026, 12, 31))
        self._pierwsze.setChecked(zaznaczenia["pierwsze"])
        self._korekta.setChecked(zaznaczenia["korekta"])
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_OkresJpkDialog, "exec", wypelnij)
    with pomost_zadan.czekaj_na(qtbot, _POL_JPK, timeout=20000):
        ekran._przycisk_jpk.click()
    pierwsze = list(tmp_path.rglob("JPK_EWP_*"))
    assert roki_dialogu == [2026]
    assert [_cel_zlozenia_w_pliku(p) for p in pierwsze] == ["1"]
    assert _dziennik(tmp_path, "ryczalt_jpk_ewp_zapisz") == 1

    zaznaczenia.update(pierwsze=False, korekta=True)
    with pomost_zadan.czekaj_na(qtbot, _POL_JPK, timeout=20000):
        ekran._przycisk_jpk.click()
    korekty = [p for p in tmp_path.rglob("JPK_EWP_*") if p not in pierwsze]
    assert [_cel_zlozenia_w_pliku(p) for p in korekty] == ["2"]
    assert _dziennik(tmp_path, "ryczalt_jpk_ewp_zapisz") == 2


def test_zaliczka_za_miesiac_z_okna_pokazuje_policzona_kwote(ekran_z_baza, tmp_path, qtbot, pomost_zadan, monkeypatch):
    """Marzec: 5 000 zł w pkt 2b (12 %), bez wpłat składki, więc bez odliczenia: 5 000 × 12 % = 600,00 zł."""
    _cfg, _watek, ekran = ekran_z_baza
    informacje, _ostrzezenia = _komunikaty(monkeypatch)
    _dopisz_wpis(tmp_path, kwota="5000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))

    def wypelnij(self) -> QDialog.DialogCode:
        self._miesiac.setText("2026-03")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_MiesiacDialog, "exec", wypelnij)
    with pomost_zadan.czekaj_na(qtbot, _POL_ZALICZKA, timeout=10000):
        ekran._zaliczka()

    assert informacje[0][0] == "Zaliczka ryczałtu"
    assert "zaliczka 600,00 zł." in informacje[0][1]


def test_skladka_zdrowotna_z_okna_podaje_przychod_narastajaco(ekran_z_baza, tmp_path, qtbot, pomost_zadan, monkeypatch):
    _cfg, _watek, ekran = ekran_z_baza
    informacje, _ostrzezenia = _komunikaty(monkeypatch)
    _dopisz_wpis(tmp_path, kwota="5000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))

    def wypelnij(self) -> QDialog.DialogCode:
        self._miesiac.setText("2026-03")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_MiesiacDialog, "exec", wypelnij)
    with pomost_zadan.czekaj_na(qtbot, _POL_ZDROWOTNA, timeout=10000):
        ekran._zdrowotna()

    assert informacje[0][0] == "Składka zdrowotna ryczałtu"
    assert informacje[0][1].startswith("Składka zdrowotna za 2026-03: ")
    assert "(przychody narastająco 5000,00 zł)." in informacje[0][1]


# --- C122#7: pliki wyniku w oknie zdalnym: pobranie przyciskiem i nazwa z dopiskiem „na serwerze” ---


def _obiekt(klasa: type, **pola: object) -> object:
    """Wynik o kształcie prawdziwej klasy bez budowania jej wnętrza (jak w `test_gui_pliki_wynikowe_zdalne`)."""
    obiekt = object.__new__(klasa)
    for nazwa, wartosc in pola.items():
        object.__setattr__(obiekt, nazwa, wartosc)
    return obiekt


def _pobierz_z_panelu(qtbot, otwarte: list[str], panel, plik: Path, tresc: bytes) -> None:
    assert not panel.isHidden()
    przycisk = panel.findChildren(QPushButton)[0]
    assert plik.name in przycisk.text()
    liczba = len(otwarte)
    przycisk.click()
    qtbot.waitUntil(lambda: len(otwarte) == liczba + 1, timeout=60000)
    assert Path(otwarte[-1]).read_bytes() == tresc


def test_jpk_i_zeznanie_z_okna_zdalnego_maja_pobranie_i_nazwe_na_serwerze(qtbot, okno, otwarte, monkeypatch):
    informacje, _ostrzezenia = _komunikaty(monkeypatch)
    ekran = EkranRyczalt(okno.cfg, okno.watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)

    jpk = _plik_serwera(okno, "2026", "eksport", "JPK_EWP_2026-03-01_2026-03-31_cel0.xml", tresc=b"<JPK>")
    ekran._wynik_gotowy(
        _POL_JPK,
        _obiekt(
            uslugi_ryczalt.WynikJpkEwp,
            sciezka=jpk,
            liczba_wierszy=1,
            suma=Decimal("1000.00"),
            sha256="0" * 64,
            cel_zlozenia=0,
        ),
    )
    assert "JPK_EWP_2026-03-01_2026-03-31_cel0.xml (na serwerze)" in informacje[-1][1]
    assert str(jpk) not in informacje[-1][1]
    _pobierz_z_panelu(qtbot, otwarte, ekran._panel_jpk, jpk, b"<JPK>")

    pit = _plik_serwera(okno, "2026", "eksport", "2026-pit28.xml", tresc=b"<PIT>")
    ekran._wynik_gotowy(
        _POL_PIT28_XML,
        _obiekt(
            uslugi_ryczalt.ZeznaniePit28Xml,
            rok=2026,
            sciezka=pit,
            ryczalt_nalezny=Decimal("1200"),
            zaliczki_wplacone=Decimal("600"),
            do_zaplaty=Decimal("600"),
            nadplata=Decimal("0"),
        ),
    )
    assert "2026-pit28.xml (na serwerze)" in informacje[-1][1]
    assert str(pit) not in informacje[-1][1]
    _pobierz_z_panelu(qtbot, otwarte, ekran._panel_pit28_xml, pit, b"<PIT>")


def test_dialogi_ryczaltu_startuja_z_miesiacem_ekranu(ekran_z_baza, monkeypatch):
    """Zaliczka i składka miesięczna startują z miesiącem nagłówka, a kwartalna ma kwartał tego miesiąca."""
    _cfg, _watek, ekran = ekran_z_baza
    ekran._okres_miesiaca = "2026-08"
    widziane: dict[str, object] = {}

    def przechwyc(nazwa: str):
        def exec_(self) -> QDialog.DialogCode:
            widziane[nazwa] = self
            return QDialog.DialogCode.Rejected

        return exec_

    monkeypatch.setattr(_MiesiacDialog, "exec", przechwyc("miesiac"))
    ekran._zaliczka()
    assert widziane["miesiac"]._miesiac.text() == "2026-08"

    monkeypatch.setattr(_KwartalnaDialog, "exec", przechwyc("kwartal"))
    ekran._zaliczka_kwartalna()
    assert widziane["kwartal"]._kwartal.currentData() == 3
