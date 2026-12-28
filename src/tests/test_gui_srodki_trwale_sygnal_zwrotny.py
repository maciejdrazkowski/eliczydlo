"""Ekran „Środki trwałe" — sygnał zwrotny po kliknięciu, gdy odpowiedź
jest ZALEGŁA (podmiot przełączony w trakcie zlecenia). 
twarz trzecia (martwe przyciski) i twarz druga (błąd zaległego
zlecenia) — ten sam defekt, ta sama łata co `gui/screens/podatki.py`
(patrz `tests/test_gui_podatki_sygnal_zwrotny.py`, wzorzec skopiowany
stąd świadomie).

Przegląd ekranów nazwał dwa martwe przyciski tego ekranu:
`_przycisk_przyjmij`, `_przycisk_odswiez` — oba bramkowane WYŁĄCZNIE
flagą „zajęty" (`_ustaw_zajety`), nie zaznaczeniem, więc `_selekcja_
zmieniona` sama w sobie ich nie odblokowywała."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QDialog, QMessageBox, QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import dialogi_srodki_trwale as dialogi_modul
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.srodki_trwale import (
    _POL_JPK_ST,
    _POL_LISTA_DO_NIE_SRODEK,
    _POL_LISTA_FAKTUR,
    _POL_LISTA_WPISOW_ZBYCIA,
    _POL_NAPRAWA_PODGLAD,
    _POL_NAPRAWA_ZATWIERDZ,
    _POL_NIE_SRODEK,
    _POL_PLAN,
    _POL_PRZYJMIJ,
    _POL_SAMOCHOD,
    _POL_STORNUJ_ODPIS,
    _POL_ZAKSIEGUJ_ODPIS,
    _POL_ZBADZ,
    _POL_ZMIEN_STAWKE,
    EkranSrodkiTrwale,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksiegi.amortyzacja import WynikOdpisu as WynikOdpisuKsiegi
from eliczydlo.uslugi.kpir import WynikOdpisu

NIP_A = "1111111111"
NIP_B = "9999999999"


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_A},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek(cfg, tmp_path, qapp) -> WatekBazy:
    """Wątek ZBUDOWANY, nieuruchomiony — `run` nigdy nie startuje, więc
    nie ma czego zatrzymywać, a `router_bledow` i sygnał `wynik_gotowy`
    są gotowe już po konstruktorze."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Namiastka `OknoGlowne`: widżet-rodzic z atrybutem
    `kontekst_powloki` — tyle, ile szuka `dialogi.znajdz_powloke`."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranSrodkiTrwale:
    e = EkranSrodkiTrwale(cfg, watek, parent=okno_z_powloka)
    qtbot.addWidget(e)
    return e


@pytest.fixture
def okna(monkeypatch) -> list[tuple[str, str]]:
    """Wszystko, co ekran mógłby powiedzieć użytkownikowi — w jednej
    liście, żeby test mógł sprawdzić, że zaległa odpowiedź NIE pokazała
    niczego. Łapie też `pokaz_blad_domenowy` (buduje własny `QMessageBox`
    i woła `.exec` instancyjnie)."""
    zapis: list[tuple[str, str]] = []

    def _statyczne(nazwa):
        def _f(rodzic, tytul, tekst, *a, **k):
            zapis.append((nazwa, f"{tytul}: {tekst}"))
            return QMessageBox.StandardButton.Ok

        return _f

    for nazwa in ("information", "warning", "critical", "question"):
        monkeypatch.setattr(QMessageBox, nazwa, staticmethod(_statyczne(nazwa)))
    monkeypatch.setattr(
        QMessageBox,
        "exec",
        lambda self: (
            zapis.append(("exec", f"{self.windowTitle()}: {self.text()}")),
            QMessageBox.StandardButton.Ok,
        )[1],
    )
    return zapis


def _monkeypatch_przyjmij_dialog(monkeypatch) -> None:
    def _exec_wypelniony(self):
        self._pole_nazwa.setText("Laptop roboczy")
        self._pole_kst.setText("491")
        self._data_przyjecia.setDate(QDate(2026, 3, 5))
        self._pole_wartosc.setText("12 000,00")
        self._pole_stawka.setText("20")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_modul.PrzyjmijSrodekDialog, "exec", _exec_wypelniony)


def test_zalegly_wynik_po_zmianie_podmiotu_nie_zostawia_martwych_przyciskow(
    ekran, okno_z_powloka, okna, monkeypatch
):
    """Wymaganie: `_podmiot_zmieniony` musi odblokować przyciski
    SAM, natychmiast — nie licząc na to, że zaległa odpowiedź kiedyś
    wróci i to zrobi za niego (nie wróci: `przyjmij` ją odrzuci).

    MUTACJA: zamień `self._ustaw_zajety(False)` z powrotem na
    `self._selekcja_zmieniona` w `_podmiot_zmieniony`
    (`gui/screens/srodki_trwale.py`) — te dwie asercje `enabled`
    czerwienieją, reszta pliku zostaje zielona."""
    _monkeypatch_przyjmij_dialog(monkeypatch)
    ekran._przycisk_przyjmij.click()
    assert ekran._przycisk_przyjmij.isEnabled() is False
    assert ekran._przycisk_odswiez.isEnabled() is False

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)

    assert ekran._przycisk_przyjmij.isEnabled() is True
    assert ekran._przycisk_odswiez.isEnabled() is True
    assert okna == []


