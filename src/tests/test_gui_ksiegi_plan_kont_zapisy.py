"""Ekran „Księgowość > Plan kont": zapisy planu z okna przez prawdziwy `WatekBazy`.

Okno zakłada, zamyka i opisuje konta oraz zasiewa wzorzec przez te same adaptery co CLI
(`polecenia.zasiej_plan_kont`, `dodaj_konto`, `zamknij_konto`, `ustaw_znacznik_jpk_kr`).
Dowód to wiersz w tabeli `konto`, nie stan przycisku. Formularz nie ma wartości domyślnych:
puste pole wymagane zatrzymuje go komunikatem, a odmowa usługi nie zmienia planu.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import sqlite3

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens import ksiegi_plan_kont as ekran_modul
from eliczydlo.gui.formularz_zapisu import FormularzZapisu
from eliczydlo.gui.screens.ksiegi_plan_kont import EkranPlanKont
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.stare_fikstury import NIP_TESTOWY_SPOLKA, kontekst_testowy, oznacz_podmiot

ROK = 2026


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa sp. z o.o.", "nip": NIP_TESTOWY_SPOLKA, "forma_prawna": "sp_zoo"},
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
    """Fabryka: baza spółki z pustym albo zasianym planem kont i uruchomiony wątek bazy."""
    watki: list[WatekBazy] = []

    def przygotuj_watek(*, z_planem: bool) -> tuple[Konfiguracja, WatekBazy, Path]:
        cfg = _cfg(tmp_path)
        sciezka_bazy = tmp_path / "test.db"
        conn = db.polacz(sciezka_bazy)
        db.migruj(conn)
        oznacz_podmiot(conn, nip=NIP_TESTOWY_SPOLKA, nazwa="Testowa sp. z o.o.")
        if z_planem:
            uslugi_ksiegi.zasiej_plan_kont(
                conn,
                kontekst=kontekst_testowy("zasiew okna planu kont", nip=NIP_TESTOWY_SPOLKA),
                obowiazuje_od=date(ROK, 1, 1),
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


def _liczba_kont(sciezka_bazy: Path) -> int:
    conn = db.polacz(sciezka_bazy)
    try:
        return int(conn.execute("SELECT count(*) FROM konto").fetchone()[0])
    finally:
        conn.close()


def _wiersz_konta(sciezka_bazy: Path, numer: str) -> tuple | None:
    conn = db.polacz(sciezka_bazy)
    try:
        wiersz = conn.execute(
            "SELECT numer, rodzaj, typ_salda, znacznik_jpk_kr, obowiazuje_do FROM konto WHERE numer = ?",
            (numer,),
        ).fetchone()
        return None if wiersz is None else tuple(wiersz)
    finally:
        conn.close()


def _czekaj_na_odczyt(qtbot, pomost_zadan, ekran: EkranPlanKont) -> None:
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_PLAN_KONT, timeout=5000):
        ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._przycisk_odswiez.isEnabled(), timeout=5000)


def _formularz_zaakceptowany(monkeypatch, wartosci: dict[str, str]) -> None:
    monkeypatch.setattr(FormularzZapisu, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(FormularzZapisu, "wartosci", lambda self: dict(wartosci))


def _przechwyc_komunikaty(monkeypatch) -> list[str]:
    komunikaty: list[str] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox,
        "information",
        lambda _rodzic, _tytul, tresc: komunikaty.append(tresc),
    )
    return komunikaty


def _przechwyc_odmowy(monkeypatch) -> list[str]:
    odmowy: list[str] = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(str(wyjatek)))
    return odmowy


# --- formularz ---


def test_formularz_nie_podstawia_zadnej_wartosci(qtbot):
    dialog = FormularzZapisu("Dodaj konto", ekran_modul._POLA_DODAJ)
    qtbot.addWidget(dialog)
    assert dialog.wartosci() == {
        "numer": "",
        "nazwa": "",
        "rodzaj": "",
        "typ_salda": "",
        "obowiazuje_od_tekst": "",
        "znacznik_jpk_kr": "",
    }


def test_pusty_formularz_zatrzymuje_sie_na_pierwszym_wymaganym_polu(qtbot, monkeypatch):
    dialog = FormularzZapisu("Dodaj konto", ekran_modul._POLA_DODAJ)
    qtbot.addWidget(dialog)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "warning", lambda _rodzic, _tytul, tresc: ostrzezenia.append(tresc)
    )
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert ostrzezenia and ostrzezenia[0].startswith("Uzupełnij: ")
    assert "Numer konta" in ostrzezenia[0]
    # Znacznik JPK_KR jest opcjonalny, więc sam nie blokuje formularza.
    assert "Znacznik JPK_KR" not in ostrzezenia[0]


# --- ekran: zapisy przez WatekBazy ---


def test_zasiej_z_ekranu_zaklada_wzorcowy_plan(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_planem=False)
    ekran = EkranPlanKont(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    assert ekran._przycisk_zasiej.isEnabled()

    _formularz_zaakceptowany(monkeypatch, {"obowiazuje_od_tekst": f"{ROK}-01-01"})
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    ekran._zasiej()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty[0].startswith("Zasiano ")
    assert _liczba_kont(sciezka_bazy) > 0
    qtbot.waitUntil(lambda: len(ekran._wiersze) > 0, timeout=5000)
    assert not ekran._przycisk_zasiej.isEnabled()


def test_dodaj_konto_z_ekranu_zapisuje_wiersz(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_planem=True)
    ekran = EkranPlanKont(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)

    _formularz_zaakceptowany(
        monkeypatch,
        {
            "numer": "130.1",
            "nazwa": "Bank testowy",
            "rodzaj": "bilansowe",
            "typ_salda": "Wn",
            "obowiazuje_od_tekst": f"{ROK}-01-01",
            "znacznik_jpk_kr": "",
        },
    )
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    ekran._dodaj()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == ["Konto dodane do planu kont."]
    assert _wiersz_konta(sciezka_bazy, "130.1") == ("130.1", "bilansowe", "Wn", None, None)
    qtbot.waitUntil(lambda: any(w.numer == "130.1" for w in ekran._wiersze), timeout=5000)


def test_zamknij_i_znacznik_zaznaczonego_konta(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_planem=True)
    ekran = EkranPlanKont(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    indeks = [w.numer for w in ekran._wiersze].index("130")
    ekran._tabela.selectRow(indeks)
    assert ekran._przycisk_zamknij.isEnabled()
    assert ekran._przycisk_znacznik.isEnabled()

    _formularz_zaakceptowany(monkeypatch, {"obowiazuje_do_tekst": f"{ROK}-12-31"})
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    ekran._zamknij()
    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert _wiersz_konta(sciezka_bazy, "130")[4] == f"{ROK}-12-31"
    qtbot.waitUntil(
        lambda: any(w.numer == "130" and w.obowiazuje_do == f"{ROK}-12-31" for w in ekran._wiersze),
        timeout=5000,
    )
    # Przeładowanie planu czyści zaznaczenie, więc konto wybiera się ponownie.
    ekran._tabela.selectRow([w.numer for w in ekran._wiersze].index("130"))

    _formularz_zaakceptowany(monkeypatch, {"znacznik": "Kasa"})
    ekran._znacznik()
    qtbot.waitUntil(lambda: len(komunikaty) == 2, timeout=5000)
    assert _wiersz_konta(sciezka_bazy, "130")[3] == "Kasa"


def test_konto_dodane_dostaje_miejsce_w_sprawozdaniu(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_planem=True)
    with sqlite3.connect(sciezka_bazy) as conn:
        conn.execute(
            "INSERT INTO konto (numer, nazwa, zespol, rodzaj, typ_salda, obowiazuje_od) "
            f"VALUES ('410', 'Usługi testowe', 4, 'wynikowe', 'Wn', '{ROK}-01-01')"
        )
    ekran = EkranPlanKont(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    ekran._tabela.selectRow([w.numer for w in ekran._wiersze].index("410"))
    assert ekran._przycisk_sprawozdanie.isEnabled()

    _formularz_zaakceptowany(monkeypatch, {"jak": "402"})
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    ekran._sprawozdanie()
    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    qtbot.waitUntil(
        lambda: any(w.numer == "410" and w.sprawozdanie_jak == "402" for w in ekran._wiersze), timeout=5000
    )


def test_odmowa_uslugi_pokazuje_komunikat_i_nie_zmienia_planu(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_planem=True)
    ekran = EkranPlanKont(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    kont_przed = _liczba_kont(sciezka_bazy)

    odmowy = _przechwyc_odmowy(monkeypatch)
    ekran._wyslij_zapis(
        ekran_modul._POL_ZASIEJ,
        ekran_modul.polecenia.zasiej_plan_kont,
        "Zasiewanie wzorcowego planu kont.",
        obowiazuje_od_tekst=f"{ROK}-01-01",
    )
    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)

    assert "W planie kont jest już" in odmowy[0]
    assert _liczba_kont(sciezka_bazy) == kont_przed
