"""Kompozycje modułu `bank` + eksport audytowy.

Dlaczego osobno od `uslugi.eksport.eksportuj_po_zmianie`: tamta funkcja
składa eksporty **księgi** (KPIR, rejestry VAT, dziennik zdarzeń) i jest
wołana po każdej mutacji księgi. Wyciąg bankowy nie jest dowodem
księgowym i `bank` nie pisze do KPIR poza różnicą kursową (art. 24c, `kpir/roznice_kursowe.py`). Import wyciągu
nie jest mutacją księgi i nie przepisuje `kpir-2026.csv`; zapis różnicy kursowej tak (patrz `zatwierdz_dopasowanie`).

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
from decimal import Decimal
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING
from eliczydlo.bank.reguly import PropozycjaWpisu, Regula
from eliczydlo.bank.salda import RozjazdSalda
from eliczydlo.bledy import BankError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir.roznice_kursowe import WierszDoPoprawy as WierszDoPoprawy
from eliczydlo.uslugi.wejscie import operacja

if TYPE_CHECKING:
    # Import tylko dla adnotacji. W czasie działania `bank.dopasowanie`
    # jest wciąż importowany leniwie wewnątrz funkcji (patrz
    # `dopasuj_i_eksportuj`) — ten warunek niczego w tym nie zmienia.
    from eliczydlo.bank.dopasowanie import PozycjaNierozliczona, WierszDoPrzejrzenia, ZaplataBezDatyZlecenia
    from eliczydlo.bank.model import WyciagBankowy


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
    # Błąd eksportu po udanym imporcie: wyciąg jest w bazie, więc nie jest to wyjątek (patrz `_wynik_po_imporcie`).
    ostrzezenie_eksportu: str | None = None


def _wynik_po_imporcie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    zaimportowane: tuple[int, ...],
    pominiete_duplikaty: int,
    liczba_pozycji: int,
) -> WynikImportu:
    """Eksport wyciągów idzie PO commicie importu: pliku nie cofa razem z bazą (`core.transakcja`).
    Jego błąd nie cofa importu i nie leci jako wyjątek. Wyciąg jest już w bazie, a wyjątek skąsowałby
    kopię oryginału w adapterze, więc błąd wraca jako ostrzeżenie w wyniku udanego importu."""
    try:
        eksport = eksportuj_wyciagi(cfg, conn)
    except Exception as blad:  # noqa: BLE001 — import jest zatwierdzony, błąd eksportu idzie do ostrzeżenia
        return WynikImportu(
            zaimportowane=zaimportowane,
            pominiete_duplikaty=pominiete_duplikaty,
            liczba_pozycji=liczba_pozycji,
            eksport=[],
            ostrzezenie_eksportu=(
                f"wyciąg jest w bazie, ale pliki eksportu wyciągów nie powstały: {blad}. "
                "Uruchom `bank eksportuj`, gdy problem zniknie."
            ),
        )
    return WynikImportu(
        zaimportowane=zaimportowane,
        pominiete_duplikaty=pominiete_duplikaty,
        liczba_pozycji=liczba_pozycji,
        eksport=eksport,
    )


def sprawdz_walute_wyciagu(conn: sqlite3.Connection, wyciag: "WyciagBankowy") -> None:
    """Waluta salda w pliku MT940 musi być walutą rachunku z kartoteki. Rachunek bez waluty
    w kartotece nie daje porównania, bo program nie zgaduje PLN. Rozjazd odmawia importu
    przed zapisem, zanim kwoty w euro trafią do dopasowania z fakturami w złotych."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    if wyciag.waluta is None:
        return
    znana = bank_dopasowanie.waluta_wyciagu(conn, wyciag.rachunek_wlasny)
    if znana is not None and znana != wyciag.waluta:
        raise NieprawidloweDaneError(
            f"Wyciąg w walucie {wyciag.waluta} dla rachunku {wyciag.rachunek_wlasny}, "
            f"a w kartotece rachunek ma walutę {znana}. Plik nie został zaimportowany: "
            "popraw walutę rachunku w kartotece albo wybierz właściwy wyciąg.",
            kod="bank.waluta_rachunku",
        )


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
    zamiast zgadywać.

    Parser zwraca CAŁE wyciągi (`bank.mt940.parsuj_wyciagi`, migracja
    0059), więc import jednego pliku to jedna transakcja: pozycje, wiersze
    wyciągów z saldami i wiązanie pozycji z wyciągiem — awaria w połowie
    nie zostawia pozycji bez `wyciag_id`. Zgodność sald jednego pliku
    sprawdza parser przed zapisem (`bank.mt940_saldo`), a ciąg sald między
    wyciągami liczy `bank.salda` nad całą bazą."""
    from eliczydlo.bank import model as bank_model, mt940

    with operacja(conn, kontekst):
        with transakcja(conn):
            wyciagi = mt940.parsuj_wyciagi(
                sciezka_pliku.read_bytes(), zrodlo_pliku=sciezka_pliku.name
            )
            for wyciag in wyciagi:
                sprawdz_walute_wyciagu(conn, wyciag)
            pozycje = [p for wyciag in wyciagi for p in wyciag.pozycje]
            raport = bank_model.importuj(conn, pozycje)
            bank_model.zapisz_wyciagi(conn, wyciagi)
    return _wynik_po_imporcie(
        cfg,
        conn,
        zaimportowane=raport.zaimportowane,
        pominiete_duplikaty=raport.pominiete_duplikaty,
        liczba_pozycji=raport.liczba_pozycji,
    )


def importuj_csv_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sciezka_pliku: Path,
    *,
    kontekst: Kontekst,
    rachunek_wlasny: str | None = None,
) -> WynikImportu:
    """Jak wyżej, dla wyciągu w CSV. Profil kolumn bierze się z `[bank_csv]` w config.toml,
    a bez tej sekcji z profilu domyślnego; `rachunek_wlasny` uzupełnia numer rachunku, gdy
    profil nie ma kolumny z nim."""
    from eliczydlo.bank import csv_import, model as bank_model, rachunki

    profil = csv_import.profil_z_sekcji(cfg.bank_csv_sekcja)
    if rachunek_wlasny:
        rachunek_wlasny = rachunki.znormalizuj_rachunek_wlasny(rachunek_wlasny)
        rachunki.waliduj_iban(rachunek_wlasny)

    with operacja(conn, kontekst):
        pozycje = csv_import.parsuj(
            sciezka_pliku.read_bytes(),
            zrodlo_pliku=sciezka_pliku.name,
            profil=profil,
            rachunek_wlasny_domyslny=rachunek_wlasny,
        )
        raport = bank_model.importuj(conn, pozycje)
    return _wynik_po_imporcie(
        cfg,
        conn,
        zaimportowane=raport.zaimportowane,
        pominiete_duplikaty=raport.pominiete_duplikaty,
        liczba_pozycji=raport.liczba_pozycji,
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


def zaplaty_bez_daty_zlecenia(conn: sqlite3.Connection) -> tuple["ZaplataBezDatyZlecenia", ...]:
    """Czysty ODCZYT dla okna, strony i `bank bez-daty-zlecenia`: zapłaty za faktury zakupu bez daty zlecenia
    przelewu. Nic nie zapisuje, więc nie przyjmuje `Kontekst`. Datę ustawia `ustaw_date_zlecenia`."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    return bank_dopasowanie.zaplaty_bez_daty_zlecenia(conn)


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


