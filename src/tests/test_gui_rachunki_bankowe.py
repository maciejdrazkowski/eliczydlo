"""Ekran „Kartoteki — Rachunki bankowe": pierwsza droga GUI do `uslugi.bank.
dodaj_rachunek`/`ustaw_rachunek_domyslny`/`dezaktywuj_rachunek`/
`wiersze_rachunkow` (// zbudowały warstwę usług i CLI; do dziś
były nieosiągalne z okna).

Test najmocniej pilnowany w tym module:
`test_dodac_rachunek_z_ekranu_odblokowuje_wystawienie_faktury_ktora_
wczesniej_odmowila` — dowód OD STRONY WŁAŚCICIELA, wymagany wprost przy
zadaniu: zaczynamy z PUSTĄ kartoteką rachunków, dodajemy jeden
PRZEZ TEN EKRAN, i dopiero PO TYM wystawiamy fakturę tym samym
wywołaniem (`faktury.wystaw.wystaw`), które przed dodaniem rachunku
kończyło się `FakturyError` (brak domyślnego rachunku). Nie adapter zwracający
poprawną wartość — prawdziwa faktura, która wcześniej nie powstawała."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import wystaw
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import rachunki_bankowe as rachunki_modul
from eliczydlo.gui.screens.rachunki_bankowe import (
    EkranRachunkiBankowe,
    _DodajRachunekDialog,
    _PowodDezaktywacjiDialog,
    _UstawFlageVatDialog,
    _UstawWaluteDialog,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.bank import dodaj_rachunek as uslugi_dodaj_rachunek
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_faktury_wystaw import _klient_offline_bez_sesji_ksef, _zbuduj_dane

ROK = 2026
IBAN_TESTOWY = "PL61109010140000071219812874"
IBAN_DRUGI = "PL27114020040000300201355387"

def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "kowalski.example Jan Kowalski"},
            "podatnik": {"imie": "Jan", "nazwisko": "Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {
                "eksport": "eksport",
                "baza_danych": "test.db",
                "biezace": "biezace",
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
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
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()

def _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek) -> EkranRachunkiBankowe:
    """Buduje ekran i czeka na PIERWSZĄ odpowiedź wątku na sygnale
    wątku, nie na wartości `ekran._wiersze` — pusta odpowiedź wygląda
    identycznie jak `_wiersze` PRZED jej przyjściem (`` w obu
    przypadkach, ekran startuje z kartoteką pustą tak samo jak może
    zostać pustą naprawdę), więc `waitUntil` na tej wartości niczego by
    nie dowodził. Ten sam wzorzec co `test_gui_srodki_trwale.py`:
    `pomost_zadan.czekaj_na(qtbot, _POL_LISTA)` wokół akcji, która
    wysyła polecenie do wątku (tu: konstruktor ekranu, który wysyła
    `_POL_LISTA` samoczynnie)."""
    with pomost_zadan.czekaj_na(qtbot, rachunki_modul._POL_LISTA, timeout=5000):
        ekran = EkranRachunkiBankowe(cfg, watek)
    qtbot.addWidget(ekran)
    return ekran

def _monkeypatch_dodaj_dialog(monkeypatch, *, wynik: QDialog.DialogCode, **pola):
    """Podmienia `_DodajRachunekDialog.exec`/gettery — ten sam wzorzec co
    `_monkeypatch_dialog` w `test_gui_profile_podatkowe.py`: okno modalne
    nie ma jak zostać obsłużone przez `qtbot` bez realnego klikania, a
    klikanie prawdziwego `QDialog` w testach headless nic nie dowodzi
    ponad to, co dowodzi podmiana getterów."""
    monkeypatch.setattr(_DodajRachunekDialog, "exec", lambda self: wynik)
    for nazwa, wartosc in pola.items():
        monkeypatch.setattr(_DodajRachunekDialog, nazwa, lambda self, w=wartosc: w)

def _monkeypatch_powod_dialog(monkeypatch, *, wynik: QDialog.DialogCode, powod: str) -> None:
    monkeypatch.setattr(_PowodDezaktywacjiDialog, "exec", lambda self: wynik)
    monkeypatch.setattr(_PowodDezaktywacjiDialog, "powod", lambda self: powod)

def _dodaj_rachunek_wprost(
    conn,
    cfg: Konfiguracja,
    *,
    wlasciciel_nazwa: str = "Testowa",
    iban: str = IBAN_TESTOWY,
    domyslny: bool = False,
) -> int:
    """Seed bezpośrednio przez `uslugi.bank.dodaj_rachunek` (nie przez
    adapter GUI) — ten sam wzorzec co `_zapisz_profil_wprost` w
    `test_gui_profile_podatkowe.py`: przygotowanie stanu wyjściowego nie
    jest przedmiotem dowodu, więc idzie najkrótszą drogą. `cfg` jest tu
    parametrem jawnym (nie odgadywanym ze ścieżki `conn`), żeby
    `wlasciciel_nip` dostał PRAWDZIWY `cfg.firma_nip`, nie zgadywany."""
    return uslugi_dodaj_rachunek(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        waluta="PLN", wlasciciel_typ="wlasny",
        wlasciciel_nazwa=wlasciciel_nazwa,
        iban=iban,
        domyslny=domyslny,
    )

def _indeks_wiersza(ekran: EkranRachunkiBankowe, rachunek_id: int) -> int:
    return next(i for i, w in enumerate(ekran._wiersze) if w.rachunek_id == rachunek_id)

# --- adaptery `polecenia.py` (mutacja + odczyt wprost, bez ekranu) ---

def test_formularz_dodaj_rachunek_nie_podstawia_pln(qtbot):
    """Pole waluty jest puste, a dialog zwraca pusty tekst: PLN nie jest wpisany ani w polu, ani w odczycie.
    Pusta waluta trafia do usługi, która odmawia z komunikatem (`bank.waluta`)."""
    dialog = _DodajRachunekDialog("Firma")
    qtbot.addWidget(dialog)
    assert dialog._waluta.text() == ""
    assert dialog.waluta() == ""


@pytest.mark.parametrize("waluta", ["", "pln", "EU"])
def test_dialog_dodaj_rachunek_odmawia_waluty_innej_niz_trzy_wielkie_litery(qtbot, monkeypatch, waluta):
    """Waluta bez domyślnej wartości: pusta, małymi literami albo za krótka zatrzymuje dialog, zanim usługa
    odmówi i formularz trzeba wpisać od nowa. Dialog zostaje otwarty z wpisanymi polami.

    MUTACJA-DOWÓD: usunięcie warunku na walutę przepuszcza ten zapis: brak ostrzeżenia, asercja czerwieni się."""
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *_a, **_k: ostrzezenia.append(tekst))
    dialog = _DodajRachunekDialog("Firma")
    qtbot.addWidget(dialog)
    dialog._iban.setText(IBAN_TESTOWY)
    dialog._waluta.setText(waluta)

    dialog._sprobuj_zaakceptowac()

    assert ostrzezenia == ["Uzupełnij: walutę (trzy wielkie litery, np. PLN)."]
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog._waluta.text() == waluta


def test_dialog_dodaj_rachunek_przyjmuje_trzy_wielkie_litery(qtbot, monkeypatch):
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *_a, **_k: ostrzezenia.append(tekst))
    dialog = _DodajRachunekDialog("Firma")
    qtbot.addWidget(dialog)
    dialog._iban.setText(IBAN_TESTOWY)
    dialog._waluta.setText("EUR")

    dialog._sprobuj_zaakceptowac()

    assert ostrzezenia == []


def test_adapter_dodaj_rachunek_mutuje_i_domyslnie_wlasny(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)

    rachunek_id = polecenia.dodaj_rachunek(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        wlasciciel_nazwa="kowalski.example Jan Kowalski",
        iban=IBAN_TESTOWY,
        nazwa_banku="Bank Testowy",
        waluta="PLN",
        domyslny=True,
    )
    assert rachunek_id > 0

    conn.row_factory = None
    wiersz = conn.execute(
        "SELECT wlasciciel_typ, wlasciciel_nip, aktywny, domyslny FROM rachunek_bankowy "
        "WHERE id = ?",
        (rachunek_id,),
    ).fetchone()
    assert wiersz == ("wlasny", NIP_TESTOWY, 1, 1)
    conn.close()

def test_adapter_pobierz_wiersze_rachunkow_czyta(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _dodaj_rachunek_wprost(conn, cfg, domyslny=True)

    wiersze = polecenia.pobierz_wiersze_rachunkow(cfg, conn, kontekst=kontekst_testowy())
    assert len(wiersze) == 1
    assert wiersze[0].iban == IBAN_TESTOWY
    assert wiersze[0].domyslny is True
    conn.close()

def test_adapter_ustaw_rachunek_domyslny_mutuje(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_pierwszy = _dodaj_rachunek_wprost(conn, cfg, domyslny=True)
    id_drugi = _dodaj_rachunek_wprost(conn, cfg, iban=IBAN_DRUGI)

    polecenia.ustaw_rachunek_domyslny(cfg, conn, id_drugi, kontekst=kontekst_testowy())

    wiersze = {
        w.rachunek_id: w
        for w in polecenia.pobierz_wiersze_rachunkow(cfg, conn, kontekst=kontekst_testowy())
    }
    assert wiersze[id_drugi].domyslny is True
    assert wiersze[id_pierwszy].domyslny is False
    conn.close()

def test_adapter_dezaktywuj_rachunek_odmawia_dla_domyslnego(watek_gotowy):
    """ dowiodło CHECK-u schematu wprost; ten test dowodzi, że
    APLIKACYJNA straż `bank.rachunki.dezaktywuj_rachunek` (czytelny
    `BankError` z kodem `bank.rachunek_bankowy`, zanim dojdzie do
    CHECK-u) jest osiągalna
    PRZEZ ADAPTER GUI, nie tylko z warstwy usług."""
    from eliczydlo.bledy import BankError

    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_domyslny = _dodaj_rachunek_wprost(conn, cfg, domyslny=True)

    with pytest.raises(BankError, match="domyślny") as exc:
        polecenia.dezaktywuj_rachunek(
            cfg, conn, id_domyslny, kontekst=kontekst_testowy(), powod="test"
        )
    assert exc.value.kod == "bank.rachunek_bankowy"
    conn.close()

def test_adapter_dezaktywuj_rachunek_mutuje_dla_niedomyslnego(watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _dodaj_rachunek_wprost(conn, cfg, domyslny=True)
    id_drugi = _dodaj_rachunek_wprost(conn, cfg, iban=IBAN_DRUGI)

    polecenia.dezaktywuj_rachunek(
        cfg, conn, id_drugi, kontekst=kontekst_testowy(), powod="rachunek zamknięty"
    )

    wiersz = {
        w.rachunek_id: w
        for w in polecenia.pobierz_wiersze_rachunkow(cfg, conn, kontekst=kontekst_testowy())
    }[id_drugi]
    assert wiersz.aktywny is False
    conn.close()

# --- ekran: stan pusty i gotowości do faktury ---

def test_ekran_pusty_pokazuje_zdanie_o_blokadzie_faktury(qtbot, watek_gotowy, pomost_zadan):
    """Dowód od strony właściciela — czytamy ZDANIE
    widoczne w oknie, nie liczbę wierszy. `TOKENS.json`
    (`empty_table_replaced_by_guidance`): stan naprawdę pusty pokazuje
    `_pusty_stan` zamiast tabeli."""
    cfg, watek, _ = watek_gotowy
    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)

    assert ekran._tabela.rowCount() == 0
    assert ekran._stos_lista.currentWidget() is ekran._pusty_stan
    tekst = ekran._pusty_stan.naglowek()
    assert tekst != ""
    assert "brak" in tekst.lower()
    assert "faktur" in tekst.lower()

def test_ekran_z_rachunkiem_kontrahenta_ale_bez_wlasnego_domyslnego_dalej_ostrzega(
    qtbot, watek_gotowy, pomost_zadan
):
    """Wymaganie (c) NIE jest samą pustą tabelą: rachunek kontrahenta
    zostawia tabelę niepustą, ale bramka patrzy WYŁĄCZNIE na
    rachunki własne — ekran musi dalej ostrzegać."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    uslugi_dodaj_rachunek(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        waluta="PLN", wlasciciel_typ="kontrahent",
        wlasciciel_nazwa="Gmina Testowa",
        wlasciciel_nip="1111111111",
        iban=IBAN_DRUGI,
    )
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)

    assert ekran._tabela.rowCount() == 1
    tekst = ekran._werdykt.text()
    assert tekst != ""
    assert "domyślnego" in tekst.lower() or "domyślny" in tekst.lower()

