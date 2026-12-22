""": każda funkcja mutująca adaptera, której ekran jest na stronie, ma
test HTTP dowodzący SKUTKU (wiersz w bazie, wpis w `dziennik_zdarzen`,
bajt w `dane/eksport/`, wiersz w kolejce), nie samego kodu 200.

Zbiór funkcji mutujących jest wyliczany MECHANICZNIE z `klienci/polecenia.py`
(`funkcje_mutujace_adaptera`): funkcja publiczna, która woła funkcję
domenową z `transakcja`/`operacja` albo pisze plik (`write_text`,
`write_bytes`, `open("w")`) — także pośrednio, do dwóch poziomów w głąb.
`mapa_pokrycia.MAPA` przypisuje każdej ekran i etap; test żąda kompletności
mapy, więc nowa funkcja mutująca adaptera czerwieni bramkę, dopóki nie
dostanie wpisu.

Kiedy funkcja wymaga testu HTTP:
1. gdy którakolwiek trasa w `web/**` ją woła (wyliczone z AST tras) —
   „ekran jest już na stronie”;
2. gdy jej etap należy do `ekrany_gui.ETAPY_ZAMKNIETE` — wtedy musi być
   także podpięta do trasy (albo mieć decyzję „tylko CLI”).

Test HTTP oznacza się `@pokrywa_mutacje("funkcja", …)` (`mapa_pokrycia`).

MUTACJA-DOWOD: (1) usunięcie dekoratora `@pokrywa_mutacje(
"eksportuj_ksiege")` z testu eksportu księgi → czerwony
`test_funkcja_wpieta_w_trase_ma_test_http[eksportuj_ksiege]`; (2) test
oznaczony `@pokrywa_mutacje`, który sprawdza tylko `status_code == 200` →
czerwony `test_testy_pokrycia_sprawdzaja_skutek`; (3) skasowanie wpisu
`zamknij_rok` z `mapa_pokrycia.MAPA` → czerwony
`test_mapa_obejmuje_wszystkie_funkcje_mutujace`. Po cofnięciu zielono,
`git grep MUTACJA-DOWOD` pokazuje wyłącznie ten opis.
"""

from __future__ import annotations

import ast
import functools
import textwrap
from pathlib import Path

import pytest

from eliczydlo.web import ekrany_gui
from tests.klasyfikator_mutujacych import POLECENIA, funkcje_mutujace_adaptera
from tests.test_architektura import (
    PACKAGE_ROOT,
    _cele_wywolan,
    _mapa_importow,
    _parsuj,
    _wszystkie_pliki_py,
)
from tests.web.mapa_pokrycia import BEZ_STRONY, DODATKOWE_MUTUJACE, MAPA, ZASTAPIONE_NA_STRONIE

PREFIKS_POLECEN = "eliczydlo.klienci.polecenia."
KOLEJKA_ZLEC = "eliczydlo.uslugi.kolejka.zlec"
KATALOG_TESTOW = Path(__file__).parent

# Dowód skutku to odczyt bazy, dziennika, kolejki albo pliku w asercji testu.
#: Liczą się nazwy wołanych funkcji i metod (np. `conn.execute`, `_wiersz_w_bazie`,
#: `path.read_bytes()`), napisy SELECT w kodzie oraz fikstury dające dostęp do
#: bazy albo katalogu danych. Nie liczą się nazwa testu, docstring ani adresy
#: URL, bo one nic nie sprawdzają.
ZNACZNIKI_SKUTKU = ("execute", "wiersz", "dziennik", "kolejk", "eksport", "read_bytes", "read_text", "exists", "glob")
ZMIENNE_SKUTKU = ("conn", "baza", "db", "tmp_path", "ustawienia", "podmiot")


# --- wyliczanie funkcji adaptera wpiętych w trasy -----------------------------
# (klasyfikator funkcji mutujących: `tests/klasyfikator_mutujacych.py`)


def funkcje_publiczne_adaptera() -> set[str]:
    return {
        n.name
        for n in _parsuj(POLECENIA).body
        if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")
    }


def _rodzaje_zlecane_w_trasie(drzewo: ast.Module, mapa: dict[str, str]) -> set[str]:
    """Rodzaje zadań (literały) przekazane do `uslugi.kolejka.zlec(conn,
    token, "<rodzaj>", …)` w pliku trasy."""
    rodzaje: set[str] = set()
    for node in ast.walk(drzewo):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        baza = node.func.value
        if not (isinstance(baza, ast.Name) and f"{mapa.get(baza.id, '')}.{node.func.attr}" == KOLEJKA_ZLEC):
            continue
        argumenty = [*node.args[2:3], *(k.value for k in node.keywords if k.arg == "rodzaj")]
        for arg in argumenty:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                rodzaje.add(arg.value)
    return rodzaje


