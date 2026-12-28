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
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel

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
from eliczydlo.klienci import polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef import wyslij as ksef_wyslij
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import exec_bez_petli, wstaw_rachunek_wlasny_domyslny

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
    # JDG prowadzi KPiR. Ponowienie sprawdza remanent początkowy roku przed wysyłką, więc scena go zakłada.
    # Bez niego odmowa wraca wyjątkiem z wątku i test czeka na wynik, którego nie będzie.
    kpir_model.zapisz_remanent_poczatkowy(conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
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

    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij))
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


def _przechwyc_wyslij(monkeypatch, ekran) -> list[tuple[tuple, dict]]:
    """Zapisuje zlecenia okna i ich nie wykonuje: test widzi, co okno zleca, a do wątku nic nie idzie."""
    wyslane: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append((a, k)))
    return wyslane


def _zapamietaj_wyslij(monkeypatch, ekran) -> list[tuple[tuple, dict]]:
    """Zapisuje zlecenia okna i przepuszcza je do wątku, jak w działającym programie."""
    wyslane: list[tuple[tuple, dict]] = []
    oryginalne = ekran._kontekst.wyslij

    def _wyslij(*a, **k):
        wyslane.append((a, k))
        return oryginalne(*a, **k)

    monkeypatch.setattr(ekran._kontekst, "wyslij", _wyslij)
    return wyslane


def _podsumowanie(sciezka_bazy, faktura_id: int):
    """Odczyt, który wykonuje wątek roboczy w kroku 1: ta sama funkcja co `polecenia.podsumowanie_ponowienia`."""
    conn = db.polacz(sciezka_bazy)
    try:
        return faktury_wystaw.podsumowanie_ponowienia(conn, faktura_id, dzisiaj=date.today())
    finally:
        conn.close()


def _teksty(okno) -> str:
    return "\n".join(etykieta.text() for etykieta in okno.findChildren(QLabel))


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
        zamkniecie_mozliwe=False, srodowisko_proby=None, sciezka_pdf=None, braki_ksiegowania="",
        potrzebuje_kursu=False))
    ekran._selekcja_zmieniona()
    assert not ekran._przycisk_ponow.isEnabled()


def test_ponowienie_czyta_podsumowanie_a_anulowanie_nic_nie_zleca(qtbot, watek_ponow, pomost_zadan, monkeypatch):
    """Krok 1 zleca tylko odczyt podsumowania. Anulowany dialog kroku 2 nie zleca wysyłki."""
    cfg, watek, sciezka_bazy = watek_ponow
    faktura_id, zapisane = _zasiej_szkic_z_zamknieta_proba(cfg, sciezka_bazy, monkeypatch)
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturySprzedazy(cfg, watek, stan)
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: _wiersz(sciezka_bazy, faktura_id))
    _wycisz_okna(monkeypatch)
    monkeypatch.setattr(dialogi_ksef.PotwierdzeniePonowieniaDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    wyslane = _przechwyc_wyslij(monkeypatch, ekran)

    ekran._ponow_wysylke()
    assert [a[1] for a, _ in wyslane] == [ekran_modul._POL_PODSUMOWANIE_PONOW], "krok 1 to tylko odczyt podsumowania"
    assert len(zapisane) == 1

    ekran._pokaz_potwierdzenie_ponowienia(_podsumowanie(sciezka_bazy, faktura_id))
    assert [a[1] for a, _ in wyslane] == [ekran_modul._POL_PODSUMOWANIE_PONOW], "anulowanie nie zleca ponowienia"
    assert len(zapisane) == 1, "anulowanie potwierdzenia nie wysyła do KSeF"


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
    wyslane = _zapamietaj_wyslij(monkeypatch, ekran)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=10000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_PONOW,
    ):
        ekran._ponow_wysylke()

    # Po odebraniu wyniku wysyłki okno czyta listę od nowa (`_wynik_gotowy`, `_POL_PONOW`), więc te zlecenia
    # leżą poza regułą. Reguła: odczyt podsumowania przed dokładnie jedną wysyłką.
    odczyty_i_wysylki = [a[1] for a, _ in wyslane if a[1] in (ekran_modul._POL_PODSUMOWANIE_PONOW, ekran_modul._POL_PONOW)]
    assert odczyty_i_wysylki == [ekran_modul._POL_PODSUMOWANIE_PONOW, ekran_modul._POL_PONOW], "najpierw odczyt, potem wysyłka"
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


