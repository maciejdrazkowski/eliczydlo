"""Faktury VAT RR na ekranie Faktury zakupu: tabela faktur, wybór rolnika z listy w dialogu
wystawienia i wydruk PDF zaznaczonej faktury. Okno czyta i drukuje tymi samymi adapterami co CLI
(`rr lista`, `rr pdf`) i strona; test zakłada rolnika i fakturę przez adaptery, a asercje czytają
tabelę okna i plik PDF na dysku."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QDialog

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.gui.dialogi_vat_rr import (
    KorektaRRDialog,
    RolnikRRDialog,
    RozliczenieKorektyRRDialog,
    WystawRRDialog,
    ZaplataRRDialog,
)
from eliczydlo.gui.screens import faktury_zakup as ekran_modul
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import polecenia as adaptery
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi.vat_rr import WierszRolnika
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config

RACHUNEK_ROLNIKA = "10203040506070809010111213"


def test_jednostka_miary_na_fakturze_rr_zaczyna_sie_pusta(qtbot):
    """C108#4: program nie zgaduje jednostki miary na fakturze VAT RR. Pole zaczyna się puste, a po wyborze rolnika
    dialog nie wysyła jednostki „t”. Bez poprawki pole startowało z „t” i faktura dostawała ją bez pytania."""
    dialog = WystawRRDialog([WierszRolnika(id=1, nazwa="Jan Rolnik", nip=None, pesel_podany=True)])
    qtbot.addWidget(dialog)
    dialog._rolnik.setCurrentIndex(0)
    parametry = dialog.parametry()
    assert parametry["rolnik_id"] == 1
    assert parametry["jednostka"] == ""


def _zapisz_config_z_adresem(tmp_path: Path) -> Path:
    """Config jak w `_zapisz_config`, z adresem siedziby firmy. Wydruk faktury RR wpisuje ją jako nabywcę
    (`cfg.firma_adres`), a program nie zgaduje brakującego adresu, więc bez tego pola wydruk odmawia."""
    plik = _zapisz_config(tmp_path)
    tekst = plik.read_text(encoding="utf-8")
    tekst = tekst.replace("[dzialalnosc]\n", '[dzialalnosc]\nstatus_vat = "czynny"\n', 1)
    plik.write_text(
        tekst.replace('forma_prawna = "jdg"\n', 'forma_prawna = "jdg"\nadres = "ul. Testowa 1, 00-001 Testowo"\n', 1),
        encoding="utf-8",
    )
    return plik


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config_z_adresem(tmp_path))
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(conn_setup, rok=2026, data_spisu=date(2026, 1, 4), wartosc=Decimal("0"))
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _zaloz_rolnika_i_fakture(cfg, sciezka_bazy) -> int:
    """Rolnik i faktura VAT RR za 2026 przez te same adaptery co okno. Zwraca id faktury."""
    conn = db.polacz(sciezka_bazy)
    try:
        rolnik_id = adaptery.dodaj_rolnika_rr(
            cfg,
            conn,
            nazwa="Jan Kowalski",
            adres="Wieś 1, 00-001 Wieś",
            pesel="44051401458",
            nip=None,
            rachunek=RACHUNEK_ROLNIKA,
            data_oswiadczenia=date(2026, 1, 2),
            wskazany_w_ksef=False,
            kontekst=kontekst_testowy("okno RR: rolnik"),
        )
        wystawiona = adaptery.wystaw_fakture_rr(
            cfg,
            conn,
            rolnik_id=rolnik_id,
            data_nabycia=date(2026, 4, 15),
            data_wystawienia=date(2026, 4, 15),
            produkt="Pszenica",
            jednostka="t",
            ilosc="10",
            cena="1000,00",
            zwiazane_z_dostawa=True,
            dostawa_ciagla=False,
            klasa_jakosc="klasa I",
            kontekst=kontekst_testowy("okno RR: faktura"),
        )
        return wystawiona.id
    finally:
        conn.close()


def _ekran(qtbot, cfg, watek, pomost_zadan):
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA,
        ekran_modul._POL_RR_LISTA,
        ekran_modul._POL_RR_ROLNICY,
        timeout=5000,
    ):
        ekran.odswiez()
    return ekran


def test_tabela_rr_pokazuje_fakture_i_rolnika_z_listy(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, sciezka_bazy = watek_gotowy
    _zaloz_rolnika_i_fakture(cfg, sciezka_bazy)

    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)

    assert ekran._tabela_rr.rowCount() == 1
    assert ekran._tabela_rr.item(0, 0).text() == "RR/2026/0001"
    assert ekran._tabela_rr.item(0, 2).text() == "Jan Kowalski"
    assert [rolnik.nazwa for rolnik in ekran._rolnicy] == ["Jan Kowalski"]


def _dodaj_drugiego_rolnika(cfg, sciezka_bazy) -> None:
    """Drugi rolnik przez ten sam adapter co okno, żeby lista miała dwie pozycje."""
    conn = db.polacz(sciezka_bazy)
    try:
        adaptery.dodaj_rolnika_rr(
            cfg,
            conn,
            nazwa="Anna Nowak",
            adres="Wieś 2, 00-002 Wieś",
            pesel="80010112345",
            nip=None,
            rachunek=None,
            data_oswiadczenia=date(2026, 1, 3),
            wskazany_w_ksef=False,
            kontekst=kontekst_testowy("okno RR: drugi rolnik"),
        )
    finally:
        conn.close()


def test_dialog_wystawienia_czeka_na_wybor_rolnika_z_listy(qtbot, watek_gotowy, pomost_zadan):
    """Program nie wybiera dostawcy za użytkownika: bez wyboru nie ma pozycji, a OK jest wyłączone."""
    cfg, watek, sciezka_bazy = watek_gotowy
    _zaloz_rolnika_i_fakture(cfg, sciezka_bazy)
    _dodaj_drugiego_rolnika(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    assert len(ekran._rolnicy) == 2

    dialog = WystawRRDialog(ekran._rolnicy)
    qtbot.addWidget(dialog)

    assert dialog._rolnik.count() == 2
    assert dialog._rolnik.currentIndex() == -1
    assert not dialog._ok.isEnabled()
    dialog._rolnik.setCurrentIndex(1)
    assert dialog._rolnik.currentData() == ekran._rolnicy[1].id
    # Sam rolnik nie wystarcza: bez obu dat usługa nie ma daty, więc OK zostaje wyłączone.
    assert not dialog._ok.isEnabled()
    dialog._data_nabycia.setDate(QDate(2026, 4, 15))
    dialog._data_wystawienia.setDate(QDate(2026, 4, 15))
    assert dialog._ok.isEnabled()


def test_zaplata_rr_wymaga_zaznaczonej_nieoplaconej_faktury(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, sciezka_bazy = watek_gotowy
    _zaloz_rolnika_i_fakture(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)

    assert not ekran._przycisk_rr_zaplac.isEnabled()
    ekran._tabela_rr.selectRow(0)
    assert ekran._przycisk_rr_zaplac.isEnabled()


def test_dialog_bez_rolnikow_nie_pozwala_wystawic(qtbot):
    dialog = WystawRRDialog(())
    qtbot.addWidget(dialog)

    assert dialog._rolnik.count() == 0
    assert not dialog._ok.isEnabled()


def test_wydruk_pdf_zaznaczonej_faktury_otwiera_plik_z_katalogu_roku(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek, sciezka_bazy = watek_gotowy
    _zaloz_rolnika_i_fakture(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    otwarte: list[str] = []

    class _Otwieracz:
        @staticmethod
        def openUrl(url) -> bool:
            otwarte.append(url.toLocalFile())
            return True

    monkeypatch.setattr(ekran_modul, "QDesktopServices", _Otwieracz)

    assert not ekran._przycisk_rr_pdf.isEnabled()
    ekran._tabela_rr.selectRow(0)
    assert ekran._przycisk_rr_pdf.isEnabled()

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_RR_PDF, timeout=10000):
        ekran._przycisk_rr_pdf.click()

    assert len(otwarte) == 1
    sciezka = Path(otwarte[0])
    assert sciezka == cfg.sciezka("biezace") / "2026" / "vat-rr" / "RR_2026_0001.pdf"
    assert sciezka.is_file()
    assert ekran._przycisk_rr_pdf.isEnabled()


def test_odmowa_zaplaty_rr_zdejmuje_zaslone_i_odblokowuje_ekran(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    # Zapłata z dniem 2026-04-01 przed nabyciem 2026-04-15 to odmowa domeny (`rr.zaplata_przed_nabyciem`).
    # Zasłona „Wczytywanie danych…” ma zejść po odmowie, a wiersz z przyciskiem PDF ma znów działać.
    cfg, watek, sciezka_bazy = watek_gotowy
    faktura_id = _zaloz_rolnika_i_fakture(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    ekran._tabela_rr.selectRow(0)
    monkeypatch.setattr(ZaplataRRDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        ZaplataRRDialog,
        "parametry",
        lambda self: {
            "faktura_rr_id": faktura_id,
            "data_zaplaty": date(2026, 4, 1),
            "forma": "przelew",
            "rachunek": RACHUNEK_ROLNIKA,
            "tytul_przelewu": "Zapłata faktury VAT RR/2026/0001 z 15.04.2026",
        },
    )

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_rr_zaplac.click()

    assert len(zapadka_okien_bledu) == 1
    assert not ekran._zajety
    assert ekran._zaslona.isHidden()
    ekran._tabela_rr.selectRow(0)
    assert ekran._przycisk_rr_pdf.isEnabled()


def test_dodanie_rolnika_z_wybrana_data_zapisuje_wiersz_w_bazie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Okno wysyła do bazy datę oświadczenia z dialogu, a nie metodę `wartosc` (C108#2): po zatwierdzeniu
    w tabeli `rolnik_ryczaltowy` stoi data wybrana w polu."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)

    def _wypelnij_i_zatwierdz(self) -> QDialog.DialogCode:
        self._nazwa.setText("Jan Kowalski")
        self._adres.setText("Wieś 1, 00-001 Wieś")
        self._pesel.setText("44051401458")
        self._rachunek.setText(RACHUNEK_ROLNIKA)
        self._data_oswiadczenia.setDate(QDate(2026, 1, 2))
        # Odpowiedź o wskazanie w KSeF jest wymagana: wybór „nie” (indeks 1) zapisuje 0.
        self._wskazany_w_ksef.setCurrentIndex(1)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(RolnikRRDialog, "exec", _wypelnij_i_zatwierdz)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_RR_ROLNIK, timeout=5000):
        ekran._dodaj_rolnika_rr()

    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT nazwa, data_oswiadczenia, wskazany_w_ksef FROM rolnik_ryczaltowy"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("Jan Kowalski", "2026-01-02", 0)]


def test_udane_wystawienie_rr_zdejmuje_zaslone_i_pokazuje_jedna_fakture(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    # Udane wystawienie zdejmuje zasłonę, pokazuje numer faktury i odświeża tabelę. Bez tego ekran zostaje
    # pod zasłoną i użytkownik wystawia fakturę drugi raz.
    cfg, watek, sciezka_bazy = watek_gotowy
    _dodaj_drugiego_rolnika(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    rolnik_id = ekran._rolnicy[0].id
    monkeypatch.setattr(WystawRRDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        WystawRRDialog,
        "parametry",
        lambda self: {
            "rolnik_id": rolnik_id,
            "data_nabycia": date(2026, 4, 15),
            "data_wystawienia": date(2026, 4, 15),
            "produkt": "Pszenica",
            "klasa_jakosc": "klasa I",
            "jednostka": "t",
            "ilosc": "10",
            "cena": "1000,00",
            "zwiazane_z_dostawa": True,
            "dostawa_ciagla": False,
        },
    )

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_RR_WYSTAW, ekran_modul._POL_RR_LISTA, timeout=5000):
        ekran._wystaw_rr()

    assert not ekran._zajety
    assert ekran._zaslona.isHidden()
    assert ekran._tabela_rr.rowCount() == 1
    assert ekran._tabela_rr.item(0, 0).text() == "RR/2026/0001"
    assert zapadka_okien_bledu == []
    assert [w.tytul for w in zapadka_okien_bledu.statyczne] == ["Faktura VAT RR wystawiona"]


def test_blad_eksportu_po_wystawieniu_odswieza_tabele(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    # Faktura jest już zapisana, a eksport po zapisie pada (plik otwarty w Excelu). Komunikat każe sprawdzić, czy zapis
    # jest, więc tabela musi pokazać fakturę. Bez odświeżenia zostaje stara lista i kolejne wystawienie dałoby drugi numer.
    cfg, watek, sciezka_bazy = watek_gotowy
    _zaloz_rolnika_i_fakture(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    rolnik_id = ekran._rolnicy[0].id
    monkeypatch.setattr(WystawRRDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        WystawRRDialog,
        "parametry",
        lambda self: {
            "rolnik_id": rolnik_id,
            "data_nabycia": date(2026, 4, 15),
            "data_wystawienia": date(2026, 4, 15),
            "produkt": "Pszenica",
            "klasa_jakosc": "klasa I",
            "jednostka": "t",
            "ilosc": "10",
            "cena": "1000,00",
            "zwiazane_z_dostawa": True,
            "dostawa_ciagla": False,
        },
    )

    def eksport_pada(*_args, **_kwargs):
        raise PermissionError(13, "Brak dostępu", "dane/eksport/kpir-2026.csv")

    monkeypatch.setattr("eliczydlo.uslugi.eksport._eksportuj_pliki", eksport_pada)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._wystaw_rr()
    qtbot.waitUntil(lambda: ekran._tabela_rr.rowCount() == 2, timeout=5000)

    assert len(zapadka_okien_bledu) == 1
    assert "sprawdź, czy jest już zapisana" in zapadka_okien_bledu[0].tekst
    numery = {ekran._tabela_rr.item(indeks, 0).text() for indeks in range(ekran._tabela_rr.rowCount())}
    assert numery == {"RR/2026/0001", "RR/2026/0002"}
    assert not ekran._zajety


def test_udana_zaplata_rr_prawdziwym_dialogiem_zapisuje_dzien_zaplaty(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    # Dzień zapłaty idzie z prawdziwego dialogu przez adapter do faktury. Mock `parametry` tego nie sprawdza,
    # a zły dzień przesunąłby zwrot VAT RR do innego okresu rozliczeniowego (art. 116 ust. 6).
    cfg, watek, sciezka_bazy = watek_gotowy
    _zaloz_rolnika_i_fakture(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    ekran._tabela_rr.selectRow(0)

    def _wypelnij_i_zatwierdz(self) -> QDialog.DialogCode:
        self._data_zaplaty.setDate(QDate(2026, 4, 20))
        self._forma.setCurrentIndex(0)
        self._rachunek.setText(RACHUNEK_ROLNIKA)
        self._tytul.setText("Zapłata faktury VAT RR/2026/0001 z 15.04.2026")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ZaplataRRDialog, "exec", _wypelnij_i_zatwierdz)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_RR_ZAPLAC, timeout=10000):
        ekran._przycisk_rr_zaplac.click()

    conn = db.polacz(sciezka_bazy)
    try:
        zaplaty = conn.execute("SELECT data_zaplaty, forma_zaplaty FROM faktura_rr").fetchall()
    finally:
        conn.close()
    assert [tuple(z) for z in zaplaty] == [("2026-04-20", "przelew")]


@pytest.mark.parametrize(
    ("tytul", "prawo", "zwrot"),
    [
        # Tytuł z numerem i datą faktury daje odliczenie, więc zwrotu nie ma w KPiR.
        ("Zapłata faktury VAT RR/2026/0001 z 15.04.2026", "Prawo do odliczenia: tak", "Bez wpisu zwrotu w KPiR."),
        # Tytuł bez numeru i daty: bez odliczenia. Zwrot 7 % z 10 t po 1000 zł netto, czyli 700 zł, idzie do KPiR.
        ("Przelew za zboże", "Prawo do odliczenia: nie.", "Zwrot 700"),
    ],
)
def test_zaplata_rr_pokazuje_prawo_do_odliczenia_powod_i_zwrot_w_kpir(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu, tytul, prawo, zwrot
):
    """Okno zapłaty VAT RR podaje prawo do odliczenia, powód i zwrot w KPiR, tak jak CLI, a nie samo
    „Zapłacono fakturę”. Przed poprawką komunikat nie miał żadnej z tych trzech informacji."""
    cfg, watek, sciezka_bazy = watek_gotowy
    _zaloz_rolnika_i_fakture(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    ekran._tabela_rr.selectRow(0)

    def _wypelnij_i_zatwierdz(self) -> QDialog.DialogCode:
        self._data_zaplaty.setDate(QDate(2026, 4, 20))
        self._forma.setCurrentIndex(0)
        self._rachunek.setText(RACHUNEK_ROLNIKA)
        self._tytul.setText(tytul)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ZaplataRRDialog, "exec", _wypelnij_i_zatwierdz)
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_RR_ZAPLAC, timeout=10000):
        ekran._przycisk_rr_zaplac.click()

    okna = [w for w in zapadka_okien_bledu.statyczne if w.tytul == "Faktura VAT RR zapłacona"]
    assert len(okna) == 1
    assert prawo in okna[0].tekst
    assert "Powód:" in okna[0].tekst
    assert zwrot in okna[0].tekst


@pytest.mark.parametrize("do_rozliczenia", [True, False])
def test_korekta_rr_pokazuje_kwoty_przed_i_po_oraz_zdanie_o_rozliczeniu(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu, do_rozliczenia
):
    """Korekta VAT RR pokazuje kwoty przed i po oraz, gdy faktura zapłacona z odliczeniem, zdanie o rozliczeniu
    różnicy. Liczby ręcznie: 10 t po 1000 zł netto to 10000,00 i zwrot 700,00; korekta do 700 zł za tonę to 7000,00
    i zwrot 490,00 (7 % z 7000). Przed poprawką okno mówiło tylko numer korekty."""
    from eliczydlo.uslugi.vat_rr import WynikKorektyRR

    cfg, watek, _sciezka_bazy = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    wynik = WynikKorektyRR(
        id=2,
        numer="RR/2026/0002",
        netto_przed=Decimal("10000.00"),
        netto_po=Decimal("7000.00"),
        zwrot_przed=Decimal("700.00"),
        zwrot_po=Decimal("490.00"),
        kpir_wpis_id=7,
        kpir_miesiac="2026-05",
        do_rozliczenia=do_rozliczenia,
        eksport=[],
    )

    watek.wynik_gotowy.emit(ekran_modul._POL_RR_KOREKTA, wynik)

    okna = [w for w in zapadka_okien_bledu.statyczne if w.tytul == "Faktura VAT RR KOREKTA"]
    assert len(okna) == 1
    tekst = okna[0].tekst
    assert "Netto 10000.00 zł → 7000.00 zł, zwrot 700.00 zł → 490.00 zł." in tekst
    assert ("czeka na rozliczenie" in tekst) is do_rozliczenia


def _zaznacz_wiersz(ekran, numer: str) -> None:
    for indeks in range(ekran._tabela_rr.rowCount()):
        if ekran._tabela_rr.item(indeks, 0).text() == numer:
            ekran._tabela_rr.selectRow(indeks)
            return
    raise AssertionError(f"Brak wiersza {numer} w tabeli VAT RR")


def _zaloz_zaplacona_korekte(cfg, sciezka_bazy) -> int:
    """Faktura RR/2026/0001 (10 t po 1000 zł, zwrot 700 zł) zapłacona przelewem z tytułem, czyli z odliczeniem,
    i korekta RR/2026/0002 z 05.05.2026 do 700 zł za tonę (7000 zł netto, zwrot 490 zł). Przez te same adaptery co okno.
    Zwraca id korekty."""
    faktura_id = _zaloz_rolnika_i_fakture(cfg, sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    try:
        adaptery.zaplac_fakture_rr(
            cfg,
            conn,
            faktura_rr_id=faktura_id,
            data_zaplaty=date(2026, 4, 20),
            forma="przelew",
            rachunek=RACHUNEK_ROLNIKA,
            tytul_przelewu="Zapłata faktury VAT RR/2026/0001 z 15.04.2026",
            kontekst=kontekst_testowy("okno RR: zapłata przed korektą"),
        )
        korekta = adaptery.skoryguj_fakture_rr(
            cfg,
            conn,
            kontekst=kontekst_testowy("okno RR: korekta po zapłacie"),
            faktura_rr_id=faktura_id,
            data_wystawienia_korekty=date(2026, 5, 5),
            ilosc="10",
            cena="700",
            oczywista_omylka=False,
        )
        return korekta.id
    finally:
        conn.close()


def _rozliczenie_z_dniem(dzien: QDate):
    """Zastępuje `exec` dialogu rozliczenia: wpisuje dzień, rachunek i tytuł i zatwierdza."""

    def _wypelnij_i_zatwierdz(self) -> QDialog.DialogCode:
        self._data_przeplywu.setDate(dzien)
        self._rachunek.setText(RACHUNEK_ROLNIKA)
        self._tytul.setText("Zwrot z korekty VAT RR/2026/0002 z 05.05.2026")
        return QDialog.DialogCode.Accepted

    return _wypelnij_i_zatwierdz


def test_odmowa_korekty_rr_kliknieciem_zdejmuje_zaslone_i_odblokowuje_ekran(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    # Korekta z datą przed fakturą to odmowa domeny. Po kliknięciu zasłona ma zejść, a przycisk korekty działać dalej.
    cfg, watek, sciezka_bazy = watek_gotowy
    faktura_id = _zaloz_rolnika_i_fakture(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    ekran._tabela_rr.selectRow(0)
    monkeypatch.setattr(KorektaRRDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        KorektaRRDialog,
        "parametry",
        lambda self: {
            "faktura_rr_id": faktura_id,
            "data_wystawienia_korekty": date(2026, 4, 1),
            "ilosc": "10",
            "cena": "100",
            "oczywista_omylka": False,
            "przyczyna": None,
        },
    )

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_rr_korekta.click()

    assert len(zapadka_okien_bledu) == 1
    assert "przed fakturą" in zapadka_okien_bledu[0].tekst
    assert not ekran._zajety
    assert ekran._zaslona.isHidden()
    ekran._tabela_rr.selectRow(0)
    assert ekran._przycisk_rr_korekta.isEnabled()


def test_formularz_korekty_rr_nie_pyta_o_dzien_przeplywu(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, sciezka_bazy = watek_gotowy
    faktura_id = _zaloz_rolnika_i_fakture(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    ekran._tabela_rr.selectRow(0)
    dialog = KorektaRRDialog(ekran._zaznaczony_rr())
    qtbot.addWidget(dialog)

    assert not dialog._ok.isEnabled()
    dialog._data_korekty.setDate(QDate(2026, 5, 5))
    dialog._ilosc.setText("10")
    dialog._cena.setText("700")
    assert not dialog._ok.isEnabled()
    dialog._omylka.setCurrentIndex(1)
    assert dialog._ok.isEnabled()
    assert dialog.parametry() == {
        "faktura_rr_id": faktura_id,
        "data_wystawienia_korekty": date(2026, 5, 5),
        "ilosc": "10",
        "cena": "700",
        "oczywista_omylka": False,
        "przyczyna": None,
    }


def test_dialog_rozliczenia_korekty_czeka_tylko_na_dzien(qtbot, watek_gotowy, pomost_zadan):
    """OK dialogu czeka na dzień przepływu. Zwrot gotówką bez tytułu i dokumentu jest dozwolony, więc dokument
    jest opcjonalny, a flaga numeru korekty (art. 116 ust. 6c) idzie do usługi jako `False` bez wpisanego dokumentu."""
    cfg, watek, sciezka_bazy = watek_gotowy
    _zaloz_zaplacona_korekte(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_wiersz(ekran, "RR/2026/0002")
    korekta = ekran._zaznaczony_rr()
    dialog = RozliczenieKorektyRRDialog(korekta)
    qtbot.addWidget(dialog)

    assert not dialog._ok.isEnabled()
    dialog._data_przeplywu.setDate(QDate(2026, 5, 10))
    assert dialog._ok.isEnabled()
    assert dialog.parametry() == {
        "korekta_id": korekta.id,
        "data_przeplywu": date(2026, 5, 10),
        "rachunek": None,
        "tytul_przelewu": None,
        "dokument_zaplaty": None,
        "dokument_ma_numer_korekty": False,
    }
    dialog._dokument.setText("PRZ-2026-0007")
    assert dialog.parametry()["dokument_zaplaty"] == "PRZ-2026-0007"


def test_rozliczenie_korekty_rr_przekazuje_dzien_rachunek_i_tytul_do_adaptera(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek, sciezka_bazy = watek_gotowy
    _zaloz_zaplacona_korekte(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_wiersz(ekran, "RR/2026/0002")
    assert ekran._przycisk_rr_rozlicz_korekte.isEnabled()
    monkeypatch.setattr(RozliczenieKorektyRRDialog, "exec", _rozliczenie_z_dniem(QDate(2026, 5, 10)))

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_RR_ROZLICZ_KOREKTE, timeout=10000):
        ekran._przycisk_rr_rozlicz_korekte.click()

    conn = db.polacz(sciezka_bazy)
    try:
        rozliczona = tuple(
            conn.execute(
                "SELECT data_przeplywu, rozliczenie_prawo, rozliczenie_rachunek FROM faktura_rr WHERE numer = 'RR/2026/0002'"
            ).fetchone()
        )
        rejestr = [
            tuple(w)
            for w in conn.execute(
                "SELECT okres, prawo_do_odliczenia FROM rejestr_vat_zakup WHERE dowod_zakupu = 'RR/2026/0002'"
            ).fetchall()
        ]
    finally:
        conn.close()
    assert rozliczona == ("2026-05-10", 1, RACHUNEK_ROLNIKA)
    assert rejestr == [("2026-05", "pelne")]


def test_odmowa_rozliczenia_korekty_rr_pokazana_w_oknie(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    # Dzień przepływu przed korektą z 5.05.2026 to odmowa domeny. Okno ma ją pokazać i odblokować ekran.
    cfg, watek, sciezka_bazy = watek_gotowy
    _zaloz_zaplacona_korekte(cfg, sciezka_bazy)
    ekran = _ekran(qtbot, cfg, watek, pomost_zadan)
    _zaznacz_wiersz(ekran, "RR/2026/0002")
    monkeypatch.setattr(RozliczenieKorektyRRDialog, "exec", _rozliczenie_z_dniem(QDate(2026, 5, 1)))

    with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
        ekran._przycisk_rr_rozlicz_korekte.click()

    assert len(zapadka_okien_bledu) == 1
    assert "przed korektą" in zapadka_okien_bledu[0].tekst
    assert not ekran._zajety
    assert ekran._zaslona.isHidden()
    _zaznacz_wiersz(ekran, "RR/2026/0002")
    assert ekran._przycisk_rr_rozlicz_korekte.isEnabled()
