"""Okno „Dodaj fakturę zagraniczną" na ekranie Faktury zakupu (import usług).
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`.

Dane to faktura DA-0001 (Dostawca Alfa Ireland, 180,00 EUR, kurs 4,3100,
tabela 173/A/NBP/2026); oczekiwane kwoty policzone ręcznie, jak w
`test_zakupy_zagraniczne.py`: 180,00 × 4,3100 = 775,80 zł, VAT 23% =
178,43 zł. Test klika przycisk ekranu i wypełnia prawdziwy dialog (mockowany
jest wyłącznie `.exec`, pętla modalna zawiesiłaby bieg); asercje czytają
bazę świeżym połączeniem i treść przechwyconego `QMessageBox`."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import inspect
from datetime import date
from decimal import Decimal

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QDialog, QInputDialog, QLabel, QMessageBox

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from types import SimpleNamespace

from eliczydlo.gui import dialogi_ksef as dialogi_ksef_modul
from eliczydlo.gui.screens import faktury_zakup as ekran_modul
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import polecenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef import widok as ksef_widok
from tests.conftest import oznacz_podmiot, oznacz_profil_vat
from tests.test_jpk_v7m import _zapisz_config

_NUMER = "DA-0001"
_POL_ZAGRANICZNY = "faktury_zakupu_zagraniczny"
_POL_KOREKTA_IMPORTU = "faktury_zakupu_korekta_importu"
_ADRES_DOSTAWCY = "Ermou 10, 10563 Athens"


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _z_dysku(sciezka_bazy, odczyt):
    """Świeże, krótkotrwałe połączenie (patrz `_z_dysku` w
    `test_gui_faktury_zakup.py`): `watek.conn` należy do wątku roboczego, a
    handler wyniku sam zleca kolejne zadanie (odświeżenie listy)."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def _wypelnij_dialog(dialog, *, z_kursem: bool, kolumna: str = "15", srodek: bool = False) -> None:
    dialog._numer.setText(_NUMER)
    dialog._dostawca.setText("Dostawca Alfa Ireland, Limited")
    dialog._kraj.setText("IE")
    dialog._nr_vat.setText("IE1234567FA")
    dialog._adres.setText("Testowa 1, Dublin")
    dialog._data_wystawienia.setDate(QDate(2026, 9, 8))
    dialog._data_zaplaty.setDate(QDate(2026, 9, 8))
    dialog._data_wykonania.setDate(QDate(2026, 9, 8))
    dialog._waluta.setText("EUR")
    dialog._netto.setText("180,00")
    dialog._vat.setText("41,40")
    dialog._stawka.setCurrentIndex(dialog._stawka.findData("23"))
    if z_kursem:
        dialog._kurs.setText("4,3100")
        dialog._tabela.setText("173/A/NBP/2026")
        dialog._kurs_vat.setText("4,3100")
        dialog._tabela_vat.setText("173/A/NBP/2026")
    dialog._vat_do_kosztow.setCurrentIndex(dialog._vat_do_kosztow.findData(False))
    dialog._odliczenie.setCurrentIndex(dialog._odliczenie.findData("pelne"))
    dialog._kolumna.setCurrentIndex(dialog._kolumna.findData(kolumna))
    dialog._srodek_trwaly.setChecked(srodek)
    dialog._potwierdz_art_28b.setChecked(True)


def _ekran_z_oknem(
    qtbot, cfg, watek, pomost_zadan, monkeypatch, *, z_kursem: bool, kolumna: str = "15", srodek: bool = False
):
    """Ekran po pierwszym odświeżeniu; `.exec` dialogu wypełnia go danymi
    faktury i zwraca Accepted. Zwraca listę otwartych dialogów."""
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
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

    otwarte: list[dialogi_ksef_modul.ZakupZagranicznyDialog] = []

    def _exec(self) -> QDialog.DialogCode:
        otwarte.append(self)
        _wypelnij_dialog(self, z_kursem=z_kursem, kolumna=kolumna, srodek=srodek)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef_modul.ZakupZagranicznyDialog, "exec", _exec)
    return ekran, otwarte


def _zapisz_profil_vat_czynny(sciezka_bazy) -> None:
    """Import usług wymaga statusu VAT na dzień obowiązku (art. 88 ust. 4); okno nie zgaduje go."""
    conn = db.polacz(sciezka_bazy)
    try:
        oznacz_profil_vat(conn, status_vat="czynny")
    finally:
        conn.close()