def test_ekran_z_domyslnym_wlasnym_rachunkiem_nie_ostrzega(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _dodaj_rachunek_wprost(conn, cfg, domyslny=True)
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)

    assert ekran._tabela.rowCount() == 1
    assert ekran._werdykt.text() == ""

def test_ekran_z_wlasnym_rachunkiem_aktywnym_ale_nie_domyslnym_dalej_ostrzega(
    qtbot, watek_gotowy, pomost_zadan
):
    """Wymaganie (c), połowa nazwana wprost przez: sama obecność
    aktywnego rachunku WŁASNEGO w tabeli nie wystarcza — `faktury.
    wystaw.wystaw` czyta `WHERE wlasciciel_typ='wlasny' AND
    aktywny=1 AND domyslny=1` NARAZ (`_rachunek_wlasny_domyslny`), więc
    `aktywny=1, domyslny=0` jest dalej stanem odmowy. Bez tego testu
    `_ma_domyslny_wlasny_aktywny` mogłaby zgubić koniunkcję z
    `domyslny` (sprawdzać wyłącznie `wlasciciel_typ`/`aktywny`) i żaden
    inny test w tym module by tego nie złapał — `test_ekran_z_rachunkiem
    _kontrahenta_...` obok sprawdza brak WŁASNEGO rachunku w ogóle, nie
    ten przypadek."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _dodaj_rachunek_wprost(conn, cfg, domyslny=False)
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)

    assert ekran._tabela.rowCount() == 1
    tekst = ekran._werdykt.text()
    assert tekst != ""
    assert "domyślnego" in tekst.lower() or "domyślny" in tekst.lower()

# --- ekran: bramki przycisków ---

def test_selekcja_rachunku_domyslnego_blokuje_oba_przyciski_z_powodem(
    qtbot, watek_gotowy, pomost_zadan
):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _dodaj_rachunek_wprost(conn, cfg, domyslny=True)
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    ekran._tabela.selectRow(0)

    assert not ekran._przycisk_domyslny.isEnabled()
    assert "już jest domyślny" in ekran._przycisk_domyslny.toolTip()
    assert not ekran._przycisk_dezaktywuj.isEnabled()
    assert "nie można dezaktywować" in ekran._przycisk_dezaktywuj.toolTip().lower()

def test_selekcja_rachunku_niedomyslnego_wlasnego_odblokowuje_oba_przyciski(
    qtbot, watek_gotowy, pomost_zadan
):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _dodaj_rachunek_wprost(conn, cfg, domyslny=True)
    _dodaj_rachunek_wprost(conn, cfg, iban=IBAN_DRUGI)
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 2, timeout=5000)
    ekran._tabela.selectRow(1)

    assert ekran._przycisk_domyslny.isEnabled()
    assert ekran._przycisk_dezaktywuj.isEnabled()

# --- ekran: akcje mutujące ---

def test_ustawienie_domyslnego_z_ekranu_pokazuje_skutek_i_mutuje(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Wymaganie (a): mutacja pokazuje w oknie komunikatu, że skutek
    opuszcza ten ekran, NIE tylko odświeża wiersz."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _dodaj_rachunek_wprost(conn, cfg, domyslny=True)
    id_drugi = _dodaj_rachunek_wprost(conn, cfg, iban=IBAN_DRUGI)
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 2, timeout=5000)

    pokazane: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda parent, tytul, tekst, *a, **kw: pokazane.append(tekst),
    )

    ekran._tabela.selectRow(_indeks_wiersza(ekran, id_drugi))
    ekran._ustaw_domyslny()

    qtbot.waitUntil(lambda: len(pokazane) == 1, timeout=5000)
    assert "kolejnych wystawianych fakturach" in pokazane[0]

    conn = db.polacz(sciezka_bazy)
    wiersz = {
        w.rachunek_id: w
        for w in polecenia.pobierz_wiersze_rachunkow(cfg, conn, kontekst=kontekst_testowy())
    }[id_drugi]
    assert wiersz.domyslny is True
    conn.close()

def test_dezaktywacja_z_ekranu_mutuje(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _dodaj_rachunek_wprost(conn, cfg, domyslny=True)
    id_drugi = _dodaj_rachunek_wprost(conn, cfg, iban=IBAN_DRUGI)
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 2, timeout=5000)

    ekran._tabela.selectRow(_indeks_wiersza(ekran, id_drugi))

    _monkeypatch_powod_dialog(monkeypatch, wynik=QDialog.DialogCode.Accepted, powod="zamknięty")
    ekran._dezaktywuj()
    qtbot.waitUntil(
        lambda: not any(w.rachunek_id == id_drugi and w.aktywny for w in ekran._wiersze),
        timeout=5000,
    )

    conn = db.polacz(sciezka_bazy)
    wiersz = {
        w.rachunek_id: w
        for w in polecenia.pobierz_wiersze_rachunkow(cfg, conn, kontekst=kontekst_testowy())
    }[id_drugi]
    assert wiersz.aktywny is False
    conn.close()

def test_ustaw_walute_z_ekranu_mutuje_i_zapisuje_dziennik(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Rachunek bez waluty (wyciąg CSV jej nie podaje) dostaje walutę przez `WatekBazy`: wiersz w bazie
    i wpis w dzienniku zdarzeń. Pole dialogu nie ma wartości domyślnej, więc waluta idzie z wpisu."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_rachunku = _dodaj_rachunek_wprost(conn, cfg)
    conn.execute("UPDATE rachunek_bankowy SET waluta = NULL WHERE id = ?", (id_rachunku,))
    conn.commit()
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    ekran._tabela.selectRow(_indeks_wiersza(ekran, id_rachunku))

    monkeypatch.setattr(_UstawWaluteDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(_UstawWaluteDialog, "waluta", lambda self: "EUR")
    ekran._ustaw_walute()
    qtbot.waitUntil(
        lambda: any(w.rachunek_id == id_rachunku and w.waluta == "EUR" for w in ekran._wiersze),
        timeout=5000,
    )

    conn = db.polacz(sciezka_bazy)
    assert conn.execute("SELECT waluta FROM rachunek_bankowy WHERE id = ?", (id_rachunku,)).fetchone()[0] == "EUR"
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rachunek_bankowy_ustaw_walute'"
    ).fetchone()[0] == 1
    conn.close()

def test_ustaw_vat_z_ekranu_mutuje_i_zapisuje_dziennik(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Rachunek własny dostaje flagę VAT przez `WatekBazy`: wiersz w bazie i wpis w dzienniku zdarzeń."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_rachunku = _dodaj_rachunek_wprost(conn, cfg)
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    ekran._tabela.selectRow(_indeks_wiersza(ekran, id_rachunku))

    monkeypatch.setattr(_UstawFlageVatDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(_UstawFlageVatDialog, "rachunek_vat", lambda self: True)
    ekran._ustaw_vat()
    qtbot.waitUntil(
        lambda: any(w.rachunek_id == id_rachunku and w.rachunek_vat for w in ekran._wiersze),
        timeout=5000,
    )

    conn = db.polacz(sciezka_bazy)
    assert conn.execute("SELECT rachunek_vat FROM rachunek_bankowy WHERE id = ?", (id_rachunku,)).fetchone()[0] == 1
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rachunek_bankowy_ustaw_vat'"
    ).fetchone()[0] == 1
    conn.close()


def test_odmowa_flagi_vat_pokazuje_powod_i_zostawia_przycisk_aktywnym(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Rachunek już oznaczony jako VAT: ta sama wartość to odmowa usługi ("nic do zmiany"), a nie cicha zmiana.
    Okno pokazuje powód przez `router_bledow`, a przycisk wraca do stanu aktywnego po odmowie, bo `_ustaw_zajety(False)`
    przelicza jego stan z zaznaczenia. Bez rejestracji polecenia w routerze okno zostawiałoby przycisk wyłączony."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    id_rachunku = _dodaj_rachunek_wprost(conn, cfg)
    conn.execute("UPDATE rachunek_bankowy SET rachunek_vat = 1 WHERE id = ?", (id_rachunku,))
    conn.commit()
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    ekran._tabela.selectRow(_indeks_wiersza(ekran, id_rachunku))

    bledy: list[BaseException] = []
    monkeypatch.setattr(rachunki_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(wyjatek))
    monkeypatch.setattr(_UstawFlageVatDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(_UstawFlageVatDialog, "rachunek_vat", lambda self: True)
    ekran._ustaw_vat()
    qtbot.waitUntil(lambda: len(bledy) == 1, timeout=5000)

    assert "nic do zmiany" in str(bledy[0])
    assert ekran._przycisk_vat.isEnabled()


# --- ekran: dodawanie rachunku ---

def test_dodaj_rachunek_z_ekranu_mutuje_i_odswieza(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    assert ekran._tabela.rowCount() == 0

    _monkeypatch_dodaj_dialog(
        monkeypatch,
        wynik=QDialog.DialogCode.Accepted,
        nazwa="kowalski.example Jan Kowalski",
        iban=IBAN_TESTOWY,
        bank="Bank Testowy",
        waluta="PLN",
        domyslny=True,
    )
    ekran._dodaj_rachunek()
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    assert ekran._werdykt.text() == ""

    conn = db.polacz(sciezka_bazy)
    wiersze = polecenia.pobierz_wiersze_rachunkow(cfg, conn, kontekst=kontekst_testowy())
    assert len(wiersze) == 1
    assert wiersze[0].iban == IBAN_TESTOWY
    assert wiersze[0].wlasciciel_typ == "wlasny"
    assert wiersze[0].wlasciciel_nip == NIP_TESTOWY
    assert wiersze[0].domyslny is True
    conn.close()

def test_dodaj_rachunek_z_prawdziwego_dialogu_zapisuje_pola_formularza(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """R073#5: podmieniony jest tylko `exec` (bez pętli okna), a pola wpisuje prawdziwy `_DodajRachunekDialog`.
    Gettery nie są podmieniane, więc baza pokazuje, że nazwa, IBAN, bank, waluta EUR i domyślność trafiają
    do zapisu z właściwych pól. Waluta EUR różni się od domyślnej PLN, więc złe przekazanie waluty wyjdzie."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)

    def wypelnij_i_zaakceptuj(self):
        self._nazwa.setText("Testowa Firma")
        self._iban.setText(IBAN_DRUGI)
        self._bank.setText("Bank Zagraniczny")
        self._waluta.setText("EUR")
        self._domyslny.setChecked(True)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_DodajRachunekDialog, "exec", wypelnij_i_zaakceptuj)
    ekran._dodaj_rachunek()
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)

    conn = db.polacz(sciezka_bazy)
    wiersz = conn.execute(
        "SELECT wlasciciel_nazwa, iban, nazwa_banku, waluta, domyslny FROM rachunek_bankowy"
    ).fetchone()
    conn.close()
    assert tuple(wiersz) == ("Testowa Firma", IBAN_DRUGI, "Bank Zagraniczny", "EUR", 1)


