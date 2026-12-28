"""Etykiety i wartości z realnych list kodu mieszczą się w stałych szerokościach.

Każdy przypadek bierze listę z kodu (funkcja nawigacji, literały `ustaw` w
ekranach, `czego_brakuje`, stałe kolumn i kafli) i mierzy `QFontMetrics` na
realnym arkuszu stylów i czcionce, tak jak w programie. Napisów nie przepisuje
się z pamięci. Jedyny wyjątek to data: format ISO z `isoformat()`, tej samej
funkcji, której używa ekran.
"""

from __future__ import annotations

import ast
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication, QGroupBox, QTableWidget

from eliczydlo.core.config import FORMY_PRAWNE
from eliczydlo.gui import okno_glowne, powloka, styl
from eliczydlo.gui.powloka import PanelSzczegolow, zastosuj_wyglad_tabeli
from eliczydlo.gui.screens import cit as modul_cit
from eliczydlo.gui.screens import ksiegi_dziennik as modul_dziennika
from eliczydlo.gui.screens import ksiegi_plan_kont as modul_planu_kont
from eliczydlo.gui.screens import remanenty as modul_remanentow
from eliczydlo.podatki.cit import RoznicaPodatkowa

_EKRANY = Path(okno_glowne.__file__).parent / "screens"


@pytest.fixture
def arkusz_realny(qapp):
    """Arkusz stylów nałożony na `QApplication` jak w `gui.aplikacja.uruchom`,
    przywracany po teście. Czcionka przychodzi z `_kroj_pisma_testow_gui`."""
    poprzedni = QApplication.instance().styleSheet()
    qapp.setStyleSheet(styl.arkusz())
    yield qapp
    qapp.setStyleSheet(poprzedni)


def _miara_tabeli() -> QFontMetrics:
    """Metryki czcionki komórki tabeli: wygląd wspólny z programem, padding komórki z arkusza."""
    tabela = QTableWidget(1, 1)
    zastosuj_wyglad_tabeli(tabela)
    return tabela.fontMetrics()


def _literaly_ustaw(plik: Path) -> tuple[tuple[str, ...], ...]:
    """Etykiety z literałowych list `.ustaw([(etykieta, wartość), ...])` w module.

    Każda lista to osobny zestaw wierszy panelu szczegółów. Wywołania z listą
    zmienną albo z innymi kształtami są pomijane — ten test widzi tylko to, co
    stoi w kodzie jako literał."""
    drzewo = ast.parse(plik.read_text(encoding="utf-8"))
    zestawy: list[tuple[str, ...]] = []
    for wezel in ast.walk(drzewo):
        if not (
            isinstance(wezel, ast.Call)
            and isinstance(wezel.func, ast.Attribute)
            and wezel.func.attr == "ustaw"
            and wezel.args
        ):
            continue
        argument = wezel.args[0]
        if not isinstance(argument, (ast.List, ast.Tuple)) or not argument.elts:
            continue
        etykiety = [
            pozycja.elts[0].value
            for pozycja in argument.elts
            if isinstance(pozycja, ast.Tuple)
            and len(pozycja.elts) == 2
            and isinstance(pozycja.elts[0], ast.Constant)
            and isinstance(pozycja.elts[0].value, str)
        ]
        if len(etykiety) == len(argument.elts):
            zestawy.append(tuple(etykiety))
    return tuple(zestawy)


#: Ekrany, których etykiety panelu zwraca funkcja (lista par `(etykieta, wartość)`),
#: a nie literał w `ustaw(...)`. Nazwa funkcji z modułu ekranu.
_FUNKCJE_ETYKIET_PANELU: dict[str, str] = {"ksiega.py": "_szczegoly_wiersza"}


def _etykiety_zwracane_przez_funkcje(plik: Path, nazwa: str) -> tuple[str, ...]:
    drzewo = ast.parse(plik.read_text(encoding="utf-8"))
    for funkcja in ast.walk(drzewo):
        if isinstance(funkcja, ast.FunctionDef) and funkcja.name == nazwa:
            for wezel in ast.walk(funkcja):
                if isinstance(wezel, ast.Return) and isinstance(wezel.value, ast.List):
                    return tuple(
                        pozycja.elts[0].value
                        for pozycja in wezel.value.elts
                        if isinstance(pozycja, ast.Tuple)
                        and isinstance(pozycja.elts[0], ast.Constant)
                        and isinstance(pozycja.elts[0].value, str)
                    )
    raise AssertionError(f"{plik.name}: nie znaleziono funkcji {nazwa!r} zwracającej listę par")


def _zestawy_etykiet(plik: Path) -> tuple[tuple[str, ...], ...]:
    zestawy = list(_literaly_ustaw(plik))
    if plik.name in _FUNKCJE_ETYKIET_PANELU:
        zestawy.append(_etykiety_zwracane_przez_funkcje(plik, _FUNKCJE_ETYKIET_PANELU[plik.name]))
    return tuple(zestawy)


