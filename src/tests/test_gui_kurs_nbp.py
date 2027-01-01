"""Okno: przycisk „Pobierz z NBP" w dialogu faktury zagranicznej.

Dialog w testach dostaje `httpx.Client` z atrapą (ten sam wzorzec co
`KreatorFakturyDialog` i `test_gui_kontrahenci.py`), więc sieć nie jest
dotykana. Sprawdzane jest to, co widać: pobranie na kliknięcie PODSTAWIA
propozycję do pól kursu i tabeli (zapis robi dopiero „Dodaj i
zaksięguj"), odmowy idą do etykiety, a puste waluta/data nie zlecają
niczego.
"""

from __future__ import annotations

from datetime import date

import httpx
import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate, Qt

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.dialogi_ksef import ZakupZagranicznyDialog
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.stare_fikstury import oznacz_podmiot
from tests.gui.fikstury_qt import PomostZadan

_PIATEK = "2026-11-27"
_PONIEDZIALEK = "2026-11-30"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


def _transport_nbp():
    tabele = {
        "2026-11-27": ("231/A/NBP/2026", {"EUR": "4.4673"}),
        "2026-11-30": ("232/A/NBP/2026", {"EUR": "4.4732"}),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        dzien = str(request.url).split("/tables/A/")[1].split("/")[0]
        wpis = tabele.get(dzien)
        if wpis is None:
            return httpx.Response(404, json={"code": 404, "message": "Not Found - Brak danych"})
        numer, kursy = wpis
        pozycje = ", ".join(f'{{"currency":"test","code":"{k}","mid":{v}}}' for k, v in kursy.items())
        return httpx.Response(
            200,
            text=f'[{{"table":"A","no":"{numer}","effectiveDate":"{dzien}","rates":[{pozycje}]}}]',
        )

    return httpx.MockTransport(handler)


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan: PomostZadan):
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
    yield cfg, watek, tmp_path / "test.db"
    watek.zatrzymaj()
    watek.wait()


def _dialog(qtbot, watek_gotowy, pomost_zadan: PomostZadan) -> tuple[ZakupZagranicznyDialog, object]:
    cfg, watek, _sciezka = watek_gotowy
    dialog = ZakupZagranicznyDialog(
        cfg, watek, client_testowy=httpx.Client(transport=_transport_nbp())
    )
    qtbot.addWidget(dialog)
    return dialog, pomost_zadan


def test_pobranie_podstawia_propozycje_do_pol(qtbot, watek_gotowy, pomost_zadan):
    dialog, _ = _dialog(qtbot, watek_gotowy, pomost_zadan)
    dialog._waluta.setText("EUR")
    dialog._data_wystawienia.setDate(QDate(2026, 12, 1))

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        dialog._pobierz_kurs_nbp("pit")

    assert dialog._kurs.text() == "4,4732"
    assert dialog._tabela.text() == "232/A/NBP/2026"
    assert "propozycja" in dialog._etykieta_nbp.text().lower()
    assert "232/A/NBP/2026" in dialog._etykieta_nbp.text()
    assert dialog._przycisk_nbp.isEnabled(), "przycisk wraca po odpowiedzi"


def test_pobranie_schodzi_do_piatku_dla_poniedzialku(qtbot, watek_gotowy, pomost_zadan):
    dialog, _ = _dialog(qtbot, watek_gotowy, pomost_zadan)
    dialog._waluta.setText("EUR")
    dialog._data_wystawienia.setDate(QDate(2026, 11, 30))

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        dialog._pobierz_kurs_nbp("pit")

    assert dialog._kurs.text() == "4,4673"
    assert dialog._tabela.text() == "231/A/NBP/2026"


def test_kurs_vat_trafia_tylko_do_pol_vat(qtbot, watek_gotowy, pomost_zadan):
    """C105#3. Pobranie dla celu 'vat' idzie z dnia obowiązku (wcześniejsza z dat wykonania i zapłaty) i kończy
    wyłącznie w polach VAT; pola kursu PIT zostają puste. Dane: wykonanie 30.11, wystawienie i zapłata 04.12.
    Dzień obowiązku to 30.11, więc kurs z dnia przed nim to 27.11: 4,4673, tabela 231/A/NBP/2026."""
    dialog, _ = _dialog(qtbot, watek_gotowy, pomost_zadan)
    dialog._waluta.setText("EUR")
    dialog._data_wykonania.setDate(QDate(2026, 11, 30))
    dialog._data_wystawienia.setDate(QDate(2026, 12, 4))
    dialog._data_zaplaty.setDate(QDate(2026, 12, 4))

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        dialog._pobierz_kurs_nbp("vat")

    assert dialog._kurs_vat.text() == "4,4673"
    assert dialog._tabela_vat.text() == "231/A/NBP/2026"
    assert dialog._kurs.text() == ""
    assert dialog._tabela.text() == ""