def test_dialog_ponowienia_pokazuje_date_p1_i_ostrzezenie(qtbot):
    """Dialog mówi, jaką datę wystawienia (P_1) pośle KSeF, i ostrzega, gdy ta data nie jest dzisiejsza."""
    z_ostrzezeniem = faktury_wystaw.PodsumowaniePonowienia(
        faktura_id=1,
        numer="FV/2026/1",
        srodowisko="test",
        data_wystawienia=date(2026, 8, 25),
        ostrzezenie_daty="Ponowienie wyśle datę wystawienia 2026-08-25 z pierwszej próby, a dziś jest 2026-12-22.",
    )
    dialog = dialogi_ksef.PotwierdzeniePonowieniaDialog(z_ostrzezeniem)
    qtbot.addWidget(dialog)
    tekst = _teksty(dialog)
    assert "Data wystawienia (P_1) z zapisanej treści: 2026-08-25" in tekst
    assert "Środowisko próby: TEST." in tekst
    assert "UWAGA: Ponowienie wyśle datę wystawienia 2026-08-25" in tekst

    dzisiejsze = faktury_wystaw.PodsumowaniePonowienia(**{**vars(z_ostrzezeniem), "ostrzezenie_daty": None})
    bez_ostrzezenia = dialogi_ksef.PotwierdzeniePonowieniaDialog(dzisiejsze)
    qtbot.addWidget(bez_ostrzezenia)
    assert "UWAGA" not in _teksty(bez_ostrzezenia)


def test_dialog_ponowienia_zal_w_spolce_wymaga_formy_zaplaty(qtbot, monkeypatch):
    """Pole formy pokazuje się tylko przy podsumowaniu, które jej wymaga (ZAL w spółce). Bez wyboru dialog się nie zamyka."""
    z_forma = faktury_wystaw.PodsumowaniePonowienia(
        faktura_id=1,
        numer="ZAL/2027/1",
        srodowisko="test",
        data_wystawienia=date(2027, 3, 20),
        ostrzezenie_daty=None,
        forma_zaplaty_wymagana=True,
    )
    dialog = dialogi_ksef.PotwierdzeniePonowieniaDialog(z_forma)
    qtbot.addWidget(dialog)
    assert dialog.forma_zaplaty() == ""

    ostrzezenia: list[tuple] = []
    monkeypatch.setattr(dialogi_ksef.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a))
    dialog.accept()
    assert len(ostrzezenia) == 1, "bez formy okno zostaje otwarte i nic nie zleca"

    dialog._forma_zaplaty.setCurrentText("kasa")
    dialog.accept()
    assert len(ostrzezenia) == 1 and dialog.forma_zaplaty() == "kasa"

    bez_formy = dialogi_ksef.PotwierdzeniePonowieniaDialog(
        faktury_wystaw.PodsumowaniePonowienia(
            faktura_id=2,
            numer="FV/2027/1",
            srodowisko="test",
            data_wystawienia=date(2027, 3, 20),
            ostrzezenie_daty=None,
        )
    )
    qtbot.addWidget(bez_formy)
    assert bez_formy._forma_zaplaty is None and bez_formy.forma_zaplaty() == ""


