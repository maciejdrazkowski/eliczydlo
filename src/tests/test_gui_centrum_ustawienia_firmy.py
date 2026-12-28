"""Ekran „Centrum systemu > Ustawienia firmy".
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`."""

from __future__ import annotations

import hashlib

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import tomllib

from eliczydlo.bledy import WynikNierozstrzygniety
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens.centrum_ustawienia_firmy import EkranCentrumUstawieniaFirmy
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import urzedy as podatki_urzedy
from tests.conftest import NIP_TESTOWY

_TEKST_CONFIGU = (
    f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa Firma"\nregon = "123456789"\nforma_prawna = "jdg"\n'
    '[podatnik]\nimie = "Jan"\nnazwisko = "Testowy"\nemail = ""\n'
    '[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\nstatus_vat = "czynny"\n'
    '[sciezki]\neksport = "eksport"\nbaza_danych = "test.db"\n'
    '[ksef]\nsrodowisko_domyslne = "test"\n'
    "[baza]\nmigracja_przy_starcie = true\n"
    '[harmonogram]\nsystem = "schtasks"\n'
)


def _cfg(tmp_path, tekst: str = _TEKST_CONFIGU) -> Konfiguracja:
    """Config z pliku na dysku: ekran zapisuje ten plik, więc musi istnieć."""
    plik = tmp_path / "config.toml"
    plik.write_text(tekst, encoding="utf-8", newline="\n")
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe=tomllib.loads(tekst),
        sciezka_config=plik,
    )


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


def _odswiez(qtbot, pomost_zadan, ekran) -> None:
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()


def test_pola_puste_pokazuja_ze_nie_ustawiono_w_config(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)

    _odswiez(qtbot, pomost_zadan, ekran)

    assert ekran._pola["firma.nazwa"].text() == "Testowa Firma"
    # `firma.adres` puste w config.toml -> pole puste, placeholder mówi
    # wprost "Nie ustawiono w config.toml" (zasada programu, kontrakt
    # "Stan pusty") — NIGDY wartość zastępcza.
    assert ekran._pola["firma.adres"].text() == ""
    assert "Nie ustawiono" in ekran._pola["firma.adres"].placeholderText()


def test_nip_jest_tylko_do_odczytu_i_nie_ma_go_wsrod_zapisywanych_pol(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)

    assert "firma.nip" not in ekran._pola
    assert ekran._pole_nip.text() == NIP_TESTOWY
    assert ekran._pole_nip.isReadOnly()


def test_zapis_bez_zmian_nie_wysyla_polecenia(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Brak zmian -> `Zapisz zmiany` nie wysyła żadnego polecenia (nie ma
    czego zapisywać)."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)
    # `QMessageBox.information` (statyczna) jest łapana globalnie przez
    # `zapadka_okien_bledu`.

    _odswiez(qtbot, pomost_zadan, ekran)

    ekran._przycisk_zapisz.click()  # brak zmian -> tylko QMessageBox.information

    assert not any(
        id_zadania == "centrum_ustawienia_firmy_zapisz"
        for id_zadania, _ in pomost_zadan.wyniki
    )


def test_zmiana_danych_w_oknie_pokazuje_zdanie_z_uslugi(qtbot, tmp_path, pomost_zadan, _rejestr_podmiotow_pod_tmp, monkeypatch):
    """Zmiana z 03.03.2027, dziś 23.03.2027: termin 10.03.2027 minął, więc usluga mówi, co złożyć teraz.
    Okno ma pokazać to zdanie bez własnego tekstu. Przed poprawką okno pisało „jest w skrzynce pracy”
    z dniami liczonymi od dzisiaj, czyli kłamało po terminie."""
    from datetime import date

    from PySide6.QtWidgets import QMessageBox

    from eliczydlo.core import config as core_config
    from eliczydlo.gui.kontekst_powloki import KontekstPowloki
    from eliczydlo.uslugi import inicjacja
    from eliczydlo.uslugi import zmiana_danych_podmiotu as uslugi_zmiana
    from tests.conftest import kontekst_testowy

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "firma",
        kontekst=kontekst_testowy("zmiana danych w oknie: założenie podmiotu"),
        nip=NIP_TESTOWY,
        nazwa="Zmiana w oknie",
        data_rozpoczecia=date(2026, 7, 14),
        forma_prawna="jdg",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, wynik.sciezka_bazy)
    pomost_zadan.sledz(watek)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    komunikaty: list[str] = []
    monkeypatch.setattr(uslugi_zmiana, "_dzis", lambda: date(2027, 3, 23))
    monkeypatch.setattr(
        QMessageBox, "information", lambda _rodzic, _tytul, tekst, *a, **k: komunikaty.append(tekst)
    )
    try:
        ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._pole_dzien_zmiany.setText("2027-03-03")
        ekran._przycisk_zmiana.click()
        qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert komunikaty == [
        "Wpisano zmianę z 03.03.2027. Termin minął 10.03.2027, złóż wniosek o zmianę wpisu w CEIDG teraz."
    ]


