"""Ekran Faktury sprzedaży i kreator (
wiersz 3 i sekcja "Bezpieczniki"). `QT_QPA_PLATFORM=offscreen`
ustawione domyślnie w `conftest.py`.

Wysyłka do KSeF idzie przez `httpx.MockTransport` (ten sam wzorzec co
`tests/test_faktury_wystaw.py` i `tests/test_integracja_faktury_kpir.py`)
wstrzyknięty do kreatora przez `http_klient_testowy` — punkt wstrzyknięcia
istniejący WYŁĄCZNIE dla testów, produkcyjnie zawsze `None` (prawdziwa
sieć), patrz `KreatorFakturyDialog.__init__`."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QMessageBox

from eliczydlo.bledy import FakturyError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import numeracja
from eliczydlo.faktury import wezwanie as faktury_wezwanie
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury, Sumy, podsumuj_pozycje
from eliczydlo.faktury.odtworz import buduj_fa3
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.gui import kreator_faktury as kreator_modul
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import faktury_sprzedaz as ekran_modul
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from eliczydlo.uslugi.mail import WynikWysylkiMaila
from eliczydlo.uslugi.wezwania import PropozycjaWezwania
from eliczydlo.gui.dialogi_faktury import Modal9aDialog, PotwierdzenieWysylkiDialog
from eliczydlo.gui.dialogi_wezwanie import WezwanieDoZaplatyDialog
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog
from eliczydlo.gui.screens.faktury_sprzedaz import EkranFakturySprzedazy
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import oznacz_podmiot, wstaw_rachunek_wlasny_domyslny

_SESSREF = "GUI-MOCK-SESSION-1"
_AUTHREF = "GUI-MOCK-AUTH-1"
_UPOREF = "GUI-MOCK-UPO-1"
_KSEF_NUMBER = "GUI-MOCK-KSEF-0000000001"
_NABYWCA_NIP = "1111111111"
_NIP_DRUGI = "1234563218"

def _cert_mf_b64der() -> str:
    import base64

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import Encoding
    from cryptography.x509.oid import NameOID

    klucz = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nazwa = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Mock MF")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(nazwa)
        .issuer_name(nazwa)
        .public_key(klucz.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
        .sign(klucz, hashes.SHA256())
    )
    return base64.b64encode(cert.public_bytes(Encoding.DER)).decode()

def _mock_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

    if path.endswith("/auth/challenge"):
        return httpx.Response(200, json={"challenge": "MOCK"})
    if path.endswith("/auth/xades-signature"):
        return httpx.Response(
            200, json={"referenceNumber": _AUTHREF, "authenticationToken": {"token": "TOK"}}
        )
    if path.endswith("/auth/token/redeem"):
        return httpx.Response(
            200,
            json={
                "accessToken": {"token": "ACCESS", "validUntil": future},
                "refreshToken": {"token": "REFRESH", "validUntil": future},
            },
        )
    if path.endswith(f"/auth/{_AUTHREF}"):
        return httpx.Response(200, json={"status": {"code": 200}})
    if path.endswith("/security/public-key-certificates"):
        return httpx.Response(
            200,
            json=[
                {
                    "usage": ["SymmetricKeyEncryption"],
                    "validFrom": "2026-01-01T00:00:00Z",
                    "certificate": _cert_mf_b64der(),
                }
            ],
        )
    if path.endswith("/sessions/online"):
        return httpx.Response(200, json={"referenceNumber": _SESSREF})
    if path.endswith(f"/sessions/online/{_SESSREF}/invoices"):
        return httpx.Response(200, json={})
    if path.endswith(f"/sessions/online/{_SESSREF}/close"):
        return httpx.Response(200, json={})
    if path.endswith(f"/sessions/{_SESSREF}/invoices"):
        return httpx.Response(200, json={"invoices": [{"ksefNumber": _KSEF_NUMBER}]})
    if path.endswith(f"/sessions/{_SESSREF}"):
        return httpx.Response(
            200,
            json={
                "status": {"code": 200, "description": "ok"},
                "upo": {"pages": [{"referenceNumber": _UPOREF}]},
            },
        )
    if path.endswith(f"/sessions/{_SESSREF}/upo/{_UPOREF}"):
        return httpx.Response(200, content=b"<UPO xmlns='mock'>ok</UPO>", headers={"Content-Type": "application/xml"})
    # Biała lista VAT — NIE jest KSeF-em, a mimo to idzie tym samym
    # klientem. Od chwili, w której `faktury.wystaw` przekazuje `client=http`
    # również do `bialalista.sprawdz` (krok 3 orkiestracji, patrz docstring
    # `faktury/wystaw.py`), wstrzyknięty tu klient testowy obsługuje obie
    # trasy naraz — i tak ma być, bo to jest jeden klient HTTP okna.
    #
    # Bez tej gałęzi krok 3 wpadał w `raise` niżej, a to NIE kończyło się
    # czerwonym testem: wyjątek wracał sygnałem `blad` do kreatora, ten
    # wołał `pokaz_blad_domenowy` z modalnym `QMessageBox.exec`, i bieg
    # bezekranowy WISIAŁ w nieskończonej pętli zdarzeń (zmierzone:
    # trzy równoległe biegi tego pliku stały ponad kwadrans, bez jednej
    # linii wyjścia). Status "Czynny", żeby test, który białej listy nie
    # bada, nie dostawał przy okazji nowych ostrzeżeń o kontrahencie.
    if "/api/search/nip/" in path:
        return httpx.Response(
            200,
            json={
                "result": {
                    "requestId": "MOCK-BL-REQUEST",
                    "requestDateTime": "2026-08-25T09:00:00",
                    "subject": {
                        "name": "Gmina Testowa",
                        "statusVat": "Czynny",
                        "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                        "accountNumbers": [],
                    },
                }
            },
        )
    raise AssertionError(f"Nieoczekiwane zapytanie w mocku KSeF: {request.method} {path}")

@pytest.fixture
def mock_ksef_client():
    with httpx.Client(transport=httpx.MockTransport(_mock_handler)) as client:
        yield client

def _cfg(tmp_path, *, nip_pracodawcow=None) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nazwa": "kowalski.example Jan Kowalski",
                "nip": "1122003017",
                "forma_prawna": "jdg",
            },
            "podatnik": {"imie": "Jan", "nazwisko": "Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                "baza_danych": "test.db",
                # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": list(nip_pracodawcow or [])},
            "jpk": {},
        },
    )

@pytest.fixture
def watek_gotowy(qtbot, tmp_path, request, pomost_zadan):
    nip_pracodawcow = getattr(request, "param", None)
    cfg = _cfg(tmp_path, nip_pracodawcow=nip_pracodawcow)
    sciezka_bazy = tmp_path / "test.db"

    # Remanent początkowy jest wymagany przed jakimkolwiek księgowaniem
    # — dokładnie ten sam wymóg
    # co w produkcji. Zapisany PRZED startem `WatekBazy` przez osobne,
    # krótkotrwałe połączenie (zamknięte zanim wątek roboczy przejmie tę
    # samą bazę), żeby nie mieszać dwóch połączeń na raz do jednego pliku.
    from eliczydlo.core import db as core_db
    from eliczydlo.kpir import model as kpir_model

    conn_setup = core_db.polacz(sciezka_bazy)
    core_db.migruj(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wstaw_rachunek_wlasny_domyslny(conn_setup)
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
    wątek, nie dwa naraz. `test_przycisk_dokancza_ksiegowanie_bez_
    dotykania_ksef` niżej czyta wynik PO kliknięciu, którego handler
    (`_wynik_gotowy` dla `_POL_DOKONCZ` w `screens/faktury_sprzedaz.py`)
    sam woła `self.odswiez` — czyli zleca kolejne dwa zadania
    (`_POL_LISTA`, `_POL_PROBY_KSEF`), których `qtbot.waitSignal` na
    pierwszym sygnale NIE wyczekuje. Ten sam kształt wyścigu, który w
    `test_gui_zamkniecia.py` dawał ~29 tys. `sqlite3.InterfaceError: bad
    parameter or other API misuse` w 3 sekundy przy dwóch wątkach na
    jednym połączeniu (pomiar osobny, poza projektem). Osobne połączenie
    do tego samego pliku jest bezpieczne — baza chodzi w WAL z
    `busy_timeout` (`core.db.polacz`), a wyłączone niejawne transakcje
    (`isolation_level=None`) sprawiają, że każdy odczyt widzi ostatni
    commit wątku roboczego."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()

def _wypelnij_pierwsza_pozycje(dialog: KreatorFakturyDialog, nazwa: str, cena_netto: str) -> None:
    dialog._tabela_pozycji.item(0, kreator_modul._INDEKS_NAZWA).setText(nazwa)
    dialog._tabela_pozycji.item(0, kreator_modul._INDEKS_CENA).setText(cena_netto)
    # Stawka nie ma wartości startowej (program nie zgaduje stawki, która trafia do KSeF), więc test
    # ją wpisuje. `zw` to wybór zgodny z `zwolniony_113`, którego używają wszystkie te ścieżki.
    dialog._tabela_pozycji.cellWidget(0, kreator_modul._INDEKS_STAWKA).setCurrentText("zw")

def _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran) -> None:
    """`EkranFakturySprzedazy.odswiez` zleca DWA niezależne zadania
    (`faktury_sprzedazy_lista`, `faktury_sprzedazy_otwarte_proby_ksef`) —
    `waitSignal` BEZ `check_params_cb` łapie tylko PIERWSZY z dwóch
    sygnałów `pomost_zadan.wynik_gotowy`, więc test mógł czytać
    `ekran._model`/`ekran._tabela_*` zanim drugie zadanie wróciło z
    wątku bazy (złapane w pełnym biegu pliku — `IndexError: tuple index
    out of range` na `ekran._model.wiersz(0)`, gdy pierwszym sygnałem
    okazał się akurat `_POL_PROBY_KSEF`, nie `_POL_LISTA`)."""
    with pomost_zadan.czekaj_na(
        qtbot,
        "faktury_sprzedazy_lista",
        "faktury_sprzedazy_otwarte_proby_ksef",
    ):
        ekran.odswiez()

def test_ekran_lista_pokazuje_status_przerwana_i_przyjeta(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    conn = watek.conn
    conn.row_factory = sqlite3.Row

    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_nazwa = 'Szkic sp. z o.o.', "
        "nabywca_nip = ?, brutto = '500.00', status = 'robocza' WHERE id = ?",
        (_NABYWCA_NIP, szkic.id),
    )
    conn.commit()

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)

    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    assert ekran._model.rowCount() == 1
    wiersz = ekran._model.wiersz(0)
    assert wiersz.status == "robocza"
    assert wiersz.status_opis == "przerwana — do dokończenia"

def test_kreator_wykrywa_i_pokazuje_wznowienie_z_zalacznikiem_15(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    conn = watek.conn
    conn.row_factory = sqlite3.Row

    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_nazwa = 'Kontrahent Wznowienia', "
        "nabywca_nip = ?, nabywca_adres = 'ul. Testowa 9, 00-900 Testowo', "
        "tryb_vat = 'zwolniony_113', brutto = '20000.00', status = 'robocza' WHERE id = ?",
        (_NABYWCA_NIP, szkic.id),
    )
    # Pola nagłówka niedomyślne (data sprzedaży inna niż dziś i wystawienia, EUR, kraj DE, rodzaj vat_ue,
    # usługa budowlana, FP, pośrednik WDT). Pozycja WDT, bo pośrednik okno wypełnia tylko przy stawce 0 WDT.
    conn.execute(
        "UPDATE faktura_sprzedazy SET data_wystawienia = '2026-08-20', data_sprzedazy = '2026-08-18', "
        "waluta = 'EUR', nabywca_kod_kraju = 'DE', nabywca_rodzaj_id = 'vat_ue', usluga_budowlana = 1, "
        "vat_ue_posrednik = 1, faktura_do_paragonu = 1 WHERE id = ?",
        (szkic.id,),
    )
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, "
        "cena_netto, wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15) "
        "VALUES (?, 1, 'Laptop', '1', 'szt', '20000.00', '20000.00', '0 WDT', "
        "'0.00', '20000.00', 1)",
        (szkic.id,),
    )
    conn.commit()

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    # Konstrukcja dialogu MUSI być wewnątrz oczekiwania — dispatch
    # `_POL_SZKIC` dzieje się w `__init__`, przed powrotem konstruktora;
    # poza blokiem sygnał mógłby zdążyć wyemitować się, zanim nasłuch
    # zostanie podłączony (wątek roboczy jest szybszy niż zbudowanie tego
    # jednego zapytania).
    #
    # Czekamy na `_POL_SZKIC` Z NAZWY, nie na „pierwszy sygnał z brzegu":
    # baner poniżej wypełnia WYŁĄCZNIE handler tego jednego polecenia
    # (`_pokaz_wznowienie`), więc test bez nazwanego identyfikatora
    # dowodziłby czegoś innego, niż sprawdza. Dziś kreator zleca w
    # `__init__` dokładnie jedno zadanie i pierwszy sygnał JEST tym
    # jednym — ale to własność kodu produkcyjnego, nie tego testu:
    # dopisanie kreatorowi drugiego zlecenia (choćby pobrania listy
    # kontrahentów do podpowiedzi) nie zapaliłoby tu nic na czerwono,
    # tylko zamieniłoby asercje niżej w rzut monetą, dokładnie tak, jak
    # stało się z `odswiez` po dołożeniu `_POL_PROBY_KSEF`.
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026)
        qtbot.addWidget(dialog)
    dialog.show()  # `isVisible` odzwierciedla łańcuch widoczności tylko dla pokazanego okna

    assert dialog._banner_wznowienie.isVisible()
    assert szkic.numer in dialog._banner_wznowienie.text()
    assert dialog._pole_nip.text() == _NABYWCA_NIP
    assert dialog._pole_nazwa.text() == "Kontrahent Wznowienia"
    assert dialog._tabela_pozycji.rowCount() == 1
    checkbox = dialog._tabela_pozycji.cellWidget(0, kreator_modul._INDEKS_ZAL15).checkbox
    assert checkbox.isChecked() is True
    # Pola nagłówka wracają ze szkicu, nie z wartości domyślnych (dziś, PLN, PL, nip, nie).
    assert dialog._data_wystawienia.date().toString("yyyy-MM-dd") == "2026-08-20"
    assert dialog._data_sprzedazy.date().toString("yyyy-MM-dd") == "2026-08-18"
    assert dialog._pole_waluta.text() == "EUR"
    assert dialog._pole_kraj_nabywcy.text() == "DE"
    assert dialog._combo_rodzaj_id.currentText() == "vat_ue"
    assert dialog._checkbox_usluga_budowlana.isChecked() is True
    assert dialog._checkbox_fp.isChecked() is True
    assert dialog._combo_posrednik.currentText() == "tak"

def test_modal_9a_wymaga_zaznaczenia_checkboxa_przed_potwierdzeniem(qtbot):
    dialog = Modal9aDialog("Treść wyjaśnienia skutku dla użytkownika.")
    qtbot.addWidget(dialog)

    przycisk_ok = dialog._przyciski.button(QDialogButtonBox.StandardButton.Ok)
    assert przycisk_ok.isEnabled() is False

    qtbot.mouseClick(dialog._checkbox, Qt.MouseButton.LeftButton)
    assert przycisk_ok.isEnabled() is True

def test_potwierdzenie_wysylki_pokazuje_p18a_slownie_i_srodowisko(qtbot):
    sumy = Sumy(
        per_stawka={"zw": (Decimal("20000.00"), Decimal("0.00"), Decimal("20000.00"))},
        netto=Decimal("20000.00"),
        vat=Decimal("0.00"),
        brutto=Decimal("20000.00"),
        mpp_obowiazkowy=True,
        mpp_obowiazkowy_opis="obowiązkowy mechanizm podzielonej płatności (MPP)",
    )
    dialog = PotwierdzenieWysylkiDialog("Gmina Testowa", _NABYWCA_NIP, sumy, "test", tryb="online")
    qtbot.addWidget(dialog)

    etykiety = [w.text() for w in dialog.findChildren(QLabel)]
    polaczone = "\n".join(etykiety)
    assert "Gmina Testowa" in polaczone
    assert "20000,00" in polaczone
    assert "obowiązkowy mechanizm podzielonej płatności" in polaczone
    assert "TEST" in polaczone

def test_potwierdzenie_offline24_mowi_o_trybie_nie_o_natychmiastowej_wysylce(qtbot):
    # Liczby policzone RECZNIE: brutto 1000,00 EUR, jedna pozycja zw, bez MPP.
    sumy = Sumy(
        per_stawka={"zw": (Decimal("1000.00"), Decimal("0.00"), Decimal("1000.00"))},
        netto=Decimal("1000.00"),
        vat=Decimal("0.00"),
        brutto=Decimal("1000.00"),
        mpp_obowiazkowy=False,
        mpp_obowiazkowy_opis="nie",
    )
    offline = PotwierdzenieWysylkiDialog(
        "Kontrahent Testowy", _NABYWCA_NIP, sumy, "test", waluta="EUR", tryb="offline"
    )
    qtbot.addWidget(offline)
    tekst_offline = "\n".join(w.text() for w in offline.findChildren(QLabel))
    assert "Kwota brutto: 1000,00 EUR" in tekst_offline
    assert "Tryb: offline24" in tekst_offline
    # Przeczenie "nie idzie do KSeF od razu" zawiera podciąg "idzie do KSeF od razu", więc asercja patrzy na zdanie twierdzące.
    assert "faktura nie idzie do KSeF od razu" in tekst_offline
    assert "faktura idzie do KSeF od razu" not in tekst_offline
    assert "NIEODWRACALNA" not in tekst_offline

    online = PotwierdzenieWysylkiDialog(
        "Kontrahent Testowy", _NABYWCA_NIP, sumy, "test", waluta="EUR", tryb="online"
    )
    qtbot.addWidget(online)
    tekst_online = "\n".join(w.text() for w in online.findChildren(QLabel))
    assert "Tryb: online" in tekst_online
    assert "NIEODWRACALNA" in tekst_online

def test_pelne_wystawienie_z_mockiem_ksef_przez_kreator(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch
):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    # `QMessageBox.information` w `_pokaz_sukces` jest modalne (`exec`
    # wewnętrznie) — bez kliknięcia zablokowałoby pętlę zdarzeń w teście
    # bezekranowym na zawsze. Produkcyjnie to prawdziwe potwierdzenie dla
    # użytkownika, nie coś do usunięcia; tu tylko nie czekamy na klik.
    monkeypatch.setattr(kreator_modul.QMessageBox, "information", lambda *a, **k: None)

    # `_POL_SZKIC` z nazwy, nie „pierwszy sygnał z brzegu" — powód w
    # `pomost_zadan.czekaj_na`. Tu oczekiwanie jest po to, żeby `_pokaz_wznowienie`
    # nie nadpisał pól wypełnianych niżej PO powrocie konstruktora.
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(
            cfg, watek, stan, 2026, http_klient_testowy=mock_ksef_client
        )
        qtbot.addWidget(dialog)

    dialog._pole_nip.setText(_NABYWCA_NIP)
    dialog._pole_nazwa.setText("Gmina Testowa")
    dialog._pole_adres_l1.setText("ul. Urzędowa 5")
    dialog._pole_adres_l2.setText("00-002 Testowo")
    dialog._pole_miejsce.setText("Warszawa")
    dialog._pole_sprzedawca_adres_l1.setText("ul. Testowa 1")
    dialog._pole_sprzedawca_adres_l2.setText("00-001 Warszawa")
    _wypelnij_pierwsza_pozycje(dialog, "Usługa budowlana", "1000,00")
    dialog._combo_tryb_vat.setCurrentText("zwolniony_113")
    dialog._combo_jst.setCurrentText("nie")
    dialog._combo_gv.setCurrentText("nie")
    # Znacznik usługi budowlanej decyduje o miesiącu, w którym
    # faktura trafi do JPK_V7M. Zaznaczony tutaj, bo tylko ta ścieżka
    # przechodzi cały kreator — a bez niej wiedzielibyśmy jedynie, że
    # checkbox istnieje, nie że jest podłączony.
    dialog._checkbox_usluga_budowlana.setChecked(True)

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=10000):
        dialog._przycisk_wystaw.click()

    # `watek.conn` bezpośrednio, BEZ `_z_dysku`: `_POL_WYSTAW` (jedyne
    # zadanie zlecone przez ten klik) kończy w `_pokaz_sukces`, która
    # tylko pokazuje okna i emituje `faktura_wystawiona` — nie zleca
    # NICZEGO kolejnego (w przeciwieństwie do handlerów z `self.odswiez`
    # gdzie indziej w tym pliku). Skoro sygnał już doszedł, `zadanie.
    # polecenie` w `watek_bazy.run` już zwróciło, więc wątek
    # roboczy stoi na `self._kolejka.get` — czytanie tu jest bezpieczne.
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM faktura_sprzedazy WHERE nabywca_nip = ?", (_NABYWCA_NIP,)
    ).fetchone()
    assert wiersz["nr_ksef"] == _KSEF_NUMBER
    assert wiersz["status"] == "przyjeta"
    assert wiersz["usluga_budowlana"] == 1

# --- Ostrzeżenie o białej liście VAT w oknie kreatora ---
#
# Domknięcie: `WynikWystawienia.ostrzezenia_bialej_listy` istniało i
# było wypełniane w warstwie usług od dawna (`faktury/wystaw.py`), CLI je
# wypisywało (`__main__.py::_polecenie_faktury_wystaw`) — ale okno
# kreatora (`_pokaz_sukces`) je gubiło: rozpakowywało `wynik.wystawienie`
# i czytało tylko `.numer`/`.status`/`.nr_ksef`. Adapter GUI
# (`gui/polecenia.py::wystaw_fakture`) przepuszcza `WynikWystawieniaIZaksiegowania`
# W CAŁOŚCI, bez strat — sprawdzone przed napisaniem tych testów, więc
# naprawa jest wyłącznie w oknie.
#
# Ostrzeżenie, NIGDY blokada: obie ścieżki niżej kończą się fakturą
# ZAPISANĄ w bazie ze statusem "przyjeta" — dokładnie tak, jak przy
# urzędzie skarbowym w.

def test_wystawienie_z_kontrahentem_poza_biala_lista_pokazuje_ostrzezenie_a_faktura_powstaje(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch
):
    """Kontrahent NIE ma statusu VAT 'Czynny' na białej liście -> okno MA
    pokazać `QMessageBox.warning`, a faktura MA MIMO TO powstać."""
    from eliczydlo.kontrahenci import bialalista as bialalista_modul
    from eliczydlo.kontrahenci.bialalista import WynikWeryfikacji

    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(kreator_modul.QMessageBox, "information", lambda *a, **k: None)
    wywolania_warning: list[tuple[str, str]] = []
    monkeypatch.setattr(
        kreator_modul.QMessageBox,
        "warning",
        lambda parent, tytul, tekst: wywolania_warning.append((tytul, tekst))
        or kreator_modul.QMessageBox.StandardButton.Ok,
    )
    # `faktury.wystaw.wystaw` woła `bialalista.sprawdz(nip, ...)` wprost
    # (`from eliczydlo.kontrahenci import bialalista`) — patch na module
    # trafia tam bez względu na to, skąd wołający go zaimportował.
    monkeypatch.setattr(
        bialalista_modul,
        "sprawdz",
        lambda *a, **k: WynikWeryfikacji(
            nip=_NABYWCA_NIP,
            data_sprawdzenia=date(2026, 8, 25),
            znaleziony=True,
            status_vat="Zwolniony",
            nazwa="Gmina Testowa",
            adres="ul. Urzędowa 5, 00-002 Testowo",
            rachunki=(),
            request_id="MOCK-BL-REQUEST",
            request_datetime="2026-08-25T09:00:00",
        ),
    )
    # Zegar programu i data faktury muszą stać w tym samym dniu, jak w teście bez ostrzeżenia: ostrzeżenie o terminie
    # zapisu w KPiR zależy od zegara, a domyślna data od zegara Qt.
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 8, 25, 10, 0, tzinfo=timezone.utc))

    # `_POL_SZKIC` z nazwy, nie „pierwszy sygnał z brzegu" — powód w
    # `pomost_zadan.czekaj_na`. Tu oczekiwanie jest po to, żeby `_pokaz_wznowienie`
    # nie nadpisał pól wypełnianych niżej PO powrocie konstruktora.
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(
            cfg, watek, stan, 2026, http_klient_testowy=mock_ksef_client
        )
        qtbot.addWidget(dialog)

    dialog._pole_nip.setText(_NABYWCA_NIP)
    dialog._pole_nazwa.setText("Gmina Testowa")
    dialog._pole_adres_l1.setText("ul. Urzędowa 5")
    dialog._pole_adres_l2.setText("00-002 Testowo")
    dialog._pole_miejsce.setText("Warszawa")
    dialog._pole_sprzedawca_adres_l1.setText("ul. Testowa 1")
    dialog._pole_sprzedawca_adres_l2.setText("00-001 Warszawa")
    _wypelnij_pierwsza_pozycje(dialog, "Usługa budowlana", "1000,00")
    dialog._combo_tryb_vat.setCurrentText("zwolniony_113")
    dialog._combo_jst.setCurrentText("nie")
    dialog._combo_gv.setCurrentText("nie")
    dialog._checkbox_usluga_budowlana.setChecked(True)
    dialog._data_wystawienia.setDate(QDate(2026, 8, 25))
    dialog._data_sprzedazy.setDate(QDate(2026, 8, 25))

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=10000):
        dialog._przycisk_wystaw.click()

    # `watek.conn` bezpośrednio, BEZ `_z_dysku`: `_POL_WYSTAW` (jedyne
    # zadanie zlecone przez ten klik) kończy w `_pokaz_sukces`, która
    # tylko pokazuje okna i emituje `faktura_wystawiona` — nie zleca
    # NICZEGO kolejnego (w przeciwieństwie do handlerów z `self.odswiez`
    # gdzie indziej w tym pliku). Skoro sygnał już doszedł, `zadanie.
    # polecenie` w `watek_bazy.run` już zwróciło, więc wątek
    # roboczy stoi na `self._kolejka.get` — czytanie tu jest bezpieczne.
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM faktura_sprzedazy WHERE nabywca_nip = ?", (_NABYWCA_NIP,)
    ).fetchone()
    # Twierdzenie 1: faktura MIMO OSTRZEŻENIA powstała.
    assert wiersz["status"] == "przyjeta"

    # Twierdzenie 2: ostrzeżenie NAPRAWDĘ dotarło do odbiorcy (okna), nie
    # tylko istnieje gdzieś w wyniku warstwy usług.
    assert len(wywolania_warning) == 1
    tytul, tekst = wywolania_warning[0]
    assert "biał" in tytul.lower()
    assert "Zwolniony" in tekst

def test_wystawienie_z_kontrahentem_na_biala_liscie_bez_ostrzezenia(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch
):
    """Przypadek odwrotny do testu wyżej: kontrahent ma status 'Czynny'
    (odpowiedź wbudowanego mocka białej listy w tym pliku, patrz
    `_mock_handler`) -> ZERO wywołań `QMessageBox.warning`. To NIE jest
    ten sam pusty wynik co „nie było czego sprawdzić" (`bialalista.sprawdz`
    tu ZNALAZŁA kontrahenta i status się zgadza) — patrz dla tego
    samego rozróżnienia przy urzędzie skarbowym."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    # Zegar programu i data faktury muszą stać w tym samym dniu. Ostrzeżenie o terminie zapisu w KPiR liczy się z zegara
    # programu, a data domyślna z zegara Qt, więc bez przypięcia wynik zależy od dnia biegu.
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 8, 25, 10, 0, tzinfo=timezone.utc))

    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(kreator_modul.QMessageBox, "information", lambda *a, **k: None)
    wywolania_warning: list[tuple[str, str]] = []
    monkeypatch.setattr(
        kreator_modul.QMessageBox,
        "warning",
        lambda parent, tytul, tekst: wywolania_warning.append((tytul, tekst))
        or kreator_modul.QMessageBox.StandardButton.Ok,
    )

    # `_POL_SZKIC` z nazwy, nie „pierwszy sygnał z brzegu" — powód w
    # `pomost_zadan.czekaj_na`. Tu oczekiwanie jest po to, żeby `_pokaz_wznowienie`
    # nie nadpisał pól wypełnianych niżej PO powrocie konstruktora.
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(
            cfg, watek, stan, 2026, http_klient_testowy=mock_ksef_client
        )
        qtbot.addWidget(dialog)

    dialog._pole_nip.setText(_NABYWCA_NIP)
    dialog._pole_nazwa.setText("Gmina Testowa")
    dialog._pole_adres_l1.setText("ul. Urzędowa 5")
    dialog._pole_adres_l2.setText("00-002 Testowo")
    dialog._pole_miejsce.setText("Warszawa")
    dialog._pole_sprzedawca_adres_l1.setText("ul. Testowa 1")
    dialog._pole_sprzedawca_adres_l2.setText("00-001 Warszawa")
    _wypelnij_pierwsza_pozycje(dialog, "Usługa budowlana", "1000,00")
    dialog._combo_tryb_vat.setCurrentText("zwolniony_113")
    dialog._combo_jst.setCurrentText("nie")
    dialog._combo_gv.setCurrentText("nie")
    dialog._checkbox_usluga_budowlana.setChecked(True)
    dialog._data_wystawienia.setDate(QDate(2026, 8, 25))
    dialog._data_sprzedazy.setDate(QDate(2026, 8, 25))

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=10000):
        dialog._przycisk_wystaw.click()

    # `watek.conn` bezpośrednio, BEZ `_z_dysku`: `_POL_WYSTAW` (jedyne
    # zadanie zlecone przez ten klik) kończy w `_pokaz_sukces`, która
    # tylko pokazuje okna i emituje `faktura_wystawiona` — nie zleca
    # NICZEGO kolejnego (w przeciwieństwie do handlerów z `self.odswiez`
    # gdzie indziej w tym pliku). Skoro sygnał już doszedł, `zadanie.
    # polecenie` w `watek_bazy.run` już zwróciło, więc wątek
    # roboczy stoi na `self._kolejka.get` — czytanie tu jest bezpieczne.
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM faktura_sprzedazy WHERE nabywca_nip = ?", (_NABYWCA_NIP,)
    ).fetchone()
    assert wiersz["status"] == "przyjeta"
    assert wywolania_warning == []