def test_okno_przekazuje_wybrana_forme_zaplaty_do_ponowienia(qtbot, watek_ponow, pomost_zadan, monkeypatch):
    """Forma wybrana w potwierdzeniu idzie do ponowienia tym samym wywołaniem, które zleca wysyłkę."""
    cfg, watek, sciezka_bazy = watek_ponow
    faktura_id, _zapisane = _zasiej_szkic_z_zamknieta_proba(cfg, sciezka_bazy, monkeypatch)
    ekran = EkranFakturySprzedazy(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    _wycisz_okna(monkeypatch)
    wyslane = _przechwyc_wyslij(monkeypatch, ekran)
    z_forma = faktury_wystaw.PodsumowaniePonowienia(
        faktura_id=faktura_id,
        numer="FV/2026/1",
        srodowisko="test",
        data_wystawienia=date(2026, 8, 25),
        ostrzezenie_daty=None,
        forma_zaplaty_wymagana=True,
    )

    # Prawdziwy `exec`: forma wybrana przed kliknięciem, a ekran czyta ją dopiero po `exec`.
    monkeypatch.setattr(
        dialogi_ksef.PotwierdzeniePonowieniaDialog,
        "exec",
        exec_bez_petli(lambda okno: okno._forma_zaplaty.setCurrentText("kasa")),
    )
    ekran._pokaz_potwierdzenie_ponowienia(z_forma)

    (a, k), = [(a, k) for a, k in wyslane if a[1] == ekran_modul._POL_PONOW]
    assert k["forma_zaplaty"] == "kasa"
    assert k["faktura_id"] == faktura_id


def test_zamknij_szkic_przycisk_czynny_dopiero_z_uzasadnieniem_i_frazy(qtbot):
    """Zatwierdzenie zamknięcia szkicu wymaga niepustego uzasadnienia i dokładnej frazy z numerem i środowiskiem."""
    fraza = polecenia.fraza_zamkniecia_szkicu("test", "FV/2026/1")
    assert fraza == "ZAMKNIJ SZKIC TEST FV/2026/1"
    dialog = dialogi_ksef.ZamknijSzkicDialog("FV/2026/1", "test", fraza)
    qtbot.addWidget(dialog)
    przycisk = dialog._przyciski.button(QDialogButtonBox.StandardButton.Ok)
    assert not przycisk.isEnabled(), "bez uzasadnienia i frazy nic nie zatwierdza"

    dialog._pole_fraza.setText(fraza)
    assert not przycisk.isEnabled(), "sama fraza bez uzasadnienia nie wystarcza"

    dialog._pole_uzasadnienie.setText("   ")
    assert not przycisk.isEnabled(), "białe znaki nie są uzasadnieniem"

    dialog._pole_uzasadnienie.setText("sprawdzono w aplikacji KSeF")
    dialog._pole_fraza.setText("ZAMKNIJ SZKIC TEST FV/2026/9")
    assert not przycisk.isEnabled(), "fraza z innym numerem nie zatwierdza"

    dialog._pole_fraza.setText("zamknij szkic test fv/2026/1")
    assert not przycisk.isEnabled(), "fraza porównywana jest dokładnie"

    dialog._pole_fraza.setText(fraza)
    assert przycisk.isEnabled()


def test_przycisk_zamknij_szkic_czynny_tylko_dla_zamkniecie_mozliwe(qtbot, watek_ponow, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_ponow
    faktura_id, _ = _zasiej_szkic_z_zamknieta_proba(cfg, sciezka_bazy, monkeypatch)
    ekran = EkranFakturySprzedazy(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)

    wiersz = _wiersz(sciezka_bazy, faktura_id)
    assert wiersz.zamkniecie_mozliwe, "szkic z zamkniętą próbą „nie doszła” można zamknąć"
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: wiersz)
    ekran._selekcja_zmieniona()
    assert ekran._przycisk_zamknij_szkic.isEnabled()

    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: SimpleNamespace(
        id=faktura_id + 99, numer="FV/2026/9", status="robocza", ponowienie_mozliwe=False,
        zamkniecie_mozliwe=False, srodowisko_proby="test", sciezka_pdf=None, braki_ksiegowania="",
        potrzebuje_kursu=False))
    ekran._selekcja_zmieniona()
    assert not ekran._przycisk_zamknij_szkic.isEnabled()


