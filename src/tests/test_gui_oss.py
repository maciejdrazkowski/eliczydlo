"""Ekran „OSS” w oknie: próg i rejestracja, kurs EBC, deklaracja VIU-DO i odnotowanie złożenia.

Ekran woła te same funkcje co strona i CLI `oss` (`polecenia.*_oss`). Test sprawdza skutek w bazie
(`oss_rejestracja`, `oss_kurs_ebc`, `zlozenie`), a nie tylko napis w oknie. Liczby oczekiwane
policzono ręcznie: 2000,00 EUR netto x 19 % = 380,00 EUR VAT.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test okna OSS wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import db, dziennik  # noqa: E402
from eliczydlo.gui.screens import oss as ekran_oss  # noqa: E402
from eliczydlo.gui.screens.oss import (  # noqa: E402
    _POL_DEKLARACJA,
    _POL_KOREKTA,
    _POL_KURS,
    _POL_KOREKTA_PROGU,
    _POL_KWOTA_SPOZA,
    _POL_REJESTRACJA,
    _POL_STAN,
    _POL_ZLOZENIE,
    EkranOss,
)
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from eliczydlo.rejestr_vat import model as rejestr_vat  # noqa: E402
from tests.conftest import oznacz_podmiot  # noqa: E402
from tests.test_gui_vat_ue import _cfg  # noqa: E402


@pytest.fixture
def watek_oss(qtbot, tmp_path, pomost_zadan):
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


def _wsto_w_bazie(sciezka_bazy) -> None:
    """Faktura WSTO do konsumenta z DE w EUR, z pozycją `np I` i stawką państwa 19 % ze źródłem."""
    conn = db.polacz(sciezka_bazy)
    # Deklaracja VIU-DO liczy tylko sprzedaż w okresie rejestracji OSS (art. 130b), więc rejestracja jest w bazie.
    conn.execute("INSERT INTO oss_rejestracja (data_rejestracji) VALUES ('2026-12-01')")
    try:
        cur = conn.execute(
            """
            INSERT INTO faktura_sprzedazy (
                numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
                sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
                tryb_vat, netto, vat, brutto, status, nr_ksef,
                nabywca_kod_kraju, nabywca_rodzaj_id, waluta, kurs_nbp
            ) VALUES ('FV/2027/1', 2027, 1, '2027-02-10', '2027-02-10', '1122003017', '', 'Klient',
                      'Berlin 1', 'vat', '0', '0', '0', 'przyjeta', 'KSEF-OSS-1', 'DE', 'brak_id', 'EUR', '4.30')
            """
        )
        faktura_id = db.wymagany_lastrowid(cur)
        conn.execute(
            """
            INSERT INTO pozycja_faktury_sprzedazy (
                faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                stawka_vat, kwota_vat, wartosc_brutto, oss_rodzaj, oss_stawka_panstwa, oss_zrodlo_stawki
            ) VALUES (?, 1, 'Towar', '1', 'szt', '2000.00', '2000.00', 'np I', '0', '2000.00',
                      'wsto', '19', 'DE: 19 %')
            """,
            (faktura_id,),
        )
        conn.commit()
    finally:
        conn.close()


def test_zarejestruj_bez_dnia_nie_idzie_do_bazy(qtbot, watek_oss):
    cfg, watek, _ = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran.zarejestruj()

    assert "Podaj dzień rejestracji" in ekran._wynik.toPlainText()
    assert ekran._przycisk_rejestracja.isEnabled(), "odmowa nie może zostawić ekranu zajętego"


def test_rejestracja_przez_okno_zapisuje_date(qtbot, watek_oss, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran_oss, "potwierdz_nieodwracalne", lambda *_a, **_k: True)

    ekran._dzien_rejestracji.setText("2026-01-01")
    with pomost_zadan.czekaj_na(qtbot, _POL_REJESTRACJA, timeout=5000):
        ekran.zarejestruj()

    assert "Rejestracja w OSS od 2026-01-01 zapisana." in ekran._wynik.toPlainText()
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT data_rejestracji FROM oss_rejestracja").fetchall() == [("2026-01-01",)]
    finally:
        conn.close()


def test_korekta_przez_okno_wypisuje_przeliczone_wiersze(qtbot, watek_oss, pomost_zadan, monkeypatch):
    """WSTO 2000,00 EUR z 10.02.2027 po kursie 4,30 jest w procedurze (K_11 puste). Zakończenie 1.02.2027 wyjmuje ją
    z procedury: K_11 = 2000,00 x 4,30 = 8600,00 zł, a okno wymienia przeliczony wiersz."""
    cfg, watek, sciezka_bazy = watek_oss
    _wsto_w_bazie(sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    try:
        faktura_id = conn.execute("SELECT id FROM faktura_sprzedazy").fetchone()[0]
        rejestr_vat.zasilanie_sprzedaz(conn, faktura_id)
        conn.commit()
    finally:
        conn.close()
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran_oss, "potwierdz_nieodwracalne", lambda *_a, **_k: True)

    ekran._korekta_zakonczenia.setText("2027-02-01")
    with pomost_zadan.czekaj_na(qtbot, _POL_KOREKTA, timeout=5000):
        ekran.popraw_rejestracje()

    assert "Przeliczono wierszy rejestru VAT: 1." in ekran._wynik.toPlainText()
    assert "FV/2027/1: OSS nie" in ekran._wynik.toPlainText()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersz = conn.execute("SELECT k_11, oss_procedura FROM rejestr_vat_sprzedaz").fetchone()
        assert (wiersz[0], wiersz[1]) == ("8600.00", 0)
    finally:
        conn.close()


def test_rejestracja_bez_potwierdzenia_nie_idzie_do_bazy(qtbot, watek_oss, monkeypatch):
    """Rejestracji nie da się cofnąć, więc odmowa w oknie potwierdzenia nie zapisuje nic i nie blokuje ekranu."""
    cfg, watek, sciezka_bazy = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran_oss, "potwierdz_nieodwracalne", lambda *_a, **_k: False)

    ekran._dzien_rejestracji.setText("2026-01-01")
    ekran.zarejestruj()

    assert ekran._przycisk_rejestracja.isEnabled(), "odmowa potwierdzenia nie może zostawić ekranu zajętego"
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT COUNT(*) FROM oss_rejestracja").fetchone()[0] == 0
    finally:
        conn.close()


def test_stan_pokazuje_prog_z_rejestru(qtbot, watek_oss, pomost_zadan):
    cfg, watek, _ = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._dzien_stanu.setText("2027-03-31")
    with pomost_zadan.czekaj_na(qtbot, _POL_STAN, timeout=5000):
        ekran.pokaz_stan()

    assert "równowartość 10 000 euro" in ekran._wynik.toPlainText()
    assert "Rejestracja OSS: brak" in ekran._wynik.toPlainText()


def test_cofnij_potwierdzenie_zablokowane_na_czas_polecenia(qtbot, watek_oss):
    # Przy trwającym poleceniu „Cofnij potwierdzenie” nie może być aktywne, tak jak pozostałe przyciski IOSS.
    cfg, watek, _ = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._ustaw_zajety(True)
    assert not ekran._przycisk_ioss_brak_cofnij.isEnabled()
    assert not ekran._przycisk_ioss_brak.isEnabled()

    ekran._ustaw_zajety(False)
    assert ekran._przycisk_ioss_brak_cofnij.isEnabled()


def test_kurs_i_zlozenie_przez_okno_zapisuja_wiersze(qtbot, watek_oss, pomost_zadan):
    cfg, watek, sciezka_bazy = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._dzien_kursu.setText("2027-03-31")
    ekran._kurs.setText("4,25")
    ekran._zrodlo_kursu.setText("EBC, kurs referencyjny")
    with pomost_zadan.czekaj_na(qtbot, _POL_KURS, timeout=5000):
        ekran.zapisz_kurs()
    assert "Kurs EBC zapisany." in ekran._wynik.toPlainText()

    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute("INSERT INTO oss_rejestracja (id, data_rejestracji) VALUES (1, '2026-12-01')")
        conn.commit()
    finally:
        conn.close()
    ekran._rok_zlozenia.setText("2027")
    ekran._kwartal_zlozenia.setCurrentIndex(1)  # I kwartał; pozycja 0 to pusty wybór
    ekran._dzien_zlozenia.setText("2027-04-20")
    # Zegar programu 25.04.2027: po końcu I kwartału i po dacie złożenia (art. 130c), bo okno bierze dzień z zegara.
    from datetime import datetime, timezone
    from unittest import mock

    zegar = mock.patch("eliczydlo.core.zegar.teraz", return_value=datetime(2027, 4, 25, 10, 0, tzinfo=timezone.utc))
    with zegar, pomost_zadan.czekaj_na(qtbot, _POL_ZLOZENIE, timeout=5000):
        ekran.odnotuj_zlozenie()
    assert "Złożenie VIU-DO odnotowane za 1. kwartał 2027 r." in ekran._wynik.toPlainText()

    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT dzien, kurs_pln FROM oss_kurs_ebc").fetchall() == [("2027-03-31", "4.25")]
        assert conn.execute("SELECT rodzaj, okres FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchall() == [
            ("VIU-DO", "2027-03")
        ]
    finally:
        conn.close()


def test_kwota_spoza_faktur_w_oknie_zapisuje_kwote_do_dnia(qtbot, watek_oss, pomost_zadan, monkeypatch):
    from datetime import UTC, datetime

    cfg, watek, sciezka_bazy = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 31, 10, 0, tzinfo=UTC))

    ekran._rok_kwoty.setText("2027")
    ekran._kwota_spoza.setText("41000,00")
    ekran._do_dnia_kwoty.setText("2027-02-28")
    with pomost_zadan.czekaj_na(qtbot, _POL_KWOTA_SPOZA, timeout=5000):
        ekran.zapisz_kwote_spoza_faktur()
    assert "Kwota sprzedaży spoza faktur zapisana." in ekran._wynik.toPlainText()

    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT rok, do_dnia FROM oss_kwota_spoza_faktur").fetchall() == [(2027, "2027-02-28")]
    finally:
        conn.close()


def test_kwota_spoza_faktur_odmowa_wraca_na_ekran(qtbot, watek_oss, pomost_zadan, monkeypatch):
    """Odmowa usługi (dzień po dzisiejszym) wraca na ekran: przycisk jest znowu aktywny, a wynik mówi, co poprawić."""
    from datetime import UTC, datetime

    cfg, watek, _ = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran_oss, "pokaz_blad_domenowy", lambda *_a, **_k: None)
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 31, 10, 0, tzinfo=UTC))

    ekran._rok_kwoty.setText("2027")
    ekran._kwota_spoza.setText("41000,00")
    ekran._do_dnia_kwoty.setText("2027-12-31")
    with pomost_zadan.czekaj_na_blad(qtbot, _POL_KWOTA_SPOZA, timeout=5000):
        ekran.zapisz_kwote_spoza_faktur()
    assert "jest po dzisiejszym dniu" in ekran._wynik.toPlainText()
    assert ekran._przycisk_kwota_spoza.isEnabled(), "odmowa nie może zostawić ekranu zajętego"


def test_kwota_spoza_faktur_cofniecie_w_oknie(qtbot, watek_oss, pomost_zadan, monkeypatch):
    from datetime import UTC, datetime

    from eliczydlo.gui.screens.oss import _POL_KWOTA_USUN

    cfg, watek, sciezka_bazy = watek_oss
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 31, 10, 0, tzinfo=UTC))
    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute("INSERT INTO oss_kwota_spoza_faktur (rok, do_dnia, kwota) VALUES (2027, '2027-02-28', '41000.00')")
        conn.commit()
    finally:
        conn.close()
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._rok_kwoty.setText("2027")
    ekran._do_dnia_kwoty.setText("2027-02-28")
    with pomost_zadan.czekaj_na(qtbot, _POL_KWOTA_USUN, timeout=5000):
        ekran.usun_kwote_spoza_faktur()
    assert "cofnięty" in ekran._wynik.toPlainText()

    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT COUNT(*) FROM oss_kwota_spoza_faktur").fetchone()[0] == 0
    finally:
        conn.close()


def test_deklaracja_pokazuje_kwoty_w_euro(qtbot, watek_oss, pomost_zadan):
    cfg, watek, sciezka_bazy = watek_oss
    _wsto_w_bazie(sciezka_bazy)
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._rok_deklaracji.setText("2027")
    ekran._kwartal_deklaracji.setCurrentIndex(0)
    with pomost_zadan.czekaj_na(qtbot, _POL_DEKLARACJA, timeout=5000):
        ekran.pokaz_deklaracje()

    tekst = ekran._wynik.toPlainText()
    assert "VIU-DO za 1. kwartał 2027" in tekst
    assert "DE, stawka 19%: netto 2000.00 EUR, VAT 380.00 EUR" in tekst


def _zestawienie_ioss_w_bazie(sciezka_bazy) -> None:
    """Wpis zestawienia za marzec 2027: DE, 19 %, 120,00 EUR netto."""
    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute(
            "INSERT INTO ioss_zestawienie (rok, miesiac, kraj, stawka_panstwa, netto, waluta) "
            "VALUES (2027, 3, 'DE', '19', '120.00', 'EUR')"
        )
        conn.commit()
    finally:
        conn.close()


def test_deklaracja_ioss_w_oknie_pokazuje_kwoty_za_marzec(qtbot, watek_oss, pomost_zadan):
    from eliczydlo.gui.screens.oss import _POL_IOSS_DEKLARACJA

    cfg, watek, sciezka_bazy = watek_oss
    _zestawienie_ioss_w_bazie(sciezka_bazy)
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._rok_ioss.setText("2027")
    ekran._miesiac_ioss.setCurrentIndex(ekran._miesiac_ioss.findData(3))  # marzec
    with pomost_zadan.czekaj_na(qtbot, _POL_IOSS_DEKLARACJA, timeout=5000):
        ekran.pokaz_ioss_deklaracje()

    tekst = ekran._wynik.toPlainText()
    assert "Termin złożenia: 2027-04-30" in tekst
    assert "DE, stawka 19%: netto 120.00 EUR, VAT 22.80 EUR" in tekst


def _zgloszenie_ioss_w_bazie(sciezka_bazy) -> None:
    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute(
            "INSERT INTO ioss_rejestracja (id, numer_im, data_zgloszenia) VALUES (1, 'IM123456789K', '2026-12-01')"
        )
        conn.commit()
    finally:
        conn.close()


def test_zestawienie_ioss_w_oknie_dodaje_wpis_i_pokazuje_go(qtbot, watek_oss, pomost_zadan):
    from eliczydlo.gui.screens.oss import _POL_IOSS_ZESTAWIENIE_DODAJ, _POL_IOSS_ZESTAWIENIE_LISTA

    cfg, watek, sciezka_bazy = watek_oss
    # Od 1.01.2027 status VAT z configu decyduje o wpisie: podmiot testowy jest czynnym podatnikiem jawnie.
    cfg.dane_surowe["dzialalnosc"]["status_vat"] = "czynny"
    _zgloszenie_ioss_w_bazie(sciezka_bazy)
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._rok_ioss.setText("2027")
    ekran._miesiac_ioss.setCurrentIndex(ekran._miesiac_ioss.findData(3))  # marzec
    ekran._kraj_ioss.setText("DE")
    ekran._stawka_ioss.setText("19")
    ekran._netto_ioss.setText("120,00")
    ekran._waluta_ioss.setCurrentIndex(0)  # EUR
    with pomost_zadan.czekaj_na(qtbot, _POL_IOSS_ZESTAWIENIE_DODAJ, timeout=5000):
        ekran.dodaj_ioss_zestawienie()
    assert "Zestawienie IOSS: wpis nr 1 zapisany." in ekran._wynik.toPlainText()

    with pomost_zadan.czekaj_na(qtbot, _POL_IOSS_ZESTAWIENIE_LISTA, timeout=5000):
        ekran.pokaz_ioss_zestawienie()
    assert "  nr 1: DE, stawka 19%: netto 120.00 EUR" in ekran._wynik.toPlainText()


def _wpis_zestawienia_ioss_w_bazie(sciezka_bazy, netto: str) -> None:
    """Wpis zestawienia za marzec 2027: DE, stawka 19 %, netto w EUR (dane fikcyjne). Usunięcie wymaga zgłoszenia IOSS
    z datą przed tym miesiącem, więc zgłoszenie idzie do bazy razem z wpisem."""
    _zgloszenie_ioss_w_bazie(sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute(
            "INSERT INTO ioss_zestawienie (rok, miesiac, kraj, stawka_panstwa, netto, waluta) "
            "VALUES (2027, 3, 'DE', '19', ?, 'EUR')",
            (netto,),
        )
        conn.commit()
    finally:
        conn.close()


def _liczba_wpisow_zestawienia_ioss(sciezka_bazy) -> int:
    conn = db.polacz(sciezka_bazy)
    try:
        return conn.execute("SELECT COUNT(*) FROM ioss_zestawienie").fetchone()[0]
    finally:
        conn.close()


def test_usuniecie_wpisu_ioss_bez_zgody_nic_nie_znika(qtbot, watek_oss, pomost_zadan, monkeypatch):
    """Przed usunięciem okno czyta opis wpisu i pyta o zgodę z jego treścią. Wpis DE, stawka 19, netto
    3000.00 EUR: w potwierdzeniu muszą być kraj i kwota, a odpowiedź Nie zostawia wiersz w bazie.
    MUTACJA: usuń `potwierdz_nieodwracalne` z `usun_ioss_zestawienie` — test czerwienieje."""
    from eliczydlo.gui.screens.oss import _POL_IOSS_ZESTAWIENIE_OPIS

    cfg, watek, sciezka_bazy = watek_oss
    _wpis_zestawienia_ioss_w_bazie(sciezka_bazy, netto="3000.00")
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)
    skutki: list[str] = []

    def _odpowiedz_nie(*_a, **kwargs):
        skutki.append(kwargs["skutki"])
        return False

    monkeypatch.setattr(ekran_oss, "potwierdz_nieodwracalne", _odpowiedz_nie)
    ekran._id_wpisu_ioss.setText("1")
    with pomost_zadan.czekaj_na(qtbot, _POL_IOSS_ZESTAWIENIE_OPIS, timeout=5000):
        ekran.usun_ioss_zestawienie()

    assert len(skutki) == 1
    assert "DE" in skutki[0] and "3000.00" in skutki[0]
    assert _liczba_wpisow_zestawienia_ioss(sciezka_bazy) == 1
    assert "anulowane" in ekran._wynik.toPlainText()


def test_usuniecie_wpisu_ioss_po_zgodzie_usuwa_i_podaje_opis(qtbot, watek_oss, pomost_zadan, monkeypatch):
    """Po zgodzie wpis znika, a komunikat po usunięciu niesie ten sam opis, który był w potwierdzeniu."""
    from eliczydlo.gui.screens.oss import _POL_IOSS_ZESTAWIENIE_OPIS, _POL_IOSS_ZESTAWIENIE_USUN

    cfg, watek, sciezka_bazy = watek_oss
    _wpis_zestawienia_ioss_w_bazie(sciezka_bazy, netto="3000.00")
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran_oss, "potwierdz_nieodwracalne", lambda *_a, **_k: True)

    ekran._id_wpisu_ioss.setText("1")
    with pomost_zadan.czekaj_na(qtbot, _POL_IOSS_ZESTAWIENIE_OPIS, _POL_IOSS_ZESTAWIENIE_USUN, timeout=5000):
        ekran.usun_ioss_zestawienie()

    assert _liczba_wpisow_zestawienia_ioss(sciezka_bazy) == 0
    assert "03.2027, DE, stawka 19, netto 3000.00 EUR" in ekran._wynik.toPlainText()


def test_odnotowanie_bez_kwartalu_odmawia(qtbot, watek_oss):
    """Bez wybranego kwartału ekran nie zgaduje I kwartału: odmowa przed wysłaniem polecenia."""
    cfg, watek, _ = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._rok_zlozenia.setText("2027")
    ekran._dzien_zlozenia.setText("2027-04-20")
    ekran.odnotuj_zlozenie()

    assert "Wybierz kwartał" in ekran._wynik.toPlainText()
    assert ekran._przycisk_zlozenie.isEnabled(), "odmowa nie może zostawić ekranu zajętego"


def test_zgoda_na_zamkniety_okres_odznacza_sie_po_udanej_rejestracji(qtbot, watek_oss, pomost_zadan, monkeypatch):
    """Rejestracja od 1.01.2027 na pustej bazie idzie bez odmowy. Pole zgody na zamknięty okres po udanym zapisie
    ma być odznaczone: następna rejestracja w tym oknie nie przechodzi cicho z zaznaczoną zgodą. Skutek w bazie:
    jedna rejestracja."""
    cfg, watek, sciezka_bazy = watek_oss
    monkeypatch.setattr(ekran_oss, "potwierdz_nieodwracalne", lambda *a, **k: True)
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._dzien_rejestracji.setText("2027-01-01")
    ekran._potwierdz_zamkniete_rejestracja.setChecked(True)
    with pomost_zadan.czekaj_na(qtbot, _POL_REJESTRACJA, timeout=5000):
        ekran.zarejestruj()
    assert "Rejestracja w OSS od 2027-01-01 zapisana." in ekran._wynik.toPlainText()
    assert ekran._potwierdz_zamkniete_rejestracja.isChecked() is False

    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT data_rejestracji FROM oss_rejestracja").fetchall() == [("2027-01-01",)]
    finally:
        conn.close()


def test_zgoda_na_zamkniety_okres_odznacza_sie_po_udanej_korekcie(qtbot, watek_oss, pomost_zadan, monkeypatch):
    """Korekta zakończenia otwartej rejestracji bez wierszy w zamkniętym okresie idzie bez odmowy. Pole zgody
    na zamknięty okres odznacza się po zapisie, a data zakończenia trafia do bazy."""
    cfg, watek, sciezka_bazy = watek_oss
    monkeypatch.setattr(ekran_oss, "potwierdz_nieodwracalne", lambda *a, **k: True)
    conn = db.polacz(sciezka_bazy)
    conn.execute("INSERT INTO oss_rejestracja (data_rejestracji) VALUES ('2026-12-01')")
    conn.commit()
    conn.close()
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._korekta_zakonczenia.setText("2027-02-01")
    ekran._korekta_potwierdz_zamkniete.setChecked(True)
    with pomost_zadan.czekaj_na(qtbot, _POL_KOREKTA, timeout=5000):
        ekran.popraw_rejestracje()
    assert "Data rejestracji i zakończenia w OSS poprawiona." in ekran._wynik.toPlainText()
    assert ekran._korekta_potwierdz_zamkniete.isChecked() is False

    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT data_zakonczenia FROM oss_rejestracja").fetchall() == [("2027-02-01",)]
    finally:
        conn.close()


def test_miesiac_ioss_nie_ma_wartosci_domyslnej(qtbot, watek_oss):
    """Lista miesiąca IOSS startuje na pustym wyborze, a nie na „1”: program nie zgaduje miesiąca deklaracji.
    MUTACJA: przywróć pozycję „1” jako pierwszą w `_miesiace()` (albo usuń `_NAPIS_WYBIERZ_MIESIAC`) — test czerwienieje."""
    cfg, watek, _ = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    assert ekran._miesiac_ioss.currentData() is None
    assert ekran._miesiac_ioss.itemText(0) == "— wybierz —"


def test_deklaracja_ioss_bez_miesiaca_odmawia_z_komunikatem_o_miesiacu(qtbot, watek_oss, monkeypatch):
    """Bez miesiąca okno odmawia komunikatem o miesiącu i nie wysyła polecenia. Brak roku ma własny komunikat.
    MUTACJA: w `_rok_i_miesiac_ioss` zwróć `(rok, 1)` zamiast komunikatu — test czerwienieje."""
    cfg, watek, _ = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)
    wyslane: list[object] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))

    ekran._rok_ioss.setText("2027")
    ekran.pokaz_ioss_deklaracje()
    assert "Wybierz miesiąc deklaracji IOSS" in ekran._wynik.toPlainText()

    ekran._rok_ioss.setText("")
    ekran._miesiac_ioss.setCurrentIndex(ekran._miesiac_ioss.findData(3))
    ekran.pokaz_ioss_deklaracje()
    assert "Podaj rok deklaracji IOSS" in ekran._wynik.toPlainText()

    assert wyslane == []


def test_zgloszenie_ioss_pyta_o_numer_im_i_date(qtbot, watek_oss, monkeypatch):
    """Zgłoszenie IOSS pokazuje potwierdzenie z numerem IM i datą, zanim cokolwiek zapisze.
    MUTACJA: usuń `potwierdz_nieodwracalne` z `zarejestruj_ioss` albo zamień tytuł na bez numeru IM — test czerwienieje."""
    cfg, watek, _ = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)
    pytania: list[str] = []

    def potwierdzenie(_rodzic, tytul, **_k):
        pytania.append(tytul)
        return False

    monkeypatch.setattr(ekran_oss, "potwierdz_nieodwracalne", potwierdzenie)
    ekran._numer_im.setText("im123456789k")
    ekran._dzien_zgloszenia_ioss.setText("2026-12-01")
    ekran.zarejestruj_ioss()

    assert pytania == ["Zgłosić IOSS z numerem IM IM123456789K od 2026-12-01?"]


def test_zgloszenie_ioss_bez_potwierdzenia_nic_nie_zapisuje(qtbot, watek_oss, monkeypatch):
    """Odmowa w potwierdzeniu nie wysyła polecenia i nie zostawia ekranu zajętego.
    MUTACJA: usuń `return` po nieudanym potwierdzeniu w `zarejestruj_ioss` — test czerwienieje."""
    cfg, watek, sciezka_bazy = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran_oss, "potwierdz_nieodwracalne", lambda *_a, **_k: False)

    ekran._numer_im.setText("IM123456789K")
    ekran._dzien_zgloszenia_ioss.setText("2026-12-01")
    ekran.zarejestruj_ioss()

    assert ekran._przycisk_ioss_zgloszenie.isEnabled()
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT COUNT(*) FROM ioss_rejestracja").fetchone()[0] == 0
    finally:
        conn.close()


def _przesuniecie_progu_w_bazie(sciezka_bazy, numer: str) -> None:
    """Wpis potwierdzenia przesunięcia progu z numerem faktury, jak zapisuje wystawienie z potwierdzeniem."""
    conn = db.polacz(sciezka_bazy)
    try:
        dziennik.zapisz(
            conn,
            operacja="faktura_potwierdzenie_prog_oss",
            encja="faktura_sprzedazy",
            dane_po={"numery": [numer]},
        )
        conn.commit()
    finally:
        conn.close()


def test_korekta_progu_potwierdzona_pokazuje_komunikat_i_odblokowuje_ekran(qtbot, watek_oss, pomost_zadan):
    """Numer z listy przesuniętych faktur: usługa zapisuje `oss.korekta_potwierdzona`, a okno pokazuje to samo zdanie
    co CLI i strona. Przed poprawką okno nie ma gałęzi dla `_POL_KOREKTA_PROGU`, więc pole wyniku zostaje puste."""
    cfg, watek, sciezka_bazy = watek_oss
    _przesuniecie_progu_w_bazie(sciezka_bazy, "FV/2027/1")
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._numer_korekty.setText("FV/2027/1")
    with pomost_zadan.czekaj_na(qtbot, _POL_KOREKTA_PROGU, timeout=5000):
        ekran.potwierdz_korekte_progu()

    assert ekran._wynik.toPlainText() == "Korekta faktury FV/2027/1 potwierdzona: wpis w dzienniku."
    assert ekran._przycisk_korekty_progu.isEnabled()


def test_korekta_progu_spoza_listy_odmawia_i_odblokowuje_ekran(qtbot, watek_oss, pomost_zadan, monkeypatch):
    """Numer, którego nie ma na liście przesuniętych faktur: usługa odmawia `oss.nie_przesuniety`, nic nie zapisuje.
    Okno ma zdjąć zajętość (przycisk znów aktywny) i pokazać odmowę w polu wyniku. Przed poprawką odmowa idzie do
    `OknoGlowne._blad`, który nie woła `_ustaw_zajety(False)`, więc przycisk zostaje wyłączony."""
    cfg, watek, _ = watek_oss
    ekran = EkranOss(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran_oss, "pokaz_blad_domenowy", lambda *_a, **_k: None)

    ekran._numer_korekty.setText("FV/2027/99")
    with pomost_zadan.czekaj_na_blad(qtbot, _POL_KOREKTA_PROGU, timeout=5000):
        ekran.potwierdz_korekte_progu()

    assert "FV/2027/99" in ekran._wynik.toPlainText()
    assert ekran._przycisk_korekty_progu.isEnabled(), "odmowa nie może zostawić ekranu zajętego"
