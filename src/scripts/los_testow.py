#!/usr/bin/env python3
"""Los starych testów: spis początkowy i kontrola wierszy `LOS.tsv`.

Każdy plik w `src/tests` ma wiersze w `LOS.tsv`. Wiersz zostaje także po usunięciu
pliku, bo na nim opiera się rozliczenie losu. Spis początkowy (`LOS-POCZATEK.tsv`)
się nie zmienia: jego SHA-256 stoi w tym skrypcie, więc zmiana spisu wymaga
zmiany skryptu.

Użycie (z katalogu `src/`):

    python scripts/los_testow.py spis --rewizja 9adab2a54
    python scripts/los_testow.py sprawdz [--wobec main]
    python scripts/los_testow.py modul NAZWA
    python scripts/los_testow.py usun --modul NAZWA
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

KORZEN = Path(__file__).resolve().parents[2]
SRC = KORZEN / "src"
KATALOG_TESTOW = "src/tests"
SPIS_POCZATKOWY = f"{KATALOG_TESTOW}/LOS-POCZATEK.tsv"
LOS = f"{KATALOG_TESTOW}/LOS.tsv"
#: Następca operacji wskazuje klucz z rejestru programu. Ścieżka ma postać jak w `plik`.
PREFIKS_WEJSCIA = f"{KATALOG_TESTOW}/operacje/test_wejscia.py::"
#: Skrót pliku `LOS-POCZATEK.tsv` z commita 9adab2a54. Bez niego spis dałoby się
#: po cichu przepisać i liczby 1029 i 18 059 przestałyby cokolwiek dowodzić.
SHA256_SPISU = "93c93bab8769f5ab675533885c1cd186970850abb79c7defa10bb0acb3d31497"
LOSY = ("ZOSTAJE", "PRZYKLAD", "MODUL", "OPERACJA", "ZNIKA", "DO_DECYZJI")
STANY = ("CZEKA", "ZASTAPIONY", "USUNIETY")
#: Te losy potwierdza druga sesja. Bez niej błędny odczyt przepisu przechodzi do
#: kodu bez śladu, więc potwierdzenie musi być od innej sesji niż odczyt.
LOSY_Z_DRUGA_SESJA = ("ZNIKA", "OPERACJA")
NAGLOWEK_SPISU = ("plik", "testow")
NAGLOWEK_LOSU = (
    "plik",
    "testy",
    "testow",
    "los",
    "modul",
    "nastepca",
    "powod",
    "czytal",
    "potwierdzil",
    "stan",
    "commit",
)


@dataclass(frozen=True, slots=True)
class PlikTestow:
    """Wiersz spisu początkowego: plik i liczba funkcji `test_` w nim."""

    plik: str
    testow: int


@dataclass(frozen=True, slots=True)
class Wiersz:
    """Wiersz `LOS.tsv`. Pola puste, dopóki nie zostaną ustalone."""

    plik: str
    testy: str
    testow: int
    los: str
    modul: str
    nastepca: str
    powod: str
    czytal: str
    potwierdzil: str
    stan: str
    commit: str


def _git(korzen: Path, *argumenty: str) -> bytes:
    """Wynik polecenia git w katalogu repozytorium. Błąd git zgłasza wyjątkiem."""
    wynik = subprocess.run(["git", "-C", str(korzen), *argumenty], capture_output=True, check=True)
    return wynik.stdout


def _zrodla_testow(korzen: Path, rewizja: str | None) -> dict[str, bytes]:
    """Pliki `.py` z `src/tests`: z katalogu roboczego albo z rewizji git.

    Spis z rewizji czyta się z gita, bo drzewo robocze zmienia się w trakcie porcji
    i może już mieć cudze poprawki importów.
    """
    if rewizja is None:
        pliki = sorted((korzen / KATALOG_TESTOW).rglob("*.py"))
        return {plik.relative_to(korzen).as_posix(): plik.read_bytes() for plik in pliki}
    lista = _git(korzen, "ls-tree", "-r", "-z", "--name-only", rewizja, "--", KATALOG_TESTOW)
    return {
        sciezka: _git(korzen, "show", f"{rewizja}:{sciezka}")
        for sciezka in lista.decode("utf-8").split("\0")
        if sciezka.endswith(".py")
    }


def _zaladuj_czy_nowy() -> Callable[[Path], bool]:
    """Funkcja `czy_nowy` z `src/tests/uklad.py`. Podział jest jeden, więc skrypt go nie kopiuje.

    Plik ładuje się po ścieżce, bo `tests/` nie jest pakietem.
    """
    specyfikacja = importlib.util.spec_from_file_location("uklad_testow", KORZEN / KATALOG_TESTOW / "uklad.py")
    if specyfikacja is None or specyfikacja.loader is None:
        raise ImportError(f"{KATALOG_TESTOW}/uklad.py: nie da się załadować")
    modul = importlib.util.module_from_spec(specyfikacja)
    specyfikacja.loader.exec_module(modul)
    czy_nowy: Callable[[Path], bool] = modul.czy_nowy
    return czy_nowy


_CZY_NOWY = _zaladuj_czy_nowy()


def czy_nowy_zakres(plik: str) -> bool:
    """Plik nowego zakresu nie potrzebuje wiersza w LOS.tsv, stary zakres go potrzebuje."""
    return _CZY_NOWY(KORZEN / plik)


def nazwy_testow(zrodlo: bytes) -> tuple[str, ...]:
    """Nazwy funkcji zaczynających się od `test_`, także w klasach.

    Parametryzacja nie mnoży: liczy się funkcja, bo tak liczy się plik w spisie.
    """
    return tuple(
        wezel.name
        for wezel in ast.walk(ast.parse(zrodlo))
        if isinstance(wezel, (ast.FunctionDef, ast.AsyncFunctionDef)) and wezel.name.startswith("test_")
    )


def spis_testow(korzen: Path, rewizja: str | None) -> tuple[PlikTestow, ...]:
    """Każdy plik `.py` w `src/tests` z liczbą jego testów, posortowany po ścieżce."""
    zrodla = _zrodla_testow(korzen, rewizja)
    return tuple(PlikTestow(plik, len(nazwy_testow(zrodla[plik]))) for plik in sorted(zrodla))


def los_poczatkowy(spis: tuple[PlikTestow, ...]) -> tuple[Wiersz, ...]:
    """Jeden wiersz na plik: `*`, los nierozstrzygnięty, stan `CZEKA`."""
    return tuple(Wiersz(p.plik, "*", p.testow, "DO_DECYZJI", "", "", "", "", "", "CZEKA", "") for p in spis)


def _tekst(naglowek: tuple[str, ...], wiersze: Iterable[tuple[str, ...]]) -> str:
    return "".join("\t".join(pola) + "\n" for pola in (naglowek, *wiersze))


def _pola_losu(w: Wiersz) -> tuple[str, ...]:
    return (
        w.plik,
        w.testy,
        str(w.testow),
        w.los,
        w.modul,
        w.nastepca,
        w.powod,
        w.czytal,
        w.potwierdzil,
        w.stan,
        w.commit,
    )


def tekst_losu(wiersze: Iterable[Wiersz]) -> str:
    return _tekst(NAGLOWEK_LOSU, (_pola_losu(w) for w in wiersze))


def wczytaj_spis(tekst: str) -> tuple[PlikTestow, ...]:
    """Czyta `LOS-POCZATEK.tsv`. Zły nagłówek albo wiersz to błąd wejścia, nie wynik kontroli."""
    linie = tekst.splitlines()
    if not linie or tuple(linie[0].split("\t")) != NAGLOWEK_SPISU:
        raise ValueError("LOS-POCZATEK.tsv: nagłówek nie zgadza się z kontraktem")
    spis: list[PlikTestow] = []
    for nr, linia in enumerate(linie[1:], start=2):
        pola = linia.split("\t")
        if len(pola) != len(NAGLOWEK_SPISU):
            raise ValueError(f"LOS-POCZATEK.tsv, wiersz {nr}: {len(pola)} pól zamiast {len(NAGLOWEK_SPISU)}")
        spis.append(PlikTestow(pola[0], int(pola[1])))
    return tuple(spis)


def wczytaj_los(tekst: str) -> tuple[Wiersz, ...]:
    """Czyta `LOS.tsv`. Zły nagłówek, liczba pól albo nieznany los lub stan to błąd wejścia."""
    linie = tekst.splitlines()
    if not linie or tuple(linie[0].split("\t")) != NAGLOWEK_LOSU:
        raise ValueError("LOS.tsv: nagłówek nie zgadza się z kontraktem")
    wiersze: list[Wiersz] = []
    for nr, linia in enumerate(linie[1:], start=2):
        pola = linia.split("\t")
        if len(pola) != len(NAGLOWEK_LOSU):
            raise ValueError(f"LOS.tsv, wiersz {nr}: {len(pola)} pól zamiast {len(NAGLOWEK_LOSU)}")
        w = Wiersz(
            pola[0],
            pola[1],
            int(pola[2]),
            pola[3],
            pola[4],
            pola[5],
            pola[6],
            pola[7],
            pola[8],
            pola[9],
            pola[10],
        )
        if w.los not in LOSY or w.stan not in STANY or w.testow < 0:
            raise ValueError(f"LOS.tsv, wiersz {nr}: nieznany los, stan albo ujemna liczba testów")
        wiersze.append(w)
    return tuple(wiersze)


def zapisz_poczatkowy(korzen: Path, rewizja: str) -> None:
    """Zapisuje spis z rewizji. Istniejących plików nie nadpisuje: zmiana spisu łamie SHA-256."""
    for sciezka in (SPIS_POCZATKOWY, LOS):
        if (korzen / sciezka).exists():
            raise FileExistsError(f"{sciezka} już istnieje, spis nie nadpisuje pliku")
    spis = spis_testow(korzen, rewizja)
    (korzen / SPIS_POCZATKOWY).write_bytes(_tekst(NAGLOWEK_SPISU, ((p.plik, str(p.testow)) for p in spis)).encode("utf-8"))
    (korzen / LOS).write_bytes(tekst_losu(los_poczatkowy(spis)).encode("utf-8"))


def _usuniete_testy(w: Wiersz, obecne: tuple[str, ...]) -> list[str]:
    """Test z losem `DO_DECYZJI` nie może zniknąć: bez przeczytania nie wiadomo, czy jest zbędny."""
    if w.testy == "*":
        if len(obecne) < w.testow:
            return [f"{w.plik}: usunięto testy z losem DO_DECYZJI ({w.testow} w wierszu, {len(obecne)} w pliku)"]
        return []
    nazwy = [n.strip() for n in w.testy.split(",")]
    return [f"{w.plik}: usunięto test {n} z losem DO_DECYZJI" for n in nazwy if n not in obecne]


def bledy_operacji(wiersze: Iterable[Wiersz], klucze: frozenset[str]) -> tuple[str, ...]:
    """Pusty rejestr i następca z kluczem spoza rejestru są błędem.

    Pusty rejestr to błąd, a nie pusta kontrola: inaczej każdy klucz przechodziłby bez sprawdzenia.
    """
    bledy: list[str] = []
    if not klucze:
        bledy.append("rejestr operacji jest pusty")
    for w in wiersze:
        if w.nastepca.startswith(PREFIKS_WEJSCIA) and w.nastepca.removeprefix(PREFIKS_WEJSCIA) not in klucze:
            bledy.append(f"{w.plik}: następca {w.nastepca} ma klucz spoza rejestru operacji")
    return tuple(bledy)


def klucze_rejestru() -> frozenset[str]:
    """Klucze operacji z rejestru programu. Import dopiero tutaj, bo reszta skryptu działa bez pakietu."""
    sys.path.insert(0, str(SRC))
    from eliczydlo.operacje.rejestr import REJESTR

    return frozenset(op.klucz for op in REJESTR.wszystkie())


def _nazwy_wiersza(w: Wiersz) -> tuple[str, ...]:
    """Nazwy testów wiersza. Wiersz `*` nie nazywa testów, więc nie ma nazw."""
    return () if w.testy == "*" else tuple(n.strip() for n in w.testy.split(","))


def _nazwy_w_drzewie(korzen: Path, plik: str) -> tuple[str, ...]:
    """Nazwy testów pliku w drzewie roboczym. Brak pliku to brak testów, nie błąd."""
    sciezka = korzen / plik
    return nazwy_testow(sciezka.read_bytes()) if sciezka.is_file() else ()


def sprawdz(korzen: Path, wobec: str | None = None, klucze_operacji: frozenset[str] | None = None) -> tuple[str, ...]:
    """Kontroluje `LOS.tsv` wobec drzewa testów: roboczego albo rewizji `wobec`.

    Zwraca opisy błędów. Pusta krotka znaczy, że wiersze zgadzają się z drzewem.
    `klucze_operacji` to klucze rejestru; `None` pomija kontrolę następców operacji.
    """
    bledy: list[str] = []
    spis_bajty = (korzen / SPIS_POCZATKOWY).read_bytes()
    if hashlib.sha256(spis_bajty).hexdigest() != SHA256_SPISU:
        bledy.append(f"{SPIS_POCZATKOWY}: SHA-256 nie zgadza się z zapisanym w skrypcie")
    spis = wczytaj_spis(spis_bajty.decode("utf-8"))
    wiersze = wczytaj_los((korzen / LOS).read_bytes().decode("utf-8"))
    zrodla = _zrodla_testow(korzen, wobec)
    nazwy = {plik: nazwy_testow(zrodlo) for plik, zrodlo in zrodla.items()}
    # Stan wiersza mówi o drzewie roboczym także przy `wobec`: plik dodany po rewizji istnieje, a usunięty musi mieć USUNIETY.
    istniejace = zrodla.keys() if wobec is None else _zrodla_testow(korzen, None).keys()
    po_pliku: dict[str, list[Wiersz]] = {}
    for w in wiersze:
        po_pliku.setdefault(w.plik, []).append(w)

    for p in spis:
        if p.plik not in po_pliku:
            bledy.append(f"{p.plik}: brak wiersza w LOS.tsv")
    spisowe = {p.plik for p in spis}
    for plik in sorted(zrodla):
        if plik not in spisowe and plik not in po_pliku and not czy_nowy_zakres(plik):
            bledy.append(f"{plik}: dodany do starego zakresu bez wiersza w LOS.tsv")
    for w in wiersze:
        if w.plik not in istniejace and w.stan != "USUNIETY":
            bledy.append(f"{w.plik}: plik nieobecny w drzewie bez stanu USUNIETY")
        if w.los == "DO_DECYZJI":
            bledy.extend(_usuniete_testy(w, _nazwy_w_drzewie(korzen, w.plik)))
        if w.stan == "USUNIETY":
            # Test, który wciąż stoi w drzewie, nie zniknął, więc jego wiersz nie może mówić o usunięciu.
            obecne = _nazwy_w_drzewie(korzen, w.plik)
            bledy.extend(f"{w.plik}: test {n} ma stan USUNIETY, a jest w drzewie" for n in _nazwy_wiersza(w) if n in obecne)
        if w.los in LOSY_Z_DRUGA_SESJA and (not w.czytal or not w.potwierdzil or w.potwierdzil == w.czytal):
            bledy.append(f"{w.plik}: los {w.los} bez drugiej sesji")
        if w.nastepca and w.nastepca.split("::")[0] not in istniejace:
            bledy.append(f"{w.plik}: następca {w.nastepca} nie istnieje w drzewie")

    # Plik bez wiersza i spisu to nowy test, nie stary program, więc sumy nie sprawdza.
    for plik in sorted({p.plik for p in spis} | po_pliku.keys()):
        if plik not in nazwy:
            continue
        liczone: list[Wiersz] = []
        for w in po_pliku.get(plik, []):
            if wobec is None:
                # Wiersz USUNIETY opisuje test, którego już nie ma w drzewie, więc do sumy się nie liczy.
                if w.stan != "USUNIETY":
                    liczone.append(w)
                continue
            # Przy `--wobec` liczy się każdy test rewizji, także USUNIETY. Test dodany po rewizji nie wchodzi do sumy,
            # a wiersz mieszający oba rodzaje ukryłby test rewizji, więc taki wiersz jest błędem.
            z_rewizji = [n in nazwy[plik] for n in _nazwy_wiersza(w)]
            if w.testy == "*" or all(z_rewizji):
                liczone.append(w)
            elif any(z_rewizji):
                bledy.append(f"{plik}: wiersz miesza testy z {wobec} i testy dodane później")
        suma = sum(w.testow for w in liczone)
        if suma != len(nazwy[plik]):
            bledy.append(f"{plik}: suma testow w wierszach ({suma}) nie równa się liczbie testów w pliku ({len(nazwy[plik])})")
        nazwane = [n for w in liczone for n in _nazwy_wiersza(w)]
        for n in sorted({n for n in nazwane if nazwane.count(n) > 1}):
            bledy.append(f"{plik}: funkcja {n} w dwóch wierszach")
        # Wiersz `*` obejmuje cały plik bez nazw, więc brakującej funkcji nie da się wskazać.
        if not any(w.testy == "*" for w in liczone):
            bledy.extend(f"{plik}: funkcja {n} bez wiersza w LOS.tsv" for n in nazwy[plik] if n not in nazwane)
    if klucze_operacji is not None:
        bledy.extend(bledy_operacji(wiersze, klucze_operacji))
    return tuple(bledy)


def wiersze_modulu(wiersze: Iterable[Wiersz], nazwa: str) -> tuple[Wiersz, ...]:
    return tuple(w for w in wiersze if w.modul == nazwa)


def powody_odmowy_usuniecia(wiersze: Iterable[Wiersz], modul: str) -> tuple[str, ...]:
    """Powody, dla których modułu nie wolno usunąć. Pusta krotka znaczy, że wolno.

    Wiersz `DO_DECYZJI` albo `CZEKA` oznacza test, którego nikt nie przeczytał albo nie dokończył.
    Następca bez stanu `ZASTAPIONY` nie przejął jeszcze losu testu. Plik z wierszami innego modułu
    albo losu `ZOSTAJE` nie da się usunąć w całości, więc odmowa obejmuje też jego.
    """
    wszystkie = tuple(wiersze)
    if not any(w.modul == modul for w in wszystkie):
        return (f"moduł {modul} nie ma wierszy w LOS.tsv",)
    zywe = [w for w in wszystkie if w.stan != "USUNIETY"]
    powody: list[str] = []
    for w in zywe:
        if w.modul != modul:
            continue
        if w.los == "DO_DECYZJI":
            powody.append(f"{w.plik}: los DO_DECYZJI")
        if w.stan == "CZEKA":
            powody.append(f"{w.plik}: stan CZEKA")
        if w.nastepca and w.stan != "ZASTAPIONY":
            powody.append(f"{w.plik}: następca {w.nastepca} bez stanu ZASTAPIONY")
    for plik in sorted({w.plik for w in zywe if w.modul == modul}):
        obce = [w for w in zywe if w.plik == plik and (w.modul != modul or w.los == "ZOSTAJE")]
        if obce:
            powody.append(f"{plik}: plik ma wiersze innego modułu albo losu ZOSTAJE")
    return tuple(powody)


def pliki_do_usuniecia(wiersze: Iterable[Wiersz], modul: str) -> tuple[str, ...]:
    """Pliki modułu, które jeszcze nie mają stanu `USUNIETY`, posortowane. Samo polecenie ich nie kasuje."""
    return tuple(sorted({w.plik for w in wiersze_modulu(wiersze, modul) if w.stan != "USUNIETY"}))


def main(argumenty: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Los starych testów: spis początkowy i kontrola LOS.tsv.")
    polecenia = parser.add_subparsers(dest="polecenie", required=True)
    spis_parser = polecenia.add_parser("spis", help="zapisuje spis początkowy z rewizji git")
    spis_parser.add_argument("--rewizja", required=True)
    sprawdz_parser = polecenia.add_parser("sprawdz", help="kontroluje LOS.tsv")
    sprawdz_parser.add_argument("--wobec", default=None, help="rewizja git zamiast drzewa roboczego")
    modul_parser = polecenia.add_parser("modul", help="wypisuje wiersze modułu")
    modul_parser.add_argument("nazwa")
    usun_parser = polecenia.add_parser("usun", help="wypisuje pliki modułu gotowe do usunięcia albo powód odmowy")
    usun_parser.add_argument("--modul", required=True)
    args = parser.parse_args(argumenty)
    try:
        if args.polecenie == "spis":
            zapisz_poczatkowy(KORZEN, args.rewizja)
            print(f"zapisano {SPIS_POCZATKOWY} i {LOS}")
            return 0
        if args.polecenie == "modul":
            wiersze = wczytaj_los((KORZEN / LOS).read_bytes().decode("utf-8"))
            sys.stdout.write(tekst_losu(wiersze_modulu(wiersze, args.nazwa)))
            return 0
        if args.polecenie == "usun":
            wiersze = wczytaj_los((KORZEN / LOS).read_bytes().decode("utf-8"))
            odmowy = powody_odmowy_usuniecia(wiersze, args.modul)
            if odmowy:
                for powod in odmowy:
                    print(powod, file=sys.stderr)
                return 1
            for plik in pliki_do_usuniecia(wiersze, args.modul):
                print(plik)
            return 0
        bledy = sprawdz(KORZEN, args.wobec, klucze_rejestru())
    except subprocess.CalledProcessError as blad:
        print(blad.stderr.decode("utf-8", errors="replace"), file=sys.stderr)
        return 2
    for blad_tekst in bledy:
        print(blad_tekst, file=sys.stderr)
    if bledy:
        return 1
    print("LOS.tsv zgodny z drzewem")
    return 0


if __name__ == "__main__":
    sys.exit(main())
