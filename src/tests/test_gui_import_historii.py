"""Ekran „Import historii" okna: podgląd partii, zatwierdzenie z
potwierdzeniem, odmowa blokuje zatwierdzenie, rejestr i zmiana podmiotu.

`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`. Pliki
FA(3) buduje `faktura_xml` z `test_import_historii_fa3`; ekran trzyma bajty
partii w pamięci, więc test podaje je wprost (`_podglad_partii`), tak jak
robiby to wybór plików w dialogu.

Odczyty bazy po każdej operacji idą przez ŚWIEŻE połączenie (`_z_dysku`,
wzorzec z `test_gui_kontrahenci.py`) — `WatekBazy.conn` jest wyłączną
własnością wątku roboczego.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens.import_historii import EkranImportHistorii
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.import_historii import zatwierdz_faktury_fa3
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot
from tests.test_import_historii_fa3 import _przetworzony, faktura_xml, faktura_z_ratami_xml

POL_PODGLAD = "import_historii_podglad"
POL_ZATWIERDZ = "import_historii_zatwierdz"
POL_LISTA = "import_historii_lista"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017"},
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


def _z_dysku(sciezka_bazy, odczyt):
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def _ekran(qtbot, cfg, watek) -> EkranImportHistorii:
    ekran = EkranImportHistorii(cfg, watek)
    qtbot.addWidget(ekran)
    return ekran


def _zatwierdzajacy(monkeypatch):
    """Zapadka okien błędów domyślnie odpowiada „Nie" na `question` — tu
    użytkownik testowy potwierdza (a `information` zostaje globalnie
    wyciszona, bo ekran pokazuje wynik)."""
    monkeypatch.setattr(
        "eliczydlo.gui.screens.import_historii.QMessageBox.question",
        lambda *a, **k: QMessageBox.StandardButton.Yes,
    )


def test_podglad_wypelnia_tabele_i_odswieza_rejestr(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=lambda i, _w: i == POL_PODGLAD):
        ekran._podglad_partii([("a.xml", faktura_xml("FV/2025/1"))])

    assert ekran._tabela_podglad.rowCount() == 1
    assert ekran._tabela_podglad.item(0, 2).text() == "FV/2025/1"
    assert ekran._przycisk_zatwierdz.isEnabled()

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=lambda i, _w: i == POL_LISTA):
        ekran._odswiez()

    assert ekran._tabela_rejestr.rowCount() == 0


def test_podglad_raty_pokazuje_uwage_w_szczegolach(qtbot, watek_gotowy, pomost_zadan):
    """Faktura na raty jest w podglądzie nową pozycją z uwagą o ratach w kolumnie szczegółów. Partia nie jest
    odmówiona, więc przycisk zatwierdzenia zostaje aktywny."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=lambda i, _w: i == POL_PODGLAD):
        ekran._podglad_partii([("raty.xml", faktura_z_ratami_xml("FV/2025/9"))])

    assert ekran._tabela_podglad.rowCount() == 1
    assert ekran._tabela_podglad.item(0, 1).text() == "nowa"
    assert "raty:" in ekran._tabela_podglad.item(0, 8).text()
    assert ekran._przycisk_zatwierdz.isEnabled()


def test_zatwierdzenie_z_ekranu_zostawia_wiersze_i_czysci_partie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _zatwierdzajacy(monkeypatch)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=lambda i, _w: i == POL_PODGLAD):
        ekran._podglad_partii(
            [("a.xml", faktura_xml("FV/2025/1")), ("b.xml", faktura_xml("FV/2025/2"))]
        )

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=lambda i, _w: i == POL_ZATWIERDZ):
        ekran._zatwierdz()

    liczba = _z_dysku(sciezka_bazy, lambda c: c.execute("SELECT count(*) FROM faktura_import").fetchone()[0])
    assert liczba == 2
    assert ekran._partia == []
    assert ekran._tabela_podglad.rowCount() == 0
    assert not ekran._przycisk_zatwierdz.isEnabled()


def test_odmowa_w_podgladzie_blokuje_przycisk_zatwierdzenia(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _zatwierdzajacy(monkeypatch)
    zepsuty = _przetworzony(faktura_xml(), "f:Fa/f:RodzajFaktury", "KOR")

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=lambda i, _w: i == POL_PODGLAD):
        ekran._podglad_partii([("zly.xml", zepsuty), ("dobry.xml", faktura_xml("FV/2025/1"))])

    assert ekran._tabela_podglad.rowCount() == 2
    assert ekran._tabela_podglad.item(0, 1).text() == "ODMOWA"
    assert not ekran._przycisk_zatwierdz.isEnabled()

    # Obrona w głębi: nawet z plikiem wprost usługa odmawia partii z plikiem
    # nieczytelnym, więc stan przycisku to deklaracja, nie ostatnia linia.
    with pytest.raises(Exception, match="nieczytelne"):
        _z_dysku(
            sciezka_bazy,
            lambda c: zatwierdz_faktury_fa3(
                cfg, c, [("zly.xml", zepsuty)], kontekst=kontekst_testowy()
            ),
        )


