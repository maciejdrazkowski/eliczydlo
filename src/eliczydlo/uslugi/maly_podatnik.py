"""Warstwa usług statusu małego podatnika: jedyna brama do potwierdzania kursu euro.

Kurs na rok R to kurs NBP ogłoszony na pierwszy dzień roboczy października roku R-1
(`podatki.maly_podatnik.dzien_kursu`). Pobiera go to polecenie człowieka, nie liczenie
podatku. Zapis idzie przez `uslugi.wejscie.operacja`, więc trafia do dziennika zdarzeń z
kontekstem i sprawdzeniem podmiotu, tak samo jak potwierdzenie stawki CIT.
"""

from __future__ import annotations

import sqlite3

import httpx

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kursy import nbp
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki.maly_podatnik import KursMalego
from eliczydlo.uslugi.wejscie import operacja


def potwierdz_kurs(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    client: httpx.Client | None = None,
) -> KursMalego:
    """Pobiera kurs NBP z dnia wskazanego przepisem dla roku `rok` i zapisuje go jako
    potwierdzony. Brak kursu (sieć, dzień jeszcze nieogłoszony) odmawia i nic nie zapisuje,
    więc status małego podatnika nie opiera się na kursie, którego nie ma."""
    dzien = podatki_maly.dzien_kursu(rok)
    # Sieć przed zapisem: transakcja nie trzyma blokady bazy przez czas odpowiedzi NBP.
    wynik = nbp.kurs_dnia("EUR", dzien, client=client)
    if wynik.blad is not None or wynik.kurs is None:
        raise PodatkiError(
            wynik.blad or "NBP nie podał kursu.",
            kod="podatki.maly_podatnik_brak_kursu_nbp",
        )
    assert wynik.tabela is not None
    assert wynik.data_publikacji is not None
    with operacja(conn, kontekst):
        return podatki_maly.zapisz_kurs(
            conn,
            rok=rok,
            kurs=wynik.kurs,
            tabela=wynik.tabela,
            data_publikacji=wynik.data_publikacji,
        )


def kurs_potwierdzony(conn: sqlite3.Connection, *, rok: int) -> KursMalego | None:
    """Ostatni potwierdzony kurs roku `rok` albo `None`. Czysty odczyt."""
    return podatki_maly.kurs_potwierdzony(conn, rok)


def potwierdz_zerowa_sprzedaz(conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int) -> None:
    """Zapisuje, że sprzedaż VAT za `rok` była zerowa, gdy podatnik nie ma za ten rok żadnej ewidencji.

    Odmawia, gdy za `rok` jest jakikolwiek wpis sprzedaży (rejestr sprzedaży albo raport kasy): wtedy liczy się
    ewidencja, a zero potwierdzone ręką by ją przesłaniało. Odmawia też, gdy potwierdzenie już jest. Wszystko w jednej
    transakcji z dziennikiem."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            if podatki_maly.ewidencja_sprzedazy_roku(conn, rok):
                obrot = podatki_maly.obrot_sprzedazy_vat_roku(conn, rok)
                raise PodatkiError(
                    f"Za {rok} r. są wpisy sprzedaży VAT (rejestr sprzedaży albo raport kasy), więc zerowa sprzedaż "
                    f"nie jest potrzebna. Liczy się ewidencja: sprzedaż za {rok} r. wynosi {formatuj_kwote(obrot)} zł.",
                    kod="podatki.zerowa_sprzedaz_ewidencja",
                )
            if podatki_maly.zerowa_sprzedaz_potwierdzona(conn, rok):
                raise PodatkiError(
                    f"Zerowa sprzedaż VAT za {rok} r. jest już potwierdzona.",
                    kod="podatki.zerowa_sprzedaz_potwierdzona",
                )
            kursor = conn.execute("INSERT INTO zerowa_sprzedaz_vat (rok) VALUES (?)", (rok,))
            core_dziennik.zapisz(
                conn,
                operacja="zerowa_sprzedaz_vat_potwierdzona",
                encja="zerowa_sprzedaz_vat",
                encja_id=kursor.lastrowid,
                dane_po={"rok": rok},
            )


def cofnij_zerowa_sprzedaz(conn: sqlite3.Connection, *, kontekst: Kontekst, rok: int) -> None:
    """Cofa potwierdzenie zerowej sprzedaży za `rok`. Po cofnięciu za ten rok znowu liczy się tylko ewidencja.
    Odmawia, gdy potwierdzenia nie ma. Ślad idzie do dziennika razem z tym, co cofnięto."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = conn.execute("SELECT id FROM zerowa_sprzedaz_vat WHERE rok = ?", (rok,)).fetchone()
            if wiersz is None:
                raise PodatkiError(
                    f"Nie ma potwierdzenia zerowej sprzedaży VAT za {rok} r.",
                    kod="podatki.zerowa_sprzedaz_brak",
                )
            conn.execute("DELETE FROM zerowa_sprzedaz_vat WHERE id = ?", (wiersz[0],))
            core_dziennik.zapisz(
                conn,
                operacja="zerowa_sprzedaz_vat_cofnieta",
                encja="zerowa_sprzedaz_vat",
                encja_id=wiersz[0],
                dane_przed={"rok": rok},
            )


def zdanie_kursu(kurs: KursMalego | None, rok: int) -> str:
    """Odczyt kursu zdaniem: ta sama treść w oknie i na stronie. Brak wpisu to zdanie, a nie zero."""
    if kurs is None:
        return f"Nie ma potwierdzonego kursu euro za {rok} r."
    return (
        f"Kurs euro na {kurs.rok} r.: {kurs.kurs} zł (tabela {kurs.tabela}, "
        f"dzień kursu {kurs.dzien_kursu.isoformat()})."
    )
