"""Otwarcie likwidacji spółki: data i podstawa (uchwała albo wpis), zamknięcie ksiąg
dniem przed otwarciem i pierwszy okres likwidacji (migracja 0197).

Księgi zamyka się na dzień przed otwarciem (UoR art. 12 ust. 2 pkt 6). Ten dzień
kończy rok podatkowy spółki (CIT art. 8 ust. 6), więc okres obrotowy, który go
obejmuje, zostaje skrócony do tego dnia i zamknięty. Od dnia otwarcia zaczyna
się nowy okres likwidacji. Bilans otwarcia likwidacji nie jest nowym dekretem:
model okresów przenosi salda netto ruchów sprzed granicy (`ksiegi.model`).

Otwarcie nie wykonuje się samo przez zegar. Wpisuje je człowiek z datą i podstawą
(CLI, okno, strona), a terminy liczy `uslugi.skrzynka`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class Likwidacja:
    id: int
    data_otwarcia: date
    podstawa: str
    okres_przed_id: int
    okres_id: int


@dataclass(frozen=True)
class WynikOtwarcia:
    likwidacja_id: int
    data_otwarcia: date
    #: Ostatni dzień roku podatkowego przed otwarciem (dzień przed `data_otwarcia`).
    dzien_zamkniecia: date
    okres_przed_nazwa: str
    okres_likwidacji_nazwa: str
    #: Ostatni dzień pierwszego okresu likwidacji.
    koniec_okresu_likwidacji: date
    #: Wynik roku przed otwarciem; `None`, gdy okres był już zamknięty wcześniej.
    wynik_finansowy: Decimal | None


def stan(conn: sqlite3.Connection) -> Likwidacja | None:
    """Otwarta likwidacja spółki albo `None`. Czysty odczyt."""
    wiersz = conn.execute(
        "SELECT id, data_otwarcia, podstawa, okres_przed_id, okres_id FROM likwidacja"
    ).fetchone()
    if wiersz is None:
        return None
    return Likwidacja(
        id=int(wiersz[0]),
        data_otwarcia=date.fromisoformat(wiersz[1]),
        podstawa=wiersz[2],
        okres_przed_id=int(wiersz[3]),
        okres_id=int(wiersz[4]),
    )


def _wymagaj_spolki(cfg: Konfiguracja) -> None:
    if not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        raise NieprawidloweDaneError(
            "Likwidacja dotyczy spółki prowadzącej księgi rachunkowe. Jednoosobowa "
            "działalność kończy się zakończeniem (`dzialalnosc zakonczenie`), nie likwidacją.",
            kod="likwidacja.nie_spolka",
        )


def _parsuj_date(tekst: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except (ValueError, AttributeError) as blad:
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest poprawną datą otwarcia likwidacji, wpisz jako RRRR-MM-DD, "
            "np. 2027-09-30.",
            kod="likwidacja.zla_data",
        ) from blad


def _wymagaj_brak_zapisow_po(conn: sqlite3.Connection, okres: ksiegi_model.OkresObrotowy, dzien: date) -> None:
    """Skrócenie okresu nie może zostawić zapisów poza nim. Program ich nie przenosi:
    to decyzja człowieka, bo każdy zapis ma datę operacji i numer dowodu."""
    wiersz = conn.execute(
        "SELECT numer, data_operacji FROM dekret WHERE okres_id = ? AND data_operacji > ? "
        "ORDER BY data_operacji, numer LIMIT 1",
        (okres.id, dzien.isoformat()),
    ).fetchone()
    if wiersz is not None:
        raise NieprawidloweDaneError(
            f"W okresie „{okres.nazwa}” jest zapis po dniu {dzien.isoformat()} "
            f"(dekret nr {wiersz[0]} z {wiersz[1]}). Okres likwidacji nie może zostawić zapisów "
            "poza zamkniętym rokiem. Popraw datę tego zapisu albo przenieś go na właściwy okres, "
            "a potem wpisz otwarcie likwidacji.",
            kod="likwidacja.zapisy_po_dniu",
        )


def _wymagaj_nie_z_przyszlosci(data: date, dzis: date) -> None:
    """Zamknięcie ksiąg jest nieodwracalne, więc otwarcia z przyszłą datą nie wpisuje się
    z wyprzedzeniem: człowiek wpisuje je w dniu uchwały albo później."""
    if data > dzis:
        raise NieprawidloweDaneError(
            f"Otwarcie likwidacji z datą {data.isoformat()} jest późniejsze niż dziś ({dzis.isoformat()}). "
            "Zamknięcie ksiąg jest nieodwracalne, więc wpisz otwarcie w dniu uchwały albo później.",
            kod="likwidacja.data_z_przyszlosci",
        )


def otworz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    data_tekst: str,
    podstawa: str,
    dzis: date | None = None,
) -> WynikOtwarcia:
    """Wpisuje otwarcie likwidacji: skraca i zamyka okres kończący się dniem przed
    `data_tekst`, zakłada okres likwidacji od tej daty i zapisuje podstawę.

    Data nie może być późniejsza niż `dzis` (bez niego dzisiejsza). Odmowy przychodzą
    przed jakimkolwiek zapisem, bo cała operacja idzie w jednej transakcji: zamknięcie
    okresu, który nie domyka się do zera, wycofuje się w całości."""
    _wymagaj_spolki(cfg)
    data = _parsuj_date(data_tekst)
    _wymagaj_nie_z_przyszlosci(data, dzis if dzis is not None else date.today())
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Podaj podstawę otwarcia likwidacji: numer uchwały wspólników albo wpis do KRS. "
            "Program nie przyjmuje otwarcia bez wskazania, skąd wiadomo o jego dacie.",
            kod="likwidacja.brak_podstawy",
        )
    dzien_przed = data - timedelta(days=1)

    with operacja(conn, kontekst), transakcja(conn):
        otwarta = stan(conn)
        if otwarta is not None:
            raise NieprawidloweDaneError(
                f"Spółka ma już otwartą likwidację od {otwarta.data_otwarcia.isoformat()}. "
                "Druga likwidacja nie ma podstawy: wykreślenie z KRS kończy podmiot.",
                kod="likwidacja.juz_otwarta",
            )
        okres = ksiegi_model.okres_dla_daty(conn, dzien_przed)
        if okres is None:
            raise NieprawidloweDaneError(
                f"Dzień {dzien_przed.isoformat()} (ostatni przed otwarciem) nie należy do żadnego "
                "okresu obrotowego. Program nie zakłada okresu za właściciela: otwórz okres "
                "obejmujący ten dzień (`ksiegi okres otworz`).",
                kod="likwidacja.brak_okresu",
            )
        wynik: Decimal | None = None
        if okres.status == "zamkniety" and okres.data_do != dzien_przed:
            raise NieprawidloweDaneError(
                f"Okres „{okres.nazwa}” ({okres.data_od.isoformat()}–{okres.data_do.isoformat()}) "
                f"jest zamknięty i obejmuje dzień {dzien_przed.isoformat()}. Otwarcie likwidacji "
                f"{data.isoformat()} wymaga, żeby okres kończył się dniem przed otwarciem.",
                kod="likwidacja.okres_zamkniety",
            )
        if okres.data_do > dzien_przed:
            _wymagaj_brak_zapisow_po(conn, okres, dzien_przed)
            conn.execute("UPDATE okres_obrotowy SET data_do = ? WHERE id = ?", (dzien_przed.isoformat(), okres.id))
            dziennik.zapisz(
                conn,
                operacja="skrocenie_okresu_obrotowego",
                encja="okres_obrotowy",
                encja_id=okres.id,
                dane_przed={"data_do": okres.data_do.isoformat()},
                dane_po={"data_do": dzien_przed.isoformat(), "powod": "otwarcie likwidacji"},
            )
        if okres.status == "otwarty":
            wynik = ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres.id).wynik_finansowy

        koniec = date(data.year, 12, 31)
        nazwa_likwidacji = f"Likwidacja od {data.strftime('%d.%m.%Y')} do {koniec.strftime('%d.%m.%Y')}"
        okres_likwidacji_id = ksiegi_model.otworz_okres(
            conn, nazwa=nazwa_likwidacji, data_od=data, data_do=koniec
        )
        likwidacja_id = wymagany_lastrowid(
            conn.execute(
                # `entity_id` podaje się od razu: trigger uzupełniający go po wstawieniu zmieniłby
                # wiersz, a trigger blokujący zmiany otwarcia odrzuciłby ten zapis.
                "INSERT INTO likwidacja (entity_id, data_otwarcia, podstawa, okres_przed_id, okres_id) "
                "VALUES (COALESCE((SELECT entity_id FROM podmiot), ''), ?, ?, ?, ?)",
                (data.isoformat(), podstawa.strip(), okres.id, okres_likwidacji_id),
            )
        )
        dziennik.zapisz(
            conn,
            operacja="otwarcie_likwidacji",
            encja="likwidacja",
            encja_id=likwidacja_id,
            dane_po={
                "data_otwarcia": data.isoformat(),
                "podstawa": podstawa.strip(),
                "dzien_zamkniecia": dzien_przed.isoformat(),
                "okres_przed": okres.nazwa,
                "okres_likwidacji": nazwa_likwidacji,
            },
        )
        okres_przed_nazwa = okres.nazwa

    return WynikOtwarcia(
        likwidacja_id=likwidacja_id,
        data_otwarcia=data,
        dzien_zamkniecia=dzien_przed,
        okres_przed_nazwa=okres_przed_nazwa,
        okres_likwidacji_nazwa=nazwa_likwidacji,
        koniec_okresu_likwidacji=koniec,
        wynik_finansowy=wynik,
    )