@pytest.mark.parametrize("watek_gotowy", [[_NABYWCA_NIP]], indirect=True)
def test_stop_9a_pokazuje_modal_i_ponowienie_z_potwierdzeniem_zapisuje_dziennik(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch
):
    """Kontrahent = pracodawca (`nip_pracodawcow` w cfg) — pierwsza próba
    ma się zablokować (`PodatkiError`, art. 9a), modal 9a ma się
    pokazać, a potwierdzenie ma ponowić wysyłkę z `potwierdzono_9a=True`
    i zostawić ślad w dzienniku zdarzeń (`faktury.wystaw.wystaw` —
: "zapisywane w dzienniku zdarzeń")."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    # Dawna wersja mockowała WYŁĄCZNIE
    # `.exec`, więc „pokazuje modal” było dowodzone pośrednio — przez
    # to, że baza pokazuje `potwierdzono_9a=1` na końcu, co jest
    # SKUTKIEM ścieżki-akceptacji, nie dowodem, że modal w ogóle
    # POWSTAŁ z właściwą treścią. Łapiemy PRAWDZIWĄ, skonstruowaną
    # instancję (nie pomijamy `__init__`, tak samo jak przy raporcie
    # pull w `test_gui_faktury_zakup.py`) i czytamy z
    # niej NIP kontrahenta wprost z treści odmowy art. 9a (`PodatkiError`)
    # (`core/stop_9a.py`) — dowód, że modal pokazał TĘ konkretną sprawę,
    # nie generyczny tekst.
    modale_9a: list[kreator_modul.Modal9aDialog] = []
    _oryginalny_init_9a = kreator_modul.Modal9aDialog.__init__

    def _zapamietaj_modal_9a(self, tresc_wyjatku, parent=None):
        _oryginalny_init_9a(self, tresc_wyjatku, parent)
        modale_9a.append(self)

    monkeypatch.setattr(kreator_modul.Modal9aDialog, "__init__", _zapamietaj_modal_9a)
    monkeypatch.setattr(
        kreator_modul.Modal9aDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(kreator_modul.QMessageBox, "information", lambda *a, **k: None)

    # `_POL_SZKIC` z nazwy, nie „pierwszy sygnał z brzegu" — powód w
    # `pomost_zadan.czekaj_na`. Tu oczekiwanie jest po to, żeby `_pokaz_wznowienie`
    # nie nadpisał pól wypełnianych niżej PO powrocie konstruktora.
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(
            cfg, watek, stan, 2026, http_klient_testowy=mock_ksef_client
        )
        qtbot.addWidget(dialog)

    dialog._pole_nip.setText(_NABYWCA_NIP)
    dialog._pole_nazwa.setText("Pracodawca Testowy")
    dialog._pole_adres_l1.setText("ul. Etatowa 1")
    dialog._pole_adres_l2.setText("00-003 Testowo")
    dialog._pole_miejsce.setText("Warszawa")
    dialog._pole_sprzedawca_adres_l1.setText("ul. Testowa 1")
    dialog._pole_sprzedawca_adres_l2.setText("00-001 Warszawa")
    _wypelnij_pierwsza_pozycje(dialog, "Usługa dla pracodawcy", "1000,00")
    dialog._combo_tryb_vat.setCurrentText("zwolniony_113")
    dialog._combo_jst.setCurrentText("nie")
    dialog._combo_gv.setCurrentText("nie")

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=10000):
        dialog._przycisk_wystaw.click()

    # `watek.conn` bezpośrednio, BEZ `_z_dysku`: `_POL_WYSTAW` (jedyne
    # zadanie zlecone przez ten klik) kończy w `_pokaz_sukces`, która
    # tylko pokazuje okna i emituje `faktura_wystawiona` — nie zleca
    # NICZEGO kolejnego (w przeciwieństwie do handlerów z `self.odswiez`
    # gdzie indziej w tym pliku). Skoro sygnał już doszedł, `zadanie.
    # polecenie` w `watek_bazy.run` już zwróciło, więc wątek
    # roboczy stoi na `self._kolejka.get` — czytanie tu jest bezpieczne.
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    wpisy_9a = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = 'faktura_potwierdzenie_9a'"
    ).fetchall()
    assert len(wpisy_9a) == 1
    wiersz = conn.execute(
        "SELECT * FROM faktura_sprzedazy WHERE nabywca_nip = ?", (_NABYWCA_NIP,)
    ).fetchone()
    assert wiersz["potwierdzono_9a"] == 1
    assert wiersz["status"] == "przyjeta"

    assert len(modale_9a) == 1
    tresc = modale_9a[0].findChild(QLabel, "modal_9a_tresc").text()
    assert _NABYWCA_NIP in tresc
    assert "Art. 9a" in tresc

def _zasiej_fakture_bez_ksiag(conn) -> int:
    """Faktura po wysyłce do KSeF, której księgowanie nie doszło do
    skutku — stan po awarii między wysyłką a zapisem (tryb awarii nr 2).

    Zasiana wprost w bazie, bo tu sprawdzany jest ekran, nie ścieżka
    wystawiania; ścieżka ma własny dowód z prawdziwej awarii w
    `tests/test_integracja_faktury_kpir.py`.
    """
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'wyslana', nr_ksef = ?, "
        "data_wystawienia = '2026-08-25', data_sprzedazy = '2026-08-25', "
        "nabywca_nazwa = 'Gmina Testowa', nabywca_nip = ?, "
        "tryb_vat = 'zwolniony_113', netto = '1000.00', netto_przychodu = '1000.00', vat = '0.00', "
        "brutto = '1000.00', gtu = '', tp = 0 WHERE id = ?",
        (_KSEF_NUMBER, _NABYWCA_NIP, szkic.id),
    )
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy "
        "(faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, "
        " stawka_vat, kwota_vat, wartosc_brutto) "
        "VALUES (?, 1, 'Usługa testowa', '1', 'szt', '1000.00', '1000.00', "
        "'zw', '0.00', '1000.00')",
        (szkic.id,),
    )
    conn.commit()
    return int(szkic.id)

def _zasiej_fakture_do_wezwania(conn, cfg) -> int:
    """Nieopłacona faktura sprzedaży po terminie (status przyjęta, XML
    FA(3) z terminem płatności i rachunkiem) — dane pod wezwanie do
    zapłaty. Zasiana wprost w bazie, bo testowany jest ekran i adaptery,
    nie ścieżka wystawiania faktury."""
    numer_w_roku = int(
        conn.execute(
            "SELECT COALESCE(MAX(nr_w_roku), 0) + 1 FROM faktura_sprzedazy WHERE rok = 2026"
        ).fetchone()[0]
    )
    numer = f"FV/{numer_w_roku}/2026"
    dane = DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 6, 10),
        data_sprzedazy=date(2026, 6, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(
            nip="1122003017",
            nazwa="Testowa",
            adres_l1="ul. Testowa 1",
            adres_l2="00-001 Testowo",
        ),
        nabywca=Podmiot(
            nip=_NABYWCA_NIP,
            nazwa="Gmina Testowa",
            adres_l1="ul. Urzędowa 5",
            adres_l2="00-002 Testowo",
        ),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="zw",
            ),
        ),
        termin_platnosci=date(2026, 6, 30),
    )
    sciezka_xml = cfg.katalog_glowny / f"{numer.replace('/', '_')}.xml"
    sciezka_xml.write_bytes(buduj_fa3(dane, data_wytworzenia=datetime(2026, 6, 10, 12, 0)))
    kursor = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia, "
        "sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, "
        "netto, vat, brutto, status, sciezka_xml, rachunek_bankowy_iban, gtu, tp) "
        "VALUES (?, 2026, ?, '2026-06-10', '1122003017', ?, 'Gmina Testowa', "
        "'ul. Urzędowa 5, 00-002 Testowo', 'zwolniony_113', '1000.00', '0.00', "
        "'1000.00', 'przyjeta', ?, 'PL61109010140000071219812874', '', 0)",
        (numer, numer_w_roku, _NABYWCA_NIP, str(sciezka_xml)),
    )
    faktura_id = int(kursor.lastrowid or 0)
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, "
        "jm, cena_netto, wartosc_netto, stawka_vat, kwota_vat, wartosc_brutto) "
        "VALUES (?, 1, 'Usługa', '1', 'szt', '1000.00', '1000.00', 'zw', "
        "'0.00', '1000.00')",
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


def test_lista_pokazuje_brak_w_ksiegach_i_odblokowuje_przycisk(
    qtbot, watek_gotowy, pomost_zadan
):
    cfg, watek = watek_gotowy
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    faktura_id = _zasiej_fakture_bez_ksiag(conn)

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)

    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    wiersz = ekran._model.wiersz(0)
    assert wiersz.id == faktura_id
    assert "KPiR" in wiersz.braki_ksiegowania
    assert "VAT" in wiersz.braki_ksiegowania

    # Bez zaznaczenia przycisk ma być wyłączony — inaczej „Dokończ
    # księgowanie" nie wiedziałoby, czego dotyczy.
    assert ekran._przycisk_dokoncz.isEnabled() is False
    ekran._tabela.selectRow(0)
    assert ekran._przycisk_dokoncz.isEnabled() is True

def test_przycisk_dokancza_ksiegowanie_bez_dotykania_ksef(
    qtbot, tmp_path, watek_gotowy, pomost_zadan
):
    """Ekran ma umieć to samo co `faktury dokoncz-ksiegowanie` w CLI
    (zasada programu) — i tak samo nie wysyłać faktury drugi raz.

    Brak `http_klient_testowy` jest tu dowodem: gdyby ta ścieżka
    próbowała cokolwiek wysłać, poszłaby w prawdziwą sieć i test by
    padł, zamiast po cichu wyprodukować duplikat w rejestrze krajowym.
    """
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`, PO
    # zakończeniu testu wątek nadal jest jedynym pisarzem.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    faktura_id = _zasiej_fakture_bez_ksiag(conn)

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)

    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)
    ekran._tabela.selectRow(0)

    # Klik zleca `_POL_DOKONCZ`, a jego odpowiedź woła `self.odswiez` (lista
    # i próby KSeF). Czekamy na komplet tych trzech zleceń, nie na pierwszy
    # sygnał, bo inaczej odpowiedź odświeżenia wpadłaby w kolejne czekanie.
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_DOKONCZ,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_PROBY_KSEF,
        timeout=10000,
    ):
        ekran._przycisk_dokoncz.click()

    # Redundantne odświeżenie (patrz komentarz `_z_dysku` niżej) — ten sam
    # kształt wyścigu co `_odswiez_i_poczekaj` wyżej, więc ta sama naprawa:
    # czekamy na OBA identyfikatory, nie na pierwszy z brzegu sygnał.
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    # Scena nie ma pliku XML, więc PDF nie powstaje i odświeżenie zostawia braki. Braki po zatwierdzeniu
    # (commit 0a093cc0f) pokazują wtedy „PDF albo eksport do dokończenia” zamiast pustego pola. Zapisy KPiR
    # i rejestru VAT niżej dowodzą, że księgowanie się domknęło.
    assert ekran._model.wiersz(0).braki_ksiegowania == "PDF albo eksport do dokończenia"

    # `_z_dysku`, NIE `conn` z góry: kliknięcie wyżej zleca `_POL_DOKONCZ`,
    # którego handler sam woła `self.odswiez` (kolejne dwa zadania —
    # `_POL_LISTA`, `_POL_PROBY_KSEF`), a `ekran.odswiez` tuż nad tym
    # komentarzem zleca je JESZCZE RAZ — więc w kolejce wątku bazy mogą
    # naraz leżeć DWIE generacje tych samych dwóch identyfikatorów.
    # `_odswiez_i_poczekaj` wyżej gwarantuje tylko, że OBA identyfikatory
    # wróciły PRZYNAJMNIEJ RAZ (stąd bezpieczny odczyt `ekran._model`
    # dwie linie wyżej) — nie że WSZYSTKIE cztery zlecenia się skończyły,
    # więc `watek.conn` może być jeszcze zajęty. Patrz też docstring
    # `_z_dysku`.
    def _odczyt(c):
        c.row_factory = sqlite3.Row
        wpis = c.execute(
            "SELECT * FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' "
            "AND zrodlo_id = ?",
            (faktura_id,),
        ).fetchone()
        rejestr = c.execute(
            "SELECT * FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
            (faktura_id,),
        ).fetchone()
        return wpis, rejestr

    wpis, rejestr = _z_dysku(sciezka_bazy, _odczyt)
    assert wpis is not None
    assert wpis["kol3_nr_ksef"] == _KSEF_NUMBER
    assert wpis["kol11_razem_przychod"] == "1000.00"
    assert rejestr is not None

# ---: stan 3 (pusta ewidencja) ---
#
# NIE wymienia `faktury_sprzedaz.py`
# wśród ekranów zależnych od sieci (`_POL_LISTA`/`_POL_DOKONCZ`/
# `_POL_PROBY_KSEF` są tu odczytami/zapisami WYŁĄCZNIE lokalnej bazy —
# `test_przycisk_dokancza_ksiegowanie_bez_dotykania_ksef` wyżej to
# dowodzi wprost dla `_POL_DOKONCZ`, `uslugi_ksef.otwarte_proby` dla
# `_POL_PROBY_KSEF` jest czystym odczytem bazy). Wysyłka (KSeF) idzie
# przez `KreatorFakturyDialog`, osobny moduł z WŁASNĄ rejestracją błędu
# (`_POL_WYSTAW` w `gui/kreator_faktury.py`) — stan 6 tego ekranu, jako
# takiego, nie da się dziś wywołać, bo żaden jego adapter nie dotyka
# sieci. Stan 3 (pusta ewidencja) da się i wymaga pokrycia niezależnie.

def test_lista_pusta_pokazuje_zdanie_nie_pusta_tabele(qtbot, watek_gotowy, pomost_zadan):
    """Dowód od strony właściciela czyta ZDANIE widoczne w widoku, nie
    liczbę wierszy — ten sam wzorzec co `test_gui_dokumenty.py::
    test_panele_lezace_i_duplikaty_puste_pokazuja_zdanie_nie_pusta_tabele`."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)

    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    assert ekran._model.rowCount() == 0
    assert ekran._pusty_stan.isVisibleTo(ekran)
    assert not ekran._tabela.isVisibleTo(ekran)
    tekst = ekran._pusty_stan.naglowek()
    assert tekst != ""
    assert "brak" in tekst.lower()
    assert "2026" in tekst

