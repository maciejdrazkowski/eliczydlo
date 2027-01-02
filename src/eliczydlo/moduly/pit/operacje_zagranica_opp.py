"""Operacje ulgi abolicyjnej i 1,5 % na OPP: tylko odczyt kwot z podanych podatków, bez zapisu."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_zagranica_opp
from eliczydlo.moduly.pit.dane_zagranica_opp import (
    OdpowiedziAbolicji,
    PytanieAbolicji,
    PytanieOpp,
    SprawdzAbolicje,
    WynikKwoty,
)
from eliczydlo.operacje.deklaracja import KolumnaWyniku, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.wybor import Gdy

# Wspólnika pytamy tylko w spółce cywilnej, bo tylko tam podatek płaci wspólnik.
_GDY_WSPOLNIK = Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,))

# Kwota przekazania istnieje tylko przy zeznaniu w terminie i zapłacie, więc warunek idzie w wyniku razem z kwotą.
_WARUNEK_OPP = (
    "Przekazanie wymaga złożenia zeznania w terminie (art. 45c ust. 1 pkt 1) "
    "i zapłaty podatku w pełnej wysokości najpóźniej w ciągu dwóch miesięcy od upływu terminu "
    "(art. 45c ust. 2)."
)


def _dzien_roku(rok: int) -> date:
    # Odczyt dotyczy całego roku, więc przepisy liczy się na jego ostatni dzień.
    return date(rok, 12, 31)


def _zdanie(w: WynikKwoty) -> str:
    return w.zdanie


def _abolicja(k: Kontekst, p: SprawdzAbolicje) -> WynikKwoty:
    obliczenie = usluga_zagranica_opp.abolicyjna_roku(
        k,
        PytanieAbolicji(
            rok=p.rok,
            wspolnik_id=p.wspolnik_id,
            podatek_proporcjonalny=p.podatek_proporcjonalny,
            podatek_z_wylaczeniem=p.podatek_z_wylaczeniem,
            odpowiedzi=OdpowiedziAbolicji(
                zrodlo_objete=p.zrodlo_objete,
                kraj_wylaczony=p.kraj_wylaczony,
                praca_poza_ladem=p.praca_poza_ladem,
            ),
        ),
    )
    kwota = obliczenie.kwota("odliczenie").wartosc
    return WynikKwoty(kwota, f"Ulga abolicyjna za rok {p.rok} wynosi {wartosc_tekst(kwota, Jednostka.ZL)}.")


def _opp(k: Kontekst, p: PytanieOpp) -> WynikKwoty:
    obliczenie = usluga_zagranica_opp.kwota_opp(k, p)
    kwota = obliczenie.kwota("kwota").wartosc
    return WynikKwoty(
        kwota,
        f"Kwota dla OPP za rok {p.rok} wynosi {wartosc_tekst(kwota, Jednostka.ZL)}. {_WARUNEK_OPP}",
    )


def _dzien_abolicji(p: SprawdzAbolicje) -> date:
    return _dzien_roku(p.rok)


def _dzien_opp(p: PytanieOpp) -> date:
    return _dzien_roku(p.rok)


_WYNIK_KWOTY = WynikKarta(zdanie=_zdanie, pola=(KolumnaWyniku(nazwa="kwota", naglowek="Kwota"),))

# Bez jawnego typu mypy nie wnioskuje typu operacji, której D jest jedną z dwóch klas poleceń.
type OperacjaZagranicyOpp = Operacja[SprawdzAbolicje, WynikKwoty, Never, Never] | Operacja[
    PytanieOpp, WynikKwoty, Never, Never
]

OPERACJE_ZAGRANICA_OPP: tuple[OperacjaZagranicyOpp, ...] = (
    Operacja(
        klucz="pit.ulga_abolicyjna",
        nazwa="Ulga abolicyjna",
        opis="Liczy ulgę za podatek zapłacony za granicą z podanych podatków. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzAbolicje,
        wykonaj=_abolicja,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
            PoleWejscia(
                nazwa="podatek_proporcjonalny",
                etykieta="Podatek od całego dochodu, według skali albo stawki liniowej",
            ),
            PoleWejscia(
                nazwa="podatek_z_wylaczeniem",
                etykieta="Podatek od tych samych dochodów przy wyłączeniu z art. 27 ust. 8",
            ),
            PoleWejscia(
                nazwa="zrodlo_objete",
                etykieta="Czy dochód pochodzi ze źródła z art. 27g ust. 1 pkt 1 albo 2?",
            ),
            PoleWejscia(
                nazwa="kraj_wylaczony",
                etykieta="Czy kraj jest na liście wyłączonych z art. 23v ust. 2?",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="praca_poza_ladem",
                etykieta=(
                    "Czy cały dochód z objętych źródeł to etat, zlecenie od firmy albo kontrakt menedżerski "
                    "wykonywany poza lądem państw? Przy działalności albo prawach autorskich odpowiedz nie, "
                    "bo wtedy limit zostaje."
                ),
            ),
        ),
        wynik=_WYNIK_KWOTY,
        dzien=_dzien_abolicji,
        dostepnosc=usluga_zagranica_opp.dostepnosc_abolicji,
    ),
    Operacja(
        klucz="pit.opp",
        nazwa="Przekazanie 1,5 % na OPP",
        opis="Liczy kwotę 1,5 % podatku przekazywaną organizacji pożytku publicznego. Nic nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PytanieOpp,
        wykonaj=_opp,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="wspolnik_id", etykieta="Wspólnik", gdy=_GDY_WSPOLNIK),
            PoleWejscia(nazwa="krs", etykieta="Numer KRS organizacji"),
            PoleWejscia(
                nazwa="wskazana_kwota",
                etykieta="Kwota wskazana w zeznaniu, bez podania liczy się najwyższą dozwoloną",
                nieobowiazkowe=True,
            ),
            PoleWejscia(nazwa="podatek_nalezny", etykieta="Podatek należny z zeznania"),
        ),
        wynik=_WYNIK_KWOTY,
        dzien=_dzien_opp,
        dostepnosc=usluga_zagranica_opp.dostepnosc_opp,
    ),
)