def test_zmiana_waluty_czysci_kurs_pobrany_z_nbp(qtbot, watek_gotowy, pomost_zadan):
    """C104#5. Kurs i tabela z NBP dotyczą jednej waluty i jednego dnia. Gdy użytkownik zmienia walutę (sygnał
    textEdited, czyli wpisanie znaku), pola kursu i tabeli się czyszczą i nie zostają przy nowej walucie.
    Liczby: po pobraniu 4,4732 i tabela 232; po skasowaniu jednego znaku waluta EU, kurs i tabela puste."""
    dialog, _ = _dialog(qtbot, watek_gotowy, pomost_zadan)
    dialog._waluta.setText("EUR")
    dialog._data_wystawienia.setDate(QDate(2026, 12, 1))
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        dialog._pobierz_kurs_nbp("pit")
    assert dialog._kurs.text() == "4,4732"
    assert dialog._tabela.text() == "232/A/NBP/2026"

    dialog.show()
    qtbot.keyClick(dialog._waluta, Qt.Key.Key_Backspace)

    assert dialog._waluta.text() == "EU"
    assert dialog._kurs.text() == ""
    assert dialog._tabela.text() == ""


def test_odpowiedz_nbp_cudzego_dialogu_nie_trafia_w_pola(qtbot, watek_gotowy, pomost_zadan):
    """C104#6. Dwa dialogi zakupu zagranicznego. Zapytanie NBP zlecone przez pierwszy (zamknięty) dialog ma jego id.
    Drugi dialog nie może go przyjąć jako swojego: id jest unikalny dla instancji, więc odpowiedź odrzucana
    jest na wejściu. Gdyby id było wspólne, kurs dostałby się do pola i sprawdzenie wyniku ruszyłoby zamiast powrotu.
    Dane: brak fałszywych kursów, wynik to zwykły obiekt, którego dialog nie powinien w ogóle dotknąć."""
    pierwszy, _ = _dialog(qtbot, watek_gotowy, pomost_zadan)
    drugi, _ = _dialog(qtbot, watek_gotowy, pomost_zadan)
    assert pierwszy._id_kurs_nbp != drugi._id_kurs_nbp

    drugi._wynik_gotowy(pierwszy._id_kurs_nbp, object())

    assert drugi._kurs.text() == ""
    assert drugi._tabela.text() == ""


def test_bez_waluty_nic_nie_zleca(qtbot, watek_gotowy, pomost_zadan):
    dialog, pomost = _dialog(qtbot, watek_gotowy, pomost_zadan)
    dialog._waluta.setText("")
    dialog._data_wystawienia.setDate(QDate(2026, 12, 1))

    dialog._pobierz_kurs_nbp("pit")

    assert "walutę" in dialog._etykieta_nbp.text().lower()
    assert dialog._kurs.text() == ""
    assert pomost.wyniki == [], "odmowa nie idzie do wątku roboczego"


def test_bez_daty_nic_nie_zleca(qtbot, watek_gotowy, pomost_zadan):
    dialog, pomost = _dialog(qtbot, watek_gotowy, pomost_zadan)
    dialog._waluta.setText("EUR")
    # Pole daty startuje puste ("— wybierz datę —") — niczego nie wpisujemy.

    dialog._pobierz_kurs_nbp("pit")

    assert "art. 11a ust. 2" in dialog._etykieta_nbp.text()
    assert pomost.wyniki == []


def test_pln_odmawia_bez_sieci(qtbot, watek_gotowy, pomost_zadan):
    dialog, pomost = _dialog(qtbot, watek_gotowy, pomost_zadan)
    dialog._waluta.setText("PLN")
    dialog._data_wystawienia.setDate(QDate(2026, 12, 1))

    dialog._pobierz_kurs_nbp("pit")

    assert "PLN nie ma kursu" in dialog._etykieta_nbp.text()
    assert pomost.wyniki == []


