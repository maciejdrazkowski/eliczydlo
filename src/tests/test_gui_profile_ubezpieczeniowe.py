"""Ekran „Kartoteki — Profile ubezpieczeniowe": pierwsza droga GUI
(i w ogóle: żadnej innej powłoki, `grep ubezpiecz eliczydlo/__main__.py` — zero) do `uslugi.
podatki.zapisz_profil_ubezpieczonego`/`zapisz_okres_ubezpieczenia`/
`zapisz_ulge_skladkowa`/`dane_profili_ubezpieczeniowych`/`pobierz_
historie_ubezpieczenia`.

Rzecz najmocniej pilnowana: TRZY osobne czynności (osoba -> okres ->
ulga), nigdy jedna pod etykietą drugiej. `test_hierarchia_trzech_akcji_
z_ekranu_mutuje_i_odswieza_na_kazdym_poziomie` dowodzi tego wprost —
każdy poziom tabeli napełnia się PO SWOJEJ WŁASNEJ akcji, nie po
akcji poziomu sąsiedniego."""

from __future__ import annotations

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi_ubezpieczenie import PodstawaEtatuDialog, ZamknijPodstaweEtatuDialog
from eliczydlo.gui.screens.profile_ubezpieczeniowe import (
    _ZDANIE_OKRESY_BEZ_ZAZNACZENIA,
    _ZDANIE_PO_ZMIANIE_PODMIOTU,
    _ZDANIE_ULGI_BEZ_ZAZNACZENIA,
    EkranProfileUbezpieczeniowe,
    _OkresUbezpieczeniaDialog,
    _ProfilUbezpieczonegoDialog,
    _PodstawaMzpDialog,
    _PodstawaOkresuDialog,
    _SkladkaRecznaDialog,
    _UlgaDialog,
    _UsunOkresDialog,
    _UsunUlgeDialog,
    _ZamknijOkresDialog,
)
from eliczydlo.gui.dialogi_ubezpieczenie import (
    PoprawOsobeDialog,
    PoprawPodstaweEtatuDialog,
    UsunPodstaweEtatuDialog,
)
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import wplaty
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.udawane_lacze_zdalne import WatekZdalnyTestowy

ROK = 2026


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=None):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    if przygotuj is not None:
        przygotuj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek, sciezka_bazy


@pytest.fixture
def zamknij_watek():
    """Zatrzymuje wątki, które test uruchomił sam: żywy wątek przy końcu procesu przerywa Pythona kodem 134."""
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _zapisz_osobe_wprost(
    conn,
    *,
    imie: str = "Anna",
    nazwisko: str = "Testowa",
    pesel: str = "87010112349",
    rola: str = "wlasciciel",
) -> int:
    return podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie=imie, nazwisko=nazwisko, pesel=pesel, rola=rola
    )


def _zapisz_okres_wprost(
    conn,
    *,
    ubezpieczony_id: int,
    kod_tytulu: str = "051100",
    obowiazuje_od: date = date(2026, 1, 1),
    obowiazuje_do: date | None = None,
    podstawa_zdrowotnej: str = "dochod",
    zakres_skladek: tuple[str, ...] = ("emerytalne", "zdrowotne"),
    podstawa_deklarowana: str | None = None,
) -> int:
    return podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=ubezpieczony_id,
        kod_tytulu=kod_tytulu,
        obowiazuje_od=obowiazuje_od,
        obowiazuje_do=obowiazuje_do,
        podstawa_zdrowotnej=podstawa_zdrowotnej,
        podstawa_deklarowana=podstawa_deklarowana,
        zakres_skladek=zakres_skladek,
    )


def _pokaz_i_czekaj(qtbot, ekran: EkranProfileUbezpieczeniowe) -> None:
    qtbot.waitUntil(lambda: ekran._profile != () or ekran._werdykt_osoby.text() != "", timeout=5000)


# --- adaptery `polecenia.py` (mutacja + odczyt wprost, bez ekranu) ---


def test_dialog_okresu_nie_ma_pola_podstawy_z_etatu(qtbot):
    """Podstawa z etatu idzie do kartoteki podstaw, nie do okresu, więc dialog okresu
    jej nie zbiera."""
    dialog = _OkresUbezpieczeniaDialog("Anna Testowa", parent=None)
    qtbot.addWidget(dialog)
    assert not hasattr(dialog, "_podstawa_er_z_etatu")


def test_dialog_podstawy_z_etatu_odczytuje_miesiace_i_kwote(qtbot):
    dialog = PodstawaEtatuDialog("Anna Testowa", parent=None)
    qtbot.addWidget(dialog)
    dialog._miesiac_od.setText(" 2027-01 ")
    dialog._kwota.setText(" 4950,00 ")
    assert dialog.miesiac_od() == "2027-01"
    assert dialog.miesiac_do() is None  # domyślnie okno trwa
    assert dialog.kwota() == "4950,00"

    dialog._trwa.setChecked(False)
    dialog._miesiac_do.setText(" 2027-06 ")
    assert dialog.miesiac_do() == "2027-06"


