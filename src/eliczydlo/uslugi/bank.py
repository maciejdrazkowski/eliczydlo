"""Kompozycje modułu `bank` + eksport audytowy.

Dlaczego osobno od `uslugi.eksport.eksportuj_po_zmianie`: tamta funkcja
składa eksporty **księgi** (KPIR, rejestry VAT, dziennik zdarzeń) i jest
wołana po każdej mutacji księgi. Wyciąg bankowy nie jest dowodem
księgowym i `bank` nigdy nie pisze do KPIR — import wyciągu nie jest
mutacją księgi i nie ma powodu, żeby
przepisywał `kpir-2026.csv`.

Zasada zostaje jednak ta sama: `wyciagi-{rok}.csv` jest w liście
eksportów audytowych, więc **żadna mutacja tabeli
`wyciag_pozycja` nie kończy się bez regeneracji tego pliku.** Trzymają to
funkcje w tym module, a nie dyscyplina wywołań w CLI — dokładnie tak jak
`uslugi.eksport` trzyma eksport księgi po każdej jej mutacji.

## Kartoteka rachunków bankowych (`dodaj_rachunek`/`ustaw_rachunek_domyslny`/
## `dezaktywuj_rachunek`/`wiersze_rachunkow`)

Osobna sprawa od importu wyciągów: `rachunek_bankowy` (migracja 0026)
nie jest dowodem księgowym i nie ma audytowego eksportu CSV, więc te funkcje NIE kończą
się `eksportuj_wyciagi` — inaczej niż `importuj_*_i_eksportuj`/
`dopasuj_i_eksportuj` wyżej. Trzy mutujące (`dodaj_rachunek`,
`ustaw_rachunek_domyslny`, `dezaktywuj_rachunek`) mają za to dziennik
zdarzeń: wzorzec zapożyczony z `uslugi.kontrahenci.
sprawdz_rachunek_i_zapisz` (jedyna dziś funkcja w `uslugi/` piszą do
podobnej kartoteki-dowodu). Sama mechanika zapisu i walidacja IBAN
mieszkają w `bank.rachunki` — ten moduł tylko okleja ją kopertą
(`operacja`) i śladem (`dziennik.zapisz`). `wiersze_rachunkow` jest
czystym ODCZYTEM (lista dla ekranu Rachunki bankowe) — nie przyjmuje `Kontekst`, nie
wchodzi w `operacja`, tak jak `nierozliczone_pozycje` wyżej.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi.wejscie import operacja

if TYPE_CHECKING:
    # Import tylko dla adnotacji. W czasie działania `bank.dopasowanie`
    # jest wciąż importowany leniwie wewnątrz funkcji (patrz
    # `dopasuj_i_eksportuj`) — ten warunek niczego w tym nie zmienia.
    from eliczydlo.bank.dopasowanie import PozycjaNierozliczona, WierszDoPrzejrzenia


def _lata_w_wyciagach(conn: sqlite3.Connection) -> list[int]:
    """Lata obecne w `wyciag_pozycja` — eksport regenerujemy dla każdego
    z nich, bo jeden plik wyciągu potrafi obejmować przełom roku."""
    rows = conn.execute(
        "SELECT DISTINCT substr(data_waluty, 1, 4) FROM wyciag_pozycja"
    ).fetchall()
    return sorted(int(r[0]) for r in rows if r[0])


def eksportuj_wyciagi(cfg: Konfiguracja, conn: sqlite3.Connection) -> list[Path]:
    """Regeneruje `dane/eksport/wyciagi-{rok}.csv` dla każdego roku
    obecnego w bazie. Nic nie drukuje — wołający decyduje, jak pokazać
    listę plików."""
    from eliczydlo.bank import eksport as bank_eksport

    eksport_dir = cfg.sciezka("eksport")
    return [
        bank_eksport.eksportuj_wyciagi(conn, rok, eksport_dir / f"wyciagi-{rok}.csv")
        for rok in _lata_w_wyciagach(conn)
    ]


@dataclass(frozen=True)
class WynikImportu:
    zaimportowane: tuple[int, ...]  # id nowych wierszy `wyciag_pozycja`
    pominiete_duplikaty: int
    liczba_pozycji: int
    eksport: list[Path]


def importuj_mt940_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka_pliku: Path,
    *,
    kontekst: Kontekst,
) -> WynikImportu:
    """Parsuje plik MT940 i importuje pozycje idempotentnie, po czym
    regeneruje eksport wyciągów.

    Rachunek własny bierze się z pola `:25:` wyciągu — parser podnosi
    `NieprawidloweDaneError` z kodem `bank.mt940_parsing`, gdy go brak,
    zamiast zgadywać."""
    from eliczydlo.bank import model as bank_model, mt940

    with operacja(conn, kontekst):
        pozycje = mt940.parsuj(
            sciezka_pliku.read_bytes(), zrodlo_pliku=sciezka_pliku.name
        )
        raport = bank_model.importuj(conn, pozycje)
        return WynikImportu(
            zaimportowane=raport.zaimportowane,
            pominiete_duplikaty=raport.pominiete_duplikaty,
            liczba_pozycji=raport.liczba_pozycji,
            eksport=eksportuj_wyciagi(cfg, conn),
        )


def importuj_csv_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka_pliku: Path,
    *,
    kontekst: Kontekst,
    rachunek_wlasny: str | None = None,
) -> WynikImportu:
    """Jak wyżej, dla wyciągu w CSV. `rachunek_wlasny` uzupełnia numer
    rachunku, gdy profil nie ma kolumny z nim — a nie ma jej żaden
    znany dziś format eksportu z bankowości internetowej."""
    from eliczydlo.bank import csv_import, model as bank_model

    with operacja(conn, kontekst):
        pozycje = csv_import.parsuj(
            sciezka_pliku.read_bytes(),
            zrodlo_pliku=sciezka_pliku.name,
            rachunek_wlasny_domyslny=rachunek_wlasny,
        )
        raport = bank_model.importuj(conn, pozycje)
        return WynikImportu(
            zaimportowane=raport.zaimportowane,
            pominiete_duplikaty=raport.pominiete_duplikaty,
            liczba_pozycji=raport.liczba_pozycji,
            eksport=eksportuj_wyciagi(cfg, conn),
        )


@dataclass(frozen=True)
class WynikDopasowania:
    dopasowane_automatycznie: tuple[int, ...]  # id dopasowanych pozycji wyciągu
    do_przejrzenia: list[WierszDoPrzejrzenia]
    eksport: list[Path]


def nierozliczone_pozycje(conn: sqlite3.Connection, okres: str) -> tuple["PozycjaNierozliczona", ...]:
    """Czysty ODCZYT dla ekranów, które mają tylko POKAZAĆ liczbę/listę
    nierozliczonych pozycji wyciągu w danym miesiącu (`okres`, format
    'RRRR-MM') — np. krok "Bank" procesu rozliczenia miesiąca. Nic nie
    zapisuje do bazy, więc — w odróżnieniu od `dopasuj_i_eksportuj`
    poniżej — nie przyjmuje `Kontekst`/nie wchodzi w `operacja`.

    Jedyna dziś funkcja licząca to samo, `bank.dopasowanie.dopasuj_wszystkie`,
    MUTUJE (zapisuje 'pewne' dopasowania) — nie wolno jej wołać przy
    rysowaniu ekranu. Ta funkcja deleguje do
    `bank.dopasowanie.pozycje_nierozliczone`, która współdzieli z
    `dopasuj_wszystkie` sam SELECT "co jest nierozliczone", ale nigdy nie
    zapisuje wyniku."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    return bank_dopasowanie.pozycje_nierozliczone(conn, okres=okres)