def test_dodaj_fakture_zagraniczna_ksieguje_kpir_i_oba_rejestry_vat(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    _zapisz_profil_vat_czynny(sciezka_bazy)
    ekran, otwarte = _ekran_z_oknem(
        qtbot, cfg, watek, pomost_zadan, monkeypatch, z_kursem=True
    )

    assert ekran._przycisk_zagraniczny.isEnabled()
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == _POL_ZAGRANICZNY,
    ):
        ekran._przycisk_zagraniczny.click()
    # Handler wyniku odświeża listę: poczekaj na to zlecenie, zanim test
    # skończy się i fixture zatrzyma wątek.
    qtbot.waitUntil(
        lambda: [w[0] for w in pomost_zadan.wyniki].count("faktury_zakupu_lista") >= 2,
        timeout=5000,
    )

    assert len(otwarte) == 1, "przycisk ma otworzyć dokładnie jeden dialog"
    assert len(zapadka_okien_bledu) == 0
    assert [o.metoda for o in zapadka_okien_bledu.statyczne] == ["information"]
    komunikat = zapadka_okien_bledu.statyczne[0].tekst
    assert "775.80" in komunikat and "178.43" in komunikat
    assert "Koszt w KPiR: 775.80 zł." in komunikat

    def _odczyt(c):
        return {
            "kpir": c.execute(
                "SELECT miesiac, kol16_razem_wydatki FROM kpir_wpis "
                "WHERE zrodlo_typ = 'faktura_zakupu'"
            ).fetchall(),
            "faktura": c.execute(
                "SELECT zrodlo FROM faktura_zakupu WHERE numer_faktury = ?", (_NUMER,)
            ).fetchall(),
            "sprzedaz": c.execute(
                "SELECT okres, k_29, k_30 FROM rejestr_vat_import_uslug "
                "WHERE dowod_sprzedazy = ?",
                (_NUMER,),
            ).fetchall(),
            "zakup": c.execute(
                "SELECT okres, k_42, k_43 FROM rejestr_vat_zakup WHERE dowod_zakupu = ?",
                (_NUMER,),
            ).fetchall(),
        }

    stan = _z_dysku(sciezka_bazy, _odczyt)
    assert [(m, Decimal(k)) for m, k in stan["kpir"]] == [("2026-09", Decimal("775.80"))]
    assert [tuple(w) for w in stan["faktura"]] == [("poza_ksef",)]
    assert [(o, Decimal(a), Decimal(b)) for o, a, b in stan["sprzedaz"]] == [
        ("2026-09", Decimal("775.80"), Decimal("178.43"))
    ]
    assert [(o, Decimal(a), Decimal(b)) for o, a, b in stan["zakup"]] == [
        ("2026-09", Decimal("775.80"), Decimal("178.43"))
    ]


def test_dodaj_fakture_zagraniczna_bez_kursu_pokazuje_odmowe_i_nic_nie_zapisuje(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    cfg, watek, sciezka_bazy = watek_gotowy
    _zapisz_profil_vat_czynny(sciezka_bazy)
    ekran, otwarte = _ekran_z_oknem(
        qtbot, cfg, watek, pomost_zadan, monkeypatch, z_kursem=False
    )

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_zagraniczny.click()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)

    assert len(otwarte) == 1
    assert zapadka_okien_bledu.statyczne == [], "odmowa nie może udawać sukcesu"
    tekst = zapadka_okien_bledu[0].tekst.lower()
    assert "kurs" in tekst, f"komunikat odmowy ma wskazać brak kursu, jest: {tekst!r}"
    assert ekran._przycisk_zagraniczny.isEnabled(), "po odmowie ekran wraca do stanu roboczego"

    def _odczyt(c):
        return (
            c.execute(
                "SELECT COUNT(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'"
            ).fetchone()[0],
            c.execute(
                "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
            ).fetchone()[0],
            c.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0],
            c.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0],
        )

    assert _z_dysku(sciezka_bazy, _odczyt) == (0, 0, 0, 0)


def test_zakup_zagraniczny_bez_wyboru_odliczenia_zwraca_none_do_uslugi(qtbot, watek_gotowy):
    """Formularz nie ma domyślnego prawa: pusty wybór idzie do usługi jako `None`, a ona odmawia przy VAT."""
    cfg, watek, _sciezka = watek_gotowy
    dialog = dialogi_ksef_modul.ZakupZagranicznyDialog(cfg, watek)
    qtbot.addWidget(dialog)
    dialog._niezaplacona.setChecked(True)  # bez daty zapłaty i bez znacznika parametry() odmawiają
    assert dialog.parametry()["odliczenie"] is None
    dialog._odliczenie.setCurrentIndex(dialog._odliczenie.findData("proporcja-art90"))
    assert dialog.parametry()["odliczenie"] == "proporcja-art90"


def test_dialog_zakupu_zagranicznego_nie_zgaduje_potwierdzenia_art_28b(qtbot, watek_gotowy):
    """Miejsce świadczenia w Polsce (art. 28b) nie ma domyślnej wartości: bez zaznaczenia usługa odmawia."""
    cfg, watek, _sciezka = watek_gotowy
    dialog = dialogi_ksef_modul.ZakupZagranicznyDialog(cfg, watek)
    qtbot.addWidget(dialog)
    dialog._niezaplacona.setChecked(True)
    assert dialog.parametry()["potwierdzam_art_28b"] is False
    dialog._potwierdz_art_28b.setChecked(True)
    assert dialog.parametry()["potwierdzam_art_28b"] is True


def test_dialog_dostawy_art17_nie_zgaduje_stawki_ani_oswiadczenia(qtbot, watek_gotowy):
    """Bez zaznaczenia art. 17 nie ma stawki i oświadczenia; zaznaczenie bez oświadczenia to `False`,
    a nie „tak”, więc usługa odmówi, zamiast zapisać dostawę bez podstawy."""
    cfg, watek, _sciezka = watek_gotowy
    dialog = dialogi_ksef_modul.ZakupZagranicznyDialog(cfg, watek)
    qtbot.addWidget(dialog)
    dialog._niezaplacona.setChecked(True)
    assert dialog.parametry()["towar_art17"] is False
    assert dialog.parametry()["stawka_vat"] is None
    assert dialog.parametry()["oswiadczenie_art17"] is None
    dialog._towar_art17.setChecked(True)
    assert dialog.parametry()["oswiadczenie_art17"] is False
    dialog._stawka.setCurrentIndex(dialog._stawka.findData("23"))
    dialog._oswiadczenie.setChecked(True)
    parametry = dialog.parametry()
    assert (parametry["towar_art17"], parametry["stawka_vat"], parametry["oswiadczenie_art17"]) == (True, "23", True)


