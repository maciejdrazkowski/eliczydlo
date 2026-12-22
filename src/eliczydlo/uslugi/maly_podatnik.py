"""Warstwa usług statusu małego podatnika: jedyna brama do potwierdzania kursu euro.

Kurs na rok R to kurs NBP ogłoszony na pierwszy dzień roboczy października roku R-1
(`podatki.maly_podatnik.dzien_kursu`). Pobiera go to polecenie człowieka, nie liczenie
podatku. Zapis idzie przez `uslugi.wejscie.operacja`, więc trafia do dziennika zdarzeń z
kontekstem i sprawdzeniem podmiotu, tak samo jak potwierdzenie stawki CIT.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal

import httpx

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.kursy import nbp
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki.maly_podatnik import KursMalego
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.uslugi.zaliczki_sposob import kwota_z_tekstu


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


def zapisz_przychod(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    kwota: str | None,
) -> Decimal:
    """Przychód roku `rok` (wraz z należnym VAT) wpisany przez człowieka, gdy program nie zna go z ewidencji.

    Kwota przychodzi tekstem z okna, strony albo wiersza poleceń. Pusta to brak wpisu, a nie zero: bez kwoty
    nic się nie zapisuje. Ujemna, nieczytelna i za rok z ewidencją odmawia w domenie, przed zapisem."""
    wartosc = kwota_z_tekstu(kwota)
    if wartosc is None:
        raise NieprawidloweDaneError(
            f"Podaj przychód za {rok} r. kwotą wraz z należnym VAT. Bez kwoty nic nie zostało zapisane.",
            kod="podatki.maly_podatnik_przychod_brak_kwoty",
        )
    with operacja(conn, kontekst):
        return podatki_maly.zapisz_przychod(conn, rok=rok, kwota=wartosc)


def kurs_potwierdzony(conn: sqlite3.Connection, *, rok: int) -> KursMalego | None:
    """Ostatni potwierdzony kurs roku `rok` albo `None`. Czysty odczyt."""
    return podatki_maly.kurs_potwierdzony(conn, rok)


def zdanie_kursu(kurs: KursMalego | None, rok: int) -> str:
    """Odczyt kursu zdaniem: ta sama treść w oknie i na stronie. Brak wpisu to zdanie, a nie zero."""
    if kurs is None:
        return f"Nie ma potwierdzonego kursu euro za {rok} r."
    return (
        f"Kurs euro na {kurs.rok} r.: {kurs.kurs} zł (tabela {kurs.tabela}, "
        f"dzień kursu {kurs.dzien_kursu.isoformat()})."
    )