@dataclass(frozen=True)
class WynikRozstrzygniecia:
    eksport: list[Path]  # pliki wyciągów po regeneracji; przy różnicy kursowej też `kpir-RRRR.csv`
    uwagi: str  # dopiski kontroli zakupu (art. 108g, 105a) dla wskazanej faktury; "" gdy nie ma czego pokazać


def zatwierdz_dopasowanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    faktura_id: int,
    typ: str,
    kontekst: Kontekst,
    kurs_platnosci: Decimal | None = None,
    zaplata_mpp: bool | None = None,
    kwota_waluty: Decimal | None = None,
    data_zlecenia: date | None = None,
) -> WynikRozstrzygniecia:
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
    from eliczydlo.uslugi.eksport import eksportuj_po_zmianie

    with operacja(conn, kontekst):
        bank_dopasowanie.zatwierdz_dopasowanie(
            conn,
            pozycja_id,
            faktura_id=faktura_id,
            typ=typ,
            kurs_platnosci=kurs_platnosci,
            zaplata_mpp=zaplata_mpp,
            kwota_waluty=kwota_waluty,
            data_zlecenia=data_zlecenia,
            roznica_w_kpir=cfg.rodzaj_ksiegi == "kpir",
        )
        uwagi = (
            bank_dopasowanie.uwagi_zakupu_przy_rozstrzygnieciu(conn, pozycja_id, faktura_id)
            if typ == "zakup"
            else ""
        )
        eksport = eksportuj_wyciagi(cfg, conn)
        # Różnica kursowa zapisana w tej transakcji dopisuje wpis do KPiR (art. 24c): rok tego wpisu przepisujemy
        # jak każdą mutację księgi, żeby `kpir-RRRR.csv` pokazywał to, co jest w bazie.
        lata = {
            int(r[0][:4])
            for r in conn.execute("SELECT data_platnosci FROM roznica_kursowa WHERE pozycja_id = ?", (pozycja_id,))
        }
        for rok in sorted(lata):
            eksport += eksportuj_po_zmianie(cfg, conn, rok)
        return WynikRozstrzygniecia(eksport=eksport, uwagi=uwagi)