def test_dialog_zakupu_zagranicznego_dostawa_towaru_czysci_kolumne_kosztu(qtbot, watek_gotowy):
    """Import usług ma domyślnie kolumnę 15. Zaznaczenie dostawy towaru art. 17 zdejmuje wybór (`kolumna_kosztu()` to None),
    a odznaczenie przywraca 15."""
    cfg, watek, _sciezka = watek_gotowy
    dialog = dialogi_ksef_modul.ZakupZagranicznyDialog(cfg, watek)
    qtbot.addWidget(dialog)
    assert dialog.kolumna_kosztu() == "15"
    dialog._towar_art17.setChecked(True)
    assert dialog.kolumna_kosztu() is None
    dialog._towar_art17.setChecked(False)
    assert dialog.kolumna_kosztu() == "15"


def test_dialog_prawa_do_odliczenia_importu_bez_domyslnego_wyboru(qtbot):
    dialog = dialogi_ksef_modul.OdliczenieImportuDialog(_NUMER)
    qtbot.addWidget(dialog)
    assert dialog.odliczenie() is None
    dialog._odliczenie.setCurrentIndex(dialog._odliczenie.findData("brak"))
    assert dialog.odliczenie() == "brak"


def test_przycisk_odliczenia_importu_wysyla_wybor_do_uslugi(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Okno nie liczy nic samo: wybór z dialogu idzie tą samą funkcją co CLI i strona."""
    cfg, watek, _sciezka = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    wiersz = SimpleNamespace(
        id=7, zrodlo="poza_ksef", numer_faktury=_NUMER, pominieta=False,
        status_ksiegowania="zaksiegowana", mozna_zaksiegowac=False, sciezka_xml="",
        potrzebuje_kursu=False, kurs_do_poprawy=False,
    )
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: wiersz)
    monkeypatch.setattr(dialogi_ksef_modul.OdliczenieImportuDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(dialogi_ksef_modul.OdliczenieImportuDialog, "odliczenie", lambda self: "brak")
    wyslane = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda _watek, pole, funkcja, **_: wyslane.append((pole, funkcja)))

    ekran._ustaw_odliczenie_importu()

    assert len(wyslane) == 1
    pole, funkcja = wyslane[0]
    assert pole == ekran_modul._POL_ODLICZENIE_IMPORTU
    assert funkcja.func is polecenia.ustaw_odliczenie_zakupu_zagranicznego
    assert funkcja.keywords == {
        "faktura_zakupu_id": 7,
        "odliczenie": "brak",
        "rodzaj_zmiany": None,
        "vat_zaksiegowany": None,
        "proporcja_szacunkowa": None,
        "data_zaplaty": None,
        "koszt_poza_programem": False,
    }


def test_okno_prawa_do_odliczenia_importu_zawija_opis_i_miesci_sie_na_laptopie(qtbot):
    """Długi opis okna zawija się w etykiecie, więc okno nie wymusza szerokości większej niż ekran laptopa (1366 px)."""
    dialog = dialogi_ksef_modul.OdliczenieImportuDialog(_NUMER)
    qtbot.addWidget(dialog)

    assert dialog.minimumSizeHint().width() <= 900


def test_przycisk_odliczenia_importu_przekazuje_rodzaj_zmiany_i_vat(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """R058#3: rodzaj zmiany i kwota VAT z pól dialogu idą do tej samej funkcji co CLI. Import 180,00 EUR x 4,3100
    = 775,80 zł, VAT 23 % = 178,43 zł (ręcznie). Poprawa błędu w innym miesiącu potrzebuje obu pól."""
    cfg, watek, _sciezka = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    wiersz = SimpleNamespace(
        id=7, zrodlo="poza_ksef", numer_faktury=_NUMER, pominieta=False,
        status_ksiegowania="zaksiegowana", mozna_zaksiegowac=False, sciezka_xml="",
        potrzebuje_kursu=False, kurs_do_poprawy=False,
    )
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: wiersz)

    def _exec(self) -> QDialog.DialogCode:
        self._odliczenie.setCurrentIndex(self._odliczenie.findData("pelne"))
        self._rodzaj.setCurrentIndex(self._rodzaj.findData("poprawa_bledu"))
        self._vat_zaksiegowany.setText("178,43")
        self._data_zaplaty.setText("2026-03-20")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef_modul.OdliczenieImportuDialog, "exec", _exec)
    wyslane = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda _watek, pole, funkcja, **_: wyslane.append((pole, funkcja)))

    ekran._ustaw_odliczenie_importu()

    assert len(wyslane) == 1
    pole, funkcja = wyslane[0]
    assert pole == ekran_modul._POL_ODLICZENIE_IMPORTU
    assert funkcja.func is polecenia.ustaw_odliczenie_zakupu_zagranicznego
    assert funkcja.keywords == {
        "faktura_zakupu_id": 7,
        "odliczenie": "pelne",
        "rodzaj_zmiany": "poprawa_bledu",
        "vat_zaksiegowany": "178,43",
        "proporcja_szacunkowa": None,
        "data_zaplaty": "2026-03-20",
        "koszt_poza_programem": False,
    }


def test_przycisk_odliczenia_importu_przekazuje_potwierdzenie_kosztu_poza_programem(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Zaznaczone potwierdzenie zamkniętego miesiąca idzie do usługi jako `koszt_poza_programem=True`."""
    cfg, watek, _sciezka = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    wiersz = SimpleNamespace(
        id=7, zrodlo="poza_ksef", numer_faktury=_NUMER, pominieta=False,
        status_ksiegowania="zaksiegowana", mozna_zaksiegowac=False, sciezka_xml="",
        potrzebuje_kursu=False, kurs_do_poprawy=False,
    )
    monkeypatch.setattr(ekran, "_zaznaczony_wiersz", lambda: wiersz)

    def _exec(self) -> QDialog.DialogCode:
        self._odliczenie.setCurrentIndex(self._odliczenie.findData("brak"))
        self._koszt_poza_programem.setChecked(True)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef_modul.OdliczenieImportuDialog, "exec", _exec)
    wyslane = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda _watek, pole, funkcja, **_: wyslane.append((pole, funkcja)))

    ekran._ustaw_odliczenie_importu()

    assert len(wyslane) == 1
    _pole, funkcja = wyslane[0]
    assert funkcja.keywords["koszt_poza_programem"] is True


