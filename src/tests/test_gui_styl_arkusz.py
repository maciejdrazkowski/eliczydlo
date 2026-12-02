"""Cztery zapadki wokół podziału `gui.styl` na `styl.py` (wartości) i
`styl.qss` (struktura arkusza), patrz sekcja "Podział między `styl.py` a
`styl.qss`" w docstringu `gui/styl.py`:

1. `styl.qss` nie zawiera żadnej wartości — ani literału hex, ani liczby
   pikseli ze skali odstępów/typografii wpisanej tam, gdzie powinien być
   placeholder.
2. Każdy placeholder `{NAZWA}` użyty w `styl.qss` odpowiada istniejącemu
   tokenowi w `styl.tokeny` — literówka w nazwie tokenu ma się wywalić
   w teście, a nie zostać niewidoczna aż do runtime'u.
3. `styl.arkusz` nie zostawia w wyniku żadnego nierozwiniętego
   placeholdera, a nieznany token w szablonie kończy się jawnym wyjątkiem.
4. `styl.tokeny` to sensowne, niepuste źródło prawdy — zawiera znane
   nazwy i żadna z nich nie zaczyna się od podkreślnika.

`test_gui_styl.py::test_zero_hex_poza_styl_py` skanuje wyłącznie pliki
`gui/**/*.py` — `styl.qss` nie ma rozszerzenia `.py`, więc nie wpada tam
automatycznie. Zapadka 1 niżej pokrywa dokładnie tę lukę."""

from __future__ import annotations

import re

import pytest

from eliczydlo.gui import styl

_PLIK_QSS = styl.Path(__file__).resolve().parent.parent / "eliczydlo" / "gui" / "styl.qss"

#: Ten sam wzorzec literału hex koloru, co w `test_gui_styl.py` — patrz
#: komentarz przy nim tam dla wyjaśnienia negative lookahead/lookbehind.
_WZORZEC_HEX = re.compile(r"(?<![0-9A-Fa-f#])#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})(?![0-9A-Fa-f])")

#: Wszystkie literały `<liczba>px` dopuszczone w `styl.qss` poza skalą
#: tokenów, każdy z powodem:
#: - `1px`, `2px` — szerokości obramowań (`border`, `border-bottom`), nie
#:   są elementem skali odstępów ODSTEP_XS..XL, tylko stałą właściwością
#:   linii obramowania (cienka/pogrubiona przy fokusie/zaznaczeniu).
#:
#: Lista SKURCZYŁA się z czterech pozycji do dwóch i to jest
#: kierunek, w którym ma się zmieniać — każdy zdjęty wyjątek to reguła,
#: której arkusz już nie potrzebuje:
#: - `4px` — był promieniem zaokrąglenia wpisanym wprost („osobna, celowo
#:   stała wartość estetyczna"). Propozycja podaje CZTERY
#:   promienie (`radius_px`), więc promień przestał być jedną stałą i stał
#:   się skalą: `PROMIEN_KONTROLKI`, `PROMIEN_PRZYCISKU`, `PROMIEN_KARTY`,
#:   `PROMIEN_MODALA`.
#: - `220px` — była minimalną szerokością listy podmiotów. Dziś
#:   `SZEROKOSC_SELEKTORA_PODMIOTU`; przy okazji podniesiona do 368 px,
#:   bo 220 ucinało końcówkę NIP-u (patrz komentarz przy tokenie).
_DOZWOLONE_PX_LITERALY = {"1px", "2px"}

_WZORZEC_PX = re.compile(r"(\{[A-Z_]+\}px|\d+px)")


def _tresc_qss() -> str:
    return _PLIK_QSS.read_text(encoding="utf-8")


def test_qss_nie_zawiera_literalu_hex():
    """Zapadka 1a — MUTACJA: dopisz w `styl.qss` regułę z literałem hex,
    np. `color: #123456;`, i uruchom — musi spaść na czerwono. Zweryfikowane
    ręcznie (kopia pliku, dopisanie linii, uruchomienie testu, przywrócenie
    z kopii)."""
    tresc = _tresc_qss()
    trafienia = list(_WZORZEC_HEX.finditer(tresc))
    assert not trafienia, "Literały hex koloru w styl.qss: " + ", ".join(
        t.group() for t in trafienia
    )