def test_adapter_zapisz_podstawe_etatu_mutuje(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_osoby = _zapisz_osobe_wprost(conn)
    komunikat = polecenia.zapisz_podstawe_etatu(
        cfg, conn, kontekst=kontekst_testowy(), ubezpieczony_id=id_osoby,
        miesiac_od="2026-07", miesiac_do=None, kwota_tekst="4806,00",
    )
    zapisane = conn.execute(
        "SELECT id, miesiac_od, miesiac_do, kwota FROM podstawa_etatu"
    ).fetchall()
    conn.close()
    # Adapter zwraca komunikat usługi, a nie id: bez miesięcy do korekty to sam opis zapisu.
    assert komunikat.startswith("Zapisano podstawę z etatu od 2026-07 do bez końca (okno nr ")
    assert [tuple(w)[1:] for w in zapisane] == [("2026-07", None, "4806.00")]


def test_adapter_zapisz_profil_ubezpieczonego_mutuje(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_osoby = polecenia.zapisz_profil_ubezpieczonego(
        cfg, conn, kontekst=kontekst_testowy(), imie="Anna", nazwisko="Testowa",
        pesel="87010112349", rola="wlasciciel",
    )
    assert id_osoby > 0

    profile = polecenia.pobierz_dane_profili_ubezpieczeniowych(
        cfg, conn, kontekst=kontekst_testowy(), na_dzien=date(2026, 6, 1)
    )
    assert len(profile) == 1
    assert profile[0].imie == "Anna"
    assert profile[0].pesel_zamaskowany == "870101•••••"
    assert profile[0].okresy == ()
    conn.close()


def test_adapter_zapisz_profil_ubezpieczonego_pesel_zduplikowany_przechodzi_przez_wrapper_bez_zmian(
    watek_gotowy,
):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_osobe_wprost(conn, pesel="87010112349")

    with pytest.raises(PodatkiError):
        polecenia.zapisz_profil_ubezpieczonego(
            cfg, conn, kontekst=kontekst_testowy(), imie="Inna", nazwisko="Osoba",
            pesel="87010112349", rola="pracownik",
        )
    conn.close()


def test_adapter_zapisz_okres_ubezpieczenia_mutuje(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_osoby = _zapisz_osobe_wprost(conn)

    id_okresu = polecenia.zapisz_okres_ubezpieczenia(
        cfg, conn, kontekst=kontekst_testowy(), ubezpieczony_id=id_osoby,
        kod_tytulu="05 11 00", obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None, zakres_skladek=("emerytalne", "zdrowotne"),
        podstawa_zdrowotnej="dochod",
    )
    assert id_okresu > 0

    profile = polecenia.pobierz_dane_profili_ubezpieczeniowych(
        cfg, conn, kontekst=kontekst_testowy(), na_dzien=date(2026, 6, 1)
    )
    assert len(profile[0].okresy) == 1
    okres = profile[0].okresy[0]
    assert okres.kod_tytulu == "05 11 00"  # sformatowany do czytania
    assert okres.kod_tytulu_opis == (
        "Osoba współpracująca z osobą prowadzącą pozarolniczą działalność "
        "oraz osobą fizyczną, o której mowa w art. 18 ust. 1 ustawy z 6.03.2018 r. "
        "Prawo przedsiębiorców (nie tytuł właściciela działalności)"
    )
    assert okres.biezacy is True
    conn.close()


def test_adapter_zapisz_okres_ubezpieczenia_nakladajacego_sie_przechodzi_przez_wrapper_bez_zmian(
    watek_gotowy,
):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_osoby = _zapisz_osobe_wprost(conn)
    _zapisz_okres_wprost(conn, ubezpieczony_id=id_osoby, obowiazuje_od=date(2026, 1, 1))

    with pytest.raises(PodatkiError):
        polecenia.zapisz_okres_ubezpieczenia(
            cfg, conn, kontekst=kontekst_testowy(), ubezpieczony_id=id_osoby,
            kod_tytulu="051100", obowiazuje_od_tekst="2026-03-01",
            obowiazuje_do_tekst=None, zakres_skladek=("emerytalne",),
            podstawa_zdrowotnej="dochod",
        )
    conn.close()


def test_adapter_zapisz_ulge_skladkowa_mutuje(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_osoby = _zapisz_osobe_wprost(conn)
    id_okresu = _zapisz_okres_wprost(conn, ubezpieczony_id=id_osoby)

    komunikat_ulgi = polecenia.zapisz_ulge_skladkowa(
        cfg, conn, kontekst=kontekst_testowy(), okres_ubezpieczenia_id=id_okresu,
        rodzaj="maly_zus_plus", obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst="2026-12-31", podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń",
        byly_pracodawca=None,
    )
    assert komunikat_ulgi.startswith("Zapisano ulgę składkową nr ")

    profile = polecenia.pobierz_dane_profili_ubezpieczeniowych(
        cfg, conn, kontekst=kontekst_testowy(), na_dzien=date(2026, 6, 1)
    )
    ulgi = profile[0].okresy[0].ulgi
    assert len(ulgi) == 1
    assert ulgi[0].rodzaj == "maly_zus_plus"
    conn.close()


def test_adapter_zapisz_ulge_skladkowa_na_start_bez_daty_konca_przechodzi_przez_wrapper_bez_zmian(
    watek_gotowy,
):
    """`rodzaj='ulga_na_start'` bez `obowiazuje_do` odmawia — ulga nie
    może być otwarta bezterminowo (art. 18 ust. 1 ustawy — Prawo
    przedsiębiorców). Wybrany specjalnie, bo NIE wymaga znajomości
    aktualnej reguły `ULGA_NA_START_LIMIT_MIESIECY` — odmowa zapada
    zanim silnik w ogóle po nią sięgnie."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_osoby = _zapisz_osobe_wprost(conn)
    id_okresu = _zapisz_okres_wprost(conn, ubezpieczony_id=id_osoby)

    with pytest.raises(NieprawidloweDaneError):
        polecenia.zapisz_ulge_skladkowa(
            cfg, conn, kontekst=kontekst_testowy(), okres_ubezpieczenia_id=id_okresu,
            rodzaj="ulga_na_start", obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst=None, podstawa_prawna="art. 18 ust. 1 ustawy",
            byly_pracodawca=False,
        )
    conn.close()


def test_adapter_pobierz_historie_ubezpieczenia(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_osoby = polecenia.zapisz_profil_ubezpieczonego(
        cfg, conn, kontekst=kontekst_testowy(), imie="Anna", nazwisko="Testowa",
        pesel="87010112349", rola="wlasciciel",
    )

    historia = polecenia.pobierz_historie_ubezpieczenia(
        cfg, conn, id_osoby, kontekst=kontekst_testowy()
    )
    assert len(historia) == 1
    assert historia[0].operacja == "ubezpieczony_zapisany"
    conn.close()


# --- ekran ---


def test_ekran_pusty_pokazuje_werdykt(qtbot, watek_gotowy):
    cfg, watek, _ = watek_gotowy
    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)

    _pokaz_i_czekaj(qtbot, ekran)

    assert ekran._tabela_osoby.rowCount() == 0
    assert "Brak profili ubezpieczeniowych" in ekran._werdykt_osoby.text()
    assert not ekran._przycisk_historia.isEnabled()
    assert not ekran._przycisk_dodaj_okres.isEnabled()
    assert not ekran._przycisk_dodaj_ulge.isEnabled()


def _monkeypatch_dialog(monkeypatch, klasa, *, wynik: QDialog.DialogCode, **pola):
    monkeypatch.setattr(klasa, "exec", lambda self: wynik)
    for nazwa, wartosc in pola.items():
        monkeypatch.setattr(klasa, nazwa, lambda self, w=wartosc: w)


def test_hierarchia_trzech_akcji_z_ekranu_mutuje_i_odswieza_na_kazdym_poziomie(
    qtbot, watek_gotowy, monkeypatch
):
    """Dowód sedna: trzy przyciski, trzy adaptery, każdy odświeża
    dokładnie swój poziom tabeli — „Dodaj okres" nigdy nie tworzy osoby,
    „Dodaj ulgę" nigdy nie tworzy okresu. Gdyby ekran mieszał te trzy
    czynności (np. „Dodaj okres" cicho zakładał drugą osobę), tabela
    „Ubezpieczeni" urosłaby do dwóch wierszy zamiast zostać przy jednym —
    ten test by tego nie przepuścił."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    assert ekran._tabela_osoby.rowCount() == 0

    # 1) Dodaj profil ubezpieczonego
    _monkeypatch_dialog(
        monkeypatch, _ProfilUbezpieczonegoDialog,
        wynik=QDialog.DialogCode.Accepted,
        imie="Anna", nazwisko="Testowa", pesel="87010112349", rola="wlasciciel",
    )
    ekran._dodaj_profil()
    qtbot.waitUntil(lambda: ekran._tabela_osoby.rowCount() == 1, timeout=5000)
    assert ekran._tabela_okresy.rowCount() == 0  # osoba bez okresu — poziom 2 wciąż pusty
    # nic jeszcze nie zaznaczone — NIE „ta osoba nie ma okresu"
    # (to twierdzenie o KONKRETNEJ osobie, którą trzeba najpierw
    # zaznaczyć, żeby miało sens). Ekran domyka to do końca: nie
    # puste zdanie (goła ramka nie do odróżnienia od „sprawdzone i
    # puste"), tylko TRZECIE zdanie — o braku zaznaczenia.
    assert ekran._werdykt_okresy.text() == _ZDANIE_OKRESY_BEZ_ZAZNACZENIA

    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._przycisk_dodaj_okres.isEnabled(), timeout=5000)
    assert not ekran._przycisk_dodaj_ulge.isEnabled()  # brak okresu -> brak ulgi
    # Teraz
    # osoba JEST zaznaczona i JEST potwierdzone bez okresu — dowód od
    # strony zdania widocznego w widoku, nie liczby wierszy (wzorzec
    # `test_gui_dokumenty.py::test_panele_lezace_i_duplikaty_puste_
    # pokazuja_zdanie_nie_pusta_tabele`).
    assert "nie ma jeszcze żadnego okresu" in ekran._werdykt_okresy.text()

    # 2) Dodaj okres ubezpieczenia (dla TEJ osoby, nie nowej)
    _monkeypatch_dialog(
        monkeypatch, _OkresUbezpieczeniaDialog,
        wynik=QDialog.DialogCode.Accepted,
        kod_tytulu="05 11 00", obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None, zakres_skladek=("emerytalne", "zdrowotne"),
        podstawa_zdrowotnej="dochod",
    )
    ekran._dodaj_okres()
    qtbot.waitUntil(lambda: ekran._tabela_okresy.rowCount() == 1, timeout=5000)
    # Poziom 1 (osoby) NIETKNIĘTY przez akcję poziomu 2:
    assert ekran._tabela_osoby.rowCount() == 1
    assert ekran._tabela_ulgi.rowCount() == 0  # okres bez ulgi — poziom 3 wciąż pusty
    # okres właśnie przybył — zdanie „ta osoba nie ma okresu"
    # ma ZNIKNĄĆ (osoba.okresy niepuste). Poziom 3 nie ma jeszcze
    # zaznaczenia, więc od mówi o BRAKU ZAZNACZENIA zamiast milczeć.
    assert ekran._werdykt_okresy.text() == ""
    assert ekran._werdykt_ulgi.text() == _ZDANIE_ULGI_BEZ_ZAZNACZENIA

    ekran._tabela_okresy.selectRow(0)
    qtbot.waitUntil(lambda: ekran._przycisk_dodaj_ulge.isEnabled(), timeout=5000)
    # Okres zaznaczony, potwierdzony bez ulgi.
    assert "nie ma jeszcze żadnej ulgi" in ekran._werdykt_ulgi.text()

    # 3) Dodaj ulgę (dla TEGO okresu, nie nowego)
    _monkeypatch_dialog(
        monkeypatch, _UlgaDialog,
        wynik=QDialog.DialogCode.Accepted,
        rodzaj="maly_zus_plus", obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst="2026-12-31", podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń",
        byly_pracodawca=None,
    )
    ekran._dodaj_ulge()
    qtbot.waitUntil(lambda: ekran._tabela_ulgi.rowCount() == 1, timeout=5000)
    # Poziomy 1 i 2 NIETKNIĘTE przez akcję poziomu 3:
    assert ekran._tabela_osoby.rowCount() == 1
    assert ekran._tabela_okresy.rowCount() == 1
    assert ekran._tabela_ulgi.item(0, 0).text() == "maly_zus_plus"
    # ulga właśnie przybyła — zdanie „ten okres nie ma ulgi"
    # ma ZNIKNĄĆ.
    assert ekran._werdykt_ulgi.text() == ""

    conn = db.polacz(sciezka_bazy)
    profile = polecenia.pobierz_dane_profili_ubezpieczeniowych(
        cfg, conn, kontekst=kontekst_testowy(), na_dzien=date(2026, 6, 1)
    )
    assert len(profile) == 1
    assert len(profile[0].okresy) == 1
    assert len(profile[0].okresy[0].ulgi) == 1
    conn.close()


def test_tabela_okresow_pokazuje_podstawe_deklarowana(qtbot, watek_gotowy):
    """C114#4: kolumna „Podstawa deklarowana” w tabeli okresów pokazuje kwotę z bazy z przecinkiem.
    Ręcznie: 7341.25 zapisane w bazie to „7341,25” w oknie. Przed poprawką kolumny nie było."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    osoba_id = _zapisz_osobe_wprost(conn)
    _zapisz_okres_wprost(conn, ubezpieczony_id=osoba_id, podstawa_deklarowana="7341.25")
    conn.close()

    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_okresy.rowCount() == 1, timeout=5000)

    naglowki = [
        ekran._tabela_okresy.horizontalHeaderItem(k).text() for k in range(ekran._tabela_okresy.columnCount())
    ]
    assert ekran._tabela_okresy.item(0, naglowki.index("Podstawa deklarowana")).text() == "7341,25"


def test_historia_profilu_z_ekranu(qtbot, watek_gotowy, monkeypatch):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    polecenia.zapisz_profil_ubezpieczonego(
        cfg, conn, kontekst=kontekst_testowy(), imie="Anna", nazwisko="Testowa",
        pesel="87010112349", rola="wlasciciel",
    )
    conn.close()

    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._przycisk_historia.isEnabled(), timeout=5000)

    pokazane: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda parent, tytul, tekst, *a, **kw: pokazane.append(tekst),
    )
    ekran._pokaz_historie()
    qtbot.waitUntil(lambda: len(pokazane) == 1, timeout=5000)
    # Założenie przez adapter zapisuje wpis w dzienniku, więc okno pokazuje go, a nie „Brak wpisów historii”.
    assert "ubezpieczony_zapisany" in pokazane[0]


def test_podmiot_zmieniony_czysci_widok(qtbot, watek_gotowy):
    """Zmiana podmiotu:
    przełączenie podmiotu ma czyścić WSZYSTKIE trzy poziomy — tabele I
    zdania-werdykt — do stanu „jeszcze nic nie wiadomo", nigdy do
    gotowego zdania „ta osoba nie ma okresu"/„ten okres nie ma ulgi".
    Ten sam wzorzec co `test_gui_dokumenty.py::
    test_podmiot_zmieniony_czysci_widok`.

    Zmieniono tu KSZTAŁT stanu „jeszcze nic nie wiadomo":
     wyrażało go pustym napisem, a pusty napis nad pustą tabelą jest
    nie do odróżnienia od „sprawdzone i puste" — dokładnie ta luka, którą
     domyka: „zdanie
    prowadzące do akcji, nie «0 wyników»"). Trzy poziomy dostają trzy
    RÓŻNE zdania, bo mają trzy różne przyczyny pustki, i żadne z nich
    nadal nie twierdzi niczego o danych nowego podmiotu.

    MUTACJA-DOWOD: cele to trzy `setText` w
    `EkranProfileUbezpieczeniowe._podmiot_zmieniony`."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    osoba_id = _zapisz_osobe_wprost(conn)
    okres_id = _zapisz_okres_wprost(conn, ubezpieczony_id=osoba_id)
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=okres_id,
        rodzaj="maly_zus_plus",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń",
        byly_pracodawca=None,
    )
    conn.close()

    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    assert ekran._tabela_osoby.rowCount() == 1

    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_okresy.rowCount() == 1, timeout=5000)
    ekran._tabela_okresy.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_ulgi.rowCount() == 1, timeout=5000)
    assert ekran._werdykt_okresy.text() == ""
    assert ekran._werdykt_ulgi.text() == ""

    ekran._podmiot_zmieniony(NIP_TESTOWY)

    assert ekran._tabela_osoby.rowCount() == 0
    assert ekran._werdykt_osoby.text() == _ZDANIE_PO_ZMIANIE_PODMIOTU
    assert ekran._tabela_okresy.rowCount() == 0
    assert ekran._werdykt_okresy.text() == _ZDANIE_OKRESY_BEZ_ZAZNACZENIA
    assert ekran._tabela_ulgi.rowCount() == 0
    assert ekran._werdykt_ulgi.text() == _ZDANIE_ULGI_BEZ_ZAZNACZENIA
    # Żadne z trzech zdań nie ma prawa twierdzić czegokolwiek o DANYCH
    # nowego podmiotu — pułapka. Trzy negatywne asercje na frazy,
    # które by to robiły.
    for werdykt in (ekran._werdykt_osoby, ekran._werdykt_okresy, ekran._werdykt_ulgi):
        assert "Brak profili ubezpieczeniowych" not in werdykt.text()
        assert "nie ma jeszcze żadnego okresu" not in werdykt.text()
        assert "nie ma jeszcze żadnej ulgi" not in werdykt.text()
    assert not ekran._przycisk_historia.isEnabled()
    assert not ekran._przycisk_dodaj_okres.isEnabled()
    assert not ekran._przycisk_dodaj_ulge.isEnabled()


# --- Stan 3 (pusty pierwotny) na tabelach zależnych ---------


def test_tabele_zalezne_bez_zaznaczenia_maja_zdanie_nie_gola_ramke(qtbot, watek_gotowy):
    """Stan 3 na dwóch
    tabelach ZALEŻNYCH od zaznaczenia wyżej.

    Ekran ma hierarchię osoba -> okres -> ulga.
    Zaraz po wczytaniu profili nic nie jest zaznaczone, więc obie niższe
    tabele stoją puste — i przed stały puste MILCZĄC, nie do
    odróżnienia od „sprawdzone: ta osoba nie ma okresów". Dowód od strony
    właściciela: dane W BAZIE SĄ (osoba, okres i ulga zasiane niżej), a
    mimo to obie tabele są puste — jedyne, co je tłumaczy, to zdanie.

    MUTACJA-DOWOD: cele to `_werdykt_okresy.setText` w gałęzi
    `osoba is None` metody `_wypelnij_okresy` i `_werdykt_ulgi.setText
    ` w gałęzi `okres is None` metody `_wypelnij_ulgi`."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    osoba_id = _zapisz_osobe_wprost(conn)
    okres_id = _zapisz_okres_wprost(conn, ubezpieczony_id=osoba_id)
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=okres_id,
        rodzaj="maly_zus_plus",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=date(2026, 12, 31),
        podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń",
        byly_pracodawca=None,
    )
    conn.close()

    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    assert ekran._tabela_osoby.rowCount() == 1, "kontrola pozytywna: dane w bazie SĄ"
    assert ekran._tabela_okresy.rowCount() == 0
    assert ekran._tabela_ulgi.rowCount() == 0
    assert ekran._werdykt_okresy.text() == _ZDANIE_OKRESY_BEZ_ZAZNACZENIA
    assert ekran._werdykt_ulgi.text() == _ZDANIE_ULGI_BEZ_ZAZNACZENIA
    # Zdania mają PROWADZIĆ DO AKCJI: nazwać, co zrobić, i w której
    # tabeli — nie orzekać o danych, których właściciel nie wybrał.
    assert "Zaznacz osobę" in ekran._werdykt_okresy.text()
    assert "Zaznacz okres" in ekran._werdykt_ulgi.text()

    # I znikają dokładnie wtedy, gdy zaznaczenie się pojawia — poziom po
    # poziomie, nie oba naraz.
    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_okresy.rowCount() == 1, timeout=5000)
    assert ekran._werdykt_okresy.text() == ""
    assert ekran._werdykt_ulgi.text() == _ZDANIE_ULGI_BEZ_ZAZNACZENIA

    ekran._tabela_okresy.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_ulgi.rowCount() == 1, timeout=5000)
    assert ekran._werdykt_ulgi.text() == ""


def test_osoba_bez_okresu_dostaje_zdanie_prowadzace_do_akcji_ze_skutkiem(
    qtbot, watek_gotowy
):
    """Stan 3 z ZAZNACZONĄ osobą — inna przyczyna pustki niż brak
    zaznaczenia, więc inne zdanie. Zdanie ma prowadzić do akcji, a nie
    tylko stwierdzać fakt: ma nazwać przycisk ORAZ skutek zaniechania
    (bez okresu program nie zna kodu tytułu i odmówi wyliczenia składki
    — to jest stan pierwszoplanowy tego ekranu).

    MUTACJA-DOWOD: cel to treść `_werdykt_okresy.setText` w
    gałęzi `not osoba.okresy` metody `_wypelnij_okresy`."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_osobe_wprost(conn)  # osoba BEZ okresu
    conn.close()

    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    assert ekran._tabela_osoby.rowCount() == 1

    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._przycisk_dodaj_okres.isEnabled(), timeout=5000)

    tekst = ekran._werdykt_okresy.text()
    assert "nie ma jeszcze żadnego okresu" in tekst
    assert "Dodaj okres ubezpieczenia" in tekst, "zdanie nie prowadzi do akcji"
    assert "odmówi wyliczenia składki" in tekst, "zdanie nie nazywa skutku"
    # I nie jest zdaniem o braku zaznaczenia — osoba JEST zaznaczona.
    assert tekst != _ZDANIE_OKRESY_BEZ_ZAZNACZENIA


