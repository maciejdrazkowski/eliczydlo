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
from pathlib import Path

import pytest

from eliczydlo.web import ekrany_gui
from tests.test_architektura import (
    PACKAGE_ROOT,
    SRC_ROOT,
    _cele_wywolan,
    _funkcje_mutujace,
    _mapa_importow,
    _otwiera_transakcje,
    _parsuj,
    _wszystkie_pliki_py,
    _zapisuje_plik,
)
from tests.web.mapa_pokrycia import DODATKOWE_MUTUJACE, MAPA, ZASTAPIONE_NA_STRONIE

POLECENIA = PACKAGE_ROOT / "klienci" / "polecenia.py"
PREFIKS_POLECEN = "eliczydlo.klienci.polecenia."
KOLEJKA_ZLEC = "eliczydlo.uslugi.kolejka.zlec"
KATALOG_TESTOW = Path(__file__).parent

# Napisy, z których ciało testu musi coś zawierać: dowód skutku
#: czyta bazę, dziennik, kolejkę albo plik eksportu (testy mogą delegować
#: do pomocników o takich nazwach). Test tylko na kod odpowiedzi nie
#: zawiera żadnego z nich.
ZNACZNIKI_SKUTKU = (
    "SELECT",
    "conn.execute",
    "dziennik",
    "kolejka",
    "eksport",
    "read_bytes",
    "read_text",
    "wiersz",
)


# --- wyliczanie funkcji mutujących adaptera ---------------------------------