def test_zalegly_blad_po_zmianie_podmiotu_nie_pokazuje_okna(
    ekran, okno_z_powloka, watek, okna, monkeypatch
):
    """Wymaganie, twarz druga (»odpowiedź, która przychodzi
    późno«, oś błędu — `_blad` obok `_wynik_gotowy`): błąd zlecenia
    wysłanego PRZED przełączeniem podmiotu nie ma prawa pokazać okna
    komunikatu opisującego podmiot, którego właściciel już nie ogląda.

    MUTACJA: usuń `if not self._kontekst.przyjmij(id_polecenia): return`
    z początku `_blad` (`gui/screens/srodki_trwale.py`) — ten test
    czerwienieje (okno się pojawia), reszta pliku zostaje zielona."""
    # Zapis `_POL_PRZYJMIJ` zlecony PRZED przełączeniem podmiotu — zlecenie
    # w locie, które przy przełączeniu staje się zaległe. Wątek nieuruchomiony
    # (fixtura `watek`): zlecenie zostaje w kolejce bez wyniku.
    # Zlecenie idzie przez KONTEKST EKRANU (`ekran._kontekst`), nie przez powłokę
    # okna: ekran sprawdza własną kolejkę rewizji (`PowlokaEkranu`, dlaczego w dialogi.py).
    ekran._kontekst.wyslij(
        watek,
        _POL_PRZYJMIJ,
        lambda *a, **k: None,
        opis="Przyjęcie środka trwałego (zaległe)",
    )

    okno_z_powloka.kontekst_powloki.przelacz_podmiot(NIP_B)
    ekran._blad(_POL_PRZYJMIJ, RuntimeError("błąd z poprzedniego podmiotu"))

    assert okna == [], f"zaległy błąd pokazał komunikat: {okna}"


#: Id, które ekran zajmuje (zasłona i wyłączone przyciski) przed zleceniem. Listy odczytu i eksportu
#: nie zajmują ekranu, więc po ich błędzie nie ma czego zdejmować.
_ZAJMUJACE_EKRAN = (
    _POL_PLAN,
    _POL_PRZYJMIJ,
    _POL_ZAKSIEGUJ_ODPIS,
    _POL_STORNUJ_ODPIS,
    _POL_LISTA_FAKTUR,
    _POL_NIE_SRODEK,
    _POL_LISTA_DO_NIE_SRODEK,
    _POL_LISTA_WPISOW_ZBYCIA,
    _POL_ZBADZ,
    _POL_JPK_ST,
    _POL_ZMIEN_STAWKE,
    _POL_SAMOCHOD,
    _POL_NAPRAWA_PODGLAD,
    _POL_NAPRAWA_ZATWIERDZ,
)


@pytest.mark.parametrize("id_polecenia", _ZAJMUJACE_EKRAN)
def test_blad_biezacego_podmiotu_odblokowuje_ekran(ekran, watek, okna, id_polecenia):
    # Błąd zlecenia z bieżącego podmiotu musi dojść przez router do TEGO ekranu (nie do odbiorcy
    # domyślnego), zdjąć zasłonę i włączyć „Przyjmij”. Bez tego ekran zostaje zablokowany do
    # przełączenia podmiotu. Komunikat o błędzie pokazuje się dokładnie raz.
    ekran._ustaw_zajety(True)
    ekran._kontekst.wyslij(watek, id_polecenia, lambda *a, **k: None, opis="zlecenie w locie")
    assert not ekran._zaslona.isHidden()
    assert not ekran._przycisk_przyjmij.isEnabled()

    watek.blad.emit(id_polecenia, RuntimeError("błąd bieżącego podmiotu"))

    assert ekran._zaslona.isHidden()
    assert ekran._przycisk_przyjmij.isEnabled() is True
    assert len(okna) == 1, okna


def test_storno_odpisu_po_sukcesie_zdejmuje_zaslone(ekran, watek, okna):
    # Po sukcesie storna nie było odpowiedzi, która zdejmuje zasłonę: ekran zostawał zajęty do
    # przełączenia podmiotu. Wynik niesie wpis KPiR storna (ujemny wpis, KPiR się nie kasuje).
    ekran._ustaw_zajety(True)
    ekran._kontekst.wyslij(watek, _POL_STORNUJ_ODPIS, lambda *a, **k: None, opis="storno w locie")

    watek.wynik_gotowy.emit(_POL_STORNUJ_ODPIS, WynikOdpisu(kpir_wpis_id=17, eksport=[]))

    assert ekran._zaslona.isHidden()
    assert ekran._przycisk_przyjmij.isEnabled() is True
    assert okna == [("information", "Storno odpisu zapisane: Storno zapisane. Wpis w księdze: kpir_wpis id=17.")]


def test_odpis_z_ostrzezeniem_pokazuje_ostrzezenie_w_oknie(ekran, watek, okna):
    # Odpis z nkup z limitu, przy którym w okresie stoi ręczny nkup bez dekretu: okno pokazuje ostrzeżenie jako uwagę,
    # a nie zwykłe potwierdzenie, więc człowiek go przeczyta.
    tekst = "W tym okresie jest ręczny koszt niepodatkowy bez numeru dekretu: wiersz nr 7 (28.02.2027, 1250,00 zł, Mandat)."
    ekran._ustaw_zajety(True)
    ekran._kontekst.wyslij(watek, _POL_ZAKSIEGUJ_ODPIS, lambda *a, **k: None, opis="odpis w locie")

    watek.wynik_gotowy.emit(
        _POL_ZAKSIEGUJ_ODPIS,
        WynikOdpisuKsiegi(
            odpis_id=1, dekret_id=3, srodek_trwaly_id=1, miesiac="2027-02",
            kwota=Decimal("1250.00"), konto_umorzenia="070", ostrzezenie=tekst,
        ),
    )

    assert ekran._zaslona.isHidden()
    assert len(okna) == 1
    rodzaj, komunikat = okna[0]
    assert rodzaj == "warning"
    assert komunikat.startswith("Zaksięgowano odpis, sprawdź ostrzeżenie: ")
    assert tekst in komunikat
