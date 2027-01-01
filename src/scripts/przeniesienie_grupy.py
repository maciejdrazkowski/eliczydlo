"""Kroki przeniesienia firmy w biegu grupowym `grupa.yml`.

`zbuduj` buduje bazę nowej wersji z kopii starej bazy i sprawdza dowód zgodności oraz kontrolę negatywną.
Tryb `pelna` bierze moduły z gotowości, tryb `czesciowa` z `--moduly`. Oba biorą odpowiedzi z `firma.toml`
i przyjęte różnice z raportu, więc kontrola negatywna sprawdza ten sam dowód, który przepuszcza przełączenie.

`przelacz` przełącza firmę, odtwarza kopię, sprawdza odmowę cofnięcia nowym wpisem PCC i cofa przełączenie.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time as godzina
from pathlib import Path

from eliczydlo.przeniesienie import gotowosc
from eliczydlo.przeniesienie.budowa import OPISY_DIR, zbuduj
from eliczydlo.przeniesienie.dowod import dowod
from eliczydlo.przeniesienie.gotowosc import brakujace
from eliczydlo.przeniesienie.opis import TypKolumny, wczytaj
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik.baza.kopia import katalog_kopii_firmy, kopie
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from eliczydlo.stan_firmy import StanFirmy, sciezka_nowej, sciezka_starej, stan_firmy
from porownanie.firmy import FirmaFikcyjna, wczytaj as wczytaj_firme
from porownanie.nowe import wybory

KWOTOWE = {TypKolumny.KWOTA, TypKolumny.KWOTA_GR, TypKolumny.KWOTA_WAL}
# Stały czas wpisu blokady, żeby bieg nie zależał od zegara systemu.
UTWORZONO = "2027-01-05T09:00:00+01:00"


@dataclass(frozen=True, slots=True)
class Wynik:
    raport: Raport
    czas: float
    baza_bajty: int
    wykryte: int
    psute: int
    bez_wartosci: tuple[str, ...]
    bledy: tuple[str, ...]


def gotowe_moduly(ff: FirmaFikcyjna) -> tuple[str, ...]:
    # `GOTOWE` czyta się przy każdym wywołaniu, żeby test mógł podmienić listę gotowych modułów.
    return tuple(sorted({g.modul for g in gotowosc.GOTOWE for okres in ff.firma.okresy if g.gdy.pasuje(okres.cechy)}))


def _katalog(firma: str) -> Path:
    return Path(os.environ["RUNNER_TEMP"]) / f"przeniesienie-{firma}"


def _zegar(dzien: date) -> Zegar:
    # Południe chroni przed sąsiednim dniem w każdej strefie, jak w porównaniu.
    return Zegar(staly=datetime.combine(dzien, godzina(12, 0), tzinfo=WARSZAWA))


def _niepuste(kopia: Path) -> frozenset[str]:
    with closing(sqlite3.connect(f"{kopia.resolve().as_uri()}?mode=ro", uri=True)) as polaczenie:
        tabele = [w[0] for w in polaczenie.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
        return frozenset(t for t in tabele if polaczenie.execute(f'SELECT 1 FROM "{t}" LIMIT 1').fetchone() is not None)


def _zbuduj_i_sprawdz(firma: str, zegar: Zegar, moduly: tuple[str, ...], tryb: str, *, czesciowo: bool) -> Wynik:
    katalog = _katalog(firma)
    kopia = katalog / "kopia-stara.sqlite"
    zbudowana = katalog / f"{tryb}-zbudowana.sqlite"
    zepsuta = katalog / f"{tryb}-zepsuta.sqlite"
    bledy: list[str] = []

    start = time.monotonic()
    raport = zbuduj(kopia, katalog / "config.toml", zbudowana, moduly, wybory(firma), zegar, czesciowo=czesciowo)
    czas = time.monotonic() - start
    if raport.sprawy:
        bledy.append("sprawy bez wyboru: " + ", ".join(s.sprawa for s in raport.sprawy))
    # Odmowa bez różnicy w tabelach, np. wiszące wskazanie, nie przejdzie przez porównanie tabel, więc bieg musi ją pokazać.
    bledy.extend(f"odmowa {o.kod}: {o.opis}" for o in raport.odmowy)
    # Różnice, które dowód już zgłasza, liczą się jako bazowe i nie są wynikiem kontroli negatywnej.
    bazowe = {(r.tabela, r.klucz, r.kolumna) for t in raport.tabele for r in t.roznice}
    if not raport.zgodny:
        bledy.append(f"dowód niezgodny z kopią: {len(bazowe)} różnic, odmowy {len(raport.odmowy)}")
        for tabela in raport.tabele:
            for roznica in tabela.roznice[:5]:
                print(f"{roznica.tabela} {roznica.klucz} {roznica.kolumna}: {roznica.przed} / {roznica.po}")

    # Kontrola negatywna psuje po jednej prawdziwej wartości kwotowej w kopii i wymaga, by dowód wykrył dokładnie
    # te psucia. Kolumny bez wartości w tej firmie nie mają czego psuć, więc trafiają do podsumowania.
    opisy = tuple(wczytaj(OPISY_DIR / f"{m}.toml") for m in moduly)
    kwotowe = tuple(
        sorted({(t.stara, k) for opis in opisy for t in opis.tabele for k, typ in t.kolumny.items() if typ in KWOTOWE})
    )
    shutil.copyfile(kopia, zepsuta)
    psute: list[tuple[str, str]] = []
    bez_wartosci: list[str] = []
    with closing(sqlite3.connect(zepsuta)) as polaczenie:
        for nazwa, kolumna in kwotowe:
            liczba = polaczenie.execute(
                f'UPDATE "{nazwa}" SET "{kolumna}" = "{kolumna}" + 1 '
                f'WHERE rowid = (SELECT MIN(rowid) FROM "{nazwa}" WHERE "{kolumna}" IS NOT NULL)'
            ).rowcount
            if liczba == 1:
                psute.append((nazwa, kolumna))
            else:
                bez_wartosci.append(f"{nazwa}.{kolumna}")
        polaczenie.commit()
    # Przyjęte różnice wchodzą do dowodu tak jak przy przełączeniu. Bez nich przyjęta komórka dałaby fałszywe zepsucie.
    wykryte = [
        r
        for t in dowod(zepsuta, zbudowana, opisy, przyjete=raport.przyjete)
        for r in t.roznice
        if (r.tabela, r.klucz, r.kolumna) not in bazowe
    ]
    trafione = {(r.tabela, r.kolumna) for r in wykryte}
    if len(wykryte) != len(psute) or trafione != set(psute):
        bledy.append(f"kontrola negatywna: wykryto {len(wykryte)} zepsuć, oczekiwano {len(psute)}")
    pokrycie = Path(os.environ["RUNNER_TEMP"]) / "pokrycie"
    pokrycie.mkdir(parents=True, exist_ok=True)
    (pokrycie / f"{tryb}.json").write_text(
        json.dumps({"pokryte": [f"{t}.{k}" for t, k in psute], "bez_wartosci": bez_wartosci}, ensure_ascii=False),
        encoding="utf-8",
    )
    return Wynik(
        raport=raport,
        czas=czas,
        baza_bajty=zbudowana.stat().st_size,
        wykryte=len(wykryte),
        psute=len(psute),
        bez_wartosci=tuple(bez_wartosci),
        bledy=tuple(bledy),
    )


def _zapisz(plik: str, tekst: str) -> None:
    with open(plik, "a", encoding="utf-8") as wyjscie:
        wyjscie.write(tekst)


def _zbuduj(firma: str, tryb: str, moduly_czesciowe: str | None) -> None:
    ff = wczytaj_firme(Path("porownanie/firmy"), firma)
    if ff.dzien_przelaczenia is None:
        raise SystemExit(f"{firma}: firma ze starym programem bez dnia przełączenia")
    zegar = _zegar(ff.dzien_przelaczenia)
    if tryb == "pelna":
        moduly = gotowe_moduly(ff)
        kompletna = not brakujace(ff.firma, _niepuste(_katalog(firma) / "kopia-stara.sqlite"))
        wynik = _zbuduj_i_sprawdz(firma, zegar, moduly, tryb, czesciowo=not kompletna)
        _zapisz(
            os.environ["GITHUB_OUTPUT"],
            f"kompletna={'true' if kompletna else 'false'}\nmoduly={json.dumps(list(moduly))}\n",
        )
        _zapisz(
            os.environ["GITHUB_STEP_SUMMARY"],
            f"- zbudowanie {firma}, {os.environ['RUNNER_OS']}: {wynik.czas:.2f} s, "
            f"baza {wynik.baza_bajty} B, kompletna: {kompletna}, "
            f"zepsuć wykrytych {wynik.wykryte} z {wynik.psute}, kolumn bez wartości {len(wynik.bez_wartosci)}\n",
        )
    else:
        moduly = tuple((moduly_czesciowe or "").split())
        wynik = _zbuduj_i_sprawdz(firma, zegar, moduly, tryb, czesciowo=True)
        _zapisz(
            os.environ["GITHUB_STEP_SUMMARY"],
            f"- częściowa budowa {' i '.join(moduly)} {firma}: pełna {wynik.raport.pelny}, "
            f"zgodna {wynik.raport.zgodny}, zepsuć wykrytych {wynik.wykryte} z {wynik.psute}, "
            f"kolumn bez wartości {len(wynik.bez_wartosci)}\n",
        )
    if wynik.bledy:
        for blad in wynik.bledy:
            print(f"::error::{firma}: {blad}")
        raise SystemExit(1)
    print(f"{firma}: {tryb}, dowód zgodny, kontrola negatywna wykryła {wynik.wykryte} zepsuć")


def _cli(config: Path, srodowisko: dict[str, str], *args: str) -> tuple[int, dict[str, object]]:
    # Każde wywołanie dostaje nowe id polecenia, bo zapis z tym samym id oddałby stary wynik.
    wynik = subprocess.run(
        [
            sys.executable,
            "-m",
            "eliczydlo.wejscie_cli",
            "przeniesienie",
            *args,
            "--config",
            str(config),
            "--json",
            "--id-polecenia",
            uuid.uuid4().hex,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=srodowisko,
        check=False,
    )
    return wynik.returncode, json.loads(wynik.stdout)


def _zapis(config: Path, srodowisko: dict[str, str], *args: str) -> dict[str, object]:
    # Najpierw podgląd bez zgody, potem zapis z jego skrótem. Podgląd sam nic nie zmienia.
    kod, podglad = _cli(config, srodowisko, *args)
    if podglad.get("podglad") is None or not isinstance(podglad.get("skrot"), str):
        raise SystemExit(f"{args[0]}: podgląd bez skrótu, kod {kod}: {podglad}")
    kod, wynik = _cli(config, srodowisko, *args, "--potwierdzam", str(podglad["skrot"]))
    if kod != 0:
        raise SystemExit(f"{args[0]}: zapis odrzucony, kod {kod}: {wynik}")
    return wynik


def _czynnosc_bez_blokady(nowa: Path) -> int | None:
    """Najniższe id czynności PCC, która nie spełnia warunku blokady, albo `None`, gdy firma nie ma danych PCC.

    Warunek blokady z `opisy/pcc.toml` to `obliczenie_id IS NOT NULL OR cofa_id IS NOT NULL`. Czynność
    cofnięta albo policzona już w nowym programie nie nadaje się, bo jej wpis blokady byłby drugi.
    """
    with closing(sqlite3.connect(nowa)) as polaczenie:
        czy_tabela = polaczenie.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'czynnosc_cywilnoprawna'"
        ).fetchone()
        if czy_tabela is None:
            return None
        wiersz: int | None = polaczenie.execute(
            "SELECT MIN(id) FROM czynnosc_cywilnoprawna WHERE obliczenie_id IS NULL AND cofa_id IS NULL "
            "AND id NOT IN (SELECT cofa_id FROM czynnosc_cywilnoprawna WHERE cofa_id IS NOT NULL)"
        ).fetchone()[0]
    return wiersz


def _wpis_blokady(polaczenie: sqlite3.Connection, wiersz: int) -> None:
    """Dopisuje nowy wpis: cofnięcie czynności `wiersz`. Wpisu PCC nie zmienia się, tylko dopisuje nowy."""
    kolumny = [
        w[1]
        for w in polaczenie.execute('PRAGMA table_info("czynnosc_cywilnoprawna")')
        if w[1] not in ("id", "cofa_id", "powod_cofniecia", "utworzono")
    ]
    lista = ", ".join(f'"{k}"' for k in kolumny)
    polaczenie.execute(
        f'INSERT INTO "czynnosc_cywilnoprawna" ({lista}, "cofa_id", "powod_cofniecia", "utworzono") '
        f'SELECT {lista}, ?, ?, ? FROM "czynnosc_cywilnoprawna" WHERE id = ?',
        (wiersz, "Kontrola odmowy cofnięcia po przełączeniu.", UTWORZONO, wiersz),
    )


def _odmowa_cofniecia(
    wiersz: int, katalog: Path, config: Path, stara: Path, nowa: Path, srodowisko: dict[str, str]
) -> None:
    # Wpis blokady nie zmienia się i nie usuwa się, więc próba idzie na kopię bazy sprzed wpisu.
    # Po sprawdzeniu kopia wraca na miejsce, a cofnięcie dostaje bazę bez blokady.
    przed = katalog / "nowa-przed-blokada.sqlite"
    with closing(sqlite3.connect(nowa)) as zrodlo, closing(sqlite3.connect(przed)) as cel:
        zrodlo.backup(cel)
    try:
        with closing(sqlite3.connect(nowa)) as polaczenie:
            _wpis_blokady(polaczenie, wiersz)
            polaczenie.commit()
        kod, odmowa = _cli(config, srodowisko, "cofnij")
        if kod == 0 or "przeniesienie.cofniecie_zablokowane" not in json.dumps(odmowa):
            raise SystemExit(f"cofnięcie przy zablokowanym wierszu nie odmówiło: kod {kod}")
        if stan_firmy(stara) is not StanFirmy.NOWA:
            raise SystemExit("odmowa cofnięcia zmieniła stan")
    finally:
        shutil.copyfile(przed, nowa)


def _przelacz(firma: str) -> None:
    katalog = _katalog(firma)
    config = katalog / "config.toml"
    stara = sciezka_starej(config)
    nowa = sciezka_nowej(stara)
    srodowisko = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    # Odpowiedzi z firma.toml idą do sprawdzenia i zgody tak jak od użytkownika. Firma bez nich ma puste pola.
    pola: dict[str, str] = {}
    for i, odpowiedz in enumerate(wybory(firma)):
        pola[f"wybory.{i}.sprawa"] = odpowiedz.sprawa
        pola[f"wybory.{i}.wybor"] = odpowiedz.wybor
        pola[f"wybory.{i}.powod"] = odpowiedz.powod
    wybory_plik = katalog / "wybory.json"
    wybory_plik.write_text(json.dumps(pola, ensure_ascii=False), encoding="utf-8")

    kod, sprawdzenie = _cli(config, srodowisko, "sprawdz", "--dane", str(wybory_plik))
    raport = sprawdzenie.get("wynik")
    if kod != 0 or not isinstance(raport, dict) or not raport.get("zgodny") or not raport.get("pelny"):
        raise SystemExit(f"sprawdz: raport nie jest zgodny i pełny: {sprawdzenie}")
    skrot = str(raport["skrot"])
    kod, _ = _cli(config, srodowisko, "zatwierdz", "--skrot", skrot, "--dane", str(wybory_plik))
    if kod != 0:
        raise SystemExit("zatwierdz odrzucony")

    # Przełączenie z podglądem i potwierdzeniem.
    _zapis(config, srodowisko, "wykonaj", "--skrot-raportu", skrot)
    if stan_firmy(stara) is not StanFirmy.NOWA:
        raise SystemExit(f"po przełączeniu stan {stan_firmy(stara)}, oczekiwano NOWA")

    # Odtworzenie kopii: nowa baza znika, a kopia z przełączenia ją zakłada.
    nowa.unlink()
    if stan_firmy(stara) is not StanFirmy.ZAGUBIONA:
        raise SystemExit("bez nowej bazy stan powinien być ZAGUBIONA")
    nazwa_kopii = max(kopie(katalog_kopii_firmy(config)), key=lambda k: k.nazwa).nazwa
    _zapis(config, srodowisko, "odtworz-kopie", "--kopia", nazwa_kopii)
    if stan_firmy(stara) is not StanFirmy.NOWA:
        raise SystemExit("po odtworzeniu stan powinien być NOWA")

    wiersz = _czynnosc_bez_blokady(nowa)
    if wiersz is None:
        raise SystemExit(
            f"{firma}: w nowej bazie nie ma czynności PCC, na której sprawdza się odmowę cofnięcia. "
            "Bieg nie zgaduje wyniku. Dodaj czynność PCC do zasiewu tej firmy w porownanie/firmy i uruchom bieg ponownie."
        )
    _odmowa_cofniecia(wiersz, katalog, config, stara, nowa, srodowisko)

    _zapis(config, srodowisko, "cofnij")
    if stan_firmy(stara) is not StanFirmy.STARA or nowa.exists():
        raise SystemExit("po cofnięciu firma powinna wrócić do starego programu")
    print(f"{firma}: przełączenie, odtworzenie, odmowa cofnięcia i cofnięcie zgodne")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kroki przeniesienia firmy w biegu grupowym.")
    polecenia = parser.add_subparsers(dest="polecenie", required=True)
    zbuduj_p = polecenia.add_parser("zbuduj", help="budowa bazy, dowód zgodności i kontrola negatywna")
    zbuduj_p.add_argument("--firma", required=True)
    zbuduj_p.add_argument("--tryb", choices=("pelna", "czesciowa"), required=True)
    zbuduj_p.add_argument("--moduly", help="moduły częściowej budowy oddzielone spacjami, tylko z trybem czesciowa")
    przelacz_p = polecenia.add_parser("przelacz", help="przełączenie, odtworzenie kopii i cofnięcie")
    przelacz_p.add_argument("--firma", required=True)
    args = parser.parse_args(argv)
    if args.polecenie == "zbuduj":
        if args.tryb == "czesciowa" and not (args.moduly or "").split():
            parser.error("tryb czesciowa wymaga --moduly")
        if args.tryb == "pelna" and args.moduly is not None:
            parser.error("tryb pelna bierze moduły z gotowości, bez --moduly")
        _zbuduj(args.firma, args.tryb, args.moduly)
    else:
        _przelacz(args.firma)
    return 0


if __name__ == "__main__":
    sys.exit(main())
