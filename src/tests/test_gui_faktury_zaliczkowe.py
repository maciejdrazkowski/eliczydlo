"""Ekran „Faktura zaliczkowa i rozliczeniowa” (ZAL i ROZ) w oknie.

Lista „Tryb VAT” zaczyna się od pustej pozycji, bo tryb decyduje o JPK_V7M i program
nie wybiera go za użytkownika. Pusty wybór to odmowa z domeny (`przygotuj_dane_faktury`),
która pada PRZED rezerwacją numeru. Wybrany tryb okno przekazuje do adaptera bez zmian.
`EkranFakturyZaliczkowej` nie ma własnej logiki trybu, więc test (b) podstawia adapter
atrapą: prawdziwe wystawienie ZAL poszłoby do KSeF.
"""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

from PySide6.QtWidgets import QDialog

from eliczydlo.bledy import FakturyError, OssError, WynikNierozstrzygniety
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import faktury_zaliczkowe as ekran_modul
from eliczydlo.gui.screens.faktury_zaliczkowe import EkranFakturyZaliczkowej
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.kpir import model as kpir_model
from tests.conftest import kontekst_testowy, wstaw_rachunek_wlasny_domyslny

# Suma kontrolna NIP-u jest poprawna (wagi 6,5,7,2,3,4,5,6,7: suma 45, reszta 1).
_NABYWCA_NIP = "1111111111"


def _cfg(tmp_path) -> Konfiguracja:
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

    # Remanent i rachunek są zapisane przed startem wątku, tak jak w oknie faktur sprzedaży.
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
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


def _ekran(qtbot, cfg, watek, srodowisko: str = "test") -> EkranFakturyZaliczkowej:
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne=srodowisko)
    ekran = EkranFakturyZaliczkowej(cfg, watek, stan)
    qtbot.addWidget(ekran)
    return ekran


def _wypelnij_zaliczke(ekran: EkranFakturyZaliczkowej) -> None:
    """Komplet pól ZAL poza trybem VAT, żeby jedyną przyczyną odmowy był tryb."""
    ekran._nip.setText(_NABYWCA_NIP)
    ekran._nazwa.setText("Nabywca Testowy")
    ekran._adres_l1.setText("ul. Nabywcy 5")
    ekran._adres_l2.setText("00-002 Testowo")
    ekran._sprzedawca_l1.setText("ul. Testowa 1")
    ekran._sprzedawca_l2.setText("00-001 Testowo")
    ekran._miejsce.setText("Warszawa")
    ekran._data_wystawienia.setText("2026-08-25")
    ekran._pozycja_nazwa.setText("Projekt")
    ekran._pozycja_cena.setText("3000,00")
    ekran._pozycja_stawka.setText("23")
    ekran._kwota_zaplaty.setText("1230,00")
    ekran._stawka_zaliczki.setText("23")
    ekran._data_otrzymania.setText("2026-08-25")
    # Znaczniki JST i GV dostają odpowiedź „nie” (indeks 2), żeby jedyną przyczyną odmowy był tryb VAT albo JST z testu.
    ekran._combo_jst.setCurrentIndex(2)
    ekran._combo_gv.setCurrentIndex(2)


def test_pusty_tryb_vat_odmawia_w_oknie_przed_numerem(
    qtbot, watek_gotowy, zapadka_okien_bledu
):
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    assert ekran._tryb_vat.currentText() == ""

    ekran._przycisk_wystaw.click()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert "tryb VAT" in zapadka_okien_bledu[0].tekst
    assert ekran._przycisk_wystaw.isEnabled() is True
    # Odmowa pada przed `zarezerwuj_numer`, więc w bazie nie ma żadnego wiersza faktury.
    assert watek.conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_pusty_jst_odmawia_w_oknie_przed_numerem(qtbot, watek_gotowy, zapadka_okien_bledu):
    """C025#4: znacznik JST bez odpowiedzi odmawia w oknie przed rezerwacją numeru, a komunikat mówi, o który znacznik chodzi."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    # Tryb VAT jest sprawdzany przed znacznikami, więc musi być podany, żeby jedyną przyczyną odmowy był JST.
    ekran._tryb_vat.setCurrentText("vat")
    ekran._combo_jst.setCurrentIndex(0)
    assert ekran._combo_jst.currentText() == ""

    ekran._przycisk_wystaw.click()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert "JST" in zapadka_okien_bledu[0].tekst
    assert watek.conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_odmowa_progu_oss_przy_zaliczce_pokazuje_modal_i_po_zgodzie_ponawia_z_flaga(
    qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch
):
    """Odmowa `oss.prog_przesuniety` przy ZAL nie idzie do zapadki błędu: okno pokazuje `ModalProguOssDialog`,
    a po zgodzie zlecenie wraca z flagą i tymi samymi danymi. Odmowa pada przed numerem, więc baza nie ma faktury."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    przechwycone: list[dict] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: przechwycone.append(k))
    ekran._wystaw()
    assert przechwycone[0]["rodzaj"] == "ZAL"
    modale: list[str] = []

    class _Modal:
        def __init__(self, tresc, parent=None):
            modale.append(tresc)

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ekran_modul, "ModalProguOssDialog", _Modal)
    wyslane: list[dict] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(k))
    # Zgoda z art. 9a padła w pierwszym podejściu; usługa sprawdza ją przed progiem, więc ponowienie musi ją nieść.
    ekran._zgoda_9a = True

    odmowa = OssError("Dostawa przesuwa próg na wystawione wcześniej faktury.", kod="oss.prog_przesuniety")
    ekran._blad(ekran_modul._POL_WYSTAW, odmowa)

    assert modale == [str(odmowa)]
    assert zapadka_okien_bledu == []
    assert len(wyslane) == 1
    assert wyslane[0]["potwierdzono_przesuniecie_progu_oss"] is True
    assert wyslane[0]["potwierdzono_9a"] is True
    assert wyslane[0]["rodzaj"] == "ZAL"
    assert wyslane[0]["nabywca_nip"] == _NABYWCA_NIP
    assert watek.conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_odmowa_progu_oss_przy_zaliczce_bez_zgody_nic_nie_wysyla(
    qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch
):
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    przechwycone: list[dict] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: przechwycone.append(k))
    ekran._wystaw()
    assert przechwycone[0]["rodzaj"] == "ZAL"

    class _Modal:
        def __init__(self, tresc, parent=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(ekran_modul, "ModalProguOssDialog", _Modal)
    wyslane: list[dict] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(k))

    ekran._blad(ekran_modul._POL_WYSTAW, OssError("x", kod="oss.prog_przesuniety"))

    assert wyslane == []
    assert zapadka_okien_bledu == []
    assert ekran._przycisk_wystaw.isEnabled() is True