def test_odswiezanie_pokazuje_rejestr_z_dwoch_lat(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)

    def zasejwuj(conn):
        zatwierdz_faktury_fa3(
            cfg,
            conn,
            [
                ("a.xml", faktura_xml("FV/2024/12", data_wystawienia=date(2024, 12, 5))),
                ("b.xml", faktura_xml("FV/2025/1")),
            ],
            kontekst=kontekst_testowy(),
        )

    _z_dysku(sciezka_bazy, zasejwuj)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=lambda i, _w: i == POL_LISTA):
        ekran._odswiez()

    assert ekran._tabela_rejestr.rowCount() == 2
    assert ekran._etykieta_rejestr.text() == "Rejestr importu: 2 faktur."


def test_zmiana_podmiotu_czysci_podglad_i_partie(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=lambda i, _w: i == POL_PODGLAD):
        ekran._podglad_partii([("a.xml", faktura_xml("FV/2025/1"))])
    assert ekran._partia

    ekran._podmiot_zmieniony("9999999999")

    assert ekran._partia == []
    assert ekran._tabela_podglad.rowCount() == 0
    assert ekran._tabela_rejestr.rowCount() == 0
    assert not ekran._przycisk_zatwierdz.isEnabled()


def test_zatwierdzenie_bez_partii_nie_zleca_niczego(qtbot, watek_gotowy, monkeypatch):
    """Bez partii ekran ma odmówić ZANIM zapyta o zatwierdzenie i ZANIM cokolwiek poleci do
    wątku bazy (walidacja przed krokiem nieodwracalnym). Zapadka odpowiada „Tak", więc bez
    strażnika pytanie i zlecenie zostałyby zauważone przez te atrapy."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    pytania: list = []
    informacje: list = []
    zlecenia: list = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.import_historii.QMessageBox.question",
        lambda *a, **k: pytania.append(a) or QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        "eliczydlo.gui.screens.import_historii.QMessageBox.information",
        lambda *a, **k: informacje.append(a),
    )
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecenia.append(a))

    ekran._zatwierdz()

    assert pytania == []
    assert [a[1] for a in informacje] == ["Nie ma partii"]
    assert zlecenia == []
    assert ekran._partia == []
    assert _z_dysku(sciezka_bazy, lambda c: c.execute("SELECT count(*) FROM faktura_import").fetchone()[0]) == 0


def test_odpowiedz_nie_w_oknie_potwierdzenia_nie_zatwierdza(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Odpowiedź „Nie" w oknie potwierdzenia: nic nie idzie do wątku bazy, faktury nie wchodzą do
    `faktura_import`, partia zostaje w ekranie, a przycisk zatwierdzenia pozostaje aktywny."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    pytania: list = []
    zlecenia: list = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.import_historii.QMessageBox.question",
        lambda *a, **k: pytania.append(a) or QMessageBox.StandardButton.No,
    )

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=lambda i, _w: i == POL_PODGLAD):
        ekran._podglad_partii([("a.xml", faktura_xml("FV/2025/1"))])
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecenia.append(a))

    ekran._zatwierdz()

    assert len(pytania) == 1
    assert zlecenia == []
    assert len(ekran._partia) == 1
    assert ekran._przycisk_zatwierdz.isEnabled()
    assert _z_dysku(sciezka_bazy, lambda c: c.execute("SELECT count(*) FROM faktura_import").fetchone()[0]) == 0


def test_kopia_pliku_zatwierdzonej_faktury_lezy_w_zalacznikach(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _zatwierdzajacy(monkeypatch)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=lambda i, _w: i == POL_PODGLAD):
        ekran._podglad_partii([("a.xml", faktura_xml("FV/2025/1"))])
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000, check_params_cb=lambda i, _w: i == POL_ZATWIERDZ):
        ekran._zatwierdz()

    sciezki = _z_dysku(sciezka_bazy, lambda c: [r[0] for r in c.execute("SELECT sciezka_xml FROM faktura_import")])
    assert len(sciezki) == 1
    kopia = Path(sciezki[0])
    assert kopia.is_file() and kopia.read_bytes() == faktura_xml("FV/2025/1")
