"""Ekran „VAT-UE” w oknie: stan okresu z tego samego adaptera co strona."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test okna VAT-UE wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.config import Konfiguracja  # noqa: E402
from eliczydlo.gui.kontekst_powloki import KontekstPowloki  # noqa: E402
from eliczydlo.gui.screens.vat_ue import (  # noqa: E402
    _POL_DOWOD,
    _POL_IMPORT,
    _POL_KOREKTA_NABYCIA,
    _POL_LISTA_CALL_OFF,
    _POL_ODLICZENIE,
    _POL_ODNOTUJ_CALL_OFF,
    _POL_OPIS_DOWODU,
    _POL_OPIS_NABYCIA,
    _POL_POZYCJE,
    _POL_STAN,
    _POL_STAWKA,
    _POL_USUN_NABYCIE,
    _POL_WNT,
    _POL_WYCOFANIE_DOWODU,
    EkranVatUe,
)
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.podatki import profil as podatki_profil  # noqa: E402
from eliczydlo.rejestr_vat import nabycie  # noqa: E402
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, oznacz_profil_vat  # noqa: E402
from tests.test_rejestr_vat_nabycie_towarow import _faktura  # noqa: E402
from tests.udawane_lacze_zdalne import WatekZdalnyTestowy  # noqa: E402


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
            "backup": {"zrzuty_katalog_lokalny": "dane/backup", "cele": []},
        },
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


@pytest.fixture
def watek_zdalny(qtbot, tmp_path, pomost_zadan):
    """Okno połączone z serwerem testowym: zapisy VAT-UE idą łączem, a nie przez `WatekBazy`."""
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    conn_setup.close()

    watek = WatekZdalnyTestowy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    watek.router_bledow.ustaw_domyslnego(lambda _id, _wyjatek: None)
    with qtbot.waitSignal(watek.gotowy, timeout=60000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait(30000)


def test_ustaw_okres_wpisuje_miesiac_bez_odczytu_a_odswiez_czyta(qtbot, watek_gotowy, monkeypatch):
    """Miesiąc z nagłówka wchodzi do pola i nic nie czyta; stan zleca dopiero `odswiez`."""
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    wyslane: list[tuple[object, ...]] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))

    ekran.ustaw_okres("2026-10")

    assert ekran._okres.text() == "2026-10"
    assert wyslane == []

    ekran.odswiez()
    assert len(wyslane) == 1
    assert wyslane[0][3] == "2026-10"


def test_stan_okresu_bez_informacji_pokazuje_pusty_wynik_z_adaptera(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._okres.setText("2026-09")
    with pomost_zadan.czekaj_na(qtbot, _POL_STAN, timeout=5000):
        ekran.pokaz_stan()

    assert ekran._tabela.rowCount() == 0
    assert "nie wygenerowano jeszcze informacji" in ekran._wynik.toPlainText()


def test_wnt_z_formularza_okna_zapisuje_wiersz(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    pola = ekran._wnt.pola
    for nazwa, tekst in (
        ("dowod", "DE-FV/2026/9"),
        ("dostawca", "Muster GmbH"),
        ("kraj", "DE"),
        ("nr_vat", "DE123456789"),
        ("data_dostawy", "2026-09-10"),
        ("data_wystawienia", "2026-09-10"),
        ("waluta", "EUR"),
        ("kwota", "1000"),
        ("kurs", "4,30"),
        ("tabela", "173/A/NBP/2026"),
    ):
        pola[nazwa].setText(tekst)
    ekran._wnt.stawka.setCurrentText("23")
    ekran._wnt.odliczenie.setCurrentIndex(1)  # pełne
    ekran._wnt.srodek.setCurrentIndex(2)  # nie

    with pomost_zadan.czekaj_na(qtbot, _POL_WNT, timeout=5000):
        ekran.zapisz_wnt()

    # 1000 EUR x 4,30 = 4300,00 zł; 23 % = 989,00 zł.
    assert "podstawa 4300.00 zł, VAT 989.00 zł" in ekran._wynik.toPlainText()
    assert "do odliczenia 989.00 zł (K_43)" in ekran._wynik.toPlainText()
    # Id nabycia z wiersza w bazie: karty Wycofaj i Usuń nabycie biorą go z tego komunikatu.
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        (id_nabycia,) = conn.execute(
            "SELECT id FROM rejestr_vat_nabycie_towarow ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    assert f"Id nabycia: {id_nabycia}." in ekran._wynik.toPlainText()
    assert ekran._przycisk_wnt.isEnabled(), "zapis nie może zostawić ekranu zajętego"


def test_wnt_z_formularza_okna_pokazuje_prawo_do_odliczenia_i_zmienia_je(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    pola = ekran._wnt.pola
    for nazwa, tekst in (
        ("dowod", "DE-FV/2026/9"),
        ("dostawca", "Muster GmbH"),
        ("kraj", "DE"),
        ("nr_vat", "DE123456789"),
        ("data_dostawy", "2026-09-10"),
        ("data_wystawienia", "2026-09-10"),
        ("waluta", "EUR"),
        ("kwota", "1000"),
        ("kurs", "4,30"),
        ("tabela", "173/A/NBP/2026"),
    ):
        pola[nazwa].setText(tekst)
    # Wybór „brak prawa” (art. 88): pozycja 4 listy, bo pierwsza to „wybierz prawo”.
    ekran._wnt.stawka.setCurrentText("23")
    ekran._wnt.odliczenie.setCurrentIndex(4)
    ekran._wnt.srodek.setCurrentIndex(2)  # nie

    with pomost_zadan.czekaj_na(qtbot, _POL_WNT, timeout=5000):
        ekran.zapisz_wnt()

    assert "bez prawa do odliczenia, K_43 pusty" in ekran._wynik.toPlainText()

    ekran._odliczenie_nabycia.pola["nabycie"].setText("1")
    ekran._odliczenie_nabycia.odliczenie.setCurrentIndex(1)  # pełne
    ekran._odliczenie_nabycia.srodek.setCurrentIndex(2)  # nie
    with pomost_zadan.czekaj_na(qtbot, _POL_ODLICZENIE, timeout=5000):
        ekran.ustaw_odliczenie()

    assert "Prawo do odliczenia zapisane." in ekran._wynik.toPlainText()
    assert ekran._przycisk_odliczenie.isEnabled(), "zapis nie może zostawić ekranu zajętego"


def test_stawka_krajowa_bez_numeru_faktury_nie_idzie_do_bazy(qtbot, watek_gotowy):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran.zapisz_stawke_krajowa()

    assert "Podaj numer id faktury sprzedaży" in ekran._wynik.toPlainText()
    assert ekran._przycisk_stawka.isEnabled()


def test_wycofanie_nabycia_i_dowodu_wylaczone_w_trakcie_pracy(qtbot, watek_gotowy):
    """Drugie kliknięcie „Wycofaj” w trakcie pracy kończyłoby się odmową, która zastąpiłaby ostrzeżenie
    o korekcie. Oba przyciski wyłączają się razem z resztą ekranu i wracają po zakończeniu pracy."""
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._ustaw_zajety(True)
    assert not ekran._przycisk_wycofanie_nabycia.isEnabled()
    assert not ekran._przycisk_wycofanie_dowodu.isEnabled()

    ekran._ustaw_zajety(False)
    assert ekran._przycisk_wycofanie_nabycia.isEnabled()
    assert ekran._przycisk_wycofanie_dowodu.isEnabled()


def test_pozycje_wywozu_z_okna_pokazuja_id_nazwe_i_netto(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Przycisk „Pokaż pozycje faktury” idzie przez `pozycje_wywozu_ue` i pokazuje id, nazwę i netto każdej pozycji."""
    cfg, watek = watek_gotowy
    faktura_id = _faktura_w_bazie(
        tmp_path / "test.db", nr=1, kod="US", pozycje=(("0 EX", "1000.00"), ("0 EX", "500.00"))
    )
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._stawka_krajowa.pola["faktura"].setText(str(faktura_id))
    with pomost_zadan.czekaj_na(qtbot, _POL_POZYCJE, timeout=5000):
        ekran.pokaz_pozycje_wywozu()

    tekst = ekran._wynik.toPlainText()
    assert "| Dostawa | netto 1000.00 PLN | brak stawki" in tekst
    assert "| Dostawa | netto 500.00 PLN | brak stawki" in tekst