def _zgoda_w_dialogu(monkeypatch, zgoda: bool) -> list[dict]:
    """Podstawia dialog potwierdzenia: `zgoda` to odpowiedź użytkownika. Zwraca listę pokazanych dialogów."""
    pokazane: list[dict] = []

    class _Dialog:
        def __init__(self, nabywca_nazwa, nabywca_nip, podglad, srodowisko, parent=None, rodzaj="faktury", *, tryb):
            pokazane.append(
                {
                    "nabywca": nabywca_nazwa,
                    "nip": nabywca_nip,
                    "podglad": podglad,
                    "srodowisko": srodowisko,
                    "rodzaj": rodzaj,
                }
            )

        def exec(self):
            return QDialog.DialogCode.Accepted if zgoda else QDialog.DialogCode.Rejected

    monkeypatch.setattr(ekran_modul, "PotwierdzenieWysylkiDialog", _Dialog)
    return pokazane


@pytest.mark.parametrize(("tryb", "stawka_pozycji"), [("vat", "23")])
def test_wybrany_tryb_vat_przekazuje_wartosc_do_adaptera(
    qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch, tryb, stawka_pozycji
):
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._tryb_vat.setCurrentText(tryb)
    # Zaliczka nie ma trybu zwolnienia (art. 113): podgląd odmawia takiej kombinacji przed dialogiem,
    # więc przekazanie trybu sprawdza się tylko dla VAT.
    ekran._pozycja_stawka.setText(stawka_pozycji)
    _zgoda_w_dialogu(monkeypatch, zgoda=True)

    zebrane: list[dict] = []

    def atrapa(cfg, conn, **kwargs):
        zebrane.append(kwargs)
        raise FakturyError("atrapa adaptera: wystawienie zatrzymane przed KSeF")

    monkeypatch.setattr(polecenia, "wystaw_zaliczke_z_formularza", atrapa)

    ekran._przycisk_wystaw.click()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert len(zebrane) == 1
    assert zebrane[0]["rodzaj"] == "ZAL"
    assert zebrane[0]["pola"]["tryb_vat"] == tryb


