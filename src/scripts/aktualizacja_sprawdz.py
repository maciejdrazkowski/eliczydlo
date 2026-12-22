"""Sprawdzenie aktualizacji bazy NOWĄ wersją programu (krok `aktualizacja.yml`).

Uruchamiany interpreterem z venv NOWEJ wersji, po zasiewie `aktualizacja_zasiej.py`:
    python src/scripts/aktualizacja_sprawdz.py <katalog>
    python src/scripts/aktualizacja_sprawdz.py --kontrola-negatywna <katalog>

`<katalog>` to katalog zapisany przez zasiew (`zasiew.json`, `dane/przed.json`).

Kody wyjścia:
- 0: wszystko zgodne, różnice tylko z listy dopuszczonych;
- 1: różnica spoza listy, niezgodność migracji albo odmowa migracji (wszystkie różnice są wypisane);
- 2: błąd przygotowania (brak zasiewu, brak kwoty do kontroli). To nie jest wynik porównania.

Tryb `--kontrola-negatywna` psuje jedną kwotę na KOPII zmigrowanej bazy i zwraca 1 tylko wtedy,
gdy porównanie wykryło właśnie tę komórkę. Zwraca 0, gdy jej nie wykryło. Dzięki temu zielony
wynik porównania coś znaczy: krok `aktualizacja.yml` wymaga kodu 1 z tego trybu.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import _aktualizacja_wspolne as wspolne

from eliczydlo.core import db

#: Różnica: (tabela, kolumna, wartość przed, wartość po). Kolumna `*` oznacza wiersz w całości.
Roznica = tuple[str, str, str, str]

#: Zamierzone zmiany wartości starych kolumn: (tabela, kolumna) -> (migracja, powód przeczytany
#: w treści migracji). Pusta, bo żadna migracja z tej drogi nie zmienia wartości starej kolumny
#: na danych zasiewu; wpis wolno dopisać tylko z numerem i powodem z treści migracji.
ZAMIERZONE_ZMIANY: dict[tuple[str, str], tuple[str, str]] = {}

#: Wiersze dopisane przez migracje do tabeli, która istnieje w starej wersji:
#: tabela -> ((migracja, kolumna, wartość), ...). Wiersz spoza tej listy to różnica.
#: 0092 dopisuje 201, 0355 dopisuje 821 i 246, 0434 dopisuje 138 i 802; każda z nich
#: tylko `WHERE NOT EXISTS`, więc istniejący numer nie zmienia się.
DOPISANE_WIERSZE: dict[str, tuple[tuple[str, str, str], ...]] = {
    "konto": (
        ("0092", "numer", "201"),
        ("0355", "numer", "821"),
        ("0355", "numer", "246"),
        ("0434", "numer", "138"),
        ("0434", "numer", "802"),
    ),
}

#: Kolumny kwot, które tryb kontroli negatywnej może zepsuć (w kolejności wyboru).
KWOTY_DO_KONTROLI = ("netto", "brutto", "kwota", "kwota_grosze")


def _surowa(typowana: list[Any]) -> Any:
    typ, wartosc = typowana
    if typ == "n":
        return None
    if typ == "i":
        return int(wartosc)
    if typ == "f":
        return float(wartosc)
    if typ == "b":
        return bytes.fromhex(wartosc)
    return wartosc


def _sortuj(wiersz: list[Any]) -> str:
    return json.dumps(wiersz, ensure_ascii=False)


def _projekcja(wiersze: list[list[Any]], kolumny_zrodlo: list[str], kolumny: list[str]) -> list[list[Any]]:
    indeksy = [kolumny_zrodlo.index(k) for k in kolumny]
    return [[w[i] for i in indeksy] for w in wiersze]


def _klucz(wiersz: list[Any], indeksy: list[int]) -> tuple[str, ...]:
    return tuple(json.dumps(wiersz[i], ensure_ascii=False) for i in indeksy)


def _dopisany_dozwolony(tabela: str, kolumny: list[str], wiersz: list[Any]) -> bool:
    rekord = dict(zip(kolumny, wiersz))
    return any(
        rekord.get(kolumna) == ["s", wartosc]
        for _migracja, kolumna, wartosc in DOPISANE_WIERSZE.get(tabela, ())
    )


def porownaj_tabele(nazwa: str, stara: dict[str, Any], nowa: dict[str, Any]) -> list[Roznica]:
    """Porównuje wszystkie kolumny ze STAREJ wersji. Kolumny dodane przez migracje nie są
    porównywane (nie istniały przed). Wiersze pary są dopasowywane po kluczu głównym,
    a tabela bez klucza po posortowanej zawartości."""
    kol_s: list[str] = stara["kolumny"]
    kol_n: list[str] = nowa["kolumny"]
    brakujace = [k for k in kol_s if k not in kol_n]
    if brakujace:
        return [(nazwa, k, "kolumna istniała", "brak kolumny po migracji") for k in brakujace]

    w_s: list[list[Any]] = stara["wiersze"]
    pelne_n: list[list[Any]] = nowa["wiersze"]
    w_n = _projekcja(pelne_n, kol_n, kol_s)
    roznice: list[Roznica] = []

    if stara["klucz"]:
        ki = [kol_s.index(k) for k in stara["klucz"]]
        mapa_s = {_klucz(w, ki): w for w in w_s}
        mapa_n = {_klucz(w, ki): (w, pelne) for w, pelne in zip(w_n, pelne_n)}
        if len(mapa_s) != len(w_s) or len(mapa_n) != len(w_n):
            roznice.append((nazwa, "*", "klucz główny", "nie jest unikalny"))
        for klucz, w in mapa_s.items():
            if klucz not in mapa_n:
                roznice.append((nazwa, "*", f"wiersz {klucz}", "brak po migracji"))
                continue
            wn = mapa_n[klucz][0]
            for j, kolumna in enumerate(kol_s):
                if w[j] != wn[j]:
                    roznice.append((nazwa, kolumna, json.dumps(w[j], ensure_ascii=False),
                                    json.dumps(wn[j], ensure_ascii=False)))
        for klucz, (_wn, pelne) in mapa_n.items():
            if klucz not in mapa_s and not _dopisany_dozwolony(nazwa, kol_n, pelne):
                roznice.append((nazwa, "*", "brak przed migracją", f"wiersz dopisany {klucz}"))
        return roznice

    if len(w_s) != len(w_n):
        return [(nazwa, "*", f"liczba wierszy {len(w_s)}", f"liczba wierszy {len(w_n)}")]
    for ws, wn in zip(sorted(w_s, key=_sortuj), sorted(w_n, key=_sortuj)):
        for j, kolumna in enumerate(kol_s):
            if ws[j] != wn[j]:
                roznice.append((nazwa, kolumna, json.dumps(ws[j], ensure_ascii=False),
                                json.dumps(wn[j], ensure_ascii=False)))
    return roznice


def porownaj_baze(
    przed: dict[str, Any], tabele_po: dict[str, Any], sekwencje_po: dict[str, int]
) -> list[Roznica]:
    roznice: list[Roznica] = []
    for nazwa, stara in przed["tabele"].items():
        nowa = tabele_po.get(nazwa)
        if nowa is None:
            roznice.append((nazwa, "*", "tabela istniała", "brak po migracji"))
            continue
        roznice.extend(porownaj_tabele(nazwa, stara, nowa))
    for nazwa in sorted(set(przed["sekwencje"]) | set(sekwencje_po)):
        a, b = przed["sekwencje"].get(nazwa), sekwencje_po.get(nazwa)
        if a != b:
            roznice.append(("sqlite_sequence", nazwa, str(a), str(b)))
    return roznice


def _kwota(tekst: str) -> Decimal:
    return Decimal(tekst.replace(",", "."))


def porownaj_ksiegi(podmiot: str, stare: dict[str, Any], nowe: dict[str, Any]) -> list[str]:
    """Kwoty stanu ksiąg co do grosza. JDG: miesiące i wartości narastająco. Spółka: każde konto
    i wiersz RAZEM, kwota po kwocie."""
    bledy: list[str] = []
    if nowe["rc"] != 0:
        return [f"CLI ksiąg nowej wersji zwraca kod {nowe['rc']}: {nowe['stderr']}"]
    a, b = stare["dane"], nowe["dane"]
    if podmiot == "jdg":
        ma, mb = a["miesiace"], b["miesiace"]
        if sorted(ma) != sorted(mb):
            return [f"księga: miesiące {sorted(ma)} -> {sorted(mb)}"]
        cum = {"przychod": [Decimal(0), Decimal(0)], "koszty": [Decimal(0), Decimal(0)]}
        for m in sorted(ma):
            if ma[m]["status"] != mb[m]["status"]:
                bledy.append(f"księga {m}: status {ma[m]['status']} -> {mb[m]['status']}")
            for pole in ("przychod", "koszty"):
                va, vb = Decimal(ma[m][pole]), Decimal(mb[m][pole])
                if va != vb:
                    bledy.append(f"księga {m} {pole}: {va} -> {vb}")
                cum[pole][0] += va
                cum[pole][1] += vb
                if cum[pole][0] != cum[pole][1]:
                    bledy.append(f"księga {m} {pole} narastająco: {cum[pole][0]} -> {cum[pole][1]}")
        return bledy
    wa, wb = a["wiersze"], b["wiersze"]
    if sorted(wa) != sorted(wb):
        return [f"zestawienie: konta {sorted(wa)} -> {sorted(wb)}"]
    etykiety = ["BO Wn", "BO Ma", "obroty Wn", "obroty Ma", "saldo Wn", "saldo Ma"]
    for konto in sorted(wa):
        for j, (x, y) in enumerate(zip(wa[konto], wb[konto])):
            if _kwota(x) != _kwota(y):
                bledy.append(f"konto {konto} {etykiety[j]}: {x} -> {y}")
    for j, (x, y) in enumerate(zip(a["razem"], b["razem"])):
        if _kwota(x) != _kwota(y):
            bledy.append(f"RAZEM {etykiety[j]}: {x} -> {y}")
    return bledy


def _zbiorczo(roznice: list[Roznica]) -> dict[tuple[str, str], dict[str, Any]]:
    grupy: dict[tuple[str, str], dict[str, Any]] = {}
    for tabela, kolumna, przed, po in roznice:
        g = grupy.setdefault((tabela, kolumna), {"ile": 0, "przed": przed, "po": po})
        g["ile"] += 1
    return grupy


def _wybierz_kwote(przed: dict[str, Any]) -> tuple[str, str, dict[str, Any]] | None:
    """Pierwsza kwota z niepustą wartością w tabeli z kluczem: (tabela, kolumna, klucz -> wartość)."""
    for nazwa, tabela in przed["tabele"].items():
        if not tabela["klucz"]:
            continue
        for kolumna in KWOTY_DO_KONTROLI:
            if kolumna not in tabela["kolumny"]:
                continue
            j = tabela["kolumny"].index(kolumna)
            for wiersz in tabela["wiersze"]:
                if wiersz[j][0] in ("s", "i"):
                    klucz = {k: _surowa(wiersz[tabela["kolumny"].index(k)]) for k in tabela["klucz"]}
                    return nazwa, kolumna, klucz
    return None


def _kontrola_negatywna(katalog: Path, zas: dict[str, Any], przed: dict[str, Any]) -> int:
    wybor = _wybierz_kwote(przed)
    if wybor is None:
        print("KONTROLA: brak kwoty do zepsucia w zasiewie (kolumny "
              f"{', '.join(KWOTY_DO_KONTROLI)}).", file=sys.stderr)
        return 2
    tabela, kolumna, klucz = wybor
    baza = Path(zas["baza"])
    kopia = baza.with_name("kontrola-kopia.sqlite")
    shutil.copy2(baza, kopia)
    try:
        conn = db.polacz(kopia)
        try:
            warunek = " AND ".join(f'"{k}" = ?' for k in klucz)
            wartosc = conn.execute(
                f'SELECT "{kolumna}" FROM "{tabela}" WHERE {warunek}', tuple(klucz.values())
            ).fetchone()[0]
            if isinstance(wartosc, int):
                zepsuta: Any = wartosc + 1
            else:
                try:
                    zepsuta = str(Decimal(str(wartosc)) + Decimal("1.00"))
                except InvalidOperation:
                    zepsuta = f"{wartosc}X"
            zmieniono = conn.execute(
                f'UPDATE "{tabela}" SET "{kolumna}" = ? WHERE {warunek}',
                (zepsuta, *klucz.values()),
            ).rowcount
            if zmieniono != 1:
                print(f"KONTROLA: psucie zmieniło {zmieniono} wierszy zamiast jednego.", file=sys.stderr)
                return 2
            conn.commit()
            tabele_po = wspolne.zrzut_tabel(conn)
            sekwencje_po = wspolne.zrzut_sekwencji(conn)
        finally:
            conn.close()
    finally:
        kopia.unlink(missing_ok=True)

    roznice = porownaj_baze(przed, tabele_po, sekwencje_po)
    wykryte = [r for r in roznice if r[0] == tabela and r[1] == kolumna]
    if not wykryte:
        print(f"KONTROLA NEGATYWNA: psuta kwota {tabela}.{kolumna} NIE została wykryta.")
        return 0
    print(f"KONTROLA NEGATYWNA: wykryto psutą kwotę {tabela}.{kolumna}: "
          f"{wykryte[0][2]} -> {wykryte[0][3]}")
    return 1


def _sprawdz(katalog: Path, zas: dict[str, Any], przed: dict[str, Any]) -> int:
    podmiot, wariant = zas["podmiot"], zas["wariant"]
    baza = Path(zas["baza"])
    bledy: list[str] = []
    dopuszczone: list[str] = []

    conn = db.polacz(baza)
    try:
        stare = set(przed["zastosowane"])
        oczekiwane = [p.stem for p in db.dostepne_migracje() if p.stem not in stare]
        try:
            zastosowane = db.migruj(conn)
        except sqlite3.Error as exc:
            print(f"BLAD: migracja przerwana: {exc}")
            return 1
        if zastosowane != oczekiwane:
            bledy.append(
                f"migracje: zastosowano {len(zastosowane)}, oczekiwano {len(oczekiwane)} "
                f"(brakuje {sorted(set(oczekiwane) - set(zastosowane))}, "
                f"nadto {sorted(set(zastosowane) - set(oczekiwane))})"
            )
        if db.oczekujace_migracje(conn):
            bledy.append(f"oczekujące po migracji: {db.oczekujace_migracje(conn)}")
        if db.migruj(conn):
            bledy.append("drugie migruj zastosowało kolejne migracje")

        ic = [tuple(w) for w in conn.execute("PRAGMA integrity_check")]
        if ic != [("ok",)]:
            bledy.append(f"integrity_check: {ic[:5]}")
        fk = [tuple(w) for w in conn.execute("PRAGMA foreign_key_check")]
        if fk:
            bledy.append(f"foreign_key_check: {len(fk)} wierszy, pierwszy {fk[0]}")

        if wariant == "graniczne" and podmiot == "jdg":
            kody = [r[0] for r in conn.execute("SELECT kod_tytulu FROM okres_ubezpieczenia WHERE kod_tytulu LIKE '05%'")]
            if kody != ["051002"]:
                bledy.append(f"kod tytułu właściciela: oczekiwano ['051002'] bajt w bajt, jest {kody}")
            else:
                dopuszczone.append("kod tytułu właściciela 051002 zachowany bajt w bajt")

        tabele_po = wspolne.zrzut_tabel(conn)
        sekwencje_po = wspolne.zrzut_sekwencji(conn)
    finally:
        conn.close()

    roznice = porownaj_baze(przed, tabele_po, sekwencje_po)
    grupy = _zbiorczo(roznice)
    for (tabela, kolumna), g in sorted(grupy.items()):
        if (tabela, kolumna) in ZAMIERZONE_ZMIANY:
            migracja, powod = ZAMIERZONE_ZMIANY[(tabela, kolumna)]
            dopuszczone.append(f"{tabela}.{kolumna}: wierszy {g['ile']}, migracja {migracja}: {powod}")
        else:
            bledy.append(f"{tabela}.{kolumna}: wierszy {g['ile']}, przed {g['przed']}, po {g['po']}")

    ksiegi_teraz = wspolne.stan_ksiag_cli(
        sys.executable, Path(zas["konfiguracja"]), katalog, podmiot, zas.get("okres")
    )
    bledy.extend(porownaj_ksiegi(podmiot, przed["ksiegi"], ksiegi_teraz))

    print(f"Sprawdzenie {podmiot}/{wariant}: {len(oczekiwane)} nowych migracji, "
          f"{len(tabele_po)} tabel po migracji.")
    for linia in dopuszczone:
        print(f"DOPUSZCZONE: {linia}")
    for linia in bledy:
        print(f"BLAD: {linia}")
    if bledy:
        print(f"WYNIK: {len(bledy)} różnic spoza listy albo błędów, zob. wyżej.")
        return 1
    print("WYNIK: zgodnie, bez różnic spoza listy.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sprawdzenie aktualizacji bazy nową wersją.")
    parser.add_argument("katalog", type=Path)
    parser.add_argument("--kontrola-negatywna", action="store_true")
    args = parser.parse_args(argv)
    try:
        katalog = args.katalog.resolve()
        zas = wspolne.czytaj_json(katalog / "zasiew.json")
        przed = wspolne.czytaj_json(Path(zas["przed"]))
        if args.kontrola_negatywna:
            return _kontrola_negatywna(katalog, zas, przed)
        return _sprawdz(katalog, zas, przed)
    except Exception as exc:  # błąd przygotowania: kod 2, nie 1 (1 to wynik porównania)
        print(f"BLAD PRZYGOTOWANIA: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