def _argumenty_wywolan(plik: Path, nazwa: str) -> tuple[str, ...]:
    """Literały pierwszego argumentu każdego wywołania `nazwa("...")` w module."""
    drzewo = ast.parse(plik.read_text(encoding="utf-8"))
    return tuple(
        wezel.args[0].value
        for wezel in ast.walk(drzewo)
        if isinstance(wezel, ast.Call)
        and isinstance(wezel.func, ast.Name)
        and wezel.func.id == nazwa
        and wezel.args
        and isinstance(wezel.args[0], ast.Constant)
        and isinstance(wezel.args[0].value, str)
    )


def _pliki_z_literalowymi_etykietami() -> tuple[str, ...]:
    """Ekrany z panelem szczegółów, których etykiety da się odczytać z kodu: literały
    w `ustaw(...)` albo lista zwracana przez funkcję z `_FUNKCJE_ETYKIET_PANELU`."""
    return tuple(
        sorted(
            plik.name
            for plik in _EKRANY.glob("*.py")
            if "PanelSzczegolow(" in plik.read_text(encoding="utf-8")
            and _zestawy_etykiet(plik)
        )
    )


#: Pozycje nawigacji, które przy `SZEROKOSC_NAWIGACJI` nie mieszczą się w całości.
#: Pasek ma stałą szerokość (budżet okna), więc te nazwy kończą się wielokropkiem,
#: a pełną nazwę daje podpowiedź (`NawigacjaBoczna._podpowiedzi_ucietych`). Ta lista
#: to decyzja, nie przeoczenie: poszerzenie paska zabrało kolumnie „Nazwa” w księgach
#: 11 px poniżej minimum (`test_gui_szerokosci_tabel_spolka`). Wszystko poza tą listą
#: musi się mieścić w całości.
_ZNANE_SKRACANE_W_NAWIGACJI = frozenset(
    {
        "Faktura zaliczkowa i rozliczeniowa",
        "Czynności cywilnoprawne (PCC)",
        "Korespondencja z urzędem",
    }
)

# --- nawigacja: pozycje bocznego paska, wszystkie rodzaje ksiąg i formy ---


def _opis(grupy) -> list[tuple[str, str, list[tuple[str, str]]]]:
    """Ten sam kształt, który `OknoGlowne.__init__` podaje do `NawigacjaBoczna`."""
    return [
        (grupa.etykieta, grupa.ikona, [(p.etykieta, p.ikona) for p in grupa.dzieci])
        for grupa in grupy
    ]


@pytest.mark.parametrize("forma", FORMY_PRAWNE)
@pytest.mark.parametrize("rodzaj", okno_glowne.OBIE_KSIEGI)
def test_etykiety_nawigacji_mieszcza_sie_w_pasku(qtbot, arkusz_realny, rodzaj, forma):
    """Każda pozycja i każda grupa pasku bocznego (górnego i dolnego drzewa) mieści
    się w szerokości, którą daje `NawigacjaBoczna._szerokosc_tekstu`. Zestawy pozycji
    idą przez `okno_glowne.grupy_nawigacji`, tak jak przy budowie okna."""
    gorne = okno_glowne.grupy_nawigacji(rodzaj, forma)
    dolne = okno_glowne.grupy_nawigacji(rodzaj, forma, okno_glowne._GRUPY_DOLNE)
    nawigacja = powloka.NawigacjaBoczna(_opis(gorne), _opis(dolne))
    qtbot.addWidget(nawigacja)
    nawigacja.resize(styl.SZEROKOSC_NAWIGACJI, 820)
    nawigacja.show()
    qtbot.waitExposed(nawigacja)

    nieznane = []
    for element in nawigacja._elementy:
        tekst = element.text(0)
        potrzebne = QFontMetrics(element.treeWidget().font()).horizontalAdvance(tekst)
        dostepne = nawigacja._szerokosc_tekstu(element)
        if potrzebne <= dostepne:
            continue
        if tekst not in _ZNANE_SKRACANE_W_NAWIGACJI:
            nieznane.append(f"{tekst!r}: {potrzebne} px, dostępne {dostepne} px")
        elif element.toolTip(0) != tekst:
            nieznane.append(f"{tekst!r}: skrócona bez podpowiedzi z pełną nazwą")
    assert not nieznane, (
        f"nawigacja {rodzaj}/{forma} przy SZEROKOSC_NAWIGACJI={styl.SZEROKOSC_NAWIGACJI} px: "
        + "; ".join(nieznane)
    )


# --- panel szczegółów: kolumna etykiet ma stałą szerokość ---


