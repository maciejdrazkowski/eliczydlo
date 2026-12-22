"""Rozstrzyganie przerwanych wysyłek do KSeF z ekranu Faktury sprzedaży
(`gui.dialogi_proby_ksef`). Wzorzec konfiguracji Qt i wątku identyczny z
`test_gui_faktury_sprzedaz.py` — `QT_QPA_PLATFORM=offscreen` z
`conftest.py`.

Rozmowa z KSeF w testach „Zapytaj KSeF” idzie przez `httpx.MockTransport`
(bez sieci) — mock pokrywa WYŁĄCZNIE łańcuch uwierzytelnienia
(`ksef.auth.uwierzytelnij`) i `/invoices/query/metadata`
(`ksef.rozstrzygnij._zapytaj_o_nasze_faktury`), czyli dokładnie to, czego
`rozstrzygnij_probe` potrzebuje — inaczej niż wysyłka faktury, tu nie ma
sesji online ani UPO."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import base64
import hashlib
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox

from eliczydlo.core import db
from eliczydlo.bledy import KsefError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import numeracja
from eliczydlo.gui import dialogi as dialogi_modul
from eliczydlo.gui import dialogi_proby_ksef as proby_modul
from eliczydlo.gui.dialogi_proby_ksef import PrzerwaneWysylkiDialog, ZapiszStanRecznieDialog
from eliczydlo.gui.screens import faktury_sprzedaz as ekran_modul
from eliczydlo.gui.screens.faktury_sprzedaz import EkranFakturySprzedazy
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy

_NABYWCA_NIP = "1111111111"
_FIRMA_NIP = "1122003017"

def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "kowalski.example Jan Kowalski", "nip": _FIRMA_NIP, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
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

@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    from eliczydlo.core import db as core_db
    from eliczydlo.kpir import model as kpir_model

    conn_setup = core_db.polacz(sciezka_bazy)
    core_db.migruj(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()

def _z_dysku(sciezka_bazy, odczyt):
    """Czyta stan bazy ŚWIEŻYM, krótkotrwałym połączeniem — nigdy przez
    `watek.conn` w chwili, gdy wątek roboczy może mieć własne zlecenie w
    locie.

    `WatekBazy.conn` jest wyłączną własnością wątku roboczego, otwartą z
    `check_same_thread=False` — wyjątek dopuszczający JEDEN dodatkowy
    wątek, nie dwa naraz. `_POL_ZAPYTAJ`/`_POL_ZAPISZ_RECZNIE`
    (`dialogi_proby_ksef.py`) kończą w `_wynik_gotowy`, który PO
    pokazaniu wyniku sam woła `self._odswiez` — czyli zleca jeszcze
    `_POL_LISTA`. Testy niżej czekają na sygnał `_POL_ZAPYTAJ`/
    `_POL_ZAPISZ_RECZNIE` samego, nie na ten doklejony `_POL_LISTA` —
    dokładnie ten kształt wyścigu dawał w `test_gui_zamkniecia.py` ~29
    tys. `sqlite3.InterfaceError: bad parameter or other API misuse` w 3
    sekundy przy dwóch wątkach na jednym połączeniu (pomiar osobny, poza
    projektem). Osobne połączenie do tego samego pliku jest bezpieczne —
    baza chodzi w WAL z `busy_timeout` (`core.db.polacz`), a wyłączone
    niejawne transakcje (`isolation_level=None`) sprawiają, że każdy
    odczyt widzi ostatni commit wątku roboczego."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()

def _zasiej_otwarta_probe(
    conn: sqlite3.Connection,
    rok: int,
    *,
    rozpoczeto_ts: str,
    szczegoly: str = "Connection reset przy POST /sessions/online",
) -> tuple[int, int, str]:
    """Faktura z otwartą (nierozstrzygniętą) próbą wysyłki — stan po
    awarii w trakcie wysyłki (tryb awarii nr 1: przerwane połączenie).
    Zwraca `(faktura_id, proba_id, numer)`."""
    conn.row_factory = sqlite3.Row
    szkic = numeracja.zarezerwuj_numer(conn, rok)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_nazwa = 'Gmina Testowa', "
        "nabywca_nip = ?, sprzedawca_nip = ?, tryb_vat = 'zwolniony_113', brutto = '1000.00', "
        "status = 'robocza' WHERE id = ?",
        (_NABYWCA_NIP, _FIRMA_NIP, szkic.id),
    )
    kursor = conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, rozpoczeto_ts, szczegoly) "
        "VALUES (?, 'test', ?, ?)",
        (szkic.id, rozpoczeto_ts, szczegoly),
    )
    conn.commit()
    return int(szkic.id), int(kursor.lastrowid), szkic.numer

