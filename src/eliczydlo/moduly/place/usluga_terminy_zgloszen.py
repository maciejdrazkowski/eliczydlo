"""Terminy zgłoszeń do ZUS dla umów płacowych: ZUA, ZZA, ZWUA, ZIUA i RUD. Nic nie zapisuje."""

from __future__ import annotations

from datetime import date, timedelta

from eliczydlo.moduly.place.dane_terminy_zgloszen import (
    DaneTerminuZgloszenia,
    DokumentZus,
    PytanieTerminow,
    TerminUmowy,
    ZdarzenieZgloszenia,
)
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy, UmowaPlacowa
from eliczydlo.moduly.place.reguly_terminy_zgloszen import (
    KLUCZ_TERMINU,
    OD_SZCZEGOLNY,
    WYBOR_TERMIN_ZGLOSZENIA_SZCZEGOLNY,
)
from eliczydlo.moduly.place.usluga_umowy import tytul_umowy, umowa, umowy
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, StatusZlozenia
from eliczydlo.moduly.rdzen.usluga_zlozenia import zlozenia
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.moduly.zus.usluga_terminy import termin_zgloszenia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

# Najdłuższy termin tej listy to 7 dni od zdarzenia, więc umowa kończąca się wcześniej nie ma terminu w okresie.
_DNI_PRZED_OKRESEM = 7

NAZWY_DOKUMENTU: dict[DokumentZus, str] = {
    DokumentZus.ZUA: "Zgłoszenie do ZUS",
    DokumentZus.ZZA: "Zgłoszenie do ZUS",
    DokumentZus.ZIUA: "Zmiana danych w ZUS",
    DokumentZus.ZWUA: "Wyrejestrowanie z ZUS",
    DokumentZus.ZWUA_I_ZUA: "Zmiana tytułu w ZUS",
    DokumentZus.RUD: "Zgłoszenie umowy o dzieło",
}


def terminy_umowy(k: Kontekst, p: PytanieTerminow) -> tuple[TerminUmowy, ...]:
    u = umowa(k, p.umowa_id)
    wynik: list[TerminUmowy] = []
    if u.rodzaj is RodzajUmowy.UMOWA_O_DZIELO:
        # Ust. 17 nie obejmuje umowy wykonywanej na rzecz pracodawcy, z którym osoba jest w stosunku pracy.
        if not _ma_umowe_o_prace(k, u.osoba_id, u.okno.od):
            wynik.append(_przez_regule(k, u, p, DokumentZus.RUD, ZdarzenieZgloszenia.UMOWA_O_DZIELO, u.okno.od))
    elif tytul_umowy(k, u, u.okno.od) is not None:
        # Tytuł `None` (student, powołanie bez składki) nie daje ZUA ani ZZA, więc też nie daje ZWUA.
        dokument = DokumentZus.ZUA if _ma_spoleczne(u) else DokumentZus.ZZA
        if p.art_18_ust_12:
            wynik.append(_przez_regule(k, u, p, dokument, ZdarzenieZgloszenia.POWSTANIE_ART_18, u.okno.od))
        else:
            wynik.append(_przez_zus(k, u, dokument, u.okno.od))
        if u.okno.do is not None:
            if p.art_18_ust_12:
                wynik.append(_przez_regule(k, u, p, DokumentZus.ZWUA, ZdarzenieZgloszenia.USTANIE_ART_18, u.okno.do))
            else:
                wynik.append(_przez_zus(k, u, DokumentZus.ZWUA, u.okno.do))
    if p.zmiana_danych is not None:
        wynik.append(_przez_zus(k, u, DokumentZus.ZIUA, p.zmiana_danych))
    if p.zmiana_tytulu is not None:
        wynik.append(_przez_zus(k, u, DokumentZus.ZWUA_I_ZUA, p.zmiana_tytulu))
    if p.decyzja_pip is not None:
        wynik.append(_przez_regule(k, u, p, DokumentZus.ZUA, ZdarzenieZgloszenia.DECYZJA_PIP, p.decyzja_pip))
    return tuple(sorted(wynik, key=lambda t: (t.zdarzenie, t.dokument.value)))