def test_lista_niepusta_nie_pokazuje_zdania_pustej_ewidencji(
    qtbot, watek_gotowy, pomost_zadan
):
    cfg, watek = watek_gotowy
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    _zasiej_fakture_bez_ksiag(conn)

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)

    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    assert ekran._model.rowCount() == 1
    assert not ekran._pusty_stan.isVisibleTo(ekran)
    assert ekran._tabela.isVisibleTo(ekran)

def test_podmiot_zmieniony_czysci_etykiete_pusto(qtbot, watek_gotowy):
    """Pułapka nazwana wprost w zadaniu: `_podmiot_zmieniony` MUSI
    czyścić zdanie stanu 3 wprost — inaczej ekran nowego podmiotu przez
    chwilę twierdziłby "sprawdzone, puste" o fakturach, których jeszcze
    nie miał jak sprawdzić dla TEGO podmiotu.

    stan wyjściowy przez `_pokaz_pusto_lub_nie` —
    METODĘ, którą realny przepływ produkcyjny naprawdę woła (patrz
    `_wynik_gotowy`), nie przez `_pokazano_pusty_stan(True)`, prywatny
    pomocnik niższego poziomu, który pomija `PustyStan.ustaw` i
    nigdy nie jest wołany wprost z żadnej ścieżki produkcyjnej. Ten sam
    wzorzec co bliźniaczy test w `test_gui_faktury_zakup.py`
    (`ekran._pokaz_pusto_lub_nie`)."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran._pokaz_pusto_lub_nie(())

    ekran._podmiot_zmieniony("9999999999")

    assert not ekran._pusty_stan.isVisibleTo(ekran)
    assert ekran._tabela.isVisibleTo(ekran)

# --- Stan 6 w kreatorze: KSeF nie odpowiada w trakcie WYSYŁKI ---
#
# Najwyższa stawka . `httpx.TransportError` na wysyłce NIE znaczy
# "nic się nie stało": `faktury/wystaw.py` otwiera próbę (`otworz_probe`)
# PRZED uwierzytelnieniem i wysyłką, a w `except` zapisuje treść błędu i
# zostawia próbę OTWARTĄ — bo zerwane połączenie wygląda po stronie klienta
# tak samo niezależnie od tego, co zdążył zrobić serwer. Komunikat, który
# powiedziałby "faktura nie została wysłana", byłby zaproszeniem do
# wystawienia duplikatu w rejestrze urzędowym.

def _klient_zrywajacy_polaczenie() -> httpx.Client:
    """Klient rzucający `ConnectError` na KAŻDE żądanie.

    Biała lista VAT (`kontrahenci.bialalista.sprawdz`, krok 3 orkiestracji)
    idzie tym samym klientem, ale łapie `httpx.HTTPError` u siebie i zwraca
    wynik z polem `blad` zamiast rzucać — więc wyjątek, który dolatuje do
    kreatora, pochodzi z odcinka PO `otworz_probe`."""

    def _handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Połączenie odrzucone")

    return httpx.Client(transport=httpx.MockTransport(_handler))

def _lacze_pada_po_zalogowaniu(monkeypatch) -> None:
    """Logowanie do KSeF przechodzi, a zrywa się dopiero wysyłka: wtedy próba jest już otwarta."""
    from eliczydlo.faktury import wystaw as faktury_wystaw

    def _zerwane(*_args, **_kwargs):
        raise httpx.ConnectError("Połączenie odrzucone")

    monkeypatch.setattr(faktury_wystaw.ksef_auth, "uwierzytelnij", lambda *_a, **_k: None)
    monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_zerwane))


def _wypelnij_kreator(dialog: KreatorFakturyDialog) -> None:
    dialog._pole_nip.setText(_NABYWCA_NIP)
    dialog._pole_nazwa.setText("Gmina Testowa")
    dialog._pole_adres_l1.setText("ul. Urzędowa 5")
    dialog._pole_adres_l2.setText("00-002 Testowo")
    dialog._pole_miejsce.setText("Warszawa")
    dialog._pole_sprzedawca_adres_l1.setText("ul. Testowa 1")
    dialog._pole_sprzedawca_adres_l2.setText("00-001 Warszawa")
    dialog._combo_tryb_vat.setCurrentText("zwolniony_113")
    dialog._combo_jst.setCurrentText("nie")
    dialog._combo_gv.setCurrentText("nie")
    _wypelnij_pierwsza_pozycje(dialog, "Usługa programistyczna", "1000,00")

def test_wysylka_bez_lacza_nie_twierdzi_ze_faktura_nie_poszla(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Zdanie stanu 6 ma mówić, czego NIE WIADOMO, i
    ODRADZAĆ ponowne wystawienie — a nie zapewniać, że nic się nie stało."""
    _lacze_pada_po_zalogowaniu(monkeypatch)
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )

    with _klient_zrywajacy_polaczenie() as klient:
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
            dialog = KreatorFakturyDialog(
                cfg, watek, stan, 2026, http_klient_testowy=klient
            )
            qtbot.addWidget(dialog)
        _wypelnij_kreator(dialog)

        with qtbot.waitSignal(
            pomost_zadan.blad,
            timeout=15000,
            check_params_cb=lambda id_p, _w: id_p == kreator_modul._POL_WYSTAW,
        ):
            dialog._przycisk_wystaw.click()

    tekst = dialog._etykieta_siec.text()
    assert dialog._siec_niedostepna is True
    assert "NIE WIADOMO" in tekst, "Zdanie musi nazwać niewiedzę wprost."
    assert "Przerwane wysyłki" in tekst, "Musi odesłać do ścieżki, która to rozstrzyga."
    # Zakaz zdania, które zaprasza do duplikatu w rejestrze urzędowym.
    assert "nie została wysłana" not in tekst
    assert "nie doszła" not in tekst

    # Stan 6 nie otwiera okna błędu — przesłoniłoby formularz, którego treść
    # jest jedynym zapisem tego, co właściciel wpisał.
    assert len(zapadka_okien_bledu) == 0
    assert dialog._przycisk_wystaw.isEnabled() is False, (
        "Ponowienie wysyłki bez rozstrzygnięcia otwartej próby grozi duplikatem."
    )
    # Dialog NIE zamyka się sam — formularz zostaje widoczny (stan 6:
    # dane lokalne zostają).
    assert dialog.isVisible() or not dialog.result()