@pytest.mark.parametrize(
    ("forma", "oczekiwany_dokument", "zakazany_dokument"),
    [("jdg", "wnioskiem o zmianę wpisu w CEIDG", "NIP-2"), ("sp_cywilna", "NIP-2", "CEIDG")],
)
def test_karta_zmiany_danych_nazywa_dokument_wlasciwy_dla_formy(
    qtbot, tmp_path, pomost_zadan, _rejestr_podmiotow_pod_tmp, forma, oczekiwany_dokument, zakazany_dokument
):
    """Karta objasnienia zmiany danych pokazuje spolce cywilnej zgloszenie NIP-2, a nie wniosek do CEIDG.
    JDG dostaje dotychczasowy tekst. Przed poprawka karta byla ta sama dla obu form (CEIDG)."""
    from datetime import date

    from eliczydlo.core import config as core_config
    from eliczydlo.gui.kontekst_powloki import KontekstPowloki
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import kontekst_testowy

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / f"firma-{forma}",
        kontekst=kontekst_testowy(f"karta zmiany danych: zalozenie {forma}"),
        nip=NIP_TESTOWY,
        nazwa=f"Karta {forma}",
        data_rozpoczecia=date(2026, 7, 14),
        forma_prawna=forma,
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, wynik.sciezka_bazy)
    pomost_zadan.sledz(watek)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
        qtbot.addWidget(ekran)
        tekst = ekran._napis_zmiany.text()
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert oczekiwany_dokument in tekst
    assert zakazany_dokument not in tekst


def test_odswiez_pokazuje_plik_zmieniony_poza_programem(qtbot, watek_gotowy, pomost_zadan):
    """Ekran otwarty, plik zmieniony w edytorze: Odśwież pokazuje nową wartość i skrót z tej samej treści,
    więc zapis z odświeżonego formularza przechodzi zamiast kasować cudzą zmianę."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)

    tresc = cfg.plik_config.read_text(encoding="utf-8").replace(
        'nazwa = "Testowa Firma"', 'nazwa = "Zmieniona z zewnątrz"'
    )
    cfg.plik_config.write_text(tresc, encoding="utf-8", newline="\n")

    _odswiez(qtbot, pomost_zadan, ekran)
    assert ekran._pola["firma.nazwa"].text() == "Zmieniona z zewnątrz"
    assert ekran._dane_biezace.skrot_configu == hashlib.sha256(cfg.plik_config.read_bytes()).hexdigest()


def test_zapis_adresu_zapisuje_plik_i_prosi_o_przeladowanie_z_komunikatem(
    qtbot, watek_gotowy, pomost_zadan
):
    """Zapis w oknie idzie przez tę samą usługę co CLI i strona: plik `config.toml` dostaje nowy adres, a ekran
    prosi okno o przeładowanie configu z komunikatem „Zapisano: …” nazywającym pole. Okno przełącza ekran po
    końcu kolejki, więc komunikat niesie sam ekran."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)

    ekran._pola["firma.adres"].setText("ul. Testowa 1, 00-001 Warszawa")

    with qtbot.waitSignal(ekran.przeladowanie_zadane, timeout=5000) as sygnal:
        with pomost_zadan.czekaj_na(qtbot, "centrum_ustawienia_firmy_zapisz", timeout=5000):
            ekran._przycisk_zapisz.click()

    assert sygnal.args == ["centrum_ustawienia_firmy", "Zapisano: adres siedziby."]
    tekst = cfg.plik_config.read_text(encoding="utf-8")
    assert 'adres = "ul. Testowa 1, 00-001 Warszawa"' in tekst
    assert "[firma]" in tekst