def _zapisz_xml_faktury(conn: sqlite3.Connection, faktura_id: int, katalog: Path) -> str:
    """Zapisuje XML faktury na dysk (rozstrzygnięcie porównuje skrót z naszym plikiem) i zwraca skrót SHA-256
    base64, jaki KSeF podawałby w metadanych."""
    sciezka = katalog / f"faktura-{faktura_id}.xml"
    sciezka.write_bytes(b"<Faktura>test rozstrzygania</Faktura>")
    conn.execute("UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura_id))
    conn.commit()
    return base64.b64encode(hashlib.sha256(sciezka.read_bytes()).digest()).decode("ascii")

def _mock_auth_i_metadane(faktury_metadanych: list[dict]):
    """Mock WYŁĄCZNIE łańcucha `ksef.auth.uwierzytelnij` + zapytania o
    metadane faktur (`ksef.rozstrzygnij._zapytaj_o_nasze_faktury`) —
    `rozstrzygnij_probe` nie otwiera sesji online i nie pobiera UPO,
    inaczej niż wystawienie faktury."""
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    authref = "ROZSTRZYGNIJ-MOCK-AUTH-1"

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/auth/challenge"):
            return httpx.Response(200, json={"challenge": "MOCK"})
        if path.endswith("/auth/xades-signature"):
            return httpx.Response(
                200,
                json={"referenceNumber": authref, "authenticationToken": {"token": "TOK"}},
            )
        if path.endswith(f"/auth/{authref}"):
            return httpx.Response(200, json={"status": {"code": 200}})
        if path.endswith("/auth/token/redeem"):
            return httpx.Response(
                200,
                json={
                    "accessToken": {"token": "ACCESS", "validUntil": future},
                    "refreshToken": {"token": "REFRESH", "validUntil": future},
                },
            )
        if path.endswith("/invoices/query/metadata"):
            return httpx.Response(200, json={"invoices": faktury_metadanych, "hasMore": False})
        raise AssertionError(f"Nieoczekiwane zapytanie w mocku KSeF: {request.method} {path}")

    return handler

def _wycisz_okna(monkeypatch) -> None:
    """`QMessageBox.information/warning` są modalne (`exec` wewnętrznie)
    — bez wyciszenia zablokowałyby pętlę zdarzeń w teście bezekranowym.
    Produkcyjnie to prawdziwe komunikaty dla użytkownika, tu tylko nie
    czekamy na klik (ten sam wzorzec co `test_gui_faktury_sprzedaz.py`
    dla `kreator_modul.QMessageBox.information`)."""
    monkeypatch.setattr(proby_modul.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(proby_modul.QMessageBox, "warning", lambda *a, **k: None)

def _przechwyc_okna(monkeypatch) -> list[tuple[str, str, str]]:
    """Zapisuje (rodzaj, tytuł, treść) każdego okna `information`/`warning` zamiast je
    wyciszać. Test asertuje, CO użytkownik zobaczył, a nie tylko to, że coś się wyświetliło."""
    okna: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        proby_modul.QMessageBox,
        "information",
        lambda _rodzic, tytul, tresc, *a, **k: okna.append(("information", tytul, tresc)),
    )
    monkeypatch.setattr(
        proby_modul.QMessageBox,
        "warning",
        lambda _rodzic, tytul, tresc, *a, **k: okna.append(("warning", tytul, tresc)),
    )
    return okna

# --- przycisk i licznik na ekranie ---

def test_przycisk_przerwane_wysylki_wylaczony_gdy_brak_prob(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_PROBY_KSEF,
    ):
        ekran.odswiez()

    assert ekran._przycisk_przerwane_wysylki.isEnabled() is False
    assert ekran._przycisk_przerwane_wysylki.text() == "Przerwane wysyłki"

def test_przycisk_pokazuje_licznik_dwoch_otwartych_prob(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    conn = watek.conn
    teraz = datetime.now(timezone.utc)
    # Dwa różne lata: `niedokonczony_szkic` (numeracja) dopuszcza NAJWYŻEJ
    # jeden szkic (status 'robocza') na rok — `otwarte_proby` sam nie ma
    # takiego ograniczenia (żadnego filtra po roku), więc to wystarczy,
    # żeby dostać dwie NAPRAWDĘ niezależne otwarte próby bez konfliktu.
    _zasiej_otwarta_probe(conn, 2026, rozpoczeto_ts=teraz.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
    _zasiej_otwarta_probe(conn, 2027, rozpoczeto_ts=teraz.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_PROBY_KSEF,
    ):
        ekran.odswiez()

    assert ekran._przycisk_przerwane_wysylki.isEnabled() is True
    assert ekran._przycisk_przerwane_wysylki.text() == "Przerwane wysyłki (2)"

# --- formularz ręcznego rozstrzygnięcia: walidacja ---

def test_zapisz_recznie_odmawia_pustego_uzasadnienia(qtbot, monkeypatch):
    ostrzezenia = []
    monkeypatch.setattr(proby_modul.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a))

    dialog = ZapiszStanRecznieDialog("FV/2026/1")
    qtbot.addWidget(dialog)
    dialog._radio_doszla.setChecked(True)
    dialog._pole_nr_ksef.setText("1122003017-20260701-0A1B2C3D4E5F-BD")
    # `_pole_uzasadnienie` zostaje puste — to jest przedmiot testu.

    qtbot.mouseClick(
        dialog._przyciski.button(QDialogButtonBox.StandardButton.Ok), Qt.MouseButton.LeftButton
    )

    assert ostrzezenia, "Puste uzasadnienie miało wywołać ostrzeżenie."
    assert dialog.result() != QDialog.DialogCode.Accepted

def test_zapisz_recznie_odmawia_doszla_bez_numeru_ksef(qtbot, monkeypatch):
    ostrzezenia = []
    monkeypatch.setattr(proby_modul.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a))

    dialog = ZapiszStanRecznieDialog("FV/2026/1")
    qtbot.addWidget(dialog)
    dialog._radio_doszla.setChecked(True)
    dialog._pole_uzasadnienie.setText("Sprawdziłem w aplikacji KSeF, zakładka Wystawione.")
    # `_pole_nr_ksef` zostaje puste — to jest przedmiot testu.

    qtbot.mouseClick(
        dialog._przyciski.button(QDialogButtonBox.StandardButton.Ok), Qt.MouseButton.LeftButton
    )

    assert ostrzezenia, "Brak numeru KSeF przy „doszła” miał wywołać ostrzeżenie."
    assert dialog.result() != QDialog.DialogCode.Accepted

def test_zapisz_recznie_akceptuje_kompletny_formularz_nie_doszla(qtbot, monkeypatch):
    ostrzezenia = []
    monkeypatch.setattr(proby_modul.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a))

    dialog = ZapiszStanRecznieDialog("FV/2026/1")
    qtbot.addWidget(dialog)
    dialog._radio_nie_doszla.setChecked(True)
    dialog._pole_uzasadnienie.setText("Sprawdziłem w aplikacji KSeF — faktury tam nie ma.")

    qtbot.mouseClick(
        dialog._przyciski.button(QDialogButtonBox.StandardButton.Ok), Qt.MouseButton.LeftButton
    )

    assert not ostrzezenia
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.doszla() is False
    assert dialog.nr_ksef() is None