def test_wysylka_bez_lacza_zostawia_probe_otwarta_w_bazie(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Zdanie stanu 6 twierdzi, że próba została OTWARTA. To twierdzenie
    musi być sprawdzone w bazie, a nie przyjęte na słowo — inaczej ekran
    odsyłałby właściciela do „Przerwanych wysyłek", w których nic by nie
    było."""
    sciezka_bazy = tmp_path / "test.db"
    _lacze_pada_po_zalogowaniu(monkeypatch)
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )

    with _klient_zrywajacy_polaczenie() as klient:
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
            dialog = KreatorFakturyDialog(
                cfg, watek, stan, 2026, http_klient_testowy=klient
            )
            qtbot.addWidget(dialog)
        _wypelnij_kreator(dialog)
        with qtbot.waitSignal(
            pomost_zadan.blad,
            timeout=15000,
            check_params_cb=lambda id_p, _w: id_p == kreator_modul._POL_WYSTAW,
        ):
            dialog._przycisk_wystaw.click()

    def _odczyt(c):
        c.row_factory = sqlite3.Row
        return c.execute(
            "SELECT * FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL"
        ).fetchall()

    otwarte = _z_dysku(sciezka_bazy, _odczyt)
    assert len(otwarte) == 1, (
        "Ekran obiecuje otwartą próbę do rozstrzygnięcia — musi ona naprawdę istnieć."
    )

def test_sprawdzenie_nip_idzie_na_dzien_sprzedazy(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """E068: status nabywcy liczy się na dzień sprzedaży (art. 21 ust. 1 pkt 1 i 2 ustawy o VAT). „Sprawdź NIP”
    pyta wykaz o dzień z pola „Data sprzedaży” (wczoraj), a nie o dzisiaj. Przed poprawką zawsze szło
    `date.today()`, więc wczorajszy status nigdy nie trafiał pod swój dzień i wystawienie kasowe go nie widziało."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    wczoraj = date.today() - timedelta(days=1)
    wywolane_dni: list[date] = []
    oryginal = polecenia.sprawdz_kontrahenta

    def _sprawdz_zapamietujac_dzien(cfg_, conn, nip, na_dzien, *, kontekst, client=None):
        wywolane_dni.append(na_dzien)
        return oryginal(cfg_, conn, nip, na_dzien, kontekst=kontekst, client=client)

    monkeypatch.setattr(polecenia, "sprawdz_kontrahenta", _sprawdz_zapamietujac_dzien)
    with _klient_zrywajacy_polaczenie() as klient:
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
            dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._pole_nip.setText(_NABYWCA_NIP)
        dialog._data_sprzedazy.setDate(QDate(wczoraj.year, wczoraj.month, wczoraj.day))
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SPRAWDZ_NIP):
            dialog._przycisk_sprawdz_nip.click()

    assert wywolane_dni == [wczoraj]


