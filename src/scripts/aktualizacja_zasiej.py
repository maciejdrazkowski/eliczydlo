"""Zasiew bazy STARĄ wersją programu przed aktualizacją (krok `aktualizacja.yml`).

Uruchamiany interpreterem z venv STAREJ wersji, z tego pliku z drzewa NOWEJ wersji:
    python src/scripts/aktualizacja_zasiej.py <jdg|spolka> <katalog> \
        --wariant <podstawowe|graniczne> --stare-drzewo <stare drzewo>

Katalog musi być nowy, pusty i leżeć poza repozytorium. Skrypt:
- ładuje `_zrzuty_dane.py` ZE STAREGO drzewa po ścieżce, a nie przez `import`: `sys.path[0]`
  to katalog tego skryptu, czyli nowe drzewo, i zwykły `import` wziąłby nowy plik;
- zakłada config i bazę: JDG przez `config_piaskownicy` i `zasiej` starego drzewa, spółkę
  przez `inicjacja.zaloz_podmiot`, plan kont i dekrety jak w `zrzuty_gui_spolka.py` starej
  wersji (tamten plik importuje PySide6, więc nie jest importowany);
- w wariancie `graniczne` dokłada przypadki danych drogą programu starej wersji (opis poniżej);
- zapisuje `dane/przed.json` (zastosowane migracje, sekwencje, tabele, stan ksiąg z CLI starej
  wersji) i `zasiew.json` w katalogu głównym, z którego czyta krok sprawdzenia.

Kwoty ksiąg są liczone CLI starej wersji. Odmowa CLI na świeżym zasiewie przerywa krok.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

import _aktualizacja_wspolne as wspolne

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core import kontekst as core_kontekst
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

KORZEN_REPO = Path(__file__).resolve().parents[2]
ROK = wspolne.ROK
#: Osoba odpowiedzialna za księgi spółki na zasiewie (dane fikcyjne).
OSOBA_ODPOWIEDZIALNA = "Anna Testowa"

#: Dekrety spółki z `zrzuty_gui_spolka.py` starej wersji (konta wzorcowe, kwoty zmyślone).
DEKRETY: tuple[tuple[date, str, list[tuple[str, Literal["Wn", "Ma"], str]]], ...] = (
    (date(ROK, 1, 2), "Wniesienie kapitału zakładowego", [
        ("130", "Wn", "50000.00"), ("800", "Ma", "50000.00"),
    ]),
    (date(ROK, 1, 31), "FS 1/2026 projekt identyfikacji wizualnej", [
        ("200", "Wn", "14760.00"), ("700", "Ma", "12000.00"), ("221", "Ma", "2760.00"),
    ]),
    (date(ROK, 2, 5), "FZ 118/2026 najem biura, luty", [
        ("402", "Wn", "2800.00"), ("222", "Wn", "644.00"), ("210", "Ma", "3444.00"),
    ]),
    (date(ROK, 2, 20), "Zapłata za FS 1/2026", [
        ("130", "Wn", "14760.00"), ("200", "Ma", "14760.00"),
    ]),
    (date(ROK, 3, 10), "FZ 77/2026 licencje oprogramowania graficznego", [
        ("402", "Wn", "1450.00"), ("222", "Wn", "333.50"), ("210", "Ma", "1783.50"),
    ]),
    (date(ROK, 3, 31), "Lista płac, marzec", [
        ("404", "Wn", "9200.00"), ("230", "Ma", "9200.00"),
    ]),
    (date(ROK, 4, 15), "FS 2/2026 kampania reklamowa, kwiecień", [
        ("200", "Wn", "22140.00"), ("700", "Ma", "18000.00"), ("221", "Ma", "4140.00"),
    ]),
    (date(ROK, 4, 30), "Zakup materiałów biurowych za gotówkę", [
        ("401", "Wn", "310.00"), ("100", "Ma", "310.00"),
    ]),
)


def _kontekst(powod: str, entity_id: str) -> core_kontekst.Kontekst:
    # `source="test"`: zasiew uruchamia narzędzie testowe, nie okno ani CLI użytkownika.
    return core_kontekst.Kontekst.nowy(entity_id=entity_id, source="test", reason=powod)


def _zaladuj_zrzuty_dane(stare: Path) -> ModuleType:
    """`_zrzuty_dane.py` starej wersji, po ścieżce. Zwykły import wziąłby plik z nowego drzewa."""
    sciezka = stare / "src" / "scripts" / "_zrzuty_dane.py"
    if not sciezka.is_file():
        raise SystemExit(f"Brak {sciezka}: stare drzewo nie ma _zrzuty_dane.py.")
    spec = importlib.util.spec_from_file_location("_zrzuty_dane_stare", sciezka)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Nie da się wczytać {sciezka}.")
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


def _kod_wlasciciela_05_10_02(zr: ModuleType) -> None:
    """Wariant graniczny JDG: właściciel ma w kartotece kod tytułu 05 10 02 (niepełnosprawność
    w końcówce) zamiast 05 10 00 z `zasiej`.

    Zasiew nadal zapisuje okres przez `polecenia.zapisz_okres_ubezpieczenia` starej wersji, czyli
    przez funkcję programu, a nie przez UPDATE w bazie. Podmieniamy tylko argument `kod_tytulu`:
    program sam go normalizuje do postaci z bazy (`051002`, bez spacji, bo CHECK migracji 0026
    przyjmuje wyłącznie sześć cyfr). Każde inne wywołanie przerywa zasiew."""
    oryginal = zr.polecenia.zapisz_okres_ubezpieczenia

    def z_kodem_05_10_02(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("kod_tytulu") != "05 10 00":
            raise SystemExit(f"Zasiew oczekiwał okresu 05 10 00, jest {kwargs.get('kod_tytulu')!r}.")
        kwargs["kod_tytulu"] = "05 10 02"
        return oryginal(*args, **kwargs)

    zr.polecenia.zapisz_okres_ubezpieczenia = z_kodem_05_10_02


def _zaloz_jdg(zr: ModuleType, katalog: Path, wariant: str) -> tuple[Path, Path, None]:
    (katalog / "dane").mkdir(parents=True, exist_ok=True)
    konfiguracja = katalog / "config.toml"
    konfiguracja.write_text(zr.config_piaskownicy(katalog), encoding="utf-8")
    cfg = core_config.wczytaj(sciezka_config=konfiguracja)
    baza = cfg.sciezka("baza_danych")
    if wariant == "graniczne":
        _kod_wlasciciela_05_10_02(zr)
    zr.zasiej(cfg, baza)
    return konfiguracja, baza, None


def _wariant_graniczny_spolka(conn: Any, okres: int, kontekst: core_kontekst.Kontekst) -> None:
    """Przypadki z migracji, które mogą przerwać aktualizację albo zmienić własne konto.

    1. Dwie różnice NKUP z tym samym okresem DRA w opisie. Migracja 0087 wstawia do
       `nkup_dra` okres DRA z opisu, a `nkup_dra.dra_okres` ma UNIQUE, więc drugi wiersz
       przerywa migrację. Stara wersja pozwala na to drogą `cit roznica dodaj`
       (`uslugi.cit.zapisz_roznice`): opis to wolny tekst i nic nie sprawdza powtórki okresu DRA.
    2. Własne konta 138, 201, 802 (`uslugi.ksiegi.dodaj_konto`). Migracje 0092 i 0434 dopisują
       te numery tylko `WHERE NOT EXISTS`, więc własne konto ma przetrwać nietknięte. Konto,
       które plan wzorcowy już ma (201 w wersji 0434), zostaje wzorcowe: tej drogi programu nie
       ma, więc taki stan nie powstanie i tego wariantu nie da się zasiać."""
    for numer, nazwa in (
        ("138", "Własny kredyt krótkoterminowy"),
        ("201", "Własne zaliczki od odbiorców"),
        ("802", "Własny kapitał rezerwowy"),
    ):
        if conn.execute("SELECT 1 FROM konto WHERE numer = ?", (numer,)).fetchone() is not None:
            continue
        uslugi_ksiegi.dodaj_konto(
            conn,
            kontekst=kontekst,
            numer=numer,
            nazwa=nazwa,
            rodzaj="bilansowe",  # type: ignore[arg-type]
            typ_salda="Ma",  # type: ignore[arg-type]
            obowiazuje_od=date(ROK, 1, 1),
        )
    opis = "nkup: składki płatnika za 03/2026 (DRA 2026-03) nieopłacone w terminie 20.04.2026"
    for dopisek in ("", " (druga pozycja)"):
        uslugi_cit.zapisz_roznice(
            conn,
            kontekst=kontekst,
            okres_id=okres,
            data_ujecia=date(ROK, 3, 31),
            rodzaj="nkup",
            kwota=Decimal("500.00"),
            opis=opis + dopisek,
            podstawa_prawna="dane testowe: art. 16 ust. 1 ustawy o CIT",
            dekret_id=None,
        )


def _zaloz_spolke(zr: ModuleType, katalog: Path, wariant: str) -> tuple[Path, Path, int]:
    nip = zr.NIP_SPOLKI
    wynik = inicjacja.zaloz_podmiot(
        katalog / "firma-spzoo",
        kontekst=_kontekst("aktualizacja: zasiew spółki", nip),
        nip=nip,
        nazwa=zr.NAZWA_SPOLKI,
        data_rozpoczecia=date(ROK, 1, 1),
        rejestr=katalog / "podmioty.toml",
        forma_prawna="sp_zoo",
    )
    kontekst = _kontekst("aktualizacja: zasiew ksiąg", nip)
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        okres = uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst,
            nazwa=f"Rok obrotowy {ROK}",
            data_od=date(ROK, 1, 1),
            data_do=date(ROK, 12, 31),
        )
        if not isinstance(okres, int):
            raise SystemExit(f"otworz_okres_obrotowy zwrócił {okres!r}, oczekiwano id okresu.")
        uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(ROK, 1, 1))
        # Dekret bez osoby odpowiedzialnej za księgi jest odmawiany (UoR art. 14 ust. 4). Wersja bez
        # modułu `ksiegi.osoba` (v0.1.0) takiej reguły nie zna, więc warunek to obecność modułu.
        # Osobę wskazuje usługa, z której korzysta CLI `ksiegi osoba ustal`.
        if importlib.util.find_spec("eliczydlo.ksiegi.osoba") is not None:
            uslugi_ksiegi.ustal_osobe_ksiag(
                conn, kontekst=kontekst, nazwa=OSOBA_ODPOWIEDZIALNA, od=date(ROK, 1, 1)
            )
        for dzien, opis, pozycje in DEKRETY:
            uslugi_ksiegi.zaksieguj_dekret(
                conn,
                kontekst=kontekst,
                data_operacji=dzien,
                data_zaksiegowania=dzien,
                opis=opis,
                pozycje=[
                    PozycjaDekretu(konto, strona, Decimal(kwota))
                    for konto, strona, kwota in pozycje
                ],
            )
        if wariant == "graniczne":
            _wariant_graniczny_spolka(conn, okres, kontekst)
    finally:
        conn.close()
    return wynik.plik_config, wynik.sciezka_bazy, okres


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zasiew bazy starą wersją programu.")
    parser.add_argument("podmiot", choices=["jdg", "spolka"])
    parser.add_argument("katalog", type=Path)
    parser.add_argument("--wariant", choices=["podstawowe", "graniczne"], required=True)
    parser.add_argument("--stare-drzewo", type=Path, required=True)
    args = parser.parse_args(argv)

    katalog = args.katalog.resolve()
    if katalog == KORZEN_REPO or KORZEN_REPO in katalog.parents:
        print(f"ODMOWA: katalog {katalog} leży w repozytorium.", file=sys.stderr)
        return 2
    katalog.mkdir(parents=True, exist_ok=True)
    if any(katalog.iterdir()):
        print(f"ODMOWA: katalog {katalog} nie jest pusty.", file=sys.stderr)
        return 2

    # Rejestr podmiotów piaskownicy, nie użytkownika (jak w `zrzuty_gui.py`).
    os.environ["ELICZYDLO_REJESTR"] = str(katalog / "podmioty.toml")
    zr = _zaladuj_zrzuty_dane(args.stare_drzewo.resolve())

    if args.podmiot == "jdg":
        konfiguracja, baza, okres = _zaloz_jdg(zr, katalog, args.wariant)
    else:
        konfiguracja, baza, okres = _zaloz_spolke(zr, katalog, args.wariant)

    conn = db.polacz(baza)
    try:
        tabele = wspolne.zrzut_tabel(conn)
        sekwencje = wspolne.zrzut_sekwencji(conn)
        zastosowane = wspolne.zrzut_zastosowanych(conn)
    finally:
        conn.close()

    ksiegi = wspolne.stan_ksiag_cli(sys.executable, konfiguracja, katalog, args.podmiot, okres)
    if ksiegi["blad"] is not None:
        print(f"ODMOWA: stara wersja nie daje odczytu ksiąg na świeżym zasiewie: {ksiegi['blad']}", file=sys.stderr)
        return 1
    # Zasiew bez ani jednego miesiąca KPiR albo ani jednego konta zestawienia nie sprawdza
    # niczego; pusty stan po obu stronach dałby zielony wynik bez dowodu.
    dane = ksiegi["dane"]
    pusty = not dane["miesiace"] if args.podmiot == "jdg" else not dane["wiersze"]
    if pusty:
        print("ODMOWA: zasiew nie ma żadnego wpisu ksiąg, porównanie nie miałoby dowodu.", file=sys.stderr)
        return 1

    przed = baza.parent / "przed.json"
    wspolne.zapisz_json(
        przed,
        {
            "podmiot": args.podmiot,
            "wariant": args.wariant,
            "zastosowane": zastosowane,
            "sekwencje": sekwencje,
            "tabele": tabele,
            "ksiegi": ksiegi,
        },
    )
    wspolne.zapisz_json(
        katalog / "zasiew.json",
        {
            "podmiot": args.podmiot,
            "wariant": args.wariant,
            "konfiguracja": str(konfiguracja),
            "baza": str(baza),
            "przed": str(przed),
            "okres": okres,
        },
    )
    print(
        f"Zasiew {args.podmiot}/{args.wariant}: {len(zastosowane)} migracji, "
        f"{len(tabele)} tabel, zapisano {przed.name}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