def test_qss_kazdy_px_jest_tokenem_albo_na_bialej_liscie():
    """Zapadka 1b — MUTACJA: podmień jeden `{ODSTEP_M}px` w `styl.qss` na
    twardą liczbę, np. `12px`, i uruchom — `12px` nie jest w
    `_DOZWOLONE_PX_LITERALY`, więc test spada na czerwono. Zweryfikowane
    ręcznie tą samą metodą kopii pliku."""
    tresc = _tresc_qss()
    naruszenia: list[str] = []
    for dopasowanie in _WZORZEC_PX.finditer(tresc):
        fragment = dopasowanie.group(1)
        if fragment.startswith("{"):
            continue
        if fragment in _DOZWOLONE_PX_LITERALY:
            continue
        naruszenia.append(fragment)

    assert not naruszenia, (
        "Literały px w styl.qss spoza skali tokenów i spoza białej listy "
        f"{sorted(_DOZWOLONE_PX_LITERALY)}: {naruszenia}"
    )


def test_qss_kazdy_placeholder_ma_odpowiadajacy_token():
    """Zapadka 2 — MUTACJA: dopisz w `styl.qss` regułę z nieistniejącym
    tokenem, np. `color: {NIE_ISTNIEJE};`, i uruchom — musi spaść na
    czerwono, bo `NIE_ISTNIEJE` nie jest kluczem `styl.tokeny`.
    Zweryfikowane ręcznie tą samą metodą kopii pliku."""
    tresc = _tresc_qss()
    nazwy_w_qss = set(styl._WZORZEC_TOKENU.findall(tresc))
    znane_tokeny = set(styl.tokeny())

    nieznane = nazwy_w_qss - znane_tokeny
    assert not nieznane, f"Placeholdery w styl.qss bez odpowiadającego tokenu w styl.py: {sorted(nieznane)}"


def test_arkusz_nie_zostawia_nierozwinietych_placeholderow():
    """Zapadka 3a — MUTACJA: dopisz w `styl.qss` `{NIE_ISTNIEJE}` i
    uruchom `styl.arkusz` — patrz test niżej (`test_arkusz_rzuca_na_nieznanym_tokenie`)
    dla tego wariantu na sztucznym szablonie. Ten test pilnuje, że w
    NORMALNYM, poprawnym arkuszu po podstawieniu nie zostaje żaden znak
    `{` pochodzący z placeholdera tokenu (same reguły QSS mają nawiasy
    klamrowe blokowe `{ ... }`, ale te nie pasują do wzorca
    `\\{[A-Z_]+\\}`, więc nie kolidują z tym sprawdzeniem)."""
    wynik = styl.arkusz()
    pozostale = styl._WZORZEC_TOKENU.findall(wynik)
    assert not pozostale, f"Nierozwinięte placeholdery w wyniku arkusz(): {pozostale}"


def test_arkusz_rzuca_na_nieznanym_tokenie(monkeypatch, tmp_path):
    """Zapadka 3b — dowodzi, że nieznany token w szablonie kończy się
    jawnym wyjątkiem, a nie cichym zostawieniem `{NIE_ISTNIEJE}` w
    wyniku. Podmienia plik `.qss`, który czyta `arkusz`, na sztuczny
    szablon z jednym zepsutym placeholderem — bez dotykania prawdziwego
    `styl.qss`."""
    fikcyjny_qss = tmp_path / "styl.qss"
    fikcyjny_qss.write_text("QWidget { color: {NIE_ISTNIEJE}; }", encoding="utf-8")
    monkeypatch.setattr(styl, "__file__", str(tmp_path / "styl.py"))

    with pytest.raises(ValueError, match="NIE_ISTNIEJE"):
        styl.arkusz()