def test_zatwierdzone_zamkniecie_szkicu_zleca_uzasadnienie_i_potwierdzenie(qtbot, watek_ponow, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = watek_ponow
    faktura_id, zapisane = _zasiej_szkic_z_zamknieta_proba(cfg, sciezka_bazy, monkeypatch)
    ekran = EkranFakturySprzedazy(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    wiersz = _wiersz(sciezka_bazy, faktura_id)
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: wiersz)
    _wycisz_okna(monkeypatch)
    fraza = polecenia.fraza_zamkniecia_szkicu(wiersz.srodowisko_proby or "", wiersz.numer)

    def _wypelnij_i_zatwierdz(self):
        self._pole_uzasadnienie.setText("sprawdzono w aplikacji KSeF")
        self._pole_fraza.setText(fraza)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef.ZamknijSzkicDialog, "exec", _wypelnij_i_zatwierdz)
    wyslane = _przechwyc_wyslij(monkeypatch, ekran)

    ekran._zamknij_szkic()

    assert len(wyslane) == 1, "po zatwierdzeniu okno zleca dokładnie jedno zamknięcie"
    (a, k), = wyslane
    assert a[1] == ekran_modul._POL_ZAMKNIJ_SZKIC
    assert k["faktura_id"] == faktura_id
    assert k["uzasadnienie"] == "sprawdzono w aplikacji KSeF"
    assert k["potwierdzono"] is True
    assert len(zapisane) == 1, "zamknięcie szkicu nie wysyła faktury (zleca tylko zapytanie i zapis)"


def test_zamknij_szkic_bez_proby_dialog_i_fraza_bez_srodowiska(qtbot):
    """Szkic bez próby: fraza to `ZAMKNIJ SZKIC NUMER`, a dialog nie wspomina środowiska próby i zatwierdza się
    dopiero z uzasadnieniem i tą frazą."""
    fraza = polecenia.fraza_zamkniecia_szkicu(None, "FV/2026/1")
    assert fraza == "ZAMKNIJ SZKIC FV/2026/1"
    dialog = dialogi_ksef.ZamknijSzkicDialog("FV/2026/1", None, fraza)
    qtbot.addWidget(dialog)

    etykiety = [etykieta.text() for etykieta in dialog.findChildren(QLabel)]
    assert any("nie była wysyłana do KSeF" in tekst for tekst in etykiety)
    assert not any("Środowisko" in tekst for tekst in etykiety), etykiety

    przycisk = dialog._przyciski.button(QDialogButtonBox.StandardButton.Ok)
    dialog._pole_uzasadnienie.setText("nabywca się pomylił")
    assert not przycisk.isEnabled(), "bez frazy nic nie zatwierdza"
    dialog._pole_fraza.setText(fraza)
    assert przycisk.isEnabled()


def test_okno_po_zamknieciu_szkicu_pokazuje_zastepstwo_z_uslugi(monkeypatch):
    """Okno po zamknięciu pokazuje zdanie o zastępstwie z usługi, tak jak CLI i strona."""
    pokazane: list[str] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda _rodzic, _tytul, tekst: pokazane.append(tekst))
    wynik = SimpleNamespace(
        rozstrzygniecie=SimpleNamespace(numer="FV/2026/1", powod="Szkic FV/2026/1 zamknięto bez wysyłki"),
        zamiast="Szkic nie był wysłany do KSeF: wystaw nową fakturę poleceniem `faktury wystaw ...`, nic nie zastępuje.",
    )

    EkranFakturySprzedazy._pokaz_wynik_zamkniecia_szkicu(SimpleNamespace(), wynik)

    assert len(pokazane) == 1
    assert "wystaw nową fakturę" in pokazane[0]
    assert "zamknięty jako odrzucony" in pokazane[0]



def _wyslana_bez_numeru_w_bazie(sciezka_bazy, faktura_id: int) -> int:
    """Faktura `wyslana` bez numeru KSeF, jaką zostawia wysyłka, której KSeF nie potwierdził numerem. Zapis idzie
    osobnym połączeniem, bo połączenie wątku roboczego należy do wątku."""
    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute(
            "UPDATE faktura_sprzedazy SET status = 'wyslana', nr_ksef = NULL WHERE id = ?", (faktura_id,)
        )
        conn.commit()
        return faktura_id
    finally:
        conn.close()