def test_potwierdzenie_pokazuje_kwoty_z_uslugi_i_srodowisko(
    qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch
):
    """ZAL 1 230,00 brutto przy 23 %: netto 1 000,00 i VAT 230,00 liczy usługa, okno tylko je pokazuje.
    Po zgodzie zapis idzie raz, z tym samym trybem VAT."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek, srodowisko="prod")
    _wypelnij_zaliczke(ekran)
    ekran._tryb_vat.setCurrentText("vat")
    pokazane = _zgoda_w_dialogu(monkeypatch, zgoda=True)

    zebrane: list[dict] = []

    def atrapa(cfg, conn, **kwargs):
        zebrane.append(kwargs)
        raise FakturyError("atrapa adaptera: wystawienie zatrzymane przed KSeF")

    monkeypatch.setattr(polecenia, "wystaw_zaliczke_z_formularza", atrapa)

    ekran._przycisk_wystaw.click()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert len(pokazane) == 1
    assert pokazane[0]["rodzaj"] == "faktury zaliczkowej"
    assert pokazane[0]["srodowisko"] == "prod"
    assert pokazane[0]["nip"] == _NABYWCA_NIP
    podglad = pokazane[0]["podglad"]
    assert (podglad.netto, podglad.vat, podglad.brutto) == (
        Decimal("1000.00"),
        Decimal("230.00"),
        Decimal("1230.00"),
    )
    assert len(zebrane) == 1 and zebrane[0]["pola"]["tryb_vat"] == "vat"


def test_anulowanie_potwierdzenia_nie_wystawia_zal(qtbot, watek_gotowy, monkeypatch):
    """Bez zgody w dialogu ZAL nie idzie do adaptera zapisu, faktura nie powstaje, a przycisk wraca."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek, srodowisko="prod")
    _wypelnij_zaliczke(ekran)
    ekran._tryb_vat.setCurrentText("vat")
    pokazane = _zgoda_w_dialogu(monkeypatch, zgoda=False)

    wywolania: list[dict] = []

    def atrapa(cfg, conn, **kwargs):
        wywolania.append(kwargs)
        return None

    monkeypatch.setattr(polecenia, "wystaw_zaliczke_z_formularza", atrapa)

    ekran._przycisk_wystaw.click()

    qtbot.waitUntil(lambda: len(pokazane) == 1, timeout=5000)
    qtbot.waitUntil(lambda: ekran._przycisk_wystaw.isEnabled(), timeout=5000)
    assert wywolania == []
    assert watek.conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_zgoda_w_trybie_zdalnym_owija_zapis_potwierdzeniem():
    """Przez łącze zapis z ZAL idzie jako `Potwierdzone`, czyli z `potwierdzenie=true`; lokalnie bez zmian."""
    from eliczydlo.gui.watek_zdalny import Potwierdzone, potwierdzone_w_dialogu

    class _Watek:
        def __init__(self, zdalny: bool) -> None:
            self.tryb_zdalny = zdalny

    def zapis(cfg, conn, **kwargs):
        return None

    owiniete = potwierdzone_w_dialogu(_Watek(zdalny=True), zapis)
    assert isinstance(owiniete, Potwierdzone) and owiniete.polecenie is zapis
    assert potwierdzone_w_dialogu(_Watek(zdalny=False), zapis) is zapis


def test_okno_nie_podstawia_daty_wystawienia_za_date_sprzedazy_zaliczki(
    qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch
):
    """Puste pole sprzedaży idzie do adaptera puste, a data otrzymania z formularza idzie bez zmian.
    Sprzedaż zaliczki (P_6) wyznacza adapter z daty otrzymania, a nie okno z daty wystawienia."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._tryb_vat.setCurrentText("vat")  # bez trybu odmawia już podgląd przed dialogiem
    ekran._data_otrzymania.setText("2026-08-20")
    _zgoda_w_dialogu(monkeypatch, zgoda=True)

    zebrane: list[dict] = []

    def atrapa(cfg, conn, **kwargs):
        zebrane.append(kwargs)
        raise FakturyError("atrapa adaptera: wystawienie zatrzymane przed KSeF")

    monkeypatch.setattr(polecenia, "wystaw_zaliczke_z_formularza", atrapa)

    ekran._przycisk_wystaw.click()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert len(zebrane) == 1
    assert zebrane[0]["pola"]["data_sprzedazy"] == ""
    assert zebrane[0]["data_otrzymania"] == "2026-08-20"


def test_zaliczka_wyslana_bez_numeru_ksef_nie_jest_trybem_offline(qtbot, watek_gotowy):
    """Status „wyslana” bez numeru KSeF to wysyłka w toku: okno każe nie wysyłać ponownie i nie pisze o trybie offline."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    wystawienie = SimpleNamespace(
        numer="ZAL/2026/1",
        status="wyslana",
        nr_ksef=None,
        ostrzezenia_bialej_listy=(),
        ostrzezenia_vat_ue=(),
        ostrzezenia_bezpieczenstwa=(),
        ostrzezenia_limitu_vat=(),
        ostrzezenia_terminu=(),
        ostrzezenie_pliku_upo=None,
    )

    ekran._pokaz_wystawienie(SimpleNamespace(wystawienie=wystawienie, ostrzezenie_zapisu=None))

    tekst = ekran._komunikat.text()
    assert "nie wysyłaj ponownie" in tekst
    assert "offline" not in tekst


