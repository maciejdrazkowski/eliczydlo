"""Ekran Faktury zakupu — przycisk decyzji „nie księguję" (migracja 0039).
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`.

Trzy rzeczy dowodzone tutaj i nigdzie indziej:

1. Okno woła DOKŁADNIE tę funkcję usługową, którą woła wiersz poleceń
   (reguła 4). Nie „równoważną", nie „swoją wersję" — tę samą.
2. Pusty powód NIE WOŁA usługi. Reguła 5 obowiązuje także wtedy, gdy
   pole jest puste przez roztargnienie, nie przez upór.
3. Po przełączeniu podmiotu stan przycisku jest WYLICZONY, nie
   zapamiętany — klasa błędu „martwe przyciski",
   w którym
   ten ekran jest jednym z czterech potwierdzonych.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QDialog

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import dialogi_ksef as dialogi_ksef_modul
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import faktury_zakup as ekran_modul
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import ksef as uslugi_ksef

_NIP = "1122003017"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": _NIP, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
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


def _wstaw_fakture_zakupu(conn: sqlite3.Connection, *, faktura_id: int = 1) -> None:
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            status_walidacji_xsd
        ) VALUES (?, ?, 'FV/ZAKUP/1', '1112223344', 'Dostawca Testowy', ?,
                  '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                  '1000.00', '230.00', '1230.00', 'PLN', 'zakup.xml', 'ok')
        """,
        (faktura_id, f"KSEF-ZAKUP-{faktura_id}", _NIP),
    )
    conn.commit()


def _ekran(qtbot, cfg, watek, pomost_zadan) -> EkranFakturyZakupu:
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test", entity_id=_NIP)
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran.odswiez()
    return ekran


def _zaznacz_pierwszy(ekran: EkranFakturyZakupu) -> None:
    ekran._tabela.selectRow(0)


class _DialogZPowodem(QDialog):
    """Podstawiony `PominFaktureZakupuDialog` — zwraca zadany powód bez
    otwierania okna. Podmiana idzie przez moduł EKRANU, nie przez moduł
    dialogów: ekran zaimportował klasę do własnej przestrzeni nazw."""

    powod_do_zwrotu = "wydatek prywatny"
    wynik = QDialog.DialogCode.Accepted

    def __init__(self, wiersz, parent=None) -> None:
        super().__init__(parent)
        self.wiersz = wiersz

    def exec(self):  # type: ignore[override]
        return self.wynik

    def powod(self) -> str:
        return self.powod_do_zwrotu


def test_przycisk_wola_te_sama_funkcje_uslugowa_co_cli(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Reguła 4 mierzona MIEJSCEM podmiany: podstawiona zostaje funkcja
    w `uslugi.ksef` — ta sama, którą woła handler CLI
    `_polecenie_ksef_pomin`. Gdyby okno miało własną drogę do bazy,
    podmiana w `uslugi.ksef` nie zostawiłaby tu ani jednego wywołania."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)

    wolania: list[tuple] = []

    def _przechwyc(cfg_, conn_, faktura_id, *, powod, kontekst):
        wolania.append((faktura_id, powod))
        return cfg_.sciezka("eksport") / "faktury-zakup.csv"

    monkeypatch.setattr(uslugi_ksef, "pomin_fakture_zakupu", _przechwyc)
    monkeypatch.setattr(ekran_modul, "PominFaktureZakupuDialog", _DialogZPowodem)

    # Pominięcie (i cofnięcie) odświeża listę, reguły i propozycje, więc czekamy na komplet.
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_POMIN,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran._przycisk_pomin.click()

    assert wolania == [(1, "wydatek prywatny")]


def test_pusty_powod_nie_wola_uslugi(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)

    # Zlecenie idzie przez `ekran._kontekst.wyslij` synchronicznie, w wątku GUI. Szpieg na usłudze
    # biegnie w wątku bazy, więc asercja mogłaby przejść, zanim zlecenie w ogóle wystartuje.
    zlecone: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecone.append((a, k)))

    class _DialogPusty(_DialogZPowodem):
        # Prawdziwy `powod()` zwraca obcięty tekst, więc pusty powód to "".
        powod_do_zwrotu = ""

    monkeypatch.setattr(ekran_modul, "PominFaktureZakupuDialog", _DialogPusty)
    ekran._przycisk_pomin.click()

    assert zlecone == []
    assert ekran._zajety is False


def test_anulowanie_dialogu_nie_wola_uslugi(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)

    # Jak w teście pustego powodu: szpieg na `ekran._kontekst.wyslij`, bo zlecenie idzie synchronicznie.
    zlecone: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecone.append((a, k)))

    class _DialogAnulowany(_DialogZPowodem):
        wynik = QDialog.DialogCode.Rejected

    monkeypatch.setattr(ekran_modul, "PominFaktureZakupuDialog", _DialogAnulowany)
    ekran._przycisk_pomin.click()

    assert zlecone == []
    assert ekran._zajety is False


def test_droga_powrotna_istnieje_w_oknie(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Ekran, który wchodzi w stan i sam z niego nie wychodzi, zmusza
    właściciela do otwarcia konsoli po pomyłkowym kliknięciu. Ten sam
    przycisk, druga etykieta, druga funkcja usługowa."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    watek.conn.execute(
        "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) "
        "VALUES (1, 'wydatek prywatny')"
    )
    watek.conn.commit()

    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)
    assert ekran._przycisk_pomin.text() == ekran_modul._ETYKIETA_COFNIJ
    assert ekran._przycisk_pomin.isEnabled() is True
    assert ekran._przycisk_zaksieguj.isEnabled() is False

    wolania: list[int] = []

    def _przechwyc(cfg_, conn_, faktura_id, *, kontekst):
        wolania.append(faktura_id)
        return cfg_.sciezka("eksport") / "faktury-zakup.csv"

    monkeypatch.setattr(uslugi_ksef, "cofnij_pominiecie", _przechwyc)
    # Pominięcie (i cofnięcie) odświeża listę, reguły i propozycje, więc czekamy na komplet.
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_POMIN,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_REGULY,
        ekran_modul._POL_PROPOZYCJE_REGUL,
        timeout=5000,
    ):
        ekran._przycisk_pomin.click()

    assert wolania == [1]