def test_adapter_zapisz_skladke_reczna_mutuje(watek_gotowy):
    """Adapter składki ręcznej zapisuje wiersz dla odmowanego miesiąca, tak jak
    okno i strona, które wołają tę samą funkcję."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_osoby = _zapisz_osobe_wprost(conn)
    # Mały ZUS Plus od połowy miesiąca to odmowa, za którą wpisuje się kwotę ręcznie.
    okres_id = podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=id_osoby,
        kod_tytulu="059000",
        obowiazuje_od=date(2026, 7, 13),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None,
        zakres_skladek=("emerytalne", "zdrowotne"),
    )
    podatki_ubezpieczenie.zapisz_ulge(
        conn,
        okres_ubezpieczenia_id=okres_id,
        rodzaj="maly_zus_plus",
        obowiazuje_od=date(2026, 7, 13),
        obowiazuje_do=None,
        podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń społecznych",
        byly_pracodawca=None,
    )

    # Podstawa Małego ZUS Plus jest na rok (migracja 0251), więc idzie osobną czynnością.
    polecenia.zapisz_podstawe_mzp(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        ubezpieczony_id=id_osoby,
        rok=2026,
        kwota_tekst="2465,76",
        potwierdzam_korekte_dra=False,
    )
    komunikat = polecenia.zapisz_skladke_reczna(
        cfg, conn, kontekst=kontekst_testowy(), miesiac="2026-07", kwota_tekst="1234,56",
    )
    wiersze = conn.execute("SELECT miesiac, kwota FROM skladka_reczna_miesiaca").fetchall()
    conn.close()
    # Adapter zwraca komunikat z usługi (okno pokazuje go w `QMessageBox`), nie identyfikator wiersza.
    assert komunikat.startswith("Zapisano składki za 2026-07: 1234.56 zł (wpis nr ")
    assert [tuple(w) for w in wiersze] == [("2026-07", "1234.56")]


# --- etykieta roli „pracownik" (osoba zgłaszana przez płatnika) ----------


def test_tabela_pokazuje_osobe_zglaszana_przez_platnika(qtbot, watek_gotowy):
    """Rola „pracownik" kryje każdą osobę zgłaszaną przez płatnika
    (pracownika, zleceniobiorcę, członka zarządu z powołaniem): rodzaj
    stosunku niesie `umowa_placowa.rodzaj`, nie rola. Kolumna „Rola"
    w tabeli osób pokazuje więc osobę zgłaszaną przez płatnika,
    nie „Pracownik"."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    try:
        _zapisz_osobe_wprost(conn, rola="pracownik")
    finally:
        conn.close()

    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)

    assert ekran._tabela_osoby.item(0, 3).text() == "Osoba zgłaszana przez płatnika"