def test_przycisk_odliczenia_importu_tylko_dla_faktury_spoza_ksef(qtbot, watek_gotowy):
    cfg, watek, _sciezka = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)

    def _wiersz(zrodlo):
        return SimpleNamespace(
            id=7, zrodlo=zrodlo, numer_faktury=_NUMER, pominieta=False,
            status_ksiegowania="zaksiegowana", mozna_zaksiegowac=False, mozna_pominac=False,
            sciezka_xml="", waluta="PLN", kurs_nbp=None, potrzebuje_kursu=False, kurs_do_poprawy=False,
            adres_dostawcy_brak=False,
        )

    ekran._zaznaczony_wiersz = lambda: _wiersz("ksef")
    ekran._ustaw_stan_przyciskow()
    assert not ekran._przycisk_odliczenie_importu.isEnabled()
    ekran._zaznaczony_wiersz = lambda: _wiersz("ksef")
    ekran._ustaw_stan_przyciskow()
    assert not ekran._przycisk_odliczenie_importu.isEnabled()


def test_dialog_zakupu_zagranicznego_niesie_adres_dostawcy_albo_brak(qtbot, watek_gotowy):
    """Adres K_5B idzie do usługi jako przycięty napis, a puste pole to brak adresu, nie pusty napis."""
    cfg, watek, _sciezka = watek_gotowy
    dialog = dialogi_ksef_modul.ZakupZagranicznyDialog(cfg, watek)
    qtbot.addWidget(dialog)
    _wypelnij_dialog(dialog, z_kursem=False)
    dialog._adres.setText("")
    assert dialog.parametry()["adres_dostawcy"] is None
    dialog._adres.setText("  Ermou 10, 10563 Athens  ")
    assert dialog.parametry()["adres_dostawcy"] == "Ermou 10, 10563 Athens"


