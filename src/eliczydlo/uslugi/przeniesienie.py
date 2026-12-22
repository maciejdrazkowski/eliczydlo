"""Przeniesienie bazy na inną maszynę: przepisanie ścieżek plików.

Baza trzyma w kolumnach `sciezka` i `sciezka_*` BEZWZGLĘDNE ścieżki do
plików w katalogu projektu (`ksef/pull.py` zapisuje tak XML faktury
zakupu, a rejestr dokumentów tę samą ścieżkę w `dokument.sciezka`). Po
przeniesieniu bazy z laptopa (`<dysk>:\\eliczydlo\\...`) na
serwer (`/var/lib/eliczydlo/...`) każda taka wartość wskazuje plik,
którego nie ma, więc `faktury.odtworz` i podgląd plików przestają działać.

Lista kolumn nie jest wpisana ręcznie. `kolumny_sciezek` czyta ją z
`PRAGMA table_info` każdej TABELI (widoki pomija, bo nie da się ich
aktualizować, a pokazują to samo co tabele pod spodem). Test porównuje
tę listę z grepem migracji, więc nowa kolumna ze ścieżką nie ominie
przepisania po cichu.

Tryb próby (domyślny) niczego nie zmienia i tylko liczy wartości w trzech
kategoriach: pod `20_BIEZACE`, pod innym katalogiem projektu i poza
projektem. Tryb właściwy przepisuje prefiks w JEDNEJ transakcji, a każdy
zmieniony wiersz dostaje wpis w `dziennik_zdarzen` z wartością przed i
po. Wartości spoza projektu zostają nietknięte.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from eliczydlo.bledy import PrzeniesienieError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "WynikPrzepisania",
    "StanPlikow",
    "kolumny_sciezek",
    "przepisz_sciezki",
    "sprawdz_pliki",
]

#: Nazwa operacji w `dziennik_zdarzen` dla jednego przepisanego wiersza.
OPERACJA_PRZEPISANIA = "przepisz_sciezki"

_DYSK_WINDOWS = re.compile(r"^[A-Za-z]:/")


@dataclass(frozen=True)
class WynikPrzepisania:
    """Liczniki jednego biegu `przepisz_sciezki`.

    `pod_biezacymi`, `pod_repo` i `poza_repo` to trzy kategorie z założeń.