def test_etykieta_i_stan_przycisku_ida_za_wierszem(qtbot, watek_gotowy, pomost_zadan):
    """Bez zaznaczenia przycisk jest wyłączony i nosi etykietę
    domyślną — nie „Jednak księguję" po poprzednim wierszu."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)

    assert ekran._przycisk_pomin.isEnabled() is False
    assert ekran._przycisk_pomin.text() == ekran_modul._ETYKIETA_POMIN

    _zaznacz_pierwszy(ekran)
    assert ekran._przycisk_pomin.isEnabled() is True
    assert ekran._przycisk_pomin.text() == ekran_modul._ETYKIETA_POMIN


def test_po_zmianie_podmiotu_stan_przyciskow_jest_wyliczony_nie_zapamietany(
    qtbot, watek_gotowy, pomost_zadan
):
    """Klasa błędu „martwe przyciski". Przed zmianą
    ekran włączał przyciski w dwóch miejscach naraz i po przełączeniu
    podmiotu zostawał z włączonym przyciskiem pod fakturę, której już
    nie ma na liście."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)
    assert ekran._przycisk_pomin.isEnabled() is True

    ekran._podmiot_zmieniony("9999999999")

    assert ekran._model.rowCount() == 0
    assert ekran._przycisk_pomin.isEnabled() is False
    assert ekran._przycisk_pomin.text() == ekran_modul._ETYKIETA_POMIN
    assert ekran._przycisk_zaksieguj.isEnabled() is False
    assert ekran._przycisk_xml.isEnabled() is False


def test_dialog_powodu_blokuje_zatwierdzenie_przy_pustym_polu(qtbot):
    """Sprawdzenie samego dialogu, bez ekranu: przycisk „Zapisz decyzję"
    włącza się dopiero przy niepustej treści."""
    from PySide6.QtWidgets import QDialogButtonBox

    from eliczydlo.ksef.widok import WierszFakturyZakupu

    wiersz = WierszFakturyZakupu(
        id=1,
        nr_ksef="KSEF-1",
        numer_faktury="FV/1",
        sprzedawca_nip="1112223344",
        sprzedawca_nazwa="Dostawca",
        data_wystawienia="2026-08-01",
        data_trwalego_zapisu="2026-08-01",
        netto=Decimal("100.00"),
        vat=Decimal("23.00"),
        brutto=Decimal("123.00"),
        status_walidacji_xsd="ok",
        status_ksiegowania="niezaksiegowana",
        status_opis="niezaksięgowana",
        sciezka_xml="x.xml",
        mozna_zaksiegowac=True,
    )
    dialog = dialogi_ksef_modul.PominFaktureZakupuDialog(wiersz)
    qtbot.addWidget(dialog)
    ok = dialog._przyciski.button(QDialogButtonBox.StandardButton.Ok)

    assert ok.isEnabled() is False
    dialog._pole_powod.setText("   ")
    assert ok.isEnabled() is False
    dialog._pole_powod.setText("wydatek prywatny")
    assert ok.isEnabled() is True
    assert dialog.powod() == "wydatek prywatny"


def _odmowa_zamknietego_miesiaca(*_args, **_kwargs):
    raise NieprawidloweDaneError(
        "Miesiąc 2026-08 jest zamknięty, więc pominięcia nie wolno zmienić.", kod="test.miesiac_zamkniety"
    )


def test_odmowa_pominiecia_zdejmuje_zaslone_i_odblokowuje_przycisk(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Usługa odmawia pominięcia (miesiąc zamknięty). Okno pokazuje błąd, zasłona schodzi i przycisk
    „Nie księguję" wraca. Bez tego ekran zostaje martwy do restartu."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)
    monkeypatch.setattr(uslugi_ksef, "pomin_fakture_zakupu", _odmowa_zamknietego_miesiaca)
    monkeypatch.setattr(ekran_modul, "PominFaktureZakupuDialog", _DialogZPowodem)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_pomin.click()

    assert len(zapadka_okien_bledu) == 1
    assert ekran._zajety is False
    assert ekran._zaslona.isHidden()
    _zaznacz_pierwszy(ekran)
    assert ekran._przycisk_pomin.isEnabled() is True
    assert ekran._przycisk_pomin.text() == ekran_modul._ETYKIETA_POMIN


def test_odmowa_cofniecia_pominiecia_zdejmuje_zaslone_i_odblokowuje_przycisk(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Usługa odmawia cofnięcia pominięcia. Zasłona schodzi, a przycisk wraca z etykietą „Jednak księguję"."""
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    watek.conn.execute(
        "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) VALUES (1, 'wydatek prywatny')"
    )
    watek.conn.commit()
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_pierwszy(ekran)
    monkeypatch.setattr(uslugi_ksef, "cofnij_pominiecie", _odmowa_zamknietego_miesiaca)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_pomin.click()

    assert len(zapadka_okien_bledu) == 1
    assert ekran._zajety is False
    assert ekran._zaslona.isHidden()
    _zaznacz_pierwszy(ekran)
    assert ekran._przycisk_pomin.isEnabled() is True
    assert ekran._przycisk_pomin.text() == ekran_modul._ETYKIETA_COFNIJ
