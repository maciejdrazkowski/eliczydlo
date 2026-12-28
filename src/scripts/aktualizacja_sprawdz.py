"""Sprawdzenie aktualizacji bazy NOWĄ wersją programu (krok `aktualizacja.yml`).

Uruchamiany interpreterem z venv NOWEJ wersji, po zasiewie `aktualizacja_zasiej.py`:
    python src/scripts/aktualizacja_sprawdz.py <katalog>
    python src/scripts/aktualizacja_sprawdz.py --kontrola-negatywna <katalog>

`<katalog>` to katalog zapisany przez zasiew (`zasiew.json`, `dane/przed.json`).

Kody wyjścia:
- 0: zgodnie, różnice tylko z listy dopuszczonych;
- 1: różnica spoza listy, niezgodność schematu, odmowa migracji albo odmowa CLI (wszystkie wypisane);
  w trybie kontroli negatywnej: porównanie wykryło psutą kwotę;
- 2: błąd przygotowania (brak zasiewu, brak kwoty do psucia, baza niezmigrowana w kontroli).
  To nie jest wynik porównania. W trybie kontroli negatywnej 2 oznacza też, że kontrola nie ruszyła.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import _aktualizacja_przeniesienia as przeniesienia
import _aktualizacja_schemat as schemat
import _aktualizacja_wspolne as wspolne

from eliczydlo.bledy import BazaError
from eliczydlo.core import db

#: Różnica: (tabela, kolumna, wartość przed, wartość po). Kolumna `*` oznacza wiersz w całości.
Roznica = tuple[str, str, str, str]

#: Zamierzone zmiany wartości starych kolumn: (tabela, kolumna) -> (migracja, powód przeczytany
#: w treści migracji). Pusta, bo nie znaleziono migracji zmieniającej wartość starej kolumny
#: na danych zasiewu. Wpis wolno dopisać tylko z numerem i powodem z treści migracji.
ZAMIERZONE_ZMIANY: dict[tuple[str, str], tuple[str, str]] = {}

#: Wiersze dopisane przez migracje do tabeli, która istnieje w starej wersji:
#: tabela -> ((migracja, kolumna, wartość), ...). Każda z tych migracji dopisuje tylko
#: `WHERE NOT EXISTS`, więc istniejący numer nie zmienia się (potwierdzone w treści migracji).
DOPISANE_WIERSZE: dict[str, tuple[tuple[str, str, str], ...]] = {
    "konto": (
        ("0092", "numer", "201"),
        ("0355", "numer", "821"),
        ("0355", "numer", "246"),
        ("0434", "numer", "138"),
        ("0434", "numer", "802"),
    ),
}

#: Tabele, w których 0372 uzupełnia pusty `entity_id` podmiotem bazy (starsze wersje nie miały wyzwalacza).
#: Przyjmuje się tylko zmianę z pustego na podmiot tej bazy; każda inna zmiana znacznika jest czerwona.
UZUPELNIONY_ZNACZNIK = frozenset({
    "dekret_pomocniczy_faktury", "zly_dlug_cit", "zeznanie_pit36_dane", "zeznanie_pit36_dziecko",
    "zeznanie_pit36_ikze_wplata", "zeznanie_pit36_darowizna", "zeznanie_pit36_internet",
    "sprawozdanie_zatrudnienie", "sprawozdanie_podpis", "sprawozdanie_czlonek_zarzadu", "sprawozdanie_teksty",
})

#: Cel kontroli negatywnej: tabela i kolumna kwoty, której psucie ma wykryć porównanie.
#: Spółka: `zapis` ma wyzwalacz `trg_zapis_zatwierdzony_niezmienny`, który blokuje zmianę
#: zatwierdzonego zapisu. Na KOPII jego wyzwalacze są usuwane przed psuciem, żeby kwota się zmieniła.
KONTROLA_CEL: dict[str, tuple[str, str]] = {
    "jdg": ("faktura_sprzedazy", "netto"),
    "spolka": ("zapis", "kwota_grosze"),
}


def _maks_rowid(conn: sqlite3.Connection, nazwy: set[str]) -> dict[str, int]:
    """Największy rowid tabeli, dla tych nazw, które są tabelami w bazie. Licznik AUTOINCREMENT
    nie może być mniejszy niż ten rowid, bo wtedy kolejny wiersz dostałby zajęty numer."""
    istniejace = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    return {
        n: int(conn.execute(f"SELECT COALESCE(MAX(rowid), 0) FROM {wspolne.cudzyslow(n)}").fetchone()[0])
        for n in nazwy
        if n in istniejace
    }


def _projekcja(wiersze: list[list[Any]], kolumny_zrodlo: list[str], kolumny: list[str]) -> list[list[Any]]:
    indeksy = [kolumny_zrodlo.index(k) for k in kolumny]
    return [[w[i] for i in indeksy] for w in wiersze]


def _klucz(wiersz: list[Any], indeksy: list[int]) -> tuple[str, ...]:
    return tuple(json.dumps(wiersz[i], ensure_ascii=False) for i in indeksy)


def _sortuj(wiersz: list[Any]) -> str:
    return json.dumps(wiersz, ensure_ascii=False)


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
    usuniete = przeniesienia.usuniete_kolumny()
    brakujace = [k for k in kol_s if k not in kol_n and (nazwa, k) not in usuniete]
    if brakujace:
        return [(nazwa, k, "kolumna istniała", "brak kolumny po migracji") for k in brakujace]
    # Kolumny z listy przeniesień nie są tu porownywane: sprawdza je funkcja z `_aktualizacja_przeniesienia`.
    wspolne = [k for k in kol_s if k in kol_n]
    w_s: list[list[Any]] = _projekcja(stara["wiersze"], kol_s, wspolne)
    pelne_n: list[list[Any]] = nowa["wiersze"]
    w_n = _projekcja(pelne_n, kol_n, wspolne)
    kol_s = wspolne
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


def porownaj_sekwencje(
    przed: dict[str, int], po: dict[str, int], maks_rowid: dict[str, int]
) -> tuple[list[Roznica], list[str]]:
    """Licznik AUTOINCREMENT (`sqlite_sequence`) po migracji. Czerwony jest tylko taki stan:

    - licznik MNIEJSZY niż przed migracją;
    - licznik, który ZNIKNĄŁ, a przed migracją był większy od zera;
    - licznik mniejszy niż największe id w tej tabeli po migracji (kolejny wiersz dostałby zajęty numer).

    Brak licznika przed migracją (`przed None`) przy liczniku, który nie jest mniejszy niż największe
    id, to przebudowa tabeli bez wierszy, która zakłada licznik na nowo. To nie błąd, tylko INFO.
    Wzrost licznika też jest INFO. Żadnych wyjątków dla nazw tabel: reguła działa dla każdej tabeli."""
    roznice: list[Roznica] = []
    info: list[str] = []
    for nazwa in sorted(set(przed) | set(po)):
        a, b = przed.get(nazwa), po.get(nazwa)
        if a == b:
            continue
        bez = 0 if b is None else b
        maks = maks_rowid.get(nazwa, 0)
        if a is not None and a > 0 and b is None:
            roznice.append(("sqlite_sequence", nazwa, f"licznik {a}", "licznik zniknął"))
        elif a is not None and b is not None and b < a:
            roznice.append(("sqlite_sequence", nazwa, f"licznik {a}", f"licznik {b} (mniejszy)"))
        elif bez < maks:
            roznice.append(("sqlite_sequence", nazwa, f"licznik {a}",
                            f"licznik {bez} mniejszy niż największe id {maks}"))
        else:
            info.append(f"INFO sqlite_sequence {nazwa}: przed {a}, po {b}, największe id {maks}")
    return roznice, info


def _zmiana_z_migracji(przed: dict[str, Any], roznica: Roznica) -> bool:
    """Czy różnica jest dokładnie tą, którą robi migracja: znacznik podmiotu z 0372 albo okno podstawy z etatu
    z 0227 (jego treść i komplet sprawdza funkcja `podstawa_etatu` z listy przeniesień)."""
    tabela, kolumna, bylo, jest = roznica
    if tabela in UZUPELNIONY_ZNACZNIK and kolumna == "entity_id":
        podmiot = przed["tabele"]["podmiot"]
        i = podmiot["kolumny"].index("entity_id")
        return bylo == json.dumps(["s", ""]) and jest == json.dumps(podmiot["wiersze"][0][i])
    if tabela == "podstawa_etatu" and bylo == "brak przed migracją":
        return "podstawa_etatu" in przed["tabele"]["pozycja_listy_plac"]["kolumny"]
    return False


def porownaj_baze(
    przed: dict[str, Any],
    tabele_po: dict[str, Any],
    sekwencje_po: dict[str, int],
    maks_rowid: dict[str, int],
) -> tuple[list[Roznica], list[str]]:
    roznice: list[Roznica] = []
    for nazwa, stara in przed["tabele"].items():
        nowa = tabele_po.get(nazwa)
        if nowa is None:
            if nazwa in przeniesienia.usuniete_tabele():
                continue  # tabela z listy przeniesień: sprawdza ją funkcja z `_aktualizacja_przeniesienia`
            roznice.append((nazwa, "*", "tabela istniała", "brak po migracji"))
            continue
        roznice.extend(r for r in porownaj_tabele(nazwa, stara, nowa) if not _zmiana_z_migracji(przed, r))
    seq_roznice, seq_info = porownaj_sekwencje(przed["sekwencje"], sekwencje_po, maks_rowid)
    roznice.extend(seq_roznice)
    return roznice, seq_info


def _kwota(tekst: str) -> Decimal:
    return Decimal(tekst.replace(",", "."))


def porownaj_ksiegi(
    podmiot: str, stare: dict[str, Any], nowe: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """Kwoty stanu ksiąg co do grosza. Zwraca (błędy, informacje).

    JDG: miesiące i wartości narastająco. Spółka: każde konto i wiersz RAZEM, kwota po kwocie,
    dla kolumn wspólnych obu układów. Kolumny dodane przez nową wersję („obroty miesiąca”)
    to zmiana układu zestawienia, nie zmiana kwot: idą do INFO."""
    bledy: list[str] = []
    info: list[str] = []
    if podmiot == "jdg":
        ma, mb = stare["miesiace"], nowe["miesiace"]
        if sorted(ma) != sorted(mb):
            return [f"księga: miesiące {sorted(ma)} -> {sorted(mb)}"], info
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
        return bledy, info

    wa, wb = stare["wiersze"], nowe["wiersze"]
    if sorted(wa) != sorted(wb):
        return [f"zestawienie: konta {sorted(wa)} -> {sorted(wb)}"], info
    ka, kb = stare["kolumny"], nowe["kolumny"]
    if ka != kb:
        info.append(f"INFO układ zestawienia: zaktualizowana {ka} świeża {kb}")
    wspolne_kol = [k for k in ka if k in kb]
    for konto in sorted(wa):
        for etykieta in wspolne_kol:
            x = wa[konto][ka.index(etykieta)]
            y = wb[konto][kb.index(etykieta)]
            if _kwota(x) != _kwota(y):
                bledy.append(f"konto {konto} {etykieta}: {x} -> {y}")
    for etykieta in wspolne_kol:
        x = stare["razem"][ka.index(etykieta)]
        y = nowe["razem"][kb.index(etykieta)]
        if _kwota(x) != _kwota(y):
            bledy.append(f"RAZEM {etykieta}: {x} -> {y}")
    return bledy, info


def _zbiorczo(roznice: list[Roznica]) -> dict[tuple[str, str], dict[str, Any]]:
    grupy: dict[tuple[str, str], dict[str, Any]] = {}
    for tabela, kolumna, przed, po in roznice:
        g = grupy.setdefault((tabela, kolumna), {"ile": 0, "przed": przed, "po": po})
        g["ile"] += 1
    return grupy


def _kontrola_negatywna(katalog: Path, zas: dict[str, Any], przed: dict[str, Any]) -> int:
    podmiot = zas["podmiot"]
    tabela, kolumna = KONTROLA_CEL[podmiot]
    baza = Path(zas["baza"])
    kopia = baza.with_name("kontrola-kopia.sqlite")
    shutil.copy2(baza, kopia)
    try:
        conn = db.polacz(kopia)
        try:
            oczekujace = db.oczekujace_migracje(conn)
            if oczekujace:
                print(
                    f"KONTROLA: baza NIE jest zmigrowana, stanęła na migracji {oczekujace[0]}. "
                    "Kontrola negatywna nie ma czego sprawdzić."
                )
                return 2
            if podmiot == "spolka":
                wyzwalacze = [
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ?", (tabela,)
                    ).fetchall()
                ]
                for nazwa in wyzwalacze:
                    conn.execute(f"DROP TRIGGER {wspolne.cudzyslow(nazwa)}")
                print(f"KONTROLA: na kopii usunięto wyzwalacze tabeli {tabela}: {wyzwalacze}")
            t, c = wspolne.cudzyslow(tabela), wspolne.cudzyslow(kolumna)
            wiersz = conn.execute(
                f"SELECT rowid, {c} FROM {t} WHERE {c} IS NOT NULL ORDER BY rowid LIMIT 1"
            ).fetchone()
            if wiersz is None:
                print(f"KONTROLA: w {tabela} nie ma wiersza z kwotą do zepsucia.", file=sys.stderr)
                return 2
            rid, wartosc = wiersz[0], wiersz[1]
            if isinstance(wartosc, int):
                zepsuta: Any = wartosc + 1
            else:
                zepsuta = str(Decimal(str(wartosc)) + Decimal("1.00"))
            zmieniono = conn.execute(f"UPDATE {t} SET {c} = ? WHERE rowid = ?", (zepsuta, rid)).rowcount
            if zmieniono != 1:
                print(f"KONTROLA: psucie zmieniło {zmieniono} wierszy zamiast jednego.", file=sys.stderr)
                return 2
            conn.commit()
            tabele_po = wspolne.zrzut_tabel(conn)
            sekwencje_po = wspolne.zrzut_sekwencji(conn)
            maks = _maks_rowid(conn, set(przed["sekwencje"]) | set(sekwencje_po))
        finally:
            conn.close()
    finally:
        kopia.unlink(missing_ok=True)

    roznice, _info = porownaj_baze(przed, tabele_po, sekwencje_po, maks)
    wykryte = [r for r in roznice if r[0] == tabela and r[1] == kolumna]
    if not wykryte:
        print(f"KONTROLA NEGATYWNA: psuta kwota {tabela}.{kolumna} NIE została wykryta.")
        return 0
    print(f"KONTROLA NEGATYWNA: wykryto psutą kwotę {tabela}.{kolumna}: {wykryte[0][2]} -> {wykryte[0][3]}")
    return 1


def _sprawdz_przeniesienia(
    przed: dict[str, Any], conn: sqlite3.Connection
) -> tuple[list[str], list[str], list[str]]:
    """Lista przeniesień z `_aktualizacja_przeniesienia`: dla każdego wpisu obecnego w starej
    wersji uruchamia funkcję sprawdzającą (raz na funkcję). Zwraca (błędy, info, dopuszczone).
    Wpis, którego tabeli nie ma w starej wersji, nie dotyczy jej i idzie do INFO."""
    bledy: list[str] = []
    info: list[str] = []
    ok: list[str] = []
    wiersze = {n: przeniesienia.wiersze_przed(t) for n, t in przed["tabele"].items()}
    grupy: dict[str, list[przeniesienia.Przeniesienie]] = {}
    for p in przeniesienia.PRZENIESIENIA:
        if p.tabela not in przed["tabele"]:
            info.append(f"INFO przeniesienie {p.nazwa} (migracja {p.migracja}): tabeli nie ma w tej wersji")
            continue
        if p.kolumna is not None and p.kolumna not in przed["tabele"][p.tabela]["kolumny"]:
            info.append(f"INFO przeniesienie {p.nazwa} (migracja {p.migracja}): kolumny nie ma w tej wersji")
            continue
        grupy.setdefault(p.funkcja, []).append(p)
    for funkcja, wpisy in grupy.items():
        nazwy = ", ".join(p.nazwa for p in wpisy)
        migracja = ", ".join(sorted({p.migracja for p in wpisy}))
        bledy_f = przeniesienia.FUNKCJE[funkcja](wiersze, conn)
        if bledy_f:
            bledy.extend(f"przeniesienie {nazwy} (migracja {migracja}): {b}" for b in bledy_f)
        else:
            ok.append(f"przeniesienie {nazwy} (migracja {migracja}): stare wartości w nowym miejscu, zgodnie z listą")
    return bledy, info, ok


def _sprawdz(katalog: Path, zas: dict[str, Any], przed: dict[str, Any]) -> int:
    podmiot, wariant = zas["podmiot"], zas["wariant"]
    baza = Path(zas["baza"])
    bledy: list[str] = []
    info: list[str] = []
    dopuszczone: list[str] = []

    conn = db.polacz(baza)
    try:
        stare = set(przed["zastosowane"])
        oczekiwane = [p.stem for p in db.dostepne_migracje() if p.stem not in stare]
        try:
            zastosowane = db.migruj(conn)
        except (sqlite3.Error, BazaError) as exc:
            oczekujace = db.oczekujace_migracje(conn)
            stanela = oczekujace[0] if oczekujace else "nieustalona (brak oczekujących wg schema_migrations)"
            print(f"BLAD: migracja przerwana na {stanela}: {exc}")
            print("BLAD: baza NIE jest zmigrowana, porównanie schematu i danych pominięte.")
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

        ic = conn.execute("PRAGMA integrity_check").fetchall()
        if [tuple(r) for r in ic] != [("ok",)]:
            bledy.append(f"integrity_check: {[tuple(r) for r in ic][:5]}")
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            bledy.append(f"foreign_key_check: {len(fk)} wierszy, pierwszy {tuple(fk[0])}")

        if wariant == "graniczne" and podmiot == "jdg":
            kody = [r[0] for r in conn.execute(
                "SELECT kod_tytulu FROM okres_ubezpieczenia WHERE kod_tytulu LIKE '05%'"
            )]
            if kody != ["051002"]:
                bledy.append(f"kod tytułu właściciela: oczekiwano ['051002'] bajt w bajt, jest {kody}")
            else:
                dopuszczone.append("kod tytułu właściciela 051002 zachowany bajt w bajt")

        tabele_po = wspolne.zrzut_tabel(conn)
        sekwencje_po = wspolne.zrzut_sekwencji(conn)
        zaktualizowany_schemat = schemat.zrzut_schematu(conn)
        maks = _maks_rowid(conn, set(przed["sekwencje"]) | set(sekwencje_po))
        przeniesienia_bledy, przeniesienia_info, przeniesienia_ok = _sprawdz_przeniesienia(przed, conn)
    finally:
        conn.close()
    bledy.extend(przeniesienia_bledy)
    info.extend(przeniesienia_info)
    dopuszczone.extend(przeniesienia_ok)

    # Schemat: pusta baza zmigrowana od zera nową wersją to punkt odniesienia. Różnice porządku
    # kolumn idą do INFO, reszta do błędów.
    swieza = katalog / "swieza.sqlite"
    swieza.unlink(missing_ok=True)
    conn_swieza = db.polacz(swieza)
    try:
        db.migruj(conn_swieza)
        swiezy_schemat: dict[str, Any] | None = schemat.zrzut_schematu(conn_swieza)
    except (sqlite3.Error, BazaError) as exc:
        bledy.append(f"świeża baza nie migruje się od zera nowa wersją: {exc}")
        swiezy_schemat = None
    finally:
        conn_swieza.close()
    if swiezy_schemat is not None:
        s_bledy, s_info = schemat.porownaj_schemat(zaktualizowany_schemat, swiezy_schemat)
        bledy.extend(s_bledy)
        info.extend(s_info)

    roznice, seq_info = porownaj_baze(przed, tabele_po, sekwencje_po, maks)
    info.extend(seq_info)
    grupy = _zbiorczo(roznice)
    for (tabela, kolumna), g in sorted(grupy.items()):
        if (tabela, kolumna) in ZAMIERZONE_ZMIANY:
            migracja, powod = ZAMIERZONE_ZMIANY[(tabela, kolumna)]
            dopuszczone.append(f"{tabela}.{kolumna}: wierszy {g['ile']}, migracja {migracja}: {powod}")
        else:
            bledy.append(f"{tabela}.{kolumna}: wierszy {g['ile']}, przed {g['przed']}, po {g['po']}")

    ksiegi = wspolne.stan_ksiag_cli(
        sys.executable, Path(zas["konfiguracja"]), katalog, podmiot, zas.get("okres")
    )
    if ksiegi["blad"] is not None:
        bledy.append(f"księgi: {ksiegi['blad']}")
    else:
        k_bledy, k_info = porownaj_ksiegi(podmiot, przed["ksiegi"]["dane"], ksiegi["dane"])
        bledy.extend(k_bledy)
        info.extend(k_info)

    print(f"Sprawdzenie {podmiot}/{wariant}: {len(oczekiwane)} nowych migracji, "
          f"{len(tabele_po)} tabel po migracji.")
    for linia in dopuszczone:
        print(f"DOPUSZCZONE: {linia}")
    for linia in info:
        print(f"INFO: {linia}")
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
    katalog = args.katalog.resolve()
    if not (katalog / "zasiew.json").is_file():
        print(
            f"BLAD PRZYGOTOWANIA: w {katalog} nie ma zasiew.json; krok zasiewu nie zakończył się.",
            file=sys.stderr,
        )
        return 2
    try:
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