# --- "Zapytaj KSeF": trzy wyniki rozróżnione ---

def test_zapytaj_ksef_wynik_doszla(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    conn = watek.conn
    okna = _przechwyc_okna(monkeypatch)

    faktura_id, proba_id, numer = _zasiej_otwarta_probe(
        conn, 2026, rozpoczeto_ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )
    skrot = _zapisz_xml_faktury(conn, faktura_id, tmp_path)
    handler = _mock_auth_i_metadane(
        [{"invoiceNumber": numer, "ksefNumber": "KSEF-MOCK-0001", "seller": {"nip": _FIRMA_NIP}, "invoiceHash": skrot}]
    )

    with httpx.Client(transport=httpx.MockTransport(handler)) as klient:
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
        ):
            dialog = PrzerwaneWysylkiDialog(cfg, watek, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._tabela.selectRow(0)

        rozstrzygniecia = []
        dialog.rozstrzygnieto.connect(lambda: rozstrzygniecia.append(1))
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_ZAPYTAJ,
        ):
            dialog._przycisk_zapytaj.click()

    assert rozstrzygniecia == [1]
    # Okno ma mówić prawdę: "doszla" z numerem KSeF, a nie "nie doszla".
    wlasciwe = [o for o in okna if o[1] == "Faktura jest w KSeF"]
    assert len(wlasciwe) == 1
    assert wlasciwe[0][0] == "information"
    assert "JEST w KSeF — numer KSEF-MOCK-0001" in wlasciwe[0][2]
    assert not [o for o in okna if o[1] == "Faktury nie ma w KSeF"]

    # `_z_dysku`, NIE `conn` (=`watek.conn`): `_POL_ZAPYTAJ` (zlecone
    # kliknięciem wyżej) sam woła w handlerze `self._odswiez` — czyli
    # zleca jeszcze `_POL_LISTA`, na które `waitSignal` wyżej NIE czeka
    # (patrz docstring `_z_dysku`).
    def _odczyt(c):
        c.row_factory = sqlite3.Row
        proba = c.execute(
            "SELECT * FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
        ).fetchone()
        faktura = c.execute(
            "SELECT * FROM faktura_sprzedazy WHERE numer = ?", (numer,)
        ).fetchone()
        return proba, faktura

    proba, faktura = _z_dysku(sciezka_bazy, _odczyt)
    assert proba["zakonczono_ts"] is not None
    assert proba["wynik"] == "przyjeta"
    assert faktura["status"] == "przyjeta"
    assert faktura["nr_ksef"] == "KSEF-MOCK-0001"