def dopasuj_i_eksportuj(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst
) -> WynikDopasowania:
    """Dopasowuje płatności do faktur i regeneruje eksport.

    Dopasowanie zapisuje FK w `wyciag_pozycja`, więc jest mutacją tej
    tabeli — eksport idzie po niej z tego samego powodu co po imporcie."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        raport = bank_dopasowanie.dopasuj_wszystkie(conn)
        return WynikDopasowania(
            dopasowane_automatycznie=raport.dopasowane_automatycznie,
            do_przejrzenia=list(raport.do_przejrzenia),
            eksport=eksportuj_wyciagi(cfg, conn),
        )


def zatwierdz_dopasowanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    faktura_id: int,
    typ: str,
    kontekst: Kontekst,
) -> list[Path]:
    """Rozstrzyga JEDNĄ niepewną pozycję (`WierszDoPrzejrzenia`) do
    KONKRETNEGO kandydata wskazanego przez użytkownika — ekran
    Bank/CLI `bank rozstrzygnij --pozycja ... --faktura-sprzedaz/-zakup
    ...` wołają to, nie `bank.dopasowanie.zatwierdz_dopasowanie`
    bezpośrednio, dokładnie tak jak `dopasuj_i_eksportuj` opakowuje
    `dopasuj_wszystkie`.

    Mutuje `wyciag_pozycja` (FK + `pewnosc_dopasowania`), więc — jak
    każda mutacja tej tabeli w tym module — kończy się regeneracją
    `wyciagi-{rok}.csv` (kolumny `faktura_*_id`/`pewnosc_dopasowania`
    są w eksporcie)."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        bank_dopasowanie.zatwierdz_dopasowanie(conn, pozycja_id, faktura_id=faktura_id, typ=typ)
        return eksportuj_wyciagi(cfg, conn)


