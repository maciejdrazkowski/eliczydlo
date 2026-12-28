"""Dosyłka i przypadek trybu offline z ekranu Faktury sprzedaży.

Okno woła te same funkcje co CLI (`polecenia.wykonaj_ksef_dosylke`,
`polecenia.zadeklaruj_przypadek_offline`) przez prawdziwy `WatekBazy`.
KSeF jest podstawiony: uwierzytelnienie i wysyłka to atrapy, więc sieci
w teście nie ma. Dialogi zatwierdza test, nie człowiek.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
from PySide6.QtWidgets import QDialog, QLabel

from eliczydlo.bledy import FakturyError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.faktury.widok import WierszFaktury
from eliczydlo.gui import dialogi_ksef
from eliczydlo.gui.screens import faktury_sprzedaz as ekran_modul
from eliczydlo.gui.screens.faktury_sprzedaz import EkranFakturySprzedazy
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.klienci import polecenia
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import dosylka as ksef_dosylka
from eliczydlo.uslugi import faktury as uslugi_faktury
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy, wstaw_rachunek_wlasny_domyslny

_FIRMA_NIP = "1122003017"
_NABYWCA_NIP = "1111111111"
_NR_KSEF = "GUI-OFFLINE-KSEF-0001"


class _WynikPrzyjety:
    """Atrapa wyniku wysyłki z KSeF (`ksef.wyslij.WynikWysylki`), przyjęta bez UPO."""

    session_ref = "GUI-OFFLINE-SESJA"
    nr_ksef = _NR_KSEF
    upo_ref = None
    upo_xml = None
    status_kod = 200
    status_opis = "ok"
    przyjeta = True
    odrzucona = False
    powod_odrzucenia = None


def _biala_lista(request: httpx.Request) -> httpx.Response:
    if "/api/search/nip/" not in request.url.path:
        raise AssertionError(f"Nieoczekiwane zapytanie w mocku: {request.method} {request.url.path}")
    return httpx.Response(
        200,
        json={
            "result": {
                "requestId": "GUI-OFFLINE-BL-1",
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


def _zbuduj_dane(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip=_FIRMA_NIP, nazwa="kowalski.example", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip=_NABYWCA_NIP, nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(nazwa="Usługa offline", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),
        ),
    )


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "kowalski.example Jan Kowalski", "nip": _FIRMA_NIP, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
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
def watek_offline(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(conn_setup, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    wstaw_rachunek_wlasny_domyslny(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _zasiej_fakture_offline(cfg: Konfiguracja, sciezka_bazy) -> int:
    """Faktura wystawiona offline przez usługę, czyli z wpisem KPiR bez numeru KSeF.

    Zapis idzie osobnym połączeniem: połączenie wątku roboczego należy do wątku, więc
    test go nie rusza z wątku głównego."""
    conn = db.polacz(sciezka_bazy)
    try:
        with httpx.Client(transport=httpx.MockTransport(_biala_lista)) as klient_bl:
            wynik = uslugi_faktury.wystaw_i_zaksieguj(
                cfg,
                conn,
                _zbuduj_dane,
                kontekst=kontekst_testowy(),
                rok=2026,
                nabywca_nip=_NABYWCA_NIP,
                tryb="offline",
                http=klient_bl,
            )
    finally:
        conn.close()
    return int(wynik.wystawienie.faktura_id)


def _podstaw_ksef(monkeypatch) -> None:
    wazny = datetime.now(timezone.utc) + timedelta(hours=1)
    sesja = ksef_auth.SesjaKSeF(
        access_token=ksef_auth.TokenSesyjny("ACCESS", wazny),
        refresh_token=ksef_auth.TokenSesyjny("REFRESH", wazny),
    )
    monkeypatch.setattr(ksef_dosylka.ksef_auth, "uwierzytelnij", lambda *a, **k: sesja)
    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: _WynikPrzyjety()))


def _wycisz_okna(monkeypatch) -> None:
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(ekran_modul.QMessageBox, "warning", lambda *a, **k: None)


def _odswiez(qtbot, pomost_zadan, ekran) -> None:
    with pomost_zadan.czekaj_na(qtbot, "faktury_sprzedazy_lista", "faktury_sprzedazy_otwarte_proby_ksef"):
        ekran.odswiez()


def test_przycisk_dosylki_pokazuje_srodowisko_w_potwierdzeniu(qtbot, watek_offline, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_offline
    _zasiej_fakture_offline(cfg, sciezka_bazy)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)

    widziane: list[tuple[str, str]] = []

    def _exec(self):
        # Potwierdzenie pokazuje środowisko z ustawień okna, zanim cokolwiek pójdzie do KSeF.
        widziane.append((self.windowTitle(), " ".join(e.text() for e in self.findChildren(QLabel))))
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(dialogi_ksef.PotwierdzenieDosylkiDialog, "exec", _exec)
    # Wysyłka dosyłki idzie do wątku roboczego, więc czytanie zleceń z wątku zaraz po kliknięciu nic nie dowodzi.
    # Rejestrator podmienia `_kontekst.wyslij`, które woła okno synchronicznie w wątku GUI: bez `return` po
    # anulowaniu dialog zleciłby dosyłkę wszystkich faktur offline i ten test by to złapał.
    zlecenia: list[object] = []
    monkeypatch.setattr(polecenia, "wykonaj_ksef_dosylke", lambda *a, **k: zlecenia.append((a, k)))
    wyslane: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append((a, k)))

    ekran._przycisk_dosylka.click()

    assert len(widziane) == 1
    tytul, skutki = widziane[0]
    assert tytul == "Doślij faktury offline do KSeF"
    assert "Środowisko: TEST" in skutki
    assert wyslane == [], "anulowanie potwierdzenia nie zleca dosyłki"
    assert ekran._zlecenia_w_locie == 0


def test_zatwierdzona_dosylka_idzie_przez_watek_i_nadaje_numer_ksef(qtbot, watek_offline, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_offline
    faktura_id = _zasiej_fakture_offline(cfg, sciezka_bazy)
    _podstaw_ksef(monkeypatch)
    _wycisz_okna(monkeypatch)
    monkeypatch.setattr(dialogi_ksef.PotwierdzenieDosylkiDialog, "exec", lambda self: QDialog.DialogCode.Accepted)

    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_DOSYLKA,
    ):
        ekran._przycisk_dosylka.click()

    # Sprawdzamy skutek w osobnym połączeniu, bo `watek.conn` jest własnością wątku roboczego.
    conn = db.polacz(sciezka_bazy)
    try:
        nr = conn.execute("SELECT nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    finally:
        conn.close()
    assert nr == _NR_KSEF


def test_srodowisko_offline_okno_nie_zaznacza_testu(qtbot, watek_offline, pomost_zadan, monkeypatch):
    """Okno nie ma domyślnego środowiska: pierwsza pozycja to „wybierz”, a Enter na niej nic nie zapisuje.
    Wcześniej domyślnie zaznaczony był „test”, co przy wyłączonym cofaniu zapisu psuło dosyłkę prod.

    MUTACJA-DOWOD: z `current=0` na pierwszej pozycji „test” Enter zapisałby „test”, a asercja listy pozycji padła."""
    cfg, watek, sciezka_bazy = watek_offline
    faktura_id = _zasiej_fakture_offline(cfg, sciezka_bazy)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    wiersz = WierszFaktury(
        id=faktura_id,
        numer="FV/2026/1",
        data_wystawienia="2026-12-01",
        nabywca_nazwa=None,
        nabywca_nip=None,
        brutto=None,
        status="offline",
        status_opis="offline",
        nr_ksef=None,
        sciezka_pdf=None,
        srodowisko_offline=None,
    )
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: wiersz)
    _wycisz_okna(monkeypatch)

    zlecenia: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecenia.append((a, k)))
    pytania: list[tuple[list[str], int]] = []
    wybor: list[tuple[str, bool]] = []

    def _get_item(rodzic, tytul, tekst, pozycje, biezacy, edytowalny):
        pytania.append((list(pozycje), biezacy))
        return wybor.pop(0)

    monkeypatch.setattr(ekran_modul.QInputDialog, "getItem", _get_item)

    wybor.append(("(wybierz środowisko)", True))
    ekran._srodowisko_offline()
    assert pytania == [(["(wybierz środowisko)", "test", "prod"], 0)]
    assert zlecenia == [], "pusta pozycja nie zapisuje środowiska"

    wybor.append(("prod", True))
    ekran._srodowisko_offline()
    # `_kontekst.wyslij(watek, id_polecenia, polecenie, **kw)`: sprawdzamy, co naprawdę idzie do usługi,
    # a nie tylko ile zleceń poszło. Mutacja z `srodowisko=self._stan.ksef_srodowisko` (tu `test`) przechodzi
    # poprzednią asercję na liczbie, a tu pada.
    assert len(zlecenia) == 1, "wybrane środowisko idzie do usługi"
    (args, kwargs) = zlecenia[0]
    assert args[1] == ekran_modul._POL_SRODOWISKO
    assert args[2] is polecenia.ustaw_srodowisko_offline
    assert kwargs["faktura_id"] == faktura_id
    assert kwargs["srodowisko"] == "prod"


def test_odmowa_rodzaju_zal15_wraca_do_ekranu_i_odblokowuje_go(qtbot, watek_offline, monkeypatch):
    """S6: `_POL_RODZAJ_ZAL15` ma rejestrację w `router_bledow` jak sąsiednie polecenia. Odmowa usługi (tu: faktura
    niewystawiona) wraca do ekranu, schodzi z licznika zleceń i zdejmuje zajętość. Bez rejestracji odbiorca domyślny
    nie zna tego polecenia i ekran zostaje zajęty.

    MUTACJA-DOWOD: usunięcie `zarejestruj(_POL_RODZAJ_ZAL15, ...)` zostawia `_zlecenia_w_locie == 1`, a asercja pada."""
    cfg, watek, sciezka_bazy = watek_offline
    faktura_id = _zasiej_fakture_offline(cfg, sciezka_bazy)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: SimpleNamespace(
        id=faktura_id, numer="FV/2026/1", status="offline", sciezka_pdf=None, braki_ksiegowania="",
        potrzebuje_kursu=False, ponowienie_mozliwe=False, zamkniecie_mozliwe=False))
    monkeypatch.setattr(ekran_modul.QInputDialog, "getInt", lambda *a, **k: (1, True))
    monkeypatch.setattr(ekran_modul.QInputDialog, "getItem", lambda *a, **k: ("towar", True))
    okna: list[str] = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda rodzic, wyjatek: okna.append(str(wyjatek)))

    ekran._rodzaj_zal15()
    assert ekran._zlecenia_w_locie == 1
    assert ekran._zajety is True

    ekran._watek.router_bledow.obsluz(
        ekran_modul._POL_RODZAJ_ZAL15,
        FakturyError("Faktura FV/2026/1 ma status 'robocza'.", kod="faktury.zal15_nie_wystawiona"),
    )
    assert len(okna) == 1, "odmowa dochodzi do ekranu i pokazuje komunikat"
    assert ekran._zlecenia_w_locie == 0
    assert ekran._zajety is False


@pytest.mark.parametrize(
    ("zapisane", "oczekiwany_napis"),
    [("test", "Obecnie zapisane środowisko: test."), (None, "Obecnie zapisane środowisko: brak.")],
)
def test_srodowisko_offline_dialog_pokazuje_zapisane_srodowisko(
    qtbot, watek_offline, pomost_zadan, monkeypatch, zapisane, oczekiwany_napis
):
    """Dialog pokazuje środowisko zapisane przy fakturze, zanim użytkownik wybierze nowe, i mówi, że zapis
    można poprawić tylko przed pierwszą próbą wysyłki. Bez etykiety wybór szedł w ciemno. Wiersz bez zapisu
    (sprzed migracji 0277) pokazuje „brak”."""
    cfg, watek, sciezka_bazy = watek_offline
    faktura_id = _zasiej_fakture_offline(cfg, sciezka_bazy)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: SimpleNamespace(
        id=faktura_id, numer="FV/2026/1", status="offline", srodowisko_offline=zapisane,
        sciezka_pdf=None, braki_ksiegowania="", potrzebuje_kursu=False, ponowienie_mozliwe=False, zamkniecie_mozliwe=False))
    _wycisz_okna(monkeypatch)

    etykiety: list[str] = []

    def _get_item(rodzic, tytul, tekst, pozycje, biezacy, edytowalny):
        etykiety.append(tekst)
        return ("(wybierz środowisko)", False)

    monkeypatch.setattr(ekran_modul.QInputDialog, "getItem", _get_item)
    ekran._srodowisko_offline()

    assert len(etykiety) == 1
    assert oczekiwany_napis in etykiety[0]
    assert "poprawić tylko przed pierwszą próbą wysyłki" in etykiety[0]


def test_przycisk_przypadku_zapisuje_przypadek_i_date_zakonczenia_z_dialogu(
    qtbot, watek_offline, pomost_zadan, monkeypatch
):
    """R056#3: nic wcześniej nie klikało `_przycisk_przypadek`. Tu dialog wypełnia test (przypadek `awaria`,
    zakończenie 2026-08-20, dane fikcyjne), przycisk idzie przez prawdziwy kod okna, a zlecenie niesie oba pola.
    Mutacja, która gubi `zakonczono` albo przekazuje zły przypadek, pada tutaj."""
    cfg, watek, sciezka_bazy = watek_offline
    faktura_id = _zasiej_fakture_offline(cfg, sciezka_bazy)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    # Przycisk jest wyłączony, aż `_selekcja_zmieniona` zobaczy fakturę offline. Atrapa wiersza niesie wszystko,
    # co ta funkcja czyta (`sciezka_pdf`, `braki_ksiegowania`, `potrzebuje_kursu`, `ponowienie_mozliwe`, `zamkniecie_mozliwe`,
    # `status`).
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: SimpleNamespace(
        id=faktura_id, numer="FV/2026/1", status="offline", sciezka_pdf=None, braki_ksiegowania="",
        potrzebuje_kursu=False, ponowienie_mozliwe=False, zamkniecie_mozliwe=False))
    ekran._selekcja_zmieniona()
    assert ekran._przycisk_przypadek.isEnabled() is True

    class _DialogWypelniony:
        DialogCode = dialogi_ksef.PrzypadekOfflineDialog.DialogCode

        def __init__(self, *a, **k):
            pass

        def exec(self):
            return self.DialogCode.Accepted

        def przypadek(self):
            return "awaria"

        def zakonczono(self):
            return date(2026, 8, 20)

        def poczatek(self):
            # Przy „awaria” data początku nie jest dozwolona (`uslugi.ksef`: tylko dla niedostępności).
            return None

    monkeypatch.setattr(ekran_modul, "PrzypadekOfflineDialog", _DialogWypelniony)
    zlecenia: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecenia.append((a, k)))

    ekran._przycisk_przypadek.click()

    assert len(zlecenia) == 1, "zatwierdzony dialog zleca przypadek dokładnie raz"
    (args, kwargs) = zlecenia[0]
    assert args[1] == ekran_modul._POL_PRZYPADEK
    assert args[2] is polecenia.zadeklaruj_przypadek_offline
    assert kwargs["faktura_id"] == faktura_id
    assert kwargs["offline_przypadek"] == "awaria"
    assert kwargs["zakonczono"] == date(2026, 8, 20)


def test_przypadek_offline_nie_ma_wartosci_domyslnych(qtbot, watek_offline, monkeypatch):
    """Oba pola dialogu startują puste: przypadku ani daty program nie zgaduje (reguła 5)."""
    dialog = dialogi_ksef.PrzypadekOfflineDialog("FV/2026/1")
    qtbot.addWidget(dialog)
    assert dialog.przypadek() is None
    assert dialog.zakonczono() is None


def _pozycja_dosylki(**zmiany) -> SimpleNamespace:
    """Atrapa `uslugi.ksef.WynikDosylkiPozycji`: faktura FV/2026/1 przyjęta przez KSeF (dane fikcyjne)."""
    pozycja = SimpleNamespace(
        dosylka=SimpleNamespace(
            numer="FV/2026/1",
            status="przyjeta",
            nr_ksef=_NR_KSEF,
            powod_odrzucenia=None,
            powod_pominiecia=None,
            ostrzezenia_bezpieczenstwa=(),
            storno_nieudane=None,
        ),
        blad_domkniecia=None,
        blad_eksportu=None,
        nadrobienie=False,
        brak_wpisu_kpir=False,
        brak_dekretu=False,
        kolumna_juz_wypelniona=None,
        uzupelniono_teraz=False,
        wizualizacja=SimpleNamespace(zapisano=False, sciezka=None, powod_odmowy=None),
    )
    for klucz, wartosc in zmiany.items():
        setattr(pozycja, klucz, wartosc)
    return pozycja


def test_wynik_dosylki_bez_wpisu_kpir_pokazuje_braki_i_nie_twierdzi_o_kolumnie_3(
    qtbot, watek_offline, monkeypatch
):
    """Okno po dosyłce pokazuje to, co CLI: brak wpisu KPiR, odmowę odświeżenia PDF i ostrzeżenie o sekrecie.

    Przed poprawką czytało tylko numer, status, numer KSeF i powód odrzucenia, a zawsze pisało, że numery KSeF
    są w kolumnie 3 KPiR, choć żadnego wpisu nie było. Kolumna 3 zostaje pusta, więc tego zdania być nie może.
    """
    cfg, watek, _sciezka = watek_offline
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    wyswietlone: list[str] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda rodzic, tytul, tekst: wyswietlone.append(tekst))
    pozycja = _pozycja_dosylki(
        brak_wpisu_kpir=True,
        wizualizacja=SimpleNamespace(
            zapisano=False, sciezka=None, powod_odmowy="PDF faktury FV/2026/1 został BEZ ZMIAN"
        ),
    )
    pozycja.dosylka.ostrzezenia_bezpieczenstwa = ("hasło do .p12 jawnym tekstem",)

    ekran._pokaz_wynik_dosylki([pozycja])

    assert len(wyswietlone) == 1
    tekst = wyswietlone[0]
    assert "OSTRZEŻENIE (sekrety): hasło do .p12 jawnym tekstem" in tekst
    assert "UWAGA: brak wpisu KPiR" in tekst
    assert "PDF NIE ZOSTAŁ ODŚWIEŻONY: PDF faktury FV/2026/1 został BEZ ZMIAN" in tekst
    assert "w kolumnie 3 KPiR" not in tekst
    assert "uzupełniona numerem KSeF" not in tekst


def test_wynik_dosylki_z_uzupelniona_kolumna_3_mowi_o_niej_i_o_odswiezonym_pdf(qtbot, watek_offline, monkeypatch):
    cfg, watek, _sciezka = watek_offline
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    wyswietlone: list[str] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda rodzic, tytul, tekst: wyswietlone.append(tekst))
    pozycja = _pozycja_dosylki(
        uzupelniono_teraz=True,
        wizualizacja=SimpleNamespace(zapisano=True, sciezka="x.pdf", powod_odmowy=None),
    )

    ekran._pokaz_wynik_dosylki([pozycja])

    tekst = wyswietlone[0]
    assert f"Kolumna 3 KPiR uzupełniona numerem KSeF {_NR_KSEF}." in tekst
    assert "PDF odświeżony numerem KSeF." in tekst
    assert "brak wpisu KPiR" not in tekst