def test_zapytaj_ksef_wynik_nie_doszla(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    conn = watek.conn
    okna = _przechwyc_okna(monkeypatch)

    # Rozpoczęta ponad 30 minut temu (karencja `ksef.rozstrzygnij.KARENCJA_ROZSTRZYGANIA`)
    # i BRAK dopasowania w metadanych — dopiero to razem daje "nie doszła".
    dawno = datetime.now(timezone.utc) - timedelta(hours=2)
    _, proba_id, numer = _zasiej_otwarta_probe(
        conn, 2026, rozpoczeto_ts=dawno.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )
    handler = _mock_auth_i_metadane([])  # KSeF nie zna tej faktury

    with httpx.Client(transport=httpx.MockTransport(handler)) as klient:
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
        ):
            dialog = PrzerwaneWysylkiDialog(cfg, watek, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._tabela.selectRow(0)

        rozstrzygniecia = []
        dialog.rozstrzygnieto.connect(lambda: rozstrzygniecia.append(1))
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_ZAPYTAJ,
        ):
            dialog._przycisk_zapytaj.click()

    assert rozstrzygniecia == [1]
    # Okno ma mówić prawdę: "nie doszla", a nie "doszla".
    wlasciwe = [o for o in okna if o[1] == "Faktury nie ma w KSeF"]
    assert len(wlasciwe) == 1
    assert wlasciwe[0][0] == "information"
    assert "NIE MA w KSeF" in wlasciwe[0][2]
    assert not [o for o in okna if o[1] == "Faktura jest w KSeF"]

    # `_z_dysku`, NIE `conn` (=`watek.conn`) — patrz komentarz i docstring
    # `_z_dysku` w `test_zapytaj_ksef_wynik_doszla` wyżej: ten sam klik,
    # ten sam doklejony `_POL_LISTA` poza `waitSignal`.
    def _odczyt(c):
        c.row_factory = sqlite3.Row
        proba = c.execute(
            "SELECT * FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
        ).fetchone()
        faktura = c.execute(
            "SELECT * FROM faktura_sprzedazy WHERE numer = ?", (numer,)
        ).fetchone()
        return proba, faktura

    proba, faktura = _z_dysku(sciezka_bazy, _odczyt)
    assert proba["zakonczono_ts"] is not None
    assert proba["wynik"] == "blad"
    assert faktura["status"] == "robocza"  # NIE zmienione na "przyjęta"
    assert faktura["nr_ksef"] is None

def test_zapytaj_ksef_wynik_nierozstrzygniete_nie_zapisuje_nic(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """Świeża próba (w karencji) + brak dopasowania w metadanych = KSeF
    mógł jeszcze nie zaindeksować dokumentu. To NIE WOLNO pokazać jako
    "nie doszła" — próba musi zostać otwarta (`ksef.rozstrzygnij`
    docstring: błędne `nie_doszla` daje duplikat w rejestrze krajowym), a
    sygnał `rozstrzygnieto` NIE WOLNO wyemitować."""
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    conn = watek.conn
    okna = _przechwyc_okna(monkeypatch)

    _, proba_id, numer = _zasiej_otwarta_probe(
        conn, 2026, rozpoczeto_ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )
    handler = _mock_auth_i_metadane([])

    with httpx.Client(transport=httpx.MockTransport(handler)) as klient:
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
        ):
            dialog = PrzerwaneWysylkiDialog(cfg, watek, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._tabela.selectRow(0)

        rozstrzygniecia = []
        dialog.rozstrzygnieto.connect(lambda: rozstrzygniecia.append(1))
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_ZAPYTAJ,
        ):
            dialog._przycisk_zapytaj.click()

    assert rozstrzygniecia == [], "`nierozstrzygniete` NIE WOLNO traktować jak zamknięcie próby."
    # Okno ma mówić "nie rozstrzygnięto". Tekst "NIE MA w KSeF" to wynik "nie doszła" i tu nie może paść.
    wlasciwe = [o for o in okna if o[1] == "Nie rozstrzygnięto"]
    assert len(wlasciwe) == 1
    assert wlasciwe[0][0] == "warning"
    assert "NIE ROZSTRZYGNIĘTO stanu faktury" in wlasciwe[0][2]
    assert not [o for o in okna if o[1] == "Faktury nie ma w KSeF"]
    assert not [o for o in okna if "NIE MA w KSeF" in o[2]]

    # `_z_dysku`, NIE `conn` (=`watek.conn`) — patrz komentarz i docstring
    # `_z_dysku` w `test_zapytaj_ksef_wynik_doszla` wyżej: `_POL_ZAPYTAJ`
    # zleca `self._odswiez` BEZWARUNKOWO, niezależnie od tego, który z
    # trzech wyników `_pokaz_wynik_zapytania` rozpozna.
    def _odczyt(c):
        c.row_factory = sqlite3.Row
        proba = c.execute(
            "SELECT * FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
        ).fetchone()
        faktura = c.execute(
            "SELECT * FROM faktura_sprzedazy WHERE numer = ?", (numer,)
        ).fetchone()
        return proba, faktura

    proba, faktura = _z_dysku(sciezka_bazy, _odczyt)
    assert proba["zakonczono_ts"] is None  # próba NADAL otwarta
    assert proba["wynik"] is None
    assert faktura["status"] == "robocza"

# --- "Zapisz stan z aplikacji KSeF": zapis ręczny end-to-end ---

