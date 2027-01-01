"""Plik nazw operacji dla historii zdarzeń: `moduly/rdzen/nazwy_operacji.tsv`.

Uruchomienie z katalogu głównego repozytorium:
    python3 src/scripts/spis_nazw_historii.py --stare src/eliczydlo
    python3 src/scripts/spis_nazw_historii.py

`--stare KATALOG` czyta słowniki `OPISY_OPERACJI` i `OPISY_NIEUDANYCH` z `KATALOG/uslugi/historia.py`
przez ast i zapisuje wiersze `stara`. Uruchamia się raz: gdy wiersze `stara` już są, kończy się błędem.
Zwykły bieg odtwarza wiersze `nowa` z rejestru operacji i zostawia `stara` oraz `wewnetrzna` bez zmian
co do bajtu, więc działa też po usunięciu starego kodu.
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))

from eliczydlo.moduly.rdzen.nazwy_historii import (  # noqa: E402
    NAGLOWEK,
    PLIK_NAZW,
    SUFIKSY_NIEUDANYCH,
    wczytaj,
)
from eliczydlo.operacje.rejestr import REJESTR  # noqa: E402

STARA = "stara"
NOWA = "nowa"
WEWNETRZNA = "wewnetrzna"

# Nazwy bez sufiksu, które same niosą nieudany wynik (`_NAZWY_NIEUDANYCH` w starym kodzie).
NAZWY_NIEUDANYCH = (
    "kolejka_blad",
    "kolejka_porzucono",
    "ksef_pull_naprawa_blad",
    "faktura_odrzucona_ksef",
    "faktura_storno_odrzuconej_nieudane",
)
# Operacje nieudane dopiero przy wartości pola w `dane_po` (`_WARUNKI_BLEDU` w starym kodzie).
WARUNKI_BLEDU: dict[str, tuple[str, object]] = {
    "zdalne.zakonczenie": ("wynik", "blad"),
    "weryfikacja_rachunku": ("wynik", "blad"),
    "backup_sprawdz_integralnosc": ("wynik", "blad"),
    "edeklaracje_wynik": ("przyjete", False),
}


def nieudana(klucz: str) -> str:
    """Kolumna `nieudana`: `tak`, `nie` albo `pole:<klucz>=<wartosc>` dla warunku z `WARUNKI_BLEDU`."""
    if klucz.endswith(SUFIKSY_NIEUDANYCH) or klucz in NAZWY_NIEUDANYCH:
        return "tak"
    warunek = WARUNKI_BLEDU.get(klucz)
    if warunek is None:
        return "nie"
    pole, wartosc = warunek
    return f"pole:{pole}={_tekst(wartosc)}"


def _tekst(wartosc: object) -> str:
    # JSON zapisuje logiczne wartości małymi literami, tak jak je zapisuje dziennik.
    if isinstance(wartosc, bool):
        return "true" if wartosc else "false"
    return str(wartosc)


def _slownik(drzewo: ast.Module, nazwa: str) -> dict[str, str]:
    """Słownik tekst-tekst z literału w kodzie. Powtórzony klucz zgubiłby wpis po cichu, więc zatrzymuje skrypt."""
    for wezel in drzewo.body:
        if isinstance(wezel, ast.AnnAssign) and isinstance(wezel.target, ast.Name) and wezel.target.id == nazwa:
            if not isinstance(wezel.value, ast.Dict):
                raise ValueError(f"{nazwa} w starym kodzie nie jest słownikiem literalnym")
            pary: dict[str, str] = {}
            for klucz_wezel, wartosc_wezel in zip(wezel.value.keys, wezel.value.values, strict=True):
                if not (
                    isinstance(klucz_wezel, ast.Constant)
                    and isinstance(klucz_wezel.value, str)
                    and isinstance(wartosc_wezel, ast.Constant)
                    and isinstance(wartosc_wezel.value, str)
                ):
                    raise ValueError(f"{nazwa} w starym kodzie ma klucz albo wartość spoza tekstu")
                if klucz_wezel.value in pary:
                    raise ValueError(f"{nazwa} w starym kodzie ma powtórzony klucz {klucz_wezel.value}")
                pary[klucz_wezel.value] = wartosc_wezel.value
            return pary
    raise ValueError(f"W starym kodzie nie ma słownika {nazwa}")


def _wiersze_stare(katalog: Path) -> tuple[tuple[str, str, str], ...]:
    """Klucz, nazwa i zdanie nieudanej dla każdego klucza starych słowników, po kluczu."""
    drzewo = ast.parse((katalog / "uslugi" / "historia.py").read_text(encoding="utf-8"))
    operacje = _slownik(drzewo, "OPISY_OPERACJI")
    nieudane = _slownik(drzewo, "OPISY_NIEUDANYCH")
    # Nazwa bez opisu zostaje surowa, tak jak w starym `opis_operacji`, i nic nie znika.
    return tuple(
        (klucz, operacje.get(klucz, klucz), nieudane.get(klucz, ""))
        for klucz in sorted(operacje.keys() | nieudane.keys())
    )


def _wiersz(klucz: str, nazwa: str, pochodzenie: str, nieudana_wartosc: str, zdanie: str) -> str:
    pola = (klucz, nazwa, pochodzenie, nieudana_wartosc, zdanie)
    if any("\t" in pole or "\n" in pole for pole in pola):
        raise ValueError(f"Wiersz {klucz} ma tabulator albo koniec wiersza w polu")
    return "\t".join(pola) + "\n"


def _linie_bez_naglowka(plik: Path) -> list[str]:
    """Surowe wiersze pliku bez nagłówka, żeby zachowane wiersze zostały co do bajtu. Brak pliku to brak wierszy."""
    if not plik.exists():
        return []
    wczytaj(plik)
    with plik.open(encoding="utf-8", newline="") as f:
        return f.read().splitlines(keepends=True)[1:]


def _pochodzenie(linia: str) -> str:
    return linia.split("\t")[2]


def _klucz(linia: str) -> str:
    return linia.split("\t")[0]


def przelicz(plik: Path, stare: Path | None) -> None:
    """Zapisuje `plik` od nowa: nagłówek, wiersze `stara` (tylko z `stare`) i `wewnetrzna`, a potem `nowa`."""
    zachowane = [linia for linia in _linie_bez_naglowka(plik) if _pochodzenie(linia) in (STARA, WEWNETRZNA)]
    if stare is not None:
        if any(_pochodzenie(linia) == STARA for linia in _linie_bez_naglowka(plik)):
            raise ValueError(f"{plik} ma już wiersze stara. Opcja --stare uruchamia się raz.")
        nowe_stare = [_wiersz(klucz, nazwa, STARA, nieudana(klucz), zdanie) for klucz, nazwa, zdanie in _wiersze_stare(stare)]
        zachowane = nowe_stare + zachowane
    nowe = [
        _wiersz(op.klucz, op.nazwa, NOWA, nieudana(op.klucz), "")
        for op in sorted(REJESTR.wszystkie(), key=lambda op: op.klucz)
    ]
    klucze = [_klucz(linia) for linia in zachowane + nowe]
    powtorzone = sorted({klucz for klucz in klucze if klucze.count(klucz) > 1})
    if powtorzone:
        raise ValueError(
            f"Klucze {', '.join(powtorzone)} są i w rejestrze, i w starych wierszach. Usuń jeden z wpisów."
        )
    with plik.open("w", encoding="utf-8", newline="") as f:
        f.write("\t".join(NAGLOWEK) + "\n")
        f.writelines(zachowane)
        f.writelines(nowe)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zapisuje plik nazw operacji dla historii zdarzeń.")
    parser.add_argument(
        "--stare",
        type=Path,
        metavar="KATALOG",
        help="katalog pakietu eliczydlo ze starym kodem, w którym jest uslugi/historia.py",
    )
    args = parser.parse_args(argv)
    try:
        przelicz(PLIK_NAZW, args.stare)
    except ValueError as blad:
        print(blad, file=sys.stderr)
        return 1
    print(f"Zapisano {PLIK_NAZW}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