# --- ekran: przełączenie podmiotu (— pułapka "potwierdzony brak") ---

def test_podmiot_zmieniony_czysci_tabele_i_werdykt_natychmiast(qtbot, watek_gotowy, pomost_zadan):
    """: metoda renderująca pisze zdanie „brak..." tylko dla
    PRAWDZIWEJ odpowiedzi już przyjętej — `_podmiot_zmieniony` musi
    czyścić stan WPROST, nie liczyć na to, że stara odpowiedź zostanie
    po prostu odrzucona później."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    # R073#4: rachunek NIEdomyślny, bo przy domyślnym werdykt i przyciski są puste już bez czyszczenia.
    _dodaj_rachunek_wprost(conn, cfg, domyslny=False)
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    # Przed zmianą podmiotu ostrzeżenie o braku domyślnego jest na ekranie, a zaznaczony rachunek ma aktywne przyciski.
    qtbot.waitUntil(lambda: ekran._werdykt.text() != "", timeout=5000)
    ekran._tabela.selectRow(0)
    assert ekran._przycisk_domyslny.isEnabled()
    assert ekran._przycisk_dezaktywuj.isEnabled()

    ekran._podmiot_zmieniony(NIP_TESTOWY)

    assert ekran._wiersze == ()
    assert ekran._tabela.rowCount() == 0
    assert ekran._werdykt.text() == ""
    assert not ekran._przycisk_domyslny.isEnabled()
    assert not ekran._przycisk_dezaktywuj.isEnabled()

def test_podmiot_zmieniony_przeladowuje_dane_nowego_podmiotu(qtbot, watek_gotowy, pomost_zadan):
    """Druga połowa,
    ROZŁĄCZNA od testu wyżej — ten dowodzi czyszczenia NATYCHMIAST, ten
    dowodzi, że po czyszczeniu przychodzi PRAWDZIWE odświeżenie, nie
    tylko pusty stan na zawsze. Ekran samoładujący się w `__init__`
    (wzorzec `EkranProfilePodatkowe`/`EkranProfileUbezpieczeniowe`, poza
    `OknoGlowne._odswiez_dane`) nie dostaje zlecenia odświeżenia z
    ZEWNĄTRZ przy zmianie podmiotu — musi zażądać danych SAM. Bez tego
    właściciel widziałby pustą tabelę (albo, gdyby ekran w ogóle nie
    czyścił, dane POPRZEDNIEGO podmiotu) aż do ręcznego odejścia z
    ekranu i powrotu."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _dodaj_rachunek_wprost(conn, cfg, domyslny=True)
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)

    ekran._podmiot_zmieniony(NIP_TESTOWY)
    assert ekran._tabela.rowCount() == 0  # natychmiast po wywołaniu

    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    assert ekran._werdykt.text() == ""