def test_zapisz_recznie_zapisuje_stan_i_odswieza_liste(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    conn = watek.conn
    _wycisz_okna(monkeypatch)

    _, proba_id, numer = _zasiej_otwarta_probe(
        conn, 2026, rozpoczeto_ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )

    def fake_exec(self):  # noqa: ANN001 — monkeypatch, sygnatura metody Qt
        self._radio_doszla.setChecked(True)
        self._pole_nr_ksef.setText("1122003017-20260701-0A1B2C3D4E5F-BD")
        self._pole_uzasadnienie.setText(
            "Sprawdziłem fakturę w aplikacji KSeF, zakładka Wystawione — jest."
        )
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ZapiszStanRecznieDialog, "exec", fake_exec)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
    ):
        dialog = PrzerwaneWysylkiDialog(cfg, watek)
        qtbot.addWidget(dialog)
    dialog._tabela.selectRow(0)

    rozstrzygniecia = []
    dialog.rozstrzygnieto.connect(lambda: rozstrzygniecia.append(1))
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_ZAPISZ_RECZNIE,
    ):
        dialog._przycisk_zapisz_recznie.click()

    assert rozstrzygniecia == [1]

    # Lista otwartych prób w dialogu ma się odświeżyć po rozstrzygnięciu
    # — `_odswiez` wewnętrzny dysponuje jeszcze
    # jedno `_POL_LISTA`, poza tym oczekanym wyżej. Sprawdzone od strony
    # WIDGETU (bezpieczne — nie dotyka `watek.conn`) PRZED odczytem bazy
    # niżej, żeby ten `_POL_LISTA` na pewno już się skończył zanim
    # `_z_dysku` otworzy własne połączenie.
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)

    def _odczyt(c):
        c.row_factory = sqlite3.Row
        proba = c.execute(
            "SELECT * FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
        ).fetchone()
        faktura = c.execute(
            "SELECT * FROM faktura_sprzedazy WHERE numer = ?", (numer,)
        ).fetchone()
        dziennik = c.execute(
            "SELECT * FROM dziennik_zdarzen "
            "WHERE operacja = 'faktura_proba_rozstrzygnieta_recznie'"
        ).fetchall()
        return proba, faktura, dziennik

    proba, faktura, dziennik = _z_dysku(sciezka_bazy, _odczyt)
    assert proba["zakonczono_ts"] is not None
    assert proba["wynik"] == "przyjeta"
    assert proba["nr_ksef"] == "1122003017-20260701-0A1B2C3D4E5F-BD"
    assert faktura["status"] == "przyjeta"
    assert faktura["nr_ksef"] == "1122003017-20260701-0A1B2C3D4E5F-BD"
    assert len(dziennik) == 1

# --- Routing błędu domenowego: próba znika między odświeżeniem a kliknięciem ---