def _faktura_w_bazie(sciezka_bazy, *, nr: int, kod: str, pozycje) -> int:
    """Faktura sprzedaży zasilająca rejestr VAT, tak jak w produkcji. Okno pracuje na tej samej bazie."""
    conn = db.polacz(sciezka_bazy)
    try:
        oznacz_podmiot(conn)
        return _faktura(conn, nr, data="2026-09-15", kod=kod, pozycje=pozycje)
    finally:
        conn.close()


def _wiersze(sciezka_bazy, zapytanie: str) -> list[tuple[object, ...]]:
    conn = db.polacz(sciezka_bazy)
    try:
        return [tuple(w) for w in conn.execute(zapytanie).fetchall()]
    finally:
        conn.close()


def test_import_z_okna_zapisuje_wiersz_nabycia(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Import towarów z okna idzie przez `zapisz_import_ue` do rejestru VAT: jeden wiersz IMP z podstawą i VAT."""
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    pola = ekran._import.pola
    for nazwa, tekst in (
        ("dowod", "23PL123456789012ABC"),
        ("dostawca", "Shenzhen Parts Ltd"),
        ("data_dopuszczenia", "2026-09-05"),
        ("kwota", "4300"),
    ):
        pola[nazwa].setText(tekst)
    ekran._import.stawka.setCurrentIndex(ekran._import.stawka.findText("23"))
    ekran._import.odliczenie.setCurrentIndex(ekran._import.odliczenie.findData("pelne"))
    ekran._import.srodek.setCurrentIndex(2)  # nie

    with pomost_zadan.czekaj_na(qtbot, _POL_IMPORT, timeout=5000):
        ekran.zapisz_import()

    # Podstawa 4300,00 zł z dokumentu celnego (K_25 i K_42); 23 % z 4300 = 989,00 zł (VAT, K_26 i K_43).
    assert "podstawa 4300.00 zł, VAT 989.00 zł" in ekran._wynik.toPlainText()
    conn_id = db.polacz(cfg.sciezka("baza_danych"))
    try:
        (id_importu,) = conn_id.execute(
            "SELECT id FROM rejestr_vat_nabycie_towarow ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn_id.close()
    assert f"Id nabycia: {id_importu}." in ekran._wynik.toPlainText()
    assert _wiersze(
        tmp_path / "test.db",
        "SELECT rodzaj, dowod, netto_pln, podatek_pln, stawka_vat FROM rejestr_vat_nabycie_towarow",
    ) == [("IMP", "23PL123456789012ABC", "4300.00", "989.00", "23")]


def test_dowod_wywozu_z_okna_zapisuje_wiersz(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Dowód wywozu z okna idzie przez `zapisz_dowod_wdt_ue` i zostaje przy fakturze eksportu, z rodzajem EKS."""
    cfg, watek = watek_gotowy
    faktura_id = _faktura_w_bazie(tmp_path / "test.db", nr=1, kod="US", pozycje=(("0 EX", "2000.00"),))
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._dowod.pola["faktura"].setText(str(faktura_id))
    ekran._dowod.pola["data_otrzymania"].setText("2026-12-01")
    ekran._dowod.pola["dokument"].setText("MRN 26PL1")
    ekran._dowod.rodzaj.setCurrentIndex(ekran._dowod.rodzaj.findText("EKS"))

    with pomost_zadan.czekaj_na(qtbot, _POL_DOWOD, timeout=5000):
        ekran.zapisz_dowod()

    assert "Dowód wywozu zapisany" in ekran._wynik.toPlainText()
    assert _wiersze(
        tmp_path / "test.db",
        "SELECT faktura_sprzedazy_id, rodzaj, data_otrzymania, dokument FROM dowod_wdt_eksportu",
    ) == [(faktura_id, "EKS", "2026-12-01", "MRN 26PL1")]


def test_stawka_krajowa_z_okna_zapisuje_wiersz(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Stawka krajowa z okna idzie przez `zapisz_stawke_krajowa_ue`: wiersz niesie stawkę wybraną w oknie, nie domyślną 23."""
    cfg, watek = watek_gotowy
    faktura_id = _faktura_w_bazie(tmp_path / "test.db", nr=1, kod="DE", pozycje=(("0 WDT", "1000.00"),))
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._stawka_krajowa.pola["faktura"].setText(str(faktura_id))
    ekran._stawka_krajowa.stawka.setCurrentIndex(ekran._stawka_krajowa.stawka.findText("8"))
    ekran._cena_stawki.setCurrentIndex(ekran._cena_stawki.findText("netto"))

    with pomost_zadan.czekaj_na(qtbot, _POL_STAWKA, timeout=5000):
        ekran.zapisz_stawke_krajowa()

    assert "Stawka krajowa zapisana" in ekran._wynik.toPlainText()
    assert _wiersze(
        tmp_path / "test.db",
        "SELECT p.faktura_id, s.stawka_vat FROM stawka_krajowa_pozycji s "
        "JOIN pozycja_faktury_sprzedazy p ON p.id = s.pozycja_faktury_id",
    ) == [(faktura_id, "8")]


def _wnt_w_bazie(sciezka_bazy) -> int:
    """WNT 1000 EUR po 4,30 = 4300,00 zł netto, VAT 23 % = 989,00 zł, zapisany przez usługę tak jak w produkcji."""
    conn = db.polacz(sciezka_bazy)
    try:
        oznacz_podmiot(conn)
        wynik = nabycie.zapisz_wnt(
            conn,
            dowod="DE-FV/2026/9",
            nazwa_dostawcy="Muster GmbH",
            kraj_dostawcy="DE",
            nr_vat_dostawcy="DE123456789",
            data_dostawy=date(2026, 9, 10),
            data_wystawienia=date(2026, 9, 10),
            waluta="EUR",
            kwota=Decimal("1000"),
            stawka_vat="23",
            prawo_do_odliczenia="pelne",
            kurs=Decimal("4.30"),
            tabela_nbp="173/A/NBP/2026",
        )
        return wynik.id
    finally:
        conn.close()


def _zatwierdz_pytanie(monkeypatch, odpowiedz: QMessageBox.StandardButton) -> list[str]:
    """Zastępuje dialog potwierdzenia odpowiedzią `odpowiedz` i zwraca listę treści pytań.

    Zapadka testów domyślnie zwraca `No` (bezpiecznik), więc „Tak” trzeba podstawić jawnie."""
    pytania: list[str] = []

    def atrapa(_okno, _tytul, tresc, *_reszta, **_kw):
        pytania.append(tresc)
        return odpowiedz

    monkeypatch.setattr("eliczydlo.gui.screens.vat_ue.QMessageBox.question", atrapa)
    return pytania


def test_kasowanie_nabycia_nie_zmienia_nic(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    """Okno pyta przed skasowaniem nabycia. „Nie” zostawia wiersz i dziennik bez zmian."""
    cfg, watek = watek_gotowy
    nabycie_id = _wnt_w_bazie(tmp_path / "test.db")
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    pytania = _zatwierdz_pytanie(monkeypatch, QMessageBox.StandardButton.No)

    ekran._usun_nabycie.pola["nabycie"].setText(str(nabycie_id))
    ekran._przycisk_usun_nabycie.click()
    qtbot.waitUntil(lambda: ekran._przycisk_usun_nabycie.isEnabled(), timeout=5000)

    assert len(pytania) == 1
    assert "DE-FV/2026/9" in pytania[0] and "Muster GmbH" in pytania[0] and "4300.00 zł" in pytania[0]
    assert ekran._wynik.toPlainText() == "Nic nie zmieniono."
    assert _wiersze(tmp_path / "test.db", "SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow") == [(1,)]
    assert _wiersze(tmp_path / "test.db", "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_nabycie_usuniete'") == [(0,)]


def test_kasowanie_nabycia_tak_usuwa_wiersz_po_pytaniu(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    """„Tak” kasuje dokładnie to nabycie, które okno opisało w pytaniu."""
    cfg, watek = watek_gotowy
    nabycie_id = _wnt_w_bazie(tmp_path / "test.db")
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    pytania = _zatwierdz_pytanie(monkeypatch, QMessageBox.StandardButton.Yes)

    ekran._usun_nabycie.pola["nabycie"].setText(str(nabycie_id))
    with pomost_zadan.czekaj_na(qtbot, _POL_OPIS_NABYCIA, _POL_USUN_NABYCIE, timeout=5000):
        ekran._przycisk_usun_nabycie.click()

    assert len(pytania) == 1
    assert "DE-FV/2026/9" in pytania[0] and "Muster GmbH" in pytania[0] and "4300.00 zł" in pytania[0]
    assert _wiersze(tmp_path / "test.db", "SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow") == [(0,)]


def test_wycofanie_dowodu_nie_zmienia_nic(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    """Wycofanie dowodu WDT pyta z numerem faktury, nabywcą i netto. „Nie” nie wycofuje dowodu."""
    cfg, watek = watek_gotowy
    faktura_id = _faktura_w_bazie(tmp_path / "test.db", nr=1, kod="DE", pozycje=(("0 WDT", "1000.00"),))
    _dowod_wdt_w_bazie(tmp_path / "test.db", faktura_id)
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    pytania = _zatwierdz_pytanie(monkeypatch, QMessageBox.StandardButton.No)

    ekran._wycofanie_dowodu.pola["faktura"].setText(str(faktura_id))
    ekran._wycofanie_dowodu.pola["uzasadnienie"].setText("CMR z innej dostawy")
    ekran._przycisk_wycofanie_dowodu.click()
    qtbot.waitUntil(lambda: ekran._przycisk_wycofanie_dowodu.isEnabled(), timeout=5000)

    assert len(pytania) == 1
    assert f"id={faktura_id}" in pytania[0] and "1000.00" in pytania[0]
    assert _wiersze(tmp_path / "test.db", "SELECT wycofane_dnia FROM dowod_wdt_eksportu") == [(None,)]


def _dowod_wdt_w_bazie(sciezka_bazy, faktura_id: int) -> None:
    """Dowód WDT z 10.10.2026 dla faktury, zapisany przez usługę tak jak w produkcji."""
    conn = db.polacz(sciezka_bazy)
    try:
        nabycie.zapisz_dowod(
            conn,
            faktura_sprzedazy_id=faktura_id,
            rodzaj="WDT",
            data_otrzymania=date(2026, 10, 10),
            dokument="CMR 1/2026",
        )
    finally:
        conn.close()


def _wypelnij_wnt(ekran: EkranVatUe) -> None:
    """Formularz WNT z okna: 1000 EUR po 4,30 zł, stawka 23 %, prawo pełne, bez środka trwałego."""
    for nazwa, tekst in (
        ("dowod", "DE-FV/2026/9"),
        ("dostawca", "Muster GmbH"),
        ("kraj", "DE"),
        ("nr_vat", "DE123456789"),
        ("data_dostawy", "2026-09-10"),
        ("data_wystawienia", "2026-09-10"),
        ("waluta", "EUR"),
        ("kwota", "1000"),
        ("kurs", "4,30"),
        ("tabela", "173/A/NBP/2026"),
    ):
        ekran._wnt.pola[nazwa].setText(tekst)
    ekran._wnt.stawka.setCurrentText("23")
    ekran._wnt.odliczenie.setCurrentIndex(1)  # pełne
    ekran._wnt.srodek.setCurrentIndex(2)  # nie


def test_przycisk_call_off_pyta_z_lista_nie_zapisuje_a_tak_zapisuje(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """„Odnotuj korektę call-off” pokazuje w pytaniu pozycje z rejestru i jej kod. „Nie” nie zmienia wiersza CO ani
    dziennika. „Tak” zapisuje pozycje do złożonej informacji i wpis w dzienniku. Sprawdzane są wiersze w bazie."""
    from tests.test_vat_ue import _zlozona_vat_ue_potem_zmiana_call_off

    cfg, watek = watek_gotowy
    # Generowanie informacji wymaga formy prawnej i danych podatnika (JDG) w configu; fikstura okna ich nie ustawia,
    # więc ustawia je tylko ten test. Dane fikcyjne.
    cfg_z_forma = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            **cfg.dane_surowe,
            "firma": {**cfg.dane_surowe["firma"], "forma_prawna": "jdg"},
            "sciezki": {**cfg.dane_surowe["sciezki"], "biezace": "biezace"},
            "podatnik": {**cfg.dane_surowe["podatnik"], "data_urodzenia": date(1990, 1, 1)},
        },
    )
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    try:
        oznacz_podmiot(conn)
        _zlozona_vat_ue_potem_zmiana_call_off(cfg_z_forma, conn, z_wdt=False)
        conn.commit()
    finally:
        conn.close()

    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._okres.setText("2026-09")

    pytania = _zatwierdz_pytanie(monkeypatch, QMessageBox.StandardButton.No)
    with pomost_zadan.czekaj_na(qtbot, _POL_LISTA_CALL_OFF, timeout=10000):
        ekran._przycisk_call_off.click()
    qtbot.waitUntil(lambda: ekran._przycisk_call_off.isEnabled(), timeout=5000)

    assert len(pytania) == 1
    assert "- DE 987654321 (wysyłka): doszła" in pytania[0]
    assert ekran._wynik.toPlainText() == "Nic nie zmieniono."
    assert _wiersze(sciezka_bazy, "SELECT COUNT(*) FROM vat_ue_informacja_pozycja WHERE grupa = 'CO'") == [(0,)]
    assert _wiersze(
        sciezka_bazy,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'vat_ue_call_off_odnotowana'",
    ) == [(0,)]

    pytania = _zatwierdz_pytanie(monkeypatch, QMessageBox.StandardButton.Yes)
    with pomost_zadan.czekaj_na(qtbot, _POL_LISTA_CALL_OFF, _POL_ODNOTUJ_CALL_OFF, timeout=10000):
        ekran._przycisk_call_off.click()
    qtbot.waitUntil(lambda: ekran._przycisk_call_off.isEnabled(), timeout=5000)

    assert len(pytania) == 1
    assert "- DE 987654321 (wysyłka): doszła" in pytania[0]
    assert ekran._wynik.toPlainText().startswith("Odnotowano korektę call-off. Zmienione pozycje: 1.")
    assert _wiersze(
        sciezka_bazy,
        "SELECT p.kraj, p.nr_vat, p.flaga FROM vat_ue_informacja_pozycja AS p "
        "JOIN vat_ue_informacja AS i ON i.id = p.informacja_id WHERE i.rodzaj = 'VAT-UE' AND p.grupa = 'CO'",
    ) == [("DE", "987654321", 1)]
    assert _wiersze(
        sciezka_bazy,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'vat_ue_call_off_odnotowana'",
    ) == [(1,)]


def _wywolania_lacza(watek) -> list[tuple[str, bool]]:
    """Polecenia, które łącze zdalne dostało, z flagą potwierdzenia każdego z nich."""
    return [(wywolanie[1], wywolanie[4]) for wywolanie in watek.lacze.wywolania]


def test_zdalnie_kasowanie_nabycia_tak_usuwa_nabycie_na_serwerze(
    qtbot, tmp_path, watek_zdalny, pomost_zadan, monkeypatch
):
    """W oknie zdalnym „Tak” zleca `usun_nabycie_ue` z potwierdzeniem. Bez niego łącze odmawia
    `okno.brak_potwierdzenia` i nic nie idzie na serwer, więc skutek musi być w bazie serwera."""
    cfg, watek = watek_zdalny
    nabycie_id = _wnt_w_bazie(tmp_path / "test.db")
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    pytania = _zatwierdz_pytanie(monkeypatch, QMessageBox.StandardButton.Yes)

    ekran._usun_nabycie.pola["nabycie"].setText(str(nabycie_id))
    with pomost_zadan.czekaj_na(qtbot, _POL_OPIS_NABYCIA, _POL_USUN_NABYCIE, timeout=10000):
        ekran._przycisk_usun_nabycie.click()

    assert len(pytania) == 1
    assert ("usun_nabycie_ue", True) in _wywolania_lacza(watek)
    assert ekran._wynik.toPlainText().startswith("Nabycie usunięte z okresu")
    assert _wiersze(tmp_path / "test.db", "SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow") == [(0,)]
    assert _wiersze(
        tmp_path / "test.db",
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_nabycie_usuniete'",
    ) == [(1,)]


def test_zdalnie_kasowanie_nabycia_nie_nic_nie_wysyla(qtbot, tmp_path, watek_zdalny, pomost_zadan, monkeypatch):
    """„Nie” w pytaniu nie zleca `usun_nabycie_ue` ani łączem, ani na serwer: wiersz zostaje."""
    cfg, watek = watek_zdalny
    nabycie_id = _wnt_w_bazie(tmp_path / "test.db")
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    pytania = _zatwierdz_pytanie(monkeypatch, QMessageBox.StandardButton.No)

    ekran._usun_nabycie.pola["nabycie"].setText(str(nabycie_id))
    with pomost_zadan.czekaj_na(qtbot, _POL_OPIS_NABYCIA, timeout=10000):
        ekran._przycisk_usun_nabycie.click()
    qtbot.waitUntil(lambda: ekran._przycisk_usun_nabycie.isEnabled(), timeout=5000)

    assert len(pytania) == 1
    assert ekran._wynik.toPlainText() == "Nic nie zmieniono."
    assert "usun_nabycie_ue" not in [nazwa for nazwa, _ in _wywolania_lacza(watek)]
    assert _wiersze(tmp_path / "test.db", "SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow") == [(1,)]


def test_zdalnie_wycofanie_dowodu_tak_wycofuje_dowod_na_serwerze(
    qtbot, tmp_path, watek_zdalny, pomost_zadan, monkeypatch
):
    """W oknie zdalnym „Tak” zleca `wycofaj_dowod_ue` z potwierdzeniem, a dowód na serwerze dostaje datę wycofania."""
    cfg, watek = watek_zdalny
    faktura_id = _faktura_w_bazie(tmp_path / "test.db", nr=1, kod="DE", pozycje=(("0 WDT", "1000.00"),))
    _dowod_wdt_w_bazie(tmp_path / "test.db", faktura_id)
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    pytania = _zatwierdz_pytanie(monkeypatch, QMessageBox.StandardButton.Yes)

    ekran._wycofanie_dowodu.pola["faktura"].setText(str(faktura_id))
    ekran._wycofanie_dowodu.pola["uzasadnienie"].setText("CMR z innej dostawy")
    with pomost_zadan.czekaj_na(qtbot, _POL_OPIS_DOWODU, _POL_WYCOFANIE_DOWODU, timeout=10000):
        ekran._przycisk_wycofanie_dowodu.click()

    assert len(pytania) == 1
    assert ("wycofaj_dowod_ue", True) in _wywolania_lacza(watek)
    assert _wiersze(tmp_path / "test.db", "SELECT wycofane_dnia IS NOT NULL FROM dowod_wdt_eksportu") == [(1,)]


def test_zdalnie_wycofanie_dowodu_nie_nic_nie_wysyla(qtbot, tmp_path, watek_zdalny, pomost_zadan, monkeypatch):
    """„Nie” w pytaniu nie zleca `wycofaj_dowod_ue` ani łączem, ani na serwer: dowód zostaje aktywny."""
    cfg, watek = watek_zdalny
    faktura_id = _faktura_w_bazie(tmp_path / "test.db", nr=1, kod="DE", pozycje=(("0 WDT", "1000.00"),))
    _dowod_wdt_w_bazie(tmp_path / "test.db", faktura_id)
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    pytania = _zatwierdz_pytanie(monkeypatch, QMessageBox.StandardButton.No)

    ekran._wycofanie_dowodu.pola["faktura"].setText(str(faktura_id))
    ekran._wycofanie_dowodu.pola["uzasadnienie"].setText("CMR z innej dostawy")
    with pomost_zadan.czekaj_na(qtbot, _POL_OPIS_DOWODU, timeout=10000):
        ekran._przycisk_wycofanie_dowodu.click()
    qtbot.waitUntil(lambda: ekran._przycisk_wycofanie_dowodu.isEnabled(), timeout=5000)

    assert len(pytania) == 1
    assert ekran._wynik.toPlainText() == "Nic nie zmieniono."
    assert "wycofaj_dowod_ue" not in [nazwa for nazwa, _ in _wywolania_lacza(watek)]
    assert _wiersze(tmp_path / "test.db", "SELECT wycofane_dnia FROM dowod_wdt_eksportu") == [(None,)]


def test_potwierdzenie_korekty_jpk_zdejmuje_sie_po_zapisie_wnt(qtbot, watek_gotowy, pomost_zadan):
    """„Potwierdzam korektę JPK” czyści się po udanym zapisie, żeby następny wpis nie dziedziczył zgody."""
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    _wypelnij_wnt(ekran)
    ekran._wnt.potwierdzenie.setChecked(True)

    with pomost_zadan.czekaj_na(qtbot, _POL_WNT, timeout=5000):
        ekran.zapisz_wnt()

    assert "WNT zapisany w okresie" in ekran._wynik.toPlainText()
    assert not ekran._wnt.potwierdzenie.isChecked()


def test_potwierdzenie_korekty_jpk_zdejmuje_sie_po_zapisie_importu(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    pola = ekran._import.pola
    for nazwa, tekst in (
        ("dowod", "23PL123456789012ABC"),
        ("dostawca", "Shenzhen Parts Ltd"),
        ("data_dopuszczenia", "2026-09-05"),
        ("kwota", "4300"),
    ):
        pola[nazwa].setText(tekst)
    ekran._import.stawka.setCurrentIndex(ekran._import.stawka.findText("23"))
    ekran._import.odliczenie.setCurrentIndex(ekran._import.odliczenie.findData("pelne"))
    ekran._import.srodek.setCurrentIndex(2)  # nie
    ekran._import.potwierdzenie.setChecked(True)

    with pomost_zadan.czekaj_na(qtbot, _POL_IMPORT, timeout=5000):
        ekran.zapisz_import()

    assert "Import zapisany w okresie" in ekran._wynik.toPlainText()
    assert not ekran._import.potwierdzenie.isChecked()


def test_potwierdzenie_korekty_jpk_zdejmuje_sie_po_zapisie_korekty(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    nabycie_id = _wnt_w_bazie(tmp_path / "test.db")
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    pola = ekran._korekta_nabycia.pola
    pola["nabycie"].setText(str(nabycie_id))
    pola["dowod"].setText("DE-KOR/2026/9")
    pola["data"].setText("2026-09-20")
    pola["kwota"].setText("100")
    ekran._korekta_nabycia.przyczyna.setCurrentIndex(ekran._korekta_nabycia.przyczyna.findData("tak"))
    ekran._korekta_nabycia.potwierdzenie.setChecked(True)

    with pomost_zadan.czekaj_na(qtbot, _POL_KOREKTA_NABYCIA, timeout=5000):
        ekran.zapisz_korekte_nabycia()

    assert "Korekta zapisana w okresie" in ekran._wynik.toPlainText()
    assert not ekran._korekta_nabycia.potwierdzenie.isChecked()


def _wyzeruj_prawo_w_bazie(sciezka_bazy) -> None:
    """Nabycie zapisane bez prawa do odliczenia (kolumny NULL, jak po migracji 0206), żeby zmiana prawa było czym zmienić."""
    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute("UPDATE rejestr_vat_nabycie_towarow SET prawo_do_odliczenia = NULL, vat_do_odliczenia_pln = NULL")
        conn.commit()
    finally:
        conn.close()


def test_wnt_z_okna_zapisuje_date_zaplaty_i_czysci_pole(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Data zapłaty z formularza WNT trafia do kolumny `data_zaplaty` wiersza. Po udanym zapisie pole jest puste."""
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    _wypelnij_wnt(ekran)
    ekran._wnt.pola["data_zaplaty"].setText("2026-09-30")

    with pomost_zadan.czekaj_na(qtbot, _POL_WNT, timeout=5000):
        ekran.zapisz_wnt()

    assert _wiersze(tmp_path / "test.db", "SELECT dowod, data_zaplaty FROM rejestr_vat_nabycie_towarow") == [
        ("DE-FV/2026/9", "2026-09-30")
    ]
    assert ekran._wnt.pola["data_zaplaty"].text() == ""


def test_wnt_z_okna_bez_daty_zapisuje_null(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Puste pole daty zapłaty to brak daty: kolumna dostaje NULL, a wiersz i tak powstaje."""
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    _wypelnij_wnt(ekran)

    with pomost_zadan.czekaj_na(qtbot, _POL_WNT, timeout=5000):
        ekran.zapisz_wnt()

    assert _wiersze(tmp_path / "test.db", "SELECT dowod, data_zaplaty FROM rejestr_vat_nabycie_towarow") == [
        ("DE-FV/2026/9", None)
    ]


def test_import_z_okna_zapisuje_date_zaplaty(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Import towarów z datą zapłaty w formularzu zapisuje ją w kolumnie `data_zaplaty` wiersza IMP."""
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    pola = ekran._import.pola
    for nazwa, tekst in (
        ("dowod", "23PL123456789012ABC"),
        ("dostawca", "Shenzhen Parts Ltd"),
        ("data_dopuszczenia", "2026-09-05"),
        ("kwota", "4300"),
        ("data_zaplaty", "2026-09-30"),
    ):
        pola[nazwa].setText(tekst)
    ekran._import.stawka.setCurrentIndex(ekran._import.stawka.findText("23"))
    ekran._import.odliczenie.setCurrentIndex(ekran._import.odliczenie.findData("pelne"))
    ekran._import.srodek.setCurrentIndex(2)  # nie

    with pomost_zadan.czekaj_na(qtbot, _POL_IMPORT, timeout=5000):
        ekran.zapisz_import()

    assert _wiersze(tmp_path / "test.db", "SELECT rodzaj, data_zaplaty FROM rejestr_vat_nabycie_towarow") == [
        ("IMP", "2026-09-30")
    ]
    assert ekran._import.pola["data_zaplaty"].text() == ""


def test_zmiana_prawa_z_okna_dopisuje_date_zaplaty(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Zmiana prawa do odliczenia z datą zapłaty dopisuje ją do nabycia zapisanego bez prawa do odliczenia."""
    cfg, watek = watek_gotowy
    _wnt_w_bazie(tmp_path / "test.db")
    _wyzeruj_prawo_w_bazie(tmp_path / "test.db")
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    odliczenie = ekran._odliczenie_nabycia
    odliczenie.pola["nabycie"].setText("1")
    odliczenie.odliczenie.setCurrentIndex(odliczenie.odliczenie.findData("pelne"))
    odliczenie.srodek.setCurrentIndex(2)  # nie
    odliczenie.pola["data_zaplaty"].setText("2026-09-30")

    with pomost_zadan.czekaj_na(qtbot, _POL_ODLICZENIE, timeout=5000):
        ekran.ustaw_odliczenie()

    assert _wiersze(
        tmp_path / "test.db", "SELECT prawo_do_odliczenia, data_zaplaty FROM rejestr_vat_nabycie_towarow"
    ) == [("pelne", "2026-09-30")]
    assert odliczenie.pola["data_zaplaty"].text() == ""


def test_zmiana_firmy_czysci_date_zaplaty_we_wszystkich_formularzach(qtbot, watek_gotowy):
    """Data zapłaty należy do jednego podmiotu: po zmianie firmy nie zostaje w żadnym z trzech formularzy."""
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    formularze = (ekran._wnt, ekran._import, ekran._odliczenie_nabycia)
    for formularz in formularze:
        formularz.pola["data_zaplaty"].setText("2026-09-30")

    ekran._podmiot_zmieniony("inny-podmiot")

    assert [formularz.pola["data_zaplaty"].text() for formularz in formularze] == ["", "", ""]


def test_pole_daty_zaplaty_ma_podpowiedz_i_dymek_z_warunkiem_kasowym(qtbot, watek_gotowy):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    for formularz in (ekran._wnt, ekran._import, ekran._odliczenie_nabycia):
        pole = formularz.pola["data_zaplaty"]
        assert pole.placeholderText() == "RRRR-MM-DD"
        assert "kwartale obowiązku albo wcześniej" in pole.toolTip()


def test_wnt_na_metodzie_kasowej_bez_daty_i_z_data_w_pozniejszym_kwartale_zostawia_pola(
    qtbot, tmp_path, watek_gotowy, pomost_zadan
):
    """Odmowa WNT na metodzie kasowej: najpierw bez daty zapłaty, potem z datą w późniejszym kwartale (WNT z 10.09.2026,
    zapłata 20.10.2026). Po każdej odmowie pola zostają wypełnione, z datą zapłaty włącznie, zasłona się zdejmuje
    i żaden wiersz nie powstaje."""
    cfg, watek = watek_gotowy
    conn = db.polacz(tmp_path / "test.db")
    try:
        oznacz_podmiot(conn)
        oznacz_profil_vat(conn, czestotliwosc_jpk="kwartalna")
        (profil_id,) = conn.execute("SELECT id FROM profil_podatkowy ORDER BY id").fetchone()
        podatki_profil.ustaw_metode_kasowa(conn, profil_id=profil_id, metoda_kasowa=True)
        conn.commit()
    finally:
        conn.close()
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)
    _wypelnij_wnt(ekran)

    with pomost_zadan.czekaj_na_blad(qtbot, _POL_WNT):
        ekran.zapisz_wnt()

    assert "Nie wpisuję tego zakupu" in ekran._wynik.toPlainText()
    assert ekran._wnt.pola["dowod"].text() == "DE-FV/2026/9"
    assert ekran._zajetosc.isHidden()
    assert _wiersze(tmp_path / "test.db", "SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow") == [(0,)]

    ekran._wnt.pola["data_zaplaty"].setText("2026-10-20")
    with pomost_zadan.czekaj_na_blad(qtbot, _POL_WNT):
        ekran.zapisz_wnt()

    assert "w późniejszym kwartale" in ekran._wynik.toPlainText()
    assert ekran._wnt.pola["dowod"].text() == "DE-FV/2026/9"
    assert ekran._wnt.pola["data_zaplaty"].text() == "2026-10-20"
    assert ekran._zajetosc.isHidden()
    assert _wiersze(tmp_path / "test.db", "SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow") == [(0,)]
