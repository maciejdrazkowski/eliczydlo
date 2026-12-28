"""Okno dziennika: przyciski „Osoba odpowiedzialna…” i „Wydruk dziennika”.

Oba przyciski wołają te same polecenia co CLI (`ksiegi osoba ustal` i
`ksiegi wydruk-dziennika`). Test sprawdza skutek: wpis w tabeli osób i plik
wydruku w `20_BIEZACE/{rok}/ksiegi/`, a nie tylko sygnał z wątku bazy.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.screens import ksiegi_dziennik as dziennik_modul
from eliczydlo.gui.screens.ksiegi_dziennik import EkranDziennik
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym i planem kont, BEZ osoby odpowiedzialnej:
    test przycisku sam ją wskazuje."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy(reason="test dziennika w oknie", nip=NIP_TESTOWY),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    kontekst = kontekst_testowy(reason="test dziennika w oknie", nip=NIP_TESTOWY)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC
        )
        uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    finally:
        conn.close()
    return cfg


def _ekran(qtbot, pomost_zadan, cfg) -> tuple[EkranDziennik, WatekBazy]:
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    return ekran, watek


def _wynik_zlecenia(id_polecenia: str):
    """Przepuszcza WYŁĄCZNIE odpowiedź na zlecenie danego przycisku, bo wątek
    bazy odsyła też odczyty zlecone przy otwarciu ekranu."""
    return lambda id_p, _wynik: id_p == id_polecenia


def test_przycisk_wydruk_zapisuje_plik_dziennika(qtbot, spolka, pomost_zadan):
    ekran, watek = _ekran(qtbot, pomost_zadan, spolka)
    try:
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=_wynik_zlecenia(dziennik_modul._POL_WYDRUK),
        ):
            ekran._przycisk_wydruk.click()

        plik = spolka.sciezka("biezace") / "2027" / "ksiegi" / "dziennik-2027-01-01_2027-12-31.txt"
        qtbot.waitUntil(plik.is_file, timeout=10000)
        assert "Strona 1 z 1, pierwsza strona, ostatnia strona" in plik.read_text(encoding="utf-8")
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_osoba_idzie_do_okresu_wybranego_na_liscie(qtbot, spolka, pomost_zadan, monkeypatch):
    """Dwa okresy, na liście wybrany starszy (2027): osoba zapisuje się od 2027-01-01, a nie od początku
    ostatniego okresu (2028). Pytanie pokazuje daty wybranego okresu."""
    conn = db.polacz(spolka.sciezka("baza_danych"))
    try:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst_testowy(reason="drugi okres w oknie", nip=NIP_TESTOWY),
            nazwa="2028",
            data_od=date(2028, 1, 1),
            data_do=date(2028, 12, 31),
        )
        okres_2027 = next(o for o in uslugi_ksiegi.okresy(conn) if o.data_od == _START)
    finally:
        conn.close()

    pytania: list[str] = []

    class _OknoNazwy:
        @staticmethod
        def getText(_rodzic: object, _tytul: str, tekst: str, *_a: object, **_k: object) -> tuple[str, bool]:
            pytania.append(tekst)
            return ("Jan Próbny", True)

    monkeypatch.setattr(dziennik_modul, "QInputDialog", _OknoNazwy)
    ekran, watek = _ekran(qtbot, pomost_zadan, spolka)
    try:
        ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._lista_okresow.count() == 2, timeout=10000)
        ekran._lista_okresow.setCurrentIndex(ekran._lista_okresow.findData(okres_2027.id))
        # Zmiana okresu czyta dziennik pod nakładką, a ta wyłącza przycisk: klik przed jej zdjęciem nic nie robi.
        qtbot.waitUntil(lambda: ekran._zaslona.isHidden(), timeout=10000)
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=_wynik_zlecenia(dziennik_modul._POL_OSOBA),
        ):
            ekran._przycisk_osoba.click()

        assert "2027-01-01" in pytania[0]
        conn = db.polacz(spolka.sciezka("baza_danych"))
        try:
            wskazania = uslugi_ksiegi.osoby_ksiag(conn)
        finally:
            conn.close()
        assert [(w.nazwa, w.od) for w in wskazania] == [("Jan Próbny", _START)]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_przycisk_osoba_zapisuje_wskazanie_od_poczatku_okresu(
    qtbot, spolka, pomost_zadan, monkeypatch
):
    class _OknoNazwy:
        @staticmethod
        def getText(*_a: object, **_k: object) -> tuple[str, bool]:
            return ("Jan Próbny", True)

    monkeypatch.setattr(dziennik_modul, "QInputDialog", _OknoNazwy)
    ekran, watek = _ekran(qtbot, pomost_zadan, spolka)
    try:
        # Osoba idzie do okresu wybranego na liście. Bez wczytanej listy nie ma wybranego okresu, a ekran
        # to odmawia ostrzeżeniem, więc test czyta okresy jak ekran po otwarciu.
        ekran.odswiez()
        # Lista okresów i dziennik wybranego okresu idą osobno; klik czeka, aż nakładka dziennika zniknie.
        qtbot.waitUntil(
            lambda: ekran._lista_okresow.count() == 1 and ekran._zaslona.isHidden(), timeout=10000
        )
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=_wynik_zlecenia(dziennik_modul._POL_OSOBA),
        ):
            ekran._przycisk_osoba.click()

        conn = db.polacz(spolka.sciezka("baza_danych"))
        try:
            wskazania = uslugi_ksiegi.osoby_ksiag(conn)
        finally:
            conn.close()
        assert [(w.nazwa, w.od) for w in wskazania] == [("Jan Próbny", _START)]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_blad_zapisu_spoza_formularza_odswieza_dziennik(qtbot, spolka, pomost_zadan, monkeypatch):
    """Storno idzie bez formularza dekretu. Gdy zapis padnie po tym, jak mógł już dojść do bazy, Dziennik ma się
    przeczytać od nowa i pokazać, co jest w księgach naprawdę. Na starym kodzie `odswiez` nie było wołane,
    więc licznik zostaje na zero i asercja pada."""
    ekran, watek = _ekran(qtbot, pomost_zadan, spolka)
    try:
        wywolania: list[int] = []
        monkeypatch.setattr(ekran, "odswiez", lambda: wywolania.append(1))
        monkeypatch.setattr(dziennik_modul, "pokaz_blad_domenowy", lambda *_: None)

        ekran._blad_akcji(dziennik_modul._POL_STORNO, OSError("plik zajęty"))

        assert len(wywolania) == 1
    finally:
        watek.zatrzymaj()
        watek.wait()