def test_data_sprzedazy_w_przyszlosci_nie_pyta_wykazu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """E068: wykaz nie podaje stanu na dzień przyszły, więc „Sprawdź NIP” go nie pyta i nie zapisuje statusu pod
    datą, której jeszcze nie ma. Komunikat mówi, w którym dniu sprawdzić."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    jutro = date.today() + timedelta(days=1)
    wywolania: list[object] = []
    monkeypatch.setattr(polecenia, "sprawdz_kontrahenta", lambda *a, **k: wywolania.append(a))
    with _klient_zrywajacy_polaczenie() as klient:
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
            dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._pole_nip.setText(_NABYWCA_NIP)
        dialog._data_sprzedazy.setDate(QDate(jutro.year, jutro.month, jutro.day))
        dialog._przycisk_sprawdz_nip.click()

    assert wywolania == []
    assert jutro.isoformat() in dialog._etykieta_weryfikacji.text()


def test_awaria_bialej_listy_nie_blokuje_wystawienia(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Druga, ŁAGODNIEJSZA ścieżka sieciowa kreatora. Biała lista jest
    sprawdzeniem pomocniczym — jej niedostępność wpisuje zdanie do
    `_etykieta_weryfikacji` i NIE blokuje wystawienia.

    Awaria przychodzi tu WYNIKIEM, nie wyjątkiem (`bialalista.sprawdz`
    łapie `httpx.HTTPError` i zwraca `WynikWeryfikacji` z polem `blad`),
    a `znaleziony` jest wtedy `False` — czyli DO TEJ PORY zerwane łącze
    wypisywało „Kontrahent NIEZNALEZIONY na białej liście VAT". To
    twierdzenie o kontrahencie, którego nikt nie sprawdził."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")

    with _klient_zrywajacy_polaczenie() as klient:
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
            dialog = KreatorFakturyDialog(
                cfg, watek, stan, 2026, http_klient_testowy=klient
            )
            qtbot.addWidget(dialog)
        dialog._pole_nip.setText(_NABYWCA_NIP)

        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SPRAWDZ_NIP):
            dialog._przycisk_sprawdz_nip.click()

    tekst = dialog._etykieta_weryfikacji.text()
    assert "NIESPRAWDZONY" in tekst
    assert "NIEZNALEZIONY" not in tekst, (
        "Brak odpowiedzi wykazu nie jest odpowiedzią odmowną o kontrahencie."
    )
    assert "nieznaleziony" in tekst.lower(), "Musi nazwać różnicę wprost."
    assert len(zapadka_okien_bledu) == 0, "Awaria pomocniczego sprawdzenia nie otwiera okna."
    assert dialog._przycisk_wystaw.isEnabled() is True, (
        "Biała lista jest wygodą, nie warunkiem wystawienia — nie wolno jej blokować."
    )
    assert dialog._siec_niedostepna is False, (
        "Awaria białej listy to INNA usługa niż KSeF — nie wolno jej wpisywać w stan 6 wysyłki."
    )

def _wykaz_z_nazwa_wedlug_nip(monkeypatch) -> None:
    """Biała lista z nazwą zależną od NIP-u, żeby było widać, którą odpowiedź kreator wstawił."""
    from eliczydlo.kontrahenci import bialalista as bialalista_modul
    from eliczydlo.kontrahenci.bialalista import WynikWeryfikacji

    nazwy = {_NABYWCA_NIP: "Alfa sp. z o.o.", _NIP_DRUGI: "Beta sp. z o.o."}

    def _sprawdz(nip, *_args, **_kwargs):
        return WynikWeryfikacji(
            nip=nip,
            data_sprawdzenia=date(2026, 8, 25),
            znaleziony=True,
            status_vat="Czynny",
            nazwa=nazwy[nip],
            adres=f"ul. {nazwy[nip]}, 00-001 Testowo",
            rachunki=(),
            request_id="MOCK-BL-REQUEST",
            request_datetime="2026-08-25T09:00:00",
        )

    monkeypatch.setattr(bialalista_modul, "sprawdz", _sprawdz)

def test_zmiana_nip_kasuje_nazwe_i_adres_z_wykazu_i_sprawdzenie_nowego_wstawia_swoje(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Nazwa i adres wstawione z wykazu dla poprzedniego NIP-u znikają po zmianie NIP-u, a sprawdzenie
    nowego NIP-u wstawia dane nowego kontrahenta."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    _wykaz_z_nazwa_wedlug_nip(monkeypatch)

    with _klient_zrywajacy_polaczenie() as klient:
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
            dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._pole_nip.setText(_NABYWCA_NIP)
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SPRAWDZ_NIP):
            dialog._przycisk_sprawdz_nip.click()
        assert dialog._pole_nazwa.text() == "Alfa sp. z o.o."

        dialog._pole_nip.setText(_NIP_DRUGI)
        assert dialog._pole_nazwa.text() == ""
        assert dialog._pole_adres_l1.text() == ""

        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SPRAWDZ_NIP):
            dialog._przycisk_sprawdz_nip.click()

    assert dialog._pole_nazwa.text() == "Beta sp. z o.o."
    assert dialog._pole_adres_l1.text() == "ul. Beta sp. z o.o., 00-001 Testowo"

def test_spozniona_odpowiedz_dla_starego_nip_niczego_nie_wstawia(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Odpowiedź wykazu dla NIP-u, który w polu został już zmieniony, nie wypełnia nazwy, adresu ani etykiety.
    Zmiana pola następuje, zanim wynik zostanie przetworzony w pętli zdarzeń."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    _wykaz_z_nazwa_wedlug_nip(monkeypatch)

    with _klient_zrywajacy_polaczenie() as klient:
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
            dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._pole_nip.setText(_NABYWCA_NIP)
        with qtbot.waitSignal(
            pomost_zadan.wynik_gotowy,
            timeout=15000,
            check_params_cb=lambda id_p, _w: id_p == kreator_modul._POL_SPRAWDZ_NIP,
        ):
            dialog._przycisk_sprawdz_nip.click()
            dialog._pole_nip.setText(_NIP_DRUGI)

    assert dialog._pole_nip.text() == _NIP_DRUGI
    assert dialog._pole_nazwa.text() == ""
    assert dialog._pole_adres_l1.text() == ""
    assert "Alfa" not in dialog._etykieta_weryfikacji.text()

def test_odpiecie_szkicu_nie_nadpisuje_nabywcy_wpisanego_w_formularzu(qtbot, watek_gotowy, pomost_zadan):
    """Po odpięciu szkicu od zastępowanej faktury formularz zostaje z tym, co człowiek w nim wpisał: ponowny odczyt
    szkicu nie może przywrócić nabywcy ze szkicu."""
    cfg, watek = watek_gotowy
    conn = watek.conn
    conn.row_factory = sqlite3.Row

    odrzucona = numeracja.zarezerwuj_numer(conn, 2026)
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'odrzucona', nabywca_nazwa = 'Stara sp. z o.o.' WHERE id = ?",
        (odrzucona.id,),
    )
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_nazwa = 'Stara sp. z o.o.', nabywca_nip = ?, "
        "tryb_vat = 'zwolniony_113', brutto = '1000.00', status = 'robocza', zastepuje_fakture_id = ? "
        "WHERE id = ?",
        (_NABYWCA_NIP, odrzucona.id, szkic.id),
    )
    conn.commit()

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026)
        qtbot.addWidget(dialog)
    assert dialog._przycisk_odepnij.isHidden() is False

    dialog._pole_nazwa.setText("Nowa sp. z o.o.")
    dialog._pokaz_odpiecie(SimpleNamespace(szkic_numer=szkic.numer, odpieta_od_numeru=odrzucona.numer))
    # Dawny kod czytał szkic ponownie w tle; odczyt wraca sygnałem, więc czekamy, zanim sprawdzimy pole.
    qtbot.wait(300)

    assert dialog._pole_nazwa.text() == "Nowa sp. z o.o."
    assert dialog._przycisk_odepnij.isHidden() is True
    # Baner nie traci ostrzeżeń o polach do ponownego wpisania ani o znacznikach „Zał. 15”; zdanie o zastępowaniu znika.
    baner = dialog._banner_wznowienie.text()
    assert "Zał. 15" in baner and "GTU i TP" in baner
    assert "zastępuje fakturę" not in baner

def test_zmiana_nip_nie_rusza_nazwy_wpisanej_recznie(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Czego nie robić: nazwa poprawiona ręcznie przetrwa zmianę NIP-u. Z wykazu znika tylko to, czego człowiek nie ruszył."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    _wykaz_z_nazwa_wedlug_nip(monkeypatch)

    with _klient_zrywajacy_polaczenie() as klient:
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
            dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        dialog._pole_nip.setText(_NABYWCA_NIP)
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SPRAWDZ_NIP):
            dialog._przycisk_sprawdz_nip.click()
        dialog._pole_nazwa.setText("Ręcznie wpisana sp.")

        dialog._pole_nip.setText(_NIP_DRUGI)

    assert dialog._pole_nazwa.text() == "Ręcznie wpisana sp."
    assert dialog._pole_adres_l1.text() == ""
    assert "jeszcze niesprawdzony" in dialog._etykieta_weryfikacji.text()

def _szkic_z_nabywca_w_formularzu(qtbot, watek_gotowy, pomost_zadan) -> KreatorFakturyDialog:
    """Kreator wznowiony ze szkicu dla NIP-u `_NABYWCA_NIP`, z nazwą i adresem szkicu."""
    cfg, watek = watek_gotowy
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_nazwa = 'Szkic sp. z o.o.', nabywca_nip = ?, "
        "nabywca_adres = 'ul. Szkicowa 3, 00-003 Szkicowo', tryb_vat = 'zwolniony_113', brutto = '1000.00', "
        "status = 'robocza' WHERE id = ?",
        (_NABYWCA_NIP, szkic.id),
    )
    conn.commit()
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026)
        qtbot.addWidget(dialog)
    return dialog

def test_zmiana_nip_przy_wznowionym_szkicu_ostrzega_ze_nabywca_jest_ze_szkicu(qtbot, watek_gotowy, pomost_zadan):
    """Nazwa i adres nadal pochodzą ze szkicu, a NIP w formularzu jest inny: etykieta ostrzega, pola zostają.
    Wrócenie NIP-u szkicu zdejmuje ostrzeżenie."""
    dialog = _szkic_z_nabywca_w_formularzu(qtbot, watek_gotowy, pomost_zadan)
    ostrzezenie = f"Nazwa i adres pochodzą ze szkicu dla NIP {_NABYWCA_NIP}, sprawdź je"

    dialog._pole_nip.setText(_NIP_DRUGI)

    assert ostrzezenie in dialog._etykieta_weryfikacji.text()
    assert dialog._pole_nazwa.text() == "Szkic sp. z o.o."
    # Szkic bez pliku XML: cały adres (sklejony w bazie) idzie do linii 1, linia 2 zostaje pusta.
    assert dialog._pole_adres_l1.text() == "ul. Szkicowa 3, 00-003 Szkicowo"

    dialog._pole_nip.setText(_NABYWCA_NIP)

    assert ostrzezenie not in dialog._etykieta_weryfikacji.text()

def test_sprawdzenie_innego_nip_przy_wznowionym_szkicu_nadal_ostrzega(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Wynik wykazu dla nowego NIP-u wpisuje swoją etykietę, ale nie zdejmuje ostrzeżenia: nazwa dalej jest ze szkicu."""
    _wykaz_z_nazwa_wedlug_nip(monkeypatch)
    dialog = _szkic_z_nabywca_w_formularzu(qtbot, watek_gotowy, pomost_zadan)
    dialog._pole_nip.setText(_NIP_DRUGI)
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SPRAWDZ_NIP):
        dialog._przycisk_sprawdz_nip.click()

    tekst = dialog._etykieta_weryfikacji.text()
    assert "Znaleziono: Beta sp. z o.o." in tekst
    assert f"Nazwa i adres pochodzą ze szkicu dla NIP {_NABYWCA_NIP}, sprawdź je" in tekst
    assert dialog._pole_nazwa.text() == "Szkic sp. z o.o."

