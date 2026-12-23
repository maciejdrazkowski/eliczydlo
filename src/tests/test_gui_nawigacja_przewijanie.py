"""Okno 1180x820 z nałożonym arkuszem: pozycja otwartego ekranu jest w widoku
paska nawigacji, podpowiedzi pól (w tym „Okres” w Skrzynce) mieszczą się w polu,
a podpowiedź pozycji menu ma tylko ta nazwa, która się nie mieści.

Przed poprawką `NawigacjaBoczna` zaznaczała pozycję, ale nie przewijała
obszaru, w którym leży górne drzewo (jego wysokość jest równa zawartości, więc
własnego przewijania nie ma). Ekran otwarty przyciskiem z innego ekranu mógł
mieć swoją pozycję pod dolną krawędzią paska.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import shutil
from datetime import date
from decimal import Decimal

from PySide6.QtCore import QRect
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QLineEdit, QStyle, QStyleOptionFrame

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import styl
from eliczydlo.gui.dialogi_ksef import ZaksiegujZakupDialog
from eliczydlo.gui.okno_glowne import (
    KPIR,
    KSIEGI_HANDLOWE,
    OknoGlowne,
    _GRUPY_DOLNE,
    grupy_nawigacji,
)
from eliczydlo.gui.powloka import NawigacjaBoczna
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksef.widok import WierszFakturyZakupu


@pytest.fixture
def arkusz(qapp):
    """Arkusz stylów nałożony na aplikację PRZED zbudowaniem okna: ograniczenia
    odstępów i szerokości żyją w `styl.qss`, bez nich pomiar kłamie."""
    qapp.setStyleSheet(styl.arkusz())
    yield qapp
    qapp.setStyleSheet("")


def _cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1111111111", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture(scope="module")
def szablon_bazy(tmp_path_factory):
    sciezka = tmp_path_factory.mktemp("szablon_nawigacji") / "szablon.db"
    conn = db.polacz(sciezka)
    try:
        db.migruj(conn)
    finally:
        conn.close()
    return sciezka


@pytest.fixture
def okno_1180(qtbot, arkusz, tmp_path, szablon_bazy):
    """Pełne okno z nawigacją w rozmiarze minimalnym 1180x820, już pokazane."""
    cfg = _cfg(tmp_path)
    shutil.copyfile(szablon_bazy, tmp_path / "test.db")
    watek = WatekBazy(cfg, tmp_path / "test.db")
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    okno = OknoGlowne(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(okno)
    okno.resize(1180, 820)
    okno.show()
    qtbot.waitExposed(okno)
    yield okno
    watek.zatrzymaj()
    watek.wait()


def _pozycja_w_widoku(nawigacja, numer: int) -> bool:
    """Prostokąt pozycji `numer` mieści się w obszarze, który ją pokazuje:
    w przewijanym obszarze dla górnego drzewa, a w pasku dla przypiętego dolnego."""
    element = nawigacja._elementy[numer]
    drzewo = element.treeWidget()
    prostokat = drzewo.visualItemRect(element)
    if drzewo is nawigacja._gorne:
        obszar = nawigacja._przewijanie.viewport()
    else:
        obszar = nawigacja
    poczatek = drzewo.viewport().mapTo(obszar, prostokat.topLeft())
    return obszar.rect().contains(QRect(poczatek, prostokat.size()))


def test_kazda_pozycja_nawigacji_jest_w_widoku_po_otwarciu_ekranu(qtbot, okno_1180):
    """Otwarcie ekranu z kodu (tak jak robi to przycisk na innym ekranie) ma
    pokazać jego pozycję, także gdy jest na końcu przewijanej listy. Sprawdzane
    są wszystkie pozycje, w tym ostatnia z kodu, czyli `Ustawienia`."""
    okno = okno_1180
    nawigacja = okno._nawigacja
    ostatnia = nawigacja.count() - 1
    niewidoczne = []
    for numer in range(nawigacja.count()):
        nawigacja.setCurrentRow(numer)
        qtbot.wait(10)
        if not _pozycja_w_widoku(nawigacja, numer):
            niewidoczne.append(nawigacja.item(numer).text())
    assert not niewidoczne, f"pozycje poza widokiem paska przy 1180x820: {niewidoczne}"
    assert nawigacja.currentRow() == ostatnia
    assert _pozycja_w_widoku(nawigacja, ostatnia)


def _miejsce_na_tekst_w_polu(pole: QLineEdit) -> int:
    """Szerokość, na której QLineEdit rysuje tekst i podpowiedź: obszar treści bez
    ramki, pomniejszony o 2 px marginesu z każdej strony (tak rysuje QLineEdit)."""
    opcja = QStyleOptionFrame()
    opcja.initFrom(pole)
    opcja.rect = pole.rect()
    opcja.lineWidth = pole.style().pixelMetric(QStyle.PixelMetric.PM_DefaultFrameWidth, opcja, pole)
    obszar = pole.style().subElementRect(QStyle.SubElement.SE_LineEditContents, opcja, pole)
    return obszar.width() - 4


def test_podpowiedz_okresu_w_skrzynce_miesci_sie_w_polu_przy_1180(qtbot, okno_1180):
    okno = okno_1180
    okno._nawigacja.setCurrentRow(okno._numer_ekranu["skrzynka"])
    qtbot.wait(10)
    pole = okno._ekran_skrzynka._pole_okres
    assert pole.isVisible()
    tekst = pole.placeholderText()
    assert tekst, "pole okresu ma mieć podpowiedź wskazującą format"
    szerokosc_tekstu = QFontMetrics(pole.font()).horizontalAdvance(tekst)
    assert szerokosc_tekstu <= _miejsce_na_tekst_w_polu(pole), (
        f"podpowiedź {tekst!r} ma {szerokosc_tekstu} px, pole zostawia "
        f"{_miejsce_na_tekst_w_polu(pole)} px"
    )


def _sprawdz_podpowiedzi(nawigacja: NawigacjaBoczna) -> list[str]:
    """Zwraca naruszenia: pozycja, której tekst się mieści, ma podpowiedź, albo pozycja,
    której tekst się NIE mieści, nie ma podpowiedzi równej pełnej nazwie.

    Miejsce na tekst liczy sam widget (`_szerokosc_tekstu`) z stałych arkusza, więc
    test sprawdza spójność z tym rachunkiem, a nie wygląd na pikselach."""
    naruszenia = []
    for element in nawigacja._elementy:
        tekst = element.text(0)
        metryka = QFontMetrics(element.treeWidget().font())
        mieści = metryka.horizontalAdvance(tekst) <= nawigacja._szerokosc_tekstu(element)
        podpowiedz = element.toolTip(0)
        if mieści and podpowiedz:
            naruszenia.append(f"{tekst!r} mieści się, a ma podpowiedź {podpowiedz!r}")
        if not mieści and podpowiedz != tekst:
            naruszenia.append(f"{tekst!r} jest ucięty, a podpowiedź to {podpowiedz!r}")
    return naruszenia


def _nawigacja_formy(rodzaj: str, forma: str) -> NawigacjaBoczna:
    """Pasek boczny z menu tej formy prawnej, zbudowany tak jak `OknoGlowne`."""

    def opis(grupy):
        return [(g.etykieta, g.ikona, [(p.etykieta, p.ikona) for p in g.dzieci]) for g in grupy]

    return NawigacjaBoczna(
        opis(grupy_nawigacji(rodzaj, forma)),
        opis(grupy_nawigacji(rodzaj, forma, _GRUPY_DOLNE)),
    )


@pytest.mark.parametrize("rodzaj,forma", [(KPIR, "jdg"), (KSIEGI_HANDLOWE, "sp_zoo")])
def test_podpowiedz_tylko_przy_nazwie_ktora_sie_nie_miesci_przy_1180(qtbot, arkusz, rodzaj, forma):
    """Dla każdej pozycji menu obu form prawnych: tekst mieści się w swoim miejscu
    i nie ma podpowiedzi, albo jest ucięty i podpowiedź to pełna nazwa. Nazw, które się
    nie mieszczą, nie zapisuje się na sztywno, bo bez uruchomienia nie da się ich policzyć."""
    nawigacja = _nawigacja_formy(rodzaj, forma)
    qtbot.addWidget(nawigacja)
    nawigacja.resize(styl.SZEROKOSC_NAWIGACJI, 820)
    nawigacja.show()
    qtbot.waitExposed(nawigacja)
    assert nawigacja.count() > 0
    assert _sprawdz_podpowiedzi(nawigacja) == []


def test_podpowiedzi_okna_jdg_zgodne_z_szerokoscia_pozycji(okno_1180):
    assert _sprawdz_podpowiedzi(okno_1180._nawigacja) == []


# Pola, których podpowiedź ucinała się przy 1180 px (zrzuty z po-20c): klucz ekranu
# z `OknoGlowne._numer_ekranu` i `objectName` pola.
POLA_Z_PODPOWIEDZIA = [
    ("oss", "oss_korekta_rejestracji"),
    ("oss", "oss_korekta_zakonczenia"),
    ("oss", "oss_identyfikator"),
    ("oss", "oss_identyfikator_ioss"),
    ("vat_ue", "vat_ue_sha"),
    ("vat_ue", "vat_ue_identyfikator"),
    ("vat_jpk", "korekty_pojazd_numer"),
    ("vat_jpk", "korekty_pojazd_szacunek"),
    ("vat_jpk", "korekty_zmiana_proporcja"),
    ("vat_jpk", "korekty_zmiana_data_vat26"),
    ("dra_rca_platnika", "dra_rca_kwota_wplaty"),
    ("dra_rca_platnika", "dra_rca_uwagi_wplaty"),
    ("dra_rca_platnika", "dra_rca_plik_wplaty"),
    ("remanenty", "remanent_wartosc_miesieczna"),
]


def _podpowiedz_miesci_sie(pole: QLineEdit) -> None:
    tekst = pole.placeholderText()
    assert tekst, f"{pole.objectName()}: pole ma mieć podpowiedź"
    szerokosc_tekstu = QFontMetrics(pole.font()).horizontalAdvance(tekst)
    miejsce = _miejsce_na_tekst_w_polu(pole)
    assert szerokosc_tekstu <= miejsce, (
        f"{pole.objectName()}: podpowiedź {tekst!r} ma {szerokosc_tekstu} px, pole zostawia {miejsce} px"
    )


@pytest.mark.parametrize("klucz,nazwa", POLA_Z_PODPOWIEDZIA)
def test_podpowiedz_pola_miesci_sie_w_polu_przy_1180(qtbot, okno_1180, klucz, nazwa):
    okno = okno_1180
    okno._nawigacja.setCurrentRow(okno._numer_ekranu[klucz])
    qtbot.wait(10)
    # Panel DRA i RCA stoi na dwóch ekranach (Płace i Podatki), więc nazwa pola się powtarza: liczy się widoczne.
    widoczne = [pole for pole in okno.findChildren(QLineEdit, nazwa) if pole.isVisible()]
    assert len(widoczne) == 1, nazwa
    _podpowiedz_miesci_sie(widoczne[0])


def test_podpowiedz_leasingu_w_zaksieguj_zakup_miesci_sie_w_polu(qtbot, arkusz):
    """Dialog zaksięgowania zakupu pokazany w 900 px szerokości, jak na zrzucie okno-09.
    Pole leasingu jest wyłączone, ale rysowane, więc podpowiedź da się zmierzyć."""
    wiersz = WierszFakturyZakupu(
        id=1,
        nr_ksef="KSEF-X",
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
    dialog = ZaksiegujZakupDialog(wiersz)
    qtbot.addWidget(dialog)
    dialog.resize(900, 820)
    dialog.show()
    qtbot.waitExposed(dialog)
    _podpowiedz_miesci_sie(dialog._pole_leasing_czesc)
