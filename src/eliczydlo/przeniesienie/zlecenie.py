"""Zlecenie ksiąg: przełączenie albo cofnięcie zapisane przez stronę i wykonane w osobnym procesie.

Strona zapisuje `zlecenie-ksiag.json` i kończy proces kodem 20. Ramka okna uruchamia `zlecenie-ksiag --plik`
i zapisuje jego wyjście jako `wynik-ksiag.json`. Wynik zapisuje się także przy odmowie, bo następny start ma go
pokazać. Zlecenie bez wyniku znaczy przerwane przełączenie, a ten plik nie uruchamia niczego sam.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
from collections.abc import Callable, Mapping
from contextlib import redirect_stdout
from dataclasses import asdict, dataclass
from pathlib import Path

from eliczydlo.okno.wybor import NAZWA_WYNIKU_KSIEG, NAZWA_ZLECENIA_KSIEG
from eliczydlo.operacje.srodowisko import Srodowisko
from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy

CZYNNOSC_WYKONAJ = "wykonaj"
CZYNNOSC_COFNIJ = "cofnij"
KOD_ZLE_ZLECENIE = "przeniesienie.zlecenie_zle"
# Id polecenia to 32 znaki szesnastkowe, tak jak w wierszu poleceń operacji
_WZOR_ID = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class ZlecenieKsiag:
    """Zawartość `zlecenie-ksiag.json`. Pola są takie same jak w kontrakcie FG, sekcja 9."""

    czynnosc: str
    config: str
    skrot_raportu: str
    potwierdzam: str
    id_polecenia: str

    def zapisz(self, stan: Path) -> None:
        # Zapis przez plik tymczasowy, żeby przerwanie nie zostawiło ucinanego zlecenia. Prawa 0600, bo plik niesie
        # wskazanie firmy, a ramka czyta go z tego samego konta.
        tymczasowy = stan / (NAZWA_ZLECENIA_KSIEG + ".tmp")
        tekst = json.dumps(asdict(self), ensure_ascii=False, indent=2)
        fd = os.open(tymczasowy, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as plik:
            plik.write(tekst)
            plik.flush()
            os.fsync(plik.fileno())
        os.replace(tymczasowy, stan / NAZWA_ZLECENIA_KSIEG)


@dataclass(frozen=True, slots=True)
class StanPoZleceniu:
    """Co zostało po ostatnim zleceniu: czy czeka zlecenie bez wyniku i jaki jest zapisany wynik."""

    zlecenie_czeka: bool
    wynik: Mapping[str, object] | None


def stan_po_zleceniu(stan: Path, config: Path) -> StanPoZleceniu:
    """Zlecenie i wynik ksiąg tej firmy. Stan okna jest wspólny dla firm, więc cudzy plik tu nie wchodzi."""
    dla_firmy = config.resolve()
    wynik = stan / NAZWA_WYNIKU_KSIEG
    return StanPoZleceniu(
        zlecenie_czeka=_config_z_pliku(stan / NAZWA_ZLECENIA_KSIEG) == dla_firmy,
        wynik=_czytaj_wynik(wynik) if _config_z_pliku(wynik) == dla_firmy else None,
    )


def usun_wynik(stan: Path, config: Path) -> None:
    # Wynik innej firmy zostaje, bo jego firma go jeszcze nie zamknęła
    plik = stan / NAZWA_WYNIKU_KSIEG
    if _config_z_pliku(plik) == config.resolve():
        plik.unlink(missing_ok=True)


def _czytaj_wynik(plik: Path) -> Mapping[str, object] | None:
    try:
        dane: object = json.loads(plik.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return dane if isinstance(dane, dict) else None


def _config_z_pliku(plik: Path) -> Path | None:
    # Config firmy z pliku zlecenia albo wyniku, a None, gdy pliku nie ma albo nie da się go odczytać
    dane = _czytaj_wynik(plik)
    config = None if dane is None else dane.get("config")
    return Path(config).resolve() if isinstance(config, str) and config != "" else None


def wczytaj(plik: Path) -> ZlecenieKsiag:
    """Czyta zlecenie i odmawia, gdy brakuje pola, jest pole obce albo czynność jest nieznana. Nic nie zapisuje."""
    try:
        dane: object = json.loads(plik.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise _popsute("Nie da się odczytać zlecenia ksiąg.") from None
    if not isinstance(dane, dict):
        raise _popsute("Zlecenie ksiąg nie jest obiektem JSON.")
    pola = ("czynnosc", "config", "skrot_raportu", "potwierdzam", "id_polecenia")
    brakujace = [pole for pole in pola if pole not in dane]
    if brakujace:
        raise _popsute("Zlecenie ksiąg nie ma pola: " + ", ".join(brakujace) + ".")
    obce = sorted(str(klucz) for klucz in dane if klucz not in pola)
    if obce:
        raise _popsute("Zlecenie ksiąg ma pola, których nie zna: " + ", ".join(obce) + ".")
    wartosci: dict[str, str] = {}
    for pole in pola:
        wartosc = dane[pole]
        if not isinstance(wartosc, str):
            raise _popsute(f"Pole „{pole}” zlecenia ksiąg nie jest tekstem.")
        wartosci[pole] = wartosc
    if wartosci["czynnosc"] not in _ARGUMENTY:
        raise _popsute(f"Nieznana czynność zlecenia ksiąg: „{wartosci['czynnosc']}”.")
    if not _WZOR_ID.fullmatch(wartosci["id_polecenia"]):
        raise _popsute("Id polecenia w zleceniu ksiąg nie ma 32 znaków szesnastkowych.")
    if wartosci["potwierdzam"] == "":
        raise _popsute("Zlecenie ksiąg nie ma skrótu podglądu do potwierdzenia.")
    if wartosci["czynnosc"] == CZYNNOSC_WYKONAJ and wartosci["skrot_raportu"] == "":
        raise _popsute("Przełączenie nie ma skrótu raportu.")
    return ZlecenieKsiag(**wartosci)


def config_ze_zlecenia(argv: list[str]) -> Path | None:
    """Config firmy z pliku zlecenia wskazanego przez `--plik` w `argv`.

    Wybór programu czyta to przed uruchomieniem, więc nie może rzucić wyjątku. Brak pliku, zły JSON albo brak
    tekstowego pola `config` daje None, a odmowę zwraca `main`.
    """
    plik = _wartosc_pliku(argv)
    if plik is None:
        return None
    try:
        dane: object = json.loads(Path(plik).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(dane, dict):
        return None
    config = dane.get("config")
    return Path(config) if isinstance(config, str) and config != "" else None


def _wartosc_pliku(argv: list[str]) -> str | None:
    # Ostatnia wartość `--plik`, tak jak argparse w `main`
    wartosc: str | None = None
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--plik":
            if i + 1 < len(argv):
                wartosc = argv[i + 1]
            i += 2
            continue
        if token.startswith("--plik="):
            wartosc = token.removeprefix("--plik=")
        i += 1
    return wartosc


def _popsute(komunikat: str) -> Odmowa:
    return Odmowa(
        kod=KOD_ZLE_ZLECENIE,
        komunikat=komunikat,
        co_dalej="Uruchom przełączenie jeszcze raz z ekranu Nowe księgi.",
    )


def _argumenty_wykonaj(z: ZlecenieKsiag) -> tuple[str, ...]:
    return (
        "przeniesienie",
        "wykonaj",
        "--config",
        z.config,
        "--skrot-raportu",
        z.skrot_raportu,
        "--id-polecenia",
        z.id_polecenia,
        "--potwierdzam",
        z.potwierdzam,
        "--json",
    )


def _argumenty_cofnij(z: ZlecenieKsiag) -> tuple[str, ...]:
    return (
        "przeniesienie",
        "cofnij",
        "--config",
        z.config,
        "--id-polecenia",
        z.id_polecenia,
        "--potwierdzam",
        z.potwierdzam,
        "--json",
    )


# Każda czynność zlecenia to jedna operacja programu. Nowa czynność dopisuje się tu, a nie w `main`.
_ARGUMENTY: dict[str, Callable[[ZlecenieKsiag], tuple[str, ...]]] = {
    CZYNNOSC_WYKONAJ: _argumenty_wykonaj,
    CZYNNOSC_COFNIJ: _argumenty_cofnij,
}


def main(argv: list[str], sr: Srodowisko | None = None) -> int:
    # Import w funkcji: wiersz poleceń operacji ciągnie cały rejestr, a strona czyta tylko pliki stanu
    from eliczydlo.operacje import cli

    parser = argparse.ArgumentParser(prog="eliczydlo zlecenie-ksiag")
    parser.add_argument("--plik", required=True, metavar="PLIK", help="zlecenie-ksiag.json ze stanu okna")
    try:
        ns = parser.parse_args(argv)
    except SystemExit as koniec:
        return koniec.code if isinstance(koniec.code, int) else cli.KOD_SKLADNIA
    try:
        zlecenie = wczytaj(Path(ns.plik))
    except Odmowa as blad:
        # Zlecenie nie trafia do operacji, więc nic w firmie się nie zmienia. Zlecenie zostaje na dysku.
        print(_koperta_odmowy(blad.opis()))
        return cli.KOD_ODMOWA
    wyjscie = io.StringIO()
    with redirect_stdout(wyjscie):
        kod = cli.main(list(_ARGUMENTY[zlecenie.czynnosc](zlecenie)), sr)
    # Odmowa operacji to też wynik, który użytkownik ma zobaczyć, więc kod 0 zapisuje go i usuwa zlecenie.
    # Błąd programu i zajęta firma zostawiają zlecenie, a ramka pokazuje kod.
    if kod not in (cli.KOD_OK, cli.KOD_ODMOWA, cli.KOD_NIEPEWNE):
        print(wyjscie.getvalue(), end="")
        return kod
    try:
        wynik = _z_czynnoscia(zlecenie.czynnosc, zlecenie.config, wyjscie.getvalue())
    except ValueError:
        return cli.KOD_BLAD
    print(wynik)
    return cli.KOD_OK


def _z_czynnoscia(czynnosc: str, config: str, koperta: str) -> str:
    # Koperta operacji nie mówi, która czynność ją dała ani której firmy jest, a ekran po starcie musi to wiedzieć
    dane: object = json.loads(koperta)
    if not isinstance(dane, dict):
        raise ValueError("Koperta operacji nie jest obiektem JSON.")
    dane["czynnosc"] = czynnosc
    dane["config"] = config
    return json.dumps(dane, ensure_ascii=False)


def _koperta_odmowy(opis: OpisOdmowy) -> str:
    # Ten sam kształt co koperta operacji, żeby ramka i ekran czytały jedną postać
    from eliczydlo.operacje.cli import WERSJA_JSON

    return json.dumps(
        {
            "wersja": WERSJA_JSON,
            "stan": "odmowa",
            "id_polecenia": None,
            "wynik": None,
            "odmowa": [json.loads(do_json(opis))],
            "podglad": None,
            "skrot": None,
            "pliki": [],
            "uwagi": [],
        },
        ensure_ascii=False,
    )