def test_wystawienie_pokazuje_numer_ksef_i_ostrzezenia_i_czysci_dane(qtbot, watek_gotowy, zapadka_okien_bledu):
    """Po sukcesie ekran mówi numer, status, numer KSeF i ostrzeżenia jak kreator FV, a dane formularza znikają,
    żeby kolejne kliknięcie nie wysłało tych samych danych jako drugiej faktury."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._tryb_vat.setCurrentText("vat")
    ekran._okres_od.setText("2026-09-01")
    ekran._okres_do.setText("2026-09-30")
    ekran._przycisk_wystaw.setEnabled(False)
    wystawienie = SimpleNamespace(
        numer="ZAL/2026/1",
        status="Przyjęta",
        nr_ksef="7777777777-20260825-0000000000AA",
        ostrzezenia_bialej_listy=["Konto nabywcy nie jest na białej liście."],
        ostrzezenia_vat_ue=[],
        ostrzezenia_bezpieczenstwa=[],
        ostrzezenia_limitu_vat=[],
        ostrzezenia_terminu=[],
        ostrzezenie_pliku_upo=None,
    )
    wynik = SimpleNamespace(
        wystawienie=wystawienie,
        odmowa_kpir=None,
        nie_dokonczono=None,
        ostrzezenie_zapisu="Zapis w KPiR po terminie.",
    )

    ekran._wynik_gotowy(ekran_modul._POL_WYSTAW, wynik)

    assert "ZAL/2026/1" in ekran._komunikat.text()
    assert "Przyjęta" in ekran._komunikat.text()
    assert "7777777777-20260825-0000000000AA" in ekran._komunikat.text()
    assert [(o.metoda, o.tytul) for o in zapadka_okien_bledu.statyczne] == [
        ("warning", "Faktura wystawiona: ostrzeżenia")
    ]
    tekst_ostrzezen = zapadka_okien_bledu.statyczne[0].tekst
    assert "Konto nabywcy nie jest na białej liście." in tekst_ostrzezen
    assert "Zapis w KPiR po terminie." in tekst_ostrzezen
    assert ekran._przycisk_wystaw.isEnabled() is True
    assert ekran._nip.text() == ""
    assert ekran._pozycja_cena.text() == ""
    assert ekran._tryb_vat.currentText() == ""
    assert (ekran._okres_od.text(), ekran._okres_do.text()) == ("", "")


def test_wystawienie_pokazuje_ostrzezenie_pliku_upo(qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch):
    """ZAL przyjęta w KSeF, a zapis UPO na dysk nie wyszedł. Okno ma to pokazać jak kreator FV i CLI,
    bo bez tego użytkownik nie wie, że UPO nie ma. Przed poprawką lista ostrzeżeń pomijała to pole."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._tryb_vat.setCurrentText("vat")
    monkeypatch.setattr(ekran, "_odswiez_zaliczki", lambda: None)
    wystawienie = SimpleNamespace(
        numer="ZAL/2026/4",
        status="Przyjęta",
        nr_ksef="7777777777-20260825-0000000000DD",
        ostrzezenia_bialej_listy=[],
        ostrzezenia_vat_ue=[],
        ostrzezenia_bezpieczenstwa=[],
        ostrzezenia_limitu_vat=[],
        ostrzezenia_terminu=[],
        ostrzezenie_pliku_upo="Brak miejsca na dysku.",
    )
    wynik = SimpleNamespace(wystawienie=wystawienie, odmowa_kpir=None, nie_dokonczono=None, ostrzezenie_zapisu=None)

    ekran._wynik_gotowy(ekran_modul._POL_WYSTAW, wynik)

    assert [(o.metoda, o.tytul) for o in zapadka_okien_bledu.statyczne] == [
        ("warning", "Faktura wystawiona: ostrzeżenia")
    ]
    assert "Plik UPO nie zapisany (wystawienie zostaje): Brak miejsca na dysku." in zapadka_okien_bledu.statyczne[0].tekst


def test_po_wystawieniu_zaliczki_lista_bez_przychodu_sie_odswieza(
    qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch
):
    """N4: po udanym wystawieniu ZAL ekran czyta listę zaliczek bez przychodu od nowa, więc nowa zaliczka
    pojawia się na niej bez zamykania okna. Przed poprawką odświeżenie nie było zlecane ani po sukcesie,
    ani po zastrzeżeniu KSeF, więc lista pokazywała stan sprzed wystawienia."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._tryb_vat.setCurrentText("vat")
    wywolania: list[None] = []
    monkeypatch.setattr(ekran, "_odswiez_zaliczki", lambda: wywolania.append(None))
    wystawienie = SimpleNamespace(
        numer="ZAL/2026/2",
        status="Przyjęta",
        nr_ksef="7777777777-20260825-0000000000BB",
        ostrzezenia_bialej_listy=[],
        ostrzezenia_vat_ue=[],
        ostrzezenia_bezpieczenstwa=[],
        ostrzezenia_limitu_vat=[],
        ostrzezenia_terminu=[],
        ostrzezenie_pliku_upo=None,
    )
    wynik = SimpleNamespace(wystawienie=wystawienie, odmowa_kpir=None, nie_dokonczono=None, ostrzezenie_zapisu=None)

    ekran._wynik_gotowy(ekran_modul._POL_WYSTAW, wynik)

    assert len(wywolania) == 1


def test_wynik_cudzego_ekranu_nie_ogasza_wystawienia(qtbot, watek_gotowy, zapadka_okien_bledu):
    """Wynik innego ekranu, który dociera przez wspólny sygnał, nie wpisuje „Dokument wystawiony.” i nie
    odblokowuje przycisku wystawienia."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    ekran._przycisk_wystaw.setEnabled(False)

    ekran._wynik_gotowy("faktury_sprzedazy_lista", object())

    assert ekran._komunikat.text() == ""
    assert ekran._przycisk_wystaw.isEnabled() is False
    assert len(zapadka_okien_bledu) == 0


