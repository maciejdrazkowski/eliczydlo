"""Pliki nazw historii dla zdarzeń: `moduly/rdzen/nazwy_operacji.tsv`, `nazwy_encji.tsv` i `nazwy_pol.tsv`.

Uruchomienie z katalogu głównego repozytorium:
    python3 src/scripts/spis_nazw_historii.py --stare src/eliczydlo
    python3 src/scripts/spis_nazw_historii.py

`--stare KATALOG` czyta z `KATALOG/uslugi/historia.py` przez ast słowniki `OPISY_OPERACJI`, `OPISY_NIEUDANYCH`,
`ETYKIETY_ENCJI` i `NAZWY_POL_DANYCH` i zapisuje wiersze `stara` w każdym pliku, który ich jeszcze nie ma.
Plik z wierszami `stara` pomija; gdy wszystkie je mają, opcja kończy się błędem.
Zwykły bieg odtwarza wiersze `nowa` operacji i pól z rejestru. Wiersze `stara`, `wewnetrzna` i nazwy encji
zostają bez zmian co do bajtu, więc działa też po usunięciu starego kodu.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Iterable
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))

from eliczydlo.moduly.rdzen.nazwy_historii import (  # noqa: E402
    NAGLOWEK,
    NAGLOWEK_ENCJI,
    NAGLOWEK_POL,
    PLIK_ENCJI,
    PLIK_NAZW,
    PLIK_POL,
    SUFIKSY_NIEUDANYCH,
    wczytaj,
    wczytaj_encje,
    wczytaj_pola,
)
from eliczydlo.operacje.deklaracja import PoleWejscia, Skutek  # noqa: E402
from eliczydlo.operacje.rejestr import REJESTR, OperacjaRejestru  # noqa: E402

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
    return _linia((klucz, nazwa, pochodzenie, nieudana_wartosc, zdanie))


def _linie_bez_naglowka(plik: Path) -> list[str]:
    """Surowe wiersze pliku bez nagłówka, żeby zachowane wiersze zostały co do bajtu. Brak pliku to brak wierszy."""
    if not plik.exists():
        return []
    with plik.open(encoding="utf-8", newline="") as f:
        return f.read().splitlines(keepends=True)[1:]


def _kolumna(linia: str, numer: int) -> str:
    # Surowa linia kończy się znakiem nowego wiersza, który w ostatniej kolumnie nie może zostać częścią wartości.
    return linia.rstrip("\n").split("\t")[numer]


def _pochodzenie(linia: str) -> str:
    return _kolumna(linia, 2)


def _klucz(linia: str) -> str:
    return _kolumna(linia, 0)


def _ma_stara(plik: Path, kolumna_pochodzenia: int) -> bool:
    """Czy plik ma już wiersze `stara`. Brak pliku to brak wierszy."""
    return any(_kolumna(linia, kolumna_pochodzenia) == STARA for linia in _linie_bez_naglowka(plik))


def _linia(pola: tuple[str, ...]) -> str:
    if any("\t" in pole or "\n" in pole for pole in pola):
        raise ValueError(f"Wiersz {pola[0]} ma tabulator albo koniec wiersza w polu")
    return "\t".join(pola) + "\n"


def _zapisz(plik: Path, naglowek: tuple[str, ...], linie: list[str], kolumny_klucza: int) -> None:
    """Zapisuje plik od nowa: nagłówek i wiersze. Powtórzony klucz zatrzymuje zapis, zanim cokolwiek się zmieni."""
    klucze = [tuple(linia.split("\t")[:kolumny_klucza]) for linia in linie]
    powtorzone = sorted({klucz for klucz in klucze if klucze.count(klucz) > 1})
    if powtorzone:
        raise ValueError(f"{plik.name}: powtórzone wiersze {powtorzone}. Usuń jeden z wpisów.")
    with plik.open("w", encoding="utf-8", newline="") as f:
        f.write("\t".join(naglowek) + "\n")
        f.writelines(linie)


def przelicz(plik: Path, stare: Path | None) -> None:
    """Zapisuje `plik` od nowa: nagłówek, wiersze `stara` (tylko z `stare`) i `wewnetrzna`, a potem `nowa`."""
    if plik.exists():
        wczytaj(plik)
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


def _stare_dla(plik: Path, kolumna_pochodzenia: int, katalog: Path | None) -> Path | None:
    """Opcja `--stare` dotyczy tylko pliku bez wierszy `stara`. Pozostałe pliki zostają jak są."""
    if katalog is None or _ma_stara(plik, kolumna_pochodzenia):
        return None
    return katalog


def _wiersze_stare_encje(katalog: Path) -> tuple[tuple[str, str], ...]:
    """Klucz i nazwa z `ETYKIETY_ENCJI` starego kodu, po kluczu."""
    drzewo = ast.parse((katalog / "uslugi" / "historia.py").read_text(encoding="utf-8"))
    return tuple(sorted(_slownik(drzewo, "ETYKIETY_ENCJI").items()))


def _wiersze_stare_pol(katalog: Path) -> tuple[tuple[str, str], ...]:
    """Pole i nazwa z `NAZWY_POL_DANYCH` starego kodu, po kluczu."""
    drzewo = ast.parse((katalog / "uslugi" / "historia.py").read_text(encoding="utf-8"))
    return tuple(sorted(_slownik(drzewo, "NAZWY_POL_DANYCH").items()))


def wiersze_pol(operacja: str, pola: tuple[PoleWejscia, ...], przedrostek: str = "") -> list[tuple[str, str, str]]:
    """Pola operacji z etykietami w kolejności deklaracji. Pole `poufne` znika razem z podpolami,
    a pole z `pozycje` daje też `pozycje.<pole>`, bo formularz pokazuje je w tym zapisie."""
    wiersze: list[tuple[str, str, str]] = []
    for pole in pola:
        if pole.poufne:
            continue
        klucz = f"{przedrostek}{pole.nazwa}"
        wiersze.append((operacja, klucz, pole.etykieta))
        wiersze.extend(wiersze_pol(operacja, pole.pozycje, f"{klucz}."))
    return wiersze


def _wiersze_nowe_pol(operacje: Iterable[OperacjaRejestru]) -> list[tuple[str, str, str]]:
    """Pola operacji ZAPIS i SIEC z rejestru, po kluczu operacji. Odczyt do dziennika nie trafia, więc go nie nazywa."""
    wiersze: list[tuple[str, str, str]] = []
    for op in sorted(operacje, key=lambda op: op.klucz):
        if op.skutek in (Skutek.ZAPIS, Skutek.SIEC):
            wiersze.extend(wiersze_pol(op.klucz, op.pola))
    return wiersze


def przelicz_encje(plik: Path, stare: Path | None) -> None:
    """Bez `stare` tylko sprawdza plik, bo wiersze `nowa` dopisują kroki tworzące tabele. Z `stare` dopisuje `stara`."""
    if stare is None:
        wczytaj_encje(plik)
        return
    if _ma_stara(plik, 2):
        raise ValueError(f"{plik.name} ma już wiersze stara. Opcja --stare uruchamia się raz.")
    nowe = [_linia((klucz, nazwa, STARA)) for klucz, nazwa in _wiersze_stare_encje(stare)]
    _zapisz(plik, NAGLOWEK_ENCJI, nowe + _linie_bez_naglowka(plik), kolumny_klucza=1)


def przelicz_pola(plik: Path, stare: Path | None, operacje: Iterable[OperacjaRejestru]) -> None:
    """Zapisuje pola od nowa: wiersze `stara` (z `stare` albo z pliku), potem `nowa` z rejestru."""
    if plik.exists():
        wczytaj_pola(plik)
    if stare is None:
        zachowane = [linia for linia in _linie_bez_naglowka(plik) if _kolumna(linia, 3) == STARA]
    else:
        if _ma_stara(plik, 3):
            raise ValueError(f"{plik.name} ma już wiersze stara. Opcja --stare uruchamia się raz.")
        zachowane = [_linia(("*", pole, nazwa, STARA)) for pole, nazwa in _wiersze_stare_pol(stare)]
    nowe = [_linia((operacja, klucz, nazwa, NOWA)) for operacja, klucz, nazwa in _wiersze_nowe_pol(operacje)]
    _zapisz(plik, NAGLOWEK_POL, zachowane + nowe, kolumny_klucza=2)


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
        if args.stare is not None and all(
            _ma_stara(plik, kolumna) for plik, kolumna in ((PLIK_NAZW, 2), (PLIK_ENCJI, 2), (PLIK_POL, 3))
        ):
            raise ValueError("Opcja --stare uruchamia się raz, a wszystkie pliki nazw mają już wiersze stara.")
        przelicz(PLIK_NAZW, _stare_dla(PLIK_NAZW, 2, args.stare))
        przelicz_encje(PLIK_ENCJI, _stare_dla(PLIK_ENCJI, 2, args.stare))
        przelicz_pola(PLIK_POL, _stare_dla(PLIK_POL, 3, args.stare), REJESTR.wszystkie())
    except ValueError as blad:
        print(blad, file=sys.stderr)
        return 1
    print("Zapisano pliki nazw: " + ", ".join(plik.name for plik in (PLIK_NAZW, PLIK_ENCJI, PLIK_POL)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
