"""Trzy zapadki wokół `gui.styl`:

1. Kontrast WCAG każdego tokenu-tekstu wobec `TLO` i `POWIERZCHNIA` —
   tekst siada raz na jednym, raz na drugim (nagłówek karty na
   `POWIERZCHNIA`, treść formularza na `TLO`), więc reguła sprawdza OBA.
2. Jedno źródło kolorów — żaden plik w `gui/` poza `styl.py` nie ma
   prawa zawierać literału hex.
3. `arkusz` składa się i realnie trafia na `QApplication`.

`qapp` w teście 3 to fixture pytest-qt — SINGLETON aplikacji Qt dla
całego biegu testów (patrz inne `test_gui_*.py`, żaden nie tworzy
`QApplication` samodzielnie). Budowanie drugiej instancji w procesie Qt
jest błędem w czasie wykonania, więc test korzysta z tej samej."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import ast
import io
import re
import tokenize
from pathlib import Path

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QPushButton

from eliczydlo.gui import aplikacja, styl

_KATALOG_GUI = Path(__file__).resolve().parent.parent / "eliczydlo" / "gui"

#: Wzorzec literału hex koloru: `#` + 3 albo 6 cyfr szesnastkowych,
#: niepoprzedzone/niefollowowane inną cyfrą szesnastkową (żeby nie
#: łapać przypadkiem dłuższych ciągów, np. skrótów sha).
_WZORZEC_HEX = re.compile(r"(?<![0-9A-Fa-f#])#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})(?![0-9A-Fa-f])")

#: Typy tokenów `tokenize`, w których `#…` realnie COŚ MALUJE — literał
#: napisu w kodzie (zwykły string albo fragment f-stringa). Poza nimi
#: `#` w źródle Pythona zawsze zaczyna KOMENTARZ do końca fizycznej
#: linii — to własność samego parsera, nie coś, co ten test musi osobno
#: rozpoznawać: skoro skanujemy wyłącznie tokeny stringowe, komentarze
#: (`tokenize.COMMENT`) nigdy nie wchodzą pod regex. `FSTRING_MIDDLE`
#: istnieje od Pythona 3.12 (PEP 701 rozbija f-stringi na osobne
#: tokeny) — na starszych interpreterach f-string trafia do zwykłego
#: `STRING`, więc `hasattr` w bloku niżej trzyma zgodność wstecz.
_TYPY_STRINGOWE = {tokenize.STRING}
if hasattr(tokenize, "FSTRING_MIDDLE"):
    _TYPY_STRINGOWE.add(tokenize.FSTRING_MIDDLE)


def _bajty_na_znaki(linia: str, bajt_offset: int) -> int:
    """`ast.Constant.col_offset`/`end_col_offset` to przesunięcie w
    BAJTACH utf-8 danej linii (udokumentowana właściwość CPythona —
    kolumny AST liczy tokenizer C, bajtowo), a `tokenize` (moduł czysto
    pythonowy) liczy w ZNAKACH. W pliku pełnym polskich znaków
    diakrytycznych (`ż`, `ł`, `ą`…, po 2 bajty w utf-8 każdy) to nie
    teoria: linia z dwoma takimi znakami przed offsetem daje różnicę
    dokładnie dwóch pozycji między AST a `tokenize` — zmierzone wprost
    na `polecenia.py:1266` przy pisaniu tej funkcji, gdzie surówna
    zgodność `(lineno, col, end_lineno, end_col)` między obiema
    stronami fałszywie NIE rozpoznawała prawdziwego docstringu jako
    docstringu. Konwersja: zakoduj linię do bajtów, utnij do
    `bajt_offset`, zdekoduj z powrotem, zmierz długość w znakach."""
    return len(linia.encode("utf-8")[:bajt_offset].decode("utf-8"))


def _pozycje_docstringow(tresc: str) -> set[tuple[int, int, int, int]]:
    """`(lineno, col_znakowy, end_lineno, end_col_znakowy)` każdego
    węzła `ast.Constant` będącego docstringiem modułu, klasy albo
    funkcji — jedynych miejsc, gdzie zwykły literał napisowy w kodzie
    NIE jest czymś, co program maluje na ekranie, tylko prozą dla
    czytelnika (patrz `test_zero_hex_poza_styl_py`, uzasadnienie
    zakresu). Kolumny przeliczone na znaki przez `_bajty_na_znaki`, żeby
    dawały się bezpośrednio porównać z pozycjami tokenów `tokenize`.

    F-string NIGDY nie jest docstringiem (`ast` reprezentuje go jako
    `JoinedStr`, nie `Constant` — sam parser Pythona to wymusza), więc
    `FSTRING_MIDDLE` nie potrzebuje analogicznego wykluczenia."""
    drzewo = ast.parse(tresc)
    linie = tresc.splitlines()
    pozycje: set[tuple[int, int, int, int]] = set()

    def _dodaj(wezel: ast.AST) -> None:
        cialo = getattr(wezel, "body", None)
        if not cialo:
            return
        pierwsza = cialo[0]
        if (
            isinstance(pierwsza, ast.Expr)
            and isinstance(pierwsza.value, ast.Constant)
            and isinstance(pierwsza.value.value, str)
        ):
            w = pierwsza.value
            assert w.end_lineno is not None and w.end_col_offset is not None
            col = _bajty_na_znaki(linie[w.lineno - 1], w.col_offset)
            end_col = _bajty_na_znaki(linie[w.end_lineno - 1], w.end_col_offset)
            pozycje.add((w.lineno, col, w.end_lineno, end_col))

    _dodaj(drzewo)
    for wezel in ast.walk(drzewo):
        if isinstance(wezel, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            _dodaj(wezel)
    return pozycje


def _naruszenia_w_pliku(plik: Path) -> list[str]:
    """Literały hex WYŁĄCZNIE w tokenach-stringach kodu — nie w
    komentarzach (poza stringiem `#` zawsze zaczyna komentarz, patrz
    `_TYPY_STRINGOWE`) i nie w docstringach modułu/klasy/funkcji (patrz
    `_pozycje_docstringow`). Numer linii liczony przez zliczenie `\\n`
    w treści tokenu PRZED trafieniem — token stringowy bywa
    wieloliniowy (potrójny cudzysłów), a `tok.start` wskazuje tylko
    jego PIERWSZĄ linię."""
    tresc = plik.read_text(encoding="utf-8")
    docstringi = _pozycje_docstringow(tresc)
    naruszenia: list[str] = []
    for tok in tokenize.generate_tokens(io.StringIO(tresc).readline):
        if tok.type not in _TYPY_STRINGOWE:
            continue
        if tok.type == tokenize.STRING:
            klucz = (tok.start[0], tok.start[1], tok.end[0], tok.end[1])
            if klucz in docstringi:
                continue
        for trafienie in _WZORZEC_HEX.finditer(tok.string):
            prefiks = tok.string[: trafienie.start()]
            nr_linii = tok.start[0] + prefiks.count("\n")
            naruszenia.append(f"{plik}:{nr_linii}: literał hex {trafienie.group()!r}")
    return naruszenia


def _luminancja_kanalu(skladowa: int) -> float:
    """Relatywna luminancja JEDNEGO zlinearyzowanego kanału sRGB, wzór
    WCAG 2.x — patrz docstring `gui/styl.py` sekcja "Korekta pod
    kontrast WCAG" dla wyprowadzenia."""
    c = skladowa / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _luminancja(hex_koloru: str) -> float:
    h = hex_koloru.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return 0.2126 * _luminancja_kanalu(r) + 0.7152 * _luminancja_kanalu(g) + 0.0722 * _luminancja_kanalu(b)


