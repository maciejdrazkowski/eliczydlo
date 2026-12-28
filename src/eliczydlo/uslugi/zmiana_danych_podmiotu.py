"""Zmiana danych podmiotu bez ksiąg handlowych: data zdarzenia i termin.

Człowiek podaje datę zmiany danych. Data trafia do dziennika zdarzeń podmiotu, wzorem
potwierdzenia zer w JPK_KR_PD. Termin liczy `terminy`, a `uslugi.skrzynka.terminy_podmiotu`
dokłada go do terminów nieprzesuwanych: art. 12 Ordynacji podatkowej dotyczy terminów
podatkowych, a zgłoszenia zmiany danych nie przesuwa się na dzień roboczy.

Dokument zależy od formy. JDG zgłasza zmianę wnioskiem o zmianę wpisu w CEIDG, który
aktualizuje też dane zgłoszenia NIP, więc jedna zmiana daje jeden termin i nie ma osobnego
zgłoszenia NIP-8. Spółka cywilna nie ma wpisu w CEIDG: zgłasza zmianę zgłoszeniem NIP-2
w tym samym terminie (od 1.11.2028 przejdzie do CEIDG, co trzeba wtedy zmienić).

Liczba dni i jej podstawa są w rejestrze reguł (`podatki.rejestr_regul`), nie w tym module.
Spółka z o.o. tej drogi nie ma: jej zmiany idą do KRS.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.wejscie import operacja

OPERACJA = "podmiot.zmiana_danych"
ENCJA = "zmiana_danych_podmiotu"

#: Opis terminu w skrzynce; liczba dni idzie z reguły `ZMIANA_DANYCH_CEIDG_TERMIN_DNI`.
_OPIS_ZGLOSZENIA = "Wniosek o zmianę wpisu w CEIDG (aktualizuje też dane zgłoszenia NIP)"
#: Spółka cywilna nie ma wpisu w CEIDG, tylko zgłoszenie NIP-2 z tym samym terminem 7 dni.
_OPIS_NIP2 = (
    "Zgłoszenie NIP-2 (art. 9 ust. 1 ustawy o zasadach ewidencji i identyfikacji podatników i płatników)"
)


def _dzis() -> date:
    """Dzień z zegara, osobno, żeby test mógł podać inny dzień zdania o skutku."""
    return date.today()


def zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    data_zmiany: date,
    *,
    kontekst: Kontekst,
    dzisiaj: date | None = None,
) -> str:
    """Wpisuje w dzienniku datę zmiany danych podmiotu bez ksiąg handlowych (JDG i spółka cywilna).
    Ta sama data druga raz to odmowa.

    Zwraca zdanie o skutku: termin zgłoszenia, a gdy już minął (względem `dzisiaj`, domyślnie z zegara),
    mówi to wprost i nie obiecuje wpisu w skrzynce. Okno, strona i CLI wypisują tę samą treść."""
    if prowadzi_ksiegi_handlowe(cfg):
        raise KsiegiError(
            "Zmiana danych w CEIDG i NIP-8 dotyczy JDG. Spółka zgłasza zmiany do KRS.",
            kod="podmiot.zmiana_danych_tylko_jdg",
        )
    forma = cfg.forma_prawna
    with operacja(conn, kontekst), transakcja(conn):
        if any(data == data_zmiany for data, _ in _zmiany(conn)):
            raise NieprawidloweDaneError(
                f"Zmiana z dnia {data_zmiany:%d.%m.%Y} jest już wpisana w dzienniku.",
                kod="podmiot.zmiana_danych_juz_wpisana",
            )
        # Forma w śladzie: opis terminu w skrzynce ma wskazywać dokument tej formy, a dziennik zostaje czytelny bez configu.
        dziennik.zapisz(
            conn,
            OPERACJA,
            ENCJA,
            dane_po={"data_zmiany": data_zmiany.isoformat(), "forma_prawna": forma},
        )
    return _zdanie_po_zapisie(data_zmiany, forma, _dzis() if dzisiaj is None else dzisiaj)


def terminy(conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Terminy wniosków po wpisanych zmianach, w formie dla `terminy_jednorazowe_nieprzesuwane`."""
    wynik: list[tuple[date, str]] = []
    for data_zmiany, forma in _zmiany(conn):
        dni = int(rejestr_regul.wartosc(rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI, data_zmiany))
        wynik.append(
            (
                data_zmiany + timedelta(days=dni),
                f"{_opis_dokumentu(forma)} po zmianie danych z {data_zmiany:%d.%m.%Y} ({dni} dni od zmiany)",
            )
        )
    return wynik


