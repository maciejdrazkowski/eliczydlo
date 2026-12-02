"""Zapadka na HURTOWY przerzut końców linii.

## Awaria, przed którą to broni — zdarzyło się to już kilka razy

Skrypt, który miał podmienić JEDNĄ linię, przepisywał cały plik z CRLF na
LF. Przyczyna jest zawsze ta sama i nie widać jej w kodzie skryptu:

    s = open(p, encoding="utf-8").read          # tryb TEKSTOWY: CRLF -> \\n
    open(p, "w", encoding="utf-8", newline="").write(s.replace)

Czytanie w trybie tekstowym robi uniwersalną translację końców linii, a
`newline=""` przy zapisie wyłącza translację powrotną. Plik zostaje z inną
konwencją niż miał, mimo że zmieniono w nim jedno słowo.

Skutek nie jest kosmetyczny. `git diff` pokazuje wtedy **cały plik** jako
zmieniony (1144 linie zamiast 14), więc przegląd zmian nie ma czego przeczytać, a
prawdziwa zmiana ginie w szumie. Dwa razy z rzędu zdarzyło się to na
`okno_glowne.py`, raz na `.gitignore`.

## Czego ta zapadka NIE robi — i dlaczego to jest ważniejsze od tego, co robi

Repozytorium ma **oba style zastane w HEAD**: 401 plików `.py` czysto LF i
40 czysto CRLF, do tego `.gitattributes` z `* -text`, czyli git niczego nie
konwertuje. Ten stan jest FAKTEM, nie usterką do posprzątania — wszedł do
historii dawnymi przerzutami i hurtowa normalizacja teraz przepisałaby
setki plików, czyli zrobiłaby dokładnie tę szkodę, przed którą bronimy.

Dlatego zapadka:

- porównuje plik WYŁĄCZNIE z jego własną wersją z HEAD, nigdy z konwencją
  „obowiązującą w repo" — takiej konwencji tu nie ma;
- czerwienieje tylko na przerzucie CZYSTY→CZYSTY (LF→CRLF albo CRLF→LF),
  bo tylko on daje ten stukilkusetlinijkowy diff;
- milczy o plikach mieszanych w którąkolwiek stronę. Plik mieszany bywa
  mieszany celowo (dane testowe) i jego zmiana nie rozdyma diffu.
  UWAGA: przerzut pliku MIESZANEGO na czysty styl (incydent `.gitignore`,
  widmowy hunk 6 linii) NIE jest łapany; łapie go dopiero
  kontrola `git diff --stat` przed raportem;
- na czystym drzewie jest NO-OPEM: bez zmian nie ma czego porównywać.

Zapadka pilnuje więc STAŁOŚCI, a nie zgodności ze wzorcem.

## Zakres: wszystkie śledzone pliki tekstowe, nie tylko `.py`

Decyzja z pomiaru, nie z upodobania. Trzy przerzuty, które to wywołały,
dotknęły `okno_glowne.py`, ale w tej samej zmianie przez moje ręce przeszły
też `styl.qss` i `.gitignore` — gdyby zapadka patrzyła tylko na `.py`,
minęłaby dwa z trzech rodzajów plików, którymi realnie ryzykowano. Pliki
binarne (77 `.png` w drzewie) odsiewa bajt zerowy, nie lista rozszerzeń:
lista rozszerzeń wymaga pamiętania o dopisaniu do niej nowego formatu, a
bajt zerowy nie wymaga niczego.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

#: Korzeń repozytorium — `src/tests/` leży dwa piętra niżej.
KORZEN_REPO = Path(__file__).resolve().parents[2]


def _git_dostepny() -> bool:
    """Czy da się w ogóle o cokolwiek zapytać gita.

    Pakiet bywa rozpakowywany z sdist bez katalogu `.git` (i bez samego
    gita w PATH). Test, który w takim środowisku pada, nie mówi nic o
    kodzie — mówi o środowisku."""
    return (KORZEN_REPO / ".git").exists() and shutil.which("git") is not None


pytestmark = pytest.mark.skipif(
    not _git_dostepny(),
    reason="brak repozytorium git albo polecenia `git` — nie ma z czym porównywać",
)


def _zmienione_pliki() -> list[str]:
    """Ścieżki zmienione w drzewie roboczym wobec HEAD.

    `-z` (rozdzielacz: bajt zerowy) zamiast zwykłego podziału po liniach,
    bo ścieżki w tym repozytorium zawierają polskie znaki, a git domyślnie
    CYTUJE takie nazwy (`"src/\\305\\274...`), przez co zwykły odczyt
    dostaje ścieżkę, której nie da się otworzyć."""
    wynik = subprocess.run(
        ["git", "diff", "--name-only", "-z", "HEAD"],
        cwd=KORZEN_REPO,
        capture_output=True,
        check=True,
    )
    return [
        sciezka.decode("utf-8")
        for sciezka in wynik.stdout.split(b"\0")
        if sciezka.strip()
    ]


def _bajty_z_head(sciezka: str, katalog_tymczasowy: Path) -> bytes | None:
    """Zawartość pliku z HEAD, BAJT W BAJT. `None`, gdy pliku tam nie ma.

    Wyjście `git show` idzie PRZEKIEROWANIEM do pliku, nie potokiem —
    i nie jest to przesada. Potok w powłoce potrafi na Windows przepuścić
    dane przez tryb tekstowy i zgubić `\\r`, czyli dokładnie ten bajt,
    który ten test mierzy. Zapadka czytająca przez potok pokazywałaby
    każdy plik CRLF jako LF i „wykrywała" przerzuty, których nie ma.
    """
    cel = katalog_tymczasowy / "z_head.bin"
    with open(cel, "wb") as uchwyt:
        wynik = subprocess.run(
            ["git", "show", f"HEAD:{sciezka}"],
            cwd=KORZEN_REPO,
            stdout=uchwyt,
            stderr=subprocess.PIPE,
        )
    if wynik.returncode != 0:
        # Plik NOWY (nie ma go w HEAD) — nie ma z czym porównywać.
        return None
    return cel.read_bytes()


def _rezim(bajty: bytes) -> str:
    """Konwencja końca linii: `CRLF`, `LF`, `MIESZANY` albo `BRAK`."""
    crlf = bajty.count(b"\r\n")
    lf = bajty.count(b"\n") - crlf
    if crlf and lf:
        return "MIESZANY"
    if crlf:
        return "CRLF"
    if lf:
        return "LF"
    return "BRAK"


def _binarny(bajty: bytes) -> bool:
    """Bajt zerowy znaczy plik binarny.

    Sprawdzenie po ZAWARTOŚCI, nie po rozszerzeniu: lista rozszerzeń
    musiałaby być pamiętana i uzupełniana przy każdym nowym formacie w
    repozytorium, a bajt zerowy działa też dla formatu, o którym nikt tu
    jeszcze nie pomyślał."""
    return b"\0" in bajty


def test_zadna_zmiana_nie_przerzuca_hurtowo_koncow_linii():
    """Plik zmieniony w drzewie ma trzymać konwencję końca linii z HEAD.

    MUTACJA: przepisz dowolny śledzony plik na przeciwną konwencję
    (`bajty.replace(b"\\n", b"\\r\\n")`, zapis BINARNY) — test spada i
    nazywa ten plik. Przywrócenie oryginału gasi go z powrotem.
    """
    przerzucone: list[str] = []
    pominiete_binarne = 0
    pominiete_nowe = 0
    pominiete_mieszane = 0

    with tempfile.TemporaryDirectory(prefix="konce-linii-") as nazwa_katalogu:
        katalog = Path(nazwa_katalogu)
        for sciezka in _zmienione_pliki():
            plik = KORZEN_REPO / sciezka
            if not plik.is_file():
                # Skasowany w drzewie — nie ma czego mierzyć.
                continue
            teraz = plik.read_bytes()
            if _binarny(teraz):
                pominiete_binarne += 1
                continue
            w_head = _bajty_z_head(sciezka, katalog)
            if w_head is None:
                pominiete_nowe += 1
                continue
            if _binarny(w_head):
                pominiete_binarne += 1
                continue

            rezim_head = _rezim(w_head)
            rezim_teraz = _rezim(teraz)
            if "MIESZANY" in (rezim_head, rezim_teraz):
                pominiete_mieszane += 1
                continue
            if rezim_head in ("BRAK", "") or rezim_teraz in ("BRAK", ""):
                continue
            if rezim_head != rezim_teraz:
                przerzucone.append(
                    f"{sciezka}: HEAD={rezim_head} "
                    f"({w_head.count(b'\r\n')} CRLF / "
                    f"{w_head.count(b'\n') - w_head.count(b'\r\n')} LF) "
                    f"-> DRZEWO={rezim_teraz} "
                    f"({teraz.count(b'\r\n')} CRLF / "
                    f"{teraz.count(b'\n') - teraz.count(b'\r\n')} LF)"
                )

    assert not przerzucone, (
        "HURTOWY przerzut końców linii — diff obejmie cały plik zamiast "
        "realnej zmiany, a przegląd zmian nie będzie miała czego przeczytać:\n  "
        + "\n  ".join(przerzucone)
        + "\n\nNaprawa: przywróć konwencję z HEAD, zachowując treść zmiany. "
        "Przyczyną jest zwykle skrypt czytający plik w trybie TEKSTOWYM i "
        "zapisujący z `newline=\"\"` — czytaj i zapisuj BINARNIE ('rb'/'wb'). "
        f"(pominięto: {pominiete_binarne} binarnych, {pominiete_nowe} nowych, "
        f"{pominiete_mieszane} mieszanych)"
    )