@pytest.mark.parametrize("plik", _pliki_z_literalowymi_etykietami())
def test_etykiety_panelu_szczegolow_mieszcza_sie_w_kolumnie(qtbot, arkusz_realny, plik):
    """Etykieta panelu szczegółów zawija się w stałej kolumnie (`PanelSzczegolow.ustaw`
    ustawia `setWordWrap`), więc nie ucina się w całości, tylko zawija. Kolumna
    pęka dopiero wtedy, gdy NAJDŁUŻSZE SŁOWO nie mieści się w niej: wtedy
    rozpycha układ i przesuwa wartości. Ten test mierzy właśnie to.

    Pierwsza wersja mierzyła całą etykietę w jednym wierszu. Ta wersja zakładała
    brak zawijania, którego panel nie ma, i sprawdzała coś innego niż program."""
    zestawy = _zestawy_etykiet(_EKRANY / plik)
    assert zestawy

    ucinane = []
    for zestaw in zestawy:
        panel = PanelSzczegolow()
        panel.ustaw([(etykieta, "—") for etykieta in zestaw])
        for numer, etykieta in enumerate(zestaw):
            metryka = panel._wiersze[numer][0].fontMetrics()
            najdluzsze = max((metryka.horizontalAdvance(slowo) for slowo in etykieta.split()), default=0)
            if najdluzsze > styl.SZEROKOSC_ETYKIETY_SZCZEGOLU:
                ucinane.append(f"{etykieta!r}: słowo {najdluzsze} px")
    assert not ucinane, (
        f"{plik}: słowo etykiety szersze niż kolumna {styl.SZEROKOSC_ETYKIETY_SZCZEGOLU} px: "
        + "; ".join(ucinane)
    )


# --- kafle sumy remanentów: tytuł grupy mieści się w minimum kafla ---


def test_tytuly_kafli_remanentow_mieszcza_sie_w_kaflu(qtbot, arkusz_realny):
    tytuly = _argumenty_wywolan(_EKRANY / "remanenty.py", "QGroupBox")
    assert tytuly, "remanenty.py: nie znaleziono tytułów kafli"
    ucinane = []
    for tytul in tytuly:
        grupa = QGroupBox(tytul)
        qtbot.addWidget(grupa)
        potrzebne = QFontMetrics(grupa.font()).horizontalAdvance(tytul) + 2 * styl.ODSTEP_M
        if potrzebne > modul_remanentow._SZEROKOSC_KAFLA_MIN:
            ucinane.append(f"{tytul!r}: {potrzebne} px")
    assert not ucinane, (
        f"tytuły kafli szersze niż minimum {modul_remanentow._SZEROKOSC_KAFLA_MIN} px: "
        + "; ".join(ucinane)
    )


# --- CIT: kolumna „Brakuje” z wartości `czego_brakuje` ---


def _wartosci_czego_brakuje() -> tuple[str, ...]:
    """Wszystkie niepuste wartości `czego_brakuje`, jakie zwraca kod dla pytania
    o odpowiedź: po jednym wierszu na każdą gałąź warunku w `brak_odpowiedzi`."""
    wiersze = (
        RoznicaPodatkowa(
            id=1, okres_id=1, data_ujecia=date(2026, 12, 31), rodzaj="przychod_niepodatkowy",
            kwota=Decimal("1"), opis="", podstawa_prawna="", dekret_id=None,
            wymaga_odpowiedzi=True,
        ),
        RoznicaPodatkowa(
            id=2, okres_id=1, data_ujecia=date(2026, 12, 31), rodzaj="koszt_podatkowy_spoza_ksiag",
            kwota=Decimal("1"), opis="", podstawa_prawna="", dekret_id=None,
            wymaga_odpowiedzi=True,
        ),
    )
    wartosci = tuple(w.czego_brakuje for w in wiersze)
    assert all(wartosci), "obie gałęzie powinny dać niepusty napis"
    return wartosci


@pytest.mark.parametrize("wartosc", _wartosci_czego_brakuje())
def test_kolumna_brakuje_cit_mieści_wartosc(qtbot, arkusz_realny, wartosc):
    szerokosc = modul_cit._SZEROKOSC_BRAKUJE_ROZNIC
    potrzebne = _miara_tabeli().horizontalAdvance(wartosc) + 2 * styl.ODSTEP_M
    assert szerokosc >= potrzebne, (
        f"CIT „Brakuje”: kolumna {szerokosc} px, {wartosc!r} potrzebuje {potrzebne} px"
    )


# --- daty w tabelach ksiąg: format ISO z ekranu (RRRR-MM-DD) ---


@pytest.mark.parametrize(
    ("modul", "kolumna"),
    [
        (modul_planu_kont, 6),
        (modul_planu_kont, 7),
        (modul_dziennika, 1),
        (modul_dziennika, 2),
    ],
    ids=["plan-kont-obowiazuje-od", "plan-kont-zamkniete-od", "dziennik-data-operacji", "dziennik-data-zaksiegowania"],
)
def test_kolumna_daty_ksiegi_mieści_pelna_date(qtbot, arkusz_realny, modul, kolumna):
    szerokosc = modul._SZEROKOSCI_KOLUMN[kolumna]
    potrzebne = _miara_tabeli().horizontalAdvance(date(2026, 12, 31).isoformat()) + 2 * styl.ODSTEP_M
    assert szerokosc >= potrzebne, (
        f"{modul.__name__} kolumna {kolumna}: {szerokosc} px, data potrzebuje {potrzebne} px"
    )