def _kontrast(a: str, b: str) -> float:
    """`(L1+0,05)/(L2+0,05)` dla jaśniejszej z dwóch barw w liczniku —
    wzór WCAG, symetryczny względem kolejności argumentów."""
    la, lb = _luminancja(a), _luminancja(b)
    jasniejsza, ciemniejsza = max(la, lb), min(la, lb)
    return (jasniejsza + 0.05) / (ciemniejsza + 0.05)


_PROG_AA = 4.5

#: Tokeny UŻYWANE jako kolor tekstu treści (nie wypełnienia, nie
#: obramowania) — dokładnie te, które `arkusz` wstawia w regułach
#: `color:` na zwykłym, aktywnym widżecie.
#:
#: Celowo POMINIĘTE są wszystkie tokeny wypełnieniowe: `AKCENT_MOCNY`
#: (wcześniej `AKCENT_JASNY`), `SUKCES_WYPELNIENIE`,
#: `OSTRZEZENIE_WYPELNIENIE`, `BLAD_WYPELNIENIE` oraz cała rodzina
#: `*_TLO`. Żaden z nich nie trafia nigdy do reguły `color:` — mierzenie
#: ich kontrastu jako tekstu byłoby sprawdzaniem czegoś, co się nie
#: zdarza. Kontrast BIAŁEGO napisu na czterech wypełnieniach, które taki
#: napis realnie noszą, jest policzony i zapisany w komentarzu przy
#: regule `QLabel[rola="pasek-srodowiska"]` w `styl.qss`.
_TOKENY_TEKSTOWE = {
    "TEKST": styl.TEKST,
    "TEKST_TRESCI": styl.TEKST_TRESCI,
    "TEKST_DRUGORZEDNY": styl.TEKST_DRUGORZEDNY,
    "TEKST_WYGASZONY": styl.TEKST_WYGASZONY,
    "AKCENT": styl.AKCENT,
    "AKCENT_MOCNY": styl.AKCENT_MOCNY,
    "SUKCES": styl.SUKCES,
    "OSTRZEZENIE": styl.OSTRZEZENIE,
    "BLAD": styl.BLAD,
}