def test_dialog_ulgi_ma_wakacje_skladkowe_i_wysyla_rodzaj(qtbot):
    """Ulga z art. 17a jest w formularzu „Dodaj ulgę” z tą samą nazwą rodzaju co
    w CLI i w web, a okno wysyła ją bez zmiany."""
    dialog = _UlgaDialog("okres 12.2026")
    qtbot.addWidget(dialog)
    indeks = dialog._rodzaj.findData("wakacje_skladkowe")
    assert indeks != -1
    assert dialog._rodzaj.itemText(indeks) == "Wakacje składkowe (art. 17a)"
    dialog._rodzaj.setCurrentIndex(indeks)
    assert dialog._rodzaj.currentData() == "wakacje_skladkowe"


def test_dialog_profilu_odczytuje_rola_pracownik_z_etykieta_zglaszanej(qtbot):
    """Formularz „Dodaj profil ubezpieczonego" ma pozycję o tej samej
    etykiecie co tabela, a wysyła dalej niezmienioną wartość „pracownik"."""
    dialog = _ProfilUbezpieczonegoDialog()
    qtbot.addWidget(dialog)
    indeks = dialog._rola.findData("pracownik")
    assert indeks != -1
    assert dialog._rola.itemText(indeks) == "Osoba zgłaszana przez płatnika"
    dialog._rola.setCurrentIndex(indeks)
    assert dialog.rola() == "pracownik"


def test_dialog_ulgi_domyslnie_bez_odpowiedzi_o_pracodawce(qtbot):
    """Formularz ulgi nie zapisuje „nie” bez wyboru właściciela: domyślna pozycja to brak odpowiedzi,
    a odpowiedź „tak” trafia do zapisu jako prawda."""
    from eliczydlo.gui.screens.profile_ubezpieczeniowe import _UlgaDialog

    dialog = _UlgaDialog("050000")
    qtbot.addWidget(dialog)
    assert dialog.byly_pracodawca() is None

    dialog._byly_pracodawca.setCurrentIndex(dialog._byly_pracodawca.findData("tak"))
    assert dialog.byly_pracodawca() is True

    dialog._byly_pracodawca.setCurrentIndex(dialog._byly_pracodawca.findData("nie"))
    assert dialog.byly_pracodawca() is False


def test_przycisk_podstawa_z_etatu_zapisuje_wiersz_i_dziennik(qtbot, watek_gotowy, monkeypatch):
    """„+ Podstawa z etatu…” przy zaznaczonej osobie: po zatwierdzeniu dialogu przez WatekBazy
    powstaje wiersz `podstawa_etatu` i wpis dziennika `podstawa_etatu_zapisana`. Kwota 4806,00 za
    lipiec 2026 jak w `test_adapter_zapisz_podstawe_etatu_mutuje`, bo to stawka, którą program przyjmuje."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_osobe_wprost(conn)
    conn.close()

    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._przycisk_dodaj_podstawe.isEnabled(), timeout=5000)

    _monkeypatch_dialog(
        monkeypatch, PodstawaEtatuDialog,
        wynik=QDialog.DialogCode.Accepted,
        miesiac_od="2026-07", miesiac_do=None, kwota="4806,00",
    )
    ekran._przycisk_dodaj_podstawe.click()

    def wiersze(sql: str) -> list[tuple]:
        c = db.polacz(sciezka_bazy)
        try:
            return [tuple(w) for w in c.execute(sql).fetchall()]
        finally:
            c.close()

    qtbot.waitUntil(
        lambda: wiersze("SELECT miesiac_od, miesiac_do, kwota FROM podstawa_etatu") == [("2026-07", None, "4806.00")],
        timeout=5000,
    )
    assert wiersze(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'podstawa_etatu_zapisana'"
    ) == [(1,)]


def test_przycisk_podstawa_mzp_zapisuje_wiersz_i_dziennik(qtbot, watek_gotowy, monkeypatch):
    """„+ Podstawa Małego ZUS Plus na rok…” przy zaznaczonej osobie: po zatwierdzeniu dialogu powstaje
    wiersz `podstawa_mzp_roku` i wpis dziennika `podstawa_mzp_zapisana` (C064#2 / C065#2)."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _zapisz_osobe_wprost(conn)
    conn.close()

    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._przycisk_mzp.isEnabled(), timeout=5000)

    _monkeypatch_dialog(
        monkeypatch, _PodstawaMzpDialog,
        wynik=QDialog.DialogCode.Accepted, rok=2027, kwota="4000,00",
    )
    ekran._przycisk_mzp.click()

    def wiersze(sql: str) -> list[tuple]:
        c = db.polacz(sciezka_bazy)
        try:
            return [tuple(w) for w in c.execute(sql).fetchall()]
        finally:
            c.close()

    qtbot.waitUntil(
        lambda: wiersze("SELECT rok, kwota FROM podstawa_mzp_roku") == [(2027, "4000.00")],
        timeout=5000,
    )
    assert wiersze(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'podstawa_mzp_zapisana'"
    ) == [(1,)]


def test_dialog_mzp_odmawia_roku_innego_niz_cztery_cyfry_i_zostaje_otwarty(qtbot, monkeypatch):
    """Rok z dopiskiem („2027 r.”) nie dochodzi do `int()` dopiero po zablokowaniu ekranu: OK odmawia
    ostrzeżeniem, dialog nie zamyka się i zostawia wpisane dane.

    MUTACJA-DOWOD: usunięcie sprawdzenia `[0-9]{4}` przepuszcza „2027 r.” do `accept()` i asercja o odmowie czerwieni."""
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *_a, **_k: ostrzezenia.append(tekst))
    dialog = _PodstawaMzpDialog("Jan Testowy")
    qtbot.addWidget(dialog)
    dialog._rok.setText("2027 r.")
    dialog._kwota.setText("4000,00")

    dialog._sprobuj_zaakceptowac()

    assert ostrzezenia == ["Rok podaj czterema cyframi, np. 2027 (bez „r.”)."]
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog._rok.text() == "2027 r."
    assert dialog._kwota.text() == "4000,00"


def test_dialog_mzp_czyta_rok_czterema_cyframi_jako_liczbe(qtbot):
    dialog = _PodstawaMzpDialog("Jan Testowy")
    qtbot.addWidget(dialog)
    dialog._rok.setText(" 2027 ")

    assert dialog.rok() == 2027


# --- okno zdalne: trzy nowe czynności przechodzą przez łącze (F04-1, lista ZAPISY) ---