def test_blad_listy_nie_zdejmuje_blokady_po_wysylce_z_niepelnym_zapisem(
    qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch
):
    """ZAL poszła do KSeF, a zapis nie jest pełny (`nie_dokonczono`), więc „Wystaw dokument” zostaje wyłączony.
    Lista zaliczek zlecana po wysyłce kończy się błędem. Wcześniej `_blad` włączał przycisk po każdym błędzie,
    a drugie kliknięcie wysłało drugą fakturę z nowym numerem."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._tryb_vat.setCurrentText("vat")
    ekran._przycisk_wystaw.setEnabled(False)
    monkeypatch.setattr(ekran, "_odswiez_zaliczki", lambda: None)
    wystawienie = SimpleNamespace(
        numer="ZAL/2026/3",
        status="Przyjęta",
        nr_ksef="7777777777-20260825-0000000000CC",
        ostrzezenia_bialej_listy=[],
        ostrzezenia_vat_ue=[],
        ostrzezenia_bezpieczenstwa=[],
        ostrzezenia_limitu_vat=[],
        ostrzezenia_terminu=[],
        ostrzezenie_pliku_upo=None,
    )
    wynik = SimpleNamespace(
        wystawienie=wystawienie,
        odmowa_kpir=None,
        nie_dokonczono="Eksport nie dokończony.",
        ostrzezenie_zapisu=None,
    )
    ekran._wynik_gotowy(ekran_modul._POL_WYSTAW, wynik)
    assert ekran._przycisk_wystaw.isEnabled() is False

    ekran._blad(ekran_modul._POL_LISTA, FakturyError("Lista zaliczek bez przychodu nie wczytała się."))

    assert ekran._przycisk_wystaw.isEnabled() is False
    assert len(zapadka_okien_bledu) >= 1


def test_wynik_nierozstrzygniety_wystawienia_zostawia_przycisk_wylaczony(qtbot, watek_gotowy, zapadka_okien_bledu):
    """Okno zdalne: `WynikNierozstrzygniety` po zleceniu ZAL zostawia „Wystaw dokument” wyłączony, jak w
    kreatorze faktury, bo zapis mógł dojść do serwera. Błąd podglądu (bez zapisu) nadal przycisk włącza."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    ekran._przycisk_wystaw.setEnabled(False)

    ekran._blad(
        ekran_modul._POL_WYSTAW,
        WynikNierozstrzygniety("Brak odpowiedzi serwera.", command_id="cmd-1", podmiot="1122003017", nazwa="wystaw"),
    )
    assert ekran._przycisk_wystaw.isEnabled() is False
    assert "NIE WIADOMO" in ekran._komunikat.text()

    ekran._blad(ekran_modul._POL_PODGLAD, FakturyError("Podgląd kwot nie powiódł się."))
    assert ekran._przycisk_wystaw.isEnabled() is True


def test_zerwana_wysylka_zaliczki_blokuje_przycisk_i_mowi_nie_wiadomo(qtbot, watek_gotowy, zapadka_okien_bledu):
    """Zerwane połączenie przy wystawieniu ZAL: przycisk zostaje wyłączony, a komunikat mówi NIE WIADOMO
    i odsyła do „Przerwane wysyłki”. Surowy wyjątek transportu nie idzie do okna błędu."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    ekran._przycisk_wystaw.setEnabled(True)

    ekran._blad(ekran_modul._POL_WYSTAW, httpx.ReadTimeout("x"))

    assert ekran._przycisk_wystaw.isEnabled() is False
    assert "NIE WIADOMO" in ekran._komunikat.text()
    assert "Przerwane wysyłki" in ekran._komunikat.text()
    assert zapadka_okien_bledu == []


def test_zapis_zal_zawija_polecenie_w_potwierdzenie_z_dialogu(qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch):
    """Zapis ZAL idzie przez `potwierdzone_w_dialogu`. W oknie zdalnym wątek bez tego odmawia (`okno.brak_potwierdzenia`),
    więc ekran musi przekazać polecenie właśnie tą funkcją i dopiero po zgodzie w dialogu."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._tryb_vat.setCurrentText("vat")
    _zgoda_w_dialogu(monkeypatch, zgoda=True)

    def atrapa(cfg, conn, **kwargs):
        raise FakturyError("atrapa adaptera: wystawienie zatrzymane przed KSeF")

    monkeypatch.setattr(polecenia, "wystaw_zaliczke_z_formularza", atrapa)
    owiniete: list[tuple[object, object]] = []

    def zawijaj(watek_polecenia, polecenie):
        owiniete.append((watek_polecenia, polecenie))
        return polecenie

    monkeypatch.setattr(ekran_modul, "potwierdzone_w_dialogu", zawijaj)

    ekran._przycisk_wystaw.click()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert owiniete == [(watek, atrapa)]


def test_wykonanie_zestawu_zaliczek_idzie_jedna_krotka_i_wynik_pokazuje_wszystkie(qtbot, watek_gotowy, monkeypatch):
    """Dwie zaliczki zaznaczone razem na liście trafiają do usługi jedną krotką id, tak jak w CLI i na stronie.
    Wynik pokazuje numery obu zaliczek zestawu."""
    from eliczydlo.uslugi.faktury import WykonanaZaliczka, WynikWykonaniaZaliczki

    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    ekran._pokaz_zaliczki(
        [SimpleNamespace(numer="ZAL/2026/1", faktura_id=11), SimpleNamespace(numer="ZAL/2026/2", faktura_id=12)]
    )
    ekran._wykonanie_zaliczka.selectAll()
    ekran._wykonanie_data.setText("2026-04-20")
    przekazane: list[tuple[object, object]] = []

    def atrapa(cfg, conn, zaliczki_ids, *, data_wykonania, kontekst):
        przekazane.append((zaliczki_ids, data_wykonania))
        return WynikWykonaniaZaliczki(
            zaliczki=(
                WykonanaZaliczka(faktura_id=11, numer="ZAL/2026/1", kpir_wpis_id=1, netto=Decimal("500.00")),
                WykonanaZaliczka(faktura_id=12, numer="ZAL/2026/2", kpir_wpis_id=2, netto=Decimal("500.00")),
            ),
            netto=Decimal("1000.00"),
            eksport=[],
        )

    monkeypatch.setattr(polecenia, "zaksieguj_wykonanie_zaliczki", atrapa)
    ekran._zapisz_wykonanie()

    qtbot.waitUntil(lambda: "ZAL/2026/2" in ekran._komunikat_wykonania.text(), timeout=5000)
    assert przekazane == [((11, 12), date(2026, 4, 20))]
    assert "ZAL/2026/1, ZAL/2026/2" in ekran._komunikat_wykonania.text()