#: Jawne wyjątki od progu AA, każdy z POWODEM — reguła sama (test niżej)
#: nie wybacza nic bez wpisu tutaj.
_WYJATKI_KONTRASTU = {
    "TEKST_WYGASZONY": (
        "wyłącznie dla wyłączonych kontrolek (`:disabled`), nigdy dla "
        "treści — kontrolka wyłączona nie musi być równie czytelna co "
        "aktywna; patrz komentarz przy stałej w styl.py."
    ),
}


def test_kontrast_tokenow_tekstowych_wobec_tla_i_powierzchni():
    """Zapadka 1 — MUTACJA (dowód, że test gryzie): podmień `styl.TEKST`
    na coś jasnego, np. `\"#FDFDFD\"` (kolor tła samego siebie, kontrast
    1:1) i uruchom ten test — musi spaść na czerwono, bo `TEKST` nie jest
    w `_WYJATKI_KONTRASTU`. Zweryfikowane ręcznie przy pisaniu testu
    (kopia pliku, mutacja, uruchomienie, przywrócenie z kopii — bez
    `git checkout`, bo inne ścieżki repo mają niezacommitowane zmiany)."""
    bledy: list[str] = []
    for nazwa, hex_tokenu in _TOKENY_TEKSTOWE.items():
        kontrast_tlo = _kontrast(hex_tokenu, styl.TLO)
        kontrast_powierzchnia = _kontrast(hex_tokenu, styl.POWIERZCHNIA)

        if nazwa in _WYJATKI_KONTRASTU:
            continue

        if kontrast_tlo < _PROG_AA:
            bledy.append(
                f"{nazwa} ({hex_tokenu}) ma kontrast {kontrast_tlo:.2f}:1 na TLO "
                f"({styl.TLO}) — poniżej progu AA {_PROG_AA}:1"
            )
        if kontrast_powierzchnia < _PROG_AA:
            bledy.append(
                f"{nazwa} ({hex_tokenu}) ma kontrast {kontrast_powierzchnia:.2f}:1 na "
                f"POWIERZCHNIA ({styl.POWIERZCHNIA}) — poniżej progu AA {_PROG_AA}:1"
            )

    assert not bledy, "Tokeny tekstowe poniżej progu AA:\n" + "\n".join(bledy)