@pytest.fixture
def watek_zdalny(qtbot, tmp_path, pomost_zadan):
    """Okno połączone z serwerem testowym: zapisy idą przez łącze, a nie przez `WatekBazy`."""
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy", "data_urodzenia": date(1980, 1, 1)},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
            "backup": {"zrzuty_katalog_lokalny": "dane/backup"},
        },
    )
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    conn_setup.close()

    watek = WatekZdalnyTestowy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    # Błędy zleceń czyta test z pomostu, nie okno.
    watek.router_bledow.ustaw_domyslnego(lambda _id, _wyjatek: None)
    with qtbot.waitSignal(watek.gotowy, timeout=60000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait(30000)


def test_przycisk_podstawa_mzp_w_oknie_zdalnym_zapisuje_na_serwerze(qtbot, watek_zdalny, monkeypatch):
    """„+ Podstawa Małego ZUS Plus na rok…” w oknie zdalnym nie kończy się odmową „nie jest na żadnej
    liście wywołań zdalnych”: wiersz `podstawa_mzp_roku` powstaje w bazie serwera."""
    cfg, watek, sciezka_bazy = watek_zdalny
    conn = db.polacz(sciezka_bazy)
    _zapisz_osobe_wprost(conn)
    conn.close()

    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._przycisk_mzp.isEnabled(), timeout=10000)

    _monkeypatch_dialog(
        monkeypatch, _PodstawaMzpDialog,
        wynik=QDialog.DialogCode.Accepted, rok=2027, kwota="4000,00",
    )
    ekran._przycisk_mzp.click()

    def wiersze_serwera(sql: str) -> list[tuple]:
        c = db.polacz(sciezka_bazy)
        try:
            return [tuple(w) for w in c.execute(sql).fetchall()]
        finally:
            c.close()

    qtbot.waitUntil(
        lambda: wiersze_serwera("SELECT rok, kwota FROM podstawa_mzp_roku") == [(2027, "4000.00")],
        timeout=10000,
    )


def test_dialog_ulgi_nie_przyjmuje_dzisiejszej_daty_konca_bez_wyboru(qtbot, monkeypatch):
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: ostrzezenia.append(a[2]))
    dialog = _UlgaDialog("okres 12.2026")
    qtbot.addWidget(dialog)
    dialog._obowiazuje_od.setDate(QDate(2026, 1, 1))
    dialog._podstawa_prawna.setText("art. 18a u.s.u.s.")

    dialog._sprobuj_zaakceptowac()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert "datę końca" in ostrzezenia[0]

    dialog._obowiazuje_do._otwarty.setChecked(True)
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_podpowiedz_podstawy_z_etatu_nie_mowi_o_minimum_jako_dolnej_granicy(qtbot):
    """C137#7: podstawa z etatu poniżej minimum jest prawdziwą kwotą (art. 9 ust. 1a u.s.u.s.), a program
    odmawia obliczenia tego miesiąca, a nie wpisu. Przed poprawką podpowiedź mówiła „nie niższa niż
    minimalne wynagrodzenie”, czyli zachęcała do wpisania minimum (zbieg z samą zdrowotną zostawał bez składek)."""
    dialog = PodstawaEtatuDialog("Jan Kowalski")
    qtbot.addWidget(dialog)

    podpowiedz = dialog._kwota.placeholderText()
    assert "nie niższa" not in podpowiedz
    assert "rzeczywista podstawa z etatu" in podpowiedz
    assert "program odmawia" in podpowiedz


def test_dialog_podstawy_z_etatu_nie_gubi_miesiaca_konca_przy_zaznaczonym_trwa(qtbot, monkeypatch):
    """Wpisany miesiąc końca przy zaznaczonym „Okno trwa” był po cichu pomijany (dialog zwracał `None`).
    Teraz OK odmawia z komunikatem i dialog nie zamyka się na oknie bez końca."""
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: ostrzezenia.append(a[2]))
    dialog = PodstawaEtatuDialog("Anna Testowa", parent=None)
    qtbot.addWidget(dialog)
    dialog._miesiac_od.setText("2027-01")
    dialog._kwota.setText("4950,00")
    dialog._trwa.setChecked(False)
    dialog._miesiac_do.setText("2027-03")
    dialog._trwa.setChecked(True)

    dialog._sprobuj_zaakceptowac()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert "Odznacz jedno z dwóch" in ostrzezenia[0]

    dialog._trwa.setChecked(False)
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.miesiac_do() == "2027-03"


def test_dialog_okresu_nie_przyjmuje_dzisiejszej_daty_konca_bez_wyboru(qtbot, monkeypatch):
    """Zatwierdzenie okresu bez ruszania dat nie zapisuje okresu jednodniowego od dziś do dziś:
    dialog pyta o datę końca albo o „bez daty końca”."""
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: ostrzezenia.append(a[2]))
    dialog = _OkresUbezpieczeniaDialog("Anna Testowa")
    qtbot.addWidget(dialog)
    dialog._obowiazuje_od.setDate(QDate(2026, 1, 1))
    dialog._kod_tytulu.setText("05 10 00")
    dialog._lista_skladek.item(0).setCheckState(Qt.CheckState.Checked)

    dialog._sprobuj_zaakceptowac()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert "datę końca" in ostrzezenia[0]

    dialog._obowiazuje_do._otwarty.setChecked(True)
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_okres_bez_wybranej_daty_poczatku_nie_przyjmuje_sie(qtbot, monkeypatch):
    """Początek okresu startuje pusty. Dialog z kompletem pól (kod tytułu, składka, koniec „bez daty końca”)
    bez daty początku nie zamyka się i ostrzega o dacie; po wybraniu 1.01.2027 przechodzi i zwraca datę ISO.
    MUTACJA: przywróć `QDate.currentDate()` jako początek w `_OkresUbezpieczeniaDialog` — test czerwienieje."""
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: ostrzezenia.append(a[2]))
    dialog = _OkresUbezpieczeniaDialog("Anna Testowa")
    qtbot.addWidget(dialog)
    assert not dialog._obowiazuje_od.wybrano()
    dialog._kod_tytulu.setText("05 10 00")
    dialog._lista_skladek.item(0).setCheckState(Qt.CheckState.Checked)
    dialog._obowiazuje_do._otwarty.setChecked(True)

    dialog._sprobuj_zaakceptowac()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert "początku" in ostrzezenia[0]

    dialog._obowiazuje_od.setDate(QDate(2027, 1, 1))
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.obowiazuje_od_tekst() == "2027-01-01"


def test_ulga_bez_wybranej_daty_poczatku_nie_przyjmuje_sie(qtbot, monkeypatch):
    """Ulga ma ten sam warunek co okres: bez daty początku odmowa z ostrzeżeniem, po dacie zapis przechodzi.
    MUTACJA: przywróć `QDate.currentDate()` jako początek w `_UlgaDialog` — test czerwienieje."""
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: ostrzezenia.append(a[2]))
    dialog = _UlgaDialog("okres 12.2026")
    qtbot.addWidget(dialog)
    assert not dialog._obowiazuje_od.wybrano()
    dialog._podstawa_prawna.setText("art. 18a u.s.u.s.")
    dialog._obowiazuje_do._otwarty.setChecked(True)

    dialog._sprobuj_zaakceptowac()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert "początku" in ostrzezenia[0]

    dialog._obowiazuje_od.setDate(QDate(2027, 1, 1))
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.obowiazuje_od_tekst() == "2027-01-01"


def test_dialog_okresu_z_podstawa_z_przecinkiem_zapisuje_okres(qtbot, watek_gotowy):
    """Podpowiedź pola mówi „np. 5652,00”: kwota wpisana tak przechodzi z dialogu do zapisu
    i trafia do bazy jako 5652.00."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_osoby = _zapisz_osobe_wprost(conn)
    dialog = _OkresUbezpieczeniaDialog("Anna Testowa")
    qtbot.addWidget(dialog)
    dialog._podstawa_deklarowana.setText("5652,00")

    id_okresu = polecenia.zapisz_okres_ubezpieczenia(
        cfg, conn, kontekst=kontekst_testowy(), ubezpieczony_id=id_osoby,
        kod_tytulu="05 11 00", obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None, zakres_skladek=("emerytalne", "zdrowotne"),
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=dialog.podstawa_deklarowana() or None,
    )
    zapisana = conn.execute(
        "SELECT podstawa_deklarowana FROM okres_ubezpieczenia WHERE id = ?", (id_okresu,)
    ).fetchone()[0]
    assert zapisana == "5652.00"
    conn.close()


def test_usuniecie_ulgi_z_ekranu_kasuje_wiersz_w_bazie(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    """„Usuń ulgę…" na ekranie bierze numer ulgi z widoku (`UlgaSkladkowa.id`) i kasuje wiersz
    `ulga_skladkowa`. Bez numeru w widoku slot rzuca AttributeError i ulga zostaje w bazie."""

    def przygotuj(conn):
        osoba = _zapisz_osobe_wprost(conn)
        okres = _zapisz_okres_wprost(conn, ubezpieczony_id=osoba)
        podatki_ubezpieczenie.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=okres,
            rodzaj="ulga_na_start",
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=date(2026, 6, 30),
            podstawa_prawna="art. 18 ust. 1 ustawy — Prawo przedsiębiorców",
            byly_pracodawca=False,
        )

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=przygotuj)
    zamknij_watek.append(watek)
    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_okresy.rowCount() == 1, timeout=5000)
    ekran._tabela_okresy.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_ulgi.rowCount() == 1, timeout=5000)
    ekran._tabela_ulgi.selectRow(0)
    _monkeypatch_dialog(
        monkeypatch, _UsunUlgeDialog,
        wynik=QDialog.DialogCode.Accepted,
        potwierdzam_korekte_dra=False,
    )

    ekran._usun_ulge()

    qtbot.waitUntil(lambda: ekran._tabela_ulgi.rowCount() == 0, timeout=5000)
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT COUNT(*) FROM ulga_skladkowa").fetchone()[0] == 0
    finally:
        conn.close()


def test_usun_ulge_aktywny_tylko_przy_zaznaczonej_uldze(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """„Usuń ulgę…” jest aktywny dopiero po zaznaczeniu wiersza ulgi. Zaznaczony okres bez zaznaczonej ulgi
    dawał przycisk, który po kliknięciu nic nie robił.

    MUTACJA-DOWOD: przywrócenie `okres is not None and bool(okres.ulgi)` w `_wypelnij_ulgi` zapala przycisk przy
    samym okresie i pierwsza asercja czerwieni się."""

    def przygotuj(conn):
        osoba = _zapisz_osobe_wprost(conn)
        okres = _zapisz_okres_wprost(conn, ubezpieczony_id=osoba)
        podatki_ubezpieczenie.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=okres,
            rodzaj="ulga_na_start",
            obowiazuje_od=date(2026, 1, 1),
            obowiazuje_do=date(2026, 6, 30),
            podstawa_prawna="art. 18 ust. 1 ustawy — Prawo przedsiębiorców",
            byly_pracodawca=False,
        )

    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=przygotuj)
    zamknij_watek.append(watek)
    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_okresy.rowCount() == 1, timeout=5000)
    ekran._tabela_okresy.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_ulgi.rowCount() == 1, timeout=5000)

    assert not ekran._przycisk_usun_ulge.isEnabled()

    ekran._tabela_ulgi.selectRow(0)

    assert ekran._przycisk_usun_ulge.isEnabled()


@pytest.fixture(params=["watek_gotowy", "watek_zdalny"])
def watek_okna(request):
    """R070#2: przyciski okresu i składki sprawdza się w oknie lokalnym i zdalnym (ten sam ekran, dwa wątki)."""
    return request.getfixturevalue(request.param)


