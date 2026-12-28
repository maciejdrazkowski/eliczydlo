"""Plik wyniku w komunikacie ekranu: w trybie zdalnym nazwa i „na serwerze”.

Wynik zapisu niesie ścieżkę pliku. Na lokalnej bazie komunikat podaje pełną
ścieżkę na tym komputerze. W trybie zdalnym to ścieżka serwera, która nic na
laptopie nie mówi: komunikat podaje samą nazwę pliku z dopiskiem „na
serwerze”, a plik pobiera przycisk obok (`test_gui_pliki_wynikowe_zdalne.py`).

Każdy scenariusz biegnie dwa razy: na oknie zdalnym (`okno`, zawsze wątek
zdalny) i na wątku testu (`watek_gotowy`: lokalny, a przy
`ELICZYDLO_TEST_WATEK=zdalny` zdalny). Oczekiwanie wynika z
`watek.tryb_zdalny`, więc bieg lokalny sprawdza obie odmiany komunikatu."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QMessageBox

from eliczydlo.gui import dialogi_dra_kedu as dra_modul
from eliczydlo.gui import dialogi_pit36l_xml as pit36l_modul
from eliczydlo.gui import okno_glowne as okno_glowne_modul
from eliczydlo.gui.dialogi_dra_kedu import PanelDraKedu
from eliczydlo.gui.dialogi_pit36l_xml import PanelXmlPit36l
from eliczydlo.gui.dialogi_proby_ksef import PrzerwaneWysylkiDialog
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.pliki_zdalne import opis_pliku
from eliczydlo.gui.screens import podatki as podatki_modul
from eliczydlo.gui.screens import remanenty as remanenty_modul
from eliczydlo.gui.screens import sprawozdanie as sprawozdanie_modul
from eliczydlo.gui.screens import vat_jpk as vat_jpk_modul
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.screens.remanenty import EkranRemanenty
from eliczydlo.gui.screens.sprawozdanie import EkranSprawozdanie
from eliczydlo.gui.screens.srodki_trwale import EkranSrodkiTrwale
from eliczydlo.gui.screens.vat_jpk import EkranVatJpk
from eliczydlo.gui.screens.zamkniecia import EkranZamkniecia
from eliczydlo.jpk.pkpir import WynikGeneracjiPKPIR
from eliczydlo.jpk.st import WynikGeneracjiST
from eliczydlo.jpk.v7m import WynikGeneracji
from eliczydlo.kpir.model import CiaglaoscRemanentow
from eliczydlo.uslugi.edeklaracje import WynikWyslania
from eliczydlo.uslugi.faktury import OdswiezenieWizualizacji
from eliczydlo.uslugi.jpk import WynikWysylkiIZapisu
from eliczydlo.uslugi.kpir import WynikRemanentu, WynikRemanentuKoncowego, WynikZbyciaSkladnika
from eliczydlo.uslugi.ksef import UzupelnienieKolumny3
from eliczydlo.uslugi.podatki import ZeznaniePit36LXml
from eliczydlo.uslugi.zus import PlikDraKedu
from tests.test_gui_faktury_sprzedaz import watek_gotowy  # noqa: F401 — fikstura
from tests.test_gui_pliki_wynikowe_zdalne import _DANE_V7M, _stan, _wynik
from tests.test_gui_pliki_zdalne import okno  # noqa: F401 — fikstura


@pytest.fixture(params=["okno_zdalne", "watek_testu"])
def srodowisko(request) -> tuple[Any, Any]:
    if request.param == "okno_zdalne":
        o = request.getfixturevalue("okno")
        assert o.watek.tryb_zdalny
        return o.cfg, o.watek
    return request.getfixturevalue("watek_gotowy")


@pytest.fixture
def komunikaty(monkeypatch) -> list[str]:
    """Treści modalnych komunikatów wyniku (okno się nie otwiera)."""
    lista: list[str] = []

    def _zapisz(_rodzic: Any, _tytul: str, tresc: str, *_a: Any, **_k: Any) -> QMessageBox.StandardButton:
        lista.append(tresc)
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "information", staticmethod(_zapisz))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(_zapisz))
    return lista


def _plik(tmp_path: Path, nazwa: str) -> Path:
    return tmp_path / "biezace" / "2026" / "wyniki" / nazwa


def _sprawdz(tekst: str, pliki: list[Path], *, zdalnie: bool) -> None:
    for plik in pliki:
        if zdalnie:
            assert f"{plik.name} (na serwerze)" in tekst, tekst
            assert str(plik.parent) not in tekst, tekst
        else:
            assert str(plik) in tekst, tekst
            assert "na serwerze" not in tekst, tekst


Scenariusz = Callable[[Any, Any, Any, Path, list[str], Any], tuple[str, list[Path]]]


def _eksport_ksiegi(qtbot, cfg, watek, tmp, komunikaty, _mp):
    plik = _plik(tmp, "ksiega.csv")
    glowne = OknoGlowne(cfg, watek, _stan())
    qtbot.addWidget(glowne)
    glowne._wynik_gotowy(okno_glowne_modul._POL_EKSPORT, plik)
    return komunikaty[-1], [plik]


def _wydruk_podatkow(id_polecenia: str) -> Scenariusz:
    def _scenariusz(qtbot, cfg, watek, tmp, komunikaty, _mp):
        ekran = EkranPodatki(cfg, watek, _stan())
        qtbot.addWidget(ekran)
        plik = _plik(tmp, f"{id_polecenia}.txt")
        ekran._wynik_gotowy(getattr(podatki_modul, id_polecenia), plik)
        return komunikaty[-1], [plik]

    return _scenariusz


def _upo_edeklaracji(qtbot, cfg, watek, tmp, _komunikaty, _mp):
    ekran = EkranPodatki(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    upo = _plik(tmp, "upo-test-REF1.xml")
    ekran._pokaz_wynik_edeklaracji(
        WynikWyslania(
            srodowisko="test", ref_id="REF1", status=200, status_opis="Przetwarzanie zakonczone",
            przyjete=True, odrzucone=False, sciezka_upo=upo, odnotowano_zlozenie=False,
        ),
        None,
    )
    return ekran._etykieta_edeklaracje.text(), [upo]


def _ekran_vat(qtbot, cfg, watek) -> EkranVatJpk:
    ekran = EkranVatJpk(cfg, watek, _stan())
    qtbot.addWidget(ekran)
    ekran._pokaz_dane_okresu = lambda dane: None  # type: ignore[method-assign]
    return ekran


def _jpk_v7m(qtbot, cfg, watek, tmp, komunikaty, _mp):
    ekran = _ekran_vat(qtbot, cfg, watek)
    v7m = _plik(tmp, "JPK_V7M-2026-03.xml")
    ekran._wynik_gotowy(
        vat_jpk_modul._POL_GENERUJ_V7M, _wynik(WynikGeneracji, okres="2026-03", sciezka_xml=v7m, dane=_DANE_V7M)
    )
    return komunikaty[-1], [v7m]


def _upo_jpk(qtbot, cfg, watek, tmp, komunikaty, _mp):
    ekran = _ekran_vat(qtbot, cfg, watek)
    upo = _plik(tmp, "UPO-2026-03.xml")
    ekran._wynik_gotowy(
        vat_jpk_modul._POL_WYSLIJ,
        _wynik(
            WynikWysylkiIZapisu, okres="2026-03", srodowisko="prod",
            wynik=SimpleNamespace(numer_referencyjny="REF"),
            status="przyjete", sciezka_upo=upo,
        ),
    )
    return komunikaty[-1], [upo]


def _jpk_pkpir(qtbot, cfg, watek, tmp, _komunikaty, _mp):
    ekran = _ekran_vat(qtbot, cfg, watek)
    pkpir = _plik(tmp, "JPK_PKPIR-2026.xml")
    ekran._wynik_gotowy(
        vat_jpk_modul._POL_GENERUJ_PKPIR,
        _wynik(WynikGeneracjiPKPIR, rok=2026, sciezka_xml=pkpir, dane=SimpleNamespace(dochod=Decimal("100.00"))),
    )
    return ekran._etykieta_pkpir.text(), [pkpir]


def _jpk_st(qtbot, cfg, watek, tmp, _komunikaty, _mp):
    ekran = _ekran_vat(qtbot, cfg, watek)
    st = _plik(tmp, "JPK_ST-2026.xml")
    ekran._wynik_gotowy(
        vat_jpk_modul._POL_GENERUJ_ST,
        _wynik(WynikGeneracjiST, rok=2026, sciezka_xml=st, dane=SimpleNamespace(wiersze=[1, 2]), ostrzezenia=()),
    )
    return ekran._etykieta_st.text(), [st]


def _ciaglosc_pierwszy_rok() -> CiaglaoscRemanentow:
    # Rok bez poprzednika: komunikat nie dopisuje zdania o ciągłości, a pola są prawdziwe, nie atrapą.
    return CiaglaoscRemanentow(
        stan="pierwszy_rok",
        rok=2026,
        rok_poprzedni=2025,
        remanent_poczatkowy=None,
        remanent_koncowy_poprzedni=None,
        roznica=None,
    )


def _zamkniecia(rodzaj: str) -> Scenariusz:
    def _scenariusz(qtbot, cfg, watek, tmp, komunikaty, _mp):
        ekran = EkranZamkniecia(cfg, watek, _stan())
        qtbot.addWidget(ekran)
        pliki = [_plik(tmp, f"{rodzaj}-kpir.csv"), _plik(tmp, f"{rodzaj}-audyt.csv")]
        if rodzaj == "miesiac":
            ekran._pokaz_wynik_zamkniecia_miesiaca(pliki)
        elif rodzaj == "poczatkowy":
            ekran._pokaz_wynik_remanentu_poczatkowego(
                _wynik(WynikRemanentu, wpis_id=1, eksport=pliki, ciaglosc=_ciaglosc_pierwszy_rok())
            )
        else:
            ekran._pokaz_wynik_remanentu_koncowego(
                _wynik(WynikRemanentuKoncowego, remanent_id=2, eksport=pliki, ciaglosc=_ciaglosc_pierwszy_rok())
            )
        return komunikaty[-1], pliki

    return _scenariusz


def _eksport_remanentow(qtbot, cfg, watek, tmp, komunikaty, _mp):
    ekran = EkranRemanenty(cfg, watek)
    qtbot.addWidget(ekran)
    plik = _plik(tmp, "remanenty.csv")
    ekran._wynik_gotowy(remanenty_modul._POL_EKSPORT, plik)
    return komunikaty[-1], [plik]


def _sprawozdanie(qtbot, cfg, watek, tmp, komunikaty, _mp):
    ekran = EkranSprawozdanie(cfg, watek)
    qtbot.addWidget(ekran)
    plik = _plik(tmp, "sprawozdanie-2026.csv")
    ekran._wynik_gotowy(sprawozdanie_modul._POL_EKSPORT, plik)
    return komunikaty[-1], [plik]


def _zbycie_srodka(qtbot, cfg, watek, tmp, komunikaty, _mp):
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    pliki = [_plik(tmp, "kpir-st.csv"), _plik(tmp, "audyt-st.csv")]
    zbycie = SimpleNamespace(kpir_wpis_id=3, wylaczenie_id=None, koszt_pominiety_powod=None, luki=())
    ekran._pokaz_wynik_zbycia(_wynik(WynikZbyciaSkladnika, zbycie=zbycie, eksport=pliki))
    return komunikaty[-1], pliki


def _metadane_jpk_st(qtbot, cfg, watek, tmp, komunikaty, _mp):
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    pliki = [_plik(tmp, "jpk-st-kpir.csv")]
    ekran._pokaz_wynik_jpk_st((pliki, ""))
    return komunikaty[-1], pliki


def _dra_kedu(qtbot, cfg, watek, tmp, _komunikaty, monkeypatch):
    monkeypatch.setattr(dra_modul.polecenia, "wydruk_kontrolny_dra_kedu", lambda _w: "")
    panel = PanelDraKedu(cfg, watek)
    qtbot.addWidget(panel)
    plik = _plik(tmp, "DRA-2026-03.xml")
    panel._wynik_gotowy(dra_modul._POL_DRA_KEDU, _wynik(PlikDraKedu, okres="2026-03", sciezka=plik, sha256="ab"))
    return panel._sciezka.text(), [plik]


def _xml_pit36l(qtbot, cfg, watek, tmp, _komunikaty, monkeypatch):
    monkeypatch.setattr(pit36l_modul.polecenia, "wydruk_kontrolny_xml_pit36l", lambda _w: "")
    panel = PanelXmlPit36l(cfg, watek, 2026)
    qtbot.addWidget(panel)
    plik = _plik(tmp, "PIT-36L-2026.xml")
    panel._wynik_gotowy(pit36l_modul._POL_XML_PIT36L, _wynik(ZeznaniePit36LXml, rok=2026, sciezka=plik, sha256="ab"))
    return panel._sciezka.text(), [plik]


def _pdf_po_probie_ksef(qtbot, cfg, watek, tmp, komunikaty, _mp):
    dialog = PrzerwaneWysylkiDialog(cfg, watek)
    qtbot.addWidget(dialog)
    pdf = _plik(tmp, "FV-1.pdf")
    dialog._pokaz_wynik_zapisu_recznego(
        SimpleNamespace(
            rozstrzygniecie=SimpleNamespace(numer="FV/1", wynik="doszla", nr_ksef="1234567890-20260301-AAAAAA-BB"),
            # Pusty wynik kolumny 3 (bez zdarzeń o KPiR): okno nie dopisuje akapitu o księdze.
            kpir=UzupelnienieKolumny3(),
            wizualizacja=OdswiezenieWizualizacji(sciezka=pdf, zapisano=True),
        )
    )
    return komunikaty[-1], [pdf]


SCENARIUSZE: dict[str, Scenariusz] = {
    "eksport_ksiegi": _eksport_ksiegi,
    "wydruk_zaliczki": _wydruk_podatkow("_POL_ZAPISZ_ZALICZKA"),
    "wydruk_pit36l": _wydruk_podatkow("_POL_ZAPISZ_PIT36L"),
    "wydruk_skladki": _wydruk_podatkow("_POL_ZAPISZ_SKLADKA"),
    "upo_edeklaracji": _upo_edeklaracji,
    "jpk_v7m": _jpk_v7m,
    "upo_jpk": _upo_jpk,
    "jpk_pkpir": _jpk_pkpir,
    "jpk_st": _jpk_st,
    "zamkniecie_miesiaca": _zamkniecia("miesiac"),
    "remanent_poczatkowy": _zamkniecia("poczatkowy"),
    "remanent_koncowy": _zamkniecia("koncowy"),
    "eksport_remanentow": _eksport_remanentow,
    "sprawozdanie": _sprawozdanie,
    "zbycie_srodka": _zbycie_srodka,
    "metadane_jpk_st": _metadane_jpk_st,
    "dra_kedu": _dra_kedu,
    "xml_pit36l": _xml_pit36l,
    "pdf_po_probie_ksef": _pdf_po_probie_ksef,
}


@pytest.mark.parametrize("nazwa", list(SCENARIUSZE))
def test_komunikat_wyniku_podaje_plik_wedlug_trybu(qtbot, tmp_path, srodowisko, komunikaty, monkeypatch, nazwa):
    cfg, watek = srodowisko
    tekst, pliki = SCENARIUSZE[nazwa](qtbot, cfg, watek, tmp_path, komunikaty, monkeypatch)
    _sprawdz(tekst, pliki, zdalnie=watek.tryb_zdalny)


def test_opis_pliku_lokalnie_pelna_sciezka_zdalnie_nazwa_na_serwerze():
    sciezka = Path("/srv/eliczydlo/dane/2026/eksport/kpir-2026-03.csv")
    assert opis_pliku(sciezka, tryb_zdalny=False) == str(sciezka)
    assert opis_pliku(str(sciezka), tryb_zdalny=False) == str(sciezka)
    assert opis_pliku(sciezka, tryb_zdalny=True) == "kpir-2026-03.csv (na serwerze)"
    assert opis_pliku(str(sciezka), tryb_zdalny=True) == "kpir-2026-03.csv (na serwerze)"