def test_zapytaj_ksef_gdy_proba_juz_rozstrzygnieta_pokazuje_blad_domenowy(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Ścieżka udana (`test_zapytaj_ksef_wynik_*` wyżej) jest pokryta —
    ta pokrywa NIEUDANĄ: próba znika między odświeżeniem listy a
    kliknięciem, np. rozstrzygnięta w międzyczasie przez CLI
    (`ksef rozstrzygnij[-recznie]`) z innego procesu. Kliknięcie „Zapytaj
    KSeF" na takim, już nieaktualnym wierszu musi wywołać
    `KsefError` (`ksef.rozstrzygnij`, `wczytaj_probe`: „już
    rozstrzygnięta") i polecieć przez `RouterBledow` do dokładnie jednego
    okna `pokaz_blad_domenowy` (`gui/README.md`, sekcja "Wzorzec
    błędów") — NIE tracebackiem, NIE ciszą."""
    cfg, watek = watek_gotowy
    conn = watek.conn

    _, proba_id, numer = _zasiej_otwarta_probe(
        conn, 2026, rozpoczeto_ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
    ):
        dialog = PrzerwaneWysylkiDialog(cfg, watek)
        qtbot.addWidget(dialog)
    dialog._tabela.selectRow(0)

    # Próba znika MIĘDZY odświeżeniem listy dialogu a kliknięciem —
    # symulacja innego procesu (CLI), który ją w tym czasie rozstrzygnął
    # ręcznie. Bezpośredni SQL, nie `rozstrzygnij_recznie`: ten test bada
    # WYŁĄCZNIE routing błędu w dialogu, nie samo rozstrzyganie.
    #
    # `watek.conn` bezpośrednio jest tu bezpieczne: `_POL_LISTA` (jedyne
    # zadanie zlecone konstruktorem dialogu) już wrócił (`waitSignal`
    # wyżej), a jego handler niczego nie dokleja — wątek roboczy stoi na
    # `self._kolejka.get` aż do klika `_przycisk_zapytaj` niżej.
    conn.execute(
        "UPDATE proba_wysylki_ksef SET "
        "zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), wynik = 'blad' "
        "WHERE id = ?",
        (proba_id,),
    )
    conn.commit()

    okna: list[str] = []
    monkeypatch.setattr(
        dialogi_modul.QMessageBox,
        "exec",
        lambda self: (okna.append(self.text()), dialogi_modul.QMessageBox.StandardButton.Ok)[1],
    )

    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        dialog._przycisk_zapytaj.click()
    qtbot.waitUntil(lambda: len(okna) >= 1, timeout=5000)

    assert len(okna) == 1, "Dokładnie jedno okno błędu domenowego — nie cisza, nie duplikat."
    assert "już" in okna[0] and "rozstrzygnięta" in okna[0]

    assert pomost_zadan.bledy, "Błąd miał trafić do WatekBazy.blad"
    id_bledu, wyjatek = pomost_zadan.bledy[-1]
    assert id_bledu == proby_modul._POL_ZAPYTAJ
    assert isinstance(wyjatek, KsefError)

    # Dialog nie zostaje zablokowany w stanie "zajęty" po błędzie —
    # przyciski wracają do normalnego stanu (`_blad` woła `_ustaw_zajety(False)`).
    assert dialog._przycisk_zapytaj.isEnabled() is True
    assert dialog._przycisk_zapisz_recznie.isEnabled() is True

# --- stan 6: KSeF nie odpowiada ---

def _transport_zrywajacy(wyjatek: httpx.TransportError):
    """Klient HTTP, który na KAŻDE żądanie rzuca podanym wyjątkiem
    transportowym — czyli „połączenie się nie odbyło".

    `httpx.MockTransport` przyjmuje handler rzucający, więc nie trzeba
    podmieniać polecenia przez `monkeypatch` (wzorzec z
    `test_gui_faktury_zakup.py`): wyjątek wychodzi tą samą drogą, którą w
    produkcji wychodzi prawdziwa awaria łącza — z wnętrza `httpx`."""

    def _handler(request: httpx.Request) -> httpx.Response:
        raise wyjatek

    return httpx.Client(transport=httpx.MockTransport(_handler))

def test_zapytaj_ksef_niedostepny_pokazuje_zdanie_i_nie_otwiera_okna_bledu(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu
):
    """Stan 6 przychodzi tu WYNIKIEM,
    nie wyjątkiem: `ksef.rozstrzygnij` łapie `except Exception` i zwraca
    `nierozstrzygniete`. Zerwane połączenie ma wpisać zdanie do
    `_etykieta_siec` i NIE otwierać okna — tabela otwartych prób (dane
    lokalne) ma zostać widoczna, bo to z niej właściciel przepisuje numer
    faktury do ręcznego rozstrzygnięcia."""
    cfg, watek = watek_gotowy
    conn = watek.conn
    _zasiej_otwarta_probe(
        conn, 2026, rozpoczeto_ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )

    with _transport_zrywajacy(httpx.ConnectError("Połączenie odrzucone")) as klient:
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
        ):
            dialog = PrzerwaneWysylkiDialog(cfg, watek, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._tabela.selectRow(0)
        assert dialog._tabela.rowCount() == 1

        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_ZAPYTAJ,
        ):
            dialog._przycisk_zapytaj.click()

    assert dialog._ksef_niedostepny is True
    assert "KSeF nie odpowiada" in dialog._etykieta_siec.text()
    # Zdanie musi powiedzieć, że NIC nie zapisano — inaczej właściciel nie
    # wie, czy próba została ruszona.
    assert "nic nie" in dialog._etykieta_siec.text().lower()
    # Próba NIE została zamknięta — awaria łącza nigdy nie znaczy „nie doszła".
    assert pomost_zadan.wyniki, "Wynik miał wrócić z wątku bazy"
    ostatni = [w for i, w in pomost_zadan.wyniki if i == proby_modul._POL_ZAPYTAJ][-1]
    assert ostatni.rozstrzygniecie.wynik == "nierozstrzygniete"
    assert ostatni.rozstrzygniecie.usluga_nieosiagalna is True

    # Dane lokalne NIETKNIĘTE — sedno kontraktu stanu 6.
    assert dialog._tabela.rowCount() == 1
    assert len(zapadka_okien_bledu) == 0, (
        "Stan 6 nie otwiera okna błędu domenowego — przesłoniłoby tabelę prób."
    )

def test_zapisz_recznie_zostaje_czynny_gdy_ksef_niedostepny(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu
):
    """Sedno stanu 6 na TYM dialogu: wyszarza się wyłącznie to, co wymaga
    sieci. Ręczne rozstrzygnięcie sieci NIE wymaga i jest jedynym wyjściem,
    gdy automat nie ma jak zapytać — wyszarzenie go razem z „Zapytaj KSeF"
    zabrałoby właścicielowi jedyną drogę wyjścia z awarii."""
    cfg, watek = watek_gotowy
    conn = watek.conn
    _zasiej_otwarta_probe(
        conn, 2026, rozpoczeto_ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )

    with _transport_zrywajacy(httpx.ConnectTimeout("Upłynął limit czasu")) as klient:
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
        ):
            dialog = PrzerwaneWysylkiDialog(cfg, watek, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._tabela.selectRow(0)

        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_ZAPYTAJ,
        ):
            dialog._przycisk_zapytaj.click()

    assert dialog._przycisk_zapisz_recznie.isEnabled() is True, (
        "Ręczne rozstrzygnięcie nie wymaga sieci — jest jedynym wyjściem z awarii."
    )
    assert dialog._przycisk_zapytaj.isEnabled() is True, (
        "Ponowienie zapytania jest odczytem bez skutków ubocznych — to lekarstwo, "
        "nie ryzyko; wyszarzenie zabrałoby właścicielowi jedyny gest „spróbuj ponownie”."
    )
    assert "Zapisz stan z aplikacji KSeF" in dialog._etykieta_siec.text()

def test_zdanie_stanu_6_przezywa_automatyczne_odswiezenie_listy(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu
):
    """Zapadka na regresję, którą pomiar wykrył :
    handler `_POL_ZAPYTAJ` sam woła `self._odswiez`, a `_ustaw_wiersze`
    samo woła `_selekcja_zmieniona`. Gdyby którakolwiek z tych metod
    czyściła stan 6 (pierwsza wersja robiła to w OBU), komunikat znikałby
    ułamek sekundy po tym, jak się pojawił — właściciel zobaczyłby mignięcie
    i pustą tabelę bez wyjaśnienia."""
    cfg, watek = watek_gotowy
    conn = watek.conn
    _zasiej_otwarta_probe(
        conn, 2026, rozpoczeto_ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )

    with _transport_zrywajacy(httpx.ConnectError("Połączenie odrzucone")) as klient:
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
        ):
            dialog = PrzerwaneWysylkiDialog(cfg, watek, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._tabela.selectRow(0)

        # Czekamy na `_POL_LISTA` PO zapytaniu — czyli na to odświeżenie,
        # które handler zleca sam. Dopiero wtedy asercja ma sens.
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_ZAPYTAJ,
        ):
            dialog._przycisk_zapytaj.click()
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
        ):
            pass
        qtbot.wait(50)

    assert dialog._ksef_niedostepny is True, (
        "Automatyczne odświeżenie listy skasowało komunikat stanu 6."
    )
    assert "KSeF nie odpowiada" in dialog._etykieta_siec.text()
    assert dialog._tabela.rowCount() == 1, "Próba miała zostać otwarta."

