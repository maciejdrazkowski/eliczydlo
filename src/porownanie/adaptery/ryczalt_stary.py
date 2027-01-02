"""Adapter modułu ryczalt po stronie starego programu: wpisy i zmniejszenia zapisuje `eliczydlo.uslugi.ryczalt`,
stawkę czyta `eliczydlo.podatki.ryczalt.stawka_wpisu`, a sumę ewidencji bierze z `EwidencjaRyczaltu.suma`.

Funkcje tego pliku nie znają nowego silnika. Importy pakietów starego programu są w funkcjach, bo strona nowa
nie może ich ładować. Zdarzenie to jedna pozycja dowodu, tak jak wpis w starym programie. Odmowa zapisu nic nie
zapisuje i nie przerywa przebiegu; różnicę widać w sumie ewidencji, bo stary program nie ma pytania o pojedynczy wpis.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from porownanie.model import Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie

if TYPE_CHECKING:
    from eliczydlo.core.kontekst import Kontekst

OPERACJA_DODAJ = "ryczalt.przychod_dodaj"
OPERACJA_ZMNIEJSZ = "ryczalt.przychod_zmniejsz"
PYTANIE_STAWKI = "ryczalt.stawka_przychodu"
PYTANIE_EWIDENCJI = "ryczalt.ewidencja"
# Pola stawki, które zna nowy silnik. Stary program oddaje tylko `stawka`, a pozostałe są `BRAK_POLA`.
POLA_STAWKI = frozenset({"stawka", "stawka_nadwyzki", "przychod_podstawowy", "przychod_nadwyzka"})
_GROSZE = Decimal("0.01")


def wykonaj(s: Srodowisko, z: Zdarzenie) -> None:
    if z.operacja == OPERACJA_DODAJ:
        _dodaj(s, z)
    elif z.operacja == OPERACJA_ZMNIEJSZ:
        _zmniejsz(s, z)
    else:
        # Zapis spoza tabeli porównania nie ma odpowiedzi, więc to błąd danych, a nie cicho pominięta operacja.
        raise ValueError(f"ryczalt: stary program nie zna operacji {z.operacja}")


def odpowiedz(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.co == PYTANIE_STAWKI:
        return _stawka(q)
    if q.co == PYTANIE_EWIDENCJI:
        return _ewidencja(s, q)
    # Pytanie, którego stary program nie ma (przychody podatnika i reszta reguł), to stan `BRAK_FUNKCJI`.
    return tuple(Obserwacja(pole, Rodzaj.BRAK_FUNKCJI, "") for pole in q.pola)


def _dodaj(s: Srodowisko, z: Zdarzenie) -> None:
    from eliczydlo.core.config import wczytaj as wczytaj_config
    from eliczydlo.core.db import polacz
    from eliczydlo.uslugi import ryczalt as uslugi

    d = _slownik(
        z.dane,
        wymagane=frozenset({"data_uzyskania", "numer_dowodu", "punkt", "kwota"}),
        opcjonalne=frozenset({"podmiot_powiazany"}),
    )
    cfg = wczytaj_config(sciezka_config=s.config)
    conn = polacz(s.baza)
    try:
        uslugi.dodaj_przychod(
            cfg,
            conn,
            kontekst=_kontekst(conn, "porownanie ryczałt"),
            data_uzyskania=date.fromisoformat(d["data_uzyskania"]),
            kwota=Decimal(d["kwota"]),
            punkt=d["punkt"],
            numer_dowodu=d["numer_dowodu"],
            data_wpisu=z.dzien,
            dzisiaj=z.dzien,
            podmiot_powiazany=_bool(d.get("podmiot_powiazany", "false")),
            # Zdarzenia porównania to działalność; stary program wymaga tej cechy dla punktu 4.
            najem_prywatny=False,
        )
    except (NieprawidloweDaneError, PodatkiError):
        # Odmowa nic nie zapisuje. Różnicę pokazuje suma ewidencji, bo stary program nie ma pytania o pojedynczy wpis.
        return
    finally:
        conn.close()


def _zmniejsz(s: Srodowisko, z: Zdarzenie) -> None:
    from eliczydlo.core.config import wczytaj as wczytaj_config
    from eliczydlo.core.db import polacz
    from eliczydlo.uslugi import ryczalt as uslugi

    d = _slownik(
        z.dane,
        wymagane=frozenset(
            {"wpis_data_uzyskania", "wpis_numer_dowodu", "wpis_punkt", "kwota", "numer_dowodu", "data_uzyskania"}
        ),
        opcjonalne=frozenset(),
    )
    cfg = wczytaj_config(sciezka_config=s.config)
    conn = polacz(s.baza)
    try:
        id_wpisu = _id_wpisu(conn, d)
        uslugi.skoryguj_przychod(
            cfg,
            conn,
            kontekst=_kontekst(conn, "porownanie ryczałt"),
            id_wpisu=id_wpisu,
            kwota=Decimal(d["kwota"]),
            numer_dowodu=d["numer_dowodu"],
            data_uzyskania=date.fromisoformat(d["data_uzyskania"]),
            data_wpisu=z.dzien,
            dzisiaj=z.dzien,
        )
    except (NieprawidloweDaneError, PodatkiError):
        # Odmowa korekty nic nie zapisuje, tak jak odmowa wpisu.
        return
    finally:
        conn.close()


def _id_wpisu(conn: sqlite3.Connection, d: dict[str, str]) -> int:
    """Numer wpisu pierwotnego, który koryguje zdarzenie. Stary program nie zna numeru zdarzenia, więc szuka po dacie
    uzyskania, dowodzie i punkcie. Brak albo więcej niż jeden wpis to błąd danych, nie zgadywanie."""
    from eliczydlo.uslugi import ryczalt as uslugi

    wpis_od = date.fromisoformat(d["wpis_data_uzyskania"])
    wiersze = uslugi.ewidencja(conn, wpis_od.year).wiersze
    pasujace = [
        w
        for w in wiersze
        if w.korygowany_id is None
        and w.data_uzyskania == wpis_od
        and w.numer_dowodu == d["wpis_numer_dowodu"]
        and w.punkt == d["wpis_punkt"]
    ]
    if len(pasujace) != 1:
        raise ValueError(
            f"ryczalt: stary program ma {len(pasujace)} wpisów dowodu {d['wpis_numer_dowodu']}, oczekiwano jednego"
        )
    return pasujace[0].id


def _stawka(q: Pytanie) -> tuple[Obserwacja, ...]:
    from eliczydlo.podatki import ryczalt as podatki

    for pole in q.pola:
        if pole not in POLA_STAWKI:
            raise ValueError(f"ryczalt: {PYTANIE_STAWKI} nie ma pola {pole}")
    d = _slownik(
        q.dane,
        wymagane=frozenset({"punkt", "kwota", "podmiot_powiazany"}),
        opcjonalne=frozenset({"przychod_pkt_4_przed", "zrodlo", "limit_malzonkow"}),
    )
    # Stary program liczy stawkę wpisu działalności bez limitu małżonków, więc inne przypadki to błąd danych.
    if d.get("zrodlo", "dzialalnosc") != "dzialalnosc":
        raise ValueError("ryczalt: stary program w porównaniu liczy stawkę tylko dla działalności")
    if _bool(d.get("limit_malzonkow", "false")):
        raise ValueError("ryczalt: stary program w porównaniu nie zna limitu małżonków")
    try:
        stawka = podatki.stawka_wpisu(
            d["punkt"],
            kwota=Decimal(d["kwota"]),
            na_dzien=q.na_dzien,
            podmiot_powiazany=_bool(d["podmiot_powiazany"]),
            przychod_pkt_4_przed=Decimal(d.get("przychod_pkt_4_przed", "0")),
        )
    except PodatkiError as blad:
        # Odmowa starego programu jest wynikiem pytania, a nie błędem przebiegu.
        return (Obserwacja("*", Rodzaj.ODMOWA, blad.kod),)
    return tuple(_obserwacja_stawki(pole, stawka) for pole in q.pola)


def _obserwacja_stawki(pole: str, stawka: Decimal) -> Obserwacja:
    # Stary program oddaje samą stawkę, a podział przychodu na części ma tylko nowy silnik.
    if pole == "stawka":
        return Obserwacja(pole, Rodzaj.LICZBA, str(stawka))
    return Obserwacja(pole, Rodzaj.BRAK_POLA, "")


def _ewidencja(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    from eliczydlo.core.db import polacz
    from eliczydlo.uslugi import ryczalt as uslugi

    if q.pola != ("suma",):
        raise ValueError(f"ryczalt: {PYTANIE_EWIDENCJI} ma pole suma, podano {q.pola}")
    d = _slownik(q.dane, wymagane=frozenset({"rok"}), opcjonalne=frozenset())
    conn = polacz(s.baza)
    try:
        suma = uslugi.ewidencja(conn, int(d["rok"])).suma
    finally:
        conn.close()
    return (Obserwacja("suma", Rodzaj.KWOTA, str(suma.quantize(_GROSZE, rounding=ROUND_HALF_UP))),)


def _kontekst(conn: sqlite3.Connection, powod: str) -> Kontekst:
    """Koperta starego programu z właścicielem bazy, tak jak w `pcc_stary`: kontekst nosi identyfikator z bazy."""
    from eliczydlo.core import podmiot
    from eliczydlo.core.kontekst import Kontekst as KontekstStarego

    wlasciciel = podmiot.wczytaj(conn)
    if wlasciciel is None:
        raise ValueError("ryczalt: stara baza nie ma podmiotu")
    return KontekstStarego.nowy(entity_id=wlasciciel.entity_id, source="test", reason=powod)


def _slownik(
    pary: tuple[tuple[str, str], ...], *, wymagane: frozenset[str], opcjonalne: frozenset[str]
) -> dict[str, str]:
    dane = dict(pary)
    if len(dane) != len(pary):
        raise ValueError("ryczalt: klucz danych występuje dwa razy")
    brak = wymagane - dane.keys()
    if brak:
        raise ValueError(f"ryczalt: brak pól {', '.join(sorted(brak))}")
    nieznane = dane.keys() - wymagane - opcjonalne
    if nieznane:
        raise ValueError(f"ryczalt: nieznane pola {', '.join(sorted(nieznane))}")
    return dane


def _bool(tekst: str) -> bool:
    if tekst not in ("true", "false"):
        raise ValueError(f"ryczalt: wartość logiczna {tekst!r} spoza true i false")
    return tekst == "true"
