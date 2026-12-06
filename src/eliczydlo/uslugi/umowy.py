"""Rejestr umów i polis z terminem wygaśnięcia —
jedyne wejście dla wiersza poleceń i Skrzynki pracy.

Dwie rzeczy, których program nie zgaduje (reguła twarda 5):

* **koniec umowy** — `dodaj_umowe` przyjmuje albo datę wygaśnięcia, albo
  jawne „bezterminowa”; bez żadnego z nich odmawia. Brak daty bez tego
  znacznika byłby umową, która po cichu nigdy nie trafi do ostrzeżeń;
* **próg ostrzeżenia** — ile dni przed wygaśnięciem Skrzynka ma o nim
  mówić, ustawia właściciel w `config.toml`
  (`[umowy] dni_ostrzezenia_o_wygasnieciu`). Bez tego klucza
  `wygasajace` zwraca `prog = None` i Skrzynka pokazuje jedną pozycję
  „nie ustawiono progu”, zamiast liczyć z wymyślonej liczby dni."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path

from eliczydlo.bledy import NieprawidloweDaneError

from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.dokumenty import umowy
from eliczydlo.dokumenty.umowy import Umowa
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "KLUCZ_PROGU",
    "StanWygasania",
    "WynikDodania",
    "dodaj_umowe",
    "lista_umow",
    "prog_ostrzezenia",
    "wygasajace",
    "zamknij_umowe",
]

#: `[umowy] dni_ostrzezenia_o_wygasnieciu` w config.toml.
KLUCZ_PROGU = ("umowy", "dni_ostrzezenia_o_wygasnieciu")


@dataclass(frozen=True)
class WynikDodania:
    umowa_id: int
    #: Wpis w rejestrze dokumentów z kopią pliku; `None`, gdy nie podano pliku.
    dokument_id: int | None
    ostrzezenia: tuple[str, ...]


@dataclass(frozen=True)
class StanWygasania:
    #: Próg z config.toml; `None` — właściciel go nie ustawił.
    prog: int | None
    #: (umowa, ile dni do wygaśnięcia; ujemne — tyle dni temu wygasła) —
    #: puste, gdy `prog` jest `None`.
    umowy: tuple[tuple[Umowa, int], ...]
    #: Czy w rejestrze jest choć jedna otwarta umowa z datą wygaśnięcia — bez
    #: niej brak progu niczego nie ukrywa.
    sa_umowy_z_data: bool


def prog_ostrzezenia(cfg: Konfiguracja) -> int | None:
    """Liczba dni z `[umowy] dni_ostrzezenia_o_wygasnieciu` albo `None`,
    gdy klucza nie ma. Wartość, która nie jest dodatnią liczbą całkowitą,
    to odmowa, nie zaokrąglenie."""
    sekcja, klucz = KLUCZ_PROGU
    wartosc = cfg.dane_surowe.get(sekcja, {}).get(klucz)
    if wartosc is None:
        return None
    if isinstance(wartosc, bool) or not isinstance(wartosc, int) or wartosc <= 0:
        raise ValueError(
            f"[{sekcja}] {klucz} w config.toml ma wartość {wartosc!r} — "
            "wpisz dodatnią liczbę całkowitą dni."
        )
    return wartosc


def _parsuj_date(tekst: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except (ValueError, AttributeError):
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest poprawną datą. Wpisz dzień wygaśnięcia jako "
            "RRRR-MM-DD, np. 2027-03-31.", kod="umowy.nieprawidlowa")


def dodaj_umowe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    nazwa: str,
    data_wygasniecia_tekst: str | None,
    bezterminowa: bool,
    kontrahent: str | None = None,
    numer: str | None = None,
    plik: Path | None = None,
    uwagi: str | None = None,
) -> WynikDodania:
    """Zapisuje umowę albo polisę; opcjonalny plik idzie do rejestru
    dokumentów jako kopia w `dane/zalaczniki/` (`uslugi.dokumenty
    .zarejestruj_kopie`) w tej samej transakcji co wiersz umowy."""
    if rodzaj not in umowy.RODZAJE:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj „{rodzaj}”. Dopuszczalne: {', '.join(umowy.RODZAJE)}.", kod="umowy.nieprawidlowa")
    nazwa_oczyszczona = nazwa.strip()
    if not nazwa_oczyszczona:
        raise NieprawidloweDaneError("Podaj nazwę umowy albo polisy.", kod="umowy.nieprawidlowa")
    if bezterminowa and data_wygasniecia_tekst:
        raise NieprawidloweDaneError(
            "Podano datę wygaśnięcia i „bezterminowa” naraz — wybierz jedno.", kod="umowy.nieprawidlowa")
    if not bezterminowa and not data_wygasniecia_tekst:
        raise NieprawidloweDaneError(
            "Podaj datę wygaśnięcia albo zaznacz umowę jako bezterminową.", kod="umowy.nieprawidlowa")
    data_wygasniecia = (
        None if data_wygasniecia_tekst is None else _parsuj_date(data_wygasniecia_tekst)
    )
    kontrahent = (kontrahent or "").strip() or None
    numer = (numer or "").strip() or None
    uwagi = (uwagi or "").strip() or None

    with operacja(conn, kontekst), transakcja(conn):
        dokument_id: int | None = None
        ostrzezenia: tuple[str, ...] = ()
        ponownie_uzyty = False
        if plik is not None:
            wynik = uslugi_dokumenty.kopia_dla_wpisu(
                cfg,
                conn,
                plik,
                kontekst=kontekst,
                numer_dokumentu=numer,
            )
            dokument_id = wynik.dokument_id
            ostrzezenia = wynik.ostrzezenia
            ponownie_uzyty = wynik.ponownie_uzyty
        umowa_id = umowy.zapisz(
            conn,
            rodzaj=rodzaj,
            nazwa=nazwa_oczyszczona,
            data_wygasniecia=data_wygasniecia,
            kontrahent=kontrahent,
            numer=numer,
            dokument_id=dokument_id,
            uwagi=uwagi,
        )
        dziennik.zapisz(
            conn,
            operacja="umowa_zapisana",
            encja="umowa",
            encja_id=umowa_id,
            dane_po={
                "rodzaj": rodzaj,
                "nazwa": nazwa_oczyszczona,
                "kontrahent": kontrahent,
                "numer": numer,
                "data_wygasniecia": (
                    None if data_wygasniecia is None else data_wygasniecia.isoformat()
                ),
                "dokument_id": dokument_id,
                "dokument_ponownie_uzyty": ponownie_uzyty,
                "uwagi": uwagi,
            },
        )
        # Skan przypięty do umowy nie jest dokumentem leżącym bez
        # księgowania.
        if dokument_id is not None:
            uslugi_dokumenty.powiaz_z_encja(
                conn,
                dokument_id,
                encja_typ="umowa",
                encja_id=umowa_id,
                kontekst=kontekst,
                wiazanie_wpisu=True,
            )
    return WynikDodania(umowa_id=umowa_id, dokument_id=dokument_id, ostrzezenia=ostrzezenia)


def lista_umow(conn: sqlite3.Connection) -> tuple[Umowa, ...]:
    return tuple(umowy.lista(conn))


def zamknij_umowe(
    conn: sqlite3.Connection, umowa_id: int, *, dzisiaj: date, kontekst: Kontekst
) -> Umowa:
    """Zamyka umowę albo polisę (odnowiona inną umową, wypowiedziana,
    wygasła świadomie): od tej chwili Skrzynka o niej nie mówi. Brak
    wiersza i umowa już zamknięta to odmowa, nie ciche powodzenie."""
    with operacja(conn, kontekst), transakcja(conn):
        umowa = umowy.po_id(conn, umowa_id)
        if umowa is None:
            raise NieprawidloweDaneError(f"Nie ma umowy nr {umowa_id} w rejestrze.", kod="umowy.nieprawidlowa")
        if umowa.zamknieta_dnia is not None:
            raise NieprawidloweDaneError(
                f"Umowa nr {umowa_id} ({umowa.nazwa}) jest już zamknięta "
                f"od {umowa.zamknieta_dnia.isoformat()}.", kod="umowy.nieprawidlowa")
        umowy.zamknij(conn, umowa_id, dnia=dzisiaj)
        dziennik.zapisz(
            conn,
            operacja="umowa_zamknieta",
            encja="umowa",
            encja_id=umowa_id,
            dane_przed={"zamknieta_dnia": None},
            dane_po={"zamknieta_dnia": dzisiaj.isoformat()},
        )
    return replace(umowa, zamknieta_dnia=dzisiaj)


def wygasajace(cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date) -> StanWygasania:
    """Umowy otwarte, które wygasają za mniej niż `prog` dni (od dziś
    włącznie) albo już wygasły — te drugie z ujemną liczbą dni, dopóki
    właściciel ich nie zamknie (`zamknij_umowe`). Czysty odczyt."""
    sa_umowy_z_data = (
        conn.execute(
            "SELECT 1 FROM umowa WHERE data_wygasniecia IS NOT NULL "
            "AND zamknieta_dnia IS NULL LIMIT 1"
        ).fetchone()
        is not None
    )
    prog = prog_ostrzezenia(cfg)
    if prog is None:
        return StanWygasania(prog=None, umowy=(), sa_umowy_z_data=sa_umowy_z_data)
    znalezione = umowy.wygasajace(conn, przed=dzisiaj + timedelta(days=prog))
    return StanWygasania(
        prog=prog,
        umowy=tuple(
            (u, (u.data_wygasniecia - dzisiaj).days)
            for u in znalezione
            if u.data_wygasniecia is not None
        ),
        sa_umowy_z_data=sa_umowy_z_data,
    )