# --- Stan 1 (Ładowanie) na ekranie Faktury sprzedaży ---

def test_ekran_jest_zajety_w_trakcie_odswiezania(qtbot, watek_gotowy, pomost_zadan):
    """Bez stanu zajętości ekranu w
    trakcie odczytu przyciski zostawały klikalne, a tabela wyglądała jak
    zaktualizowana — stan 1 był nieodróżnialny od stanu 2 sprzed
    odświeżenia. `odswiez` zleca DWA zadania, więc zajętość ma zejść
    dopiero po komplecie."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran.odswiez()
    assert ekran._zajety is True
    assert ekran._przycisk_nowa.isEnabled() is False
    assert ekran._przycisk_odswiez.isEnabled() is False

    with pomost_zadan.czekaj_na(
        qtbot,
        "faktury_sprzedazy_lista",
        "faktury_sprzedazy_otwarte_proby_ksef",
    ):
        pass

    assert ekran._zajety is False
    assert ekran._przycisk_nowa.isEnabled() is True
    assert ekran._przycisk_odswiez.isEnabled() is True

def test_zajetosc_schodzi_dopiero_po_obu_zleceniach(qtbot, watek_gotowy, pomost_zadan):
    """Zapadka na najłatwiejszy do popełnienia błąd tej naprawy: zdjęcie
    zajętości na PIERWSZEJ odpowiedzi. `odswiez` zleca dwa niezależne
    zadania, więc stan musi być licznikiem, nie wartością logiczną.

    Sprawdzane WPROST na mechanizmie (`_zlecenie_wrocilo`), a nie przez
    wyścig z pętlą zdarzeń: obie odpowiedzi potrafią wrócić w tym samym
    obrocie pętli, więc test oparty na „poczekaj na pierwszy sygnał"
    mierzyłby szybkość maszyny, nie kontrakt (zmierzone — przechodził i
    dla licznika, i dla zwykłej flagi)."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran.odswiez()
    assert ekran._zlecenia_w_locie == 2
    assert ekran._zajety is True

    ekran._zlecenie_wrocilo()
    assert ekran._zlecenia_w_locie == 1
    assert ekran._zajety is True, "Jedno zadanie jeszcze biegnie — ekran nie jest gotowy."

    ekran._zlecenie_wrocilo()
    assert ekran._zlecenia_w_locie == 0
    assert ekran._zajety is False

    # Nie schodzi poniżej zera — zaległa odpowiedź po wyzerowaniu licznika
    # przez `_podmiot_zmieniony` nie może zrobić z niego liczby ujemnej,
    # bo ekran zostałby wtedy zajęty przez kolejne dwa odświeżenia.
    ekran._zlecenie_wrocilo()
    assert ekran._zlecenia_w_locie == 0

    # A pełny bieg przez wątek kończy się zgodnie z tym samym kontraktem.
    with pomost_zadan.czekaj_na(
        qtbot,
        "faktury_sprzedazy_lista",
        "faktury_sprzedazy_otwarte_proby_ksef",
    ):
        ekran.odswiez()
    assert ekran._zajety is False
    assert ekran._zlecenia_w_locie == 0

def test_zmiana_podmiotu_zeruje_zajetosc(qtbot, watek_gotowy, pomost_zadan):
    """Rodzina defektu: odpowiedzi poprzedniego podmiotu nigdy nie
    przejdą przez `przyjmij`, więc nie zmniejszą licznika. Bez jawnego
    zerowania ekran zostawałby zajęty NA ZAWSZE — z „Odśwież" wyłączonym,
    czyli bez możliwości naprawienia tego przez właściciela."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)

    ekran.odswiez()
    assert ekran._zajety is True

    ekran._podmiot_zmieniony("9999999999")

    assert ekran._zlecenia_w_locie == 0
    assert ekran._zajety is False
    assert ekran._przycisk_odswiez.isEnabled() is True

# --- Odmowy funkcji wspólnej w oknie kreatora ---
#
# Przed krokiem 2.0 okno łapało tylko `NieprawidloweDaneError`, więc ilość
# `0` (odmowa `PozycjaFaktury`, zwykły `ValueError`) kończyła się wyjątkiem w
# slocie, a wiersz z ceną i bez nazwy był po cichu pomijany. Teraz oba
# przypadki to okno z odmową PRZED oknem potwierdzenia i przed rezerwacją
# numeru.

def _kreator_do_odmowy(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ostrzezenia: list[tuple[str, str]] = []
    monkeypatch.setattr(
        kreator_modul.QMessageBox,
        "warning",
        lambda parent, tytul, tekst: ostrzezenia.append((tytul, tekst)),
    )

    def _nie_pokazuj(self):
        raise AssertionError("okno potwierdzenia nie może się pojawić przy odmowie")

    monkeypatch.setattr(kreator_modul.PotwierdzenieWysylkiDialog, "exec", _nie_pokazuj)
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026)
        qtbot.addWidget(dialog)
    _wypelnij_kreator(dialog)
    return dialog, watek, ostrzezenia

def test_ilosc_zero_to_okno_odmowy_a_nie_wyjatek_w_slocie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    dialog, watek, ostrzezenia = _kreator_do_odmowy(qtbot, watek_gotowy, pomost_zadan, monkeypatch)
    dialog._tabela_pozycji.item(0, kreator_modul._INDEKS_ILOSC).setText("0")

    dialog._przycisk_wystaw.click()

    assert len(ostrzezenia) == 1
    tytul, tekst = ostrzezenia[0]
    assert tytul == "Nieprawidłowe dane faktury"
    assert "Pozycja 1" in tekst
    assert watek.conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0

def test_wiersz_z_cena_i_bez_nazwy_to_odmowa_nie_ciche_pominiecie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    dialog, watek, ostrzezenia = _kreator_do_odmowy(qtbot, watek_gotowy, pomost_zadan, monkeypatch)
    dialog._dodaj_pozycje()
    dialog._tabela_pozycji.item(1, kreator_modul._INDEKS_CENA).setText("500,00")

    dialog._przycisk_wystaw.click()

    assert len(ostrzezenia) == 1
    assert "Pozycja 2, pole „nazwa”" in ostrzezenia[0][1]


# --- wysyłka faktury e-mailem --------------------------------------------


def test_przycisk_email_zleca_adapter_z_dialogu_i_pokazuje_dowod(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Przycisk „Wyślij e-mailem…" idzie PRAWDZIWĄ drogą okna
    (`EkranFakturySprzedazy` -> `WatekBazy` -> `gui.polecenia
    .wyslij_fakture_email`) — ten sam adapter, co CLI `faktury email`
    i POST `/faktury-sprzedaz/{id}/email`. Sieci tu nie ma: adapter jest
    atrapą, a test dowodzi ZLECENIA (id faktury, odbiorcy, treść) i
    komunikatu z dowodem, nie wysyłki SMTP."""
    cfg, watek = watek_gotowy
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    faktura_id = _zasiej_fakture_bez_ksiag(conn)

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    # Bez zaznaczenia przycisk jest wyłączony — nie wiadomo, czego dotyczy.
    assert ekran._przycisk_email.isEnabled() is False
    ekran._tabela.selectRow(0)
    assert ekran._przycisk_email.isEnabled() is True

    zlecenia: dict[str, object] = {}

    def atrapa(cfg_, conn_, id_faktury, *, kontekst, odbiorcy, tresc=None, klient=None):
        zlecenia["id"] = id_faktury
        zlecenia["odbiorcy"] = odbiorcy
        zlecenia["tresc"] = tresc
        zlecenia["kontekst"] = kontekst
        return WynikWysylkiMaila(
            numer="FV/1/2026", odbiorcy=odbiorcy, zalaczniki=("FV_1_2026.pdf", "FV_1_2026.xml")
        )

    monkeypatch.setattr(polecenia, "wyslij_fakture_email", atrapa)
    monkeypatch.setattr(
        ekran_modul.WyslijFaktureMailaDialog,
        "exec",
        lambda self: QDialog.DialogCode.Accepted,
    )
    monkeypatch.setattr(
        ekran_modul.WyslijFaktureMailaDialog,
        "odbiorcy",
        lambda self: ("nabywca@example.test",),
    )
    monkeypatch.setattr(
        ekran_modul.WyslijFaktureMailaDialog, "tresc", lambda self: "Proszę o potwierdzenie"
    )
    komunikaty = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda *a, **k: komunikaty.append(a) or QMessageBox.StandardButton.Ok,
    )

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=10000):
        ekran._przycisk_email.click()

    assert zlecenia["id"] == faktura_id
    assert zlecenia["odbiorcy"] == ("nabywca@example.test",)
    assert zlecenia["tresc"] == "Proszę o potwierdzenie"
    # wynik wrócił na właściwy podmiot (zapadka `przyjmij`), komunikat pokazał dowód
    assert len(komunikaty) == 1 and "FV/1/2026" in komunikaty[0][2]
    assert ekran._przycisk_email.isEnabled() is True