def _wolane_w_adapterze(nazwa: str, publiczne: set[str]) -> set[str]:
    """Funkcje `klienci/polecenia.py`, które adapter `nazwa` woła wprost
    (odpowiednik z napisami formularza woła adapter okna)."""
    for wezel in _parsuj(POLECENIA).body:
        if isinstance(wezel, ast.FunctionDef) and wezel.name == nazwa:
            return {
                n.func.id
                for n in ast.walk(wezel)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in publiczne
            }
    return set()


# Wynik zależy tylko od plików w repo, a test parametryzowany woła obie funkcje
# ponad sto razy; ponowny skan AST przy każdym parametrze trwał kilkanaście minut.
@functools.cache
def funkcje_wpiete_w_trasy() -> set[str]:
    """Funkcje adaptera wołane z jakiegokolwiek pliku `web/**` (AST, po
    rozwiązaniu importów): wprost (`polecenia.<funkcja>(…)`) albo przez
    kolejkę — rodzaj zadania zlecany w trasie wskazuje adapter z
    `worker.rodzaje.ADAPTERY`, a adapter może wołać kolejny adapter
    okna (`wystaw_fakture_z_formularza` → `wystaw_fakture`)."""
    from eliczydlo.worker.rodzaje import ADAPTERY

    wynik: set[str] = set()
    for sciezka in _wszystkie_pliki_py(PACKAGE_ROOT / "web"):
        drzewo = _parsuj(sciezka)
        mapa = _mapa_importow(drzewo)
        for _, cel in _cele_wywolan(drzewo, mapa):
            if cel.startswith(PREFIKS_POLECEN):
                wynik.add(cel.removeprefix(PREFIKS_POLECEN))
        wynik |= {ADAPTERY[r] for r in _rodzaje_zlecane_w_trasie(drzewo, mapa) if r in ADAPTERY}
    publiczne = funkcje_publiczne_adaptera()
    do_sprawdzenia = list(wynik)
    while do_sprawdzenia:
        for wolana in _wolane_w_adapterze(do_sprawdzenia.pop(), publiczne) - wynik:
            wynik.add(wolana)
            do_sprawdzenia.append(wolana)
    return wynik


# Wynik zależy tylko od plików w repo, a test parametryzowany woła obie funkcje
# ponad sto razy; ponowny skan AST przy każdym parametrze trwał kilkanaście minut.
@functools.cache
def pokrycie_mutacji() -> dict[str, list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]]:
    """funkcja adaptera → [(plik::test, węzeł funkcji testowej)] z dekoratorów
    `@pokrywa_mutacje` w `tests/web/test_*.py`."""
    wynik: dict[str, list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]] = {}
    for plik in sorted(KATALOG_TESTOW.glob("test_*.py")):
        tekst = plik.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(tekst)):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dekorator in node.decorator_list:
                if not isinstance(dekorator, ast.Call):
                    continue
                cel = dekorator.func
                nazwa = cel.attr if isinstance(cel, ast.Attribute) else getattr(cel, "id", "")
                if nazwa != "pokrywa_mutacje":
                    continue
                for arg in dekorator.args:
                    assert isinstance(arg, ast.Constant) and isinstance(arg.value, str), (
                        f"{plik.name}::{node.name}: @pokrywa_mutacje przyjmuje napisy-nazwy funkcji"
                    )
                    wynik.setdefault(arg.value, []).append((f"{plik.name}::{node.name}", node))
    return wynik


# --- dowód skutku w tekście testu ----------------------------------------


def _czyta_skutek(wyrazenie: ast.AST) -> bool:
    """Wyrażenie czyta bazę, dziennik, kolejkę albo plik: woła funkcję o nazwie
    z ZNACZNIKI_SKUTKU, ma napis SELECT albo dotyka fikstury z ZMIENNE_SKUTKU."""
    for wezel in ast.walk(wyrazenie):
        if isinstance(wezel, ast.Call):
            cel = wezel.func
            nazwa = cel.attr if isinstance(cel, ast.Attribute) else getattr(cel, "id", "")
            if any(znacznik in nazwa for znacznik in ZNACZNIKI_SKUTKU):
                return True
        if isinstance(wezel, ast.Name) and wezel.id.startswith(ZMIENNE_SKUTKU):
            return True
        if isinstance(wezel, ast.Constant) and isinstance(wezel.value, str):
            if wezel.value.lstrip().upper().startswith("SELECT"):
                return True
    return False


