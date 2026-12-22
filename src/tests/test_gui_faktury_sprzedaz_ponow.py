"""Ponowienie wysyłki szkicu z zamkniętą próbą z ekranu Faktury sprzedaży.

Okno woła tę samą funkcję co CLI i strona (`polecenia.ponow_wysylke_zapisanej`) przez prawdziwy `WatekBazy`.
KSeF jest podstawiony: uwierzytelnienie i wysyłka to atrapy, więc sieci w teście nie ma. Dialog zatwierdza test.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
from PySide6.QtWidgets import QDialog

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import widok as faktury_widok
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.gui import dialogi_ksef
from eliczydlo.gui.screens import faktury_sprzedaz as ekran_modul
from eliczydlo.gui.screens.faktury_sprzedaz import EkranFakturySprzedazy
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef import wyslij as ksef_wyslij
from tests.conftest import wstaw_rachunek_wlasny_domyslny

_FIRMA_NIP = "1122003017"
_NABYWCA_NIP = "1111111111"
_NR_KSEF = "GUI-PONOW-KSEF-0001"


class _ProcesZabityWTrakcieZadania(RuntimeError):
    """Atrapa za zerwane połączenie po zapisie zamiaru wysyłki, przed poznaniem wyniku."""


def _biala_lista(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "result": {
                "requestId": "GUI-PONOW-BL-1",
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
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip=_FIRMA_NIP, nazwa="kowalski.example", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip=_NABYWCA_NIP, nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        jst=False,
        gv=False,
        pozycje=(
            PozycjaFaktury(nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),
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
def watek_ponow(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    wstaw_rachunek_wlasny_domyslny(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _zasiej_szkic_z_zamknieta_proba(cfg: Konfiguracja, sciezka_bazy, monkeypatch) -> tuple[int, list[bytes]]:
    """Szkic, którego pierwsza wysyłka pada bez wyniku, a próbę zamyka człowiek jako nie doszła.

    Zwraca id faktury i listę żądań wysyłki. Zapis idzie osobnym połączeniem, bo połączenie wątku roboczego
    należy do wątku."""
    zapisane: list[bytes] = []
    wazny = datetime.now(timezone.utc) + timedelta(hours=1)
    sesja = ksef_auth.SesjaKSeF(
        access_token=ksef_auth.TokenSesyjny("ACCESS", wazny),
        refresh_token=ksef_auth.TokenSesyjny("REFRESH", wazny),
    )
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: sesja)

    def _wyslij(_base_url, _sesja, xml_bytes, client=None, conn=None):
        zapisane.append(xml_bytes)
        if len(zapisane) == 1:
            raise _ProcesZabityWTrakcieZadania("połączenie z KSeF zerwane")
        return ksef_wyslij.WynikWysylki(
            session_ref="GUI-PONOW-SESJA", nr_ksef=_NR_KSEF, upo_ref=None, upo_xml=None,
            status_kod=200, status_opis="OK",
        )

    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", _wyslij)
    conn = db.polacz(sciezka_bazy)
    try:
        with httpx.Client(transport=httpx.MockTransport(_biala_lista)) as klient_bl:
            try:
                faktury_wystaw.wystaw(
                    cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NABYWCA_NIP, tryb="online",
                    srodowisko="test", http=klient_bl,
                )
            except _ProcesZabityWTrakcieZadania:
                pass
        proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]
        ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn, proba_id, doszla=False, uzasadnienie="sprawdzono w aplikacji KSeF", potwierdzono=True
        )
        faktura_id = int(conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[0])
    finally:
        conn.close()
    return faktura_id, zapisane


def _wiersz(sciezka_bazy, faktura_id: int):
    conn = db.polacz(sciezka_bazy)
    try:
        return next(w for w in faktury_widok.faktury_roku(conn, 2026) if w.id == faktura_id)
    finally:
        conn.close()


def _wycisz_okna(monkeypatch) -> None:
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(ekran_modul.QMessageBox, "warning", lambda *a, **k: None)


def _odswiez(qtbot, pomost_zadan, ekran) -> None:
    with pomost_zadan.czekaj_na(qtbot, "faktury_sprzedazy_lista", "faktury_sprzedazy_otwarte_proby_ksef"):
        ekran.odswiez()


def test_przycisk_ponowienia_jest_tylko_dla_szkicu_z_zamknieta_proba(qtbot, watek_ponow, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_ponow
    faktura_id, _ = _zasiej_szkic_z_zamknieta_proba(cfg, sciezka_bazy, monkeypatch)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)

    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: _wiersz(sciezka_bazy, faktura_id))
    ekran._selekcja_zmieniona()
    assert ekran._przycisk_ponow.isEnabled()

    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: SimpleNamespace(
        id=faktura_id + 99, numer="FV/2026/9", status="offline", ponowienie_mozliwe=False,
        srodowisko_proby=None, sciezka_pdf=None, braki_ksiegowania="", potrzebuje_kursu=False))
    ekran._selekcja_zmieniona()
    assert not ekran._przycisk_ponow.isEnabled()


def test_ponowienie_bez_potwierdzenia_nic_nie_zleca(qtbot, watek_ponow, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_ponow
    faktura_id, zapisane = _zasiej_szkic_z_zamknieta_proba(cfg, sciezka_bazy, monkeypatch)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: _wiersz(sciezka_bazy, faktura_id))
    _wycisz_okna(monkeypatch)
    monkeypatch.setattr(dialogi_ksef.PotwierdzeniePonowieniaDialog, "exec", lambda self: QDialog.DialogCode.Rejected)

    wyslane: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append((a, k)))

    ekran._ponow_wysylke()

    assert wyslane == [], "anulowanie potwierdzenia nie zleca ponowienia"
    assert len(zapisane) == 1, "bez potwierdzenia żadne żądanie nie wychodzi"


def test_zatwierdzone_ponowienie_wysyla_ten_sam_xml_przez_watek(qtbot, watek_ponow, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_ponow
    faktura_id, zapisane = _zasiej_szkic_z_zamknieta_proba(cfg, sciezka_bazy, monkeypatch)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: _wiersz(sciezka_bazy, faktura_id))
    _wycisz_okna(monkeypatch)
    monkeypatch.setattr(dialogi_ksef.PotwierdzeniePonowieniaDialog, "exec", lambda self: QDialog.DialogCode.Accepted)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_PONOW,
    ):
        ekran._ponow_wysylke()

    assert len(zapisane) == 2
    assert zapisane[1] == zapisane[0], "okno wysyła bajt w bajt ten sam XML co pierwsza próba"
    conn = db.polacz(sciezka_bazy)
    try:
        nr = conn.execute("SELECT nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    finally:
        conn.close()
    assert nr == _NR_KSEF


def test_okno_pokazuje_plan_do_wznowienia_tylko_gdy_plan_zostal(qtbot, watek_ponow, monkeypatch):
    """Wynik ponowienia z planem w `wystawiana` mówi o nim w oknie z poleceniem CLI; bez planu komunikat go nie ma."""
    cfg, watek, _ = watek_ponow
    ekran = EkranFakturySprzedazy(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a[2]))
    wynik = SimpleNamespace(
        numer="FV/2026/1",
        status="przyjeta",
        nr_ksef=_NR_KSEF,
        ostrzezenie_pliku_upo=None,
        ostrzezenia_bezpieczenstwa=[],
        plan_do_wznowienia=7,
    )

    ekran._pokaz_wynik_ponowienia(wynik)
    assert "Plan cykliczny nr 7" in komunikaty[0]
    assert "faktury plan wznow --id 7" in komunikaty[0]

    ekran._pokaz_wynik_ponowienia(SimpleNamespace(**{**vars(wynik), "plan_do_wznowienia": None}))
    assert "Plan cykliczny" not in komunikaty[1]