def test_anulowanie_dialogu_emaila_nie_zleca_niczego(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    _zasiej_fakture_bez_ksiag(conn)

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)
    ekran._tabela.selectRow(0)

    monkeypatch.setattr(
        ekran_modul.WyslijFaktureMailaDialog,
        "exec",
        lambda self: QDialog.DialogCode.Rejected,
    )
    # Odbiorcy są niepuste: wtedy jedyną bramką przed zleceniem jest odpowiedź dialogu (`exec`).
    # Bez niej okno zleciłoby wysyłkę, a pusty adres go nie zatrzymuje.
    monkeypatch.setattr(
        ekran_modul.WyslijFaktureMailaDialog,
        "odbiorcy",
        lambda self: ("nabywca@example.test",),
    )
    zlecenia: list[object] = []
    monkeypatch.setattr(
        polecenia,
        "wyslij_fakture_email",
        lambda *a, **k: zlecenia.append((a, k)),
    )

    ekran._przycisk_email.click()

    # Zlecenie idzie do wątku roboczego, więc sprawdzamy to, co okno ustawia synchronicznie.
    assert zlecenia == []
    assert ekran._zlecenia_w_locie == 0
    assert ekran._zajety is False

def test_anulowanie_dialogu_wezwania_nie_zleca_niczego(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    _zasiej_fakture_do_wezwania(conn, cfg)

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)
    ekran._tabela.selectRow(0)

    monkeypatch.setattr(
        ekran_modul.WezwanieDoZaplatyDialog,
        "exec",
        lambda self: QDialog.DialogCode.Rejected,
    )
    wystawienia: list[object] = []
    monkeypatch.setattr(
        polecenia,
        "wystaw_wezwanie_do_zaplaty",
        lambda *a, **k: wystawienia.append((a, k)),
    )

    with pomost_zadan.czekaj_na(qtbot, "faktury_sprzedazy_wezwanie_przygotuj"):
        ekran._przycisk_wezwanie.click()

    # Zlecenie wystawienia idzie przez `_kontekst.wyslij` i od razu podbija licznik zleceń w locie, a anulowanie
    # wraca PRZED tym (`_pokaz_wezwanie`). Sprawdzamy stan ekranu po powrocie handlera, a nie zaraz po sygnale
    # przygotowania, bo wtedy wątek wystawienia może jeszcze nie wystartować. Bez bramki anulowania licznik jest 1.
    assert wystawienia == []
    assert ekran._zlecenia_w_locie == 0
    assert ekran._zajety is False
    assert not (cfg.sciezka("biezace") / "2026" / "wezwania").exists()


def test_wezwanie_z_okna_zapisuje_pdf_i_wpis_dziennika(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    conn = watek.conn
    conn.row_factory = sqlite3.Row
    _zasiej_fakture_do_wezwania(conn, cfg)

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)
    ekran._tabela.selectRow(0)

    zaznaczenie_przy_exec: list[object] = []

    def _exec_zapamietaj_zaznaczenie(self):
        # Diagnostyka: czy zaznaczenie przeżyło do otwarcia dialogu.
        zaznaczenie_przy_exec.append(ekran._zaznaczony_wiersz())
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(
        ekran_modul.WezwanieDoZaplatyDialog,
        "exec",
        _exec_zapamietaj_zaznaczenie,
    )
    monkeypatch.setattr(
        ekran_modul.WezwanieDoZaplatyDialog,
        "wartosci",
        lambda self: {
            "na_dzien": date(2026, 7, 19),
            "z_rekompensata": True,
            "kurs_tekst": "4,2963",
            "tabela": "124/A/NBP/2026",
            "data_kursu_tekst": "2026-06-30",
            "termin_dni": 7,
            "zalozenia_potwierdzone": True,
        },
    )
    komunikaty: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox,
        "information",
        lambda parent, tytul, tekst: komunikaty.append((tytul, tekst)),
    )

    bledy_watku: list[object] = []
    pomost_zadan.blad.connect(lambda id_zadania, wyjatek: bledy_watku.append((id_zadania, wyjatek)))
    try:
        with pomost_zadan.czekaj_na(qtbot, "faktury_sprzedazy_wezwanie_wystaw"):
            ekran._przycisk_wezwanie.click()
    except Exception as blad:
        raise AssertionError(
            "DIAG wezwanie: exec=%s zaznaczenie=%r bledy_watku=%r blad=%s"
            % (bool(zaznaczenie_przy_exec), zaznaczenie_przy_exec[:1], bledy_watku, blad)
        ) from blad
    assert zaznaczenie_przy_exec[0] is not None

    katalog = cfg.sciezka("biezace") / "2026" / "wezwania"
    # Dokument nosi dzień wystawienia (dziś), nie dzień naliczenia odsetek.
    pliki = list(katalog.glob(f"*wezwanie-{date.today().isoformat()}.pdf"))
    assert len(pliki) == 1
    assert pliki[0].read_bytes().startswith(b"%PDF-")
    assert len(komunikaty) == 1
    assert "wezwanie_wystawiono" in komunikaty[0][1]
    wpisy = conn.execute(
        "SELECT id FROM dziennik_zdarzen WHERE operacja = 'wezwanie_wystawiono'"
    ).fetchall()
    assert len(wpisy) == 1
    assert ekran._przycisk_wezwanie.isEnabled() is True


def _propozycja_wezwania() -> PropozycjaWezwania:
    odsetki = faktury_wezwanie.odsetki_handlowe(
        Decimal("1000.00"), date(2026, 6, 29), date(2026, 7, 19)
    )
    return PropozycjaWezwania(
        faktura_id=1,
        numer="FV/1/2026",
        nabywca_nazwa="Gmina Testowa",
        nabywca_nip=_NABYWCA_NIP,
        zaleglosc=Decimal("1000.00"),
        termin_platnosci=date(2026, 6, 29),
        na_dzien=date(2026, 7, 19),
        odsetki=odsetki,
        rekompensata_euro=Decimal("40"),
        rekompensata_prog="wartość świadczenia nie przekracza 5 000 zł",
        dzien_pobrania_kursu=date(2026, 6, 1),
        dzien_publikacji_kursu=date(2026, 5, 29),
        rachunek="PL61109010140000071219812874",
        rachunek_bank=None,
    )


def test_dialog_wezwania_nie_przyjmuje_bez_potwierdzenia_zalozen(qtbot, watek_gotowy):
    """Bez potwierdzenia założeń okno nie zamyka się
    akceptacją, a komunikat mówi, czego brakuje."""
    cfg, watek = watek_gotowy
    dialog = WezwanieDoZaplatyDialog(cfg, watek, _propozycja_wezwania())
    qtbot.addWidget(dialog)

    dialog._zatwierdz()

    assert dialog.result() != int(QDialog.DialogCode.Accepted)
    assert "potwierdzenia założeń" in dialog._etykieta_nbp.text()

    dialog._zalozenia.setChecked(True)
    dialog._zatwierdz()

    assert dialog.result() == int(QDialog.DialogCode.Accepted)
    assert dialog.wartosci()["zalozenia_potwierdzone"] is True


def test_dialog_wezwania_wymaga_dnia_publikacji_i_przekazuje_kurs(qtbot, watek_gotowy):
    """Rekompensata bez dnia publikacji tabeli to
    odmowa okna. Zatwierdzone pola (kurs, tabela, dzień) idą do wystawienia
    bez zmian."""
    cfg, watek = watek_gotowy
    dialog = WezwanieDoZaplatyDialog(cfg, watek, _propozycja_wezwania())
    qtbot.addWidget(dialog)
    dialog._zalozenia.setChecked(True)
    dialog._rekompensata.setChecked(True)
    dialog._kurs.setText("4,2322")
    dialog._tabela.setText("103/A/NBP/2026")

    dialog._zatwierdz()

    assert dialog.result() != int(QDialog.DialogCode.Accepted)
    assert "dnia publikacji" in dialog._etykieta_nbp.text()

    dialog._data_kursu.setDate(QDate(2026, 5, 29))
    dialog._zatwierdz()

    assert dialog.result() == int(QDialog.DialogCode.Accepted)
    wartosci = dialog.wartosci()
    assert wartosci["z_rekompensata"] is True
    assert wartosci["kurs_tekst"] == "4,2322"
    assert wartosci["tabela"] == "103/A/NBP/2026"
    assert wartosci["data_kursu_tekst"] == "2026-05-29"


# --- Adnotacje kreatora: pośrednik WDT i „nabywca rozlicza podatek” (np I) ---
#
# Okno tylko zbiera wybory człowieka i podaje je do formularza. Brak wyboru
# przy WDT albo np I ma być odmową PRZED oknem potwierdzenia i przed adapterem,
# czyli przed rezerwacją numeru faktury. Adapter dostaje gotowe dane, więc test
# podstawia go atrapą: buduje `zbuduj_dane` (czysta funkcja, bez numeru z bazy)
# i kończy błędem domenowym, żeby nic nie poszło do KSeF.

_NABYWCA_UE_NIP = "123456789"


def _kreator_zagraniczny(qtbot, pomost_zadan, watek, cfg, klient) -> KreatorFakturyDialog:
    """Kreator z nabywcą z UE i fakturą w EUR. Kursy wpisane ręcznie, bo okno
    przyjmuje je z pól, a nie z NBP; daty odpowiadają kursom (publikacja 24.08,
    wystawienie 25.08), tak jak w testach formularza."""
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=klient)
        qtbot.addWidget(dialog)
    _wypelnij_kreator(dialog)
    dialog._pole_nip.setText(_NABYWCA_UE_NIP)
    dialog._pole_kraj_nabywcy.setText("DE")
    dialog._combo_rodzaj_id.setCurrentText("vat_ue")
    dialog._pole_waluta.setText("EUR")
    # Faktura w walucie obcej wymaga trybu VAT (domena odmawia zwolnienia z art. 113); domyślny tryb kreatora to zwolnienie.
    dialog._combo_tryb_vat.setCurrentText("vat")
    dialog._pole_kurs_vat.setText("4,2500")
    dialog._pole_tabela_vat.setText("171/A/NBP/2026")
    dialog._pole_data_kursu_vat.setText("2026-08-24")
    dialog._pole_kurs_pit.setText("4,2600")
    dialog._pole_tabela_pit.setText("172/A/NBP/2026")
    dialog._pole_data_kursu_pit.setText("2026-08-24")
    dialog._data_wystawienia.setDate(QDate(2026, 8, 25))
    dialog._data_sprzedazy.setDate(QDate(2026, 8, 25))
    return dialog


def _ustaw_stawke_pierwszej_pozycji(dialog: KreatorFakturyDialog, stawka: str) -> None:
    dialog._tabela_pozycji.cellWidget(0, kreator_modul._INDEKS_STAWKA).setCurrentText(stawka)


def _atrapa_adaptera(monkeypatch: pytest.MonkeyPatch) -> list:
    """Zapisuje dane, które adapter zbudowałby z wyborów okna, i kończy błędem
    domenowym. Błąd jest celowy: wątek nie wysyła nic do KSeF."""
    zebrane: list = []

    def atrapa(cfg, conn, zbuduj_dane, **_kwargs):
        zebrane.append(zbuduj_dane("FV/2026/1"))
        raise FakturyError("atrapa adaptera: wystawienie zatrzymane przed KSeF")

    monkeypatch.setattr(polecenia, "wystaw_fakture", atrapa)
    return zebrane


def test_kreator_wdt_bez_posrednika_odmawia_przed_potwierdzeniem_i_numerem(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch, zapadka_okien_bledu
):
    cfg, watek = watek_gotowy
    dialog = _kreator_zagraniczny(qtbot, pomost_zadan, watek, cfg, mock_ksef_client)
    _ustaw_stawke_pierwszej_pozycji(dialog, "0 WDT")
    assert dialog._combo_posrednik.currentText() == ""
    pokazano_potwierdzenie: list[object] = []
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog,
        "exec",
        lambda self: pokazano_potwierdzenie.append(self) or QDialog.DialogCode.Rejected,
    )
    zebrane = _atrapa_adaptera(monkeypatch)

    dialog._przycisk_wystaw.click()

    odmowy = [w for w in zapadka_okien_bledu.statyczne if w.tytul == "Nieprawidłowe dane faktury"]
    assert len(odmowy) == 1
    assert "pośrednik" in odmowy[0].tekst
    assert pokazano_potwierdzenie == []
    assert zebrane == []
    liczba_faktur = _z_dysku(
        cfg.sciezka("baza_danych"),
        lambda conn: conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0],
    )
    assert liczba_faktur == 0