def test_tokeny_niepuste_i_zawiera_znane_nazwy():
    """Zapadka 4 — słabsza, celowo nie-krucha wersja "tokeny to jedno
    źródło prawdy": zamiast wymagać dokładnej listy (co fałszywie
    czerwieniłoby test przy każdym nowym tokenie), sprawdza tylko, że
    `tokeny` faktycznie coś zwraca, że kilka reprezentatywnych nazw z
    każdej kategorii (kolor neutralny, kolor semantyczny, odstęp, rozmiar
    czcionki) tam jest, i że żadna nazwa nie zaczyna się od podkreślnika
    (co oznaczałoby, że coś prywatnego z modułu przeciekło do publicznego
    API). MUTACJA: usuń `TLO = "#FDFDFD"` z `styl.py` i uruchom — test
    spada, bo `"TLO"` znika z `tokeny`."""
    mapa = styl.tokeny()

    assert mapa, "styl.tokeny() nie zwróciło żadnego tokenu"
    for nazwa in ("TLO", "TEKST", "AKCENT", "ODSTEP_M", "ROZMIAR_BAZOWY"):
        assert nazwa in mapa, f"Brak spodziewanego tokenu {nazwa!r} w styl.tokeny()"

    for nazwa in mapa:
        assert not nazwa.startswith("_"), f"Token {nazwa!r} zaczyna się od podkreślnika"


@pytest.mark.parametrize(
    ("nazwa_promienia", "nazwa_wymiaru", "ksztalt"),
    [
        ("PROMIEN_WEZLA", "SREDNICA_WEZLA", "węzeł kroku nie będzie kołem"),
        ("PROMIEN_WEZLA_IKONY", "SREDNICA_WEZLA_IKONY", "węzeł ikony nie będzie kołem"),
        # Awatar (`QToolButton[rola="awatar"]`) — dopisany razem
        # z podniesieniem średnicy z 36 na 42 px.
        ("PROMIEN_AWATARA", "SREDNICA_AWATARA", "awatar nie będzie kołem"),
        # Pigułka. Arkusz makiet rysuje ją jako `border-radius: 999px`,
        # czyli kształt „stadionu"; w QSS taki skrót nie istnieje i jedynym
        # sposobem na stadion jest promień równy POŁOWIE wysokości. Do
        # Wcześniej `PROMIEN_PIGULKI` był stałą 10 px na prostokącie o
        # nieustalonej wysokości — kształt zależał wtedy od długości napisu.
        ("PROMIEN_PIGULKI", "WYSOKOSC_PIGULKI", "pigułka nie będzie stadionem"),
    ],
)
def test_promienie_sa_polowa_wymiaru(nazwa_promienia, nazwa_wymiaru, ksztalt):
    """QSS nie umie dzielić, więc wymiar kształtu i jego promień są w
    `styl.py` DWIEMA stałymi. Dwie stałe opisujące jedną liczbę to
    zaproszenie do rozjazdu — a rozjazd jest tu cichy: kształt przestaje
    być kołem (albo stadionem) i robi się zaokrąglonym prostokątem, czego
    żaden test tekstowy nie zauważy.

    Nazwa mówi o PROMIENIACH w liczbie mnogiej i test jest sparametryzowany.
    Wcześniej wszystkie cztery relacje wisiały w teście
    nazwanym `test_promien_wezla_jest_polowa_srednicy` — nazwa obiecywała
    jeden kształt, a sprawdzała cztery, więc raport z bramki mówił
    „węzeł", gdy w rzeczywistości rozjechał się awatar. Do tego pierwsza
    nieudana asercja przerywała test i ukrywała pozostałe trzy.

    MUTACJA: zmień `SREDNICA_WEZLA` na 34 bez zmiany `PROMIEN_WEZLA` —
    spada przypadek `PROMIEN_WEZLA`, a trzy pozostałe zostają zielone i
    widać, co dokładnie się rozjechało."""
    promien = getattr(styl, nazwa_promienia)
    wymiar = getattr(styl, nazwa_wymiaru)
    assert promien * 2 == wymiar, (
        f"{nazwa_promienia} ({promien}) nie jest połową "
        f"{nazwa_wymiaru} ({wymiar}) — {ksztalt}"
    )