def _okres_z_wplata_za_czerwiec(sciezka_bazy) -> int:
    """Osoba z okresem od 1.01.2026 i zapłaconą składką zdrowotną za czerwiec: miesiąc rozliczony w okresie."""
    conn = db.polacz(sciezka_bazy)
    try:
        osoba = _zapisz_osobe_wprost(conn)
        okres = _zapisz_okres_wprost(conn, ubezpieczony_id=osoba)
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            data_wplaty=date(2026, 7, 10),
            okres="2026-06",
            kwota=Decimal("432.54"),
        )
    finally:
        conn.close()
    return okres


def _wiersze_bazy(sciezka_bazy, sql: str) -> list[tuple]:
    conn = db.polacz(sciezka_bazy)
    try:
        return [tuple(w) for w in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def _ekran_z_zaznaczonym_okresem(qtbot, cfg, watek) -> EkranProfileUbezpieczeniowe:
    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_okresy.rowCount() == 1, timeout=5000)
    ekran._tabela_okresy.selectRow(0)
    return ekran


def test_przycisk_zamknij_okres_zapisuje_do_po_potwierdzeniu_korekty(qtbot, watek_okna, monkeypatch):
    """R070#2: „Zamknij okres…” przy miesiącu rozliczonym (czerwiec, składka zapłacona), który wypada częściowo
    w okresie. Usiłując bez potwierdzenia korekty DRA usługa odmawia i nic nie zmienia. Przycisk z zaznaczonym polem
    zapisuje `obowiazuje_do` = 2026-06-15, czyli ustanie od 16.06.2026. Ta sama droga co CLI i strona."""
    cfg, watek, sciezka_bazy = watek_okna
    okres = _okres_z_wplata_za_czerwiec(sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    try:
        with pytest.raises(NieprawidloweDaneError, match="korekty DRA"):
            polecenia.zamknij_okres_ubezpieczenia(
                cfg, conn, kontekst=kontekst_testowy(), okres_id=okres,
                obowiazuje_do_tekst="2026-06-15", potwierdzam_korekte_dra=False,
            )
    finally:
        conn.close()
    assert _wiersze_bazy(sciezka_bazy, "SELECT obowiazuje_do FROM okres_ubezpieczenia") == [(None,)]

    ekran = _ekran_z_zaznaczonym_okresem(qtbot, cfg, watek)
    _monkeypatch_dialog(
        monkeypatch, _ZamknijOkresDialog,
        wynik=QDialog.DialogCode.Accepted,
        do_tekst="2026-06-15", potwierdzam_korekte_dra=True,
    )
    ekran._zamknij_okres()

    qtbot.waitUntil(
        lambda: _wiersze_bazy(sciezka_bazy, "SELECT obowiazuje_do FROM okres_ubezpieczenia") == [("2026-06-15",)],
        timeout=5000,
    )


def test_przycisk_popraw_podstawe_okresu_zapisuje_po_potwierdzeniu_korekty(qtbot, watek_okna, monkeypatch):
    """R070#2: „Popraw podstawę okresu…” przy miesiącu rozliczonym. Bez potwierdzenia usługa odmawia i nic nie
    zmienia. Z zaznaczonym polem zapisuje 5652,00 zł jako 5652.00 w `podstawa_deklarowana` (ręcznie: ta sama kwota)."""
    cfg, watek, sciezka_bazy = watek_okna
    okres = _okres_z_wplata_za_czerwiec(sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    try:
        with pytest.raises(NieprawidloweDaneError, match="korekty DRA"):
            polecenia.popraw_podstawe_okresu(
                cfg, conn, kontekst=kontekst_testowy(), okres_id=okres,
                podstawa_tekst="5652,00", potwierdzam_korekte_dra=False,
            )
    finally:
        conn.close()
    assert _wiersze_bazy(sciezka_bazy, "SELECT podstawa_deklarowana FROM okres_ubezpieczenia") == [(None,)]

    ekran = _ekran_z_zaznaczonym_okresem(qtbot, cfg, watek)
    _monkeypatch_dialog(
        monkeypatch, _PodstawaOkresuDialog,
        wynik=QDialog.DialogCode.Accepted,
        podstawa="5652,00", potwierdzam_korekte_dra=True,
    )
    ekran._popraw_podstawe_okresu()

    qtbot.waitUntil(
        lambda: _wiersze_bazy(sciezka_bazy, "SELECT podstawa_deklarowana FROM okres_ubezpieczenia") == [("5652.00",)],
        timeout=5000,
    )


def test_popraw_podstawe_otwiera_sie_z_obecna_kwota_okresu(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    """Dialog „Popraw podstawę okresu” pokazuje zadeklarowane 5652,00 zł, zanim właściciel cokolwiek wpisze.
    Przed poprawką pole startowało puste, a OK bez wpisu kasowało deklarację.

    MUTACJA-DOWOD: powrót do pustego startu (`obecna_podstawa=""`) zostawia `otwarte` z pustym napisem i asercja czerwieni się."""

    def przygotuj(conn):
        osoba = _zapisz_osobe_wprost(conn)
        _zapisz_okres_wprost(conn, ubezpieczony_id=osoba, podstawa_deklarowana="5652.00")

    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=przygotuj)
    zamknij_watek.append(watek)
    ekran = _ekran_z_zaznaczonym_okresem(qtbot, cfg, watek)
    otwarte: list[str] = []

    def otworz(self):
        otwarte.append(self.podstawa())
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(_PodstawaOkresuDialog, "exec", otworz)
    ekran._popraw_podstawe_okresu()

    assert otwarte == ["5652,00"]


def test_okno_podstawy_z_kwota_i_usunieciem_odmawia_tym_samym_zdaniem_co_strona(qtbot, monkeypatch):
    """Kwota razem z zaznaczonym „Usuń zadeklarowaną podstawę” to odmowa w oknie, bez zamknięcia dialogu i bez
    wysłania do usługi. Zdanie to `ZDANIE_USUN_Z_KWOTA`, to samo co na stronie. Dane: obecna podstawa 5652,00, wpisana
    6019,80 i zaznaczone usunięcie. Pusta podstawa z zaznaczeniem przechodzi (usunięcie). Ręcznie: jedna odmowa, zero zaakceptowań."""
    from eliczydlo.klienci.polecenia import ZDANIE_USUN_Z_KWOTA

    dialog = _PodstawaOkresuDialog("Okres", obecna_podstawa="5652,00")
    qtbot.addWidget(dialog)
    ostrzezenia: list[str] = []
    zaakceptowane: list[bool] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: ostrzezenia.append(a[2]))
    monkeypatch.setattr(_PodstawaOkresuDialog, "accept", lambda self: zaakceptowane.append(True))

    dialog._podstawa.setText("6019,80")
    dialog._usun_deklaracje.setChecked(True)
    dialog._sprobuj_zaakceptowac()
    assert ostrzezenia == [ZDANIE_USUN_Z_KWOTA]
    assert zaakceptowane == []

    dialog._podstawa.setText("")
    dialog._sprobuj_zaakceptowac()
    assert zaakceptowane == [True]
    assert ostrzezenia == [ZDANIE_USUN_Z_KWOTA]


def test_popraw_podstawe_pusta_przy_deklaracji_odmawia_bez_zaznaczenia(qtbot, monkeypatch):
    """Pusta podstawa przy zadeklarowanej nie usuwa deklaracji po samym OK (Enter). Dialog odmawia, zostaje otwarty,
    a usunięcie wymaga zaznaczenia „Usuń zadeklarowaną podstawę”.

    MUTACJA-DOWOD: podpięcie OK wprost pod `accept` (jak przed poprawką) zamyka dialog przy pustym polu: asercja czerwieni się."""
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *_a, **_k: ostrzezenia.append(tekst))
    dialog = _PodstawaOkresuDialog("05 11 00, od 2026-01-01", "5652,00")
    qtbot.addWidget(dialog)
    dialog._podstawa.setText("")

    dialog._sprobuj_zaakceptowac()

    assert len(ostrzezenia) == 1
    assert dialog.result() != QDialog.DialogCode.Accepted

    dialog._usun_deklaracje.setChecked(True)
    dialog._sprobuj_zaakceptowac()

    assert len(ostrzezenia) == 1
    assert dialog.podstawa() == ""


