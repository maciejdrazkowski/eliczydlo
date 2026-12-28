"""Ekran „Podatki i deklaracje > Estoński CIT” w oknie.

Kryteria odbioru:
1. Pozycja i ekran istnieją TYLKO dla ksiąg handlowych (spółka), JDG nie dostaje ekranu.
2. Ekran nie importuje `decimal`: kwoty i stawki przychodzą napisami z `gui.polecenia`.
3. Klik „Zapisz odpowiedzi” woła NAZWANY adapter `zapisz_oswiadczenia_estonski` z tymi odpowiedziami,
   które właściciel zaznaczył (niezaznaczony warunek to „nie”).

MUTACJA-DOWOD: zamiana `odpowiedzi` w `EkranEstonski._zapisz_warunki` na same `True` czerwieni
`test_klik_zapisz_odpowiedzi_woła_adapter_z_zaznaczeniami`; dopisanie `from decimal import Decimal`
do `screens/estonski.py` czerwieni `test_ekran_nie_importuje_decimal`.

Testy GUI są uruchamiane w Actions (lokalny skrypt nie przyjmuje `test_gui_*`).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import ast
import inspect
from pathlib import Path

from datetime import date
from decimal import Decimal

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui import polecenia
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.screens import estonski as estonski_modul
from eliczydlo.gui.screens.estonski import EkranEstonski
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import estonski as podatki_estonski
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import estonski as uslugi_estonski
from tests.conftest import kontekst_testowy
from tests.estonski_pomocnicze import spolka_pozostala_do_2025


def test_ekran_nie_importuje_decimal():
    sciezka = Path(inspect.getfile(EkranEstonski))
    drzewo = ast.parse(sciezka.read_text(encoding="utf-8"), filename=str(sciezka))
    naruszenia = []
    for node in ast.walk(drzewo):
        if isinstance(node, ast.Import):
            naruszenia.extend(a.name for a in node.names if a.name.startswith("decimal"))
        elif isinstance(node, ast.ImportFrom) and node.module == "decimal":
            naruszenia.append("decimal")
    assert not naruszenia, f"{sciezka} importuje decimal: {naruszenia}"


def _okno(qtbot, pomost_zadan, wynik) -> tuple[OknoGlowne, WatekBazy]:
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    stan = StanAplikacji(rok_domyslny=2027, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    return okno, watek


def _etykiety(okno: OknoGlowne) -> list[str]:
    return [okno._nawigacja.item(i).text() for i in range(okno._nawigacja.count())]


def test_pozycja_i_ekran_tylko_dla_spolki(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.jdg)
    try:
        assert okno._ekran_estonski is None
        assert "Estoński CIT" not in _etykiety(okno)
    finally:
        watek.zatrzymaj()
        watek.wait()

    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        assert isinstance(okno._ekran_estonski, EkranEstonski)
        assert "Estoński CIT" in _etykiety(okno)
        okno._stos_ekranow.setCurrentIndex(okno._numer_ekranu["estonski"])
        assert isinstance(okno._stos_ekranow.currentWidget(), EkranEstonski)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_klik_zapisz_odpowiedzi_woła_adapter_z_zaznaczeniami(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None

        wolania: list[dict] = []

        def _spy_adapter(cfg, conn, *, kontekst, okres_od, odpowiedzi):
            wolania.append({"okres_od": okres_od, "odpowiedzi": dict(odpowiedzi)})

        monkeypatch.setattr(polecenia, "zapisz_oswiadczenia_estonski", _spy_adapter)

        ekran._od_warunki.setText("2027-01-01")
        ekran._warunki["brak_sprawozdan_msr"].setChecked(True)
        ekran._warunki["brak_wylaczen_art_28k"].setChecked(True)

        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_WARUNKI, timeout=10000):
            ekran._przycisk_warunki.click()

        assert len(wolania) == 1
        assert wolania[0]["okres_od"].isoformat() == "2027-01-01"
        odpowiedzi = wolania[0]["odpowiedzi"]
        assert odpowiedzi["brak_sprawozdan_msr"] is True
        assert odpowiedzi["brak_wylaczen_art_28k"] is True
        assert odpowiedzi["zatrudnienie_lub_wydatki"] is False
    finally:
        watek.zatrzymaj()
        watek.wait()


_OKRES = date(2026, 1, 1)


def _przygotuj(wynik, *, zawiadomienie: bool = False, podstawa: bool = False) -> int | None:
    """Stan spółki przed klikaniem: kartoteka CIT przed ryczałtem, komplet oświadczeń za 2026, a
    opcjonalnie ZAW-RD i pozycja podziału zysku. Zwraca id pozycji, gdy ją dopisano.
    Zapisy idą tymi samymi usługami co CLI, bo testowany jest przycisk, a nie przygotowanie."""
    conn = db.polacz(wynik.sciezka_bazy)
    nip = wynik.entity_id
    try:
        spolka_pozostala_do_2025(conn, nip)
        uslugi_estonski.zapisz_oswiadczenia(
            conn,
            kontekst=kontekst_testowy("oświadczenia", nip=nip),
            okres_od=_OKRES,
            odpowiedzi={o.kod: True for o in podatki_estonski.OSWIADCZENIA},
        )
        if zawiadomienie:
            uslugi_estonski.zloz_zawiadomienie(
                conn,
                kontekst=kontekst_testowy("ZAW-RD", nip=nip),
                okres_od=_OKRES,
                data_zlozenia=date(2026, 1, 20),
                status_stawki="maly",
                data_rozpoczecia=date(2026, 1, 1),
                dzisiaj=date(2026, 1, 25),
            )
            uslugi_estonski.zapisz_status_roku(
                conn,
                kontekst=kontekst_testowy("status 2027", nip=nip),
                rok=2027,
                status_stawki="maly",
                data_rozpoczecia=date(2026, 1, 1),
            )
        if not podstawa:
            return None
        pozycja = uslugi_estonski.dodaj_podstawe(
            conn,
            kontekst=kontekst_testowy("podział", nip=nip),
            rodzaj="podzielony_zysk",
            data=date(2027, 6, 30),
            kwota=Decimal("100000"),
            rok_zysku=2026,
            opis="Uchwała nr 1/2027",
        )
        return pozycja.podstawa.id
    finally:
        conn.close()


_ZAZNACZONE_TAK = ("brak_sprawozdan_msr", "brak_wylaczen_art_28k")


def _zapisz_dwa_tak(wynik) -> None:
    """Dwa warunki „tak” za 2026-01-01, reszta „nie”. Zapis tą samą usługą co przycisk i CLI."""
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        spolka_pozostala_do_2025(conn, wynik.entity_id)
        uslugi_estonski.zapisz_oswiadczenia(
            conn,
            kontekst=kontekst_testowy("oświadczenia", nip=wynik.entity_id),
            okres_od=_OKRES,
            odpowiedzi={o.kod: o.kod in _ZAZNACZONE_TAK for o in podatki_estonski.OSWIADCZENIA},
        )
    finally:
        conn.close()


def test_ekran_wczytuje_zapisane_odpowiedzi_i_przesuwa_daty_z_rokiem(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Zapisane „tak” za 2026-01-01 wracają na ekran jako zaznaczone pola, a warunki bez zapisu zostają puste.
    Zmiana roku na 2027 przesuwa oba pola dat na 2027-01-01 i wczytuje odpowiedzi tego okresu, w którym
    nic nie zapisano, więc wszystkie pola są puste.
    MUTACJA: usuń `setChecked` z `_pokaz_odpowiedzi` — test czerwienieje."""
    dwa = dwa_podmioty_jdg_i_spolka
    _zapisz_dwa_tak(dwa.spolka)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None
        ekran._rok.setValue(2026)
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN, estonski_modul._POL_OSW, timeout=10000):
            ekran.odswiez_stan()
        assert ekran._warunki["brak_sprawozdan_msr"].isChecked()
        assert ekran._warunki["brak_wylaczen_art_28k"].isChecked()
        assert not ekran._warunki["zatrudnienie_lub_wydatki"].isChecked()

        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN, estonski_modul._POL_OSW, timeout=10000):
            ekran._rok.setValue(2027)
        assert ekran._od_warunki.text() == "2027-01-01"
        assert ekran._od_zaw.text() == "2027-01-01"
        assert not ekran._warunki["brak_sprawozdan_msr"].isChecked()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odczyt_po_zmianie_daty_nie_kasuje_zaznaczen_klikniętych_przed_nim(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Zaznaczenie kliknięte na ekranie zostaje, gdy odczyt za nową datę „od” przychodzi po kliknięciu.
    Za 2027-03-01 nic nie zapisano, więc odczyt zwróciłby same „nie” i bez flagi skasowałby zaznaczenie.
    MUTACJA: usuń warunek `if self._klikniete_od_wczytania: return` z `_pokaz_odpowiedzi` — test czerwienieje."""
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None
        ekran._od_warunki.setText("2027-01-01")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN, estonski_modul._POL_OSW, timeout=10000):
            ekran.odswiez_stan()
        ekran._warunki["zatrudnienie_lub_wydatki"].click()
        ekran._od_warunki.setText("2027-03-01")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_OSW, timeout=10000):
            ekran._od_warunki.editingFinished.emit()
        assert ekran._warunki["zatrudnienie_lub_wydatki"].isChecked()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zmiana_roku_zdejmuje_zaznaczenia_klikniete_na_poprzednim_roku(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Zmiana roku wczytuje odpowiedzi nowego roku, więc zaznaczenie kliknięte za poprzedni rok znika.
    MUTACJA: usuń zerowanie flagi z `_zmieniono_rok` — test czerwienieje."""
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None
        ekran._rok.setValue(2026)
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN, estonski_modul._POL_OSW, timeout=10000):
            ekran.odswiez_stan()
        ekran._warunki["zatrudnienie_lub_wydatki"].click()
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN, estonski_modul._POL_OSW, timeout=10000):
            ekran._rok.setValue(2027)
        assert not ekran._warunki["zatrudnienie_lub_wydatki"].isChecked()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zapis_odpowiedzi_zdejmuje_flage_i_nastepny_odczyt_wraca_z_bazy(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan
):
    """Po udanym zapisie pola zgadzają się z bazą, więc flaga schodzi: odczyt za inną datę pokazuje to, co jest w bazie.
    Za 2027-03-01 nic nie zapisano, więc po zapisie zaznaczenie za 2027-01-01 nie może przetrwać odczytu.
    MUTACJA: usuń zerowanie flagi z `_wynik_gotowy` dla `_POL_WARUNKI` — test czerwienieje."""
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None
        ekran._od_warunki.setText("2027-01-01")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN, estonski_modul._POL_OSW, timeout=10000):
            ekran.odswiez_stan()
        ekran._warunki["zatrudnienie_lub_wydatki"].click()
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_WARUNKI, timeout=10000):
            ekran._przycisk_warunki.click()
        ekran._od_warunki.setText("2027-03-01")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_OSW, timeout=10000):
            ekran._od_warunki.editingFinished.emit()
        assert not ekran._warunki["zatrudnienie_lub_wydatki"].isChecked()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zmiana_firmy_zdejmuje_flage_i_odczyt_pokazuje_odpowiedzi_tej_firmy(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Zmiana firmy czyści pola i wczytuje odpowiedzi tej firmy. Flaga z poprzedniej firmy nie może zablokować odczytu:
    zapisane „tak” za 2026-01-01 ma wrócić na ekran po zmianie podmiotu.
    MUTACJA: usuń zerowanie flagi z `_podmiot_zmieniony` — test czerwienieje."""
    dwa = dwa_podmioty_jdg_i_spolka
    _zapisz_dwa_tak(dwa.spolka)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None
        ekran._rok.setValue(2026)
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN, estonski_modul._POL_OSW, timeout=10000):
            ekran.odswiez_stan()
        assert ekran._warunki["brak_sprawozdan_msr"].isChecked()
        ekran._warunki["zatrudnienie_lub_wydatki"].click()
        ekran._podmiot_zmieniony(dwa.spolka.entity_id)
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_OSW, timeout=10000):
            ekran._od_warunki.editingFinished.emit()
        assert ekran._warunki["brak_sprawozdan_msr"].isChecked()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zawiadomienie_bez_potwierdzenia_nie_zapisuje_zaw(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch):
    """Przycisk „Zapisz złożone ZAW-RD” pyta najpierw, czy właściciel wie, że program niczego nie wysyła, a wpis
    jest nieodwracalny. Odpowiedź Nie zostawia tabelę bez wiersza. Skutki w pytaniu: okres, data i stawka.
    MUTACJA: usuń `potwierdz_nieodwracalne` z `_zloz_zawiadomienie` — test czerwienieje."""
    dwa = dwa_podmioty_jdg_i_spolka
    _przygotuj(dwa.spolka)
    skutki: list[str] = []

    def _nie(*_a, **kwargs):
        skutki.append(kwargs["skutki"])
        return False

    monkeypatch.setattr(estonski_modul, "potwierdz_nieodwracalne", _nie)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        ekran._od_zaw.setText("2026-01-01")
        ekran._data_zlozenia.setText("2026-01-20")
        ekran._stawka.setCurrentIndex(ekran._stawka.findData("maly"))
        # Zaslona pokazywana przed wysyłką to stan ustawiany synchronicznie: po „Nie” nie ma jej wcale.
        zaslony: list[str] = []
        monkeypatch.setattr(ekran._zaslona, "pokaz", zaslony.append)
        ekran._przycisk_zaw.click()

        assert zaslony == []
        assert len(skutki) == 1
        assert "2026-01-01" in skutki[0] and "2026-01-20" in skutki[0]
        assert podatki_estonski.ETYKIETY_STATUSU["maly"] in skutki[0]
        conn = db.polacz(dwa.spolka.sciezka_bazy)
        try:
            assert conn.execute("SELECT COUNT(*) FROM estonski_zawiadomienie").fetchone()[0] == 0
        finally:
            conn.close()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zawiadomienie_z_ekranu_zapisuje_zaw_i_wybor_ryczaltu(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    dwa = dwa_podmioty_jdg_i_spolka
    _przygotuj(dwa.spolka)
    # Zgoda w potwierdzeniu: bez niej zawiadomienie nie zapisuje się (patrz test poniżej).
    monkeypatch.setattr(estonski_modul, "potwierdz_nieodwracalne", lambda *_a, **_k: True)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        ekran._od_zaw.setText("2026-01-01")
        ekran._data_zlozenia.setText("2026-01-20")
        ekran._stawka.setCurrentIndex(ekran._stawka.findData("maly"))
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_ZAW, timeout=10000):
            ekran._przycisk_zaw.click()

        conn = db.polacz(dwa.spolka.sciezka_bazy)
        try:
            zawiadomienia = conn.execute(
                "SELECT okres_od, data_zlozenia FROM estonski_zawiadomienie"
            ).fetchall()
            statusy = conn.execute("SELECT rok, status_stawki FROM estonski_status_roku").fetchall()
            profil = uslugi_cit.profil_lub_brak(conn, na_dzien=date(2026, 6, 1))
        finally:
            conn.close()
        assert [tuple(z) for z in zawiadomienia] == [("2026-01-01", "2026-01-20")]
        assert [tuple(s) for s in statusy] == [(2026, "maly")]
        assert profil.status_podatnika == "ryczalt"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_status_roku_bez_domyslnej_stawki(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    # Formularz statusu nie ma wybranej stawki z góry: pierwsza pozycja to brak wyboru, a usługa odmawia.
    dwa = dwa_podmioty_jdg_i_spolka
    _przygotuj(dwa.spolka, zawiadomienie=True)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran._status_roku.currentIndex() == 0
        assert ekran._status_roku.currentData() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rodzaj_pozycji_bez_domyslnego_wyboru(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    # Bez pustej pozycji formularz wysłałby pierwszy rodzaj (podział zysku) bez świadomego wyboru.
    dwa = dwa_podmioty_jdg_i_spolka
    _przygotuj(dwa.spolka, zawiadomienie=True)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran._rodzaj.currentIndex() == 0
        assert ekran._rodzaj.currentData() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_status_roku_z_ekranu_zapisuje_stawke_za_wybrany_rok(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    # 2027 ma już status z przygotowania (nic z niego nie policzono), więc klik za 2028 zapisuje nowy wiersz.
    dwa = dwa_podmioty_jdg_i_spolka
    _przygotuj(dwa.spolka, zawiadomienie=True)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN):
            ekran._rok.setValue(2028)
            ekran.odswiez_stan()
        ekran._status_roku.setCurrentIndex(ekran._status_roku.findData("pozostaly"))
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STATUS, timeout=10000):
            ekran._przycisk_status.click()

        conn = db.polacz(dwa.spolka.sciezka_bazy)
        try:
            statusy = conn.execute("SELECT rok, status_stawki FROM estonski_status_roku ORDER BY rok").fetchall()
        finally:
            conn.close()
        assert [tuple(s) for s in statusy] == [(2026, "maly"), (2027, "maly"), (2028, "pozostaly")]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_podstawa_z_ekranu_liczy_ryczalt_i_termin_wplaty(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    # Podział 100 000 zł za 2026 uchwalony 30.06.2027: ryczałt 10 % = 10 000 zł, wpłata do 31.03.2028,
    # czyli do końca trzeciego miesiąca roku następnego (ten sam rachunek co w test_uslugi_estonski).
    dwa = dwa_podmioty_jdg_i_spolka
    _przygotuj(dwa.spolka, zawiadomienie=True)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("podzielony_zysk"))
        ekran._data_podstawy.setText("2027-06-30")
        ekran._kwota.setText("100000,00")
        ekran._rok_zysku.setText("2026")
        ekran._opis.setText("Uchwała nr 1/2027")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_PODSTAWA, timeout=10000):
            ekran._przycisk_podstawa.click()

        conn = db.polacz(dwa.spolka.sciezka_bazy)
        try:
            pozycje = conn.execute(
                "SELECT rodzaj, data, rok_zysku, kwota_grosze, ryczalt_grosze, termin_wplaty FROM estonski_podstawa"
            ).fetchall()
        finally:
            conn.close()
        assert [tuple(p) for p in pozycje] == [
            ("podzielony_zysk", "2027-06-30", 2026, 10000000, 1000000, "2028-03-31"),
        ]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_wplata_z_ekranu_podbija_zaplacono_pozycji(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    dwa = dwa_podmioty_jdg_i_spolka
    pozycja_id = _przygotuj(dwa.spolka, zawiadomienie=True, podstawa=True)
    assert pozycja_id is not None
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        ekran._nr_pozycji.setText(str(pozycja_id))
        ekran._kwota_wplaty.setText("10000")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_ZAPLATA, timeout=10000):
            ekran._przycisk_zaplata.click()

        conn = db.polacz(dwa.spolka.sciezka_bazy)
        try:
            zaplacono = conn.execute(
                "SELECT zaplacono_grosze FROM estonski_podstawa WHERE id = ?", (pozycja_id,)
            ).fetchone()[0]
        finally:
            conn.close()
        # Wpłata 10 000 zł równa się należnemu ryczałtowi pozycji: nadpłaty nie ma, więc zapis przechodzi.
        assert zaplacono == 1000000
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_cofniecie_wplaty_z_ekranu_zeruje_zaplacono_pozycji(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    # Pozycja 100 000 zł ma ryczałt 10 000 zł. Wpłata 10 000 zł, potem cofnięcie 10 000 zł: zapłacone wraca do 0.
    dwa = dwa_podmioty_jdg_i_spolka
    pozycja_id = _przygotuj(dwa.spolka, zawiadomienie=True, podstawa=True)
    assert pozycja_id is not None
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        ekran._nr_pozycji.setText(str(pozycja_id))
        ekran._kwota_wplaty.setText("10000")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_ZAPLATA, timeout=10000):
            ekran._przycisk_zaplata.click()
        # Po zapisie wpłaty ekran czyści pola, więc cofnięcie wpisuje je ponownie. Zapis od razu czyta stan
        # roku, a zasłona tego odczytu blokuje przyciski, dopóki nie wróci.
        qtbot.waitUntil(ekran._przycisk_cofnij.isEnabled, timeout=10000)
        ekran._nr_pozycji.setText(str(pozycja_id))
        ekran._kwota_wplaty.setText("10000")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_COFNIJ, timeout=10000):
            ekran._przycisk_cofnij.click()

        conn = db.polacz(dwa.spolka.sciezka_bazy)
        try:
            zaplacono = conn.execute(
                "SELECT zaplacono_grosze FROM estonski_podstawa WHERE id = ?", (pozycja_id,)
            ).fetchone()[0]
        finally:
            conn.close()
        assert zaplacono == 0
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_cit8e_z_ekranu_zapisuje_plik_i_wpis_w_dzienniku(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    # CIT-8E za 2027 (pierwszy rok wzoru), wypełniony 10.01.2028: plik i wpis w dzienniku są skutkiem.
    dwa = dwa_podmioty_jdg_i_spolka
    _przygotuj(dwa.spolka, zawiadomienie=True, podstawa=True)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN):
            ekran._rok.setValue(2027)
            ekran.odswiez_stan()
        ekran._imie.setText("Jan")
        ekran._nazwisko.setText("Kowalski")
        ekran._data_wypelnienia.setText("2028-01-10")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_CIT8E, timeout=20000):
            ekran._przycisk_cit8e.click()

        cfg = core_config.wczytaj(sciezka_config=dwa.spolka.plik_config)
        plik = cfg.sciezka("biezace") / "2027" / "cit" / "CIT-8E_2027.xml"
        conn = db.polacz(dwa.spolka.sciezka_bazy)
        try:
            wpisy = conn.execute(
                "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", ("estonski.cit8e.generuj",)
            ).fetchone()[0]
        finally:
            conn.close()
        assert plik.is_file()
        assert wpisy == 1
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_lista_pozycji_pokazuje_opis_pozycji(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Lista pozycji ryczałtu pokazuje opis, tak jak CLI `estonski zestawienie`. Dwa ukryte zyski z tego samego dnia
    i w tej samej kwocie różnią się tylko opisem, więc bez niego użytkownik nie wie, który numer wpisać przy usuwaniu albo
    wpłacie. Przed poprawką linia pozycji kończyła się terminem wpłaty."""
    dwa = dwa_podmioty_jdg_i_spolka
    _przygotuj(dwa.spolka, zawiadomienie=True)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        # Zestawienie bierze pozycje po roku daty (2027), a ekran domyślnie pokazuje bieżący rok kalendarzowy.
        # Bez przestawienia roku pozycja nie trafia na listę i test zależy od zegara, więc rok ustawiamy jawnie.
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN):
            ekran._rok.setValue(2027)
            ekran.odswiez_stan()
        ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("podzielony_zysk"))
        ekran._data_podstawy.setText("2027-06-30")
        ekran._kwota.setText("100000,00")
        ekran._rok_zysku.setText("2026")
        ekran._opis.setText("Uchwała nr 1/2027")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_PODSTAWA, timeout=10000):
            ekran._przycisk_podstawa.click()
        qtbot.waitUntil(lambda: "Uchwała nr 1/2027" in ekran._wynik.toPlainText(), timeout=10000)
        linie = [
            linia for linia in ekran._wynik.toPlainText().splitlines() if linia.endswith(", Uchwała nr 1/2027")
        ]
        assert len(linie) == 1
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ostrzezenie_pozycji_znika_po_zmianie_roku(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Ostrzeżenie dodanej pozycji nie zostaje na ekranie po przełączeniu roku. Przed poprawką doklejało się do
    każdego zestawienia, także za inny rok. Ostrzeżenie o podziale z 2026 bez ksiąg jest warunkiem wstępnym."""
    dwa = dwa_podmioty_jdg_i_spolka
    _przygotuj(dwa.spolka, zawiadomienie=True)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("podzielony_zysk"))
        ekran._data_podstawy.setText("2027-06-30")
        ekran._kwota.setText("100000,00")
        ekran._rok_zysku.setText("2026")
        ekran._opis.setText("Uchwała nr 1/2027")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_PODSTAWA, timeout=10000):
            ekran._przycisk_podstawa.click()
        qtbot.waitUntil(lambda: "zysku netto nie sprawdzono z bilansu" in ekran._wynik.toPlainText(), timeout=10000)

        nowy_rok = ekran._rok.value() + 1
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_STAN, timeout=10000):
            ekran._rok.setValue(nowy_rok)
        qtbot.waitUntil(lambda: f"{nowy_rok} r." in ekran._wynik.toPlainText(), timeout=10000)
        assert "zysku netto nie sprawdzono z bilansu" not in ekran._wynik.toPlainText()
        assert ekran._ostrzezenia == ()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zapis_inny_niz_dodanie_zdejmuje_ostrzezenie_pozycji(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch):
    """Po usunięciu albo wpłacie ostrzeżenie pozycji nie wraca na listę. Odpowiedź zapisu, który nie dopisuje
    pozycji, zeruje ostrzeżenia. Dopisanie nowej pozycji je zastępuje (to sprawdza test z dodaniem podziału)."""
    dwa = dwa_podmioty_jdg_i_spolka
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        ekran._ostrzezenia = ("Podział zysku bez ksiąg: zysku netto nie sprawdzono z bilansu.",)
        monkeypatch.setattr(ekran, "odswiez_stan", lambda: None)

        ekran._wynik_gotowy(estonski_modul._POL_USUN, None)

        assert ekran._ostrzezenia == ()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ostrzezenie_zysku_widac_w_oknie_po_dodaniu_podzialu(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    # Podział 100 000 zł z roku 2026 bez ksiąg: usługa ostrzega, że zysku netto nie sprawdzono z bilansu.
    # Ostrzeżenie ma być widoczne w oknie, tak jak w CLI i na stronie, a nie tylko w wyniku usługi.
    dwa = dwa_podmioty_jdg_i_spolka
    _przygotuj(dwa.spolka, zawiadomienie=True)
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("podzielony_zysk"))
        ekran._data_podstawy.setText("2027-06-30")
        ekran._kwota.setText("100000,00")
        ekran._rok_zysku.setText("2026")
        ekran._opis.setText("Uchwała nr 1/2027")
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_PODSTAWA, timeout=10000):
            ekran._przycisk_podstawa.click()
        qtbot.waitUntil(lambda: "zysku netto nie sprawdzono z bilansu" in ekran._wynik.toPlainText(), timeout=10000)
    finally:
        watek.zatrzymaj()
        watek.wait()



def _rok_inny_niz_startowy() -> int:
    """Ekran startuje z bieżącym rokiem kalendarzowym (`date.today().year`). Rok testu musi się od niego różnić, bo
    `setValue` na tej samej wartości nie emituje `valueChanged`, nic nie wysyła i test czeka na odczyt, który nie przyjdzie.
    Na runnerze z 2026-12-28 startowy rok to 2026, więc stały rok 2026 w teście nic nie zmieniał."""
    return date.today().year - 1


def _zapisz_tak_za(wynik, okres: date, kody: tuple[str, ...]) -> None:
    """Odpowiedzi za `okres`: wymienione kody to „tak”, reszta „nie”. Zapis tą samą usługą co przycisk i CLI."""
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        spolka_pozostala_do_2025(conn, wynik.entity_id)
        uslugi_estonski.zapisz_oswiadczenia(
            conn,
            kontekst=kontekst_testowy("oświadczenia", nip=wynik.entity_id),
            okres_od=okres,
            odpowiedzi={o.kod: o.kod in kody for o in podatki_estonski.OSWIADCZENIA},
        )
    finally:
        conn.close()


def test_zmiana_roku_ustawia_pole_na_ostatni_zapisany_okres(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Zapis odpowiedzi za 1.03 roku wraca na pole „od” po zmianie roku, a pole ZAW-RD zostaje na 1 stycznia.
    Ręcznie: rok = bieżący − 1; „tak” za pierwszy warunek, okres RRRR-03-01; za RRRR-01-01 nie ma zapisu.
    MUTACJA: w `_zastosuj_okres` zamień `ostatni or date(rok, 1, 1)` na `date(rok, 1, 1)` — test czerwienieje."""
    dwa = dwa_podmioty_jdg_i_spolka
    rok = _rok_inny_niz_startowy()
    _zapisz_tak_za(dwa.spolka, date(rok, 3, 1), ("brak_sprawozdan_msr",))
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None
        ekran._rok.setValue(rok)
        qtbot.waitUntil(lambda: ekran._od_warunki.text() == f"{rok}-03-01", timeout=10000)
        assert ekran._od_zaw.text() == f"{rok}-01-01"
        qtbot.waitUntil(lambda: ekran._warunki["brak_sprawozdan_msr"].isChecked(), timeout=10000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_otwarcie_okna_ustawia_pole_na_ostatni_zapisany_okres_roku(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Pierwsze pokazanie ekranu na roku startowym podstawia okres ostatniego zapisu tego roku.
    Ręcznie: „tak” za 1 lipca bieżącego roku daje pole „od” RRRR-07-01 i zaznaczenie wraca na ekran.
    MUTACJA: usuń wywołanie `_wczytaj_okres()` z `showEvent` — test czerwienieje."""
    from PySide6.QtGui import QShowEvent

    dwa = dwa_podmioty_jdg_i_spolka
    biezacy = date.today().year
    _zapisz_tak_za(dwa.spolka, date(biezacy, 7, 1), ("brak_sprawozdan_msr",))
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None
        ekran.showEvent(QShowEvent())
        qtbot.waitUntil(lambda: ekran._od_warunki.text() == f"{biezacy}-07-01", timeout=10000)
        qtbot.waitUntil(lambda: ekran._warunki["brak_sprawozdan_msr"].isChecked(), timeout=10000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_spozniony_okres_nie_nadpisuje_daty_wpisanej_przez_czlowieka(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Człowiek wpisał datę „od” po zmianie roku, zanim przyszedł odczyt ostatniego okresu. Odpowiedź odczytu nie
    może jej nadpisać. Ręcznie: zapis za RRRR-03-01, wpisana data RRRR-06-01 zostaje.
    MUTACJA: w `_zastosuj_okres` usuń porównanie `_od_warunki.text() != pole_przed` — test czerwienieje."""
    dwa = dwa_podmioty_jdg_i_spolka
    rok = _rok_inny_niz_startowy()
    _zapisz_tak_za(dwa.spolka, date(rok, 3, 1), ("brak_sprawozdan_msr",))
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None
        # Wpisanie daty idzie w tym samym kroku co zmiana roku, zanim wątek odda odczyt.
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_OKRES, timeout=10000):
            ekran._rok.setValue(rok)
            ekran._od_warunki.setText(f"{rok}-06-01")
        assert ekran._od_warunki.text() == f"{rok}-06-01"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_spozniony_okres_nie_zdejmuje_zaznaczen_klik_nietych_przez_czlowieka(
    qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan, monkeypatch
):
    """Człowiek zaznaczył warunek po zmianie roku, a odczyt ostatniego okresu przyszedł później. Ani pole „od”, ani
    zaznaczenie nie mogą się zmienić po tym odczycie. Ręcznie: zapis za RRRR-03-01 z „tak” za brak sprawozdań;
    kliknięte „tak” za zatrudnienie zostaje, a zapisane „tak” nie wraca na ekran.
    MUTACJA: usuń sprawdzenie `_klikniete_od_wczytania` z `_pokaz_odpowiedzi` — test czerwienieje."""
    dwa = dwa_podmioty_jdg_i_spolka
    rok = _rok_inny_niz_startowy()
    _zapisz_tak_za(dwa.spolka, date(rok, 3, 1), ("brak_sprawozdan_msr",))
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None
        odebrane: list[dict[str, bool]] = []
        oryginal = ekran._pokaz_odpowiedzi

        def zapamietaj(odpowiedzi: dict[str, bool]) -> None:
            odebrane.append(dict(odpowiedzi))
            oryginal(odpowiedzi)

        monkeypatch.setattr(ekran, "_pokaz_odpowiedzi", zapamietaj)
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_OKRES, timeout=10000):
            ekran._rok.setValue(rok)
        ekran._warunki["zatrudnienie_lub_wydatki"].click()
        qtbot.waitUntil(lambda: any(o.get("brak_sprawozdan_msr") for o in odebrane), timeout=10000)
        assert ekran._od_warunki.text() == f"{rok}-03-01"
        assert ekran._warunki["zatrudnienie_lub_wydatki"].isChecked()
        assert not ekran._warunki["brak_sprawozdan_msr"].isChecked()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_bez_zapisu_okres_zostaje_na_pierwszym_stycznia(qtbot, dwa_podmioty_jdg_i_spolka, pomost_zadan):
    """Rok bez zapisanych odpowiedzi: odczyt nie ma czego podstawić, więc pole „od” zostaje na 1 stycznia.
    Ręcznie: zapis jest tylko za 1 lipca bieżącego roku, a testowany rok (bieżący − 1) jest pusty.
    MUTACJA: w `_zastosuj_okres` zamień `ostatni or date(rok, 1, 1)` na `ostatni` — test czerwienieje (brak daty)."""
    dwa = dwa_podmioty_jdg_i_spolka
    rok = _rok_inny_niz_startowy()
    _zapisz_tak_za(dwa.spolka, date(rok + 1, 7, 1), ("brak_sprawozdan_msr",))
    okno, watek = _okno(qtbot, pomost_zadan, dwa.spolka)
    try:
        ekran = okno._ekran_estonski
        assert ekran is not None
        with pomost_zadan.czekaj_na(qtbot, estonski_modul._POL_OKRES, timeout=10000):
            ekran._rok.setValue(rok)
        assert ekran._od_warunki.text() == f"{rok}-01-01"
        assert not ekran._warunki["brak_sprawozdan_msr"].isChecked()
    finally:
        watek.zatrzymaj()
        watek.wait()
