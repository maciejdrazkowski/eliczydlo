"""Okno: ekran „Czynności cywilnoprawne (PCC)”. Przycisk woła tę samą usługę co strona i CLI,
więc test sprawdza SKUTEK w bazie (wiersz czynności i wpis w dzienniku), a nie stan widżetu.
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

from PySide6.QtCore import QDate

from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import pcc
from eliczydlo.gui.screens import czynnosci_cywilnoprawne as ekran_modul
from eliczydlo.gui.screens.czynnosci_cywilnoprawne import EkranCzynnosciCywilnoprawne
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import czynnosci_cywilnoprawne as uslugi_czynnosci
from tests.conftest import NIP_TESTOWY


def _cfg(tmp_path, forma: str = "jdg") -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "regon": "123456789", "forma_prawna": forma},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy", "email": ""},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14), "status_vat": "czynny"},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def watek(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    conn.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _liczba_czynnosci(sciezka) -> int:
    conn = db.polacz(sciezka)
    try:
        return conn.execute("SELECT COUNT(*) FROM czynnosc_cywilnoprawna").fetchone()[0]
    finally:
        conn.close()


def _wiersze(sciezka) -> list[tuple]:
    conn = db.polacz(sciezka)
    try:
        return conn.execute(
            "SELECT rodzaj, data, wartosc_grosze, pozyczkodawca FROM czynnosc_cywilnoprawna ORDER BY id"
        ).fetchall()
    finally:
        conn.close()


def _wpisy(sciezka) -> int:
    conn = db.polacz(sciezka)
    try:
        return len([w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA])
    finally:
        conn.close()


def test_zakup_z_ekranu_zapisuje_czynnosc_i_wpis_w_dzienniku(qtbot, watek):
    cfg, watek_, sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    ekran._data.setDate(QDate(2027, 3, 10))
    ekran._wartosc.setText("3500")

    ekran._zapisz()

    qtbot.waitUntil(lambda: _liczba_czynnosci(sciezka) == 1, timeout=5000)
    # Wiersz ma rodzaj, datę i kwotę z pól ekranu; pożyczkodawcy zakup nie ma.
    # Ręcznie: 3500,00 zł = 350000 groszy.
    assert _wiersze(sciezka) == [("zakup_od_osoby_prywatnej", "2027-03-10", 350000, None)]
    assert _wpisy(sciezka) == 1


def test_pozyczka_od_wspolnika_z_ekranu_zapisuje_wiersz_z_kwota_i_pozyczkodawca(qtbot, tmp_path, pomost_zadan):
    """Udany zapis pożyczki od wspólnika z okna: rodzaj, data, kwota i pożyczkodawca z pól ekranu.
    Wspólnik jest tylko w spółce cywilnej, więc watek budowany jest na konfiguracji spółki.
    Ręcznie: 20000,00 zł = 2000000 groszy."""
    cfg = _cfg(tmp_path, "sp_cywilna")
    sciezka = tmp_path / "test.db"
    conn = db.polacz(sciezka)
    db.migruj(conn)
    conn.close()
    watek_ = WatekBazy(cfg, sciezka)
    pomost_zadan.sledz(watek_)
    with qtbot.waitSignal(watek_.gotowy, timeout=5000):
        watek_.start()
    try:
        ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
        qtbot.addWidget(ekran)
        ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("pozyczka_zaciagnieta"))
        ekran._pozyczkodawca.setCurrentIndex(ekran._pozyczkodawca.findData(pcc.POZYCZKODAWCA_WSPOLNIK))
        ekran._data.setDate(QDate(2027, 3, 10))
        ekran._wartosc.setText("20000")

        ekran._zapisz()

        qtbot.waitUntil(lambda: _liczba_czynnosci(sciezka) == 1, timeout=5000)
        assert _wiersze(sciezka) == [
            ("pozyczka_zaciagnieta", "2027-03-10", 2000000, pcc.POZYCZKODAWCA_WSPOLNIK)
        ]
    finally:
        watek_.zatrzymaj()
        watek_.wait()


def test_pozyczka_od_i_grupy_z_ekranu_to_odmowa_bez_wpisu(qtbot, watek, monkeypatch):
    cfg, watek_, sciezka = watek
    bledy = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(wyjatek))
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("pozyczka_zaciagnieta"))
    ekran._pozyczkodawca.setCurrentIndex(ekran._pozyczkodawca.findData("i_grupa"))
    ekran._data.setDate(QDate(2027, 3, 10))
    ekran._wartosc.setText("20000")

    ekran._zapisz()

    qtbot.waitUntil(lambda: len(bledy) == 1, timeout=5000)
    assert "I grupy" in str(bledy[0])
    assert _liczba_czynnosci(sciezka) == 0


@pytest.mark.parametrize(
    ("forma", "oczekiwane"),
    [("jdg", ["inny", "i_grupa"]), ("sp_cywilna", ["inny", "i_grupa", "wspolnik"])],
)
def test_wspolnik_jest_w_wyborze_tylko_przy_spolce_cywilnej(qtbot, watek, tmp_path, forma, oczekiwane):
    _cfg_, watek_, _sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(_cfg(tmp_path, forma), watek_)
    qtbot.addWidget(ekran)

    kody = [ekran._pozyczkodawca.itemData(indeks) for indeks in range(ekran._pozyczkodawca.count())]
    assert kody == ["", *oczekiwane]


def test_pole_pozyczkodawcy_jest_zablokowane_poza_pozyczka_zaciagnieta(qtbot, watek):
    cfg, watek_, _sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)

    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    assert not ekran._pozyczkodawca.isEnabled()

    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("pozyczka_zaciagnieta"))
    assert ekran._pozyczkodawca.isEnabled()


def test_lista_okna_nazywa_pozyczke_od_wspolnika_w_mianowniku(qtbot, watek):
    """Lista w oknie pokazuje pożyczkę od wspólnika jej własną nazwą, w mianowniku. Gdyby okno wróciło
    do `RODZAJE`, ta pożyczka wyglądałaby jak pożyczka JDG, a testy usługi, CLI i strony by tego nie złapały."""
    cfg, watek_, _sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    od_wspolnika = uslugi_czynnosci.Czynnosc(
        id=1, rodzaj=pcc.POZYCZKA_ZACIAGNIETA, data=date(2027, 3, 10), wartosc=Decimal("1000"),
        pozyczkodawca=pcc.POZYCZKODAWCA_WSPOLNIK, podatek_zl=5, termin=date(2027, 3, 24),
    )

    ekran._pokaz_stan((od_wspolnika,))

    assert ekran._wynik.toPlainText() == (
        "10.03.2027: pożyczka od wspólnika (zmiana umowy spółki), wartość 1000,00 zł, PCC 5 zł"
    )


def test_wycofanie_z_okna_usuwa_wybrana_czynnosc_i_zostawia_slad(qtbot, watek, monkeypatch):
    """Wybór numeru z listy okna i potwierdzenie w dialogu: skutek to wiersz usunięty i wpis w dzienniku."""
    cfg, watek_, sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    ekran._data.setDate(QDate(2027, 3, 10))
    ekran._wartosc.setText("3500")
    ekran._zapisz()
    qtbot.waitUntil(lambda: _liczba_czynnosci(sciezka) == 1, timeout=5000)
    qtbot.waitUntil(ekran._przycisk_wycofaj.isEnabled, timeout=5000)

    monkeypatch.setattr(
        ekran_modul.QMessageBox, "question", lambda *_a, **_k: ekran_modul.QMessageBox.StandardButton.Yes
    )
    ekran._wybor_wycofania.setCurrentIndex(0)
    ekran._wycofaj()

    qtbot.waitUntil(lambda: _liczba_czynnosci(sciezka) == 0, timeout=5000)
    conn = db.polacz(sciezka)
    try:
        wycofania = [w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_czynnosci.OPERACJA_WYCOFANIA]
    finally:
        conn.close()
    assert len(wycofania) == 1


def test_wycofanie_bez_zgody_w_dialogu_nie_rusza_wiersza(qtbot, watek, monkeypatch):
    cfg, watek_, sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    ekran._data.setDate(QDate(2027, 3, 10))
    ekran._wartosc.setText("3500")
    ekran._zapisz()
    qtbot.waitUntil(lambda: _liczba_czynnosci(sciezka) == 1, timeout=5000)
    qtbot.waitUntil(ekran._przycisk_wycofaj.isEnabled, timeout=5000)

    monkeypatch.setattr(
        ekran_modul.QMessageBox, "question", lambda *_a, **_k: ekran_modul.QMessageBox.StandardButton.No
    )
    ekran._wybor_wycofania.setCurrentIndex(0)
    ekran._wycofaj()

    assert _liczba_czynnosci(sciezka) == 1


def test_przycisk_wycofania_wylaczony_bez_czynnosci(qtbot, watek):
    cfg, watek_, sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)

    ekran._pokaz_stan(())

    assert not ekran._przycisk_wycofaj.isEnabled()


def test_swieze_okno_nie_podstawia_dzisiejszej_daty_i_zapis_bez_niej_odmawia(qtbot, watek, monkeypatch):
    """Data czynności startuje pusta. Zapis bez wybranej daty to odmowa z komunikatem o dacie i zero wpisów,
    chociaż rodzaj i wartość (3500 zł = 350000 groszy) są wpisane. Program nie zakłada dnia.
    MUTACJA: przywróć `QDate.currentDate()` jako start pola daty — test czerwienieje."""
    cfg, watek_, sciezka = watek
    bledy = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(wyjatek))
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    assert ekran._data.wartosc() is None
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    ekran._wartosc.setText("3500")

    ekran._zapisz()

    qtbot.waitUntil(lambda: len(bledy) == 1, timeout=5000)
    assert "Wybierz datę czynności" in str(bledy[0])
    assert _liczba_czynnosci(sciezka) == 0


def test_po_zapisie_pole_daty_wraca_do_pustego_wyboru(qtbot, watek, pomost_zadan):
    """Po udanym zapisie pole daty znów nie ma wyboru: następna czynność wymaga świadomej daty."""
    cfg, watek_, sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    ekran._data.setDate(QDate(2027, 3, 10))
    ekran._wartosc.setText("3500")

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_ZAPIS, timeout=5000):
        ekran._zapisz()

    assert _liczba_czynnosci(sciezka) == 1
    assert ekran._data.wartosc() is None


def test_zaplata_z_okna_zapisuje_dzien_zaplaty_i_chowa_pozycje_po_terminie(qtbot, watek):
    """Okno woła tę samą usługę co strona i CLI: wybór czynności z listy zapłaty i dzień zapłaty zapisują
    `zaplacono` w rejestrze. Po zapisie czynność znika z listy zapłaty, bo nie ma już pozycji do zapłaty.
    Ręcznie: zakup 3500 zł z 10.03.2027 ma PCC 70 zł; zapłata 20.03.2027 nie jest z przyszłości przy zamrożonym dniu 31.12.2027."""
    cfg, watek_, sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    ekran._data.setDate(QDate(2027, 3, 10))
    ekran._wartosc.setText("3500")
    ekran._zapisz()
    qtbot.waitUntil(lambda: _liczba_czynnosci(sciezka) == 1, timeout=5000)
    qtbot.waitUntil(ekran._przycisk_zaplaty.isEnabled, timeout=5000)

    ekran._wybor_zaplaty.setCurrentIndex(0)
    ekran._data_zaplaty.setDate(QDate(2027, 3, 20))
    ekran._zaplac()

    qtbot.waitUntil(lambda: not ekran._przycisk_zaplaty.isEnabled(), timeout=5000)
    conn = db.polacz(sciezka)
    try:
        zaplacono = conn.execute("SELECT zaplacono FROM czynnosc_cywilnoprawna").fetchone()[0]
    finally:
        conn.close()
    assert zaplacono == "2027-03-20"


def test_odmowa_zaplaty_zostawia_czynnosc_na_liscie_zaplaty(qtbot, watek, monkeypatch):
    """Odmowa (zapłata przed czynnością) wraca przez `router_bledow` i pokazuje komunikat. Czynność zostaje
    na liście zapłaty, więc przycisk dalej działa i po poprawce daty zapis przechodzi."""
    cfg, watek_, sciezka = watek
    bledy = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(wyjatek))
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    ekran._data.setDate(QDate(2027, 3, 10))
    ekran._wartosc.setText("3500")
    ekran._zapisz()
    qtbot.waitUntil(lambda: _liczba_czynnosci(sciezka) == 1, timeout=5000)
    qtbot.waitUntil(ekran._przycisk_zaplaty.isEnabled, timeout=5000)

    ekran._wybor_zaplaty.setCurrentIndex(0)
    ekran._data_zaplaty.setDate(QDate(2027, 3, 1))
    ekran._zaplac()

    qtbot.waitUntil(lambda: len(bledy) == 1, timeout=5000)
    assert bledy[0].kod == "czynnosc.zaplata_przed_czynnoscia"
    assert ekran._przycisk_zaplaty.isEnabled()
    assert ekran._wybor_zaplaty.count() == 1


def test_ostrzezenie_po_terminie_widac_po_zapisie(qtbot, watek):
    cfg, watek_, sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    ekran._data.setDate(QDate(2027, 3, 10))
    ekran._wartosc.setText("3500")
    ekran._zapisz()

    qtbot.waitUntil(lambda: ekran._wartosc.text() == "", timeout=5000)
    assert "minął 24.03.2027" in ekran._ostrzezenie.text()


def test_ostrzezenie_nie_pojawia_sie_w_terminie(qtbot, watek, monkeypatch):
    monkeypatch.setattr(uslugi_czynnosci, "dzisiaj", lambda: date(2027, 3, 15))
    cfg, watek_, sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    ekran._data.setDate(QDate(2027, 3, 10))
    ekran._wartosc.setText("3500")
    ekran._zapisz()

    qtbot.waitUntil(lambda: ekran._wartosc.text() == "", timeout=5000)
    assert ekran._ostrzezenie.text() == ""


def test_ostrzezenie_znika_po_zmianie_podmiotu(qtbot, watek):
    cfg, watek_, sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    ekran._data.setDate(QDate(2027, 3, 10))
    ekran._wartosc.setText("3500")
    ekran._zapisz()
    qtbot.waitUntil(lambda: ekran._ostrzezenie.text() != "", timeout=5000)

    ekran._podmiot_zmieniony("inny-podmiot")

    assert ekran._ostrzezenie.text() == ""


def test_ostrzezenie_znika_po_udanej_zaplacie(qtbot, watek):
    """Zapłata minionego terminu zdejmuje ostrzeżenie z okna; pozycja z listy zapłaty też znika."""
    cfg, watek_, sciezka = watek
    ekran = EkranCzynnosciCywilnoprawne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("zakup_od_osoby_prywatnej"))
    ekran._data.setDate(QDate(2027, 3, 10))
    ekran._wartosc.setText("3500")
    ekran._zapisz()
    qtbot.waitUntil(lambda: ekran._ostrzezenie.text() != "", timeout=5000)
    qtbot.waitUntil(ekran._przycisk_zaplaty.isEnabled, timeout=5000)

    ekran._wybor_zaplaty.setCurrentIndex(0)
    ekran._data_zaplaty.setDate(QDate(2027, 3, 20))
    ekran._zaplac()

    qtbot.waitUntil(lambda: ekran._ostrzezenie.text() == "", timeout=5000)
    assert _liczba_czynnosci(sciezka) == 1
