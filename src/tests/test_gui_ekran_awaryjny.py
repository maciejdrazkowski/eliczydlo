"""Ekran awaryjny pojawia się przy uszkodzonej bazie (sekcja
8 planu: "GUI startujące na wyjątku z db.migruj ma pokazać rozpoznaną
przyczynę i kroki odtworzenia z eksportów, nie umrzeć bez diagnozy")."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date

import pytest
from PySide6.QtWidgets import QLabel

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import ZMIENNA_ZALOZ_NOWA_BAZE_MIMO_SLADOW
from eliczydlo.gui.ekran_awaryjny import _KROKI_ODTWORZENIA, EkranAwaryjny, _rozpoznaj_przyczyne
from eliczydlo.gui.watek_bazy import WatekBazy


def _cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1111111111"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def test_watek_bazy_emituje_blad_startu_dla_uszkodzonej_bazy(qtbot, tmp_path):
    sciezka_bazy = tmp_path / "uszkodzona.db"
    # Plik istnieje, ale NIE jest bazą SQLite — `sqlite3` odmówi go
    # otworzyć jako bazę dopiero przy pierwszej operacji (migracji).
    sciezka_bazy.write_bytes(b"to nie jest plik SQLite, tylko smieci")

    cfg = _cfg(tmp_path)
    watek = WatekBazy(cfg, sciezka_bazy)

    with qtbot.waitSignal(watek.blad_startu, timeout=5000) as blok:
        watek.start()

    (wyjatek,) = blok.args
    # Plik, który nie jest bazą, to gałąź `sqlite3.DatabaseError` w `_rozpoznaj_przyczyne`.
    # Sam typ `Exception` nie pilnuje tej gałęzi: usunięcie jej nie zmieniłoby wyniku testu.
    assert isinstance(wyjatek, sqlite3.DatabaseError)

    ekran = EkranAwaryjny(wyjatek, tmp_path / "gui.log")
    qtbot.addWidget(ekran)
    assert "niedostępna" in ekran.windowTitle().lower()
    assert "uszkodzony" in _rozpoznaj_przyczyne(wyjatek)
    # Ten sam opis ma być widoczny na ekranie, nie tylko zwracany przez funkcję.
    opisy = [
        etykieta.text()
        for etykieta in ekran.findChildren(QLabel)
        if etykieta.property("rola") == "pusty-stan-opis"
    ]
    assert opisy and "uszkodzony" in opisy[0]

    watek.wait()


def test_awaria_startu_domyka_polaczenie_z_baza(qtbot, tmp_path):
    """ awaria startu ZAMYKA polaczenie, zamiast zostawiac
    je odsmiecaczowi.

    Cztery z pieciu sprawdzen w `WatekBazy.run` padaja juz PO `db.polacz`,
    wiec w chwili awarii plik bazy bywa otwarty. Na Windows otwarty uchwyt
    BLOKUJE plik — a ekran awaryjny proponuje wtedy uzytkownikowi
    dokladnie te czynnosc, ktorej zrobic nie moze: podmiane albo
    przeniesienie pliku bazy.

    Baza jest tu prawdziwa i poprawna, a awaria przychodzi z ostatniego
    kroku (`zapewnij_podmiot`) — dzieki temu `db.polacz` na pewno zdazylo
    sie wykonac i jest co domykac. Test na uszkodzonym pliku tego NIE
    dowodzi, bo tam polaczenie moze nie powstac wcale.

    Obecnie otwarcie idzie przez `klienci.sesja.otworz_baze`, ktore
    samo domyka polaczenie przy awarii; zamkniecie pliku sprawdza
    `test_klienci_sesja.py::test_awaria_po_polacz_zamyka_polaczenie`.
    """
    sciezka_bazy = tmp_path / "eliczydlo.db"
    cfg = _cfg(tmp_path)

    def _rzuc(*args, **kwargs):
        raise RuntimeError("podmiot z innej firmy")

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(
        "eliczydlo.klienci.sesja.uslugi_podmiot.zapewnij_podmiot", _rzuc
    )
    try:
        watek = WatekBazy(cfg, sciezka_bazy)
        with qtbot.waitSignal(watek.blad_startu, timeout=5000) as blok:
            watek.start()
        watek.wait()
    finally:
        monkeypatch.undo()

    (wyjatek,) = blok.args
    assert isinstance(wyjatek, RuntimeError)
    assert watek.conn is None, (
        "po awarii startu `conn` nadal wskazuje polaczenie — uchwyt do "
        "pliku bazy zostaje otwarty, a na Windows blokuje ten plik"
    )


def test_ekran_awaryjny_pokazuje_kroki_odtworzenia(qtbot, tmp_path):
    ekran = EkranAwaryjny(RuntimeError("cokolwiek"), tmp_path / "gui.log")
    qtbot.addWidget(ekran)

    # Asercje na `None` nie sa ozdoba dla typechecka: `layout` i
    # `itemAt` zwracaja w Qt wartosc opcjonalna, wiec bez nich pusty
    # ekran awaryjny konczylby sie `AttributeError` zamiast zdaniem o tym,
    # ze ekran nie ma ukladu. (— 4 bledy pyright pre-existing
    # w tym miejscu, potwierdzone biegiem na wersji z HEAD.)
    uklad = ekran.layout()
    assert uklad is not None, "ekran awaryjny nie ma ukladu — nie ma czego szukac"

    znaleziono_kroki = False
    for i in range(uklad.count()):
        element = uklad.itemAt(i)
        widget = element.widget() if element is not None else None
        czytaj = getattr(widget, "toPlainText", None)
        if czytaj is not None and "dane/eksport" in czytaj():
            znaleziono_kroki = True
    assert znaleziono_kroki


def test_krok_piaty_podaje_furtke_ktora_odmowa_bazy_kaze_ustawic():
    """`db.zapewnij_baze_nie_zniknela` odmawia nowej pustej bazy przy śladach
    w eksporcie. Krok 5 nie może obiecywać pustej bazy bez tej zmiennej."""
    assert ZMIENNA_ZALOZ_NOWA_BAZE_MIMO_SLADOW in _KROKI_ODTWORZENIA


def test_zablokowana_baza_nie_jest_opisana_jako_uszkodzona():
    # `OperationalError` dziedziczy po `DatabaseError`. Rada o odtworzeniu z kopii nadpisałaby zdrową bazę.
    opis = _rozpoznaj_przyczyne(sqlite3.OperationalError("database is locked"))
    assert "uszkodzon" not in opis
    assert "zablokowany" in opis