def test_przycisk_wpisz_numer_czynny_tylko_dla_wyslanej_bez_numeru(qtbot, watek_ponow, pomost_zadan, monkeypatch):
    """Przycisk „Wpisz numer KSeF…” działa wyłącznie dla faktury `wyslana` bez numeru. Dla faktury z numerem i dla
    faktury w innym stanie nie wolno go włączyć: ręczny wpis tylko uzupełnia brakujący numer."""
    cfg, watek, sciezka_bazy = watek_ponow
    faktura_id = _wyslana_bez_numeru_w_bazie(sciezka_bazy, _zasiej_szkic_z_zamknieta_proba(cfg, sciezka_bazy, monkeypatch)[0])
    ekran = EkranFakturySprzedazy(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    wiersz = _wiersz(sciezka_bazy, faktura_id)
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: wiersz)

    ekran._selekcja_zmieniona()
    assert ekran._przycisk_wpisz_nr.isEnabled()

    conn = db.polacz(sciezka_bazy)
    conn.execute("UPDATE faktura_sprzedazy SET nr_ksef = ? WHERE id = ?", ("1122003017-20260826-0A1B2C3D4E5F-7B", faktura_id))
    conn.commit()
    conn.close()
    wiersz_z_numerem = _wiersz(sciezka_bazy, faktura_id)
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: wiersz_z_numerem)
    ekran._selekcja_zmieniona()
    assert not ekran._przycisk_wpisz_nr.isEnabled()


def test_wpisz_numer_zleca_wpis_przez_watek_z_numerem_z_pola(qtbot, watek_ponow, pomost_zadan, monkeypatch):
    """Zatwierdzony dialog zleca jedno ręczne wpisanie numeru przez wątek: id faktury i przepisany numer, bez zmiany
    po drodze. Anulowanie dialogu nic nie zleca."""
    cfg, watek, sciezka_bazy = watek_ponow
    faktura_id = _wyslana_bez_numeru_w_bazie(sciezka_bazy, _zasiej_szkic_z_zamknieta_proba(cfg, sciezka_bazy, monkeypatch)[0])
    ekran = EkranFakturySprzedazy(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    _wycisz_okna(monkeypatch)
    wiersz = _wiersz(sciezka_bazy, faktura_id)
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: wiersz)
    wyslane = _przechwyc_wyslij(monkeypatch, ekran)

    monkeypatch.setattr(
        ekran_modul.QInputDialog, "getText",
        lambda *a, **k: ("  1122003017-20260826-0A1B2C3D4E5F-7B  ", True),
    )
    ekran._wpisz_nr_ksef()
    assert len(wyslane) == 1
    (a, _k), = wyslane
    assert a[1] == ekran_modul._POL_WPISZ_NR
    assert getattr(a[2], "__wrapped__", a[2]) is polecenia.wpisz_nr_ksef_reczny or a[2].__name__ == "wpisz_nr_ksef_reczny"
    assert a[3] == faktura_id
    assert a[4] == "1122003017-20260826-0A1B2C3D4E5F-7B"

    wyslane.clear()
    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: ("", False))
    ekran._wpisz_nr_ksef()
    assert wyslane == [], "anulowany dialog nic nie zleca"


def test_odmowa_wpisu_numeru_wraca_do_okna_jako_blad(qtbot, watek_ponow, pomost_zadan, monkeypatch):
    """Zły numer nie jest cichym sukcesem: zlecenie idzie do wątku, a odmowę usługi okno dostaje jako błąd domenowy
    (router błędów z `_POL_WPISZ_NR`). Ten test pilnuje, że identyfikator jest zarejestrowany w routerze."""
    cfg, watek, sciezka_bazy = watek_ponow
    faktura_id = _wyslana_bez_numeru_w_bazie(sciezka_bazy, _zasiej_szkic_z_zamknieta_proba(cfg, sciezka_bazy, monkeypatch)[0])
    ekran = EkranFakturySprzedazy(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _odswiez(qtbot, pomost_zadan, ekran)
    wiersz = _wiersz(sciezka_bazy, faktura_id)
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: wiersz)
    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: ("ZLY-NUMER", True))
    wyslane = _przechwyc_wyslij(monkeypatch, ekran)

    ekran._wpisz_nr_ksef()

    assert len(wyslane) == 1
    assert wyslane[0][0][1] == ekran_modul._POL_WPISZ_NR
    assert ekran_modul._POL_WPISZ_NR in ekran._watek.router_bledow._wlasciciele, "identyfikator musi mieć właściciela w routerze"
