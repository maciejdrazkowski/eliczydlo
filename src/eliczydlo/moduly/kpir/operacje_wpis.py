"""Operacje wpisów KPiR: storno wpisu i uzupełnienie numeru. Bez reguł, SQL i sieci."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.kpir import usluga_wpis
from eliczydlo.moduly.kpir.dane_wpis import PodgladStorna, StornujWpis, UzupelnijNumer, WynikWpisu
from eliczydlo.moduly.kpir.usluga_obowiazek import dostepnosc_ksiegi
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.transakcja import transakcja


def _stornuj(k: Kontekst, p: StornujWpis) -> WynikWpisu:
    with transakcja(k.conn):
        usluga_wpis.sprawdz_zrodlo_do_storna(k, p.wpis_id)
        storno_id = usluga_wpis.dopisz_storno(k, p)
        return usluga_wpis.wynik_wpisu(k.conn, storno_id)


def _uzupelnij(k: Kontekst, p: UzupelnijNumer) -> WynikWpisu:
    with transakcja(k.conn):
        usluga_wpis.uzupelnij_numer(k, p)
        return usluga_wpis.wynik_wpisu(k.conn, p.wpis_id)


type OperacjaWpisu = Operacja[StornujWpis, WynikWpisu, Never, PodgladStorna] | Operacja[
    UzupelnijNumer, WynikWpisu, Never, Never
]

OPERACJE: tuple[OperacjaWpisu, ...] = (
    Operacja(
        klucz="kpir.stornuj_wpis",
        nazwa="Storno wpisu KPiR",
        opis="Odwraca wpis w księdze do zera. Poprawka to storno i nowy wpis.",
        skutek=Skutek.ZAPIS,
        polecenie=StornujWpis,
        wykonaj=_stornuj,
        pola=(
            PoleWejscia(nazwa="wpis_id", etykieta="Wpis"),
            PoleWejscia(nazwa="data_ujecia", etykieta="Dzień storna"),
            PoleWejscia(nazwa="powod", etykieta="Powód storna"),
        ),
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_wpis.podglad_storna,
            pytanie=lambda p: f"Stornować wpis „{p.opis}” z {p.dzien}?",
            dane=(
                KolumnaWyniku("opis", "Opis"),
                KolumnaWyniku("dzien", "Dzień storna"),
                KolumnaWyniku("kwoty", "Kwoty wpisu"),
            ),
            przycisk="Stornuj wpis",
        ),
        wynik=WynikKarta(lambda w: f"Storno zapisano jako pozycję {w.lp} z {w.rok}."),
        cofniecie="Storna nie cofniesz. Zapisz wpis jeszcze raz.",
        dzien=lambda p: p.data_ujecia,
        dostepnosc=dostepnosc_ksiegi,
    ),
    Operacja(
        klucz="kpir.uzupelnij_numer",
        nazwa="Uzupełnij numer dowodu",
        opis="Dopisuje numer KSeF albo numer dowodu, który był pusty. Kwoty się nie zmieniają.",
        skutek=Skutek.ZAPIS,
        polecenie=UzupelnijNumer,
        wykonaj=_uzupelnij,
        pola=(
            PoleWejscia(nazwa="wpis_id", etykieta="Wpis"),
            PoleWejscia(nazwa="numer_ksef", etykieta="Numer KSeF", nieobowiazkowe=True),
            PoleWejscia(nazwa="numer_dowodu", etykieta="Numer dowodu", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(lambda w: f"Uzupełniono numer wpisu {w.lp} z {w.rok}."),
        cofniecie="Numeru nie zmienisz. Błędny wpis stornuj.",
    ),
)
