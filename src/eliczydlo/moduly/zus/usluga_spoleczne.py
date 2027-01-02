"""Składki społeczne właściciela za miesiąc: przebieg roku z limitem podstawy i kwoty ręczne."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.zus import (
    usluga_kartoteka,
    usluga_mzp,
    usluga_niezdolnosc,
    usluga_tytul,
    usluga_wplaty,
    usluga_zwolnienie,
)
from eliczydlo.moduly.zus.dane_kartoteka import RodzajSkladki, RodzajUlgi
from eliczydlo.moduly.zus.dane_mzp import DaneLimituMzp
from eliczydlo.moduly.zus.dane_spoleczne import (
    DaneCzesciMiesiaca,
    DanePodstawy,
    DaneSkladek,
    DaneStopyWypadkowej,
    RodzajPodstawy,
    SkladkiMiesiaca,
)
from eliczydlo.moduly.zus.dane_tytul import OknoPodlegania
from eliczydlo.moduly.zus.reguly_mzp import WYBOR_LIMIT_MZP
from eliczydlo.moduly.zus.reguly_spoleczne import WYBOR_CZESCI_MIESIACA, WYBOR_SKLADKI_MIESIACA
from eliczydlo.moduly.zus.usluga_stopa import dane_stopy_osoby
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def skladki_spoleczne_okresu(k: Kontekst, osoba_id: int, okres: Okres) -> tuple[SkladkiMiesiaca, ...]:
    # Jeden przebieg od stycznia każdego roku, bo suma podstaw emerytalnych i rentowych narasta w roku.
    wynik: list[SkladkiMiesiaca] = []
    for rok in range(okres.od.year, okres.do.year + 1):
        narastanie = Decimal(0)
        nieznana = False
        for miesiac in Okres.rok(rok).miesiace():
            if miesiac.od > okres.do:
                break
            skladki, narastanie, nieznana = _miesiac(k, osoba_id, miesiac, narastanie, nieznana)
            if miesiac.do >= okres.od:
                wynik.append(skladki)
    return tuple(wynik)


def skladki_spoleczne(k: Kontekst, osoba_id: int, miesiac: Okres) -> Obliczenie:
    ostatni = skladki_spoleczne_okresu(k, osoba_id, miesiac)[-1]
    if ostatni.obliczenie is None:
        raise Odmowa(
            "zus.jest_kwota_reczna",
            "Za ten miesiąc wpisano samą sumę składek.",
            "Odczytaj sumę z miesiąca albo cofnij wpis.",
            pole="miesiac",
        )
    return ostatni.obliczenie


def podstawa_czesci_miesiaca(
    k: Kontekst, podstawa: Decimal, dni_miesiaca: int, dni_zasilku: int, dzien: date,
) -> Obliczenie:
    return policz(
        WYBOR_CZESCI_MIESIACA,
        DaneCzesciMiesiaca(podstawa, dni_miesiaca, dni_miesiaca - dni_zasilku),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def _miesiac(
    k: Kontekst, osoba_id: int, miesiac: Okres, narastanie: Decimal, nieznana: bool,
) -> tuple[SkladkiMiesiaca, Decimal, bool]:
    reczna = usluga_wplaty.skladka_reczna(
        k, osoba_id=osoba_id, wspolnik_id=None, miesiac=miesiac, rodzaj=RodzajSkladki.SPOLECZNE,
    )
    if reczna is not None:
        # Kwota wpisana ręcznie nie podaje podstawy, więc suma roku od tego miesiąca jest nieznana.
        return SkladkiMiesiaca(miesiac, None, reczna), narastanie, True

    okna = usluga_tytul.podleganie(k, osoba_id, miesiac)
    skladkowe = _skladkowe(okna)
    if skladkowe and nieznana:
        raise Odmowa(
            "zus.nieznana_podstawa_reczna",
            "Kwota wpisana ręcznie nie podaje podstawy, a zbliża się limit roczny.",
            "Usuń kwotę ręczną albo wpisz składki ręcznie także za ten miesiąc.",
            pole="miesiac",
        )
    cechy = k.firma.na_dzien(miesiac.do)
    dane = _dane(k, osoba_id, miesiac, okna, skladkowe, narastanie)
    if skladkowe and dane.podstawa.rodzaj is RodzajPodstawy.MZP:
        # Limit miesięcy Małego ZUS Plus sprawdza się przed składką, by wyczerpanie dało odmowę.
        # Zaniżona składka byłaby po cichu błędna.
        policz(
            WYBOR_LIMIT_MZP,
            DaneLimituMzp(usluga_mzp.miesiace_mzp(k, osoba_id, miesiac), miesiac),
            cechy=cechy,
            na_dzien=miesiac.do,
            przepisy=k.przepisy,
        )
    obliczenie = policz(WYBOR_SKLADKI_MIESIACA, dane, cechy=cechy, na_dzien=miesiac.do, przepisy=k.przepisy)
    nowe = narastanie + obliczenie.kwota("podstawa_er_do_limitu").wartosc + _inni_platnicy(k, osoba_id, miesiac)
    return SkladkiMiesiaca(miesiac, obliczenie, None), nowe, nieznana


def _skladkowe(okna: tuple[OknoPodlegania, ...]) -> tuple[OknoPodlegania, ...]:
    # Dni zawieszone i okna bez składek emerytalnej i rentowej nie wchodzą do podstawy.
    # Dni ulgi na start nie mają podstawy, więc koniec tej ulgi w środku miesiąca nie zmienia rodzaju podstawy.
    return tuple(
        okno for okno in okna
        if not okno.zawieszone
        and (okno.er_obowiazkowe or okno.er_dobrowolne)
        and okno.ulga is not RodzajUlgi.ULGA_NA_START
    )


def _dane(
    k: Kontekst,
    osoba_id: int,
    miesiac: Okres,
    okna: tuple[OknoPodlegania, ...],
    skladkowe: tuple[OknoPodlegania, ...],
    narastanie: Decimal,
) -> DaneSkladek:
    if not skladkowe:
        # Miesiąc bez emerytalnego i rentowego: reguła zwraca zera, więc tytuł nie jest potrzebny.
        # Bez okna tytułu nie ma, więc tytuł zostaje `None`; składki i tak wychodzą zerowe.
        tytul = okna[0].rodzaj if okna else None
        brak = DanePodstawy(RodzajPodstawy.PELNA, miesiac, 0, 0, None, None, False)
        return DaneSkladek(
            tytul=tytul,
            podstawa=brak,
            er=False,
            chorobowe=any(o.chorobowe for o in okna),
            wypadkowe=any(o.wypadkowe for o in okna),
            stopa_wypadkowa=DaneStopyWypadkowej(None, None),
            podstawy_er_od_poczatku_roku=narastanie,
        )

    rodzaje = {_rodzaj_podstawy(okno.ulga) for okno in skladkowe}
    if len(rodzaje) > 1:
        raise Odmowa(
            "zus.dwie_podstawy_w_miesiacu",
            "W tym miesiącu zmienił się sposób liczenia podstawy.",
            "Wpisz kwotę składek ręcznie.",
            pole="miesiac",
        )
    rodzaj = rodzaje.pop()
    okno = skladkowe[0]
    podstawa = DanePodstawy(
        rodzaj=rodzaj,
        miesiac=miesiac,
        dni_podlegania=sum((o.okres.do - o.okres.od).days + 1 for o in skladkowe),
        dni_niezdolnosci=usluga_niezdolnosc.dni_niezdolnosci(k, osoba_id, miesiac),
        podstawa_zadeklarowana=_zadeklarowana(k, osoba_id, miesiac, okno),
        podstawa_mzp=usluga_mzp.podstawa_mzp(k, osoba_id, miesiac.od.year) if rodzaj is RodzajPodstawy.MZP else None,
        zwolniony=usluga_zwolnienie.miesiac_zwolniony(k, osoba_id, miesiac),
    )
    return DaneSkladek(
        tytul=okno.rodzaj,
        podstawa=podstawa,
        er=True,
        chorobowe=any(o.chorobowe for o in okna),
        wypadkowe=any(o.wypadkowe for o in okna),
        stopa_wypadkowa=dane_stopy_osoby(k, osoba_id, miesiac.do),
        podstawy_er_od_poczatku_roku=narastanie,
    )


def _rodzaj_podstawy(ulga: RodzajUlgi | None) -> RodzajPodstawy:
    match ulga:
        case None:
            return RodzajPodstawy.PELNA
        case RodzajUlgi.PREFERENCYJNE:
            return RodzajPodstawy.PREFERENCYJNA
        case RodzajUlgi.MZP:
            return RodzajPodstawy.MZP
        case RodzajUlgi.ULGA_NA_START:
            raise ValueError("Okna ulgi na start odfiltrowuje _skladkowe, więc tu nie dojdzie.")
        case _:
            assert_never(ulga)


def _zadeklarowana(k: Kontekst, osoba_id: int, miesiac: Okres, okno: OknoPodlegania) -> Decimal | None:
    if okno.okres_ubezpieczenia_id is not None:
        for okres in usluga_kartoteka.okresy(k, osoba_id, miesiac):
            if okres.id == okno.okres_ubezpieczenia_id:
                return okres.podstawa_deklarowana
    elif okno.okres_wspolnika_id is not None:
        for okres_wspolnika in usluga_kartoteka.okresy_wspolnika(k, osoba_id, miesiac):
            if okres_wspolnika.id == okno.okres_wspolnika_id:
                return okres_wspolnika.podstawa_deklarowana
    raise ValueError("Okno podlegania bez zapisanego okresu to błąd programu.")


def _inni_platnicy(k: Kontekst, osoba_id: int, miesiac: Okres) -> Decimal:
    # Etat i zlecenia u innych płatników liczą się do limitu rocznego tak samo jak własne podstawy.
    etat = usluga_kartoteka.podstawa_etatu(k, osoba_id, miesiac)
    zlecenia = sum((z.podstawa for z in usluga_kartoteka.zlecenia_obce(k, osoba_id, miesiac)), Decimal(0))
    return (Decimal(0) if etat is None else etat) + zlecenia
