"""Paczka miesiąca: pozycje wszystkich rodzajów, skutki liczone w próbie i widok dla okna, strony i CLI.

Odczyt niczego nie zapisuje. Skutek każdej pozycji liczy ta sama usługa, która księguje, w próbie, która się wycofuje
(`uslugi.plan_zmiany.proba`). Odmowa programu zamienia pozycję w zablokowaną, a nie przerywa całej paczki.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from types import ModuleType

from eliczydlo.bledy import BazaError, BladProgramuError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rozliczenie
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi.plan_zmiany import kod_planu, proba
from eliczydlo.uslugi.propozycje import model, zakupy


@dataclass(frozen=True)
class Rodzaj:
    """Rodzaj pozycji paczki: jego moduł zbiera pozycje i liczy ich skutek; `kolejnosc` ustala, który idzie wcześniej."""

    modul: ModuleType
    kolejnosc: int
    eksport_roku: bool
    eksport_wyciagow: bool


_RODZAJE: dict[str, Rodzaj] = {
    "zakup": Rodzaj(modul=zakupy, kolejnosc=10, eksport_roku=True, eksport_wyciagow=False),
}
#: Grupy, których pozycja czeka na człowieka; pozycja zależna od takiej jest zablokowana.
_BLOKUJACE: tuple[model.Grupa, ...] = ("pytanie", "zablokowana")
#: Grupy liczone jako „do przyjęcia” w menu: człowiek je zatwierdza, a program ma skutek.
_DO_PRZYJECIA: tuple[model.Grupa, ...] = ("z_reguly", "do_sprawdzenia")


@dataclass(frozen=True)
class PaczkaMiesiaca:
    okres: str
    pozycje: tuple[model.PozycjaPaczki, ...]
    kod: str
    zamkniety: bool
    komunikat: str = ""


@dataclass(frozen=True)
class WidokMiesiaca:
    stan: rozliczenie.StanRozliczenia
    paczka: PaczkaMiesiaca


def paczka_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst) -> PaczkaMiesiaca:
    """Paczka miesiąca `okres` ze skutkami. Miesiąc zamknięty daje pustą paczkę z `zamkniety=True`."""
    uslugi_kpir.wymagaj_ksiege_podatkowej(cfg)
    model.sprawdz_okres(okres)
    if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, okres):
        return PaczkaMiesiaca(okres=okres, pozycje=(), kod=_kod_paczki(okres, ()), zamkniety=True)
    pozycje = _policz_skutki(cfg, conn, kontekst, _pozycje_okresu(cfg, conn, okres))
    pozycje = tuple(replace(p, kod=model.kod_pozycji(p)) for p in pozycje)
    return PaczkaMiesiaca(
        okres=okres,
        pozycje=pozycje,
        kod=_kod_paczki(okres, pozycje),
        zamkniety=False,
        komunikat=zakupy.komunikat(cfg, conn, okres),
    )


def widok_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst) -> WidokMiesiaca:
    """Stan siedmiu kroków i paczka jednym odczytem, w jednej próbie: oba widzą ten sam stan bazy."""
    uslugi_kpir.wymagaj_ksiege_podatkowej(cfg)
    model.sprawdz_okres(okres)
    return proba(
        conn,
        lambda: WidokMiesiaca(
            stan=rozliczenie.stan_miesiaca(cfg, conn, okres),
            paczka=paczka_miesiaca(cfg, conn, okres, kontekst=kontekst),
        ),
    )


def liczba_do_przyjecia(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> int:
    """Liczba pozycji do przyjęcia w menu. Bez próby: liczy tylko zbiór, nic nie wylicza ani nie zapisuje."""
    uslugi_kpir.wymagaj_ksiege_podatkowej(cfg)
    model.sprawdz_okres(okres)
    return sum(1 for p in _pozycje_okresu(cfg, conn, okres) if p.grupa in _DO_PRZYJECIA)


def _pozycje_okresu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[model.PozycjaPaczki, ...]:
    if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, okres):
        return ()
    wynik: tuple[model.PozycjaPaczki, ...] = ()
    for rodzaj in sorted(_RODZAJE.values(), key=lambda r: r.kolejnosc):
        wynik += rodzaj.modul.zbierz(cfg, conn, okres, {}, wynik)
    return wynik


#: Ile pozycji liczy się w jednej zewnętrznej próbie. Zapisy porcji znikają przed następną, więc transakcja nie rośnie
#: z liczbą zakupów w miesiącu.
PORCJA_SKUTKOW = 100


def _policz_skutki(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, pozycje: tuple[model.PozycjaPaczki, ...]
) -> tuple[model.PozycjaPaczki, ...]:
    """Skutki pozycji w porcjach po `PORCJA_SKUTKOW`. Zależności liczą się na całej paczce, więc podział na porcje nie
    zmienia tego, od czego co zależy. Każda pozycja z operacją ma własną próbę wewnętrzną, w której najpierw wykonują
    się pozycje, od których zależy, a potem ona sama."""
    po_blokadzie = tuple(_zablokuj_zalezne(pozycje))
    paczka = {p.klucz: p for p in po_blokadzie}
    wynik: list[model.PozycjaPaczki] = []
    for start in range(0, len(po_blokadzie), PORCJA_SKUTKOW):
        wynik.extend(_skutki_porcji(cfg, conn, kontekst, po_blokadzie[start : start + PORCJA_SKUTKOW], paczka))
    return tuple(wynik)


def _skutki_porcji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    porcja: tuple[model.PozycjaPaczki, ...],
    paczka: dict[str, model.PozycjaPaczki],
) -> tuple[model.PozycjaPaczki, ...]:
    """Jedna porcja w zewnętrznej próbie. Jej zapisy znikają razem z próbą, zanim ruszy następna porcja."""
    return proba(conn, lambda: _skutki_w_probie(cfg, conn, kontekst, porcja, paczka))


def _skutki_w_probie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    porcja: tuple[model.PozycjaPaczki, ...],
    paczka: dict[str, model.PozycjaPaczki],
) -> tuple[model.PozycjaPaczki, ...]:
    wynik: list[model.PozycjaPaczki] = []
    for p in porcja:
        if p.operacja is None:
            wynik.append(p)
            continue
        try:
            skutek = _skutek(cfg, conn, kontekst, p, paczka)
        except BladProgramuError as blad:
            if isinstance(blad, BazaError):
                raise
            wynik.append(
                replace(
                    p,
                    grupa="zablokowana",
                    pytanie=_dopisz(p.pytanie, str(blad)),
                    operacja=None,
                    argumenty=(),
                    skutek=None,
                )
            )
        else:
            wynik.append(replace(p, skutek=skutek))
    return tuple(wynik)


def _zablokuj_zalezne(pozycje: tuple[model.PozycjaPaczki, ...]) -> list[model.PozycjaPaczki]:
    """Pozycja zależna, także pośrednio, od pytania albo blokady czeka na tamtą decyzję i nie ma operacji."""
    paczka = {p.klucz: p for p in pozycje}
    wynik: list[model.PozycjaPaczki] = []
    for p in pozycje:
        blokada = next(
            (z for z in model.lancuch_zaleznosci(p, paczka) if z.grupa in _BLOKUJACE),
            None,
        )
        if blokada is None:
            wynik.append(p)
        else:
            wynik.append(
                replace(
                    p,
                    grupa="zablokowana",
                    operacja=None,
                    argumenty=(),
                    uwaga=_dopisz(p.uwaga, f"Najpierw rozstrzygnij: {blokada.tytul}"),
                )
            )
    return wynik


def _skutek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    p: model.PozycjaPaczki,
    paczka: dict[str, model.PozycjaPaczki],
) -> model.Skutek:
    def krok() -> model.Skutek:
        for zaleznosc in model.lancuch_zaleznosci(p, paczka):
            if zaleznosc.operacja is not None:
                _wykonaj(cfg, conn, kontekst, zaleznosc)
        return _wykonaj(cfg, conn, kontekst, p)

    return proba(conn, krok)


def _wykonaj(cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, p: model.PozycjaPaczki) -> model.Skutek:
    rodzaj = _RODZAJE[p.rodzaj]
    if p.operacja is None:
        raise BladProgramuError(f"Pozycja {p.klucz} nie ma operacji.", kod="paczka.brak_operacji")
    skutek: model.Skutek = rodzaj.modul.wykonaj(
        cfg, conn, kontekst=kontekst, operacja=p.operacja, argumenty=dict(p.argumenty)
    )
    return skutek


def _kod_paczki(okres: str, pozycje: tuple[model.PozycjaPaczki, ...]) -> str:
    return kod_planu({"okres": okres, "pozycje": [[p.klucz, p.kod] for p in pozycje]})


def _dopisz(tekst: str | None, zdanie: str) -> str:
    return zdanie if not tekst else f"{tekst} {zdanie}"
