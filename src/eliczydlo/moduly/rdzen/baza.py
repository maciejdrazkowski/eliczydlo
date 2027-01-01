"""SQL rdzenia: wpisy kopii w tabeli `kopia_zapasowa`, odczyt ostatniej udanej kopii i wiersz `podmiot`."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from typing import TYPE_CHECKING

from eliczydlo.moduly.rdzen.dane import RodzajKopii, WpisKopii
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.transakcja import wymagaj_aktywnej

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst

_KOLUMNY = "id, rodzaj, udane, nazwa_pliku, sha256, rozmiar, lokalizacja, szczegoly, wykonano"


def wstaw_podmiot(conn: sqlite3.Connection, nip: str, data_rozpoczecia: date, teraz: datetime) -> None:
    """Zakłada jedyny wiersz podmiotu firmy. Wołający otwiera transakcję."""
    wymagaj_aktywnej(conn, "wstaw_podmiot")
    conn.execute(
        "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, ?, ?, ?)",
        (nip, data_rozpoczecia.isoformat(), chwila_utc(teraz)),
    )


def zapisz_wpis_kopii_w_transakcji(
    k: Kontekst,
    rodzaj: RodzajKopii,
    udane: bool,
    *,
    nazwa_pliku: str | None,
    sha256: str | None,
    rozmiar: int | None,
    lokalizacja: str | None,
    szczegoly: str | None,
) -> int:
    """Dopisuje wpis kopii i zwraca jego numer. Wołający otwiera transakcję."""
    wymagaj_aktywnej(k.conn, "zapisz_wpis_kopii_w_transakcji")
    teraz = chwila_utc(k.zegar.teraz())
    kursor = k.conn.execute(
        "INSERT INTO kopia_zapasowa (rodzaj, udane, nazwa_pliku, sha256, rozmiar, lokalizacja, "
        "szczegoly, wykonano, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            rodzaj.value,
            int(udane),
            nazwa_pliku,
            sha256,
            rozmiar,
            lokalizacja,
            szczegoly,
            teraz,
            teraz,
        ),
    )
    if kursor.lastrowid is None:
        raise RuntimeError("Wpis kopii nie dostał numeru.")
    return kursor.lastrowid


def ostatnia_kopia(k: Kontekst, rodzaj: RodzajKopii) -> WpisKopii | None:
    """Najnowszy udany wpis danego rodzaju albo `None`. Czyta jeden wiersz, nie całą historię."""
    wiersz: tuple[object, ...] | None = k.conn.execute(
        f"SELECT {_KOLUMNY} FROM kopia_zapasowa WHERE rodzaj = ? AND udane = 1 ORDER BY id DESC LIMIT 1",
        (rodzaj.value,),
    ).fetchone()
    return None if wiersz is None else _wpis(wiersz)


def wpis_kopii(conn: sqlite3.Connection, wpis_id: int) -> WpisKopii:
    """Wpis o podanym numerze. Brak wiersza to błąd programu, bo numer wzięto z zapisu."""
    wiersz: tuple[object, ...] | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM kopia_zapasowa WHERE id = ?", (wpis_id,)
    ).fetchone()
    if wiersz is None:
        raise KeyError(f"Brak wpisu kopii {wpis_id}.")
    return _wpis(wiersz)


def _wpis(wiersz: tuple[object, ...]) -> WpisKopii:
    wpis_id, rodzaj, udane, nazwa_pliku, sha256, rozmiar, lokalizacja, szczegoly, wykonano = wiersz
    if not isinstance(rodzaj, str):
        raise ValueError("Rodzaj wpisu kopii nie jest tekstem.")
    if not isinstance(wykonano, str):
        raise ValueError("Czas wpisu kopii nie jest tekstem.")
    return WpisKopii(
        id=_liczba(wpis_id),
        rodzaj=RodzajKopii(rodzaj),
        udane=bool(_liczba(udane)),
        nazwa_pliku=_tekst_lub_brak(nazwa_pliku),
        sha256=_tekst_lub_brak(sha256),
        rozmiar=None if rozmiar is None else _liczba(rozmiar),
        lokalizacja=_tekst_lub_brak(lokalizacja),
        szczegoly=_tekst_lub_brak(szczegoly),
        wykonano=datetime.fromisoformat(wykonano),
    )


def _liczba(wartosc: object) -> int:
    if not isinstance(wartosc, int):
        raise ValueError("Pole wpisu kopii nie jest liczbą całkowitą.")
    return wartosc


def _tekst_lub_brak(wartosc: object) -> str | None:
    if wartosc is None:
        return None
    if not isinstance(wartosc, str):
        raise ValueError("Pole wpisu kopii nie jest tekstem.")
    return wartosc