def test_stan_6_ustepuje_przy_ponownym_zapytaniu(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, zapadka_okien_bledu, monkeypatch
):
    """Jedyny gest zdejmujący zdanie stanu 6 to NOWE zapytanie. Bez tego
    komunikat zostawałby na ekranie do końca życia dialogu, także wtedy,
    gdy łącze już wróciło."""
    cfg, watek = watek_gotowy
    conn = watek.conn
    _wycisz_okna(monkeypatch)
    faktura_id, _, numer = _zasiej_otwarta_probe(
        conn, 2026, rozpoczeto_ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )

    with _transport_zrywajacy(httpx.ConnectError("Połączenie odrzucone")) as klient:
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=5000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
        ):
            dialog = PrzerwaneWysylkiDialog(cfg, watek, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._tabela.selectRow(0)
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_ZAPYTAJ,
        ):
            dialog._przycisk_zapytaj.click()
    assert dialog._ksef_niedostepny is True

    # Łącze wraca: ten sam dialog, klient który odpowiada.
    skrot = _zapisz_xml_faktury(conn, faktura_id, tmp_path)
    handler = _mock_auth_i_metadane(
        [{"invoiceNumber": numer, "ksefNumber": "KSEF-MOCK-0001", "seller": {"nip": _FIRMA_NIP}, "invoiceHash": skrot}]
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as klient:
        dialog._http = klient
        dialog._tabela.selectRow(0)
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=10000,
            check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_ZAPYTAJ,
        ):
            dialog._przycisk_zapytaj.click()

    assert dialog._ksef_niedostepny is False
    assert dialog._etykieta_siec.text() == ""


def test_akapit_o_ksiedze_mowi_co_zostalo_w_ksiedze():
    """Po „doszła” okno mówi, czy faktura jest w księdze, tak jak CLI.

    Ręcznie: wpis KPiR bez kolumny 3 (JDG, brak wpisu), brak dekretu (spółka) i wpis z
    uzupełnioną kolumną 3 dają trzy różne komunikaty; pusty stan nie dokłada zdania.
    Bez funkcji `akapit_o_ksiedze` okno nie mówiło nic o księdze (test czerwony)."""
    from eliczydlo.uslugi.ksef import UzupelnienieKolumny3

    brak_kpir = proby_modul.akapit_o_ksiedze(UzupelnienieKolumny3(brak_wpisu_kpir=True))
    assert "NIE MA w KPiR" in brak_kpir
    assert "Dokończ księgowanie" in brak_kpir

    brak_dekretu = proby_modul.akapit_o_ksiedze(UzupelnienieKolumny3(brak_dekretu=True))
    assert "NIE MA w księgach" in brak_dekretu
    assert "KPiR" not in brak_dekretu

    uzupelniona = proby_modul.akapit_o_ksiedze(
        UzupelnienieKolumny3(kpir_wpis_id=7, uzupelniono_teraz=True)
    )
    assert "uzupełniona numerem KSeF" in uzupelniona
    assert "NIE MA" not in uzupelniona

    assert proby_modul.akapit_o_ksiedze(UzupelnienieKolumny3()) == ""


# --- ekran: przycisk otwiera listę prób, a rozstrzygnięcie odświeża ekran (C333#2) ---