def test_przycisk_adresu_dostawcy_zapisuje_adres_przez_prawdziwy_adapter(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Faktura spoza KSeF bez adresu: przycisk jest aktywny i wysyła do wątku bazy prawdziwy adapter
    `polecenia.uzupelnij_adres_dostawcy_zakupu` (cfg, conn, ...). Adres ląduje w bazie, a okno nie pokazuje
    błędu wywołania. Atrapa wywołania nie złapałaby tu TypeError z niezgodnej sygnatury."""
    cfg, watek, sciezka_bazy = watek_gotowy
    _zapisz_profil_vat_czynny(sciezka_bazy)
    ekran, _otwarte = _ekran_z_oknem(qtbot, cfg, watek, pomost_zadan, monkeypatch, z_kursem=True)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == _POL_ZAGRANICZNY,
    ):
        ekran._przycisk_zagraniczny.click()
    qtbot.waitUntil(
        lambda: [w[0] for w in pomost_zadan.wyniki].count("faktury_zakupu_lista") >= 2,
        timeout=5000,
    )
    # Zapis zakupu spoza PL bez adresu to odmowa (`uslugi.zakupy_zagraniczne`), a kolumna `sprzedawca_adres` jest
    # nullable (migracja 0345). Wiersz bez adresu, który już jest w bazie, uzupełnia przycisk: tak go tu odtwarzam.
    polaczenie = db.polacz(sciezka_bazy)
    try:
        polaczenie.execute("UPDATE faktura_zakupu SET sprzedawca_adres = NULL WHERE numer_faktury = ?", (_NUMER,))
        polaczenie.commit()
    finally:
        polaczenie.close()
    wiersz = _z_dysku(sciezka_bazy, lambda c: ksef_widok.faktury_zakupu_roku(c, 2026)[0])
    assert wiersz.zrodlo == "poza_ksef"
    assert wiersz.adres_dostawcy_brak

    ekran._zaznaczony_wiersz = lambda: wiersz
    ekran._ustaw_stan_przyciskow()
    assert ekran._przycisk_adres_dostawcy.isEnabled()
    monkeypatch.setattr(dialogi_ksef_modul.AdresDostawcyDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(dialogi_ksef_modul.AdresDostawcyDialog, "adres", lambda self: _ADRES_DOSTAWCY)

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_ADRES_DOSTAWCY,
    ):
        ekran._uzupelnij_adres_dostawcy()

    assert len(zapadka_okien_bledu) == 0
    adres = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute("SELECT sprzedawca_adres FROM faktura_zakupu WHERE id = ?", (wiersz.id,)).fetchone()[0],
    )
    assert adres == _ADRES_DOSTAWCY
    po_zapisie = _z_dysku(sciezka_bazy, lambda c: ksef_widok.faktury_zakupu_roku(c, 2026)[0])
    assert not po_zapisie.adres_dostawcy_brak


def test_dialog_przemieszczenia_bez_domyslnych_wartosci(qtbot):
    """Reguła 5: każde pole przemieszczenia zaczyna się puste albo na „— wybierz —”."""
    dialog = dialogi_ksef_modul.PrzemieszczenieDialog()
    qtbot.addWidget(dialog)
    assert dialog.parametry() == {
        "rodzaj": "", "data": "", "kraj": "", "nr_vat_ue": "", "wartosc": "",
        "stawka": "", "odliczenie": "", "proporcja": "", "punkt": "", "data_powrotu": "",
        "opis": "", "ilosc": "",
    }


def test_dialog_przemieszczenia_wnt_daje_argumenty_polecenia(qtbot):
    """Klucze formularza to dokładnie argumenty `polecenia.zapisz_przemieszczenie` (bez cfg, conn, kontekst)."""
    dialog = dialogi_ksef_modul.PrzemieszczenieDialog()
    qtbot.addWidget(dialog)
    dialog._rodzaj.setCurrentIndex(dialog._rodzaj.findData("wnt"))
    dialog._data.setText("2026-12-10")
    dialog._kraj.setText("DE")
    dialog._nr_vat_ue.setText("DE123456789")
    dialog._wartosc.setText("10000")
    dialog._stawka.setCurrentIndex(dialog._stawka.findData("23"))
    dialog._odliczenie.setCurrentIndex(dialog._odliczenie.findData("tak"))
    parametry = dialog.parametry()
    assert parametry["rodzaj"] == "wnt"
    assert (parametry["stawka"], parametry["odliczenie"], parametry["punkt"]) == ("23", "tak", "")
    sygnatura = inspect.signature(polecenia.zapisz_przemieszczenie).parameters
    assert set(parametry) == set(sygnatura) - {"cfg", "conn", "kontekst"}


def test_dialog_magazynu_call_off_daje_argumenty_polecenia(qtbot):
    dialog = dialogi_ksef_modul.CallOffDialog()
    qtbot.addWidget(dialog)
    assert set(dialog.parametry().values()) == {""}
    dialog._nabywca.setText("Abonent")
    dialog._nr_vat_nabywcy.setText("DE987654321")
    dialog._nr_vat_wlasny.setText("PL1234567890")
    dialog._data_wysylki.setText("2026-12-01")
    dialog._data_wprowadzenia.setText("2026-12-05")
    dialog._wartosc.setText("5000")
    parametry = dialog.parametry()
    sygnatura = inspect.signature(polecenia.zapisz_call_off).parameters
    assert set(parametry) == set(sygnatura) - {"cfg", "conn", "kontekst"}
    assert parametry["nr_vat_nabywcy"] == "DE987654321"


def _ekran_odswiezony(qtbot, cfg, watek, pomost_zadan):
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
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


def test_dodaj_fakture_zagraniczna_z_kolumna_12_ksieguje_w_kol12(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """R058#4: kolumna wybrana w dialogu (nie domyślna „15”) trafia do KPiR. Ręcznie: 180,00 EUR x 4,3100 = 775,80 zł
    w kolumnie 12 (towary), prawo „pelne”, VAT nie idzie w koszt."""
    cfg, watek, sciezka_bazy = watek_gotowy
    _zapisz_profil_vat_czynny(sciezka_bazy)
    ekran, _otwarte = _ekran_z_oknem(
        qtbot, cfg, watek, pomost_zadan, monkeypatch, z_kursem=True, kolumna="12"
    )
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == _POL_ZAGRANICZNY,
    ):
        ekran._przycisk_zagraniczny.click()
    qtbot.waitUntil(
        lambda: [w[0] for w in pomost_zadan.wyniki].count("faktury_zakupu_lista") >= 2,
        timeout=5000,
    )

    assert len(zapadka_okien_bledu) == 0
    kol12 = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT kol12_zakup_towarow FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
        ).fetchall(),
    )
    assert [Decimal(k) for (k,) in kol12] == [Decimal("775.80")]


def test_dodaj_fakture_zagraniczna_ze_srodkiem_trwalym_zapisuje_flage(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """R058#4: „Faktura dotyczy środka trwałego” z dialogu dociera do usługi. Flaga `srodek_trwaly` w
    rejestr_vat_zakup to K_40/K_41 zamiast K_42/K_43. Kwota 775,80 zł jest poniżej progu 10 000 zł, więc odpisów nie ma."""
    cfg, watek, sciezka_bazy = watek_gotowy
    _zapisz_profil_vat_czynny(sciezka_bazy)
    ekran, _otwarte = _ekran_z_oknem(
        qtbot, cfg, watek, pomost_zadan, monkeypatch, z_kursem=True, srodek=True
    )
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == _POL_ZAGRANICZNY,
    ):
        ekran._przycisk_zagraniczny.click()
    qtbot.waitUntil(
        lambda: [w[0] for w in pomost_zadan.wyniki].count("faktury_zakupu_lista") >= 2,
        timeout=5000,
    )

    assert len(zapadka_okien_bledu) == 0
    flagi = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT srodek_trwaly FROM rejestr_vat_zakup WHERE dowod_zakupu = ?", (_NUMER,)
        ).fetchall(),
    )
    assert flagi == [(1,)]


def test_przycisk_przemieszczenia_zapisuje_wdt_w_rejestrze(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """R058#4: klik „Przemieszczenie towaru (UE)” z dialogiem zapisuje WDT. Ręcznie: WDT 20 000,00 zł z 15.03.2027,
    K_21 = 20 000,00 zł, bez VAT (art. 13 ust. 3), obowiązek 15.04.2027, więc okres 2027-04."""
    cfg, watek, sciezka_bazy = watek_gotowy
    _zapisz_profil_vat_czynny(sciezka_bazy)
    # Przemieszczenie z datą 15.03.2027 nie może być z przyszłości, więc dzisiaj stoi w kwietniu 2027, a nie na zegarze maszyny.
    monkeypatch.setattr("eliczydlo.rejestr_vat.przemieszczenia._dzisiaj", lambda: date(2027, 4, 10))
    ekran = _ekran_odswiezony(qtbot, cfg, watek, pomost_zadan)

    def _exec(self) -> QDialog.DialogCode:
        self._rodzaj.setCurrentIndex(self._rodzaj.findData("wdt"))
        self._data.setText("2027-03-15")
        self._kraj.setText("DE")
        self._nr_vat_ue.setText("DE123456789")
        self._wartosc.setText("20000,00")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef_modul.PrzemieszczenieDialog, "exec", _exec)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_PRZEMIESZCZENIE,
    ):
        ekran._przycisk_przemieszczenie.click()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu.statyczne) == 1, timeout=5000)

    assert [o.metoda for o in zapadka_okien_bledu.statyczne] == ["information"]
    assert "WEW/2027/0001" in zapadka_okien_bledu.statyczne[0].tekst
    wiersze = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT okres, dowod_sprzedazy, rodzaj, kraj, k_21 FROM rejestr_vat_przemieszczenie"
        ).fetchall(),
    )
    assert [(okres, dowod, rodzaj, kraj, Decimal(k21)) for okres, dowod, rodzaj, kraj, k21 in wiersze] == [
        ("2027-04", "WEW/2027/0001", "wdt", "DE", Decimal("20000"))
    ]


def test_ustanie_wylaczenia_z_okna_pyta_i_zleca_potwierdzone(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    """Ustanie wyłączenia tworzy WDT w JPK_V7M i VAT-UE bez możliwości cofnięcia. Okno zdalne odrzuca takie
    polecenie bez potwierdzenia, więc okno pyta w dialogu i zleca polecenie przez `potwierdzone_w_dialogu`. Bez zgody
    nic nie idzie."""
    cfg, watek, _sciezka = watek_gotowy
    ekran = _ekran_odswiezony(qtbot, cfg, watek, pomost_zadan)
    wartosci = {
        "Numer wyłączenia": "WEW/2027/0001",
        "Dzień ustania": "2027-04-01",
        "Numer VAT UE": "DE123456789",
    }

    def _getText(_okno, _tytul, pytanie, *_a, **_k):
        klucz = next(k for k in wartosci if pytanie.startswith(k))
        return wartosci[klucz], True

    monkeypatch.setattr(QInputDialog, "getText", _getText)
    odpowiedz = {"wartosc": QMessageBox.StandardButton.No}
    pytania: list[tuple] = []

    def _question(*a, **k):
        pytania.append(a)
        return odpowiedz["wartosc"]

    monkeypatch.setattr(QMessageBox, "question", _question)
    zlecone: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: zlecone.append(a))
    potwierdzone: list[object] = []

    def _potwierdzone(_watek, polecenie):
        potwierdzone.append(polecenie)
        return ("potwierdzone", polecenie)

    monkeypatch.setattr(ekran_modul, "potwierdzone_w_dialogu", _potwierdzone)

    ekran._ustanie_wylaczenia()
    assert len(pytania) == 1
    assert zlecone == []

    odpowiedz["wartosc"] = QMessageBox.StandardButton.Yes
    ekran._ustanie_wylaczenia()
    assert len(pytania) == 2
    assert len(zlecone) == 1
    assert zlecone[0][2] == ("potwierdzone", potwierdzone[0])
    assert len(potwierdzone) == 1


def test_przycisk_magazynu_call_off_zapisuje_wysylke(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """R058#4: klik „Magazyn call-off (wysyłka)” z dialogiem zapisuje wysyłkę. Ręcznie: wprowadzenie 10.01.2027,
    termin przejęcia 12 miesięcy później, czyli 10.01.2028; wartość 15 000,00 zł."""
    cfg, watek, sciezka_bazy = watek_gotowy
    _zapisz_profil_vat_czynny(sciezka_bazy)
    ekran = _ekran_odswiezony(qtbot, cfg, watek, pomost_zadan)

    def _exec(self) -> QDialog.DialogCode:
        self._nabywca.setText("Muster GmbH")
        self._nr_vat_nabywcy.setText("DE987654321")
        self._nr_vat_wlasny.setText("DE123456789")
        self._data_wysylki.setText("2027-01-10")
        self._data_wprowadzenia.setText("2027-01-10")
        self._wartosc.setText("15000,00")
        self._adres_magazynu.setText("Lager 4, 20-001 Lublin")
        self._opis.setText("Części zamienne")
        self._ilosc.setText("120 sztuk")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef_modul.CallOffDialog, "exec", _exec)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == ekran_modul._POL_CALL_OFF,
    ):
        ekran._przycisk_call_off.click()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu.statyczne) == 1, timeout=5000)

    assert [o.metoda for o in zapadka_okien_bledu.statyczne] == ["information"]
    wiersze = _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT nazwa_nabywcy, nr_vat_nabywcy, kraj, data_wysylki, data_wprowadzenia, termin_przejecia, wartosc "
            "FROM rejestr_vat_call_off"
        ).fetchall(),
    )
    assert [(*w[:6], Decimal(w[6])) for w in wiersze] == [
        ("Muster GmbH", "DE987654321", "DE", "2027-01-10", "2027-01-10", "2028-01-10", Decimal("15000"))
    ]


def test_dialog_zakupu_zagranicznego_bez_daty_i_znacznika_odmawia(qtbot, watek_gotowy):
    """Pusta data zapłaty bez znacznika „niezapłacona” to odmowa, a nie domyślna data (reguła 5). Data albo
    znacznik przepuszczają pole, a zaznaczony znacznik czyści datę zapłaty."""
    cfg, watek, _sciezka = watek_gotowy
    dialog = dialogi_ksef_modul.ZakupZagranicznyDialog(cfg, watek)
    qtbot.addWidget(dialog)
    with pytest.raises(NieprawidloweDaneError, match="zapłaty"):
        dialog.parametry()
    dialog._data_zaplaty.setDate(QDate(2026, 9, 8))
    assert dialog.parametry()["data_zaplaty"] == "2026-09-08"
    dialog._niezaplacona.setChecked(True)
    assert dialog.parametry()["data_zaplaty"] == ""


def test_dialog_zakupu_zagranicznego_accept_bez_daty_zostawia_okno_z_danymi(qtbot, watek_gotowy, monkeypatch):
    """Odmowa przy braku daty zapłaty i znacznika idzie w `accept()`: okno nie zamyka się, a wpisane pola zostają."""
    cfg, watek, _sciezka = watek_gotowy
    dialog = dialogi_ksef_modul.ZakupZagranicznyDialog(cfg, watek)
    qtbot.addWidget(dialog)
    _wypelnij_dialog(dialog, z_kursem=False)
    dialog._data_zaplaty.wyczysc_wybor()
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: komunikaty.append(a[2]))

    dialog.accept()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert len(komunikaty) == 1
    assert "zapłaty" in komunikaty[0]
    assert dialog._numer.text() == _NUMER
    assert dialog._netto.text() == "180,00"


def test_dialog_zakupu_zagranicznego_accept_z_data_albo_znacznikiem_zamyka_okno(qtbot, watek_gotowy, monkeypatch):
    cfg, watek, _sciezka = watek_gotowy
    komunikaty: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: komunikaty.append(a[2]))

    z_data = dialogi_ksef_modul.ZakupZagranicznyDialog(cfg, watek)
    qtbot.addWidget(z_data)
    _wypelnij_dialog(z_data, z_kursem=False)
    z_data.accept()
    assert z_data.result() == QDialog.DialogCode.Accepted

    z_znacznikiem = dialogi_ksef_modul.ZakupZagranicznyDialog(cfg, watek)
    qtbot.addWidget(z_znacznikiem)
    _wypelnij_dialog(z_znacznikiem, z_kursem=False)
    z_znacznikiem._data_zaplaty.wyczysc_wybor()
    z_znacznikiem._niezaplacona.setChecked(True)
    z_znacznikiem.accept()
    assert z_znacznikiem.result() == QDialog.DialogCode.Accepted
    assert komunikaty == []


def test_dialog_zakupu_zagranicznego_accept_dostawy_art17_bez_kolumny_zostaje_otwarty(qtbot, watek_gotowy, monkeypatch):
    """Dostawa towaru z art. 17 bez kolumny kosztu: `accept()` zatrzymuje się przed zamknięciem z ostrzeżeniem o kolumnie
    (nie o dacie zapłaty), a wpisane pola zostają. Usługa odmówiłaby dopiero po zamknięciu okna, więc formularz przepadał."""
    cfg, watek, _sciezka = watek_gotowy
    dialog = dialogi_ksef_modul.ZakupZagranicznyDialog(cfg, watek)
    qtbot.addWidget(dialog)
    _wypelnij_dialog(dialog, z_kursem=False)
    dialog._towar_art17.setChecked(True)
    assert dialog.kolumna_kosztu() is None
    ostrzezenia: list[tuple[str, str]] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: ostrzezenia.append((a[1], a[2])))

    dialog.accept()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert len(ostrzezenia) == 1
    assert ostrzezenia[0][0] != "Brak daty zapłaty"
    assert "kolumn" in ostrzezenia[0][1]
    assert dialog._numer.text() == _NUMER


def test_opis_okna_zakupu_zagranicznego_nie_podaje_stalej_stawki_23(qtbot, watek_gotowy):
    """Opis okna mówi, że podatek liczy się stawką wybraną w formularzu (23, 8 albo 5 %), a nie zapowiada stałej
    23 %. Stawki nie wolno podać za właściciela: import usług i dostawa towaru z art. 17 wymagają wyboru."""
    cfg, watek, _sciezka = watek_gotowy
    dialog = dialogi_ksef_modul.ZakupZagranicznyDialog(cfg, watek)
    qtbot.addWidget(dialog)
    opis = " ".join(etykieta.text() for etykieta in dialog.findChildren(QLabel) if "Import usług" in etykieta.text())

    assert "stawką wybraną niżej" in opis
    assert "23" not in opis


def test_dialog_korekty_importu_bez_domyslnych_wartosci(qtbot):
    """Okno nie wypełnia dat ani przyczyny: człowiek podaje je sam, a przycisk zapisu jest wyłączony, dopóki ich brak."""
    from eliczydlo.gui.dialogi_ksef import KorektaImportuUslugDialog

    dialog = KorektaImportuUslugDialog(faktura_id=1)
    qtbot.addWidget(dialog)

    assert dialog.przyczyna() == ""
    assert dialog.data_otrzymania_tekst() == ""
    assert not dialog.zapisz_wlaczony()


def test_odmowa_korekty_importu_zdejmuje_zaslone_i_przycisk_dziala_dalej(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Import 180,00 EUR zapisany przez okno, potem nota z dodatnią różnicą (+200,00). Usługa odmawia przed zapisem:
    zasłona schodzi, przycisk „Nota korygująca import” działa dalej, a w bazie nie ma żadnej noty."""
    cfg, watek, sciezka_bazy = watek_gotowy
    _zapisz_profil_vat_czynny(sciezka_bazy)
    ekran, _otwarte = _ekran_z_oknem(qtbot, cfg, watek, pomost_zadan, monkeypatch, z_kursem=True)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == _POL_ZAGRANICZNY,
    ):
        ekran._przycisk_zagraniczny.click()
    qtbot.waitUntil(
        lambda: [w[0] for w in pomost_zadan.wyniki].count("faktury_zakupu_lista") >= 2,
        timeout=5000,
    )
    ekran._tabela.selectRow(0)
    assert ekran._przycisk_korekta_importu.isEnabled()

    def _exec(self) -> QDialog.DialogCode:
        self._numer.setText("NOTA-ODMOWA")
        self._data_wystawienia.setText("2026-09-20")
        self._data_otrzymania.setText("2026-09-20")
        self._data_przyczyny.setText("2026-09-08")
        self._przyczyna.setCurrentIndex(1)
        self._kwota.setText("200,00")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef_modul.KorektaImportuUslugDialog, "exec", _exec)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._korekta_importu()

    assert len(zapadka_okien_bledu) == 1
    assert "ujemna" in zapadka_okien_bledu[0].tekst
    assert not ekran._zajety
    assert ekran._zaslona.isHidden()
    assert ekran._przycisk_korekta_importu.isEnabled()
    assert _z_dysku(
        sciezka_bazy,
        lambda c: c.execute(
            "SELECT COUNT(*) FROM faktura_zakupu WHERE koryguje_faktura_zakupu_id IS NOT NULL"
        ).fetchone()[0],
    ) == 0