def oznacz_bez_dopasowania(conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst) -> None:
    """Rozstrzyga JEDNĄ niepewną pozycję jako „żaden kandydat nie
    pasuje" — druga z dwóch czynności rozstrzygnięcia (
    obok `zatwierdz_dopasowanie` wyżej). To NIE jest mutacja
    `wyciag_pozycja` (żadna z kolumn w eksporcie `wyciagi-{rok}.csv`
    się nie zmienia — zapis idzie do osobnej tabeli
    `wyciag_pozycja_bez_dopasowania`, migracja 0031), więc — inaczej
    niż `zatwierdz_dopasowanie` — NIE regeneruje eksportu: treść pliku
    wyszłaby bajt w bajt identyczna, a regenerowanie pliku bez
    żadnej zmiany w jego treści byłoby pracą bez powodu."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        bank_dopasowanie.oznacz_bez_dopasowania(conn, pozycja_id)


def dodaj_rachunek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wlasciciel_typ: str,
    wlasciciel_nazwa: str,
    iban: str,
    wlasciciel_nip: str | None = None,
    nazwa_banku: str | None = None,
    waluta: str = "PLN",
    zrodlo: str = "recznie",
    domyslny: bool = False,
) -> int:
    """Dopisuje rachunek do kartoteki `rachunek_bankowy` (migracja 0026,
    ekran Rachunki bankowe). BEZ tej funkcji tabela istnieje, ale nic w programie nie
    potrafi do niej zapisać — jedyna droga był surowy SQL, a
    `faktury.wystaw.wystaw` odmawia KAŻDEJ faktury
    sprzedaży, dopóki nie ma domyślnego rachunku własnego. Ta funkcja
    zamyka tę dziurę.

    `wlasciciel_nip=None` domyślnie dostaje `cfg.firma_nip`, gdy
    `wlasciciel_typ='wlasny'` — NIP własnej firmy jest znaną, pewną
    daną (nie zgadywaniem, w odróżnieniu od NIP-u kontrahenta, którego
    program nigdy nie wymyśla). Dla `wlasciciel_typ='kontrahent'` NIP
    zostaje tym, co podał wołający (może być `None` — migracja 0026:
    „NIP właściciela nieznany" jest tam udokumentowanym stanem, nie
    brakoróbstwem).

    Waliduje IBAN (`bank.rachunki.waliduj_iban` — suma kontrolna ISO
    7064 MOD 97-10, nie tylko długość) PRZED zapisem — rachunek z
    literówką trafiałby na fakturę i pieniądze poszłyby
    donikąd.

    `domyslny=True` przełącza jedyny dopuszczalny rachunek domyślny
    (indeks częściowy `uq_rachunek_bankowy_domyslny`, migracja 0026) —
    patrz `bank.rachunki.wstaw_rachunek` o kolejności zapisów. Zmiana
    NIE dotyka żadnej już wystawionej faktury: `faktura_sprzedazy.
    rachunek_bankowy_iban` (migracja 0027) jest snapshotem z chwili
    wystawienia, nie wskaźnikiem na ten wiersz.

    Zwraca `id` nowego wiersza `rachunek_bankowy`."""
    from eliczydlo.bank import rachunki as bank_rachunki

    if wlasciciel_typ == "wlasny" and wlasciciel_nip is None:
        wlasciciel_nip = cfg.firma_nip

    with operacja(conn, kontekst):
        with transakcja(conn):
            rachunek_id = bank_rachunki.wstaw_rachunek(
                conn,
                wlasciciel_typ=wlasciciel_typ,
                wlasciciel_nip=wlasciciel_nip,
                wlasciciel_nazwa=wlasciciel_nazwa,
                iban=iban,
                nazwa_banku=nazwa_banku,
                waluta=waluta,
                zrodlo=zrodlo,
                domyslny=domyslny,
            )
            dziennik.zapisz(
                conn,
                operacja="rachunek_bankowy_dodaj",
                encja="rachunek_bankowy",
                encja_id=rachunek_id,
                dane_po={
                    "wlasciciel_typ": wlasciciel_typ,
                    "wlasciciel_nip": wlasciciel_nip,
                    "wlasciciel_nazwa": wlasciciel_nazwa,
                    "nazwa_banku": nazwa_banku,
                    "waluta": waluta,
                    "zrodlo": zrodlo,
                    "domyslny": domyslny,
                },
            )
        return rachunek_id


def ustaw_walute_rachunku(
    conn: sqlite3.Connection, rachunek_id: int, waluta: str, *, kontekst: Kontekst
) -> None:
    """Ustawia walutę rachunku własnego, który jej nie ma. Waluta NULL to odmowa dopasowania,
    a nie zgadywany PLN (migracja 0026), więc użytkownik podaje ją jawnie. Znanej waluty nie
    zmienia się w miejscu: dopasowania już policzono w tej walucie."""
    from eliczydlo.bank import rachunki as bank_rachunki

    with operacja(conn, kontekst):
        with transakcja(conn):
            bank_rachunki.ustaw_walute_rachunku(conn, rachunek_id, waluta)
            dziennik.zapisz(
                conn,
                operacja="rachunek_bankowy_ustaw_walute",
                encja="rachunek_bankowy",
                encja_id=rachunek_id,
                dane_po={"waluta": waluta},
            )


def ustaw_rachunek_domyslny(
    cfg: Konfiguracja, conn: sqlite3.Connection, rachunek_id: int, *, kontekst: Kontekst
) -> None:
    """Przełącza rachunek domyślny (wyłącznie wśród rachunków WŁASNYCH,
    aktywnych) na `rachunek_id`. Mechanika w `bank.rachunki.
    ustaw_domyslny_rachunek` (jedna transakcja: zdjęcie starej flagi i
    ustawienie nowej razem, współpracując z indeksem częściowym
    `uq_rachunek_bankowy_domyslny`, migracja 0026).

    Faktury JUŻ wystawione mają WŁASNY zapisany numer rachunku (migracja
    0027, snapshot) — ta funkcja zmienia wyłącznie to, co dostanie
    NASTĘPNA faktura, nigdy treść już wystawionych."""
    from eliczydlo.bank import rachunki as bank_rachunki

    with operacja(conn, kontekst):
        with transakcja(conn):
            bank_rachunki.ustaw_domyslny_rachunek(conn, rachunek_id)
            dziennik.zapisz(
                conn,
                operacja="rachunek_bankowy_ustaw_domyslny",
                encja="rachunek_bankowy",
                encja_id=rachunek_id,
                dane_po={"rachunek_id": rachunek_id},
            )


def dezaktywuj_rachunek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rachunek_id: int,
    *,
    kontekst: Kontekst,
    powod: str,
) -> None:
    """Dezaktywuje rachunek z kartoteki (migracja 0026, ekran Rachunki
    bankowe). NIGDY `DELETE`: rachunek widniejący na zaksięgowanym wyciągu
    albo na już wystawionej fakturze (migracja 0027 — migawka niesie
    wyłącznie IBAN, nazwa banku i właściciel żyją TYLKO w tym wierszu)
    nie może zniknąć — zniknąłby z nim ślad, na jaki numer poszła
    zapłata. Mechanika w `bank.rachunki.dezaktywuj_rachunek` (odmowa dla
    rachunku domyślnego, zanim dojdzie do CHECK-u w schemacie).

    `cfg` nieużywane dziś (symetria z
    `dodaj_rachunek`/`ustaw_rachunek_domyslny` obok) — zostawione na
    wypadek, gdyby przyszła reguła dezaktywacji potrzebowała np.
    `cfg.firma_nip`, tak jak `wiersze_rachunkow` niżej."""
    from eliczydlo.bank import rachunki as bank_rachunki

    with operacja(conn, kontekst):
        with transakcja(conn):
            bank_rachunki.dezaktywuj_rachunek(conn, rachunek_id, powod=powod)
            dziennik.zapisz(
                conn,
                operacja="rachunek_bankowy_dezaktywuj",
                encja="rachunek_bankowy",
                encja_id=rachunek_id,
                dane_po={"rachunek_id": rachunek_id, "powod": powod},
            )


@dataclass(frozen=True)
class WierszRachunku:
    """Jeden wiersz tabeli ekranu Rachunki bankowe. Odczyt z
    `rachunek_bankowy` (migracja 0026), doklejający
    najświeższy stan białej listy VAT z `weryfikacja_rachunku`
    (migracja 0018).

    Dwa pola celowo mają typ `| None`: `wlasciciel_nip` i `waluta` —
    obie kolumny w `rachunek_bankowy` SĄ nullable, i to udokumentowany,
    prawdziwy stan („NIP właściciela nieznany"/„waluta nieznana",
    migracja 0026), nie brakoróbstwo. Podstawienie pustego stringa albo
    zgadniętej wartości (np. `PLN`) byłoby dokładnie tym zmyślaniem,
    którego program nie robi — więc typ tutaj mówi prawdę o bazie."""

    rachunek_id: int
    wlasciciel_typ: str
    wlasciciel_nazwa: str
    wlasciciel_nip: str | None
    iban: str
    nazwa_banku: str | None
    waluta: str | None
    zrodlo: str
    biala_lista_status: str  # 'zweryfikowany' | 'poza_weryfikacja' | 'niesprawdzony'
    biala_lista_data: date | None
    aktywny: bool
    domyslny: bool


def wiersze_rachunkow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, wlasciciel_typ: str | None = None
) -> tuple[WierszRachunku, ...]:
    """Lista rachunków dla ekranu Rachunki bankowe wraz z najświeższym
    stanem białej listy VAT. Czysty ODCZYT: nic nie mutuje, nie woła żadnej
    usługi zewnętrznej (to robi `uslugi.kontrahenci.
    sprawdz_rachunek_i_zapisz`, wołane osobno z przycisku „Sprawdź na
    białej liście").

    Dopasowanie do `weryfikacja_rachunku` używa kolumn normalizacyjnych
    liczonych PRZEZ BAZĘ z obu stron (`rachunek_bankowy.
    iban_znormalizowany`, migracja 0026, kontra `weryfikacja_rachunku.
    rachunek_znormalizowany`, migracja 0018) — zero powtórzonej w
    Pythonie logiki normalizacji, którą dwa miejsca mogłyby policzyć
    inaczej. Dla rachunku WŁASNEGO bez zapisanego NIP-u właściciela
    dopasowanie spada na `cfg.firma_nip` (ten sam fallback co w
    `dodaj_rachunek`) — a gdy `config.toml [firma] nip` w ogóle nie ma
, funkcja NIE wybucha: taki rachunek po prostu
    dostaje `biala_lista_status='niesprawdzony'`, bo bez NIP-u i tak nie
    ma czego dopasować. Wybuchałby dopiero PRZYCISK sprawdzenia, nie
    sama lista.

    `biala_lista_status` ma TRZY stany ekranu, `weryfikacja_rachunku.
    przypisany` ma ich TRZY inne (1/0/NULL, migracja 0018) plus czwarty
    ukryty („brak wiersza wcale") — odwzorowanie: `przypisany=1` ->
    `zweryfikowany`, `przypisany=0` -> `poza_weryfikacja`, `przypisany
    IS NULL` (nieudane zapytanie, awaria sieci/API) ALBO brak wiersza w
    ogóle -> `niesprawdzony`. Awaria NIE jest tu mylona z odmową
    (`poza_weryfikacja`) — to właśnie ten trzeci stan z migracji 0018
    miał uniemożliwić."""
    try:
        nip_wlasny: str | None = cfg.firma_nip
    except (KeyError, TypeError):
        nip_wlasny = None

    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(
            """
            SELECT
                r.id AS rachunek_id,
                r.wlasciciel_typ,
                r.wlasciciel_nazwa,
                r.wlasciciel_nip,
                r.iban,
                r.nazwa_banku,
                r.waluta,
                r.zrodlo,
                r.aktywny,
                r.domyslny,
                w.data_sprawdzenia,
                w.przypisany
            FROM rachunek_bankowy AS r
            LEFT JOIN weryfikacja_rachunku AS w
                ON w.id = (
                    SELECT w2.id
                      FROM weryfikacja_rachunku AS w2
                     WHERE w2.nip = COALESCE(
                               r.wlasciciel_nip,
                               CASE WHEN r.wlasciciel_typ = 'wlasny' THEN :nip_wlasny END
                           )
                       AND w2.rachunek_znormalizowany = r.iban_znormalizowany
                     ORDER BY w2.data_sprawdzenia DESC, w2.id DESC
                     LIMIT 1
                )
            WHERE (:wlasciciel_typ IS NULL OR r.wlasciciel_typ = :wlasciciel_typ)
            ORDER BY r.wlasciciel_typ, r.wlasciciel_nazwa, r.id
            """,
            {"nip_wlasny": nip_wlasny, "wlasciciel_typ": wlasciciel_typ},
        ).fetchall()
    finally:
        conn.row_factory = poprzednie

    wynik = []
    for w in wiersze:
        if w["przypisany"] is None:
            # Brak wiersza wcale ALBO wiersz jest, ale zapytanie się nie
            # udało (`przypisany IS NULL`, migracja 0018) — oba
            # przypadki mapują się na 'niesprawdzony': awaria nie jest
            # tym samym co odmowa, więc nie wolno jej pokazać jako
            # `poza_weryfikacja`.
            status = "niesprawdzony"
        elif w["przypisany"]:
            status = "zweryfikowany"
        else:
            status = "poza_weryfikacja"

        wynik.append(
            WierszRachunku(
                rachunek_id=w["rachunek_id"],
                wlasciciel_typ=w["wlasciciel_typ"],
                wlasciciel_nazwa=w["wlasciciel_nazwa"],
                wlasciciel_nip=w["wlasciciel_nip"],
                iban=w["iban"],
                nazwa_banku=w["nazwa_banku"],
                waluta=w["waluta"],
                zrodlo=w["zrodlo"],
                biala_lista_status=status,
                biala_lista_data=(
                    date.fromisoformat(w["data_sprawdzenia"])
                    if w["data_sprawdzenia"] is not None
                    else None
                ),
                aktywny=bool(w["aktywny"]),
                domyslny=bool(w["domyslny"]),
            )
        )
    return tuple(wynik)
