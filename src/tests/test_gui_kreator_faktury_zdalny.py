"""Kreator faktury w oknie zdalnym: serwer dostaje napisy formularza (walidacja
zostaje po stronie usługi), a wynik nierozstrzygnięty ma osobny stan z pytaniem
o stan polecenia, bez automatycznego ponowienia.

Serwerem jest udawane łącze testów (`tests/udawane_lacze_zdalne.py`), KSeF to
`httpx.MockTransport` z `test_gui_faktury_sprzedaz.py`.
"""

from __future__ import annotations

import functools
import json
import sqlite3
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.gui import kreator_faktury as kreator_modul
from eliczydlo.bledy import FakturaOdrzuconaError, NieprawidloweDaneError, PodatkiError, WynikNierozstrzygniety
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.klienci.wykonawca_zdalny import (
    KOD_COMMAND_ID_ZREALIZOWANY,
    KOD_KOPIA_NIEAKTUALNA,
    KOD_ZLE_ZADANIE,
    OPERACJA_ZAKONCZENIA,
)
from eliczydlo.klienci.zdalny_klient import OdmowaSerweraError
from tests.test_gui_faktury_sprzedaz import (  # noqa: F401 — fikstury
    _NABYWCA_NIP,
    _SESSREF,
    _mock_handler,
    _wypelnij_kreator,
    mock_ksef_client,
    watek_gotowy,
)

def _zbuduj_kreator(qtbot, watek_gotowy, pomost_zadan, monkeypatch, klient_http):
    cfg, watek = watek_gotowy
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    komunikaty: list[str] = []
    monkeypatch.setattr(
        kreator_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a[2])
    )
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=klient_http)
        qtbot.addWidget(dialog)
    _wypelnij_kreator(dialog)
    dialog.komunikaty_testu = komunikaty
    dialog.wystawione_testu = []
    dialog.faktura_wystawiona.connect(lambda: dialog.wystawione_testu.append(True))
    return dialog, watek

@pytest.fixture
def kreator(qtbot, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client):
    if not watek_gotowy[1].tryb_zdalny:
        pytest.skip("test dotyczy okna zdalnego (ELICZYDLO_TEST_WATEK=zdalny)")
    return _zbuduj_kreator(qtbot, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client)

def _ksef_odrzucajacy(request: httpx.Request) -> httpx.Response:
    """KSeF z twardym „nie” dla TEJ faktury: sesja kończy się błędem, a status
    faktury w sesji jest odmowny (`ksef.wyslij._powod_odrzucenia_faktury`)."""
    sciezka = request.url.path
    if sciezka.endswith(f"/sessions/{_SESSREF}"):
        return httpx.Response(200, json={"status": {"code": 445, "description": "Błąd weryfikacji"}})
    if sciezka.endswith(f"/sessions/{_SESSREF}/invoices"):
        return httpx.Response(
            200, json={"invoices": [{"status": {"code": 415, "description": "Zła struktura", "details": ["pole P_15"]}}]}
        )
    return _mock_handler(request)