def test_popraw_podstawe_pusta_bez_deklaracji_przechodzi(qtbot, monkeypatch):
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *_a, **_k: ostrzezenia.append(tekst))
    dialog = _PodstawaOkresuDialog("05 11 00, od 2026-01-01")
    qtbot.addWidget(dialog)

    dialog._sprobuj_zaakceptowac()

    assert ostrzezenia == []


def test_przycisk_skladki_za_miesiac_zapisuje_wiersz_skladki_recznej(qtbot, watek_okna, monkeypatch):
    """R070#2: „+ Składki za miesiąc…” zapisuje wiersz `skladka_reczna_miesiaca` za 2026-07 z kwotą 1234,56 zł
    (ręcznie: 1234.56, ta sama liczba co w test_adapter_zapisz_skladke_reczna_mutuje). Zasiew jak w tym
    teście: osoba z okresem Małego ZUS Plus od 13.07.2026 i podstawą MZP 2465,76 na 2026 rok; bez okresu
    usługa odmawia `podatki.brak_okresu_ubezpieczenia`, więc test nie sprawdzałby zapisu."""
    cfg, watek, sciezka_bazy = watek_okna
    conn = db.polacz(sciezka_bazy)
    try:
        id_osoby = _zapisz_osobe_wprost(conn)
        okres_id = podatki_ubezpieczenie.zapisz_okres(
            conn,
            ubezpieczony_id=id_osoby,
            kod_tytulu="059000",
            obowiazuje_od=date(2026, 7, 13),
            obowiazuje_do=None,
            podstawa_zdrowotnej="dochod",
            podstawa_deklarowana=None,
            zakres_skladek=("emerytalne", "zdrowotne"),
        )
        podatki_ubezpieczenie.zapisz_ulge(
            conn,
            okres_ubezpieczenia_id=okres_id,
            rodzaj="maly_zus_plus",
            obowiazuje_od=date(2026, 7, 13),
            obowiazuje_do=None,
            podstawa_prawna="art. 18c ustawy o systemie ubezpieczeń społecznych",
            byly_pracodawca=None,
        )
        polecenia.zapisz_podstawe_mzp(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            ubezpieczony_id=id_osoby,
            rok=2026,
            kwota_tekst="2465,76",
            potwierdzam_korekte_dra=False,
        )
    finally:
        conn.close()
    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    _monkeypatch_dialog(
        monkeypatch, _SkladkaRecznaDialog,
        wynik=QDialog.DialogCode.Accepted,
        miesiac="2026-07", kwota="1234,56",
    )
    ekran._dodaj_skladke_reczna()

    qtbot.waitUntil(
        lambda: _wiersze_bazy(sciezka_bazy, "SELECT miesiac, kwota FROM skladka_reczna_miesiaca") == [("2026-07", "1234.56")],
        timeout=5000,
    )


def test_przycisk_zamknij_podstawe_etatu_zapisuje_po_potwierdzeniu_korekty(qtbot, watek_okna, monkeypatch):
    """„Zamknij podstawę z etatu…” przy wpłaconym miesiącu po końcu okna: okno od 2026-01, składka za czerwiec, zamknięcie
    na 2026-05. Bez potwierdzenia usługa odmawia i okno zostaje otwarte. Z zaznaczonym polem zapisuje 2026-05, a komunikat
    wymienia miesiąc do korekty DRA. Ta sama droga co CLI i strona."""
    cfg, watek, sciezka_bazy = watek_okna
    _okres_z_wplata_za_czerwiec(sciezka_bazy)
    osoba = _wiersze_bazy(sciezka_bazy, "SELECT id FROM ubezpieczony")[0][0]
    conn = db.polacz(sciezka_bazy)
    try:
        # Okno od 2026-01 obejmuje już wpłacony czerwiec, więc zapis idzie z potwierdzeniem korekty DRA.
        polecenia.zapisz_podstawe_etatu(
            cfg, conn, kontekst=kontekst_testowy(), ubezpieczony_id=osoba,
            miesiac_od="2026-01", miesiac_do=None, kwota_tekst="4806,00",
            potwierdzam_korekte_dra=True,
        )
        with pytest.raises(NieprawidloweDaneError, match="potwierdzenia korekty DRA"):
            polecenia.zamknij_podstawe_etatu(
                cfg, conn, kontekst=kontekst_testowy(), ubezpieczony_id=osoba,
                miesiac_do="2026-05", potwierdzam_korekte_dra=False,
            )
    finally:
        conn.close()
    assert _wiersze_bazy(sciezka_bazy, "SELECT miesiac_do FROM podstawa_etatu") == [(None,)]

    ekran = _ekran_z_zaznaczonym_okresem(qtbot, cfg, watek)
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: komunikaty.append(a[2])))
    _monkeypatch_dialog(
        monkeypatch, ZamknijPodstaweEtatuDialog,
        wynik=QDialog.DialogCode.Accepted,
        miesiac_tekst="2026-05", potwierdzam_korekte_dra=True,
    )
    ekran._zamknij_podstawe_etatu()

    qtbot.waitUntil(
        lambda: _wiersze_bazy(sciezka_bazy, "SELECT miesiac_do FROM podstawa_etatu") == [("2026-05",)],
        timeout=5000,
    )
    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert "Za miesiące 2026-06 trzeba złożyć korektę DRA" in komunikaty[0], komunikaty[0]


def test_odmowa_dezaktywacji_z_okna_zdejmuje_zaslone_i_zostawia_przyciski(qtbot, watek_okna, monkeypatch):
    """Zlecenie „Dezaktywuj osobę” bez wpisu w krotce routera nie dochodzi do `_blad`, więc
    zasłona „Wczytywanie danych…” zostaje, a przyciski wyłączone. Tu osoba ma okres bez końca, więc usługa
    odmawia. Po odmowie zasłona ma być zdjęta, przyciski włączone, a osoba nadal aktywna.

    MUTACJA: usuń `_POL_DEZAKTYWUJ_OSOBE` z krotki `router.zarejestruj` w `gui/screens/profile_ubezpieczeniowe.py`
    — ten test czerwienieje (błąd nie wraca, zasłona wisi)."""
    cfg, watek, sciezka_bazy = watek_okna
    _okres_z_wplata_za_czerwiec(sciezka_bazy)
    ekran = _ekran_z_zaznaczonym_okresem(qtbot, cfg, watek)
    bledy: list[BaseException] = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.profile_ubezpieczeniowe.pokaz_blad_domenowy",
        lambda rodzic, wyjatek: bledy.append(wyjatek),
    )
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))

    ekran._dezaktywuj_osobe()

    qtbot.waitUntil(lambda: bool(bledy), timeout=5000)
    assert "nie ma daty końca" in str(bledy[0]), str(bledy[0])
    assert ekran._zaslona.isHidden(), "po odmowie zasłona wisi"
    assert ekran._przycisk_dezaktywuj.isEnabled()
    assert ekran._przycisk_historia.isEnabled()
    assert _wiersze_bazy(sciezka_bazy, "SELECT aktywny FROM ubezpieczony") == [(1,)]


def test_przywrocenie_osoby_z_okna_wraca_do_aktywnych(qtbot, watek_okna):
    """Przycisk „Przywróć osobę…” przy nieaktywnej osobie idzie tą samą usługą co CLI i strona.
    Po przywróceniu wiersz w bazie ma `aktywny = 1`, a przycisk przywracania znika.

    MUTACJA: usuń `_POL_PRZYWROC_OSOBE` z krotki `router.zarejestruj` w `gui/screens/profile_ubezpieczeniowe.py`
    — przywrócenie zostaje bez obsługi błędu i zasłona nie zejdzie przy odmowie."""
    cfg, watek, sciezka_bazy = watek_okna
    conn = db.polacz(sciezka_bazy)
    try:
        osoba = _zapisz_osobe_wprost(conn)
        conn.execute("UPDATE ubezpieczony SET aktywny = 0 WHERE id = ?", (osoba,))
        conn.commit()
    finally:
        conn.close()
    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._przycisk_przywroc.isEnabled(), timeout=5000)
    assert not ekran._przycisk_dezaktywuj.isEnabled()

    ekran._przywroc_osobe()

    qtbot.waitUntil(lambda: _wiersze_bazy(sciezka_bazy, "SELECT aktywny FROM ubezpieczony") == [(1,)], timeout=5000)
    qtbot.waitUntil(lambda: ekran._zaslona.isHidden(), timeout=5000)
    qtbot.waitUntil(lambda: not ekran._przycisk_przywroc.isEnabled(), timeout=5000)
    qtbot.waitUntil(lambda: ekran._przycisk_dezaktywuj.isEnabled(), timeout=5000)