def ustaw_date_zlecenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, data_zlecenia: date, kontekst: Kontekst
) -> WynikRozstrzygniecia:
    """Uzupełnia datę zlecenia przelewu przy zapłacie już dopasowanej do faktury zakupu, np. wpisanej
    automatem bez tej daty. Ta sama funkcja w CLI (`bank zlecenie`), oknie i na stronie. Zmienia `wyciag_pozycja`,
    więc jak każda mutacja tej tabeli kończy się regeneracją `wyciagi-{rok}.csv`."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie

    with operacja(conn, kontekst):
        bank_dopasowanie.ustaw_date_zlecenia(conn, pozycja_id, data_zlecenia=data_zlecenia)
        return WynikRozstrzygniecia(eksport=eksportuj_wyciagi(cfg, conn), uwagi="")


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


def wiersze_roznic_do_poprawy(conn: sqlite3.Connection) -> tuple["WierszDoPoprawy", ...]:
    """Czysty ODCZYT: zapłaty z rachunku w złotych, w których kwotę w walucie faktury można poprawić
    (okno, strona i `bank roznica-kursowa lista` czytają tę samą listę)."""
    from eliczydlo.kpir import roznice_kursowe

    return roznice_kursowe.wiersze_do_poprawy(conn)


@dataclass(frozen=True)
class WynikPoprawyRoznicy:
    zmieniono: bool  # False: kwota i obie wartości były już takie, nic nie zapisano i nie ma pliku do przepisania
    eksport: list[Path]


def popraw_kwote_roznicy(
    cfg: Konfiguracja, conn: sqlite3.Connection, roznica_id: int, kwota_waluty: Decimal, *, kontekst: Kontekst
) -> WynikPoprawyRoznicy:
    """Poprawia kwotę w walucie faktury wiersza różnicy kursowej (migracja 0280 wpisała brutto) i przelicza
    KPiR stornem i nowym wpisem w jednej transakcji, a potem przepisuje `kpir-RRRR.csv` roku płatności.
    Gdy nic się nie zmienia, nic nie zapisuje. Szczegóły i odmowy w `kpir.roznice_kursowe`."""
    from eliczydlo.kpir import roznice_kursowe
    from eliczydlo.uslugi.eksport import eksportuj_po_zmianie

    with operacja(conn, kontekst):
        if not roznice_kursowe.popraw_kwote_waluty(conn, roznica_id=roznica_id, kwota_waluty=kwota_waluty):
            return WynikPoprawyRoznicy(zmieniono=False, eksport=[])
        rok = int(
            conn.execute("SELECT data_platnosci FROM roznica_kursowa WHERE id = ?", (roznica_id,)).fetchone()[0][:4]
        )
        return WynikPoprawyRoznicy(zmieniono=True, eksport=eksportuj_po_zmianie(cfg, conn, rok))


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
    waluta: str,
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


# --- Reguły bankowe: propozycje wpisów i salda wyciągów (migracje 0059, 0060) ---
#
# Rozpoznanie liczy `bank.reguly` (czysty odczyt), rozjazdy łańcucha sald
# `bank.salda` (czysty odczyt), a ten moduł okleja decyzje użytkownika kopertą
# `operacja`/`transakcja`/`dziennik` — dokładnie ten sam podział, co przy
# kartotece rachunków wyżej. Mutacje propozycji NIE regenerują
# `wyciagi-{rok}.csv`: żadna kolumna eksporowanej tabeli `wyciag_pozycja`
# się nie zmienia (decyzje żyją w `bank_propozycja_decyzja`, wpłata w
# `wplata`), a regenerowanie pliku bez zmiany treści jest pracą bez
# powodu — ten sam wywód co przy `oznacz_bez_dopasowania`.


def propozycje_wpisow(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str | None = None
) -> tuple[PropozycjaWpisu, ...]:
    """Aktualne propozycje wpisów dla pozycji wyciągu bez faktury.
    Czysty ODCZYT (nie przyjmuje `Kontekst`, nie wchodzi w `operacja`)
    — może rysować ekran i skrzynkę."""
    from eliczydlo.bank import reguly as bank_reguly

    return bank_reguly.propozycje(cfg, conn, okres=okres)


def rozjazdy_sald(conn: sqlite3.Connection) -> tuple[RozjazdSalda, ...]:
    """Rozjazdy łańcucha sald wyciągów (migracja 0059). Czysty ODCZYT —
    źródło skrzynki pracy i ekranu Bank."""
    from eliczydlo.bank import salda as bank_salda

    return bank_salda.rozjazdy(conn)


def reguly_tytulow(conn: sqlite3.Connection) -> tuple[Regula, ...]:
    """Reguły tytułów zapisane przez właściciela. Czysty ODCZYT."""
    from eliczydlo.bank import reguly as bank_reguly

    return bank_reguly.reguly(conn)


def dodaj_regule(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wzorzec: str,
    rodzaj: str,
    etykieta: str,
) -> int:
    """Dopisuje regułę tytułu (`bank_regula`) i zostawia wpis w dzienniku.
    Walidacja wzorca i rodzaju w `bank.reguly.wstaw_regule`, przed zapisem."""
    from eliczydlo.bank import reguly as bank_reguly

    with operacja(conn, kontekst):
        with transakcja(conn):
            regula_id = bank_reguly.wstaw_regule(
                conn, wzorzec=wzorzec, rodzaj=rodzaj, etykieta=etykieta
            )
            dziennik.zapisz(
                conn,
                operacja="bank_regula_dodana",
                encja="bank_regula",
                encja_id=regula_id,
                dane_po={"wzorzec": wzorzec, "rodzaj": rodzaj, "etykieta": etykieta},
            )
            return regula_id


def usun_regule(
    cfg: Konfiguracja, conn: sqlite3.Connection, regula_id: int, *, kontekst: Kontekst
) -> None:
    """Usuwa regułę tytułu i zostawia wpis w dzienniku z jej pełnym
    stanem sprzed usunięcia (`dane_przed` jest jedynym egzemplarzem tej
    treści po skasowaniu wiersza)."""
    from eliczydlo.bank import reguly as bank_reguly

    with operacja(conn, kontekst):
        with transakcja(conn):
            usunieta = next(
                (r for r in bank_reguly.reguly(conn) if r.regula_id == regula_id), None
            )
            bank_reguly.usun_regule(conn, regula_id)
            dziennik.zapisz(
                conn,
                operacja="bank_regula_usunieta",
                encja="bank_regula",
                encja_id=regula_id,
                dane_przed=(
                    {
                        "wzorzec": usunieta.wzorzec,
                        "rodzaj": usunieta.rodzaj,
                        "etykieta": usunieta.etykieta,
                    }
                    if usunieta is not None
                    else None
                ),
            )


def _pozycja_do_decyzji(conn: sqlite3.Connection, pozycja_id: int) -> sqlite3.Row:
    """Wiersz pozycji, którą wolno rozstrzygnąć propozycją: istnieje, nie
    jest dopasowana do faktury i nie ma jeszcze decyzji. Wspólne dla
    zatwierdzenia i odrzucenia."""
    from eliczydlo.bank import reguly as bank_reguly

    wiersz: sqlite3.Row | None = conn.execute(
        "SELECT * FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)
    ).fetchone()
    if wiersz is None:
        raise BankError(f"Brak pozycji wyciągu id={pozycja_id}", kod="bank.nieznana_pozycja_wyciagu")
    if wiersz["faktura_sprzedazy_id"] is not None or wiersz["faktura_zakupu_id"] is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} jest już dopasowana do faktury.",
            kod="bank.pozycja_juz_rozstrzygnieta",
        )
    if bank_reguly.decyzja_pozycji(conn, pozycja_id) is not None:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} ma już rozstrzygniętą propozycję.",
            kod="bank.propozycja_rozstrzygnieta",
        )
    powod = bank_reguly.powod_braku_pln(conn, wiersz["rachunek_wlasny"])
    if powod:
        raise BankError(
            f"Pozycja wyciągu id={pozycja_id} nie dostaje propozycji wpisu: {powod}.",
            kod="bank.propozycja_waluta",
        )
    return wiersz


def _rodzaj_zus(cfg: Konfiguracja, korekta_rodzaju: str | None) -> str:
    """Rodzaj wpłaty z przelewu na rachunek składkowy ZUS. Program nie zna płatnika, więc rodzaju nie zgaduje:
    podaje go właściciel, a spisu dopuszczalnych rodzajów pilnuje forma podmiotu."""
    from eliczydlo.bank import reguly as bank_reguly

    dozwolone = bank_reguly.rodzaje_zus_dla_formy(cfg.forma_prawna)
    if korekta_rodzaju is None:
        raise BankError(
            "Przelew na rachunek składkowy ZUS może obejmować składki różnych rodzajów. Podaj rodzaj: "
            f"{', '.join(dozwolone)}.",
            kod="bank.propozycja_rodzaj_wplaty",
        )
    if korekta_rodzaju not in dozwolone:
        raise BankError(
            f"Rodzaj {korekta_rodzaju} nie idzie na rachunek składkowy ZUS tej formy podmiotu. "
            f"Dopuszczalne: {', '.join(dozwolone)}.",
            kod="bank.propozycja_rodzaj_wplaty",
        )
    return korekta_rodzaju


def _kwota_skladki(tekst: str | None, przelew: Decimal) -> Decimal:
    """Kwota składki wskazanego rodzaju z przelewu na rachunek składkowy ZUS. Wpłata obejmuje cały przelew,
    więc kwota musi być równa przelewowi: przy kilku składkach w jednym przelewie reszta nie miałaby gdzie się
    zapisać, a program nie zgaduje podziału."""
    if tekst is None:
        raise BankError(
            "Podaj kwotę składki tego rodzaju z przelewu. Program nie przyjmuje kwoty za nią ani nie zgaduje podziału.",
            kod="bank.propozycja_brak_kwoty_zdrowotnej",
        )
    kwota = parsuj_kwote(tekst)
    if kwota != przelew:
        raise BankError(
            f"Kwota składki ({kwota} zł) różni się od przelewu ({przelew} zł). Przelew z kilkoma składkami "
            "tą drogą nie wchodzi do ewidencji: program nie dzieli go i nie zostawia reszty bez wpłaty.",
            kod="bank.propozycja_kwota_skladki",
        )
    return kwota


def _wplata_do_dowiazania(
    conn: sqlite3.Connection, *, rodzaj: str, okres: str, kwota: Decimal, daty: set[str]
) -> int | None:
    """Id wpłaty z ewidencji, która JEST tym przelewem: niepowiązana, ten
    sam rodzaj, kwota równa, data z zestawu `daty` (waluty, księgowania albo
    z formularza) i ten sam okres.

    Bliska (odmowa `bank.wplata_bliska`) jest wpłata tego samego rodzaju, która
    zgadza się kwotą i datą naraz przy innym okresie, albo która ma ten sam
    okres i zgadza się kwotą lub datą. Sama zgodna kwota przy innym okresie nie
    jest bliskością: stała składka zdrowotna ma tę samą kwotę co miesiąc, a
    każdy miesiąc to osobna wpłata. Druga wpłata za ten sam przelew to błąd
    uwagi 2, a wybór jednej z kilku to zgadywanie."""
    # Wpłata już dowiązana do innej pozycji o tym samym rodzaju, okresie, kwocie i dacie to ten sam przelew
    # zaimportowany drugi raz (np. z MT940 i z CSV, inny hash opisu). Druga wpłata podwoiłaby zaliczkę.
    for w in conn.execute(
        "SELECT id, data_wplaty, kwota FROM wplata WHERE wyciag_pozycja_id IS NOT NULL AND rodzaj = ? AND okres = ?",
        (rodzaj, okres),
    ).fetchall():
        if Decimal(str(w["kwota"])) == kwota and str(w["data_wplaty"]) in daty:
            raise BankError(
                f"Wpłata id={w['id']} tego rodzaju, okresu, kwoty i daty jest już powiązana z inną pozycją "
                "wyciągu. Druga wpłata za ten sam przelew to podwójne zaliczenie, więc program jej nie zapisze. "
                "Jeśli to naprawdę drugi przelew, rozstrzygnij pozycję ręcznie.",
                kod="bank.wplata_juz_powiazana",
            )
    dokladne: list[int] = []
    bliskie: list[int] = []
    for w in conn.execute(
        "SELECT id, data_wplaty, kwota, okres FROM wplata WHERE wyciag_pozycja_id IS NULL AND rodzaj = ?",
        (rodzaj,),
    ).fetchall():
        kwota_zgodna = Decimal(str(w["kwota"])) == kwota
        data_zgodna = str(w["data_wplaty"]) in daty
        okres_zgodny = str(w["okres"]) == okres
        if kwota_zgodna and data_zgodna and okres_zgodny:
            dokladne.append(int(w["id"]))
        elif (kwota_zgodna and data_zgodna) or (okres_zgodny and (kwota_zgodna or data_zgodna)):
            bliskie.append(int(w["id"]))
    if len(dokladne) > 1:
        raise BankError(
            f"W ewidencji są już {len(dokladne)} niepowiązane wpłaty tego samego rodzaju, okresu "
            f"i kwoty (id: {', '.join(map(str, dokladne))}). Nie wiadomo, która jest tym przelewem — "
            "rozstrzygnij je ręcznie.",
            kod="bank.wplata_niejednoznaczna",
        )
    if dokladne:
        return dokladne[0]
    if bliskie:
        raise BankError(
            f"W ewidencji jest już wpłata id={bliskie[0]} tego samego rodzaju, która zgadza się z tym "
            "przelewem tylko częściowo (kwotą, datą albo okresem). Program nie zapisze drugiej "
            "wpłaty za ten przelew: popraw okres albo datę przy zatwierdzeniu tak, aby zgadzały się "
            "z wpłatą z ewidencji, albo popraw wpłatę ręczną, tak aby zgadzała się z bankiem.",
            kod="bank.wplata_bliska",
        )
    return None


def _powiaz_wplate(conn: sqlite3.Connection, wplata_id: int, pozycja_id: int) -> None:
    """Dowiązuje wpłatę do pozycji wyciągu (`wplata.wyciag_pozycja_id`) z
    pewnością `pewne` jednym UPDATE — CHECK tabeli wymaga obu pól naraz.
    Zmiana trafia do dziennika z pełnym stanem wpłaty przed i po."""
    przed = dict(conn.execute("SELECT * FROM wplata WHERE id = ?", (wplata_id,)).fetchone())
    conn.execute(
        "UPDATE wplata SET wyciag_pozycja_id = ?, pewnosc_uzgodnienia = 'pewne' WHERE id = ?",
        (pozycja_id, wplata_id),
    )
    po = dict(conn.execute("SELECT * FROM wplata WHERE id = ?", (wplata_id,)).fetchone())
    dziennik.zapisz(
        conn,
        operacja="wplata_dowiazana_do_wyciagu",
        encja="wplata",
        encja_id=wplata_id,
        dane_przed=przed,
        dane_po=po,
    )


@dataclass(frozen=True)
class WynikZatwierdzeniaPropozycji:
    """Wynik zatwierdzenia propozycji: dla `podatek`/`zus` id wpłaty
    z ewidencji `wplata` (nowej albo dowiązanej, patrz `dowiazana`), dla
    `prowizja` sam zapis klasyfikacji."""

    pozycja_id: int
    rodzaj: str
    rodzaj_wplaty: str | None
    okres: str | None
    wplata_id: int | None
    dowiazana: bool = False


def zatwierdz_propozycje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    pozycja_id: int,
    *,
    kontekst: Kontekst,
    okres: str | None = None,
    rodzaj_wplaty: str | None = None,
    data_wplaty: str | None = None,
    kwota_zdrowotnej: str | None = None,
) -> WynikZatwierdzeniaPropozycji:
    """Zatwierdza propozycję wpisu dla pozycji wyciągu. Dla rozpoznanego
    PODATKU i SKŁADKI ZDROWOTNEJ tworzy wpłatę tą samą usługą, którą woła
    `podatki wplata dodaj` (`uslugi.podatki.zapisz_wplate`); dla PROWIZJI
    zapisuje wyłącznie klasyfikację — wpisy do KPiR nie powstają z wyciągu
    (migracja 0007: „bank nigdy nie pisze do `kpir_wpis`"), a księgowanie
    prowizji pozostaje decyzją księgową właściciela.

    `kwota_zdrowotnej` jest WYMAGANA przy przelewie na rachunek składkowy ZUS
    (bez wartości domyślnej) i odmówiona dla innych rodzajów. Dla prowizji
    okres, rodzaj wpłaty i kwota muszą być puste, a data równa dacie z
    propozycji (prowizja nie tworzy wpłaty). Dla przelewu, który już jest w
    ewidencji jako wpłata ręczna, nie tworzy drugiej wpłaty: dowiązuje istniejącą.

    `okres`/`rodzaj_wplaty`/`data_wplaty` to POPRAWKI użytkownika:
    puste pole znaczy „weź z propozycji". Okres i rodzaj wpłaty nieznane
    z tytułu są odmawiane z komunikatem, nigdy nie zgadywane — program
    nie zapisze wpłaty za pusty okres, bo wpłata bez okresu w
    rozliczeniu miesiąca nie ma gdzie się wpisać."""
    from eliczydlo.bank import reguly as bank_reguly
    from eliczydlo.podatki import wplaty as podatki_wplaty
    from eliczydlo.uslugi import podatki as uslugi_podatki

    conn.row_factory = sqlite3.Row

    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = _pozycja_do_decyzji(conn, pozycja_id)
            propozycja = bank_reguly.zbadaj(cfg, wiersz, bank_reguly.reguly(conn), conn=conn)
            if propozycja is None:
                raise BankError(
                    f"Pozycja wyciągu id={pozycja_id} nie ma propozycji wpisu: "
                    "rachunek odbiorcy nie jest mikrorachunkiem podatkowym ani "
                    "rachunkiem składkowym, a tytuł nie pasuje do żadnej reguły.",
                    kod="bank.brak_propozycji",
                )

            korekta_okresu = (okres or "").strip() or None
            korekta_rodzaju = (rodzaj_wplaty or "").strip() or None
            korekta_daty = (data_wplaty or "").strip() or None
            if korekta_daty is not None:
                # Data z formularza przechodzi tą samą walidacją co `podatki wplata dodaj`,
                # także w gałęzi prowizji, która nie zapisuje wpłaty.
                korekta_daty = podatki_wplaty.parsuj_date_wplaty(korekta_daty).isoformat()
            kwota_zdrowotnej_tekst = (kwota_zdrowotnej or "").strip() or None

            wplata_id: int | None = None
            dowiazana = False
            kwota_wplaty: Decimal | None = None
            if propozycja.rodzaj == "prowizja":
                if kwota_zdrowotnej_tekst is not None or korekta_okresu is not None or korekta_rodzaju is not None:
                    raise BankError(
                        "Prowizja bankowa nie tworzy wpłaty: nie ma okresu, rodzaju wpłaty "
                        "ani kwoty składki. Zostaw te pola puste.",
                        kod="bank.propozycja_prowizja_korekta",
                    )
                if korekta_daty is not None and korekta_daty != propozycja.data_wplaty:
                    raise BankError(
                        "Prowizja bankowa nie tworzy wpłaty, więc data wpłaty nie ma znaczenia. "
                        "Zostaw pole puste.",
                        kod="bank.propozycja_prowizja_korekta",
                    )
                okres_koncowy = None
                rodzaj_wplaty_koncowy = None
                data_koncowa = propozycja.data_wplaty
            else:
                if propozycja.rodzaj == "zus":
                    rodzaj_wplaty_koncowy = _rodzaj_zus(cfg, korekta_rodzaju)
                    kwota_wplaty = _kwota_skladki(kwota_zdrowotnej_tekst, propozycja.kwota)
                else:
                    if kwota_zdrowotnej_tekst is not None:
                        raise BankError(
                            "Kwota składki zdrowotnej dotyczy wyłącznie przelewu na rachunek "
                            "składkowy ZUS. Zostaw pole puste.",
                            kod="bank.kwota_zdrowotnej_niepotrzebna",
                        )
                    rodzaj_wplaty_koncowy = korekta_rodzaju or propozycja.rodzaj_wplaty
                    dozwolone = bank_reguly.rodzaje_podatku_dla_formy(cfg.forma_prawna)
                    if rodzaj_wplaty_koncowy not in dozwolone:
                        raise BankError(
                            "Rodzaj wpłaty podatku nie da się odczytać z tytułu przelewu albo nie pasuje do formy "
                            "podmiotu. Podaj go przy zatwierdzeniu — dopuszczalne: "
                            f"{', '.join(dozwolone)}.",
                            kod="bank.propozycja_rodzaj_wplaty",
                        )
                    kwota_wplaty = propozycja.kwota
                okres_koncowy = korekta_okresu or propozycja.okres
                if not okres_koncowy:
                    raise BankError(
                        "Okres wpłaty nie da się odczytać z tytułu przelewu. "
                        "Podaj go przy zatwierdzeniu (RRRR-MM) — wpłata za pusty "
                        "okres nie ma w ewidencji wpłat gdzie się wpisać.",
                        kod="bank.propozycja_brak_okresu",
                    )
                data_koncowa = korekta_daty or propozycja.data_wplaty
                daty = {propozycja.data_wplaty, data_koncowa}
                if wiersz["data_ksiegowania"]:
                    daty.add(str(wiersz["data_ksiegowania"]))
                istniejaca = _wplata_do_dowiazania(
                    conn,
                    rodzaj=rodzaj_wplaty_koncowy,
                    okres=okres_koncowy,
                    kwota=kwota_wplaty,
                    daty=daty,
                )
                if istniejaca is not None:
                    wplata_id = istniejaca
                    dowiazana = True
                else:
                    uwagi = f"propozycja bankowa — pozycja wyciągu #{pozycja_id}: {propozycja.opis}"
                    if propozycja.rodzaj == "zus":
                        uwagi += f"; przelew {propozycja.kwota} zł, {rodzaj_wplaty_koncowy} {kwota_wplaty} zł"
                    if rodzaj_wplaty_koncowy == "skladki_zus_platnika":
                        # Składki płatnika zapisuje ta sama usługa co ekran DRA: wpłata z okresem DRA, rejestrem
                        # składek i, gdzie zasady tego wymagają, dekretem (spółka) albo kol. 15 (JDG).
                        from eliczydlo.uslugi import place as uslugi_place

                        wplata_id = uslugi_place.zaplac_skladki_platnika(
                            cfg,
                            conn,
                            kontekst=kontekst,
                            okres=okres_koncowy,
                            data_tekst=data_koncowa,
                            kwota_tekst=str(kwota_wplaty),
                            uwagi=uwagi,
                        ).wplata_id
                    else:
                        wplata_id = uslugi_podatki.zapisz_wplate(
                            cfg,
                            conn,
                            kontekst=kontekst,
                            rodzaj=rodzaj_wplaty_koncowy,
                            data_tekst=data_koncowa,
                            okres=okres_koncowy,
                            kwota_tekst=str(kwota_wplaty),
                            uwagi=uwagi,
                        )
                _powiaz_wplate(conn, wplata_id, pozycja_id)

            bank_reguly.zapisz_decyzje(
                conn,
                pozycja_id,
                decyzja="zatwierdzona",
                rodzaj=propozycja.rodzaj,
                rodzaj_wplaty=rodzaj_wplaty_koncowy,
                okres=okres_koncowy,
                data_wplaty=data_koncowa,
                wplata_id=wplata_id,
                wplata_utworzona=wplata_id is not None and not dowiazana,
            )
            dziennik.zapisz(
                conn,
                operacja="bank_propozycja_zatwierdzona",
                encja="wyciag_pozycja",
                encja_id=pozycja_id,
                dane_po={
                    "rodzaj": propozycja.rodzaj,
                    "rodzaj_wplaty": rodzaj_wplaty_koncowy,
                    "okres": okres_koncowy,
                    "kwota_przelewu": str(propozycja.kwota),
                    "kwota_wplaty": str(kwota_wplaty) if kwota_wplaty is not None else None,
                    "wplata_id": wplata_id,
                    "dowiazana": dowiazana,
                },
            )
            return WynikZatwierdzeniaPropozycji(
                pozycja_id=pozycja_id,
                rodzaj=propozycja.rodzaj,
                rodzaj_wplaty=rodzaj_wplaty_koncowy,
                okres=okres_koncowy,
                wplata_id=wplata_id,
                dowiazana=dowiazana,
            )


def odrzuc_propozycje(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> None:
    """Odrzuca propozycję dla pozycji wyciągu — pozycja nie wraca na listę
    propozycji, dopóki decyzja istnieje (wzorzec migracji 0031: „nic nie rób"
    nie jest równoznaczne z decyzją). Cofa ją `cofnij_decyzje_propozycji`. Odrzucić
    można tylko ISTNIEJĄCĄ propozycję: pozycja z fakturą albo bez propozycji nie
    ma czego odrzucać, a jej zablokowanie zamknęłoby ją przed dopasowaniem. Dziennik
    zapisuje opis pozycji, żeby po fakcie dało się stwierdzić, CO odrzucono."""
    from eliczydlo.bank import reguly as bank_reguly

    conn.row_factory = sqlite3.Row
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = _pozycja_do_decyzji(conn, pozycja_id)
            if bank_reguly.zbadaj(cfg, wiersz, bank_reguly.reguly(conn), conn=conn) is None:
                raise BankError(
                    f"Pozycja wyciągu id={pozycja_id} nie ma propozycji wpisu do odrzucenia.",
                    kod="bank.brak_propozycji",
                )
            bank_reguly.zapisz_decyzje(
                conn,
                pozycja_id,
                decyzja="odrzucona",
                rodzaj=None,
                rodzaj_wplaty=None,
                okres=None,
                data_wplaty=None,
                wplata_id=None,
                wplata_utworzona=False,
            )
            dziennik.zapisz(
                conn,
                operacja="bank_propozycja_odrzucona",
                encja="wyciag_pozycja",
                encja_id=pozycja_id,
                dane_po={"opis": wiersz["opis"]},
            )


@dataclass(frozen=True)
class DecyzjaPropozycji:
    """Rozstrzygnięta propozycja wpisu (`bank_propozycja_decyzja`) razem z
    pozycją wyciągu, do pokazania na ekranie i do cofnięcia."""

    pozycja_id: int
    data: str  # data waluty pozycji, 'YYYY-MM-DD'
    kwota: Decimal  # kwota wypływu, dodatnia
    opis: str
    decyzja: str  # 'zatwierdzona' albo 'odrzucona'
    rodzaj: str | None
    rodzaj_wplaty: str | None
    okres: str | None
    wplata_id: int | None
    wplata_utworzona: bool


def decyzje_propozycji(conn: sqlite3.Connection, *, okres: str | None = None) -> tuple[DecyzjaPropozycji, ...]:
    """Rozstrzygnięte propozycje wpisów pozycji danego miesiąca (`okres`,
    'RRRR-MM'; bez `okres` wszystkie). Czysty odczyt: ekran i cofnięcie czytają
    tę samą listę."""
    conn.row_factory = sqlite3.Row
    sql = (
        "SELECT d.pozycja_id, p.data_waluty, p.kwota, p.opis, d.decyzja, d.rodzaj, "
        "d.rodzaj_wplaty, d.okres, d.wplata_id, d.wplata_utworzona "
        "FROM bank_propozycja_decyzja d JOIN wyciag_pozycja p ON p.id = d.pozycja_id"
    )
    parametry: tuple[object, ...] = ()
    if okres is not None:
        sql += " WHERE substr(p.data_waluty, 1, 7) = ?"
        parametry = (okres,)
    sql += " ORDER BY p.data_waluty, p.id"
    return tuple(
        DecyzjaPropozycji(
            pozycja_id=int(r["pozycja_id"]),
            data=str(r["data_waluty"]),
            kwota=-Decimal(str(r["kwota"])),
            opis=str(r["opis"] or ""),
            decyzja=str(r["decyzja"]),
            rodzaj=r["rodzaj"],
            rodzaj_wplaty=r["rodzaj_wplaty"],
            okres=r["okres"],
            wplata_id=None if r["wplata_id"] is None else int(r["wplata_id"]),
            wplata_utworzona=bool(r["wplata_utworzona"]),
        )
        for r in conn.execute(sql, parametry).fetchall()
    )


def cofnij_decyzje_propozycji(
    cfg: Konfiguracja, conn: sqlite3.Connection, pozycja_id: int, *, kontekst: Kontekst
) -> None:
    """Cofa decyzję o propozycji wpisu dla pozycji wyciągu. Pozycja wraca do
    nierozliczonych i znowu pokazuje się na liście propozycji.

    Wpłatę UTWORZONĄ przez zatwierdzenie usuwa ta sama usługa co `podatki
    wplata usun` (z wpisem w dzienniku). Wpłatę tylko DOWIĄZANĄ, wpisaną
    wcześniej ręcznie, odpina od pozycji i zostawia. Decyzja znika przed wpłatą,
    bo wiersz decyzji trzyma klucz obcy na wpłatę. Wszystko w jednej transakcji:
    cofnięcie udaje się w całości albo wcale.

    Odrzucenie cofa się tak samo, bez wpłaty: znika wiersz decyzji."""
    from eliczydlo.bank import reguly as bank_reguly
    from eliczydlo.uslugi import podatki as uslugi_podatki

    conn.row_factory = sqlite3.Row
    with operacja(conn, kontekst):
        with transakcja(conn):
            decyzja = bank_reguly.decyzja_pozycji(conn, pozycja_id)
            if decyzja is None:
                raise BankError(
                    f"Pozycja wyciągu id={pozycja_id} nie ma decyzji o propozycji do cofnięcia.",
                    kod="bank.brak_decyzji",
                )
            przed = dict(decyzja)
            conn.execute("DELETE FROM bank_propozycja_decyzja WHERE id = ?", (decyzja["id"],))
            if decyzja["wplata_id"] is not None:
                wplata_id = int(decyzja["wplata_id"])
                if decyzja["wplata_utworzona"]:
                    uslugi_podatki.usun_wplate(cfg, conn, wplata_id, kontekst=kontekst)
                else:
                    _odepnij_wplate(conn, wplata_id)
            dziennik.zapisz(
                conn,
                operacja="bank_propozycja_cofnieta",
                encja="wyciag_pozycja",
                encja_id=pozycja_id,
                dane_przed=przed,
            )


def _odepnij_wplate(conn: sqlite3.Connection, wplata_id: int) -> None:
    """Odpina wpłatę wpisaną ręcznie od pozycji wyciągu. Wpłaty nie usuwa:
    była tu przed decyzją. Stan sprzed i po idzie do dziennika. Ustawienie
    NULL-i obu pól zgadza się z CHECK tabeli `wplata` i z tym, jak wpłata była
    wpisana przed dowiązaniem (dowiązanie bierze tylko wpłaty bez pozycji)."""
    przed = dict(conn.execute("SELECT * FROM wplata WHERE id = ?", (wplata_id,)).fetchone())
    conn.execute(
        "UPDATE wplata SET wyciag_pozycja_id = NULL, pewnosc_uzgodnienia = NULL WHERE id = ?",
        (wplata_id,),
    )
    po = dict(conn.execute("SELECT * FROM wplata WHERE id = ?", (wplata_id,)).fetchone())
    dziennik.zapisz(
        conn,
        operacja="wplata_odpieta_od_wyciagu",
        encja="wplata",
        encja_id=wplata_id,
        dane_przed=przed,
        dane_po=po,
    )


def rozstrzygnij_rozjazd_salda(
    conn: sqlite3.Connection, wyciag_id: int, *, uzasadnienie: str, kontekst: Kontekst
) -> None:
    """Rozstrzyga AKTUALNY rozjazd łańcucha sald wyciągu `wyciag_id` (para
    wyciąg + poprzednik, jak pokazuje `bank.salda.rozjazdy`). Program niczego
    nie przepina: zapisuje decyzję użytkownika z uzasadnieniem (migracja 0060).
    Odmawia, gdy wyciąg nie ma w tej chwili nierozstrzygniętego rozjazdu —
    wtedy nie ma czego rozstrzygać, a zapis byłby pustą decyzją."""
    from eliczydlo.bank import salda as bank_salda

    tekst = (uzasadnienie or "").strip()
    if not tekst:
        raise BankError(
            "Rozstrzygnięcie rozjazdu wymaga uzasadnienia — napisz, dlaczego salda się różnią.",
            kod="bank.rozjazd_bez_uzasadnienia",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            rozjazd = next((r for r in bank_salda.rozjazdy(conn) if r.wyciag_id == wyciag_id), None)
            if rozjazd is None:
                raise BankError(
                    f"Wyciąg id={wyciag_id} nie ma aktualnego rozjazdu sald — nic do rozstrzygnięcia.",
                    kod="bank.rozjazd_nieaktualny",
                )
            conn.execute(
                "INSERT INTO bank_rozjazd_decyzja (wyciag_id, poprzedni_wyciag_id, uzasadnienie) VALUES (?, ?, ?)",
                (rozjazd.wyciag_id, rozjazd.poprzedni_wyciag_id, tekst),
            )
            dziennik.zapisz(
                conn,
                operacja="bank_rozjazd_rozstrzygniety",
                encja="bank_wyciag",
                encja_id=wyciag_id,
                dane_po={
                    "poprzedni_wyciag_id": rozjazd.poprzedni_wyciag_id,
                    "roznica": str(rozjazd.roznica),
                    "uzasadnienie": tekst,
                },
            )