def test_wynik_nierozstrzygniety_przy_zapisie_nie_pisze_zapisano(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Zapis danych firmy przez łącze kończy się `WynikNierozstrzygniety` (zapis wysłany, odpowiedzi brak).
    Ekran nie może napisać „Zapisano”, tylko mówi, że wynik jest nieznany, i prosi okno o świeżą kopię."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    przed = cfg.plik_config.read_bytes()

    def brak_odpowiedzi(*_args, **_kwargs):
        raise WynikNierozstrzygniety("Zapis wysłany, odpowiedzi brak.", command_id="c-1", podmiot=NIP_TESTOWY, nazwa="Testowa Firma")

    monkeypatch.setattr(polecenia, "zapisz_ustawienia_firmy", brak_odpowiedzi)
    ekran._pola["firma.adres"].setText("ul. Testowa 1, 00-001 Warszawa")

    with qtbot.waitSignal(ekran.przeladowanie_zadane, timeout=5000) as sygnal:
        with pomost_zadan.czekaj_na_blad(qtbot, "centrum_ustawienia_firmy_zapisz"):
            ekran._przycisk_zapisz.click()

    cel, komunikat = sygnal.args
    assert cel == "centrum_ustawienia_firmy"
    assert "nieznany" in komunikat
    assert "Zapisano" not in komunikat
    assert cfg.plik_config.read_bytes() == przed


# --- kod urzędu skarbowego: lista wyboru zamiast wpisywania ---


def test_kod_urzedu_to_lista_z_wykazu(qtbot, watek_gotowy):
    """Pole kodu urzędu to QComboBox z pełnego wykazu XSD plus opcja pusta,
    a nie pole wolnotekstowe (MUTACJA-DOWOD: wycięcie opcji pustej z
    `_zbuduj_combo_kodu_urzedu` zmienia liczbę pozycji o jedną)."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)
    combo = ekran._combo_kodu_urzedu
    assert combo.count() == len(podatki_urzedy.WYKAZ) + 1
    assert str(combo.itemData(0)) == ""
    assert combo.itemText(0) == "Nie ustawiono w config.toml"
    assert combo.findData("0202") >= 0
    assert combo.currentIndex() == 0


def _ekran_z_kodem_w_configu(qtbot, tmp_path, pomost_zadan, kod: str):
    tekst = _TEKST_CONFIGU + f'[jpk]\nkod_urzedu_skarbowego = "{kod}"\n'
    cfg = _cfg(tmp_path, tekst)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)
    return cfg, watek, ekran


def test_kod_urzedu_z_configu_pojawia_sie_na_liscie(qtbot, tmp_path, pomost_zadan):
    """Kod ustawiony w config.toml jest WYBRANY na liście po odświeżeniu —
    ekran pokazuje stan configu, nie pierwszą opcję listy."""
    _cfg_pom, watek, ekran = _ekran_z_kodem_w_configu(qtbot, tmp_path, pomost_zadan, "0202")
    try:
        _odswiez(qtbot, pomost_zadan, ekran)
        assert ekran._kod_urzedu_nowa() == "0202"
        assert ekran._zmiany() == ()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_kod_urzedu_spoza_wykazu_pokazany_z_adnotacja_a_zapis_przechodzi(
    qtbot, tmp_path, pomost_zadan
):
    """Kod podstawiony ręcznie do config.toml, którego wykaz nie zna:
    ekran pokazuje go UCZCIWIE z adnotacją „kod spoza wykazu", wybór
    właściwego kodu buduje ZmianaUstawienia, a zapis PRZECHODZI (usługa
    odmawia tylko kodów SPOZA wykazu; 0202 jest w pliku MF)."""
    _cfg_pom, watek, ekran = _ekran_z_kodem_w_configu(qtbot, tmp_path, pomost_zadan, "9999")
    try:
        _odswiez(qtbot, pomost_zadan, ekran)

        combo = ekran._combo_kodu_urzedu
        assert combo.itemText(combo.currentIndex()).endswith("kod spoza wykazu")
        assert combo.currentData() == "9999"

        ekran._combo_kodu_urzedu.setCurrentIndex(combo.findData("0202"))
        zmiany = ekran._zmiany()
        assert len(zmiany) == 1
        assert zmiany[0].klucz == "jpk.kod_urzedu_skarbowego"
        assert zmiany[0].na_wartosc == "0202"

        with qtbot.waitSignal(ekran.przeladowanie_zadane, timeout=5000):
            with pomost_zadan.czekaj_na(qtbot, "centrum_ustawienia_firmy_zapisz", timeout=5000):
                ekran._przycisk_zapisz.click()
        assert 'kod_urzedu_skarbowego = "0202"' in _cfg_pom.plik_config.read_text(encoding="utf-8")
    finally:
        watek.zatrzymaj()
        watek.wait()



@pytest.mark.parametrize(
    ("forma", "oczekiwany_opis"),
    [
        ("jdg", "Zmiana danych w CEIDG i NIP-8 z dnia 2027-03-03."),
        ("sp_cywilna", "Zmiana danych w NIP-2 z dnia 2027-03-03."),
    ],
)
def test_zadanie_zmiany_danych_w_oknie_nazywa_dokument_formy(
    qtbot, tmp_path, pomost_zadan, _rejestr_podmiotow_pod_tmp, monkeypatch, forma, oczekiwany_opis
):
    """Zadanie zmiany danych w oknie nazywa dokument tej formy: JDG CEIDG i NIP-8, spółka cywilna NIP-2.
    Przed poprawką opis był stały i mówił o CEIDG dla każdej formy."""
    from datetime import date

    from eliczydlo.core import config as core_config
    from eliczydlo.gui.kontekst_powloki import KontekstPowloki
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import kontekst_testowy

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / f"zadanie-{forma}",
        kontekst=kontekst_testowy(f"zadanie zmiany danych: zalozenie {forma}"),
        nip=NIP_TESTOWY,
        nazwa=f"Zadanie {forma}",
        data_rozpoczecia=date(2026, 7, 14),
        forma_prawna=forma,
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, wynik.sciezka_bazy)
    pomost_zadan.sledz(watek)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
        qtbot.addWidget(ekran)
        wyslane: list[object] = []
        monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(k.get("opis")))
        ekran._pole_dzien_zmiany.setText("2027-03-03")
        ekran._przycisk_zmiana.click()
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert wyslane == [oczekiwany_opis]