def test_zaznaczenie_osoby_ustawia_jej_przyciski_i_zajetosc_je_wylacza(qtbot, watek_okna):
    """Sam wybór osoby ustawia trzy przyciski zależne od jej stanu. Aktywna: „Dezaktywuj osobę…” włączony,
    „Przywróć osobę…” wyłączony. Nieaktywna: odwrotnie. „Zamknij podstawę z etatu…” włączony przy każdej osobie.
    Zmiana zaznaczenia je przestawia, a w trakcie zajętości (zasłona „Wczytywanie danych…”) wszystkie trzy są wyłączone.

    MUTACJA: usuń wołanie `_ustaw_przyciski_osoby()` z `_selekcja_osoby_zmieniona` w `gui/screens/profile_ubezpieczeniowe.py`
    — ten test czerwienieje, bo wybór osoby nie zmienia przycisków."""
    cfg, watek, sciezka_bazy = watek_okna
    conn = db.polacz(sciezka_bazy)
    try:
        _zapisz_osobe_wprost(conn, imie="Anna", nazwisko="Aktywna", rola="pracownik")
        uspiona = _zapisz_osobe_wprost(
            conn, imie="Piotr", nazwisko="Uspiony", pesel="75031500005", rola="pracownik"
        )
        conn.execute("UPDATE ubezpieczony SET aktywny = 0 WHERE id = ?", (uspiona,))
        conn.commit()
    finally:
        conn.close()
    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    wiersz_aktywnej = next(i for i, o in enumerate(ekran._profile) if o.aktywny)
    wiersz_uspionej = next(i for i, o in enumerate(ekran._profile) if not o.aktywny)
    przyciski_osoby = (ekran._przycisk_dezaktywuj, ekran._przycisk_przywroc, ekran._przycisk_zamknij_podstawe)

    ekran._tabela_osoby.selectRow(wiersz_aktywnej)
    assert ekran._przycisk_dezaktywuj.isEnabled()
    assert not ekran._przycisk_przywroc.isEnabled()
    assert ekran._przycisk_zamknij_podstawe.isEnabled()

    ekran._tabela_osoby.selectRow(wiersz_uspionej)
    assert not ekran._przycisk_dezaktywuj.isEnabled()
    assert ekran._przycisk_przywroc.isEnabled()
    assert ekran._przycisk_zamknij_podstawe.isEnabled()

    ekran._ustaw_zajety(True)
    ekran._tabela_osoby.selectRow(wiersz_aktywnej)
    assert not any(przycisk.isEnabled() for przycisk in przyciski_osoby)

    ekran._ustaw_zajety(False)
    assert ekran._przycisk_dezaktywuj.isEnabled()
    assert not ekran._przycisk_przywroc.isEnabled()


def _ekran_z_zaznaczona_podstawa(qtbot, cfg, watek, sciezka_bazy) -> EkranProfileUbezpieczeniowe:
    """Osoba z oknem podstawy z etatu od 2026-07 bez końca i zaznaczonym wierszem w tabeli podstaw."""
    conn = db.polacz(sciezka_bazy)
    try:
        osoba = _zapisz_osobe_wprost(conn)
        podatki_ubezpieczenie.zapisz_podstawe_etatu(
            conn, ubezpieczony_id=osoba, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("4806.00")
        )
    finally:
        conn.close()
    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_osoby.selectRow(0)
    qtbot.waitUntil(lambda: ekran._tabela_podstawy.rowCount() == 1, timeout=5000)
    ekran._tabela_podstawy.selectRow(0)
    return ekran


def test_przycisk_popraw_podstawe_etatu_jest_aktywny_i_zapisuje_zakres_i_kwote(qtbot, watek_okna, monkeypatch):
    """Uwaga z recenzji: przycisk „Popraw podstawę z etatu…” był wyszarzony, bo nazwa atrybutu była nadpisana przez
    przycisk okresu. Test: po zaznaczeniu okna przycisk jest włączony, a zatwierdzenie dialogu zmienia miesiące i
    kwotę w bazie (okno od 2026-07 bez końca na 2026-08..2026-12, kwota 5000 zł)."""
    cfg, watek, sciezka_bazy = watek_okna
    ekran = _ekran_z_zaznaczona_podstawa(qtbot, cfg, watek, sciezka_bazy)
    assert ekran._przycisk_popraw_podstawe_etatu.isEnabled()

    _monkeypatch_dialog(
        monkeypatch, PoprawPodstaweEtatuDialog,
        wynik=QDialog.DialogCode.Accepted,
        miesiac_od="2026-08", miesiac_do="2026-12", kwota="5000,00", potwierdzam_korekte_dra=False,
    )
    ekran._popraw_podstawe_etatu()

    qtbot.waitUntil(
        lambda: _wiersze_bazy(sciezka_bazy, "SELECT miesiac_od, miesiac_do, kwota FROM podstawa_etatu")
        == [("2026-08", "2026-12", "5000.00")],
        timeout=5000,
    )


def test_przycisk_usun_podstawe_etatu_usuwa_okno(qtbot, watek_okna, monkeypatch):
    """Uwaga z recenzji (test dla każdej z czterech nowych akcji): przycisk „Usuń podstawę z etatu…” włączony po
    zaznaczeniu, zatwierdzenie usuwa okno z bazy."""
    cfg, watek, sciezka_bazy = watek_okna
    ekran = _ekran_z_zaznaczona_podstawa(qtbot, cfg, watek, sciezka_bazy)
    assert ekran._przycisk_usun_podstawe.isEnabled()

    _monkeypatch_dialog(
        monkeypatch, UsunPodstaweEtatuDialog,
        wynik=QDialog.DialogCode.Accepted, potwierdzam_korekte_dra=False,
    )
    ekran._usun_podstawe_etatu()

    qtbot.waitUntil(
        lambda: _wiersze_bazy(sciezka_bazy, "SELECT id FROM podstawa_etatu") == [],
        timeout=5000,
    )


def test_przycisk_usun_okres_zapisuje_usuniecie_po_potwierdzeniu_korekty(qtbot, watek_okna, monkeypatch):
    """Uwaga z recenzji (test dla każdej z czterech nowych akcji): „Usuń okres…” przy zaznaczonym okresie
    z zapłaconą składką za czerwiec (miesiąc rozliczony). Bez potwierdzenia usługa odmawia i okres zostaje.
    Z potwierdzeniem okres znika z bazy."""
    cfg, watek, sciezka_bazy = watek_okna
    okres = _okres_z_wplata_za_czerwiec(sciezka_bazy)
    ekran = _ekran_z_zaznaczonym_okresem(qtbot, cfg, watek)
    assert ekran._przycisk_usun_okres.isEnabled()

    _monkeypatch_dialog(
        monkeypatch, _UsunOkresDialog,
        wynik=QDialog.DialogCode.Accepted, potwierdzam_korekte_dra=False,
    )
    ekran._usun_okres()
    # Odmowa bez potwierdzenia musi dojść do okna, zanim pójdzie drugie zlecenie. Okno odświeża kopię po
    # odmowie, więc drugie zlecenie przypięte przed tym odświeżeniem serwer odrzuca jako „kopia nieaktualna”.
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)
    assert _wiersze_bazy(sciezka_bazy, "SELECT id FROM okres_ubezpieczenia") == [(okres,)]

    _monkeypatch_dialog(
        monkeypatch, _UsunOkresDialog,
        wynik=QDialog.DialogCode.Accepted, potwierdzam_korekte_dra=True,
    )
    ekran._usun_okres()
    qtbot.waitUntil(
        lambda: _wiersze_bazy(sciezka_bazy, "SELECT id FROM okres_ubezpieczenia") == [],
        timeout=5000,
    )


def test_przycisk_popraw_osobe_zapisuje_imie_i_nazwisko(qtbot, watek_gotowy, monkeypatch):
    """Uwaga z recenzji (test dla każdej z czterech nowych akcji): „Popraw imię i nazwisko…” przy zaznaczonej
    osobie zapisuje nowe nazwisko w bazie, a PESEL zostaje bez zmian."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    try:
        _zapisz_osobe_wprost(conn)
    finally:
        conn.close()
    ekran = EkranProfileUbezpieczeniowe(cfg, watek)
    qtbot.addWidget(ekran)
    _pokaz_i_czekaj(qtbot, ekran)
    ekran._tabela_osoby.selectRow(0)
    assert ekran._przycisk_popraw_osobe.isEnabled()

    _monkeypatch_dialog(
        monkeypatch, PoprawOsobeDialog,
        wynik=QDialog.DialogCode.Accepted, imie="Jan", nazwisko="Nowakowski",
    )
    ekran._popraw_osobe()

    qtbot.waitUntil(
        lambda: _wiersze_bazy(sciezka_bazy, "SELECT nazwisko FROM ubezpieczony") == [("Nowakowski",)],
        timeout=5000,
    )
