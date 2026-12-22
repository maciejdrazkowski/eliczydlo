"""Rejestr kontroli i postępowań podatkowych wpisywany przez człowieka (art. 81b Ordynacji).

Program nie wie, że urząd prowadzi kontrolę, więc wpis robi człowiek: organ, podatek,
okresy, data wszczęcia, (po zakończeniu) data zakończenia i (dla art. 119g) data doręczenia
zawiadomienia. Każdy wpis, zakończenie i doręczenie trafiają do dziennika zdarzeń. Blokadę
korekty liczy `podatki.postepowania`, a ta usługa tylko przyjmuje i odmawia zapisu.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.uslugi.wejscie import operacja

ENCJA = "postepowanie_podatkowe"

_OKRES = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")


def _data(tekst: str, nazwa_pola: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except (ValueError, AttributeError):
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest poprawną datą dla pola „{nazwa_pola}”, wpisz jako "
            "RRRR-MM-DD, np. 2027-03-01.",
            kod="postepowanie.zla_data",
        )


def _okres(tekst: str, nazwa_pola: str) -> str:
    klucz = tekst.strip()
    if not _OKRES.fullmatch(klucz):
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest okresem dla pola „{nazwa_pola}”, wpisz jako RRRR-MM, "
            "np. 2026-09.",
            kod="postepowanie.zly_okres",
        )
    return klucz


def lista(conn: sqlite3.Connection) -> list[podatki_postepowania.Wpis]:
    """Wszystkie wpisy, od najstarszego."""
    return podatki_postepowania.lista(conn)


def dodaj(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    rodzaj: str,
    organ: str,
    podatek: str,
    okres_od: str,
    okres_do: str,
    data_wszczecia: str,
) -> int:
    """Wpisuje kontrolę albo postępowanie i zwraca jego id. Odmowa przychodzi przed zapisem."""
    if rodzaj not in podatki_postepowania.RODZAJE:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj „{rodzaj}”. Dozwolone: {', '.join(podatki_postepowania.RODZAJE)}.",
            kod="postepowanie.zly_rodzaj",
        )
    if not organ.strip():
        raise NieprawidloweDaneError(
            "Podaj organ prowadzący kontrolę albo postępowanie, np. nazwę urzędu skarbowego.",
            kod="postepowanie.brak_organu",
        )
    if podatek not in podatki_postepowania.PODATKI:
        raise NieprawidloweDaneError(
            f"Nieznany podatek „{podatek}”. Dozwolone: {', '.join(podatki_postepowania.PODATKI)}.",
            kod="postepowanie.zly_podatek",
        )
    od = _okres(okres_od, "Okres od")
    do = _okres(okres_do, "Okres do")
    if do < od:
        raise NieprawidloweDaneError(
            f"Okres do {do} jest przed okresem od {od}.", kod="postepowanie.okres_odwrotny"
        )
    wszczecie = _data(data_wszczecia, "Data wszczęcia")
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = wymagany_lastrowid(
            conn.execute(
                "INSERT INTO postepowanie_podatkowe "
                "(rodzaj, organ, podatek, okres_od, okres_do, data_wszczecia) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (rodzaj, organ.strip(), podatek, od, do, wszczecie.isoformat()),
            )
        )
        dziennik.zapisz(
            conn,
            operacja="postepowanie_dodane",
            encja=ENCJA,
            encja_id=id_nowy,
            dane_po={
                "rodzaj": rodzaj,
                "organ": organ.strip(),
                "podatek": podatek,
                "okres_od": od,
                "okres_do": do,
                "data_wszczecia": wszczecie.isoformat(),
            },
        )
    return id_nowy


def zakoncz(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    wpis_id: int,
    data_zakonczenia: str,
    decyzja: bool,
) -> None:
    """Zapisuje koniec kontroli albo postępowania. `decyzja` znaczy, że postępowanie
    zakończyła decyzja określająca zobowiązanie (art. 81b § 1 pkt 2 lit. b)."""
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT rodzaj, data_wszczecia, data_zakonczenia FROM postepowanie_podatkowe WHERE id = ?",
            (wpis_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma kontroli ani postępowania nr {wpis_id}.", kod="postepowanie.brak_wpisu"
            )
        if wiersz[2] is not None:
            raise NieprawidloweDaneError(
                f"Wpis nr {wpis_id} ma już datę zakończenia {wiersz[2]}.",
                kod="postepowanie.juz_zakonczony",
            )
        koniec = _data(data_zakonczenia, "Data zakończenia")
        if koniec < date.fromisoformat(wiersz[1]):
            raise NieprawidloweDaneError(
                f"Zakończenie {koniec.isoformat()} jest przed wszczęciem {wiersz[1]}.",
                kod="postepowanie.zakonczenie_przed_wszczeciem",
            )
        if decyzja and wiersz[0] not in podatki_postepowania.RODZAJE_POSTEPOWANIA:
            raise NieprawidloweDaneError(
                "Decyzja określająca zobowiązanie kończy postępowanie, a nie kontrolę. "
                "Dla kontroli zakończenie bez decyzji.",
                kod="postepowanie.decyzja_tylko_w_postepowaniu",
            )
        conn.execute(
            "UPDATE postepowanie_podatkowe SET data_zakonczenia = ?, decyzja = ? WHERE id = ?",
            (koniec.isoformat(), int(decyzja), wpis_id),
        )
        dziennik.zapisz(
            conn,
            operacja="postepowanie_zakonczone",
            encja=ENCJA,
            encja_id=wpis_id,
            dane_przed={"data_zakonczenia": None},
            dane_po={"data_zakonczenia": koniec.isoformat(), "decyzja": int(decyzja)},
        )


def anuluj_zakonczenie(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    wpis_id: int,
    powod: str,
) -> None:
    """Cofa zakończenie wpisu, np. omyłkowo zaznaczoną decyzję przy umorzonym postępowaniu albo zły dzień.
    Wpis znów trwa, więc blokada korekty wraca do stanu sprzed zakończenia, a zakończenie trzeba wpisać
    od nowa. Powód idzie do dziennika razem ze stanem sprzed anulowania."""
    powod_n = powod.strip()
    if not powod_n:
        raise NieprawidloweDaneError(
            "Podaj powód anulowania zakończenia, np. „zaznaczona decyzja, a postępowanie umorzono”.",
            kod="postepowanie.brak_powodu",
        )
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT data_zakonczenia, decyzja FROM postepowanie_podatkowe WHERE id = ?",
            (wpis_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma kontroli ani postępowania nr {wpis_id}.", kod="postepowanie.brak_wpisu"
            )
        if wiersz[0] is None:
            raise NieprawidloweDaneError(
                f"Wpis nr {wpis_id} nie ma zakończenia, więc nie ma czego anulować.",
                kod="postepowanie.nie_zakonczony",
            )
        conn.execute(
            "UPDATE postepowanie_podatkowe SET data_zakonczenia = NULL, decyzja = 0 WHERE id = ?",
            (wpis_id,),
        )
        dziennik.zapisz(
            conn,
            operacja="postepowanie_zakonczenie_anulowane",
            encja=ENCJA,
            encja_id=wpis_id,
            dane_przed={"data_zakonczenia": wiersz[0], "decyzja": int(wiersz[1])},
            dane_po={"data_zakonczenia": None, "decyzja": 0, "powod": powod_n},
        )


def zapisz_doreczenie(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    wpis_id: int,
    data_doreczenia: str,
) -> None:
    """Wpisuje datę doręczenia zawiadomienia z art. 200 § 3 Ordynacji dla postępowania z art. 119g.
    Od niej liczy się 14-dniowy termin korekty (art. 81b § 1a). Data zapisuje się raz: termin
    nie może się przesuwać przez poprawianie wpisu, a każdy zapis trafia do dziennika."""
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT rodzaj, data_wszczecia, data_zakonczenia, data_doreczenia_zawiadomienia "
            "FROM postepowanie_podatkowe WHERE id = ?",
            (wpis_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma kontroli ani postępowania nr {wpis_id}.", kod="postepowanie.brak_wpisu"
            )
        if wiersz[0] != "postepowanie_119g":
            raise NieprawidloweDaneError(
                "Data doręczenia zawiadomienia z art. 200 § 3 dotyczy tylko postępowania "
                "z art. 119g.",
                kod="postepowanie.doreczenie_tylko_119g",
            )
        if wiersz[3] is not None:
            raise NieprawidloweDaneError(
                f"Wpis nr {wpis_id} ma już datę doręczenia {wiersz[3]}, a termin liczy się od niej.",
                kod="postepowanie.doreczenie_juz_jest",
            )
        doreczenie = _data(data_doreczenia, "Data doręczenia zawiadomienia")
        if doreczenie < date.fromisoformat(wiersz[1]):
            raise NieprawidloweDaneError(
                f"Doręczenie {doreczenie.isoformat()} jest przed wszczęciem {wiersz[1]}.",
                kod="postepowanie.doreczenie_przed_wszczeciem",
            )
        if wiersz[2] is not None and doreczenie > date.fromisoformat(wiersz[2]):
            raise NieprawidloweDaneError(
                f"Doręczenie {doreczenie.isoformat()} jest po zakończeniu {wiersz[2]}.",
                kod="postepowanie.doreczenie_po_zakonczeniu",
            )
        conn.execute(
            "UPDATE postepowanie_podatkowe SET data_doreczenia_zawiadomienia = ? WHERE id = ?",
            (doreczenie.isoformat(), wpis_id),
        )
        dziennik.zapisz(
            conn,
            operacja="postepowanie_doreczenie",
            encja=ENCJA,
            encja_id=wpis_id,
            dane_przed={"data_doreczenia_zawiadomienia": None},
            dane_po={"data_doreczenia_zawiadomienia": doreczenie.isoformat()},
        )