def test_przycisk_przerwane_wysylki_otwiera_dialog_i_rozstrzygniecie_odswieza_ekran(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    teraz = datetime.now(timezone.utc)
    _zasiej_otwarta_probe(watek.conn, 2026, rozpoczeto_ts=teraz.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_PROBY_KSEF,
    ):
        ekran.odswiez()
    assert ekran._przycisk_przerwane_wysylki.isEnabled() is True

    odswiezenia: list[int] = []
    monkeypatch.setattr(ekran, "odswiez", lambda: odswiezenia.append(1))
    otwarte: list[PrzerwaneWysylkiDialog] = []
    odswiezone_przy_sygnale: list[int] = []

    def _exec_po_rozstrzygnieciu(self) -> int:
        # Zamiast modalnego okna: dialog emituje `rozstrzygnieto` tak jak po zamknięciu próby.
        otwarte.append(self)
        przed = len(odswiezenia)
        self.rozstrzygnieto.emit()
        odswiezone_przy_sygnale.append(len(odswiezenia) - przed)
        return 0

    monkeypatch.setattr(proby_modul.PrzerwaneWysylkiDialog, "exec", _exec_po_rozstrzygnieciu)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
    ):
        ekran._przycisk_przerwane_wysylki.click()

    assert len(otwarte) == 1
    assert isinstance(otwarte[0], PrzerwaneWysylkiDialog)
    # Sygnał `rozstrzygnieto` podpięty w `_otworz_przerwane_wysylki` odświeża ekran...
    assert odswiezone_przy_sygnale == [1]
    # ...a po zamknięciu okna ekran odswąża się drugi raz.
    assert len(odswiezenia) == 2


# --- formularz ręcznego zapisu: domyślnie nic nie wybrane, Anuluj nic nie zapisuje (C333#3) ---


def test_zapisz_recznie_swiezy_formularz_nie_ma_domyslnego_wyboru(qtbot, monkeypatch):
    okna = _przechwyc_okna(monkeypatch)
    dialog = ZapiszStanRecznieDialog("FV/2026/1")
    qtbot.addWidget(dialog)
    assert dialog._radio_doszla.isChecked() is False
    assert dialog._radio_nie_doszla.isChecked() is False
    dialog._pole_uzasadnienie.setText("Sprawdziłem w aplikacji KSeF — faktury tam nie ma.")

    qtbot.mouseClick(
        dialog._przyciski.button(QDialogButtonBox.StandardButton.Ok), Qt.MouseButton.LeftButton
    )

    assert okna == [("warning", "Brak wyboru", "Wybierz, czy faktura doszła do KSeF, czy nie.")]
    assert dialog.result() != QDialog.DialogCode.Accepted


def test_zapisz_recznie_nie_wysyla_numeru_ksef_przy_nie_doszla(qtbot, monkeypatch):
    """Numer KSeF wpisany przy „Faktura DOSZŁA” zostaje w polu, gdy użytkownik przełączy na „Faktury NIE
    MA”. Pole jest wtedy wyłączone, a usługa odmawia takiej sprzeczności. Okno nie wysyła więc numeru
    przy „nie doszła”: `nr_ksef()` daje `None`, a zatwierdzenie przechodzi bez ostrzeżenia."""
    okna = _przechwyc_okna(monkeypatch)
    dialog = ZapiszStanRecznieDialog("FV/2026/1")
    qtbot.addWidget(dialog)
    dialog._radio_doszla.setChecked(True)
    dialog._pole_nr_ksef.setText("1111111111-20260701-0A1B2C-3D4E5F-02")
    dialog._radio_nie_doszla.setChecked(True)
    dialog._pole_uzasadnienie.setText("Sprawdziłem w aplikacji KSeF — faktury tam nie ma.")

    dialog._sprobuj_zatwierdzic()

    assert okna == []
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.doszla() is False
    assert dialog.nr_ksef() is None


def test_zapisz_recznie_anulowany_formularz_nie_zamyka_proby(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """Formularz wypełniony, ale zamknięty „Anuluj” (`exec` zwraca Rejected): nic nie idzie do
    `rozstrzygnij_recznie`. Próba zostaje otwarta, faktura robocza, dziennik bez wpisu."""
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    conn = watek.conn
    _, proba_id, numer = _zasiej_otwarta_probe(
        conn, 2026, rozpoczeto_ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    )

    def fake_exec(self):  # noqa: ANN001 — monkeypatch, sygnatura metody Qt
        self._radio_nie_doszla.setChecked(True)
        self._pole_uzasadnienie.setText("Sprawdziłem w aplikacji KSeF — faktury tam nie ma.")
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(ZapiszStanRecznieDialog, "exec", fake_exec)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == proby_modul._POL_LISTA,
    ):
        dialog = PrzerwaneWysylkiDialog(cfg, watek)
        qtbot.addWidget(dialog)
    dialog._tabela.selectRow(0)

    rozstrzygniecia = []
    dialog.rozstrzygnieto.connect(lambda: rozstrzygniecia.append(1))
    dialog._przycisk_zapisz_recznie.click()

    assert rozstrzygniecia == []

    def _odczyt(c):
        c.row_factory = sqlite3.Row
        proba = c.execute(
            "SELECT * FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
        ).fetchone()
        faktura = c.execute(
            "SELECT * FROM faktura_sprzedazy WHERE numer = ?", (numer,)
        ).fetchone()
        dziennik = c.execute(
            "SELECT * FROM dziennik_zdarzen "
            "WHERE operacja = 'faktura_proba_rozstrzygnieta_recznie'"
        ).fetchall()
        return proba, faktura, dziennik

    proba, faktura, dziennik = _z_dysku(sciezka_bazy, _odczyt)
    assert proba["zakonczono_ts"] is None
    assert proba["wynik"] is None
    assert faktura["status"] == "robocza"
    assert faktura["nr_ksef"] is None
    assert dziennik == []