def _termin(data_zmiany: date) -> date:
    return data_zmiany + timedelta(days=int(rejestr_regul.wartosc(rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI, data_zmiany)))


def _opis_dokumentu(forma: str | None) -> str:
    """Brak formy w starym wpisie dziennika zostaje przy opisie CEIDG, jak przed tym polem."""
    return _OPIS_NIP2 if forma == "sp_cywilna" else _OPIS_ZGLOSZENIA


def _dokument_do_zlozenia(forma: str | None) -> str:
    return "zgłoszenie NIP-2" if forma == "sp_cywilna" else "wniosek o zmianę wpisu w CEIDG"


def _zdanie_po_zapisie(data_zmiany: date, forma: str | None, dzisiaj: date) -> str:
    termin = _termin(data_zmiany)
    if termin < dzisiaj:
        return (
            f"Wpisano zmianę z {data_zmiany:%d.%m.%Y}. Termin minął {termin:%d.%m.%Y}, "
            f"złóż {_dokument_do_zlozenia(forma)} teraz."
        )
    return f"Termin {termin:%d.%m.%Y} jest w skrzynce pracy i na pulpicie."


def _zmiany(conn: sqlite3.Connection) -> list[tuple[date, str | None]]:
    """Data i forma prawna z każdego wpisu zmiany. Forma jest `None` w wpisach sprzed tego pola."""
    wynik: list[tuple[date, str | None]] = []
    for wpis in dziennik.wpisy(conn, encja=ENCJA):
        if wpis["operacja"] != OPERACJA:
            continue
        dane = _dane_po(wpis)
        wynik.append((date.fromisoformat(dane["data_zmiany"]), dane.get("forma_prawna")))
    return wynik


def _dane_po(wpis: sqlite3.Row) -> dict[str, str]:
    dane: dict[str, str] = json.loads(wpis["dane_po"])
    return dane


@dataclass(frozen=True)
class KartaZmiany:
    """Napisy karty zmiany danych dla formy podmiotu. Okno i strona biorą je stąd, więc spółka cywilna nie czyta o CEIDG."""

    #: Nagłówek karty i tytuł zadania w oknie.
    tytul: str
    #: Objaśnienie pod formularzem: dokument, termin i to, co program pokaże po zapisie.
    objasnienie: str
    #: Nazwa operacji w powodzie wpisu w dzienniku.
    nazwa_operacji: str


def karta(cfg: Konfiguracja, dzisiaj: date | None = None) -> KartaZmiany:
    """Karta dla formy z configu. Bez pola formy zostaje opis CEIDG, jak przed tym polem: stary config go nie ma."""
    dni = rejestr_regul.liczba_tekst(
        rejestr_regul.ZMIANA_DANYCH_CEIDG_TERMIN_DNI, _dzis() if dzisiaj is None else dzisiaj
    )
    # Formę czytamy z surowego configu, jak `prowadzi_ksiegi_handlowe`: `cfg.forma_prawna` odmawia na starych configach.
    if cfg.dane_surowe.get("firma", {}).get("forma_prawna") == "sp_cywilna":
        return KartaZmiany(
            tytul="Zmiana danych w NIP-2",
            objasnienie=(
                f"Zmianę danych trzeba zgłosić NIP-2 w ciągu {dni} dni od zmiany (art. 9 ust. 1 ustawy o zasadach "
                "ewidencji i identyfikacji podatników i płatników). Wpisz dzień zmiany: program pokaże termin w skrzynce pracy."
            ),
            nazwa_operacji="zmiana danych w NIP-2",
        )
    return KartaZmiany(
        tytul="Zmiana danych w CEIDG i NIP-8",
        objasnienie=(
            f"Zmianę danych (także rachunku firmowego) zgłasza się wnioskiem o zmianę wpisu w CEIDG w ciągu {dni} dni "
            "od zmiany; ten wniosek aktualizuje też dane zgłoszenia NIP. Wpisz dzień zmiany: program pokaże termin "
            "w skrzynce pracy."
        ),
        nazwa_operacji="zmiana danych w CEIDG i NIP-8",
    )
