"""Ekran „Kartoteki — Osoby i umowy" na prawdziwym `WatekBazy`.

Odczyty idą przez watek roboczy, więc ten test łapie też zły podpis adaptera
(worker woła każdy adapter jako `(cfg, conn, *args, kontekst=…)`). Dane
zasiane są przez usługę `uslugi.place`, nie wprost SQL-em: ekran ma pokazać to,
co zapisała usługa.

Tor OBA: spółka i jednoosobowa działalność. Powołanie członka zarządu dla JDG
odmawia usługa; ekran pokazuje tę odmowę, nie ją obchodzi."""

from __future__ import annotations

from datetime import date

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens.kartoteka_placowa import EkranKartotekaPlacowa
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

PESEL_PRACOWNIKA = "90010100009"


def _cfg(tmp_path, forma: str) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": forma},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _zasiej_umowe_pracownika(cfg: Konfiguracja, sciezka_bazy) -> None:
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_PRACOWNIKA,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=True,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
    )
    conn.close()


@pytest.fixture
def watek_z_umowa(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path, "sp_zoo")
    sciezka_bazy = tmp_path / "test.db"
    _zasiej_umowe_pracownika(cfg, sciezka_bazy)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _czekaj_na_odczyt(qtbot, ekran: EkranKartotekaPlacowa) -> None:
    qtbot.waitUntil(lambda: not ekran._oczekiwane, timeout=5000)


def _teksty_tabeli(tabela) -> list[str]:
    return [
        tabela.item(i, k).text()
        for i in range(tabela.rowCount())
        for k in range(tabela.columnCount())
        if tabela.item(i, k) is not None
    ]


def test_okno_pokazuje_umowe_z_zamaskowanym_pesel(qtbot, watek_z_umowa):
    cfg, watek, _sciezka = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)

    assert ekran._tabela_umow.rowCount() == 1
    assert ekran._tabela_umow.item(0, 0).text() == "Anna Testowa"
    assert ekran._tabela_umow.item(0, 1).text() == "900101•••••"
    assert ekran._tabela_umow.item(0, 5).text() == "011000"
    # Zakres składek z bazy, w kolejności alfabetycznej (`ORDER BY skladka`).
    assert (
        ekran._tabela_umow.item(0, 6).text()
        == "chorobowe, emerytalne, rentowe, wypadkowe, zdrowotne"
    )
    # PESEL w całości nie trafia do żadnej komórki tabeli.
    assert all(PESEL_PRACOWNIKA not in komorka for komorka in _teksty_tabeli(ekran._tabela_umow))
    assert ekran._werdykt_umow.text() == ""
    # Brak stopy to jawny werdykt, nie pusta ramka.
    assert ekran._tabela_stop.rowCount() == 0
    assert "Stopa bez źródła" in ekran._werdykt_stop.text()


def test_zakonczona_umowa_nie_ma_zakoncz_w_selekcji(qtbot, watek_z_umowa):
    cfg, watek, sciezka_bazy = watek_z_umowa
    ekran = EkranKartotekaPlacowa(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, ekran)

    ekran._tabela_umow.selectRow(0)
    assert ekran._przycisk_zakoncz.isEnabled()

    conn = db.polacz(sciezka_bazy)
    umowa_id = uslugi_place.lista_umow_placowych(conn)[0].id
    polecenia.zakoncz_umowe_placowa(
        cfg, conn, kontekst=kontekst_testowy(), umowa_id=umowa_id, obowiazuje_do_tekst="2026-06-30"
    )
    conn.close()

    ekran._pokaz()
    _czekaj_na_odczyt(qtbot, ekran)
    ekran._tabela_umow.selectRow(0)
    assert not ekran._przycisk_zakoncz.isEnabled()
    assert ekran._tabela_umow.item(0, 4).text() == "2026-06-30"


def test_powolanie_w_jednoosobowej_dzialalnosci_to_odmowa_uslugi(tmp_path):
    cfg = _cfg(tmp_path, "jdg")
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    with pytest.raises(NieprawidloweDaneError, match="członek zarządu"):
        uslugi_place.zapisz_umowe_placowa(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            imie="Piotr",
            nazwisko="Zarzadowy",
            pesel=PESEL_PRACOWNIKA,
            rodzaj="powolanie",
            obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst=None,
            wynagradzany=True,
            kod_tytulu="225000",
            kup="podstawowe",
            pit2=True,
            ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False,
        )
    conn.close()


@pytest.mark.parametrize("forma", ["jdg", "sp_zoo"])
def test_okno_pokazuje_umowy_na_obu_formach(qtbot, tmp_path, pomost_zadan, forma):
    cfg = _cfg(tmp_path, forma)
    sciezka_bazy = tmp_path / "test.db"
    _zasiej_umowe_pracownika(cfg, sciezka_bazy)
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranKartotekaPlacowa(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, ekran)
        assert ekran._tabela_umow.rowCount() == 1
    finally:
        watek.zatrzymaj()
        watek.wait()