# --- dowód od strony właściciela ---

def test_dodac_rachunek_z_ekranu_odblokowuje_wystawienie_faktury_ktora_wczesniej_odmowila(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek, sciezka_bazy = watek_gotowy

    # Zanim rachunek istnieje: TA SAMA funkcja, którą GUI wystawia
    # faktury (`faktury.wystaw.wystaw`, wołane przez `uslugi.faktury.
    # wystaw_i_zaksieguj` przez adapter `polecenia.wystaw_fakture`)
    # odmawia — dokładnie stan, w którym właściciel utykał bez tego
    # ekranu.
    conn_przed = db.polacz(sciezka_bazy)
    with _klient_offline_bez_sesji_ksef() as klient:
        with pytest.raises(wystaw.FakturyError):
            wystaw.wystaw(
                cfg,
                conn_przed,
                zbuduj_dane=_zbuduj_dane,
                rok=ROK,
                nabywca_nip="1111111111",
                tryb="offline",
                http=klient,
            )
    conn_przed.close()

    # Dodajemy rachunek PRZEZ TEN EKRAN — prawdziwa mutacja przez
    # `polecenia.dodaj_rachunek`, wywołana tak, jak kliknięcie
    # „+ Dodaj rachunek…” by ją wywołało.
    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    assert ekran._tabela.rowCount() == 0

    _monkeypatch_dodaj_dialog(
        monkeypatch,
        wynik=QDialog.DialogCode.Accepted,
        nazwa="kowalski.example Jan Kowalski",
        iban=IBAN_TESTOWY,
        bank="Bank Testowy",
        waluta="PLN",
        domyslny=True,
    )
    ekran._dodaj_rachunek()
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    assert ekran._werdykt.text() == ""

    # Ta sama funkcja, ta sama faktura — tym razem wystawia się.
    conn_po = db.polacz(sciezka_bazy)
    with _klient_offline_bez_sesji_ksef() as klient:
        wynik = wystaw.wystaw(
            cfg,
            conn_po,
            zbuduj_dane=_zbuduj_dane,
            rok=ROK,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient,
        )
    conn_po.close()

    assert wynik.status == "offline"
    assert wynik.rachunek_iban == IBAN_TESTOWY
    assert wynik.rachunek_bank == "Bank Testowy"


def test_niesprawdzony_z_data_z_ekranu_mowi_o_bledzie_zapytania(qtbot, watek_gotowy, pomost_zadan):
    """Awaria zapytania zostawia wiersz weryfikacji bez przypisania (`przypisany` puste) z datą 20.08.2026. Kolumna
    „Biała lista VAT” (indeks 6) ma tekst „Niesprawdzony (błąd zapytania, 2026-08-20)”, tak jak CLI i strona.
    Bez wiersza weryfikacji dopisek nie powstaje (pilnuje tego sąsiedni test), więc ta asercja rozróżnia oba stany."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _dodaj_rachunek_wprost(conn, cfg, domyslny=True)
    conn.execute(
        "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, przypisany) "
        "VALUES (?, ?, ?, ?, NULL)",
        (cfg.firma_nip, IBAN_TESTOWY, "".join(z for z in IBAN_TESTOWY if z.isdigit()), "2026-08-20"),
    )
    conn.commit()
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)

    assert ekran._tabela.item(0, 6).text() == "Niesprawdzony (błąd zapytania, 2026-08-20)"


def test_swiezy_rachunek_bez_weryfikacji_nie_mowi_o_bledzie_zapytania(qtbot, watek_gotowy, pomost_zadan):
    """Rachunek dodany bez żadnego sprawdzenia na białej liście nie ma wiersza weryfikacji, więc stan to „Niesprawdzony”
    bez dopisku o błędzie zapytania: żadne zapytanie się nie udało, bo jeszcze żadnego nie było. Kolumna „Biała lista VAT”
    (indeks 6) ma tekst dokładnie „Niesprawdzony”.

    Przed poprawką tekst to „Niesprawdzony (błąd zapytania)”, więc asercja `== "Niesprawdzony"` pada.
    """
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    _dodaj_rachunek_wprost(conn, cfg, domyslny=True)
    conn.close()

    ekran = _zbuduj_ekran(qtbot, pomost_zadan, cfg, watek)
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)

    assert ekran._tabela.item(0, 6).text() == "Niesprawdzony"