`juz_pod_celem` liczy wartości, które już zaczynają się od
    `na_korzen`, czyli pochodzą z wcześniejszego biegu. Bez tego licznika
    drugi bieg wrzucałby je do `poza_repo` i wyglądałby jak strata plików.
    `zmienione_wiersze` to liczba wierszy, które tryb właściwy przepisał
    (albo przepisałby w trybie próby), równa liczbie nowych wpisów w
    dzienniku."""

    proba: bool
    kolumny: tuple[tuple[str, str], ...]
    pod_biezacymi: int
    pod_repo: int
    poza_repo: int
    juz_pod_celem: int
    zmienione_wiersze: int
    przyklady_poza_repo: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class StanPlikow:
    """Licznik „istnieje/nie istnieje” dla niepustych ścieżek w bazie."""

    istnieje: int
    nie_istnieje: int
    brakujace: tuple[tuple[str, str, int, str], ...]


def kolumny_sciezek(conn: sqlite3.Connection) -> tuple[tuple[str, str], ...]:
    """Pary (tabela, kolumna) dla kolumn `sciezka` i `sciezka_*` w tabelach.

    Wyliczane z `PRAGMA table_info`, posortowane, bez widoków i bez
    tabel wewnętrznych SQLite."""
    tabele = [
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    pary: list[tuple[str, str]] = []
    for tabela in tabele:
        for kolumna in conn.execute(f'PRAGMA table_info("{tabela}")'):
            nazwa = str(kolumna[1])
            if nazwa == "sciezka" or nazwa.startswith("sciezka_"):
                pary.append((tabela, nazwa))
    return tuple(pary)


def _normalizuj(sciezka: str) -> str:
    return sciezka.replace("\\", "/")


def _korzen(tekst: str, *, nazwa: str) -> str:
    korzen = _normalizuj(tekst.strip()).rstrip("/")
    if not korzen:
        raise PrzeniesienieError(f"Pusty argument {nazwa} — nie ma czego przepisywać.", kod="przeniesienie.pusty_argument")
    return korzen


def _pod_korzeniem(wartosc: str, korzen: str) -> str | None:
    """Reszta ścieżki pod `korzen` (bez wiodącego `/`) albo `None`.

    Korzeń z literą dysku Windows porównywany jest bez rozróżniania
    wielkości liter, bo tak działa system plików Windows: `d:/x` i `D:/x`
    to ten sam katalog."""
    if _DYSK_WINDOWS.match(korzen):
        zgodny = wartosc.casefold().startswith(korzen.casefold() + "/")
    else:
        zgodny = wartosc.startswith(korzen + "/")
    if not zgodny:
        return None
    return wartosc[len(korzen) + 1 :]


def _katalog_biezacych(cfg: Konfiguracja) -> str:
    sciezki = cfg.dane_surowe.get("sciezki", {})
    if "biezace" not in sciezki:
        raise PrzeniesienieError(
            "Brak klucza [sciezki] biezace w config.toml — bez niego nie da się "
            "rozpoznać, które ścieżki leżą pod katalogiem dokumentów bieżących.", kod="przeniesienie.brak_sciezek_biezace"
        )
    return _normalizuj(str(sciezki["biezace"])).strip("/")


def przepisz_sciezki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    z_korzenia: str,
    na_korzen: str,
    *,
    kontekst: Kontekst,
    proba: bool = True,
) -> WynikPrzepisania:
    """Przepisuje prefiks `z_korzenia` na `na_korzen` we wszystkich
    kolumnach ścieżek i zamienia `\\` na `/` w przepisanej wartości.

    `proba=True` niczego nie zmienia, tylko liczy. `proba=False` działa w
    jednej transakcji: albo przepisane są wszystkie wiersze razem z ich
    wpisami w dzienniku, albo żaden."""
    z = _korzen(z_korzenia, nazwa="--z")
    na = _korzen(na_korzen, nazwa="--na")
    biezace = _katalog_biezacych(cfg)
    kolumny = kolumny_sciezek(conn)

    pod_biezacymi = pod_repo = poza_repo = juz_pod_celem = 0
    przyklady: list[str] = []
    #: (tabela, rowid) -> {kolumna: (przed, po)}
    zmiany: dict[tuple[str, int], dict[str, tuple[str, str]]] = {}

    for tabela, kolumna in kolumny:
        wiersze = conn.execute(
            f'SELECT rowid, "{kolumna}" FROM "{tabela}" '
            f'WHERE "{kolumna}" IS NOT NULL AND "{kolumna}" != \'\''
        ).fetchall()
        for rowid, wartosc in wiersze:
            tekst = _normalizuj(str(wartosc))
            reszta = _pod_korzeniem(tekst, z)
            # Wartość pod `na` liczy się jako już przepisana, chyba że leży też pod `z` i `z` jest głębiej
            # niż `na` (wtedy `na` jest nadkatalogiem `z` i wiersz spod `z` trzeba przepisać).
            if _pod_korzeniem(tekst, na) is not None and (reszta is None or _pod_korzeniem(z, na) is None):
                juz_pod_celem += 1
                continue
            if reszta is None:
                poza_repo += 1
                if len(przyklady) < 5:
                    przyklady.append(f"{tabela}.{kolumna}#{rowid}: {wartosc}")
                continue
            if reszta == biezace or reszta.startswith(biezace + "/"):
                pod_biezacymi += 1
            else:
                pod_repo += 1
            zmiany.setdefault((tabela, int(rowid)), {})[kolumna] = (
                str(wartosc),
                f"{na}/{reszta}",
            )

    if not proba and zmiany:
        with operacja(conn, kontekst), transakcja(conn):
            for (tabela, rowid), kolumny_wiersza in sorted(zmiany.items()):
                przypisania = ", ".join(f'"{k}" = ?' for k in kolumny_wiersza)
                conn.execute(
                    f'UPDATE "{tabela}" SET {przypisania} WHERE rowid = ?',
                    (*(po for _, po in kolumny_wiersza.values()), rowid),
                )
                dziennik.zapisz(
                    conn,
                    OPERACJA_PRZEPISANIA,
                    tabela,
                    dane_przed={k: przed for k, (przed, _) in kolumny_wiersza.items()},
                    dane_po={k: po for k, (_, po) in kolumny_wiersza.items()},
                    encja_id=rowid,
                )

    return WynikPrzepisania(
        proba=proba,
        kolumny=kolumny,
        pod_biezacymi=pod_biezacymi,
        pod_repo=pod_repo,
        poza_repo=poza_repo,
        juz_pod_celem=juz_pod_celem,
        zmienione_wiersze=len(zmiany),
        przyklady_poza_repo=tuple(przyklady),
    )


OPERACJA_MIGRACJI = "serwis_migruj"


def zapisz_migracje(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    zastosowane: list[str],
    zrzut: Path | None,
) -> None:
    """Ślad `serwis migruj` w `dziennik_zdarzen`: które migracje weszły
    i gdzie leży zrzut sprzed nich (rollback = odtworzenie tego zrzutu).
    Pusta lista = nic do zapisania; migracja bez migracji nie jest
    zdarzeniem."""
    if not zastosowane:
        return
    with operacja(conn, kontekst), transakcja(conn):
        dziennik.zapisz(
            conn,
            OPERACJA_MIGRACJI,
            "schema_migrations",
            dane_po={
                "migracje": list(zastosowane),
                "zrzut": str(zrzut) if zrzut is not None else None,
            },
        )


def sprawdz_pliki(cfg: Konfiguracja, conn: sqlite3.Connection) -> StanPlikow:
    """Ile niepustych ścieżek w bazie wskazuje istniejący plik.

    Czysty odczyt. Ścieżka względna liczy się względem katalogu głównego
    programu, tak jak `cfg.sciezka`."""
    istnieje = 0
    brakujace: list[tuple[str, str, int, str]] = []
    for tabela, kolumna in kolumny_sciezek(conn):
        for rowid, wartosc in conn.execute(
            f'SELECT rowid, "{kolumna}" FROM "{tabela}" '
            f'WHERE "{kolumna}" IS NOT NULL AND "{kolumna}" != \'\''
        ):
            sciezka = Path(str(wartosc))
            if not sciezka.is_absolute():
                sciezka = cfg.katalog_glowny / sciezka
            if sciezka.is_file():
                istnieje += 1
            else:
                brakujace.append((tabela, kolumna, int(rowid), str(wartosc)))
    return StanPlikow(
        istnieje=istnieje, nie_istnieje=len(brakujace), brakujace=tuple(brakujace)
    )
