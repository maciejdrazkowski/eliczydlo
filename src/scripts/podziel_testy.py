#!/usr/bin/env python3
"""Podział testów bez okna na równoległe części dla joba `testy` w `tests.yml`.

Cały zestaw bez okna przestał mieścić się w limicie 45 minut (bieg `main`
48249381529 został anulowany po 45 min 15 s), więc `tests.yml` biegnie
w kilku równoległych częściach. Podział liczy się w CZASIE biegu z pełnej
listy zebranych testów (`pytest --collect-only -q`, z `addopts` z
`pyproject.toml`, więc znaczniki `ksef_test`/`rclone_test`/`siec_test`
wypadają tak samo jak przy zwykłym biegu): nowy plik testów wpada do którejś
części sam, bez ręcznej listy plików.

Balans jest zachłanny (największe pliki najpierw, każdy do aktualnie najlżej
obciążonej części) po LICZBIE testów w pliku: wiarygodnych czasów pojedynczych
testów nie ma, a liczba testów jest miarą, która istnieje bez dodatkowego biegu.
Determinizm jest wymogiem twardym: ten sam zbiór plików musi dawać ten sam
podział na każdym runnerze, inaczej części nachodzą na siebie albo coś wypada.

Zupełność i rozłączność (suma testów ze wszystkich części = pełny zbiór
zebranych testów, żaden test w dwóch częściach) pilnuje job
`testy-podsumowanie` przez `--sprawdz`.

Użycie w `tests.yml` (z katalogu `src/`):

    # flagi --deselect dla plików POZA częścią 2 z 7 (pytest zbiera wtedy
    # pełny zestaw i dopiero po zebraniu odznacza resztę — kontekst
    # importów identyczny ze zwykłym biegiem; lista plików części w argv
    # psuje zbieranie, bo część modułów gubi wtedy widoczność fixtures
    # z conftest, np. `forma_prawna` z `tests/web/conftest.py`),
    # identyfikatory testów części do pliku (dowód zupełności):
    python scripts/podziel_testy.py --z 7 --czesc 2 --odrzuc --lista ../artefakty/czesc-2-testy.txt
    # pełna lista zebrana raz w osobnym jobie i podana częściom, bo zbieranie trwa kilka minut:
    python scripts/podziel_testy.py --zbierz ../zbior/zbior-testow.txt
    python scripts/podziel_testy.py --z 7 --czesc 2 --odrzuc --zebrane ../zbior/zbior-testow.txt --lista ../artefakty/czesc-2-testy.txt
    # kontrola po wszystkich częściach:
    python scripts/podziel_testy.py --sprawdz ../artefakty

Testy okna (job `okno`, 12 części) to ten sam podział z tym samym wyrażeniem `-m` w
`--marker`, z własnym katalogiem list (`artefakty-okno`):

    python scripts/podziel_testy.py --z 3 --czesc 2 --odrzuc --marker "gui and not ksef_test and not rclone_test and not siec_test" --lista ../artefakty-okno/czesc-2-testy.txt
    python scripts/podziel_testy.py --sprawdz ../artefakty-okno --marker "gui and not ksef_test and not rclone_test and not siec_test"
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

#: Rootdir pytest przy biegu z `src/` (`testpaths = ["tests"]` w
#: `pyproject.toml`), więc identyfikatory testów zaczynają się od `tests/`.
PREFIKS_TESTOW = "tests/"


def _identyfikatory_z_wyjscia(wyjscie: str) -> list[str]:
    """Identyfikatory testów z wyjścia `pytest --collect-only -q`.

    Identyfikator to wiersz zaczynający się od `tests/` i zawierający `::`.
    Wiersze ostrzeżeń bywają sformatowane jak identyfikator, ale wtedy dotyczą
    testu, który i tak jest na liście, więc zbiór je zlewa. Wiersz podsumowania
    (`4/6 tests collected …`) nie zaczyna się od `tests/`.
    """
    return sorted({
        wiersz.strip()
        for wiersz in wyjscie.splitlines()
        if wiersz.startswith(PREFIKS_TESTOW) and "::" in wiersz
    })


def _zbierz_testy(katalog_biezacy: Path, marker: str | None = None) -> list[str]:
    """Pełna lista zebranych testów bez podziału, z katalogu `src/`.

    Bez `marker` nie ma `-m`: jakiekolwiek `-m` nadpisuje `addopts` i włączyłoby
    testy `ksef_test`/`rclone_test`/`siec_test`, których zwykły bieg nie rusza.
    Z `marker` zbiór zawęża się do testów o tym wyrażeniu, tak jak polecenie
    pytest w jobie, które podaje je razem z tymi trzema wykluczeniami.
    """
    polecenie = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"]
    if marker is not None:
        polecenie += ["-m", marker]
    wynik = subprocess.run(
        polecenie,
        cwd=katalog_biezacy,
        capture_output=True,
        text=True,
        check=False,
    )
    if wynik.returncode != 0:
        # Wyjście podprocesu jest przechwycone, więc przy błędzie zbierania
        # (np. plik testów z błędem składni) pokaż je, zanim podzielanie stanie.
        sys.stderr.write(wynik.stdout[-4000:])
        sys.stderr.write(wynik.stderr[-2000:])
        raise SystemExit(f"podziel_testy: pytest --collect-only zwrócił kod {wynik.returncode}")
    identyfikatory = _identyfikatory_z_wyjscia(wynik.stdout)
    if not identyfikatory:
        raise SystemExit("podziel_testy: zbiór zebranych testów jest pusty")
    return identyfikatory


def _wczytaj_zebrane(plik: Path) -> list[str]:
    """Pełna lista testów zapisana wcześniej przez `--zbierz`. Pusta lista to odmowa: część bez testów byłaby zielona."""
    identyfikatory = _identyfikatory_z_wyjscia(plik.read_text(encoding="utf-8"))
    if not identyfikatory:
        raise SystemExit(f"podziel_testy: w {plik} nie ma żadnego testu")
    return identyfikatory


def _pliki_z_liczbami(identyfikatory: Sequence[str]) -> list[tuple[str, int]]:
    """(plik testów, liczba testów) posortowane po ścieżce, deterministycznie."""
    licznik: Counter[str] = Counter()
    for identyfikator in identyfikatory:
        plik = identyfikator.split("::", 1)[0]
        if " " in plik:
            # Podział trafia do powłoki jako lista słów; spacja w ścieżce
            # rozbiłaby polecenie pytest na dwa nieistniejące pliki.
            raise SystemExit(f"podziel_testy: ścieżka testów ze spacją: {plik}")
        if not plik.endswith(".py"):
            raise SystemExit(f"podziel_testy: identyfikator poza plikiem .py: {identyfikator}")
        licznik[plik] += 1
    return sorted(licznik.items())


def podziel(pliki: Sequence[tuple[str, int]], liczba_czesci: int) -> list[list[str]]:
    """Podział plików między części: każdy plik dokładnie raz.

    Zachłannie po liczbie testów („najdłuższy pierwszy”): pliki od największego,
    każdy trafia do części o najmniejszym dotychczasowym obciążeniu, przy remisie
    do części o najniższym numerze. Ten sam wykaz plików daje więc zawsze ten
    sam podział.
    """
    if liczba_czesci < 1:
        raise SystemExit(f"podziel_testy: liczba części {liczba_czesci} mniejsza niż 1")
    czesci: list[list[str]] = [[] for _ in range(liczba_czesci)]
    obciazenie = [0] * liczba_czesci
    for plik, liczba in sorted(pliki, key=lambda para: (-para[1], para[0])):
        cel = min(range(liczba_czesci), key=lambda i: (obciazenie[i], i))
        czesci[cel].append(plik)
        obciazenie[cel] += liczba
    return czesci


def _odrzuc_flagi(
    pliki: Sequence[tuple[str, int]],
    czesc_pliki: Sequence[str],
) -> list[str]:
    """Flagi `--deselect` dla plików POZA częścią: pytest zbiera wtedy pełny
    zestaw — z identycznym kontekstem importów co zwykły bieg — i dopiero po
    zebraniu odznacza testy pozostałych części. Limit plików części w argv
    zmieniałby kontekst zbierania, przez co część modułów traci widoczność
    fixtures z conftest i zbieranie pada na walidacji parametryzacji."""
    wybrane = set(czesc_pliki)
    return [f"--deselect {plik}" for plik, _ in pliki if plik not in wybrane]


def _czesc(
    identyfikatory: Sequence[str],
    liczba_czesci: int,
    numer: int,
    lista: Path | None,
    odrzuc: bool,
) -> None:
    """Zapisz testy części `numer` do `lista`; na stdout wypisz flagi
    `--deselect` reszty (z `--odrzuc`) albo pliki części."""
    if not 1 <= numer <= liczba_czesci:
        raise SystemExit(f"podziel_testy: część {numer} poza zakresem 1..{liczba_czesci}")
    czesci = podziel(_pliki_z_liczbami(identyfikatory), liczba_czesci)
    wybrane = czesci[numer - 1]
    if not wybrane:
        raise SystemExit(
            f"podziel_testy: część {numer} nie dostała żadnego pliku —"
            " liczba części większa niż liczba plików testów"
        )
    pliki_czesci = set(wybrane)
    moje = [i for i in identyfikatory if i.split("::", 1)[0] in pliki_czesci]
    if lista is not None:
        lista.parent.mkdir(parents=True, exist_ok=True)
        lista.write_text("\n".join(moje) + "\n", encoding="utf-8", newline="\n")
    if odrzuc:
        print(" ".join(_odrzuc_flagi(_pliki_z_liczbami(identyfikatory), wybrane)))
    else:
        print(" ".join(wybrane))
    sys.stderr.write(
        f"podziel_testy: część {numer}/{liczba_czesci}: {len(moje)} testów,"
        f" plików {len(wybrane)} (razem {len(identyfikatory)})\n"
    )


def _sprawdz(katalog_list: Path, katalog_biezacy: Path, marker: str | None) -> int:
    """Suma list części musi równać się pełnemu zbiorowi zebranych testów.

    To dowód zupełności i rozłączności podziału: brakujący plik testów w którejkolwiek
    części daje testy „poza częściami”, a nadmiarowy podział daje powtórki.
    """
    pelne = _zbierz_testy(katalog_biezacy, marker)
    listy = sorted(katalog_list.glob("czesc-*-testy.txt"))
    if not listy:
        raise SystemExit(f"podziel_testy: w {katalog_list} nie ma żadnej listy części")
    suma: list[str] = []
    for sciezka in listy:
        wiersze = [w.strip() for w in sciezka.read_text(encoding="utf-8").splitlines() if w.strip()]
        sys.stderr.write(f"podziel_testy: {sciezka.name}: {len(wiersze)} testów\n")
        suma.extend(wiersze)
    zliczone = Counter(suma)
    problemy: list[str] = []
    powtorki = sorted(identyfikator for identyfikator, n in zliczone.items() if n > 1)
    if powtorki:
        problemy.append(f"testy w więcej niż jednej części: {len(powtorki)}, pierwsze: {powtorki[:3]}")
    brakujace = sorted(set(pelne) - set(zliczone))
    if brakujace:
        problemy.append(f"testy poza wszystkimi częściami: {len(brakujace)}, pierwsze: {brakujace[:3]}")
    nadmiarowe = sorted(set(zliczone) - set(pelne))
    if nadmiarowe:
        problemy.append(f"testy w częściach, których nie ma w pełnym zbiorze: {len(nadmiarowe)}, pierwsze: {nadmiarowe[:3]}")
    if len(suma) != len(pelne):
        problemy.append(f"suma części {len(suma)} różni się od pełnego zbioru {len(pelne)}")
    if problemy:
        for problem in problemy:
            print(f"::error::podziel_testy: {problem}")
        return 1
    print(
        f"::notice::podziel_testy: suma {len(listy)} części = pełny zbiór:"
        f" {len(pelne)} testów, bez powtórek"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--z", type=int, metavar="N", help="liczba części (z trybem --czesc)")
    parser.add_argument(
        "--czesc",
        type=int,
        metavar="K",
        help="część K z N (1..N); na stdout jej pliki, a z --odrzuc flagi --deselect reszty",
    )
    parser.add_argument(
        "--odrzuc",
        action="store_true",
        help="zamiast plików części wypisz flagi --deselect dla plików poza częścią",
    )
    parser.add_argument(
        "--lista",
        type=Path,
        metavar="PLIK",
        help="zapisz identyfikatory testów części K do PLIKU (dowód dla --sprawdz)",
    )
    parser.add_argument(
        "--marker",
        metavar="WYRAZENIE",
        help="wyrażenie `-m` dla zbierania testów (np. gui), bez niego zbiór bez markera",
    )
    parser.add_argument(
        "--sprawdz",
        type=Path,
        metavar="KATALOG",
        help="porównaj sumę list czesc-*-testy.txt z KATALOGU z pełnym zbiorem zebranych testów",
    )
    parser.add_argument(
        "--zbierz",
        type=Path,
        metavar="PLIK",
        help="zbierz pełną listę testów raz i zapisz ją do PLIKU dla części",
    )
    parser.add_argument(
        "--zebrane",
        type=Path,
        metavar="PLIK",
        help="z --czesc: weź pełną listę z PLIKU (`--zbierz`) zamiast zbierać ją od nowa",
    )
    argumenty = parser.parse_args(argv)
    katalog = Path.cwd()
    if argumenty.zbierz is not None:
        zebrane = _zbierz_testy(katalog, argumenty.marker)
        argumenty.zbierz.parent.mkdir(parents=True, exist_ok=True)
        argumenty.zbierz.write_text("\n".join(zebrane) + "\n", encoding="utf-8", newline="\n")
        return 0
    if argumenty.sprawdz is not None:
        return _sprawdz(argumenty.sprawdz, katalog, argumenty.marker)
    if argumenty.czesc is None:
        parser.error("podaj --czesc K albo --sprawdz KATALOG")
    if argumenty.z is None:
        parser.error("z trybem --czesc podaj też --z N")
    _czesc(
        _zbierz_testy(katalog, argumenty.marker) if argumenty.zebrane is None else _wczytaj_zebrane(argumenty.zebrane),
        argumenty.z,
        argumenty.czesc,
        argumenty.lista,
        argumenty.odrzuc,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