def test_udany_zapis_noty_pokazuje_wynik_i_odswieza_liste(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Nota −200,00 zł do importu 1000,00 zł z 8.09.2026, przyczyna „pozostałe”. Po udanym zapisie okno pokazuje
    komunikat z miesiącem KPiR i okresem VAT (oba 2026-09), a lista odświeża się, żeby nota była widoczna."""
    from eliczydlo.gui import dialogi_ksef as dialogi_ksef_modul

    cfg, watek, sciezka_bazy = watek_gotowy
    _zapisz_profil_vat_czynny(sciezka_bazy)
    ekran, _otwarte = _ekran_z_oknem(qtbot, cfg, watek, pomost_zadan, monkeypatch, z_kursem=True)
    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == _POL_ZAGRANICZNY,
    ):
        ekran._przycisk_zagraniczny.click()
    qtbot.waitUntil(
        lambda: [w[0] for w in pomost_zadan.wyniki].count("faktury_zakupu_lista") >= 2,
        timeout=5000,
    )
    ekran._tabela.selectRow(0)

    def _exec(self) -> QDialog.DialogCode:
        self._numer.setText("NOTA-OK")
        self._data_wystawienia.setText("2026-09-20")
        self._data_otrzymania.setText("2026-09-20")
        self._data_przyczyny.setText("2026-09-08")
        self._przyczyna.setCurrentIndex(1)
        self._kwota.setText("-200,00")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_ksef_modul.KorektaImportuUslugDialog, "exec", _exec)
    odswiezenia = []
    monkeypatch.setattr(ekran, "odswiez", lambda *a, **k: odswiezenia.append(1))

    with qtbot.waitSignal(
        pomost_zadan.wynik_gotowy,
        timeout=5000,
        check_params_cb=lambda id_p, _w: id_p == _POL_KOREKTA_IMPORTU,
    ):
        ekran._korekta_importu()

    informacje = [o for o in zapadka_okien_bledu.statyczne if o.metoda == "information"]
    assert len(informacje) == 1
    assert "2026-09" in informacje[0].tekst
    assert "NOTA-OK" in informacje[0].tekst or "korekt" in informacje[0].tekst.lower()
    assert odswiezenia == [1]