@pytest.fixture
def kreator_z_odmowa_ksef(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Kreator na wątku testu (lokalnym albo zdalnym), KSeF odrzuca fakturę."""
    with httpx.Client(transport=httpx.MockTransport(_ksef_odrzucajacy)) as klient:
        yield _zbuduj_kreator(qtbot, watek_gotowy, pomost_zadan, monkeypatch, klient)

def _zapisy_faktury(watek):
    return [w for w in watek.lacze.wywolania if w[1] == "wystaw_fakture_z_formularza"]

def test_serwer_dostaje_napisy_formularza_w_potwierdzonym_zapisie(qtbot, kreator):
    dialog, watek = kreator

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_wystaw.click()

    (_podmiot, _nazwa, argumenty, nazwane, potwierdzenie), = _zapisy_faktury(watek)
    assert potwierdzenie is True
    assert argumenty == ()
    assert "http" not in nazwane, "klient HTTP okna nie idzie przez łącze"
    assert nazwane["nabywca_nip"] == "1111111111"
    pola = nazwane["pola"]
    assert pola["nabywca_nazwa"] == "Gmina Testowa" and pola["miejsce_wystawienia"] == "Warszawa"
    assert all(isinstance(wartosc, (str, bool)) for wartosc in pola.values())
    assert [p["nazwa"] for p in nazwane["pozycje"]] == ["Usługa programistyczna"]
    assert nazwane["pozycje"][0]["cena_netto"] == "1000,00"
    assert all(isinstance(wartosc, (str, bool, type(None))) for p in nazwane["pozycje"] for wartosc in p.values())

def test_data_sprzedazy_wysylana_jest_ta_widoczna_w_polu(qtbot, kreator_dowolny_watek):
    """Pole daty sprzedaży nieruszane, zmieniona tylko data wystawienia: serwer dostaje datę z pola. Pusty napis
    serwer zamienia na datę wystawienia, więc okno pokazywałoby inną datę, niż wyśle."""
    dialog, _watek = kreator_dowolny_watek
    widoczna = dialog._data_sprzedazy.date().toString("yyyy-MM-dd")
    dialog._data_wystawienia.setDate(QDate(2026, 11, 30))

    assert dialog._pola_naglowka()["data_sprzedazy"] == widoczna

def _nierozstrzygniety() -> WynikNierozstrzygniety:
    return WynikNierozstrzygniety("odpowiedź nie dotarła", command_id="test-polecenie", podmiot="test", nazwa="test")

def test_zamkniecie_przy_nieznanym_losie_faktury_pyta_z_domyslnym_nie(qtbot, kreator_dowolny_watek, monkeypatch):
    """Po `WynikNierozstrzygniety` Esc nie zamyka kreatora bez pytania: bez tego kreatora nie ma jak sprawdzić stanu
    polecenia, więc domyślną odpowiedzią jest Nie. Stan ustawiamy wprost, bo zapis zdalny nie jest tu potrzebny."""
    dialog, _watek = kreator_dowolny_watek
    dialog._ustaw_nierozstrzygniete(_nierozstrzygniety())
    pytania: list[dict[str, object]] = []

    def _pytanie(parent, tytul, tekst, **kwargs):
        pytania.append({"tytul": tytul, "tekst": tekst, **kwargs})
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(kreator_modul.QMessageBox, "question", _pytanie)

    with qtbot.assertNotEmitted(dialog.finished):
        dialog.reject()

    (pytanie,) = pytania
    assert pytanie["defaultButton"] == QMessageBox.StandardButton.No
    assert "nie da się sprawdzić stanu tego polecenia" in pytanie["tekst"]
    assert dialog._przycisk_sprawdz_stan.isHidden() is False

def test_potwierdzone_zamkniecie_przy_nieznanym_losie_faktury_zamyka_kreator(
    qtbot, kreator_dowolny_watek, monkeypatch
):
    dialog, _watek = kreator_dowolny_watek
    dialog._ustaw_nierozstrzygniete(_nierozstrzygniety())
    monkeypatch.setattr(
        kreator_modul.QMessageBox,
        "question",
        lambda parent, tytul, tekst, **kwargs: QMessageBox.StandardButton.Yes,
    )

    with qtbot.waitSignal(dialog.finished, timeout=5000):
        dialog.reject()

    assert dialog.result() == QDialog.DialogCode.Rejected

@pytest.mark.parametrize(
    "potwierdz_wystawienie",
    [
        lambda dialog: dialog._pokaz_wystawienie_z_dziennika(SimpleNamespace(dane_po="{}")),
        lambda dialog: dialog._blad_odczytu_wystawienia(kreator_modul._POL_WPIS_WYSTAWIENIA, ValueError("odczyt")),
    ],
    ids=["wpis_bez_numeru", "blad_odczytu_numeru"],
)
def test_faktura_wystawiona_po_nierozstrzygnietym_nie_pyta_przy_zamknieciu(
    qtbot, kreator_dowolny_watek, monkeypatch, potwierdz_wystawienie
):
    """Serwer potwierdził wystawienie, więc los faktury jest znany: stan nierozstrzygnięty znika i zamknięcie
    nie pyta o los faktury, bo pytanie przeczyłoby komunikatowi na formularzu."""
    dialog, _watek = kreator_dowolny_watek
    dialog._ustaw_nierozstrzygniete(_nierozstrzygniety())
    pytania: list[object] = []
    monkeypatch.setattr(
        kreator_modul.QMessageBox,
        "question",
        lambda *a, **k: pytania.append(a) or QMessageBox.StandardButton.No,
    )

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=5000):
        potwierdz_wystawienie(dialog)
    dialog.reject()

    assert pytania == []
    assert dialog.result() == QDialog.DialogCode.Rejected

def test_pozycja_odrzucona_przez_kontrole_okna_nie_wychodzi_do_serwera(
    qtbot, kreator, zapadka_okien_bledu
):
    dialog, watek = kreator
    dialog._tabela_pozycji.item(0, 3).setText("nie-liczba")

    # Kontrola okna przed dialogiem potwierdzenia: zlecenie nie wychodzi.
    dialog._przycisk_wystaw.click()

    # C330#4: odmowę widać w oknie od razu, bo `_wystaw` pokazuje ostrzeżenie w wątku GUI, zanim
    # cokolwiek trafi do kolejki. Lista wywołań serwera uzupełnia się dopiero w wątku roboczym,
    # więc czytamy ją po chwili, a nie zaraz po kliknięciu (wyścig z asercją).
    assert [w.metoda for w in zapadka_okien_bledu.statyczne] == ["warning"]
    assert zapadka_okien_bledu.statyczne[0].tytul in ("Brak pozycji", "Nieprawidłowe dane faktury")
    qtbot.wait(300)
    assert _zapisy_faktury(watek) == []

def test_wynik_nierozstrzygniety_blokuje_wystawienie_i_nie_ponawia_sam(qtbot, kreator, pomost_zadan):
    dialog, watek = kreator
    watek.lacze.nierozstrzygnij = "wykonane"

    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()

    assert "NIE WIADOMO" in dialog._etykieta_siec.text()
    assert "drugi raz" in dialog._etykieta_siec.text()
    assert dialog._przycisk_wystaw.isEnabled() is False
    assert dialog._przycisk_sprawdz_stan.isHidden() is False
    qtbot.wait(300)
    assert len(_zapisy_faktury(watek)) == 1, "bez automatycznego ponowienia"
    assert watek.lacze.zapytania_o_stan == [], "o stan pyta dopiero kliknięcie"

def _numer_faktury_na_serwerze(watek) -> str:
    conn = sqlite3.connect(watek.lacze.sciezka_bazy)
    try:
        return conn.execute("SELECT numer FROM faktura_sprzedazy").fetchone()[0]
    finally:
        conn.close()

def _nr_ksef_z_dziennika_serwera(watek) -> str:
    conn = sqlite3.connect(watek.lacze.sciezka_bazy)
    try:
        dane = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'faktura_wyslana_ksef'"
        ).fetchone()[0]
    finally:
        conn.close()
    return json.loads(dane)["nr_ksef"]

def _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan) -> str:
    watek.lacze.nierozstrzygnij = "wykonane"
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    return dialog._nierozstrzygniete.command_id

def test_sprawdzenie_stanu_gdy_serwer_wykonal_polecenie_pokazuje_numer_i_zamyka_kreator(
    qtbot, kreator, pomost_zadan
):
    dialog, watek = kreator
    command_id = _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan)

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()
    qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Accepted, timeout=5000)

    assert watek.lacze.zapytania_o_stan == [command_id]
    numer = _numer_faktury_na_serwerze(watek)
    assert len(dialog.komunikaty_testu) == 1
    assert f"Wystawiono fakturę {numer}" in dialog.komunikaty_testu[0]
    nr_ksef = _nr_ksef_z_dziennika_serwera(watek)
    assert nr_ksef and f"Numer KSeF: {nr_ksef}" in dialog.komunikaty_testu[0]
    assert len(_zapisy_faktury(watek)) == 1, "numer z dziennika, bez ponowienia zapisu"

@pytest.mark.parametrize("watek_gotowy", [[_NABYWCA_NIP]], indirect=True)
def test_zakonczone_bez_wpisu_o_wystawieniu_mowi_ze_faktury_nie_potwierdzono(qtbot, kreator, pomost_zadan):
    """R183#1: prawdziwa odmowa art. 9a (`sprawdz_przed_numerem` w faktury/wystaw.py, przed numerem)
    przy zerwanym łączu. Serwer zapisuje rezerwację i zakończenie z wynikiem „blad”, bez wpisu o
    wystawieniu, a `stan` podaje to jako „zakonczone”. Kreator nie może z tego wnioskować, że faktura
    powstała. NIP nabywcy jest na liście `nip_pracodawcow` configu testu, więc stop 9a odmawia."""
    dialog, watek = kreator
    command_id = _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan)
    conn = sqlite3.connect(watek.lacze.sciezka_bazy)
    try:
        dziennik = conn.execute(
            "SELECT operacja, dane_po FROM dziennik_zdarzen WHERE command_id = ? ORDER BY id", (command_id,)
        ).fetchall()
    finally:
        conn.close()
    assert dziennik[-1][0] == OPERACJA_ZAKONCZENIA
    assert json.loads(dziennik[-1][1])["wynik"] == "blad"
    assert not {operacja for operacja, _dane in dziennik} & set(kreator_modul._OPERACJE_WYSTAWIENIA)

    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()
    qtbot.waitUntil(lambda: "NIE potwierdzono" in dialog._etykieta_siec.text(), timeout=5000)

    assert "ZOSTAŁA wystawiona" not in dialog._etykieta_siec.text()
    assert "Przerwane wysyłki" in dialog._etykieta_siec.text()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog._przycisk_wystaw.isEnabled() is False
    assert dialog.komunikaty_testu == []
    assert dialog.wystawione_testu == []

def test_wpis_o_wystawieniu_bez_odczytu_numeru_zostawia_zdanie_bez_numeru(qtbot, kreator, pomost_zadan):
    dialog, watek = kreator
    _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan)
    wpis = {"id": 999999, "ts": "2026-03-01T10:00:00.000Z", "operacja": "faktura_wyslana_ksef",
            "encja": "faktura_sprzedazy", "encja_id": None, "source": "gui", "reason": "test"}
    watek.lacze.stan = lambda podmiot, command_id: {"stan": "zakonczone", "wpisy": [wpis]}

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()

    assert "ZOSTAŁA wystawiona" in dialog._etykieta_siec.text()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.komunikaty_testu == []

def _odmowa_z_bazy(sciezka_bazy) -> str:
    """Tekst odmowy dla faktury odrzuconej w bazie (serwera albo lokalnej)."""
    conn = sqlite3.connect(sciezka_bazy)
    try:
        faktura_id, numer, powod = conn.execute(
            "SELECT id, numer, powod_odrzucenia FROM faktura_sprzedazy WHERE status = 'odrzucona'"
        ).fetchone()
    finally:
        conn.close()
    return str(FakturaOdrzuconaError.z_odmowy(faktura_id=faktura_id, numer=numer, powod=powod))

def _stan_kreatora(dialog, okna_bledu) -> dict[str, object]:
    return {
        "okna_bledu": [tuple(okno) for okno in okna_bledu],
        "wystaw_aktywne": dialog._przycisk_wystaw.isEnabled(),
        "podpowiedz_wystaw": dialog._przycisk_wystaw.toolTip(),
        "sprawdz_stan_widoczne": not dialog._przycisk_sprawdz_stan.isHidden(),
        "zdanie_sieci": dialog._etykieta_siec.text(),
        "zdanie_statusu": dialog._etykieta_status.text(),
        "zamkniety": dialog.result() == QDialog.DialogCode.Accepted,
        "wystawione": list(dialog.wystawione_testu),
        "komunikaty": list(dialog.komunikaty_testu),
        "pozycja": dialog._tabela_pozycji.item(0, kreator_modul._INDEKS_NAZWA).text(),
    }

def _oczekiwany_stan_po_odmowie(odmowa: str) -> dict[str, object]:
    """Stan kreatora po `FakturaOdrzuconaError` z wystawienia (gałąź ogólna `_blad`):
    jedno okno odmowy, formularz zostaje, „Wystaw fakturę” aktywne, kreator otwarty."""
    return {
        "okna_bledu": [("faktury.odrzucona_przez_ksef", odmowa)],
        "wystaw_aktywne": True,
        "podpowiedz_wystaw": "",
        "sprawdz_stan_widoczne": False,
        "zdanie_sieci": "",
        "zdanie_statusu": "",
        "zamkniety": False,
        "wystawione": [],
        "komunikaty": [],
        "pozycja": "Usługa programistyczna",
    }

def test_odrzucenie_przez_ksef_przy_wystawieniu(qtbot, kreator_z_odmowa_ksef, pomost_zadan, tmp_path, zapadka_okien_bledu):
    """Wzorzec dla odmowy ustalonej sprawdzeniem stanu: zachowanie po
    `FakturaOdrzuconaError` z wystawienia, na lokalnej bazie i w oknie zdalnym."""
    dialog, _watek = kreator_z_odmowa_ksef

    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()

    assert _stan_kreatora(dialog, zapadka_okien_bledu) == _oczekiwany_stan_po_odmowie(
        _odmowa_z_bazy(tmp_path / "test.db")
    )

def test_odrzucenie_ustalone_sprawdzeniem_stanu_jak_przy_wystawieniu(
    qtbot, kreator_z_odmowa_ksef, pomost_zadan, zapadka_okien_bledu
):
    dialog, watek = kreator_z_odmowa_ksef
    if not watek.tryb_zdalny:
        pytest.skip("test dotyczy okna zdalnego (ELICZYDLO_TEST_WATEK=zdalny)")
    command_id = _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan)
    assert zapadka_okien_bledu == [] and dialog._przycisk_wystaw.isEnabled() is False

    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=15000)

    assert watek.lacze.zapytania_o_stan == [command_id]
    assert _stan_kreatora(dialog, zapadka_okien_bledu) == _oczekiwany_stan_po_odmowie(
        _odmowa_z_bazy(watek.lacze.sciezka_bazy)
    )
    assert len(_zapisy_faktury(watek)) == 1, "bez automatycznego ponowienia"

def test_odrzucenie_bez_odczytu_wpisu_odblokowuje_wystawienie(qtbot, kreator, pomost_zadan, zapadka_okien_bledu):
    dialog, watek = kreator
    _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan)
    wpis = {"id": 999999, "ts": "2026-03-01T10:00:00.000Z", "operacja": "faktura_odrzucona_ksef",
            "encja": "faktura_sprzedazy", "encja_id": None, "source": "gui", "reason": "test"}
    watek.lacze.stan = lambda podmiot, command_id: {"stan": "zakonczone", "wpisy": [wpis]}

    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()
    qtbot.waitUntil(lambda: dialog._przycisk_wystaw.isEnabled(), timeout=15000)

    assert "ODRZUCIŁ" in dialog._etykieta_siec.text()
    assert "ZOSTAŁA wystawiona" not in dialog._etykieta_siec.text()
    assert dialog._przycisk_sprawdz_stan.isHidden() is True
    assert dialog._przycisk_wystaw.toolTip() == ""
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.komunikaty_testu == [] and dialog.wystawione_testu == []
    assert zapadka_okien_bledu == []

def test_sprawdzenie_stanu_gdy_serwer_nie_ma_sladu_polecenia_odblokowuje_wystawienie(qtbot, kreator, pomost_zadan):
    dialog, watek = kreator
    watek.lacze.nierozstrzygnij = "niewykonane"
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    assert dialog._przycisk_wystaw.isEnabled() is False

    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()
    qtbot.waitUntil(lambda: dialog._przycisk_wystaw.isEnabled(), timeout=5000)

    assert "NIE została wystawiona" in dialog._etykieta_siec.text()
    assert dialog._przycisk_sprawdz_stan.isHidden() is True
    assert len(_zapisy_faktury(watek)) == 1, "ponowienie dopiero z decyzji użytkownika"

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_wystaw.click()
    assert len(_zapisy_faktury(watek)) == 2

def test_serwer_w_trakcie_wykonywania_zostawia_blokade(qtbot, kreator, pomost_zadan):
    dialog, watek = kreator
    watek.lacze.nierozstrzygnij = "niewykonane"
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    watek.lacze.stan_wymuszony = "w_toku"

    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()

    assert "nadal wykonuje" in dialog._etykieta_siec.text()
    assert dialog._przycisk_wystaw.isEnabled() is False
    assert dialog._przycisk_sprawdz_stan.isHidden() is False

@pytest.fixture
def kreator_dowolny_watek(qtbot, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client):
    return _zbuduj_kreator(qtbot, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client)

def test_w_trakcie_wysylki_anuluj_i_zamkniecie_nie_przerywaja_wysylki(qtbot, kreator_dowolny_watek, monkeypatch):
    """C097#6 i C096#6: od zlecenia wysyłki do odpowiedzi „Anuluj” jest wyłączone, a `reject`
    (Esc, przycisk, zamknięcie okna) nic nie zamyka i mówi, że wysyłki nie da się przerwać.
    Zlecenie zatrzymane atrapą, więc wysyłka trwa przez cały test."""
    dialog, _watek = kreator_dowolny_watek
    wyslane: list[object] = []
    monkeypatch.setattr(dialog._kontekst, "wyslij", lambda *a, **k: wyslane.append(a[1]))
    ostrzezenia: list[str] = []
    monkeypatch.setattr(kreator_modul.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[2]))

    dialog._przycisk_wystaw.click()

    # Przed zapisem okno czyta ostrzeżenie o rachunku przez wątek; wysyłka rusza dopiero po odpowiedzi.
    assert wyslane == [kreator_modul._POL_OSTRZEZENIE_RACHUNKU]
    dialog._wynik_gotowy(kreator_modul._POL_OSTRZEZENIE_RACHUNKU, SimpleNamespace(ostrzezenie_rachunku=None))
    assert wyslane == [kreator_modul._POL_OSTRZEZENIE_RACHUNKU, kreator_modul._POL_WYSTAW]
    assert dialog._przycisk_anuluj.isEnabled() is False
    dialog.reject()
    assert len(ostrzezenia) == 1 and "nie da się przerwać" in ostrzezenia[0]

def test_ponowienie_po_modalu_9a_wysyla_to_co_wlasciciel_potwierdzil(qtbot, kreator_dowolny_watek, monkeypatch):
    """C097#5: ponowienie po art. 9a idzie tymi samymi danymi co potwierdzenie. Pola są
    edytowalne w trakcie wysyłki, więc zmiana nazwy nabywcy nie może trafić do drugiego zlecenia."""
    dialog, _watek = kreator_dowolny_watek
    wyslane: list[tuple[tuple[object, ...], dict[str, object]]] = []
    monkeypatch.setattr(
        dialog._kontekst,
        "wyslij",
        lambda *a, **k: wyslane.append((a[3:], k)) if a[1] == kreator_modul._POL_WYSTAW else None,
    )
    monkeypatch.setattr(kreator_modul.Modal9aDialog, "exec", lambda self: QDialog.DialogCode.Accepted)

    dialog._przycisk_wystaw.click()
    dialog._wynik_gotowy(kreator_modul._POL_OSTRZEZENIE_RACHUNKU, SimpleNamespace(ostrzezenie_rachunku=None))
    assert len(wyslane) == 1
    dialog._pole_nazwa.setText("Inna Firma")

    dialog._blad(kreator_modul._POL_WYSTAW, PodatkiError("art. 9a", kod="podatki.ryzyko_utraty_liniowego"))

    assert len(wyslane) == 2
    (args_1, kw_1), (args_2, kw_2) = wyslane
    assert kw_1["potwierdzono_9a"] is False and kw_2["potwierdzono_9a"] is True
    bez_flagi_1 = {k: v for k, v in kw_1.items() if k != "potwierdzono_9a"}
    bez_flagi_2 = {k: v for k, v in kw_2.items() if k != "potwierdzono_9a"}
    assert bez_flagi_1 == bez_flagi_2
    assert args_1 == args_2

def test_faktura_w_ksef_z_niedokonczonym_ksiegowaniem_nie_pokazuje_sukcesu(qtbot, kreator, pomost_zadan, monkeypatch):
    """C097#4: serwer wysłał fakturę, a księgowanie padło (wpis `faktura_zaksiegowanie.nieudana`).
    Okno nie może powiedzieć „Wystawiono fakturę” bez ostrzeżenia: ma napisać, że faktura jest
    w KSeF, nie wysyłać jej drugi raz i wskazać „Dokończ księgowanie”."""
    dialog, watek = kreator
    ostrzezenia: list[str] = []
    monkeypatch.setattr(kreator_modul.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[2]))
    _po_nierozstrzygnietym_wystawieniu(qtbot, dialog, watek, pomost_zadan)
    wpisy = [
        {"id": 999998, "ts": "2026-03-01T10:00:00.000Z", "operacja": "faktura_wyslana_ksef",
         "encja": "faktura_sprzedazy", "encja_id": None, "source": "gui", "reason": "test"},
        {"id": 999999, "ts": "2026-03-01T10:00:01.000Z", "operacja": "faktura_zaksiegowanie.nieudana",
         "encja": "faktura_sprzedazy", "encja_id": None, "source": "gui", "reason": "test"},
    ]
    watek.lacze.stan = lambda podmiot, command_id: {"stan": "zakonczone", "wpisy": wpisy}

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()

    assert dialog.komunikaty_testu == [], "bez ostrzeżenia o zapisie nie ma sukcesu"
    assert len(ostrzezenia) == 1
    assert "NIE WYSTAWIAJ" in ostrzezenia[0] and "Dokończ księgowanie" in ostrzezenia[0]


def _szpieg_command_id(watek, monkeypatch) -> list:
    """Zapisuje `command_id` każdego zapisu faktury, jaki kreator przekazuje do łącza."""
    widziane: list = []
    oryginal = watek.lacze.wykonaj

    def szpieg(*args, **kwargs):
        if args[1] == "wystaw_fakture_z_formularza":
            widziane.append(kwargs.get("command_id"))
        return oryginal(*args, **kwargs)

    monkeypatch.setattr(watek.lacze, "wykonaj", szpieg)
    return widziane


def test_ponowienie_po_brak_idzie_z_tym_samym_command_id(qtbot, kreator, pomost_zadan, monkeypatch):
    """Serwer odpowiedział `brak` (faktury nie ma w dzienniku), więc ponowienie idzie z tym samym
    `command_id`: gdyby pierwsza próba jednak dotarła, serwer odmówi drugiego wykonania zamiast zdublować fakturę."""
    dialog, watek = kreator
    watek.lacze.nierozstrzygnij = "niewykonane"
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    command_id = dialog._nierozstrzygniete.command_id

    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()
    assert dialog._ponow_command_id == command_id

    widziane = _szpieg_command_id(watek, monkeypatch)
    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_wystaw.click()
    # Ręcznie: jeden zapis po odpowiedzi `brak`, z id tej samej próby.
    assert widziane == [command_id]


def test_nieudane_ponowienie_po_brak_zachowuje_command_id(qtbot, kreator, pomost_zadan, zapadka_okien_bledu, monkeypatch):
    """Odmowa przed rezerwacją id (kopia nieaktualna, sprawdzana przed wpisem w dzienniku) nic nie zapisuje,
    więc ponowienie nadal idzie z tym samym `command_id`, a nie z nowym UUID. Odmowa po rezerwacji zeruje id;
    pilnuje tego testu z odmową adaptera niżej."""
    dialog, watek = kreator
    watek.lacze.nierozstrzygnij = "niewykonane"
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    command_id = dialog._nierozstrzygniete.command_id
    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()

    def odrzuc_raz_przed_zapisem():
        watek.lacze.przed_zapisem = None
        raise OdmowaSerweraError(KOD_KOPIA_NIEAKTUALNA, "Test: kopia nieaktualna przed rezerwacją id.")

    watek.lacze.przed_zapisem = odrzuc_raz_przed_zapisem
    widziane = _szpieg_command_id(watek, monkeypatch)
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    qtbot.waitUntil(lambda: dialog._przycisk_wystaw.isEnabled(), timeout=5000)
    assert dialog._ponow_command_id == command_id

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_wystaw.click()
    # Ręcznie: pierwsza próba po `brak` odpadła przed zapisem, druga dostaje to samo id.
    assert widziane == [command_id, command_id]


def test_prawdziwa_odmowa_adaptera_po_brak_zeruje_id_i_poprawiona_proba_wystawia_fakture(
    qtbot, kreator, pomost_zadan, zapadka_okien_bledu, monkeypatch
):
    """Po `brak` pierwsze ponowienie dociera do adaptera, który odmawia już po rezerwacji `command_id` w dzienniku
    (nie przez `przed_zapisem`). Ten wpis blokowałby każde następne wysłanie odmową „już wykonane”, więc id się
    zeruje i poprawiona próba idzie jako nowe zlecenie: faktura powstaje raz."""
    dialog, watek = kreator
    watek.lacze.nierozstrzygnij = "niewykonane"
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    command_id = dialog._nierozstrzygniete.command_id
    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()

    prawdziwy = klienci_polecenia.wystaw_fakture_z_formularza

    @functools.wraps(prawdziwy)
    def odrzuc_po_rezerwacji(*args, **kwargs):
        raise NieprawidloweDaneError("Test: adapter odrzuca po rezerwacji polecenia.")

    monkeypatch.setattr(klienci_polecenia, "wystaw_fakture_z_formularza", odrzuc_po_rezerwacji)
    widziane = _szpieg_command_id(watek, monkeypatch)
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    qtbot.waitUntil(lambda: dialog._przycisk_wystaw.isEnabled(), timeout=5000)
    assert dialog._ponow_command_id is None

    monkeypatch.setattr(klienci_polecenia, "wystaw_fakture_z_formularza", prawdziwy)
    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=15000):
        dialog._przycisk_wystaw.click()
    # Ręcznie: pierwsze ponowienie (z id tej próby) odrzucone po rezerwacji, drugie to nowe zlecenie bez id.
    assert widziane == [command_id, None]


def test_command_id_zrealizowany_po_ponowieniu_idzie_do_stanu_nierozstrzygnietego(
    qtbot, kreator, pomost_zadan, zapadka_okien_bledu
):
    """Po `brak` pierwsza próba jednak dotarła późno i ma wpis w dzienniku. Ponowienie z tym id dostaje odmowę
    „już wykonane”. Okno nie wysyła drugi raz: przechodzi do stanu nierozstrzygniętego z tym id i pytania o stan."""
    dialog, watek = kreator
    watek.lacze.nierozstrzygnij = "niewykonane"
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    command_id = dialog._nierozstrzygniete.command_id
    with qtbot.waitSignal(watek.stan_polecenia, timeout=15000):
        dialog._przycisk_sprawdz_stan.click()

    def pozny_wpis_pierwszej_proby():
        watek.lacze.przed_zapisem = None
        raise OdmowaSerweraError(
            KOD_COMMAND_ID_ZREALIZOWANY,
            "Operacja już wykonana, w toku albo częściowo wykonana, odśwież kopię.",
        )

    watek.lacze.przed_zapisem = pozny_wpis_pierwszej_proby
    with qtbot.waitSignal(
        pomost_zadan.blad, timeout=15000, check_params_cb=lambda i, _w: i == kreator_modul._POL_WYSTAW
    ):
        dialog._przycisk_wystaw.click()
    assert dialog._nierozstrzygniete is not None
    assert dialog._nierozstrzygniete.command_id == command_id
    assert dialog._ponow_command_id == command_id
    assert dialog.wystawione_testu == []


def test_odmowa_9a_zeruje_command_id_takze_gdy_wlasciciel_nie_potwierdzi(qtbot, kreator_dowolny_watek, monkeypatch):
    """Odmowa 9a przychodzi po rezerwacji id, więc zostawienie go zablokowałoby następną próbę odmową „już wykonane”.
    Id zeruje się niezależnie od decyzji właściciela w modalu: gdy nie potwierdzi, nic nie idzie do serwera."""
    dialog, _watek = kreator_dowolny_watek
    dialog._ponow_command_id = "3c9b1a52-7f4e-4d8e-9a1b-2f6e5d4c3b2a"
    monkeypatch.setattr(kreator_modul.Modal9aDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    wyslane: list[dict[str, object]] = []
    monkeypatch.setattr(dialog._kontekst, "wyslij", lambda *a, **k: wyslane.append(k))

    dialog._blad(kreator_modul._POL_WYSTAW, PodatkiError("art. 9a", kod="podatki.ryzyko_utraty_liniowego"))

    assert dialog._ponow_command_id is None
    assert wyslane == []


def test_odrzucenie_ksef_po_sprawdzeniu_stanu_zeruje_command_id(qtbot, kreator, monkeypatch):
    """Stan wykonanego polecenia z wpisem odrzucenia przez KSeF: poprawiona faktura to nowe zlecenie, więc id z tej
    próby nie może zostać, bo każde kolejne wysłanie dostałoby „już wykonane”."""
    dialog, watek = kreator
    command_id = "3c9b1a52-7f4e-4d8e-9a1b-2f6e5d4c3b2a"
    dialog._ponow_command_id = command_id
    dialog._nierozstrzygniete = WynikNierozstrzygniety(
        "test", command_id=command_id, podmiot="test", nazwa="wystaw_fakture_z_formularza"
    )
    monkeypatch.setattr(watek, "odswiez_kopie", lambda: None)
    monkeypatch.setattr(dialog._kontekst, "wyslij", lambda *a, **k: None)

    dialog._stan_polecenia_gotowy(
        kreator_modul._POL_STAN_POLECENIA,
        {"stan": "zakonczone", "wpisy": [{"id": 999997, "operacja": kreator_modul._OPERACJA_ODRZUCENIA}]},
    )

    assert dialog._ponow_command_id is None


def test_lista_zastepowanych_fv_czyta_odrzucona_przez_prawdziwy_watek(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client, zapadka_okien_bledu
):
    """Kreator FV pokazuje odrzuconą FV w liście „zastępuje”. Wątek lokalny czyta bazę, którą dostał, więc wiersz
    dopisany przed otwarciem kreatora jest widoczny. Ręcznie: jedna odrzucona FV, lista ma dwie pozycje."""
    cfg, watek = watek_gotowy
    if watek.tryb_zdalny:
        pytest.skip("okno zdalne czyta kopię zrobioną przy starcie wątku, a nie bazę po zapisie testu")
    polaczenie = sqlite3.connect(tmp_path / "test.db")
    try:
        polaczenie.execute(
            """
            INSERT INTO faktura_sprzedazy (
                numer, rok, nr_w_roku, status, data_wystawienia, data_sprzedazy,
                sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
                tryb_vat, netto, vat, brutto, nr_ksef, seria, tryb_wystawienia
            ) VALUES (
                'FV/2026/5', 2026, 5, 'odrzucona', '2026-05-20', '2026-05-20',
                '1122003017', '1111111111', 'Nabywca Testowy', 'ul. Testowa 2, Kraków',
                'vat', '1000.00', '230.00', '1230.00', NULL, 'FV', 'online'
            )
            """
        )
        polaczenie.commit()
    finally:
        polaczenie.close()
    dialog, _ = _zbuduj_kreator(qtbot, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client)
    qtbot.waitUntil(lambda: dialog._combo_zastepuje.count() == 2, timeout=5000)
    assert not zapadka_okien_bledu and not zapadka_okien_bledu.statyczne


def test_odczyt_listy_zastepowanych_idzie_dopiero_po_podlaczeniu_wyniku_i_routera(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client
):
    """Odczyt listy odrzuconych jest zlecany po podłączeniu sygnału wyniku i rejestracji routera błędów. Gdyby
    wątek odpowiedział wcześniej, wynik trafiłby w pustkę, a lista zostałaby pusta bez komunikatu. Ręcznie: kolejność
    zapisana przez atrapę `wyslij` musi być: podłączenie wyniku, rejestracja `_POL_ODRZUCONE`, potem odczyt.
    Przed poprawką odczyt szedł w `__init__` przed podłączeniem, więc pierwszy wpis to odczyt."""
    cfg, watek = watek_gotowy
    kolejnosc: list[str] = []
    oryginalny_wyslij = kreator_modul.PowlokaEkranu.wyslij

    def zapisz_wyslij(self, watek_arg, id_polecenia, polecenie, *args, **kwargs):
        if id_polecenia == kreator_modul._POL_ODRZUCONE:
            kolejnosc.append("odczyt_odrzuconych")
        return oryginalny_wyslij(self, watek_arg, id_polecenia, polecenie, *args, **kwargs)

    monkeypatch.setattr(kreator_modul.PowlokaEkranu, "wyslij", zapisz_wyslij)
    oryginalny_zarejestruj = type(watek.router_bledow).zarejestruj

    def zapisz_zarejestruj(self, id_polecenia, obsluga):
        if id_polecenia == kreator_modul._POL_ODRZUCONE:
            kolejnosc.append("rejestracja_routera")
        return oryginalny_zarejestruj(self, id_polecenia, obsluga)

    monkeypatch.setattr(type(watek.router_bledow), "zarejestruj", zapisz_zarejestruj)

    _zbuduj_kreator(qtbot, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client)

    assert kolejnosc == ["rejestracja_routera", "odczyt_odrzuconych"], kolejnosc
# --- ostrzeżenie o walucie rachunku przed pytaniem o wysyłkę ---------------------------------

_OSTRZEZENIE_RACHUNKU = "Domyślny rachunek firmy jest w walucie EUR, a faktura w walucie PLN."


def _podstaw_odczyt_rachunku(monkeypatch, wynik_albo_blad) -> list[dict]:
    """Odczyt `podsumuj_fakture_z_formularza` na wątku: zwraca zadany wynik albo rzuca zadany błąd."""
    odczyty: list[dict] = []

    def podsumuj_fakture_z_formularza(cfg, conn, *, kontekst, nabywca_nip, pola, pozycje, termin=None):
        odczyty.append({"nabywca_nip": nabywca_nip, "pozycje": len(pozycje)})
        if isinstance(wynik_albo_blad, BaseException):
            raise wynik_albo_blad
        return wynik_albo_blad

    monkeypatch.setattr(klienci_polecenia, "podsumuj_fakture_z_formularza", podsumuj_fakture_z_formularza)
    return odczyty


def _przechwyc_potwierdzenie(monkeypatch) -> list[dict]:
    """Zamiast okna potwierdzenia zapisuje jego argumenty i odmawia, więc wysyłka nie rusza."""
    pokazano: list[dict] = []

    class _Potwierdzenie:
        def __init__(self, *args, **kwargs):
            pokazano.append(kwargs)

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(kreator_modul, "PotwierdzenieWysylkiDialog", _Potwierdzenie)
    return pokazano


def _kliknij_wystaw_i_czekaj_na_pytanie(qtbot, dialog, monkeypatch, pokazano: list[dict]) -> list[tuple]:
    wyslano: list[tuple] = []
    monkeypatch.setattr(dialog, "_wyslij", lambda *a, **k: wyslano.append(a))
    dialog._przycisk_wystaw.click()
    qtbot.waitUntil(lambda: len(pokazano) == 1, timeout=15000)
    return wyslano


def test_pytanie_o_wysylke_pokazuje_ostrzezenie_o_walucie_rachunku(qtbot, kreator_dowolny_watek, monkeypatch):
    """Domyślny rachunek w EUR przy fakturze w PLN: odczyt idzie przez wątek przed pytaniem, a ostrzeżenie trafia do
    pytania. Bez zgody właściciela wysyłka nie rusza."""
    dialog, _watek = kreator_dowolny_watek
    pokazano = _przechwyc_potwierdzenie(monkeypatch)
    odczyty = _podstaw_odczyt_rachunku(monkeypatch, SimpleNamespace(ostrzezenie_rachunku=_OSTRZEZENIE_RACHUNKU))

    wyslano = _kliknij_wystaw_i_czekaj_na_pytanie(qtbot, dialog, monkeypatch, pokazano)

    assert len(odczyty) == 1
    assert pokazano[0]["ostrzezenie_rachunku"] == _OSTRZEZENIE_RACHUNKU
    assert pokazano[0]["brak_odczytu_rachunku"] is None
    assert wyslano == []


def test_pytanie_o_wysylke_bez_ostrzezenia_nie_pokazuje_zadnego_zdania_o_rachunku(qtbot, kreator_dowolny_watek, monkeypatch):
    """Rachunek w walucie faktury: odczyt zwraca brak ostrzeżenia, pytanie nie dostaje ani ostrzeżenia, ani komunikatu
    o nieudanym odczycie."""
    dialog, _watek = kreator_dowolny_watek
    pokazano = _przechwyc_potwierdzenie(monkeypatch)
    _podstaw_odczyt_rachunku(monkeypatch, SimpleNamespace(ostrzezenie_rachunku=None))

    wyslano = _kliknij_wystaw_i_czekaj_na_pytanie(qtbot, dialog, monkeypatch, pokazano)

    assert pokazano[0]["ostrzezenie_rachunku"] is None
    assert pokazano[0]["brak_odczytu_rachunku"] is None
    assert wyslano == []


def test_nieudany_odczyt_rachunku_mowi_w_pytaniu_wprost(qtbot, kreator_dowolny_watek, monkeypatch):
    """Odczyt rachunku pada na błędzie technicznym (tu: baza zajęta, czyli wyjątek spoza domeny): pytanie o wysyłkę
    nadal się pokazuje, ale mówi, że waluty rachunku nie sprawdzono, i nie udaje braku ostrzeżenia. Błąd domenowy idzie
    inną drogą i ma osobny test bez pytania."""
    import sqlite3

    dialog, _watek = kreator_dowolny_watek
    pokazano = _przechwyc_potwierdzenie(monkeypatch)
    _podstaw_odczyt_rachunku(monkeypatch, sqlite3.OperationalError("baza jest zajęta"))

    wyslano = _kliknij_wystaw_i_czekaj_na_pytanie(qtbot, dialog, monkeypatch, pokazano)

    assert pokazano[0]["ostrzezenie_rachunku"] is None
    assert "baza jest zajęta" in pokazano[0]["brak_odczytu_rachunku"]
    assert wyslano == []


def test_zamkniecie_w_trakcie_odczytu_rachunku_nie_otwiera_pytania_po_fakcie(qtbot, kreator_dowolny_watek, monkeypatch):
    """Esc w trakcie odczytu nie zamyka okna: okno mówi, żeby poczekać, a pytanie o wysyłkę pokazuje się po odczycie
    w tym samym oknie, bo wynik nie ma dokąd wrócić po zamknięciu."""
    dialog, _watek = kreator_dowolny_watek
    pokazano = _przechwyc_potwierdzenie(monkeypatch)
    monkeypatch.setattr(dialog._kontekst, "wyslij", lambda *a, **k: None)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(kreator_modul.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a[2]))

    dialog._przycisk_wystaw.click()
    dialog.reject()
    dialog._wynik_gotowy(kreator_modul._POL_OSTRZEZENIE_RACHUNKU, SimpleNamespace(ostrzezenie_rachunku=None))

    assert len(ostrzezenia) == 1 and "Trwa sprawdzenie rachunku" in ostrzezenia[0]
    assert len(pokazano) == 1, "pytanie o wysyłkę pokazuje się po odczycie, bo okno nie zostało zamknięte"


def test_stan_przerwany_wylacza_wystawienie_i_chowa_pytanie_o_stan(qtbot, kreator_dowolny_watek, monkeypatch):
    """Serwer przerwał polecenie (padł po rezerwacji): nie ma czego sprawdzać, więc przycisk pytania znika, wystawienie
    zostaje zablokowane, a okno mówi, żeby sprawdzić listę faktur i próby KSeF w odświeżonej kopii."""
    dialog, _watek = kreator_dowolny_watek
    dialog._ustaw_nierozstrzygniete(_nierozstrzygniety())

    dialog._stan_polecenia_gotowy(kreator_modul._POL_STAN_POLECENIA, {"stan": "przerwane", "wpisy": []})

    assert dialog._przycisk_sprawdz_stan.isHidden()
    assert dialog._przycisk_wystaw.isEnabled() is False
    assert "Serwer przerwał polecenie" in dialog._etykieta_siec.text()
    assert "Sprawdź listę faktur" in dialog._etykieta_siec.text()


def test_kreator_otwiera_sie_drugi_raz_na_tym_samym_watku(qtbot, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client):
    """Zamknięcie kreatora wyrejestrowuje jego identyfikatory błędów. Router żyje razem z wątkiem, więc bez tego drugie
    otwarcie na tym samym wątku wywala się w `RouterBledow.zarejestruj` (`ValueError`) już przy rejestracji
    `_POL_OSTRZEZENIE_RACHUNKU`. Na starym kodzie ten test pada właśnie na drugim `KreatorFakturyDialog`."""
    pierwszy, _watek = _zbuduj_kreator(qtbot, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client)
    pierwszy.reject()

    drugi, _watek = _zbuduj_kreator(qtbot, watek_gotowy, pomost_zadan, monkeypatch, mock_ksef_client)
    drugi.reject()


def test_kreator_wyrejestrowuje_wszystkie_identyfikatory_ktore_rejestruje():
    """Każdy identyfikator, który kreator rejestruje w `RouterBledow`, ma być wyrejestrowany przy zamknięciu, i odwrotnie.
    Porównanie idzie po drzewie źródła, więc nowy identyfikator bez wyrejestrowania wykrywa test, a nie kolejne otwarcie."""
    import ast
    from pathlib import Path

    drzewo = ast.parse(Path(kreator_modul.__file__).read_text(encoding="utf-8"))
    zarejestrowane: set[str] = set()
    wyrejestrowane: set[str] = set()
    for wezel in ast.walk(drzewo):
        if (
            isinstance(wezel, ast.Call)
            and isinstance(wezel.func, ast.Attribute)
            and isinstance(wezel.func.value, ast.Name)
            and wezel.func.value.id == "router"
            and wezel.args
        ):
            if wezel.func.attr == "zarejestruj":
                zarejestrowane.add(ast.unparse(wezel.args[0]))
            elif wezel.func.attr == "wyrejestruj":
                wyrejestrowane.add(ast.unparse(wezel.args[0]))

    assert zarejestrowane, "kreator musi rejestrować swoje błędy w routerze"
    assert zarejestrowane - wyrejestrowane == set(), "zarejestrowane bez wyrejestrowania przy zamknięciu"
    assert wyrejestrowane - zarejestrowane == set(), "wyrejestrowane, a nigdy nie zarejestrowane"


def test_formularz_jest_nieaktywny_w_czasie_odczytu_rachunku(qtbot, kreator_dowolny_watek, monkeypatch):
    """Od kliknięcia „Wystaw fakturę” do odpowiedzi odczytu pola formularza są nieaktywne: pytanie o wysyłkę pokazuje
    sumy z chwili kliknięcia, a zapis czyta formularz na nowo. Zmiana pola w tym oknie dałaby fakturę inną niż
    potwierdzona. Na starym kodzie pola zostają edytowalne, więc asercja `isEnabled() is False` pada."""
    dialog, _watek = kreator_dowolny_watek
    monkeypatch.setattr(dialog._kontekst, "wyslij", lambda *a, **k: None)

    dialog._przycisk_wystaw.click()

    assert dialog._wnetrze.isEnabled() is False
    assert dialog._przycisk_kurs_vat.isEnabled() is False
    assert dialog._przycisk_kurs_pit.isEnabled() is False
    assert dialog._przycisk_odepnij.isEnabled() is False


def test_formularz_wraca_do_aktywnosci_po_odczycie_rachunku(qtbot, kreator_dowolny_watek, monkeypatch):
    """Po odpowiedzi odczytu formularz wraca do aktywności, bo pytanie może zostać odrzucone i kreator dalej służy."""
    dialog, _watek = kreator_dowolny_watek
    pokazano = _przechwyc_potwierdzenie(monkeypatch)
    monkeypatch.setattr(dialog._kontekst, "wyslij", lambda *a, **k: None)
    dialog._przycisk_wystaw.click()

    dialog._wynik_gotowy(kreator_modul._POL_OSTRZEZENIE_RACHUNKU, SimpleNamespace(ostrzezenie_rachunku=None))

    assert len(pokazano) == 1
    assert dialog._wnetrze.isEnabled() is True
    assert dialog._przycisk_kurs_vat.isEnabled() is True


def test_odmowa_domenowa_w_podsumowaniu_nie_pyta_o_wysylke_z_niesprawdzona_waluta(qtbot, kreator_dowolny_watek, monkeypatch):
    """Odmowa domenowa (tu: limit SME) przy podsumowaniu to nie awaria odczytu rachunku. Okno pokazuje ją jak każdą
    odmowę domeny i nie otwiera pytania o wysyłkę, bo zapis i tak by odmówił. Komunikat o „niesprawdzonej walucie”
    zostaje tylko dla błędów odczytu. Na starym kodzie odmowa wpada do pytania i pada asercja o pokazaniu."""
    from eliczydlo.bledy import FakturyError

    dialog, _watek = kreator_dowolny_watek
    pokazano = _przechwyc_potwierdzenie(monkeypatch)
    domenowe: list[str] = []
    monkeypatch.setattr(kreator_modul, "pokaz_blad_domenowy", lambda rodzic, wyjatek: domenowe.append(str(wyjatek)))
    monkeypatch.setattr(dialog._kontekst, "wyslij", lambda *a, **k: None)

    dialog._przycisk_wystaw.click()
    # Handler zarejestrowany w routerze dla identyfikatora odczytu rachunku, tak jak przy prawdziwym błędzie wątku.
    dialog._blad_odczytu_rachunku(kreator_modul._POL_OSTRZEZENIE_RACHUNKU, FakturyError("Limit zwolnienia z VAT przekroczony."))

    assert pokazano == []
    assert domenowe == ["Limit zwolnienia z VAT przekroczony."]


def test_udawane_lacze_odmawia_zapisu_bez_znacznika_kopii_jak_serwer(qtbot, watek_gotowy):
    """Prawdziwy wykonawca odrzuca zapis bez `wersja_kopii` kodem `zle_zadanie`, zanim cokolwiek zarezerwuje. Udawane
    łącze ma robić to samo, bo inaczej testy okna przechodzą na ścieżce, której serwer nie ma. Na starym udawanym łączu
    odmowa kończyła się kodem kopii nieaktualnej, więc asercja na kod pada."""
    cfg, watek = watek_gotowy
    if not watek.tryb_zdalny:
        pytest.skip("test dotyczy łącza zdalnego (ELICZYDLO_TEST_WATEK=zdalny)")
    with pytest.raises(OdmowaSerweraError) as blad:
        watek.lacze.wykonaj(
            cfg.firma_nip, "sprawdz_integralnosc_bazy", (), {}, powod="test", wersja_kopii=None
        )
    assert blad.value.kod == KOD_ZLE_ZADANIE


def test_domenowa_odmowa_w_podsumowaniu_przywraca_formularz(qtbot, kreator_dowolny_watek, monkeypatch):
    """Odmowa domenowa przy odczycie rachunku wraca do formularza: pola, kursy i odpięcie są znów aktywne. Bez tego po
    odmowie (np. limit SME) użytkownik nie mógłby poprawić danych bez zamykania kreatora. Na starym kodzie formularz
    zostaje nieaktywny, więc asercja `isEnabled() is True` pada."""
    from eliczydlo.bledy import FakturyError

    dialog, _watek = kreator_dowolny_watek
    monkeypatch.setattr(kreator_modul, "pokaz_blad_domenowy", lambda rodzic, wyjatek: None)
    monkeypatch.setattr(dialog._kontekst, "wyslij", lambda *a, **k: None)

    dialog._przycisk_wystaw.click()
    assert dialog._wnetrze.isEnabled() is False
    dialog._blad_odczytu_rachunku(kreator_modul._POL_OSTRZEZENIE_RACHUNKU, FakturyError("Limit zwolnienia z VAT przekroczony."))

    assert dialog._wnetrze.isEnabled() is True
    assert dialog._przycisk_kurs_vat.isEnabled() is True
    assert dialog._przycisk_odepnij.isEnabled() is True
