"""Pliki wynikowe zapisów serwera w oknie zdalnym: przycisk pobrania i otwarcia.

Eksport księgi, JPK, UPO, wydruki zaliczek i składek, zamknięcia, remanenty,
środki trwałe, sprawozdanie, artefakty zamknięcia miesiąca, poświadczenia
złożeń i PDF po rozstrzygnięciu próby KSeF: wynik zapisu niesie ścieżkę
pliku na serwerze. Każdy z tych ekranów dostaje przycisk, który pobiera plik
do katalogu podręcznego i otwiera go stamtąd. Testy podają ekranom wyniki o
kształcie prawdziwych wyników adapterów, a plik leży w katalogu danych serwera
(`tmp/biezace`), więc pobranie idzie przez to samo łącze co w programie."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QMessageBox, QPushButton, QWidget

from eliczydlo.gui import okno_glowne as okno_glowne_modul
from eliczydlo.gui.dialogi_proby_ksef import PrzerwaneWysylkiDialog
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera
from eliczydlo.gui.screens import ksiegi_dziennik as dziennik_modul
from eliczydlo.gui.screens import ksiegi_obroty_salda as obroty_modul
from eliczydlo.gui.screens import podatki as podatki_modul
from eliczydlo.gui.screens import remanenty as remanenty_modul
from eliczydlo.gui.screens import rozliczenie_roczne as rozliczenie_modul
from eliczydlo.gui.screens import sprawozdanie as sprawozdanie_modul
from eliczydlo.gui.screens import vat_jpk as vat_jpk_modul
from eliczydlo.gui.screens.dokumenty import EkranDokumenty
from eliczydlo.gui.screens.ksiegi_dziennik import EkranDziennik
from eliczydlo.gui.screens.ksiegi_obroty_salda import EkranObrotySalda
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.screens.remanenty import EkranRemanenty
from eliczydlo.gui.screens import sme as sme_modul
from eliczydlo.gui.screens.rozliczenie_roczne import EkranRozliczenieRoczne
from eliczydlo.gui.screens.sme import EkranSme
from eliczydlo.gui.screens.sprawozdanie import EkranSprawozdanie
from eliczydlo.gui.screens.srodki_trwale import EkranSrodkiTrwale
from eliczydlo.gui.screens.vat_jpk import EkranVatJpk
from eliczydlo.gui.screens.wysylki_miesiaca import EkranWysylkiMiesiaca
from eliczydlo.gui.screens.zamkniecia import EkranZamkniecia
from eliczydlo.gui.screens.zamkniecie_krok7 import EkranZamkniecieKrok7
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.jpk.pkpir import WynikGeneracjiPKPIR
from eliczydlo.jpk.st import WynikGeneracjiST
from eliczydlo.jpk.v7m import WynikGeneracji
from eliczydlo.kpir.model import CiaglaoscRemanentow
from eliczydlo.uslugi.edeklaracje import WynikWyslania
from eliczydlo.uslugi.faktury import OdswiezenieWizualizacji
from eliczydlo.uslugi.jpk import WynikWysylkiIZapisu
from eliczydlo.uslugi.kpir import (
    WynikRemanentu,
    WynikRemanentuKoncowego,
    WynikZamknieciaRokuIEksportu,
    WynikZbyciaSkladnika,
)
from eliczydlo.uslugi.ksef import UzupelnienieKolumny3
from eliczydlo.uslugi.rozliczenie import Artefakt
from eliczydlo.zlozenia.model import Zlozenie
from tests.test_gui_pliki_zdalne import (  # noqa: F401 — fikstury i pomocniki
    ROK,
    _katalog_podreczny,
    _plik_serwera,
    okno,
    otwarte,
)


_DANE_V7M = SimpleNamespace(
    p_38_podatek_nalezny=Decimal("230.00"),
    p_48_podatek_naliczony=Decimal("115.00"),
    p_51_do_zaplaty=Decimal("115.00"),
    # Bez wyboru zwrotu nadwyżki (jak `DaneOkresuJPK.zwrot_termin = None`): P_54 wynosi zero.
    zwrot_termin=None,
    p_54_zwrot=Decimal("0"),
    odmowy_pozycji=(),
    uwagi_pozycji=(),
)


def _stan() -> StanAplikacji:
    return StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")


def _wynik(klasa: type, **pola: Any) -> Any:
    """Wynik o kształcie prawdziwej klasy bez budowania całego jej wnętrza."""
    obiekt: Any = object.__new__(klasa)
    for nazwa, wartosc in pola.items():
        object.__setattr__(obiekt, nazwa, wartosc)
    return obiekt


@pytest.fixture(autouse=True)
def _bez_okien_komunikatow(monkeypatch):
    """Komunikaty wyniku są modalne; test sprawdza ekran pod nimi."""
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))


def _panel(qtbot, watek: Any) -> PanelPlikowSerwera:
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    panel = PanelPlikowSerwera(watek, rodzic, nazwa_rodzaju="eksport")
    panel.rodzic_testu = rodzic  # type: ignore[attr-defined]  # żeby rodzic żył tak długo jak panel
    return panel


def _przyciski(panel: PanelPlikowSerwera) -> list[QPushButton]:
    return panel.findChildren(QPushButton)


def _kliknij_i_sprawdz(qtbot, okno: Any, otwarte: list[str], panel: PanelPlikowSerwera, plik: Path, tresc: bytes, *, numer: int = 0) -> None:
    """Klik w przycisk `numer` pobiera plik z serwera i otwiera kopię z katalogu podręcznego."""
    assert not panel.isHidden()
    przycisk = _przyciski(panel)[numer]
    assert plik.name in przycisk.text()
    liczba = len(otwarte)
    przycisk.click()
    qtbot.waitUntil(lambda: len(otwarte) == liczba + 1, timeout=60000)
    lokalny = Path(otwarte[-1])
    assert str(plik) in okno.lacze.pobrania_plikow
    assert lokalny != plik and lokalny.is_relative_to(_katalog_podreczny(okno))
    assert lokalny.name == plik.name and lokalny.read_bytes() == tresc


def _ekran(qtbot, klasa: type, okno: Any, *, ze_stanem: bool) -> Any:
    ekran = klasa(okno.cfg, okno.watek, _stan()) if ze_stanem else klasa(okno.cfg, okno.watek)
    qtbot.addWidget(ekran)
    return ekran


# --- sam panel ---------------------------------------------------------------


def test_panel_na_lokalnej_bazie_nie_pokazuje_przyciskow(qtbot):
    panel = _panel(qtbot, SimpleNamespace(tryb_zdalny=False))
    panel.ustaw_pliki([Path("/dane/eksport/a.csv")])
    assert panel.isHidden() and _przyciski(panel) == []


def test_panel_pokazuje_po_przycisku_na_plik_i_chowa_sie_dla_pustej_listy(qtbot, okno):
    panel = _panel(qtbot, okno.watek)
    assert panel.isHidden()
    panel.ustaw_pliki(["/serwer/a.csv", Path("/serwer/b.csv")])
    assert not panel.isHidden() and len(_przyciski(panel)) == 2
    panel.ustaw_pliki(["/serwer/c.csv"])
    assert len(_przyciski(panel)) == 1 and "c.csv" in _przyciski(panel)[0].text()
    panel.ustaw_pliki([])
    assert panel.isHidden() and _przyciski(panel) == []


def test_ponowny_zapis_pod_ta_sama_sciezka_pobiera_nowa_wersje(qtbot, okno, otwarte):
    plik = _plik_serwera(okno, "2026", "eksport", "kpir.csv", tresc=b"wersja 1")
    panel = _panel(qtbot, okno.watek)
    panel.ustaw_pliki([plik])
    _kliknij_i_sprawdz(qtbot, okno, otwarte, panel, plik, b"wersja 1")

    plik.write_bytes(b"wersja 2")
    _kliknij_i_sprawdz(qtbot, okno, otwarte, panel, plik, b"wersja 2")


# --- eksport księgi (okno główne) --------------------------------------------


def test_eksport_ksiegi_ma_przycisk_pobrania(qtbot, okno, otwarte):
    plik = _plik_serwera(okno, "2026", "eksport", "ksiega.csv", tresc=b"lp;opis\n1;test\n")
    glowne = OknoGlowne(okno.cfg, okno.watek, _stan())
    qtbot.addWidget(glowne)
    assert glowne._panel_eksportu_ksiegi is not None and glowne._panel_eksportu_ksiegi.isHidden()

    glowne._wynik_gotowy(okno_glowne_modul._POL_EKSPORT, plik)

    _kliknij_i_sprawdz(qtbot, okno, otwarte, glowne._panel_eksportu_ksiegi, plik, b"lp;opis\n1;test\n")


# --- Podatki: wydruki i UPO --------------------------------------------------


@pytest.mark.parametrize(
    "id_polecenia",
    ["_POL_ZAPISZ_ZALICZKA", "_POL_ZAPISZ_PIT36L", "_POL_ZAPISZ_SKLADKA"],
)
def test_wydruki_zaliczki_pit36l_i_skladki_maja_przycisk_pobrania(qtbot, okno, otwarte, id_polecenia):
    ekran = _ekran(qtbot, EkranPodatki, okno, ze_stanem=True)
    plik = _plik_serwera(okno, "2026", "wydruki", f"{id_polecenia}.txt", tresc=id_polecenia.encode())

    ekran._wynik_gotowy(getattr(podatki_modul, id_polecenia), plik)

    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_wydrukow, plik, id_polecenia.encode())


def test_upo_edeklaracji_ma_przycisk_pobrania_tylko_gdy_bramka_je_wydala(qtbot, okno, otwarte):
    ekran = _ekran(qtbot, EkranPodatki, okno, ze_stanem=True)
    upo = _plik_serwera(okno, "2026", "deklaracje", "upo-test-REF1.xml", tresc=b"<UPO/>")
    wynik = WynikWyslania(
        srodowisko="test", ref_id="REF1", status=200, status_opis="Przetwarzanie zakonczone",
        przyjete=True, odrzucone=False, sciezka_upo=upo, odnotowano_zlozenie=False,
    )

    ekran._pokaz_wynik_edeklaracji(wynik, None)
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_upo, upo, b"<UPO/>")

    odrzucone = WynikWyslania(
        srodowisko="test", ref_id="REF2", status=400, status_opis="Odrzucone",
        przyjete=False, odrzucone=True, sciezka_upo=None, odnotowano_zlozenie=False,
    )
    ekran._pokaz_wynik_edeklaracji(odrzucone, None)
    assert ekran._panel_upo.isHidden()


def test_teka_dla_ksiegowej_ma_przycisk_pobrania(qtbot, okno, otwarte):
    ekran = _ekran(qtbot, EkranDokumenty, okno, ze_stanem=False)
    teka = _plik_serwera(okno, "2026", "teka", "teka-ksiegowa-2026-11.zip", tresc=b"PK teka")

    ekran._pokaz_wynik_teki(SimpleNamespace(sciezka_zip=teka, pliki=("a.pdf",), braki=()))

    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_teki, teka, b"PK teka")


# --- VAT i JPK ---------------------------------------------------------------


def test_jpk_v7m_pkpir_st_i_upo_maja_przyciski_pobrania(qtbot, okno, otwarte):
    ekran = _ekran(qtbot, EkranVatJpk, okno, ze_stanem=True)
    ekran._pokaz_dane_okresu = lambda dane: None
    v7m = _plik_serwera(okno, "2026", "jpk", "JPK_V7M-2026-03.xml", tresc=b"<JPK v7m/>")
    pkpir = _plik_serwera(okno, "2026", "jpk", "JPK_PKPIR-2026.xml", tresc=b"<JPK pkpir/>")
    st = _plik_serwera(okno, "2026", "jpk", "JPK_ST-2026.xml", tresc=b"<JPK st/>")
    upo = _plik_serwera(okno, "2026", "jpk", "UPO-2026-03.xml", tresc=b"<UPO jpk/>")

    ekran._wynik_gotowy(vat_jpk_modul._POL_GENERUJ_V7M, _wynik(WynikGeneracji, okres="2026-03", sciezka_xml=v7m, dane=_DANE_V7M))
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_v7m, v7m, b"<JPK v7m/>")
    assert ekran._panel_upo.isHidden()

    ekran._wynik_gotowy(
        vat_jpk_modul._POL_WYSLIJ,
        _wynik(
            WynikWysylkiIZapisu, okres="2026-03", srodowisko="prod",
            wynik=SimpleNamespace(numer_referencyjny="REF"),
            status="przyjete", sciezka_upo=upo,
        ),
    )
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_upo, upo, b"<UPO jpk/>")

    ekran._wynik_gotowy(
        vat_jpk_modul._POL_GENERUJ_PKPIR,
        _wynik(WynikGeneracjiPKPIR, rok=2026, sciezka_xml=pkpir, dane=SimpleNamespace(dochod=Decimal("100.00"))),
    )
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_pkpir, pkpir, b"<JPK pkpir/>")

    ekran._wynik_gotowy(
        vat_jpk_modul._POL_GENERUJ_ST,
        _wynik(WynikGeneracjiST, rok=2026, sciezka_xml=st, dane=SimpleNamespace(wiersze=[1, 2]), ostrzezenia=()),
    )
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_st, st, b"<JPK st/>")


def test_nowe_generowanie_v7m_chowa_upo_poprzedniej_wysylki(qtbot, okno):
    ekran = _ekran(qtbot, EkranVatJpk, okno, ze_stanem=True)
    ekran._pokaz_dane_okresu = lambda dane: None
    upo = _plik_serwera(okno, "2026", "jpk", "UPO-stare.xml", tresc=b"<UPO/>")
    v7m = _plik_serwera(okno, "2026", "jpk", "JPK_V7M-nowy.xml", tresc=b"<JPK/>")
    ekran._wynik_gotowy(
        vat_jpk_modul._POL_WYSLIJ,
        _wynik(WynikWysylkiIZapisu, okres="2026-02", srodowisko="prod", wynik=SimpleNamespace(numer_referencyjny="R"), status="przyjete", sciezka_upo=upo),
    )
    assert not ekran._panel_upo.isHidden()

    ekran._wynik_gotowy(vat_jpk_modul._POL_GENERUJ_V7M, _wynik(WynikGeneracji, okres="2026-03", sciezka_xml=v7m, dane=_DANE_V7M))

    assert ekran._panel_upo.isHidden()


# --- zamknięcia, remanenty, rozliczenie roczne --------------------------------


def test_zamkniecie_miesiaca_roku_i_remanenty_maja_przyciski_pobrania(qtbot, okno, otwarte):
    ekran = _ekran(qtbot, EkranZamkniecia, okno, ze_stanem=True)
    kpir = _plik_serwera(okno, "2026", "eksport", "kpir-2026-03.csv", tresc=b"kpir")
    audyt = _plik_serwera(okno, "2026", "eksport", "audyt-2026-03.csv", tresc=b"audyt")
    rok = _plik_serwera(okno, "2026", "eksport", "rok-2026.csv", tresc=b"rok")
    poczatkowy = _plik_serwera(okno, "2026", "eksport", "remanent-pocz.csv", tresc=b"pocz")
    koncowy = _plik_serwera(okno, "2026", "eksport", "remanent-konc.csv", tresc=b"konc")

    ekran._pokaz_wynik_zamkniecia_miesiaca([kpir, audyt])
    assert len(_przyciski(ekran._panel_eksportu)) == 2
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_eksportu, kpir, b"kpir", numer=0)
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_eksportu, audyt, b"audyt", numer=1)

    ekran._pokaz_wynik_zamkniecia_roku(_wynik(WynikZamknieciaRokuIEksportu, rok=2026, eksport=[rok]))
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_eksportu, rok, b"rok")

    ciaglosc = CiaglaoscRemanentow(
        stan="pierwszy_rok", rok=2026, rok_poprzedni=2025,
        remanent_poczatkowy=None, remanent_koncowy_poprzedni=None, roznica=None,
    )
    ekran._pokaz_wynik_remanentu_poczatkowego(
        _wynik(WynikRemanentu, wpis_id=1, eksport=[poczatkowy], ciaglosc=ciaglosc)
    )
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_eksportu, poczatkowy, b"pocz")

    # Remanent początkowy roku 2027 jeszcze nie istnieje, więc ciągłość to `brak_danych`,
    # tak jak zwraca ją usługa przy zamknięciu roku 2026.
    ciaglosc_koncowy = CiaglaoscRemanentow(
        stan="brak_danych", rok=2027, rok_poprzedni=2026,
        remanent_poczatkowy=None, remanent_koncowy_poprzedni=None, roznica=None,
    )
    ekran._pokaz_wynik_remanentu_koncowego(
        _wynik(WynikRemanentuKoncowego, remanent_id=2, eksport=[koncowy], ciaglosc=ciaglosc_koncowy)
    )
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_eksportu, koncowy, b"konc")


def test_zamkniecie_roku_w_rozliczeniu_rocznym_ma_przycisk_pobrania(qtbot, okno, otwarte):
    ekran = _ekran(qtbot, EkranRozliczenieRoczne, okno, ze_stanem=False)
    ekran._odswiez_po_mutacji = lambda: None
    plik = _plik_serwera(okno, "2026", "eksport", "rozliczenie-2026.csv", tresc=b"rozliczenie")

    ekran._wynik_gotowy(rozliczenie_modul._POL_ZAMKNIJ_ROK, _wynik(WynikZamknieciaRokuIEksportu, rok=2026, eksport=[plik]))

    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_eksportu, plik, b"rozliczenie")


def test_eksport_remanentow_ma_przycisk_pobrania(qtbot, okno, otwarte):
    ekran = _ekran(qtbot, EkranRemanenty, okno, ze_stanem=False)
    plik = _plik_serwera(okno, "eksport", "remanenty.csv", tresc=b"data;typ")

    ekran._wynik_gotowy(remanenty_modul._POL_EKSPORT, plik)
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_eksportu, plik, b"data;typ")


def test_sprawozdanie_ma_przycisk_pobrania(qtbot, okno, otwarte):
    ekran = _ekran(qtbot, EkranSprawozdanie, okno, ze_stanem=False)
    plik = _plik_serwera(okno, "2026", "sprawozdanie", "sprawozdanie-2026.csv", tresc=b"pozycja;kwota")

    ekran._wynik_gotowy(sprawozdanie_modul._POL_EKSPORT, plik)

    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_pliku, plik, b"pozycja;kwota")


# --- środki trwałe ------------------------------------------------------------


def test_zbycie_i_jpk_st_srodkow_trwalych_maja_przyciski_pobrania(qtbot, okno, otwarte):
    ekran = _ekran(qtbot, EkranSrodkiTrwale, okno, ze_stanem=False)
    kpir = _plik_serwera(okno, "2026", "eksport", "kpir-st.csv", tresc=b"kpir st")
    audyt = _plik_serwera(okno, "2026", "eksport", "audyt-st.csv", tresc=b"audyt st")

    zbycie = SimpleNamespace(kpir_wpis_id=3, wylaczenie_id=None, koszt_pominiety_powod=None, luki=())
    ekran._pokaz_wynik_zbycia(_wynik(WynikZbyciaSkladnika, zbycie=zbycie, eksport=[kpir, audyt]))
    assert len(_przyciski(ekran._panel_eksportu)) == 2
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_eksportu, audyt, b"audyt st", numer=1)

    ekran._pokaz_wynik_jpk_st(([kpir], ""))
    assert len(_przyciski(ekran._panel_eksportu)) == 1
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_eksportu, kpir, b"kpir st")


# --- zamknięcie miesiąca (krok 7) i złożenia ---------------------------------


def test_artefakty_zamkniecia_maja_przyciski_tylko_dla_gotowych_plikow(qtbot, okno, otwarte):
    ekran = _ekran(qtbot, EkranZamkniecieKrok7, okno, ze_stanem=False)
    raport = _plik_serwera(okno, "2026", "eksport", "raport-2026-03.csv", tresc=b"raport")

    ekran._pokaz_artefakty(
        (
            Artefakt(nazwa="Raport rozliczenia", format="CSV", gotowy=True, sciezka=str(raport)),
            Artefakt(nazwa="Zapisy księgowe", format="CSV", gotowy=False, sciezka=""),
        )
    )

    assert len(_przyciski(ekran._panel_artefaktow)) == 1
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_artefaktow, raport, b"raport")


def test_poswiadczenie_zaznaczonego_zlozenia_ma_przycisk_pobrania(qtbot, okno, otwarte):
    ekran = _ekran(qtbot, EkranWysylkiMiesiaca, okno, ze_stanem=True)
    upo = _plik_serwera(okno, "2026", "zlozenia", "upo-zus.pdf", tresc=b"%PDF upo")

    def _zlozenie(sciezka: str | None) -> Zlozenie:
        return Zlozenie(
            id=None, kanal="e-deklaracje", rodzaj="PIT-36L", okres="2026", identyfikator="REF", kwota=None,
            zlozono="2027-02-01", status="przyjete", zrodlo="bramka", sciezka_potwierdzenia=sciezka, uwagi=None,
        )

    ekran._pokaz_zlozenia((_zlozenie(None), _zlozenie(str(upo))))
    assert ekran._panel_potwierdzenia.isHidden()

    ekran._tabela_zlozen.selectRow(0)
    assert ekran._panel_potwierdzenia.isHidden()  # wpis bez pliku poświadczenia

    ekran._tabela_zlozen.selectRow(1)
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_potwierdzenia, upo, b"%PDF upo")


# --- PDF po rozstrzygnięciu próby KSeF ---------------------------------------


def test_pdf_odswiezony_po_rozstrzygnieciu_proby_ma_przycisk_pobrania(qtbot, okno, otwarte):
    dialog = PrzerwaneWysylkiDialog(okno.cfg, okno.watek)
    qtbot.addWidget(dialog)
    pdf = _plik_serwera(okno, "2026", "faktury", "FV-1.pdf", tresc=b"%PDF-1.4 po KSeF")
    rozstrzygniecie = SimpleNamespace(numer="FV/1", wynik="doszla", nr_ksef="1234567890-20260301-AAAAAA-BB")

    dialog._pokaz_wynik_zapisu_recznego(
        SimpleNamespace(
            rozstrzygniecie=rozstrzygniecie,
            kpir=UzupelnienieKolumny3(),
            wizualizacja=OdswiezenieWizualizacji(sciezka=pdf, zapisano=True),
        )
    )
    _kliknij_i_sprawdz(qtbot, okno, otwarte, dialog._panel_pdf, pdf, b"%PDF-1.4 po KSeF")

    dialog._pokaz_wynik_zapisu_recznego(
        SimpleNamespace(
            rozstrzygniecie=SimpleNamespace(numer="FV/2", wynik="nie_doszla", nr_ksef=None),
            kpir=UzupelnienieKolumny3(),
            wizualizacja=OdswiezenieWizualizacji(),
        )
    )
    assert dialog._panel_pdf.isHidden()


# --- Zwolnienie SME: informacja kwartalna --------------------------------------


def test_informacja_kwartalna_sme_ma_przycisk_pobrania(qtbot, okno, otwarte):
    """Informacja za I kwartał zapisana na serwerze: okno pokazuje nazwę pliku i daje go pobrać."""
    tresc = "Informacja kwartalna SME za 1. kwartał 2026 r.\n".encode("utf-8")
    plik = _plik_serwera(okno, "2026", "eksport", "sme-informacja-2026-kw1.txt", tresc=tresc)
    ekran = _ekran(qtbot, EkranSme, okno, ze_stanem=False)
    assert ekran._panel_plikow.isHidden()

    ekran._wynik_gotowy(sme_modul._SME_INFORMACJA, plik)

    assert "sme-informacja-2026-kw1.txt (na serwerze)" in ekran._etykieta_plik.text()
    assert str(plik) not in ekran._etykieta_plik.text()
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_plikow, plik, tresc)


# --- księgi: wydruk dziennika i eksporty zestawienia (okno zdalne) -----------


def _komunikaty_informacji(monkeypatch) -> list[str]:
    """Treści komunikatów „informacja”; autouse wycisza okno, a tu zostaje lista do sprawdzenia."""
    komunikaty: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "information", staticmethod(lambda _rodzic, _tytul, tresc, *a, **k: komunikaty.append(tresc))
    )
    return komunikaty


def test_wydruk_dziennika_w_oknie_zdalnym_ma_przycisk_pobrania(qtbot, okno, otwarte, monkeypatch):
    ekran = _ekran(qtbot, EkranDziennik, okno, ze_stanem=False)
    komunikaty = _komunikaty_informacji(monkeypatch)
    tresc = b"%PDF dziennik 2026"
    plik = _plik_serwera(okno, "2026", "eksport", "dziennik-wydruk-2026.pdf", tresc=tresc)
    assert ekran._panel_wydruku.isHidden()

    ekran._wynik_gotowy(dziennik_modul._POL_WYDRUK, plik)

    assert komunikaty == ["Zapisano dziennik-wydruk-2026.pdf (na serwerze)."]
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_wydruku, plik, tresc)


def test_zestawienie_obrotow_w_oknie_zdalnym_ma_przycisk_pobrania(qtbot, okno, otwarte, monkeypatch):
    ekran = _ekran(qtbot, EkranObrotySalda, okno, ze_stanem=False)
    komunikaty = _komunikaty_informacji(monkeypatch)
    tresc = b"konto;wn;ma"
    plik = _plik_serwera(okno, "2026", "eksport", "zestawienie-obrotow-2026.csv", tresc=tresc)

    ekran._wynik_gotowy(obroty_modul._POL_ZAPISZ_CSV, plik)

    assert komunikaty == ["Zestawienie obrotów i sald zapisane: zestawienie-obrotow-2026.csv (na serwerze)"]
    assert str(plik) not in komunikaty[0]
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_eksportu, plik, tresc)


def test_ksiega_konta_w_oknie_zdalnym_ma_przycisk_pobrania(qtbot, okno, otwarte, monkeypatch):
    ekran = _ekran(qtbot, EkranObrotySalda, okno, ze_stanem=False)
    komunikaty = _komunikaty_informacji(monkeypatch)
    tresc = b"data;opis;kwota"
    plik = _plik_serwera(okno, "2026", "eksport", "ksiega-konta-400.csv", tresc=tresc)

    ekran._wynik_gotowy(obroty_modul._POL_ZAPISZ_KSIEGE, plik)

    assert komunikaty == ["Księga konta zapisana: ksiega-konta-400.csv (na serwerze)"]
    _kliknij_i_sprawdz(qtbot, okno, otwarte, ekran._panel_eksportu, plik, tresc)