def test_awaria_sieci_pokazuje_komunikat_i_pola_zostaja_puste(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, _sciezka = watek_gotowy

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    dialog = ZakupZagranicznyDialog(
        cfg, watek, client_testowy=httpx.Client(transport=httpx.MockTransport(handler))
    )
    qtbot.addWidget(dialog)
    dialog._waluta.setText("EUR")
    dialog._data_wystawienia.setDate(QDate(2026, 12, 1))

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        dialog._pobierz_kurs_nbp("pit")

    assert "NIE POBRANO" in dialog._etykieta_nbp.text()
    assert dialog._kurs.text() == "" and dialog._tabela.text() == ""
    assert dialog._przycisk_nbp.isEnabled()


# --- wiązanie przycisków i dat (R063#4) --------------------------------------------------------


def test_przyciski_nbp_pobieraja_kurs_swojego_toru(qtbot, watek_gotowy, pomost_zadan):
    """Klik „Pobierz z NBP" to kurs PIT z dnia wystawienia, klik „(VAT)" to kurs z dnia obowiązku. Ręcznie:
    wystawienie 1.12 -> dzień kursu 30.11 -> 4,4732 (tabela 232); obowiązek 30.11 -> dzień kursu 27.11 -> 4,4673 (231)."""
    dialog, _ = _dialog(qtbot, watek_gotowy, pomost_zadan)
    dialog._waluta.setText("EUR")
    dialog._data_wystawienia.setDate(QDate(2026, 12, 1))
    dialog._data_wykonania.setDate(QDate(2026, 11, 30))
    dialog._data_zaplaty.setDate(QDate(2026, 12, 4))

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        dialog._przycisk_nbp.click()

    assert dialog._kurs.text() == "4,4732"
    assert dialog._tabela.text() == "232/A/NBP/2026"
    assert dialog._kurs_vat.text() == "" and dialog._tabela_vat.text() == ""

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        dialog._przycisk_nbp_vat.click()

    assert dialog._kurs_vat.text() == "4,4673"
    assert dialog._tabela_vat.text() == "231/A/NBP/2026"


@pytest.mark.parametrize(
    ("wykonania", "zaplaty", "wystawienia", "kurs", "tabela"),
    [
        # Obowiązek 30.11 (zapłata 30.11 wcześniej niż wykonanie 4.12): dzień kursu 27.11. Wystawienie 1.12
        # dałoby dzień kursu 30.11, czyli 4,4732, więc wynik pokazuje, że liczy się obowiązek, a nie wystawienie.
        (QDate(2026, 12, 4), QDate(2026, 11, 30), QDate(2026, 12, 1), "4,4673", "231/A/NBP/2026"),
        # Obowiązek 30.11 (wykonanie 30.11, zapłata 4.12): dzień kursu 27.11, a wystawienie 1.12 nie decyduje.
        (QDate(2026, 11, 30), QDate(2026, 12, 4), QDate(2026, 12, 1), "4,4673", "231/A/NBP/2026"),
        # Obowiązek 1.12 (zapłata 1.12 wcześniej niż wykonanie 4.12): dzień kursu 30.11, czyli 4,4732.
        # Liczenie z wykonania (4.12) szukałoby kursu z 3.12, którego nie ma w tabeli, więc wynik byłby inny.
        (QDate(2026, 12, 4), QDate(2026, 12, 1), QDate(2026, 12, 4), "4,4732", "232/A/NBP/2026"),
    ],
)
def test_kurs_vat_bierze_dzien_obowiazku_z_wczesniejszej_daty(
    qtbot, watek_gotowy, pomost_zadan, wykonania, zaplaty, wystawienia, kurs, tabela
):
    dialog, _ = _dialog(qtbot, watek_gotowy, pomost_zadan)
    dialog._waluta.setText("EUR")
    dialog._data_wykonania.setDate(wykonania)
    dialog._data_zaplaty.setDate(zaplaty)
    dialog._data_wystawienia.setDate(wystawienia)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        dialog._pobierz_kurs_nbp("vat")

    assert dialog._kurs_vat.text() == kurs
    assert dialog._tabela_vat.text() == tabela
    assert dialog._kurs.text() == "" and dialog._tabela.text() == ""


def test_zmiana_daty_czysci_kurs_pit_i_vat(qtbot, watek_gotowy, pomost_zadan):
    """Zmiana daty przez użytkownika (sygnał userDateChanged) czyści kurs i tabelę. `setDate` tego sygnału
    nie emituje, więc test emituje go tak, jak robi to edycja pola."""
    dialog, _ = _dialog(qtbot, watek_gotowy, pomost_zadan)
    dialog._waluta.setText("EUR")
    dialog._data_wystawienia.setDate(QDate(2026, 12, 1))

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        dialog._pobierz_kurs_nbp("pit")
    assert dialog._kurs.text() == "4,4732"

    dialog._data_wystawienia.setDate(QDate(2026, 11, 30))
    dialog._data_wystawienia.userDateChanged.emit(QDate(2026, 11, 30))

    assert dialog._kurs.text() == "" and dialog._tabela.text() == ""


def test_odpowiedz_po_zmianie_daty_nie_wpisuje_kursu(qtbot, watek_gotowy, pomost_zadan):
    """Użytkownik zmienia datę, zanim NBP odpowie na zapytanie o 1.12. Kurs dotyczy innego dnia, więc pola
    zostają puste, a program prosi o ponowne pobranie. Zmiana jest w tym samym bloku co zlecenie, bo odpowiedź
    przetwarza się dopiero w pętli zdarzeń."""
    dialog, _ = _dialog(qtbot, watek_gotowy, pomost_zadan)
    dialog._waluta.setText("EUR")
    dialog._data_wystawienia.setDate(QDate(2026, 12, 1))

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        dialog._pobierz_kurs_nbp("pit")
        dialog._data_wystawienia.setDate(QDate(2026, 11, 30))
        dialog._data_wystawienia.userDateChanged.emit(QDate(2026, 11, 30))

    assert dialog._kurs.text() == "" and dialog._tabela.text() == ""
    assert "zmieniły się" in dialog._etykieta_nbp.text()
    assert dialog._przycisk_nbp.isEnabled()