def test_rozliczenie_niesie_termin_z_formularza_do_zlecenia(qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch):
    """ROZ w księgach spółki: termin płatności z pola trafia do zlecenia, bo adapter bez niego odmawia
    (`ksiegi.termin_niewskazany`) przed numerem."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("ROZ"))
    ekran._termin.setText("2026-09-30")

    def atrapa_podgladu(cfg, conn, **kwargs):
        raise FakturyError("atrapa podglądu: zatrzymane przed oknem potwierdzenia")

    monkeypatch.setattr(polecenia, "podsumuj_zaliczkowa_z_formularza", atrapa_podgladu)

    ekran._wystaw()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert ekran._zlecenie["rodzaj"] == "ROZ"
    assert ekran._zlecenie["termin"] == "2026-09-30"


def test_rozliczenie_okresowe_niesie_flage_w_polach_zlecenia(qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch):
    """Znacznik usługi okresowej z okna (art. 14 ust. 1e PIT) idzie w `pola` i podglądu, i zapisu ROZ, tak jak
    w CLI i na stronie. Pusta data sprzedaży zostaje pusta: odmawia adapter, a okno nie podstawia wystawienia."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("ROZ"))
    ekran._zaliczki.setText("ZAL/2026/1")
    ekran._usluga_okresowa.setChecked(True)

    def atrapa_podgladu(cfg, conn, **kwargs):
        raise FakturyError("atrapa podglądu: zatrzymane przed oknem potwierdzenia")

    monkeypatch.setattr(polecenia, "podsumuj_zaliczkowa_z_formularza", atrapa_podgladu)

    ekran._wystaw()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert ekran._zlecenie["pola"]["usluga_okresowa"] is True
    assert ekran._zlecenie["pola"]["data_sprzedazy"] == ""


def _biala_lista(request: httpx.Request) -> httpx.Response:
    """Mock białej listy dla nabywcy testowego. Inne zapytania (KSeF) nie mają prawa paść: tryb offline."""
    if "/api/search/nip/" not in request.url.path:
        raise AssertionError(f"Tryb offline nie miał prawa dotknąć KSeF: {request.method} {request.url.path}")
    return httpx.Response(
        200,
        json={
            "result": {
                "requestId": "GUI-BL-1",
                "requestDateTime": "2026-08-25T09:00:00",
                "subject": {
                    "name": "Nabywca Testowy",
                    "statusVat": "Czynny",
                    "workingAddress": "ul. Nabywcy 5, 00-002 Testowo",
                    "accountNumbers": [],
                },
            }
        },
    )


def _zaliczka_w_bazie(cfg, sciezka_bazy) -> None:
    """ROZ potrzebuje zapisanej ZAL 123,00 zł brutto. Zapisuje ją adapter, ta sama droga co okno, na osobnym
    połączeniu, bo wątek bazy trzyma swoje."""
    conn = db.polacz(sciezka_bazy)
    try:
        with httpx.Client(transport=httpx.MockTransport(_biala_lista)) as klient:
            klienci_polecenia.wystaw_zaliczke_z_formularza(
                cfg,
                conn,
                kontekst=kontekst_testowy("zaliczka w oknie"),
                rodzaj="ZAL",
                rok=2026,
                nabywca_nip=_NABYWCA_NIP,
                srodowisko="test",
                pola={
                    "data_wystawienia": "2026-08-25",
                    "data_sprzedazy": "",
                    "miejsce_wystawienia": "Warszawa",
                    "sprzedawca_adres_l1": "ul. Testowa 1",
                    "sprzedawca_adres_l2": "00-001 Testowo",
                    "nabywca_nazwa": "Nabywca Testowy",
                    "nabywca_adres_l1": "ul. Nabywcy 5",
                    "nabywca_adres_l2": "00-002 Testowo",
                    "tryb_vat": "vat",
                    "usluga_budowlana": False,
                    "jst": False,
                    "gv": False,
                },
                pozycje=[
                    {
                        "nazwa": "Projekt",
                        "ilosc": "1",
                        "jm": "szt",
                        "cena_netto": "1000,00",
                        "stawka_vat": "23",
                        "zalacznik_15": False,
                    }
                ],
                kwota_zaplaty="123,00",
                stawka="23",
                data_otrzymania="2026-08-25",
                tryb="offline",
                http=klient,
            )
    finally:
        conn.close()