def test_kreator_wdt_z_posrednikiem_przekazuje_flage_i_numer_vat_ue_do_adaptera(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch
):
    cfg, watek = watek_gotowy
    dialog = _kreator_zagraniczny(qtbot, pomost_zadan, watek, cfg, mock_ksef_client)
    _ustaw_stawke_pierwszej_pozycji(dialog, "0 WDT")
    dialog._combo_posrednik.setCurrentText("tak")
    dialog._pole_vat_ue_ostatni.setText("DE987654321")
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    zebrane = _atrapa_adaptera(monkeypatch)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        dialog._przycisk_wystaw.click()

    assert len(zebrane) == 1
    dane = zebrane[0]
    assert dane.vat_ue_posrednik is True
    assert dane.vat_ue_ostatni == "DE987654321"
    assert len(dane.adnotacje_posrednika) == 3


def test_kreator_np_i_bez_wskazania_odmawia_przed_potwierdzeniem(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch, zapadka_okien_bledu
):
    cfg, watek = watek_gotowy
    dialog = _kreator_zagraniczny(qtbot, pomost_zadan, watek, cfg, mock_ksef_client)
    _ustaw_stawke_pierwszej_pozycji(dialog, "np I")
    assert dialog._combo_rozlicza_podatek.currentText() == ""
    pokazano_potwierdzenie: list[object] = []
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog,
        "exec",
        lambda self: pokazano_potwierdzenie.append(self) or QDialog.DialogCode.Rejected,
    )
    zebrane = _atrapa_adaptera(monkeypatch)

    dialog._przycisk_wystaw.click()

    odmowy = [w for w in zapadka_okien_bledu.statyczne if w.tytul == "Nieprawidłowe dane faktury"]
    assert len(odmowy) == 1
    assert "nabywca rozlicza podatek" in odmowy[0].tekst
    assert pokazano_potwierdzenie == [] and zebrane == []


@pytest.mark.parametrize(("wybor", "oczekiwane"), [("tak", True), ("nie", False)])
def test_kreator_np_i_przekazuje_wskazanie_kto_rozlicza_podatek(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch, wybor, oczekiwane
):
    cfg, watek = watek_gotowy
    dialog = _kreator_zagraniczny(qtbot, pomost_zadan, watek, cfg, mock_ksef_client)
    _ustaw_stawke_pierwszej_pozycji(dialog, "np I")
    dialog._combo_rozlicza_podatek.setCurrentText(wybor)
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    zebrane = _atrapa_adaptera(monkeypatch)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        dialog._przycisk_wystaw.click()

    assert len(zebrane) == 1
    assert zebrane[0].nabywca_rozlicza_podatek is oczekiwane


def test_okno_zapisuje_fp_w_rejestrze_i_nie_podwaja_sumy_jpk(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch
):
    """Raport RO z kasy (1230,00 brutto przy 23 %: netto 1000,00, VAT 230,00) i faktura do
    paragonu wystawiona z okna na tę samą sprzedaż (1000,00 netto + 230,00 VAT). Oznaczenie FP
    z pola wyboru musi dojść do faktury i do rejestru VAT, inaczej JPK_V7M liczy sprzedaż
    dwa razy: K_19 = 2000,00 i K_20 = 460,00. Oczekiwane ręcznie: K_19 = 1000,00, K_20 = 230,00."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(kreator_modul.QMessageBox, "information", lambda *a, **k: None)

    conn = watek.conn
    conn.row_factory = sqlite3.Row
    oznacz_podmiot(conn, nip=cfg.firma_nip)
    uslugi_rejestr_vat.zapisz_raport_kasy(
        cfg,
        conn,
        kontekst=Kontekst.nowy(entity_id=cfg.firma_nip, source="cli", reason="test: raport RO przed FP"),
        data_raportu="2026-12-10",
        brutto="1230,00",
        stawka="23",
    )

    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(
            cfg, watek, stan, 2026, http_klient_testowy=mock_ksef_client
        )
        qtbot.addWidget(dialog)
    _wypelnij_kreator(dialog)
    dialog._combo_tryb_vat.setCurrentText("vat")
    dialog._tabela_pozycji.cellWidget(0, kreator_modul._INDEKS_STAWKA).setCurrentText("23")
    dialog._data_wystawienia.setDate(QDate(2026, 12, 10))
    dialog._data_sprzedazy.setDate(QDate(2026, 12, 10))
    dialog._checkbox_fp.setChecked(True)

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=10000):
        dialog._przycisk_wystaw.click()

    fp = conn.execute(
        "SELECT faktura_do_paragonu FROM faktura_sprzedazy WHERE nabywca_nip = ?", (_NABYWCA_NIP,)
    ).fetchone()
    assert fp["faktura_do_paragonu"] == 1
    typy = [r[0] for r in conn.execute("SELECT typ_dokumentu FROM rejestr_vat_sprzedaz")]
    assert typy == ["FP"]
    okres = jpk_dane.zbierz(conn, "2026-12")
    assert okres.k_19 == Decimal("1000.00")
    assert okres.k_20 == Decimal("230.00")


def test_okno_zapisuje_gtu_i_tp_w_rejestrze_vat(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch
):
    """Doradztwo za 1000,00 netto + 230,00 VAT (23 %) z oznaczeniami GTU_12 i TP wpisanymi w oknie. Wiersz
    rejestru VAT ma kod 12 i tp = 1, a sumy JPK liczą K_19 = 1000,00 i K_20 = 230,00 (ręcznie). Przed
    poprawką okno nie miało pól GTU ani TP, więc żadne oznaczenie nie trafiało do rejestru."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(kreator_modul.QMessageBox, "information", lambda *a, **k: None)

    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(
            cfg, watek, stan, 2026, http_klient_testowy=mock_ksef_client
        )
        qtbot.addWidget(dialog)
    _wypelnij_kreator(dialog)
    dialog._combo_tryb_vat.setCurrentText("vat")
    dialog._tabela_pozycji.cellWidget(0, kreator_modul._INDEKS_STAWKA).setCurrentText("23")
    dialog._data_wystawienia.setDate(QDate(2026, 12, 10))
    dialog._data_sprzedazy.setDate(QDate(2026, 12, 10))
    dialog._pole_gtu.setText("12")
    dialog._checkbox_tp.setChecked(True)

    with qtbot.waitSignal(dialog.faktura_wystawiona, timeout=10000):
        dialog._przycisk_wystaw.click()

    conn = watek.conn
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT gtu_12, tp FROM rejestr_vat_sprzedaz").fetchone()
    assert (wiersz["gtu_12"], wiersz["tp"]) == (1, 1)
    okres = jpk_dane.zbierz(conn, "2026-12")
    assert okres.k_19 == Decimal("1000.00")
    assert okres.k_20 == Decimal("230.00")


def test_pole_zwolnienia_sme_bez_wartosci_domyslnej_idzie_do_formularza(qtbot, watek_gotowy, pomost_zadan):
    """Pole „Zwolnienie SME, państwo” startuje puste (program nie zgaduje państwa) i trafia do
    formularza wystawienia dopiero po wpisaniu kraju."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026)
        qtbot.addWidget(dialog)

    assert dialog._pole_zwolnienie_sme.text() == ""
    assert dialog._pola_naglowka()["zwolnienie_sme_kraj"] == ""
    dialog._pole_zwolnienie_sme.setText("DE")
    assert dialog._pola_naglowka()["zwolnienie_sme_kraj"] == "DE"


def test_dialog_potwierdzenia_pokazuje_walute_faktury(qtbot):
    pozycje = (
        PozycjaFaktury(
            nazwa="Usługa", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal("1000.00"), stawka_vat="23"
        ),
    )
    dialog = PotwierdzenieWysylkiDialog(
        "Kontrahent Testowy", _NABYWCA_NIP, podsumuj_pozycje(pozycje, date(2026, 9, 1), nabywca_podatnik=True), "test", waluta="EUR",
        tryb="online",
    )
    qtbot.addWidget(dialog)

    tekst = "\n".join(w.text() for w in dialog.findChildren(QLabel))
    assert "1230,00 EUR" in tekst
    assert "1230,00 zł" not in tekst


def test_blad_logowania_do_ksef_nie_zostawia_otwartej_proby(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Bez zalogowania nic nie wyszło: nie ma próby do rozstrzygnięcia, a wystawienie można ponowić od razu."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    monkeypatch.setattr(
        kreator_modul.PotwierdzenieWysylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    with _klient_zrywajacy_polaczenie() as klient:
        with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
            dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=klient)
            qtbot.addWidget(dialog)
        _wypelnij_kreator(dialog)
        with qtbot.waitSignal(
            pomost_zadan.blad, timeout=15000, check_params_cb=lambda id_p, _w: id_p == kreator_modul._POL_WYSTAW
        ):
            dialog._przycisk_wystaw.click()

    assert dialog._siec_niedostepna is False
    assert _z_dysku(tmp_path / "test.db", lambda c: c.execute("SELECT count(*) FROM proba_wysylki_ksef").fetchone()[0]) == 0


def test_wystawienie_z_pusta_linia_2_adresu_odmawia_przed_numerem(
    qtbot, watek_gotowy, pomost_zadan, mock_ksef_client, monkeypatch
):
    """Linia 2 adresu nabywcy idzie do XML jako `AdresL2` (minLength 1). Pusta linia, np. po wznowieniu szkicu z adresem
    bez przecinka, ma odmówić przed numerem i wysyłką i powiedzieć, co wpisać. Bez tej odmowy faktura trafia do walidacji XSD."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ostrzezenia: list[tuple[str, str]] = []
    monkeypatch.setattr(
        kreator_modul.QMessageBox,
        "warning",
        lambda parent, tytul, tekst: ostrzezenia.append((tytul, tekst)) or kreator_modul.QMessageBox.StandardButton.Ok,
    )
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026, http_klient_testowy=mock_ksef_client)
        qtbot.addWidget(dialog)
    _wypelnij_kreator(dialog)
    dialog._pole_adres_l2.setText("")

    dialog._przycisk_wystaw.click()

    assert len(ostrzezenia) == 1
    assert "Adres, linia 2" in ostrzezenia[0][1]
    assert "linię 1" in ostrzezenia[0][1]
    ile = watek.conn.execute(
        "SELECT COUNT(*) FROM faktura_sprzedazy WHERE nabywca_nip = ?", (_NABYWCA_NIP,)
    ).fetchone()[0]
    assert ile == 0


@pytest.mark.parametrize("polecenie", [ekran_modul._POL_PONOW, ekran_modul._POL_DOSYLKA])
def test_zerwana_wysylka_z_ponowienia_mowi_nie_wiadomo_i_czyta_liste_od_nowa(
    qtbot, watek_gotowy, monkeypatch, polecenie
):
    """Zerwane połączenie przy ponowieniu albo dosłaniu wysyłki: okno mówi NIE WIADOMO, odsyła do „Przerwane
    wysyłki”, surowy wyjątek transportu nie idzie do `pokaz_blad_domenowy`, a lista czyta stan od nowa dokładnie raz."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *_a, **_k: ostrzezenia.append(tekst))
    bledy_domenowe: list[BaseException] = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy_domenowe.append(wyjatek))
    odswiezenia: list[int] = []
    monkeypatch.setattr(ekran, "odswiez", lambda: odswiezenia.append(1))

    ekran._blad(polecenie, httpx.ReadTimeout("x"))

    assert bledy_domenowe == []
    assert len(ostrzezenia) == 1
    assert "NIE WIADOMO" in ostrzezenia[0]
    assert "Przerwane wysyłki" in ostrzezenia[0]
    assert odswiezenia == [1]


@pytest.mark.parametrize("polecenie", [ekran_modul._POL_DOKONCZ, ekran_modul._POL_ZAMKNIJ_SZKIC])
def test_blad_zakonczenia_i_zamkniecia_szkicu_czyta_liste_od_nowa(qtbot, watek_gotowy, monkeypatch, polecenie):
    """Po odmowie dokończenia księgowania albo zamknięcia szkicu okno pokazuje treść błędu i czyta listę od nowa."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran._kontekst, "przyjmij", lambda _id: True)
    bledy_domenowe: list[BaseException] = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy_domenowe.append(wyjatek))
    odswiezenia: list[int] = []
    monkeypatch.setattr(ekran, "odswiez", lambda: odswiezenia.append(1))
    odmowa = RuntimeError("odmowa")

    ekran._blad(polecenie, odmowa)

    assert bledy_domenowe == [odmowa]
    assert odswiezenia == [1]