def zobowiazania_zgloszenia(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Pozycje terminów zgłoszeń, których termin wypada w okresie.

    Lista nie zna pytań o art. 18 ust. 12, zmianach i decyzji PIP, więc liczy zwykłe terminy. Te pytania są w `terminy_umowy`.
    """
    szerszy = Okres(okres.od - timedelta(days=_DNI_PRZED_OKRESEM), okres.do)
    wynik: list[Zobowiazanie] = []
    for u in umowy(k, szerszy):
        # Przed początkiem reguły RUD nie ma terminu do policzenia, więc taka umowa nie wchodzi na listę.
        if u.rodzaj is RodzajUmowy.UMOWA_O_DZIELO and u.okno.od < OD_SZCZEGOLNY:
            continue
        pytanie = PytanieTerminow(
            umowa_id=u.id,
            art_18_ust_12=False,
            termin_skladek=None,
            zmiana_danych=None,
            zmiana_tytulu=None,
            decyzja_pip=None,
        )
        wynik.extend(_zobowiazanie(t) for t in terminy_umowy(k, pytanie) if okres.od <= t.termin <= okres.do)
    return tuple(wynik)


def _przez_zus(k: Kontekst, u: UmowaPlacowa, dokument: DokumentZus, dzien: date) -> TerminUmowy:
    # Termin 7 dni liczy `zus`, więc ślad zostaje po jego stronie.
    return TerminUmowy(
        umowa_id=u.id,
        dokument=dokument,
        zdarzenie=dzien,
        termin=termin_zgloszenia(k, dzien).dzien,
        odnotowano=_odnotowano(k, u, dokument, dzien),
        obliczenie=None,
    )


def _przez_regule(
    k: Kontekst,
    u: UmowaPlacowa,
    p: PytanieTerminow,
    dokument: DokumentZus,
    zdarzenie: ZdarzenieZgloszenia,
    dzien: date,
) -> TerminUmowy:
    o: Obliczenie = policz(
        WYBOR_TERMIN_ZGLOSZENIA_SZCZEGOLNY,
        DaneTerminuZgloszenia(zdarzenie=zdarzenie, termin_skladek=p.termin_skladek),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    termin = o.ustalenie(KLUCZ_TERMINU).wartosc
    if not isinstance(termin, date):
        raise ValueError("Termin zgłoszenia bez daty to błąd programu.")
    return TerminUmowy(
        umowa_id=u.id,
        dokument=dokument,
        zdarzenie=dzien,
        termin=termin,
        odnotowano=_odnotowano(k, u, dokument, dzien),
        obliczenie=o,
    )


def _odnotowano(k: Kontekst, u: UmowaPlacowa, dokument: DokumentZus, dzien: date) -> date | None:
    # Odnotowanie zapisuje rdzeń z rodzajem dokumentu, dniem zdarzenia i uwagą o umowie; po nich dopasowujemy.
    daty = [
        z.zlozono.astimezone(WARSZAWA).date()
        for z in zlozenia(k, KanalZlozenia.ZUS, dokument.name, dzien.isoformat())
        if z.status is not StatusZlozenia.ODRZUCONE and z.osoba_id == u.osoba_id and z.uwagi == f"umowa {u.id}"
    ]
    return min(daty, default=None)


def _ma_umowe_o_prace(k: Kontekst, osoba_id: int, dzien: date) -> bool:
    pracowne = umowy(k, Okres(dzien, dzien))
    return any(w.osoba_id == osoba_id and w.rodzaj is RodzajUmowy.UMOWA_O_PRACE for w in pracowne)


def _ma_spoleczne(u: UmowaPlacowa) -> bool:
    return any(skladka is not Skladka.ZDROWOTNE for skladka in u.skladki)


def _zobowiazanie(t: TerminUmowy) -> Zobowiazanie:
    nazwa = NAZWY_DOKUMENTU[t.dokument]
    # Lista niesie dzień po przesunięciu, bo `TerminUmowy` nie ma dnia ustawowego.
    return Zobowiazanie(
        klucz="place.zgloszenie_zus",
        nazwa=nazwa,
        kwota=None,
        termin=Termin(
            klucz="place.zgloszenie_zus",
            nazwa=nazwa,
            najwczesniej=None,
            dzien_ustawowy=t.termin,
            dzien=t.termin,
            podstawy=(),
        ),
        encja="umowa_placowa",
        encja_id=f"{t.umowa_id}:{t.dokument.name}:{t.zdarzenie.isoformat()}",
        zalatwiono=t.odnotowano,
    )
