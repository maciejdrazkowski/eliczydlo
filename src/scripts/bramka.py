"""Bramka statyczna — jedno polecenie, które przepuszcza albo blokuje zmianę.

    cd src && ./.venv/Scripts/python.exe scripts/bramka.py

Uruchamia po kolei:

1. `pytest` — z domyślnym `addopts` z `pyproject.toml`, czyli BEZ testów
   uderzających w prawdziwe usługi (markery `ksef_test`, `rclone_test`,
   `siec_test`). Co jest przez to pomijane i kiedy trzeba to uruchomić
   ręcznie, opisuje `src/tests/POMINIETE.md`. Bieg kończy się listą
   najwolniejszych testów (`--durations`); dlaczego jednowątkowy, mimo
   że trwa ~28 minut — patrz komentarz przy `NAJWOLNIEJSZE`.
2. `mypy` — konfiguracja w `pyproject.toml` sekcja `[tool.mypy]`. W venv
   bez PySide6 (extras `gui` niezainstalowane: WSL, serwer) mypy pomija
   `eliczydlo/gui/` i `scripts/zrzuty_gui*`, a bramka wypisuje wprost
   „tryb bez GUI”. `pytest` w tym trybie biegnie bez zmian (pliki GUI
   pomija `importorskip`); `-m` nie jest podawane, bo nadpisałoby
   `addopts` i włączyło testy sieciowe.

Kod wyjścia: `0` tylko wtedy, gdy oba kroki przeszły. Inaczej `1`.

## Jak czytany jest wynik mypy

`core.*` i `uslugi.*` — czyli warstwa, którą refaktor przepisuje — chodzą
w trybie `strict` i mają dziś **zero** błędów. Każdy błąd w tych modułach
blokuje bramkę bezwarunkowo.

Reszta pakietu (GUI, `__main__`, parsery) ma dług typowania sprzed tej
bramki. Świadomie NIE jest wyciszona `ignore_errors` — pełna lista leci na
ekran w każdym biegu. Blokuje jednak dopiero **wzrost** liczby błędów
ponad `DLUG_BAZOWY` niżej.

Powód tej asymetrii: bramka, która jest czerwona od pierwszego dnia i
niczyja zmiana jej nie zazieleni, przestaje być bramką po tygodniu — ludzie
zaczynają ją omijać i wtedy nie łapie już nic, także prawdziwych regresji.
Zapadka (nie wolno dołożyć długu, wolno go tylko spłacić) daje sygnał,
który realnie coś znaczy, i jednocześnie trzyma dług na widoku.

Gdy chcesz zobaczyć bramkę bez taryfy ulgowej — każdy błąd mypy blokuje:

    ./.venv/Scripts/python.exe scripts/bramka.py --rygor

## Spłacanie długu

Gdy liczba błędów spadnie, bramka to zauważy i powie, na ile obniżyć
`DLUG_BAZOWY`. Ta stała może iść wyłącznie w dół. Podniesienie jej to
zapisanie w repo zgody na regresję — jeżeli kiedyś naprawdę trzeba, niech
to będzie osobny, opisany commit, a nie poprawka przy okazji.

## Dlaczego osobny skrypt, a nie wpis w pyproject.toml

`pyproject.toml` nie ma miejsca na „uruchom dwa narzędzia i zinterpretuj
wynik" — `[project.scripts]` definiuje wyłącznie punkty wejścia
instalowanego pakietu, a bramka nie jest funkcją programu księgowego,
tylko narzędziem deweloperskim. Alternatywą byłby `tox`/`nox`/`make`:
każde to nowa zależność i nowy plik konfiguracyjny, żeby wywołać dwa
polecenia. Ten skrypt używa wyłącznie biblioteki standardowej, działa tym
samym `python.exe`, którym został uruchomiony (więc na Windows nie ma
sprawy z aktywacją venv) i leży obok pozostałych narzędzi deweloperskich
repo (`zrzuty_gui.py`, `ksef_testdata.py`).
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

#: Katalog `src/` — stamtąd czytane są `pyproject.toml` (`[tool.pytest
#: .ini_options]` i `[tool.mypy]`) i tam leży pakiet oraz testy. Skrypt
#: wymusza ten katalog roboczy, żeby wynik nie zależał od tego, skąd go
#: wywołano.
KATALOG_SRC = Path(__file__).resolve().parent.parent

#: Warstwa, w której każdy błąd mypy blokuje bezwarunkowo: `core` i
#: `uslugi` (objęte `strict` w `pyproject.toml`) oraz pakiety klientów
# bez Qt — `klienci` (adaptery i sesja bazy),
#: `web`, `worker`, `konta` — i proxy wyjścia workera  (`proxy`).
LANE_STRICT = (
    "eliczydlo/core/",
    "eliczydlo/uslugi/",
    "eliczydlo/klienci/",
    "eliczydlo/web/",
    "eliczydlo/worker/",
    "eliczydlo/konta/",
    "eliczydlo/proxy/",
)

#: Ścieżki, których mypy nie sprawdza w venv bez PySide6 (extras `gui`
#: niezainstalowane: WSL, serwer). Bez tego każdy import Qt byłby błędem
#: `import-not-found`, a bramka czerwona na samym braku okna.
BEZ_GUI_WYKLUCZENIA = ("^eliczydlo/gui/", "^scripts/zrzuty_gui")


def _jest_pyside6() -> bool:
    return importlib.util.find_spec("PySide6") is not None

#: Liczba błędów mypy POZA `LANE_STRICT`. Obecnie
#: 0 (`mypy` na całym pakiecie: `Success: no issues found in 158 source
#: files`). Wolno ją wyłącznie obniżać — patrz docstring modułu.
#:
#: **Przy 0 ta stała działa jak bezwarunkowe „zero błędów", nie jak
#: taryfa ulgowa**: od teraz KAŻDY nowy błąd mypy poza pasem strict
#: wywala bramkę, tak samo jak błąd W pasie strict. To jest zamierzone,
#: nie przeoczenie — jeżeli widzisz czerwoną bramkę na jednym błędzie
#: poza `core`/`uslugi`, program nie ma już długu do rozliczenia z
#: przeszłością; ten błąd jest nowy i blokuje, bo ma blokować.
DLUG_BAZOWY = 0


#: Ile najwolniejszych testów wypisać po biegu. Bez tej listy skracanie
#: bramki jest zgadywanką: nie wiadomo, czy czas zjada tysiąc szybkich
#: testów, czy dziesięć wolnych. Pomiar wskazał `setup`,
#: nie `call` — czas idzie na budowę bazy i 38 migracji powtarzane dla
#: każdego testu z osobna (do 20 s na test).
NAJWOLNIEJSZE = 25

#: Bieg jest JEDNOWĄTKOWY i ma taki zostać do czasu rozwiązania sprawy
#: opisanej niżej. `pytest-xdist -n auto --dist loadfile` skrócił bramkę
#: z 27:41 do 16:37, ale wywalił 12 testów GUI na
#: `TimeoutError: Signal not emitted after 5000 ms`. Te same pliki
#: jednowątkowo: 31 passed in 19.04s. Przyczyną nie jest kolizja o plik,
#: tylko zagłodzenie procesora — testy Qt czekają na sygnał wątku bazy,
#: a przy ośmiu procesach naraz sygnał nie mieści się w 5 sekundach.
#: Bramka, która czerwieni się losowo, jest gorsza niż bramka wolna:
#: uczy omijania siebie.


def _uruchom_pytest() -> int:
    """Odpala pytest z wyjściem prosto na terminal. Zwraca kod wyjścia."""
    print("\n=== bramka: pytest ===", flush=True)
    polecenie = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        f"--durations={NAJWOLNIEJSZE}",
    ]
    return subprocess.run(polecenie, cwd=KATALOG_SRC).returncode


def _uruchom_mypy(rygor: bool) -> tuple[int, str]:
    """Odpala mypy, przepisuje jego wyjście na terminal i ocenia wynik.

    Zwraca `(kod_wyjscia, komunikat_do_podsumowania)`. Wyjście mypy jest
    przechwytywane (a nie puszczane wprost), bo trzeba je policzyć — ale
    drukowane w całości, żeby dług był widoczny tak samo jak przedtem.
    """
    print("\n=== bramka: mypy ===", flush=True)
    polecenie = [sys.executable, "-m", "mypy"]
    if not _jest_pyside6():
        print("tryb bez GUI: pominięto gui/ (PySide6 niezainstalowane)", flush=True)
        for wzorzec in BEZ_GUI_WYKLUCZENIA:
            polecenie += ["--exclude", wzorzec]
    proces = subprocess.run(
        polecenie,
        cwd=KATALOG_SRC,
        capture_output=True,
        text=True,
    )
    wyjscie = proces.stdout + proces.stderr
    print(wyjscie, end="", flush=True)

    linie_bledow = [w for w in wyjscie.splitlines() if ": error:" in w]
    # mypy kończy się kodem 0 (czysto) albo 1 (znalazł błędy). Każdy inny kod, także kod 1 bez
    # żadnej linii błędu (brak modułu mypy, traceback), oznacza, że typów nie sprawdzono.
    if proces.returncode not in (0, 1) or (proces.returncode == 1 and not linie_bledow):
        return 1, (
            f"BŁĄD — mypy nie wykonał sprawdzenia (kod {proces.returncode}), "
            "typów nie da się ocenić"
        )
    # mypy na Windows drukuje ścieżki z `\` — normalizacja, żeby
    # dopasowanie do `LANE_STRICT` nie zależało od systemu.
    w_strict = [w for w in linie_bledow if w.replace("\\", "/").startswith(LANE_STRICT)]
    dlug = len(linie_bledow) - len(w_strict)

    if w_strict:
        return 1, (
            f"BŁĄD — {len(w_strict)} błąd(ów) w warstwie strict ({', '.join(LANE_STRICT)}), "
            "dopuszczalne zero"
        )

    if rygor:
        if dlug:
            return 1, f"BŁĄD — --rygor: {dlug} błąd(ów) w reszcie pakietu"
        return 0, "OK — zero błędów w całym pakiecie"

    if dlug > DLUG_BAZOWY:
        return 1, (
            f"BŁĄD — dług urósł: {dlug} błędów poza warstwą strict, "
            f"bazowo {DLUG_BAZOWY}. Nowych błędów nie dokładamy"
        )

    #: przy `DLUG_BAZOWY = 0` ta gałąź jest MARTWA, nie tylko dziś
    # nieużywana — `dlug` to `len(linie_bledow) - len(w_strict)`, więc
    # nigdy nie schodzi poniżej zera, a `dlug < 0` nie zajdzie nigdy.
    # Świadomie NIE usunięta: przy każdym `DLUG_BAZOWY > 0` (dług
    # ponownie odziedziczony po regresji zaakceptowanej osobnym
    # commitem, patrz „Spłacanie długu" w docstringu modułu) ożywa i
    # znowu ma sens. Przy zerze ratchet (`dlug > BAZOWY` / `dlug <
    # BAZOWY` / równe) i bezwarunkowe „zero błędów" (gałąź `--rygor`
    # cztery linie wyżej) liczą DOKŁADNIE to samo — dwie ścieżki się
    # zlewają. Uproszczenie do jednej odłożone świadomie: bramka mierzy
    # dziś całą zmianę, nie moment na przebudowę jej samej.
    if dlug < DLUG_BAZOWY:
        return 0, (
            f"OK — dług spadł do {dlug} (bazowo {DLUG_BAZOWY}). "
            f"Obniż DLUG_BAZOWY w tym skrypcie do {dlug}"
        )

    return 0, f"OK — strict czysty, dług bez zmian ({dlug})"


def uruchom(rygor: bool = False) -> int:
    """Odpala oba kroki bramki i zwraca kod wyjścia procesu.

    Oba kroki lecą do końca nawet po porażce pierwszego: przerwanie na
    pierwszym błędzie oznaczałoby, że po naprawieniu testów dopiero w
    kolejnym biegu zobaczysz zastrzeżenia mypy. Jeden bieg ma dać pełną
    listę tego, co blokuje zmianę.
    """
    kod_pytest = _uruchom_pytest()
    kod_mypy, opis_mypy = _uruchom_mypy(rygor)

    print("\n=== bramka: podsumowanie ===")
    print(f"  pytest   {'OK' if kod_pytest == 0 else f'BŁĄD (kod {kod_pytest})'}")
    print(f"  mypy     {opis_mypy}")

    if kod_pytest == 0 and kod_mypy == 0:
        print("\nBramka przepuszcza zmianę.")
        return 0

    niezaliczone = []
    if kod_pytest != 0:
        niezaliczone.append("pytest")
    if kod_mypy != 0:
        niezaliczone.append("mypy")
    print(f"\nBramka BLOKUJE zmianę — nie przeszło: {', '.join(niezaliczone)}.")
    return 1


if __name__ == "__main__":
    raise SystemExit(uruchom(rygor="--rygor" in sys.argv[1:]))
