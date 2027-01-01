"""Usługa statusów osób płatnika i stopy wypadkowej: zapisy z dziennikiem, odmowy i odczyty dla innych modułów."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.place import baza_osoba as baza
from eliczydlo.moduly.place.dane_osoba import (
    DaneWypadkowe,
    PoprawStope,
    RodzajStatusu,
    StatusOsoby,
    UstawStope,
    WycofajStatus,
    WynikStatusu,
    ZakonczStatus,
    ZapiszLiczbeUbezpieczonych,
    ZapiszNiepelnosprawnosc,
    ZapiszStatus,
)
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_przed
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

# Liczbę ubezpieczonych na rok składkowy trzyma oświadczenie rdzenia, a ten kod wskazuje jej wpis.
_RODZAJ_LICZBY = "place.liczba_ubezpieczonych_wypadkowe"
_KOD_LICZBY = "liczba"
_TABELA_STATUSOW = "osoba_status"
_TABELA_STOP = "stopa_wypadkowa_platnika"


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`, a obcy błąd idzie dalej bez zmiany."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def _nazwa_rodzaju(rodzaj: RodzajStatusu) -> str:
    match rodzaj:
        case RodzajStatusu.EMERYTURA_RENTA:
            return "emerytura albo renta"
        case RodzajStatusu.NIEPELNOSPRAWNOSC_TYTUL:
            return "tytuł niepełnosprawności"
        case RodzajStatusu.NIEPELNOSPRAWNOSC_ORZECZENIE:
            return "orzeczenie o niepełnosprawności"
        case RodzajStatusu.FEP:
            return "FEP"
        case _:
            assert_never(rodzaj)


def status_osoby(k: Kontekst, osoba_id: int, rodzaj: RodzajStatusu, dzien: date) -> str | None:
    """Wartość statusu na dzień, a `None`, gdy nie ma wpisu."""
    wiersze = baza.czynne_zachodzace(k.conn, osoba_id, rodzaj.value, dzien, dzien)
    return wiersze[0].wartosc if wiersze else None


def statusy_osoby(k: Kontekst, osoba_id: int, okres: Okres) -> tuple[StatusOsoby, ...]:
    """Okna statusów zachodzące na okres, bez przycinania, według rodzaju i początku."""
    return tuple(
        StatusOsoby(
            RodzajStatusu(wiersz.rodzaj),
            date.fromisoformat(wiersz.od),
            _data_albo_brak(wiersz.do),
            wiersz.wartosc,
        )
        for wiersz in baza.czynne_zachodzace(k.conn, osoba_id, None, okres.od, okres.do)
    )


def dane_wypadkowe(k: Kontekst, dzien: date) -> DaneWypadkowe:
    """Liczba ubezpieczonych na rok składkowy i stopa z okna na dzień. Brak czegokolwiek to `None`, bez odmowy."""
    wpis = rdzen_zapisy.oswiadczenie(k, _RODZAJ_LICZBY, _KOD_LICZBY, _okres_skladkowy(_rok_skladkowy(dzien)))
    stopa = baza.stopa_na_dzien(k.conn, dzien)
    return DaneWypadkowe(
        liczba_ubezpieczonych=None if wpis is None else int(wpis.wartosc),
        stopa_z_zus=None if stopa is None else Decimal(stopa.stopa),
    )


def zapisz_status(k: Kontekst, p: ZapiszStatus) -> WynikStatusu:
    with _zapis(k):
        status_id = _dodaj_status(k, p, "place.status_zapisz")
    return WynikStatusu(status_id, f"Zapisano status: {_nazwa_rodzaju(p.rodzaj)} od {p.od:%d.%m.%Y}.")


def zapisz_status_w_transakcji(k: Kontekst, p: ZapiszStatus) -> WynikStatusu:
    """Zapis wchodzi w transakcję wołającego, więc wycofa się razem z jego pozostałymi wierszami."""
    wymagaj_aktywnej(k.conn, "place.zapisz_status_w_transakcji")
    with _zapis(k):
        status_id = _dodaj_status(k, p, "place.status_zapisz")
    return WynikStatusu(status_id, f"Zapisano status: {_nazwa_rodzaju(p.rodzaj)} od {p.od:%d.%m.%Y}.")


def zapisz_niepelnosprawnosc(k: Kontekst, p: ZapiszNiepelnosprawnosc) -> WynikStatusu:
    """Zapisuje tytuł i orzeczenie w jednej transakcji: albo oba wiersze, albo żaden."""
    with _zapis(k):
        _sprawdz_orzeczenie_otwarte(k.conn, p.osoba_id, p.od)
        tytul_id = _dodaj_status(
            k,
            ZapiszStatus(
                p.osoba_id,
                RodzajStatusu.NIEPELNOSPRAWNOSC_TYTUL,
                p.od,
                p.do,
                p.cyfra_tytulu,
                p.podstawa,
            ),
            "place.niepelnosprawnosc_zapisz",
        )
        _dodaj_status(
            k,
            ZapiszStatus(
                p.osoba_id,
                RodzajStatusu.NIEPELNOSPRAWNOSC_ORZECZENIE,
                p.od,
                p.do,
                p.stopien,
                p.podstawa,
            ),
            "place.niepelnosprawnosc_zapisz",
        )
    return WynikStatusu(tytul_id, f"Zapisano niepełnosprawność od {p.od:%d.%m.%Y}.")


def zakoncz_status(k: Kontekst, p: ZakonczStatus) -> WynikStatusu:
    with _zapis(k):
        wiersze = baza.czynne_zachodzace(k.conn, p.osoba_id, p.rodzaj.value, p.ostatni_dzien, p.ostatni_dzien)
        if not wiersze:
            # Zakończyć można tylko czynny status, a formularz podaje je z listy, więc brak wpisu to błąd wołającego.
            raise ValueError(f"Osoba {p.osoba_id} nie ma czynnego statusu {p.rodzaj.value} na {p.ostatni_dzien}.")
        wiersz = wiersze[0]
        baza.zamknij_status(k.conn, wiersz.id, p.ostatni_dzien)
        dziennik.zapisz(
            k,
            "place.status_zakoncz",
            _TABELA_STATUSOW,
            wiersz.id,
            _stan_statusu(wiersz.od, wiersz.do, wiersz.wartosc, wiersz.podstawa),
            _stan_statusu(wiersz.od, p.ostatni_dzien.isoformat(), wiersz.wartosc, wiersz.podstawa),
        )
    return WynikStatusu(wiersz.id, f"Status zakończono {p.ostatni_dzien:%d.%m.%Y}.")


def wycofaj_status(k: Kontekst, p: WycofajStatus) -> WynikStatusu:
    with _zapis(k):
        wiersz = baza.wczytaj_status(k.conn, p.status_id)
        if wiersz is None:
            raise ValueError(f"Nie ma statusu o numerze {p.status_id}.")
        if wiersz.wycofany_nr != 0:
            raise Odmowa(
                "place.status_wycofany",
                "Ten wpis jest już wycofany.",
                "Nic nie trzeba robić.",
                pole="status_id",
            )
        if not p.powod.strip():
            raise Odmowa("place.powod_pusty", "Nie podano powodu.", "Wpisz powód wycofania.", pole="powod")
        baza.wycofaj_status(k.conn, p.status_id)
        dziennik.zapisz(
            k,
            "place.status_wycofaj",
            _TABELA_STATUSOW,
            p.status_id,
            _stan_statusu(wiersz.od, wiersz.do, wiersz.wartosc, wiersz.podstawa),
            {"wycofany_nr": p.status_id},
            powod=p.powod,
        )
    return WynikStatusu(p.status_id, "Status wycofano.")


def zapisz_liczbe_ubezpieczonych(k: Kontekst, p: ZapiszLiczbeUbezpieczonych) -> int:
    """Liczba ubezpieczonych na rok składkowy zapisana jako oświadczenie rdzenia. Zwraca numer oświadczenia."""
    return rdzen_zapisy.zapisz_oswiadczenie(
        k,
        _RODZAJ_LICZBY,
        _KOD_LICZBY,
        _okres_skladkowy(p.rok_skladkowy),
        str(p.liczba),
        None,
    )


def ustaw_stope_wypadkowa(k: Kontekst, p: UstawStope) -> int:
    """Dodaje stopę od dnia `od`. Otwarta stopa kończy się dzień wcześniej, ale tylko gdy zaczęła się wcześniej."""
    koniec = _koniec_stopy(p.do, p.bez_konca)
    _sprawdz_stope(p.stopa)
    with _zapis(k):
        otwarta = baza.otwarta_stopa(k.conn)
        if otwarta is not None:
            poczatek = date.fromisoformat(otwarta.od)
            if poczatek >= p.od:
                raise Odmowa(
                    "place.stopa_pozniejsza",
                    f"Ta stopa zaczyna się {poczatek:%d.%m.%Y}. Popraw ją zamiast dodawać nową.",
                    "Popraw tamtą stopę.",
                    pole="od",
                )
            wczesniej = dzien_przed(p.od)
            baza.zamknij_stope(k.conn, otwarta.id, wczesniej)
            dziennik.zapisz(
                k,
                "place.ustaw_stope_wypadkowa",
                _TABELA_STOP,
                otwarta.id,
                _stan_stopy(otwarta.od, otwarta.do, otwarta.stopa, otwarta.podstawa),
                _stan_stopy(otwarta.od, wczesniej.isoformat(), otwarta.stopa, otwarta.podstawa),
            )
        stopa_id = baza.wstaw_stope(k.conn, k.zegar.teraz(), p.od, koniec, str(p.stopa), p.podstawa)
        dziennik.zapisz(
            k,
            "place.ustaw_stope_wypadkowa",
            _TABELA_STOP,
            stopa_id,
            None,
            _stan_stopy(_iso(p.od), _iso_albo_brak(koniec), str(p.stopa), p.podstawa),
        )
    return stopa_id


def popraw_stope_wypadkowa(k: Kontekst, p: PoprawStope) -> int:
    """Poprawia istniejącą stopę. Pusta data końca bez `bez_konca` to odmowa, więc data końca nie znika."""
    koniec = _koniec_stopy(p.do, p.bez_konca)
    _sprawdz_stope(p.stopa)
    with _zapis(k):
        wiersz = baza.wczytaj_stope(k.conn, p.id)
        if wiersz is None:
            raise ValueError(f"Nie ma stopy o numerze {p.id}.")
        baza.zmien_stope(k.conn, p.id, p.od, koniec, str(p.stopa), p.podstawa)
        dziennik.zapisz(
            k,
            "place.popraw_stope_wypadkowa",
            _TABELA_STOP,
            p.id,
            _stan_stopy(wiersz.od, wiersz.do, wiersz.stopa, wiersz.podstawa),
            _stan_stopy(_iso(p.od), _iso_albo_brak(koniec), str(p.stopa), p.podstawa),
        )
    return p.id


def _dodaj_status(k: Kontekst, p: ZapiszStatus, operacja: str) -> int:
    _sprawdz_nakladanie(k.conn, p.osoba_id, p.rodzaj, p.od, p.do)
    status_id = baza.wstaw_status(
        k.conn,
        k.zegar.teraz(),
        p.osoba_id,
        p.rodzaj.value,
        p.od,
        p.do,
        p.wartosc,
        p.podstawa,
    )
    dziennik.zapisz(
        k,
        operacja,
        _TABELA_STATUSOW,
        status_id,
        None,
        _stan_statusu(_iso(p.od), _iso_albo_brak(p.do), p.wartosc, p.podstawa),
    )
    return status_id


def _sprawdz_nakladanie(
    conn: sqlite3.Connection, osoba_id: int, rodzaj: RodzajStatusu, od: date, do: date | None
) -> None:
    if baza.czynne_zachodzace(conn, osoba_id, rodzaj.value, od, do):
        raise Odmowa(
            "place.status_naklada_sie",
            "W tym czasie osoba ma już taki status.",
            "Zakończ albo wycofaj tamten wpis.",
            pole="od",
        )


def _sprawdz_orzeczenie_otwarte(conn: sqlite3.Connection, osoba_id: int, od: date) -> None:
    if baza.otwarte_wczesniej(conn, osoba_id, RodzajStatusu.NIEPELNOSPRAWNOSC_ORZECZENIE.value, od) is not None:
        raise Odmowa(
            "place.orzeczenie_otwarte",
            "Najpierw zakończ poprzednie orzeczenie.",
            "Podaj ostatni dzień poprzedniego orzeczenia.",
            pole="od",
        )


def _koniec_stopy(do: date | None, bez_konca: bool) -> date | None:
    if bez_konca:
        if do is not None:
            raise ValueError("Stopa obowiązująca nadal nie podaje daty końca.")
        return None
    if do is None:
        raise Odmowa(
            "place.stopa_bez_konca",
            "Nie podano daty końca.",
            "Wpisz datę albo zaznacz, że stopa obowiązuje nadal.",
            pole="do",
        )
    return do


def _sprawdz_stope(stopa: Decimal) -> None:
    if not Decimal(0) < stopa < Decimal(1):
        raise Odmowa(
            "place.stopa_poza_zakresem",
            "Stopa musi być większa od 0 i mniejsza od 1.",
            "Wpisz na przykład 1,67 %.",
            pole="stopa",
        )


def _rok_skladkowy(dzien: date) -> int:
    # Rok składkowy zaczyna się 1 kwietnia, więc dzień od stycznia do marca należy do roku poprzedniego.
    return dzien.year if dzien.month >= 4 else dzien.year - 1


def _okres_skladkowy(rok: int) -> Okres:
    return Okres(date(rok, 4, 1), date(rok + 1, 3, 31))


def _data_albo_brak(wartosc: str | None) -> date | None:
    return None if wartosc is None else date.fromisoformat(wartosc)


def _iso(dzien: date) -> str:
    return dzien.isoformat()


def _iso_albo_brak(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _stan_statusu(od: str, do: str | None, wartosc: str, podstawa: str) -> dict[str, object]:
    return {"od": od, "do": do, "wartosc": wartosc, "podstawa": podstawa}


def _stan_stopy(od: str, do: str | None, stopa: str, podstawa: str) -> dict[str, object]:
    return {"od": od, "do": do, "stopa": stopa, "podstawa": podstawa}
