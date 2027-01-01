"""Okna „Kartoteka pozycji” i „Szablony cykliczne” z ekranu Faktury sprzedaży: zapisy przez `WatekBazy`.

Dowód to wiersz w `pozycja_kartoteki` albo `szablon_cykliczny` i wpis w `dziennik_zdarzen`, a odmowa
usługi nie zmienia bazy. Formularze nie mają wartości domyślnych, więc puste wymagane pole zatrzymuje
je komunikatem, zanim cokolwiek trafi do wątku bazy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import dialogi_plany_faktur as dialogi_modul
from eliczydlo.gui.formularz_zapisu import FormularzZapisu
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import kartoteka as uslugi_kartoteka
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

ROK = 2026
NIP_NABYWCY = "1111111111"


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def przygotuj(qtbot, tmp_path, pomost_zadan):
    """Fabryka: baza z właścicielem, opcjonalnie z jedną pozycją kartoteki, i uruchomiony wątek."""
    watki: list[WatekBazy] = []

    def przygotuj_watek(*, z_pozycja: bool = False) -> tuple[Konfiguracja, WatekBazy, Path]:
        cfg = _cfg(tmp_path)
        sciezka_bazy = tmp_path / "test.db"
        conn = db.polacz(sciezka_bazy)
        db.migruj(conn)
        oznacz_podmiot(conn)
        if z_pozycja:
            uslugi_kartoteka.dodaj_pozycje(
                conn,
                nazwa="Usługa testowa",
                jm="godz",
                cena_netto="150,00",
                stawka_vat="23",
                zalacznik_15=False,
                kontekst=kontekst_testowy("zasiew kartoteki"),
            )
        conn.close()
        watek = WatekBazy(cfg, sciezka_bazy)
        pomost_zadan.sledz(watek)
        with qtbot.waitSignal(watek.gotowy, timeout=5000):
            watek.start()
        watki.append(watek)
        return cfg, watek, sciezka_bazy

    yield przygotuj_watek
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _zapytanie(sciezka_bazy: Path, sql: str, parametry: tuple = ()) -> list[tuple]:
    conn = db.polacz(sciezka_bazy)
    try:
        return [tuple(wiersz) for wiersz in conn.execute(sql, parametry).fetchall()]
    finally:
        conn.close()


def _formularz_zaakceptowany(monkeypatch, wartosci: dict[str, str]) -> None:
    monkeypatch.setattr(FormularzZapisu, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(FormularzZapisu, "wartosci", lambda self: dict(wartosci))


def _przechwyc_komunikaty(monkeypatch) -> list[str]:
    komunikaty: list[str] = []
    monkeypatch.setattr(
        dialogi_modul.QMessageBox,
        "information",
        lambda _rodzic, _tytul, tresc: komunikaty.append(tresc),
    )
    return komunikaty


def _przechwyc_odmowy(monkeypatch) -> list[str]:
    odmowy: list[str] = []
    monkeypatch.setattr(
        dialogi_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(str(wyjatek))
    )
    return odmowy


def _przechwyc_ostrzezenia(monkeypatch) -> list[str]:
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        dialogi_modul.QMessageBox,
        "warning",
        lambda _rodzic, _tytul, tresc: ostrzezenia.append(tresc),
    )
    return ostrzezenia


def _dziennik(sciezka_bazy: Path, operacja: str) -> list[tuple]:
    return _zapytanie(
        sciezka_bazy, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)
    )


# --- kartoteka pozycji ---


def test_formularz_pozycji_nie_podstawia_wartosci_i_wymaga_stawki(qtbot, monkeypatch):
    dialog = FormularzZapisu("Dodaj pozycję kartoteki", dialogi_modul._POLA_POZYCJI_KARTOTEKI)
    qtbot.addWidget(dialog)
    assert set(dialog.wartosci().values()) == {""}

    ostrzezenia = _przechwyc_ostrzezenia(monkeypatch)
    dialog._sprobuj_zaakceptowac()
    assert ostrzezenia and ostrzezenia[0].startswith("Uzupełnij: ")
    assert "Stawka VAT" in ostrzezenia[0]
    assert "Nazwa" in ostrzezenia[0]


def test_dodanie_pozycji_zapisuje_wiersz_i_dziennik(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.KartotekaPozycjiDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)

    _formularz_zaakceptowany(
        monkeypatch,
        {
            "nazwa": "Usługa programistyczna",
            "jm": "godz",
            "cena_netto": "120,50",
            "stawka_vat": "23",
            "zalacznik_15": "nie",
            "towar_zal15": "",
        },
    )
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    dialog._dodaj()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty[0].startswith("Pozycja nr ")
    wiersze = _zapytanie(
        sciezka_bazy, "SELECT nazwa, jm, cena_netto, stawka_vat, zalacznik_15, aktywna FROM pozycja_kartoteki"
    )
    assert len(wiersze) == 1
    nazwa, jm, cena, stawka, zalacznik, aktywna = wiersze[0]
    assert (nazwa, jm, stawka, zalacznik, aktywna) == ("Usługa programistyczna", "godz", "23", 0, 1)
    assert Decimal(cena) == Decimal("120.50")
    assert _dziennik(sciezka_bazy, "pozycja_kartoteki_dodana") == [(1,)]
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)


def test_odczyt_kartoteki_pokazuje_pozycje_z_cena(qtbot, przygotuj):
    cfg, watek, _ = przygotuj(z_pozycja=True)
    dialog = dialogi_modul.KartotekaPozycjiDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)

    assert dialog._tabela.item(0, 1).text() == "Usługa testowa"
    assert dialog._tabela.item(0, 3).text() == "150,00"
    assert dialog._tabela.item(0, 6).text() == "aktywna"


def test_zmiana_ceny_zapisuje_nowa_cene_i_wpis_dziennika(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_pozycja=True)
    dialog = dialogi_modul.KartotekaPozycjiDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)
    dialog._tabela.selectRow(0)
    assert dialog._przycisk_cena.isEnabled()

    _formularz_zaakceptowany(monkeypatch, {"cena_netto": "200,00"})
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    dialog._zmien_cene()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    cena = _zapytanie(sciezka_bazy, "SELECT cena_netto FROM pozycja_kartoteki")[0][0]
    assert Decimal(cena) == Decimal("200.00")
    assert _dziennik(sciezka_bazy, "pozycja_kartoteki_cena") == [(1,)]


def test_wycofanie_i_przywrocenie_pozycji_zapisuje_stan(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_pozycja=True)
    dialog = dialogi_modul.KartotekaPozycjiDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)
    komunikaty = _przechwyc_komunikaty(monkeypatch)

    dialog._tabela.selectRow(0)
    dialog._zmien_stan()
    qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=5000)
    assert "wycofana" in komunikaty[0]
    assert _zapytanie(sciezka_bazy, "SELECT aktywna FROM pozycja_kartoteki") == [(0,)]
    assert _dziennik(sciezka_bazy, "pozycja_kartoteki_stan") == [(1,)]

    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)
    dialog._tabela.selectRow(0)
    dialog._zmien_stan()
    qtbot.waitUntil(lambda: len(komunikaty) == 2, timeout=5000)
    assert _zapytanie(sciezka_bazy, "SELECT aktywna FROM pozycja_kartoteki") == [(1,)]
    assert _dziennik(sciezka_bazy, "pozycja_kartoteki_stan") == [(2,)]


def test_odmowa_nieobslugiwanej_stawki_nie_zmienia_kartoteki(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_pozycja=True)
    dialog = dialogi_modul.KartotekaPozycjiDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)

    odmowy = _przechwyc_odmowy(monkeypatch)
    dialog._wyslij(
        dialogi_modul._POL_KARTOTEKA_DODAJ,
        dialogi_modul.polecenia.dodaj_pozycje_kartoteki,
        opis="Próba z nieistniejącą stawką.",
        nazwa="Usługa zła",
        jm="szt",
        cena_netto="10,00",
        stawka_vat="19",
        zalacznik_15=False,
    )

    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert _zapytanie(sciezka_bazy, "SELECT count(*) FROM pozycja_kartoteki") == [(1,)]
    assert _dziennik(sciezka_bazy, "pozycja_kartoteki_dodana") == [(1,)]


# --- szablony cykliczne ---

_WARTOSCI_SZABLONU = {
    "nazwa": "Abonament miesięczny",
    "nabywca_nip": NIP_NABYWCY,
    "nabywca_nazwa": "Nabywca Testowy",
    "nabywca_adres_l1": "ul. Testowa 1",
    "nabywca_adres_l2": "00-001 Testowo",
    "tryb_vat": "zwolniony_113",
    "miejsce_wystawienia": "Testowo",
    "sprzedawca_adres_l1": "ul. Sprzedawcy 2",
    "sprzedawca_adres_l2": "00-002 Testowo",
    "co_ile_miesiecy": "1",
    "dzien_wystawienia": "10",
    "od": "2026-01-10",
    "termin_platnosci_dni": "14",
    "pozycja_nazwa": "Usługa abonamentowa",
    "pozycja_ilosc": "1",
    "pozycja_jm": "szt",
    "pozycja_cena_netto": "100,00",
    "pozycja_stawka_vat": "zw",
    "pozycja_zalacznik_15": "nie",
    "pozycja_towar_zal15": "",
    "gtu": "",
    "tp": "nie",
    "usluga_budowlana": "nie",
    "usluga_art19a_5pkt4": "nie",
    "usluga_art19a_ust3_4": "nie",
    "usluga_okresowa": "nie",
    "okres_regula": "",
    "jst": "nie",
    "jst_nip": "",
    "jst_nazwa": "",
    "gv": "nie",
    "gv_nip": "",
    "gv_nazwa": "",
}


def test_formularz_szablonu_zatrzymuje_sie_na_pustym_polu_wymaganym(qtbot, monkeypatch):
    dialog = FormularzZapisu("Dodaj szablon", dialogi_modul._POLA_SZABLONU_CYKLICZNEGO)
    qtbot.addWidget(dialog)
    ostrzezenia = _przechwyc_ostrzezenia(monkeypatch)
    dialog._sprobuj_zaakceptowac()
    assert ostrzezenia and "Nazwa szablonu" in ostrzezenia[0]
    # Termin płatności jest opcjonalny, więc sam nie blokuje formularza.
    assert "Termin płatności" not in ostrzezenia[0]


def test_szablon_dodaj_zatrzymaj_wznow_zapisuje_wiersze_i_dziennik(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.SzablonyCykliczneDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)
    komunikaty = _przechwyc_komunikaty(monkeypatch)

    _formularz_zaakceptowany(monkeypatch, _WARTOSCI_SZABLONU)
    dialog._dodaj()
    qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=5000)
    assert komunikaty[0].startswith("Zapisano szablon cykliczny nr ")
    wiersze = _zapytanie(
        sciezka_bazy,
        "SELECT nazwa, aktywny, co_ile_miesiecy, dzien_wystawienia, termin_platnosci_dni, od "
        "FROM szablon_cykliczny",
    )
    assert wiersze == [("Abonament miesięczny", 1, 1, 10, 14, "2026-01-10")]
    assert _dziennik(sciezka_bazy, "szablon_cykliczny_dodany") == [(1,)]

    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)
    dialog._tabela.selectRow(0)
    dialog._zatrzymaj()
    qtbot.waitUntil(lambda: len(komunikaty) == 2, timeout=5000)
    assert "zatrzymany" in komunikaty[1]
    assert _zapytanie(sciezka_bazy, "SELECT aktywny FROM szablon_cykliczny") == [(0,)]
    assert _dziennik(sciezka_bazy, "szablon_cykliczny_zatrzymany") == [(1,)]

    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)
    dialog._tabela.selectRow(0)
    dialog._wznow()
    qtbot.waitUntil(lambda: len(komunikaty) == 3, timeout=5000)
    assert "wznowiony" in komunikaty[2]
    assert _zapytanie(sciezka_bazy, "SELECT aktywny FROM szablon_cykliczny") == [(1,)]
    assert _dziennik(sciezka_bazy, "szablon_cykliczny_wznowiony") == [(1,)]


def test_znaczniki_szablonu_w_oknie_zapisuja_jst_z_podmiotem(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.SzablonyCykliczneDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)
    komunikaty = _przechwyc_komunikaty(monkeypatch)

    _formularz_zaakceptowany(monkeypatch, _WARTOSCI_SZABLONU)
    dialog._dodaj()
    qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=5000)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)

    _formularz_zaakceptowany(
        monkeypatch,
        {"jst": "tak", "jst_nip": "1234563218", "jst_nazwa": "Gmina Testowa", "gv": "nie", "gv_nip": "", "gv_nazwa": ""},
    )
    dialog._tabela.selectRow(0)
    dialog._znaczniki()
    qtbot.waitUntil(lambda: len(komunikaty) == 2, timeout=5000)
    assert "odpowiedzi JST i GV" in komunikaty[1]
    assert _zapytanie(sciezka_bazy, "SELECT jst, jst_nip, jst_nazwa, gv FROM szablon_cykliczny") == [
        (1, "1234563218", "Gmina Testowa", 0)
    ]


def test_szablon_z_niecalkowita_liczba_miesiecy_zatrzymuje_okno(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.SzablonyCykliczneDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)

    _formularz_zaakceptowany(monkeypatch, {**_WARTOSCI_SZABLONU, "co_ile_miesiecy": "miesiąc"})
    ostrzezenia = _przechwyc_ostrzezenia(monkeypatch)
    dialog._dodaj()

    assert ostrzezenia == ["Pole „Co ile miesięcy” ma być liczbą całkowitą."]
    assert _zapytanie(sciezka_bazy, "SELECT count(*) FROM szablon_cykliczny") == [(0,)]


def test_szablon_z_zla_stawka_jest_odmowa_bez_zapisu(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.SzablonyCykliczneDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)

    odmowy = _przechwyc_odmowy(monkeypatch)
    dialog._wyslij(
        dialogi_modul._POL_SZABLONY_DODAJ,
        dialogi_modul.polecenia.dodaj_szablon_cykliczny,
        opis="Próba z nieistniejącą stawką.",
        nazwa="Abonament zły",
        nabywca_nip=NIP_NABYWCY,
        nabywca_nazwa="Nabywca Testowy",
        nabywca_adres_l1="ul. Testowa 1",
        nabywca_adres_l2="00-001 Testowo",
        tryb_vat="zwolniony_113",
        miejsce_wystawienia="Testowo",
        sprzedawca_adres_l1="ul. Sprzedawcy 2",
        sprzedawca_adres_l2="00-002 Testowo",
        termin_platnosci_dni=None,
        pozycje=[
            {
                "nazwa": "Usługa",
                "ilosc": "1",
                "jm": "szt",
                "cena_netto": "100,00",
                "stawka_vat": "19",
                "zalacznik_15": False,
            }
        ],
        co_ile_miesiecy=1,
        dzien_wystawienia=10,
        od=date(2026, 1, 10),
        jst=False,
        jst_nip=None,
        jst_nazwa=None,
        gv=False,
        gv_nip=None,
        gv_nazwa=None,
    )

    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert _zapytanie(sciezka_bazy, "SELECT count(*) FROM szablon_cykliczny") == [(0,)]
    assert _dziennik(sciezka_bazy, "szablon_cykliczny_dodany") == [(0,)]


@pytest.mark.parametrize("ilosc", ["0", "-1"])
def test_szablon_z_zerowa_lub_ujemna_ilascia_jest_odmowa_bez_zapisu(qtbot, przygotuj, monkeypatch, ilosc):
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.SzablonyCykliczneDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)

    odmowy = _przechwyc_odmowy(monkeypatch)
    _formularz_zaakceptowany(monkeypatch, {**_WARTOSCI_SZABLONU, "pozycja_ilosc": ilosc})
    dialog._dodaj()

    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert "Pozycja 1 szablonu: Ilość pozycji musi być dodatnia." in odmowy[0]
    assert _zapytanie(sciezka_bazy, "SELECT count(*) FROM szablon_cykliczny") == [(0,)]


def test_formularz_szablonu_wymaga_wyboru_tp_i_uslugi_budowlanej(qtbot, monkeypatch):
    dialog = FormularzZapisu("Dodaj szablon", dialogi_modul._POLA_SZABLONU_CYKLICZNEGO)
    qtbot.addWidget(dialog)
    ostrzezenia = _przechwyc_ostrzezenia(monkeypatch)
    dialog._sprobuj_zaakceptowac()
    # Brak zaznaczenia to brak odpowiedzi: program nie zakłada „nie” za człowieka.
    assert ostrzezenia and "Nabywca jest podmiotem powiązanym (TP)" in ostrzezenia[0]
    assert "Usługa budowlana lub budowlano-montażowa" in ostrzezenia[0]
    # Kody GTU są opcjonalne: puste pole go nie zatrzymuje.
    assert "Kody GTU" not in ostrzezenia[0]


@pytest.mark.parametrize(
    ("pola", "oczekiwane"),
    [
        ({"gtu": "12", "tp": "tak", "usluga_budowlana": "nie"}, ("12", 1, 0)),
        ({"gtu": "", "tp": "nie", "usluga_budowlana": "tak"}, ("", 0, 1)),
    ],
)
def test_szablon_zapisuje_gtu_tp_i_usluge_budowlana_z_formularza(
    qtbot, przygotuj, monkeypatch, pola, oczekiwane
):
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.SzablonyCykliczneDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)
    komunikaty = _przechwyc_komunikaty(monkeypatch)

    _formularz_zaakceptowany(monkeypatch, {**_WARTOSCI_SZABLONU, **pola})
    dialog._dodaj()
    qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=5000)
    # Te pola trafiają do szablonu, a z szablonu do każdego planu i rejestru VAT.
    assert _zapytanie(sciezka_bazy, "SELECT gtu, tp, usluga_budowlana FROM szablon_cykliczny") == [oczekiwane]


def test_szablon_zapisuje_znaczniki_art19a_i_okresowej_z_formularza(qtbot, przygotuj, monkeypatch):
    """Znaczniki usługi z art. 19a ust. 5 pkt 4 i usługi okresowej z okna trafiają do szablonu (1 = tak)."""
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.SzablonyCykliczneDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)
    komunikaty = _przechwyc_komunikaty(monkeypatch)

    _formularz_zaakceptowany(
        monkeypatch,
        {**_WARTOSCI_SZABLONU, "usluga_art19a_5pkt4": "tak", "usluga_okresowa": "tak", "okres_regula": "miesiac-sprzedazy"},
    )
    dialog._dodaj()
    qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=5000)
    assert _zapytanie(sciezka_bazy, "SELECT usluga_art19a_5pkt4, usluga_okresowa FROM szablon_cykliczny") == [(1, 1)]


def test_szablon_zapisuje_flage_art19a_ust3_4_z_formularza(qtbot, przygotuj, monkeypatch):
    """Flaga usługi z art. 19a ust. 3 i 4 z okna trafia do szablonu z regułą okresu, a ust. 5 pkt 4 zostaje 0."""
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.SzablonyCykliczneDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)
    komunikaty = _przechwyc_komunikaty(monkeypatch)

    _formularz_zaakceptowany(
        monkeypatch,
        {**_WARTOSCI_SZABLONU, "usluga_art19a_ust3_4": "tak", "okres_regula": "miesiac-sprzedazy"},
    )
    dialog._dodaj()
    qtbot.waitUntil(lambda: len(komunikaty) == 1, timeout=5000)
    assert _zapytanie(
        sciezka_bazy, "SELECT usluga_art19a_ust3_4, usluga_art19a_5pkt4, okres_regula FROM szablon_cykliczny"
    ) == [(1, 0, "miesiac_sprzedazy")]


def _otworz_ponownie(qtbot, klasa, cfg, watek) -> None:
    """Okno zamknięte i otwarte ponownie na tym samym wątku: drugie `zarejestruj` nie może rzucić ValueError."""
    pierwsze = klasa(cfg, watek)
    qtbot.addWidget(pierwsze)
    pierwsze.reject()
    drugie = klasa(cfg, watek)
    qtbot.addWidget(drugie)
    qtbot.waitUntil(lambda: drugie._tabela.rowCount() == 0, timeout=5000)
    drugie.reject()


def test_kartoteka_pozycji_otwarta_ponownie_nie_rzuca_przy_rejestracji(qtbot, przygotuj):
    cfg, watek, _ = przygotuj()
    _otworz_ponownie(qtbot, dialogi_modul.KartotekaPozycjiDialog, cfg, watek)


def test_szablony_cykliczne_otwarte_ponownie_nie_rzuca_przy_rejestracji(qtbot, przygotuj):
    cfg, watek, _ = przygotuj()
    _otworz_ponownie(qtbot, dialogi_modul.SzablonyCykliczneDialog, cfg, watek)