def _nazwy(wyrazenie: ast.AST) -> set[str]:
    return {wezel.id for wezel in ast.walk(wyrazenie) if isinstance(wezel, ast.Name)}


def _dowodzi_skutku(funkcja: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Test dowodzi skutku, gdy jego asercja sprawdza wynik odczytu bazy, dziennika,
    kolejki albo pliku. Zmienna przypisana z takiego odczytu (także przez kolejne
    przypisania) liczy się jak odczyt. Sam kod odpowiedzi HTTP i tekst strony
    nie są dowodem, bo nie pokazują, co zapisano."""
    skutkowe: set[str] = set()
    zmieniono = True
    while zmieniono:
        zmieniono = False
        for wezel in ast.walk(funkcja):
            if not isinstance(wezel, (ast.Assign, ast.AnnAssign)) or wezel.value is None:
                continue
            cele = wezel.targets if isinstance(wezel, ast.Assign) else [wezel.target]
            if _czyta_skutek(wezel.value) or _nazwy(wezel.value) & skutkowe:
                nowe = set().union(*(_nazwy(cel) for cel in cele)) - skutkowe
                if nowe:
                    skutkowe |= nowe
                    zmieniono = True
    return any(
        _czyta_skutek(wezel.test) or bool(_nazwy(wezel.test) & skutkowe)
        for wezel in ast.walk(funkcja)
        if isinstance(wezel, ast.Assert)
    )


MUTUJACE = sorted(funkcje_mutujace_adaptera())


# --- testy harnessu -----------------------------------------------------------


def test_heurystyka_widzi_znane_funkcje_mutujace_i_pomija_odczyty():
    zbior = set(MUTUJACE)
    assert {"eksportuj_ksiege", "zapisz_wydruk_zaliczki", "sprawdz_integralnosc_bazy", "zamknij_rok"} <= zbior
    assert not zbior & {"pobierz_dane_pulpitu", "pobierz_wiersze_ksiegi", "pobierz_skrzynke_pracy", "pobierz_diagnostyke"}


def test_mapa_obejmuje_wszystkie_funkcje_mutujace():
    brak = sorted(set(MUTUJACE) - set(MAPA) - set(BEZ_STRONY))
    assert not brak, (
        f"Funkcje mutujące adaptera bez wpisu w tests/web/mapa_pokrycia.py: {brak}. "
        "Dopisz ekran i etap, a test HTTP z @pokrywa_mutacje dodaje kolejny ekran."
    )


def test_mapa_nie_wskazuje_nieistniejacych_funkcji_ani_ekranow():
    publiczne = funkcje_publiczne_adaptera()
    klucze = {e.klucz for e in ekrany_gui.EKRANY}
    zle = sorted(f for f in MAPA if f not in publiczne)
    assert not zle, f"mapa pokrycia mutacji wskazuje funkcje, których adapter nie ma: {zle}"
    zle_ekrany = sorted(f for f, w in MAPA.items() if w.ekran not in klucze or w.etap not in ekrany_gui.ETAPY)
    assert not zle_ekrany, f"mapa pokrycia mutacji: zły ekran albo etap dla {zle_ekrany}"
    zbedne = sorted(f for f in MAPA if f not in set(MUTUJACE))
    assert not zbedne, (
        f"mapa pokrycia mutacji ma funkcje, których heurystyka nie uznaje za mutujące: {zbedne}. "
        "Albo to odczyt (usuń wpis), albo dopisz do DODATKOWE_MUTUJACE z powodem."
    )


def test_dodatkowe_mutujace_maja_powod():
    assert all(powod.strip() for powod in DODATKOWE_MUTUJACE.values())


def test_bez_strony_to_mutujace_bez_mapy_i_bez_trasy_z_powodem():
    assert all(powod.strip() for powod in BEZ_STRONY.values())
    assert set(BEZ_STRONY) <= set(MUTUJACE)
    assert not set(BEZ_STRONY) & set(MAPA)
    assert not set(BEZ_STRONY) & funkcje_wpiete_w_trasy()


@pytest.mark.parametrize("funkcja", MUTUJACE)
def test_funkcja_wpieta_w_trase_ma_test_http(funkcja):
    if funkcja in ZASTAPIONE_NA_STRONIE:
        # Strona woła zastępcę, który woła oryginał (np. bajty zamiast ścieżki);
        # test jest wymagany dla zastępcy (patrz test zamknięcia ekranu).
        assert ZASTAPIONE_NA_STRONIE[funkcja] in MAPA
        return
    if funkcja in BEZ_STRONY:
        return
    if funkcja not in funkcje_wpiete_w_trasy():
        assert funkcja in MAPA  # ekranu jeszcze nie ma na stronie: wymóg dopiero po wpięciu
        return
    assert funkcja in pokrycie_mutacji(), (
        f"{funkcja} jest wołana z trasy w web/**, ale żaden test nie ma @pokrywa_mutacje({funkcja!r}). "
        "pokrycia mutacji: test HTTP musi sprawdzić skutek (baza, dziennik, eksport, kolejka), nie kod 200."
    )


def test_etapy_zamkniete_maja_funkcje_wpiete_i_przetestowane():
    wpiete = funkcje_wpiete_w_trasy()
    pokryte = set(pokrycie_mutacji())
    for funkcja, wpis in sorted(MAPA.items()):
        if wpis.etap not in ekrany_gui.ETAPY_ZAMKNIETE or funkcja in ekrany_gui.TYLKO_CLI:
            continue
        zastepca = ZASTAPIONE_NA_STRONIE.get(funkcja)
        if zastepca is not None:
            assert zastepca in MAPA and zastepca in wpiete and zastepca in pokryte, (
                f"{funkcja} zastąpiona na stronie przez {zastepca}, a ta nie jest w mapie, wpięta i przetestowana"
            )
            continue
        assert funkcja in wpiete, f"etap {wpis.etap} zamknięty, a {funkcja} nie jest podpięta do żadnej trasy web/**"
        assert funkcja in pokryte, f"etap {wpis.etap} zamknięty, a {funkcja} nie ma testu @pokrywa_mutacje"


def test_testy_pokrycia_wskazuja_znane_funkcje():
    nieznane = sorted(set(pokrycie_mutacji()) - set(MAPA))
    assert not nieznane, f"@pokrywa_mutacje z nazwami spoza mapy pokrycia mutacji: {nieznane}"


def test_testy_pokrycia_sprawdzaja_skutek():
    """Test zagląda do bazy, dziennika, kolejki albo pliku (a nie tylko do kodu
    odpowiedzi). Kryterium: `_dowodzi_skutku` na węźle testu z AST."""
    bez_skutku = sorted(
        f"{nazwa} (@pokrywa_mutacje({funkcja!r}))"
        for funkcja, testy in pokrycie_mutacji().items()
        for nazwa, wezel in testy
        if not _dowodzi_skutku(wezel)
    )
    assert not bez_skutku, (
        "testy nie sprawdzają skutku, bo ich asercje nie czytają bazy, dziennika, kolejki ani pliku:\n"
        + "\n".join(bez_skutku)
    )


def _funkcja_z_zrodla(zrodlo: str) -> ast.FunctionDef:
    wezel = ast.parse(textwrap.dedent(zrodlo)).body[0]
    assert isinstance(wezel, ast.FunctionDef)
    return wezel


def test_dowod_skutku_odrzuca_test_tylko_na_kod_odpowiedzi():
    """Nazwa z „eksport” i „kolejka”, docstring z „dziennik” i adres URL nie są
    dowodem: asercja sprawdza tylko status."""
    funkcja = _funkcja_z_zrodla('''
        def test_eksport_kolejka_200(klient):
            """Wiersz w dzienniku, plik w eksporcie."""
            odp = klient.post("/eksport/kolejka/wiersz")
            assert odp.status_code == 200
    ''')
    assert not _dowodzi_skutku(funkcja)


def test_dowod_skutku_widzi_odczyt_bazy_w_asercji_i_przez_zmienna():
    funkcja = _funkcja_z_zrodla('''
        def test_zapis(klient, baza_ksiegowa):
            odp = klient.post("/zapis")
            assert odp.status_code == 200
            (zadanie,) = wiersze(baza_ksiegowa, "SELECT parametry FROM kolejka_zadan")
            parametry = zadanie[0]
            assert parametry == "x"
    ''')
    assert _dowodzi_skutku(funkcja)