def test_rozliczenie_z_art19a_i_terminem_dochodzi_do_dialogu_potwierdzenia(
    qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch, tmp_path
):
    """Bez atrapy podglądu: ROZ z usługą z art. 19a i terminem płatności przechodzi przez prawdziwą usługę
    podglądu i otwiera dialog z kwotami. Liczba ręcznie: zamówienie 1000,00 zł netto (VAT 230,00, brutto 1230,00)
    minus ZAL 123,00 zł brutto (netto 100,00, VAT 23,00) daje netto 900,00, VAT 207,00, brutto 1107,00.
    Bez zgody w dialogu nic nie powstaje i przycisk wraca. Bez przekazania terminu do podglądu okno kończy
    się błędem zamiast dialogu."""
    cfg, watek = watek_gotowy
    _zaliczka_w_bazie(cfg, tmp_path / "test.db")
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("ROZ"))
    ekran._tryb_vat.setCurrentText("vat")
    ekran._pozycja_cena.setText("1000,00")
    ekran._zaliczki.setText("ZAL/2026/1")
    ekran._usluga_art19a_5pkt4.setChecked(True)
    ekran._data_sprzedazy.setText("2026-09-30")
    ekran._okres_od.setText("2026-09-01")
    ekran._okres_do.setText("2026-09-30")
    ekran._termin.setText("2026-09-30")
    pokazane = _zgoda_w_dialogu(monkeypatch, zgoda=False)

    ekran._przycisk_wystaw.click()

    qtbot.waitUntil(lambda: len(pokazane) == 1, timeout=5000)
    assert len(zapadka_okien_bledu) == 0
    assert pokazane[0]["rodzaj"] == "faktury rozliczeniowej"
    podglad = pokazane[0]["podglad"]
    assert (podglad.netto, podglad.vat, podglad.brutto) == (
        Decimal("900.00"),
        Decimal("207.00"),
        Decimal("1107.00"),
    )
    qtbot.waitUntil(lambda: ekran._przycisk_wystaw.isEnabled(), timeout=5000)
    assert watek.conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy WHERE seria = 'ROZ'").fetchone()[0] == 0


def test_wystaw_w_trybie_zdalnym_wysyla_potwierdzone_z_ekranu(qtbot, watek_gotowy, monkeypatch):
    """R058#5: sprawdza to, co ekran zaliczek faktycznie zleca wątkowi, a nie pomocnika `potwierdzone_w_dialogu`.
    Ekran owija wystawienie w `Potwierdzone` dopiero w `_pokaz_potwierdzenie`. Bez tego okno zdalne odmawia
    każdego wystawienia ZAL, więc wysłane polecenie musi być owinięte. Podgląd i wystawienie idą do rejestratora,
    a nie do wątku, więc wynik jest synchroniczny."""
    from eliczydlo.gui.watek_zdalny import Potwierdzone

    cfg, watek = watek_gotowy
    monkeypatch.setattr(watek, "tryb_zdalny", True)
    ekran = _ekran(qtbot, cfg, watek, srodowisko="prod")
    _wypelnij_zaliczke(ekran)
    ekran._tryb_vat.setCurrentText("vat")
    _zgoda_w_dialogu(monkeypatch, zgoda=True)

    wyslane: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))

    ekran._przycisk_wystaw.click()
    assert len(wyslane) == 1 and wyslane[0][1] == ekran_modul._POL_PODGLAD
    ekran._pokaz_potwierdzenie(SimpleNamespace(ostrzezenie_9a=None))

    assert len(wyslane) == 2
    _watek, id_polecenia, polecenie = wyslane[1]
    assert id_polecenia == ekran_modul._POL_WYSTAW
    assert isinstance(polecenie, Potwierdzone)
    assert polecenie.polecenie is polecenia.wystaw_zaliczke_z_formularza


def _odrzucona_w_bazie(sciezka_bazy, *, seria: str, numer: str) -> int:
    """Faktura odrzucona przez KSeF, bez zastępstwa, serii `seria`. Ręcznie: netto 1000,00 zł, VAT 230,00 zł,
    brutto 1230,00 zł, data 2026-05-20."""
    polaczenie = sqlite3.connect(sciezka_bazy)
    try:
        kursor = polaczenie.execute(
            """
            INSERT INTO faktura_sprzedazy (
                numer, rok, nr_w_roku, status, data_wystawienia, data_sprzedazy,
                sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
                tryb_vat, netto, vat, brutto, nr_ksef, seria, tryb_wystawienia
            ) VALUES (
                ?, 2026, 1, 'odrzucona', '2026-05-20', '2026-05-20',
                '1122003017', '1111111111', 'Nabywca Testowy', 'ul. Testowa 2, Kraków',
                'vat', '1000.00', '230.00', '1230.00', NULL, ?, 'online'
            )
            """,
            (numer, seria),
        )
        polaczenie.commit()
        return int(kursor.lastrowid)
    finally:
        polaczenie.close()