def test_zero_hex_poza_styl_py():
    """Zapadka 2 — MUTACJA: dopisz `self.setStyleSheet("color: #123456")`
    w dowolnym pliku `gui/` poza `styl.py` (np. `okno_glowne.py`) i
    uruchom — musi spaść na czerwono z file:line wskazującym dopisaną
    linię. Zweryfikowane ręcznie tą samą metodą kopii pliku co wyżej.

    Przedmiotem testu jest literał, który REALNIE COŚ MALUJE — string w
    kodzie. Wcześniejsza wersja skanowała surowy tekst KAŻDEJ linii i
    myliła to z „tekstem wyglądającym jak hex": numer zgłoszenia cytowany
    w komentarzu albo docstringu (`#102`, `#105`: każda liczba
    trzycyfrowa jest poprawnym hex-em) fałszywie czerwienił bramkę,
    mimo że nic w programie z tego literału nie maluje. Naprawa mierzy
    właściwą rzecz zamiast rozluźniać regułę: skanuje wyłącznie tokeny
    stringowe (`_TYPY_STRINGOWE`, `tokenize`), z wyjątkiem docstringów
    (`_pozycje_docstringow`, `ast`) — patrz `_naruszenia_w_pliku`."""
    naruszenia: list[str] = []
    for plik in sorted(_KATALOG_GUI.rglob("*.py")):
        if plik.name == "styl.py":
            continue
        if "__pycache__" in plik.parts:
            continue
        naruszenia.extend(_naruszenia_w_pliku(plik))

    assert not naruszenia, "Literały hex koloru poza styl.py:\n" + "\n".join(naruszenia)


def test_arkusz_sklada_sie_i_stosuje(qapp):
    """Zapadka 3 — MUTACJA: podmień `return f\"\"\"...\"\"\"` w
    `styl.arkusz` na `return \"\"` i uruchom — pierwsza asercja
    (niepusty tekst z tokenami) musi spaść na czerwono. Zweryfikowane
    ręcznie tą samą metodą kopii pliku co wyżej.

    `qapp` to singleton QApplication z pytest-qt (ten sam, którego
    używają wszystkie inne `test_gui_*.py`) — dokładnie ta sama
    aplikacja, na którą `gui.aplikacja.uruchom` woła
    `app.setStyleSheet(styl.arkusz)` zaraz po jej utworzeniu."""
    tekst = styl.arkusz()

    assert tekst.strip() != ""
    for token in (styl.TLO, styl.TEKST, styl.AKCENT, styl.BLAD, styl.SUKCES):
        assert token in tekst, f"arkusz() nie zawiera wartości tokenu {token!r}"

    qapp.setStyleSheet(tekst)
    assert qapp.styleSheet() == tekst


def test_czcionka_z_repo_jest_znana_qt(qapp):
    """Po `wczytaj_czcionki` Qt zna rodzinę, którą nazywa `KROJ`.

    MUTACJA: zmień nazwę pliku w `_CZCIONKI` na nieistniejący — `wczytaj_czcionki`
    zapisze ostrzeżenie, a ta asercja spadnie."""
    aplikacja.wczytaj_czcionki()

    assert "IBM Plex Sans" in QFontDatabase.families()
    assert styl.KROJ.startswith('"IBM Plex Sans"')


@pytest.mark.parametrize("rola", [None, "glowny", "nieodwracalny"])
def test_przycisk_z_arkuszem_ma_wysokosc_z_tokenu(qapp, qtbot, rola):
    """Całkowita wysokość przycisku z ramką to `WYSOKOSC_PRZYCISKU`, w każdej roli.

    MUTACJA: w `styl.qss` przy `QPushButton` ustaw pionowy padding `4px` —
    przycisk urośnie ponad 32 px i test spada."""
    qapp.setStyleSheet(styl.arkusz())
    przycisk = QPushButton("Zapisz")
    qtbot.addWidget(przycisk)
    if rola is not None:
        przycisk.setProperty("rola", rola)
    przycisk.ensurePolished()

    assert przycisk.sizeHint().height() == styl.WYSOKOSC_PRZYCISKU