def _funkcje_modulu(modul: str) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    sciezka = (SRC_ROOT / Path(*modul.split("."))).with_suffix(".py")
    if not sciezka.is_file():
        return {}
    return {
        n.name: n
        for n in _parsuj(sciezka).body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _otwiera_do_zapisu(funkcja: ast.AST) -> bool:
    """`<cokolwiek>.open("w"|"wb"|"a"…)` — zapis pliku przez `Path.open`
    (np. eksporty CSV `csv.writer`)."""
    for node in ast.walk(funkcja):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "open":
            for arg in [*node.args, *(k.value for k in node.keywords)]:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value[:1] in ("w", "a"):
                    return True
    return False


def _z_operacja_lub_transakcja(funkcja: ast.AST) -> bool:
    for node in ast.walk(funkcja):
        if isinstance(node, ast.With):
            for pozycja in node.items:
                wyrazenie = pozycja.context_expr
                if isinstance(wyrazenie, ast.Call):
                    cel = wyrazenie.func
                    nazwa = cel.attr if isinstance(cel, ast.Attribute) else getattr(cel, "id", "")
                    if nazwa in ("operacja", "transakcja"):
                        return True
    return False


def _mutuje(
    modul: str, nazwa: str, domenowe: set[tuple[str, str]], glebokosc: int = 0, widziane: set[tuple[str, str]] | None = None
) -> bool:
    widziane = set() if widziane is None else widziane
    if (modul, nazwa) in widziane:
        return False
    widziane.add((modul, nazwa))
    if (modul, nazwa) in domenowe:
        return True
    funkcje = _funkcje_modulu(modul)
    funkcja = funkcje.get(nazwa)
    if funkcja is None:
        return False
    if _otwiera_transakcje(funkcja) or _zapisuje_plik(funkcja) or _otwiera_do_zapisu(funkcja) or _z_operacja_lub_transakcja(funkcja):
        return True
    if glebokosc >= 2:
        return False
    for node in ast.walk(funkcja):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in funkcje and node.func.id != nazwa:
            if _mutuje(modul, node.func.id, domenowe, glebokosc + 1, widziane):
                return True
    mapa = _mapa_importow(_parsuj((SRC_ROOT / Path(*modul.split("."))).with_suffix(".py")))
    for _, cel in _cele_wywolan(funkcja, mapa):
        modul_celu, _, nazwa_celu = cel.rpartition(".")
        if modul_celu.startswith("eliczydlo.") and _mutuje(modul_celu, nazwa_celu, domenowe, glebokosc + 1, widziane):
            return True
    return False


def funkcje_mutujace_adaptera() -> set[str]:
    """Publiczne funkcje `klienci/polecenia.py` o skutku trwałym (baza albo
    plik)."""
    drzewo = _parsuj(POLECENIA)
    mapa = _mapa_importow(drzewo)
    domenowe = _funkcje_mutujace()
    wynik: set[str] = set()
    for wezel in drzewo.body:
        if not isinstance(wezel, ast.FunctionDef) or wezel.name.startswith("_"):
            continue
        if _zapisuje_plik(wezel) or _otwiera_do_zapisu(wezel):
            wynik.add(wezel.name)
            continue
        for _, cel in _cele_wywolan(wezel, mapa):
            modul, _, nazwa = cel.rpartition(".")
            if modul.startswith("eliczydlo.") and _mutuje(modul, nazwa, domenowe):
                wynik.add(wezel.name)
                break
    # Adapter wołający INNY mutujący adapter tego samego modułu też mutuje
    # (np. `wystaw_fakture_z_formularza` -> `wystaw_fakture`).
    publiczne = {w.name: w for w in drzewo.body if isinstance(w, ast.FunctionDef) and not w.name.startswith("_")}
    zmieniono = True
    while zmieniono:
        zmieniono = False
        for nazwa, wezel in publiczne.items():
            if nazwa in wynik:
                continue
            if any(
                isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in wynik
                for n in ast.walk(wezel)
            ):
                wynik.add(nazwa)
                zmieniono = True
    return wynik | set(DODATKOWE_MUTUJACE)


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


def pokrycie_mutacji() -> dict[str, list[tuple[str, str]]]:
    """funkcja adaptera → [(plik::test, tekst ciała testu)] z dekoratorów
    `@pokrywa_mutacje` w `tests/web/test_*.py`."""
    wynik: dict[str, list[tuple[str, str]]] = {}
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
                cialo = ast.get_source_segment(tekst, node) or ""
                for arg in dekorator.args:
                    assert isinstance(arg, ast.Constant) and isinstance(arg.value, str), (
                        f"{plik.name}::{node.name}: @pokrywa_mutacje przyjmuje napisy-nazwy funkcji"
                    )
                    wynik.setdefault(arg.value, []).append((f"{plik.name}::{node.name}", cialo))
    return wynik


MUTUJACE = sorted(funkcje_mutujace_adaptera())


# --- testy harnessu -----------------------------------------------------------


def test_heurystyka_widzi_znane_funkcje_mutujace_i_pomija_odczyty():
    zbior = set(MUTUJACE)
    assert {"eksportuj_ksiege", "zapisz_wydruk_zaliczki", "sprawdz_integralnosc_bazy", "zamknij_rok"} <= zbior
    assert not zbior & {"pobierz_dane_pulpitu", "pobierz_wiersze_ksiegi", "pobierz_skrzynke_pracy", "pobierz_diagnostyke"}


def test_mapa_obejmuje_wszystkie_funkcje_mutujace():
    brak = sorted(set(MUTUJACE) - set(MAPA))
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


@pytest.mark.parametrize("funkcja", MUTUJACE)
def test_funkcja_wpieta_w_trase_ma_test_http(funkcja):
    if funkcja in ZASTAPIONE_NA_STRONIE:
        # Strona woła zastępcę, który woła oryginał (np. bajty zamiast ścieżki);
        # test jest wymagany dla zastępcy (patrz test zamknięcia ekranu).
        assert ZASTAPIONE_NA_STRONIE[funkcja] in MAPA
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
    """Test zagląda do bazy, dziennika, kolejki albo pliku eksportu
    (a nie tylko do kodu odpowiedzi)."""
    for funkcja, testy in pokrycie_mutacji().items():
        for nazwa, cialo in testy:
            assert any(znacznik in cialo for znacznik in ZNACZNIKI_SKUTKU), (
                f"{nazwa} (@pokrywa_mutacje({funkcja!r})) nie sprawdza skutku: żaden z {ZNACZNIKI_SKUTKU}"
            )