def test_lista_zastepowanych_zal_czyta_odrzucona_przez_prawdziwy_watek(qtbot, watek_gotowy, zapadka_okien_bledu, tmp_path):
    """Okno zaliczek pokazuje odrzuconą ZAL w liście „zastępuje”. Lista idzie przez wątek bazy, bez atrapy.
    Ręcznie: jedna odrzucona ZAL, więc lista ma dwie pozycje: „Nie zastępuje żadnej” i ta faktura. Przed poprawką
    wątek odpowiada TypeError i lista zostaje z jedną pozycją, a okno błędu się otwiera."""
    cfg, watek = watek_gotowy
    _odrzucona_w_bazie(tmp_path / "test.db", seria="ZAL", numer="ZAL/2026/1")
    ekran = _ekran(qtbot, cfg, watek)
    ekran.show()
    qtbot.waitUntil(lambda: ekran._zastepuje_zal.count() == 2, timeout=5000)
    assert not zapadka_okien_bledu and not zapadka_okien_bledu.statyczne


def test_lista_zastepowanych_pokazuje_tylko_serie_zgodna_z_rodzajem(qtbot, watek_gotowy, zapadka_okien_bledu):
    """Przy ZAL widać tylko listę ZAL, przy ROZ tylko listę ROZ. Lista drugiego rodzaju jest ukryta.
    Ręcznie: rodzaj domyślny to ZAL, więc ukryta jest lista ROZ; po przełączeniu na ROZ ukryta jest lista ZAL."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    assert ekran._rodzaj.currentData() == "ZAL"
    assert ekran._zastepuje_roz.isHidden() and not ekran._zastepuje_zal.isHidden()
    ekran._rodzaj.setCurrentIndex(ekran._rodzaj.findData("ROZ"))
    assert ekran._zastepuje_zal.isHidden() and not ekran._zastepuje_roz.isHidden()


def test_wybor_z_listy_innego_rodzaju_blokuje_wysylke_w_oknie(qtbot, watek_gotowy, zapadka_okien_bledu):
    """Zaznaczona odrzucona ROZ przy rodzaju ZAL: wysyłka nie rusza, okno mówi, dlaczego. Ręcznie: jedna
    odrzucona ROZ (id 7), rodzaj ZAL, więc zlecenie nie powstaje i żaden zapis nie idzie do KSeF."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    ekran._pokaz_odrzucone(
        [
            SimpleNamespace(
                faktura_id=7, numer="ROZ/2026/1", nabywca_nazwa="Nabywca", brutto="1230.00",
                seria="ROZ", do_zalatwienia=True,
            )
        ]
    )
    ekran._zastepuje_roz.setCurrentIndex(ekran._zastepuje_roz.findData(7))
    ekran._wystaw()
    assert len(zapadka_okien_bledu.statyczne) == 1
    assert ekran._zlecenie is None


def test_wybor_zastepowanej_przezywa_odswiezenie_listy(qtbot, watek_gotowy, zapadka_okien_bledu, tmp_path):
    """Odświeżenie listy (po powrocie na ekran albo po innym zleceniu) nie zeruje wyboru. Ręcznie: wybrana odrzucona
    ZAL, po odświeżeniu nadal wybrana. Przed poprawką `_pokaz_odrzucone` czyścił obie listy, więc wybór wracał do
    „Nie zastępuje żadnej”."""
    cfg, watek = watek_gotowy
    id_zal = _odrzucona_w_bazie(tmp_path / "test.db", seria="ZAL", numer="ZAL/2026/1")
    ekran = _ekran(qtbot, cfg, watek)
    odpowiedzi: list[bool] = []
    oryginal = ekran._pokaz_odrzucone

    def zapamietaj(odrzucone) -> None:
        oryginal(odrzucone)
        odpowiedzi.append(True)

    ekran._pokaz_odrzucone = zapamietaj
    ekran.show()
    qtbot.waitUntil(lambda: len(odpowiedzi) == 1, timeout=5000)
    ekran._zastepuje_zal.setCurrentIndex(ekran._zastepuje_zal.findData(id_zal))

    ekran._odswiez_zaliczki()
    qtbot.waitUntil(lambda: len(odpowiedzi) == 2, timeout=5000)

    assert ekran._zastepuje_zal.currentData() == id_zal
    assert not zapadka_okien_bledu


def test_po_wystawieniu_wybor_i_potwierdzenie_daty_sie_czyszcza(qtbot, watek_gotowy, zapadka_okien_bledu):
    """Po wystawieniu formularz jest pusty: zastępowana i potwierdzenie innej daty wracają do stanu domyślnego,
    żeby nie przeszły na następny dokument. Ręcznie: wybór i zaznaczone potwierdzenie przed czyszczeniem,
    po czyszczeniu „Nie zastępuje żadnej” i pole odznaczone."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    ekran._pokaz_odrzucone(
        [SimpleNamespace(faktura_id=9, numer="ZAL/2026/2", nabywca_nazwa="N", brutto="123.00", seria="ZAL", do_zalatwienia=True)]
    )
    ekran._zastepuje_zal.setCurrentIndex(ekran._zastepuje_zal.findData(9))
    ekran._potwierdzam_zmiane_daty.setChecked(True)

    ekran._wyczysc_dane()

    assert ekran._zastepuje_zal.currentData() is None
    assert not ekran._potwierdzam_zmiane_daty.isChecked()
    assert not zapadka_okien_bledu
