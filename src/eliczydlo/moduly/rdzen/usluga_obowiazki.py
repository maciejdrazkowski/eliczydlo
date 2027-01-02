"""Usługa obowiązków: opłata za środowisko, gotówka AML, PKD 2007 i opłata za pełnomocnictwo.

Odczyty nic nie zapisują. Zapis roku opłaty za środowisko idzie w jednej transakcji: cofnięcie starych kwot
i wpisanie nowych. Gdy któryś krok odmówi, nie zostaje część zapisów.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_zaliczenie import WplataNaDlug
from eliczydlo.moduly.ordynacja.usluga_zaliczenie import stan_dlugu
from eliczydlo.moduly.rdzen import usluga_kurs, usluga_zapisy, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_obowiazki import (
    DaneGotowki,
    DanePelnomocnictwa,
    DanePkd,
    DaneSrodowiska,
    OplataRodzaju,
    RodzajKorzystania,
    SprawdzGotowke,
    SprawdzPelnomocnictwo,
    SprawdzPkd,
    SprawdzSrodowisko,
    ZapiszZlozenieSrodowiska,
)
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajZapisu, Wplata
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.moduly.rdzen.reguly_obowiazki import GOTOWKA_AML, OPLATA_PELNOMOCNICTWA, OPLATA_SRODOWISKOWA, PKD
from eliczydlo.moduly.rdzen.walidacja_spolki import wymagaj_dnia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

# Kwoty roczne zapisuje się pod rodzajem `srodowisko`, tak jak płaci się je we wpłacie.
RODZAJ_WPLATY = "srodowisko"
KOD_PROGU = "prog_uchwaly"
ZRODLO_KWOT = "użytkownik"
TERMIN_OPLATY = "rdzen.termin_oplaty_srodowiskowej"
KLUCZ_ZOBOWIAZANIA = "rdzen.srodowisko"
ENCJA_ZOBOWIAZANIA = "kwota_wpisana"
RODZAJ_ZLOZENIA = "OPLATY-SRODOWISKO"
_RODZAJE_PO_KODZIE: dict[str, RodzajKorzystania] = {rodzaj.name.lower(): rodzaj for rodzaj in RodzajKorzystania}
# Kwoty zapisane w dowolnym roku trzeba znaleźć, bo termin może wypaść w innym roku niż rok zapisu.
_WSZYSTKIE_LATA = Okres(date(1, 1, 1), date(9999, 12, 31))


def sprawdz_srodowisko(k: Kontekst, p: SprawdzSrodowisko) -> Obliczenie:
    return _oblicz_srodowisko(k, p.rok, p.oplaty, p.prog_uchwaly)


def zapisz_srodowisko(k: Kontekst, p: SprawdzSrodowisko) -> None:
    # Rok liczy się przed zapisem, żeby odmowa progu nie zostawiła w bazie części kwot.
    _oblicz_srodowisko(k, p.rok, p.oplaty, p.prog_uchwaly)
    okres = Okres.rok(p.rok)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.srodowisko_zapisz")
        # Ponowny zapis roku zastępuje wcześniejsze kwoty, więc stare czynne wiersze cofa się w tej samej transakcji.
        for wpis in usluga_zapisy.kwoty_wpisane(k, RODZAJ_WPLATY, okres):
            if wpis.okres == okres:
                usluga_zapisy.cofnij_kwote(k, wpis.id, "Zapisano kwoty roku ponownie.")
        for oplata in p.oplaty:
            usluga_zapisy.wpisz_kwote(k, RODZAJ_WPLATY, oplata.rodzaj.name.lower(), okres, oplata.kwota, ZRODLO_KWOT)
        if p.prog_uchwaly is not None:
            usluga_zapisy.wpisz_kwote(k, RODZAJ_WPLATY, KOD_PROGU, okres, p.prog_uchwaly, ZRODLO_KWOT)


def zapisz_zlozenie_srodowiska(k: Kontekst, p: ZapiszZlozenieSrodowiska) -> int:
    wymagaj_dnia(k, p.dzien_zlozenia, "dzien_zlozenia")
    # Ręczne złożenie nie ma godziny, więc zapisuje się o północy dnia, w którym je złożono.
    zlozono = datetime(p.dzien_zlozenia.year, p.dzien_zlozenia.month, p.dzien_zlozenia.day, tzinfo=WARSZAWA)
    return usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj=RODZAJ_ZLOZENIA,
            okres=str(p.rok),
            zlozono=zlozono,
            status=StatusZlozenia.WYSLANE,
            zrodlo=ZrodloZlozenia.RECZNIE,
        ),
    )


def sprawdz_gotowke(k: Kontekst, p: SprawdzGotowke) -> Obliczenie:
    kurs = p.kurs if p.kurs is not None else usluga_kurs.kurs_nbp(k, "EUR", p.dzien).kurs
    return policz(
        GOTOWKA_AML,
        DaneGotowki(kierunek=p.kierunek, kwota=p.kwota, kurs=kurs, za_towar=p.za_towar),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )


def sprawdz_pkd(k: Kontekst, p: SprawdzPkd) -> Obliczenie:
    return policz(
        PKD,
        DanePkd(zmiana_wpisu=p.zmiana_wpisu),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )


def sprawdz_oplate_pelnomocnictwa(k: Kontekst, p: SprawdzPelnomocnictwo) -> Obliczenie:
    return policz(
        OPLATA_PELNOMOCNICTWA,
        DanePelnomocnictwa(
            rodzaj=p.rodzaj,
            adresat=p.adresat,
            bliska_osoba=p.bliska_osoba,
            ubezpieczenia=p.ubezpieczenia,
            stosunki=p.stosunki,
        ),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )


def zobowiazania_srodowisko(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wynik: list[Zobowiazanie] = []
    lata = sorted({wpis.okres.od.year for wpis in usluga_zapisy.kwoty_wpisane(k, RODZAJ_WPLATY, _WSZYSTKIE_LATA)})
    for rok in lata:
        termin = k.przepisy.termin(TERMIN_OPLATY, date(rok, 12, 31))
        if not okres.od <= termin.dzien <= okres.do:
            continue
        try:
            obliczenie = _oblicz_srodowisko(k, rok, _oplaty_roku(k, rok), _prog_roku(k, rok))
        except Odmowa as odmowa:
            # Odmowa zostaje na liście, żeby użytkownik widział, że kwoty roku nie da się policzyć.
            wynik.append(
                Zobowiazanie(
                    klucz=KLUCZ_ZOBOWIAZANIA,
                    nazwa=f"Opłata za środowisko za {rok}",
                    kwota=None,
                    termin=termin,
                    encja=ENCJA_ZOBOWIAZANIA,
                    encja_id=str(rok),
                    zostalo=None,
                    zalatwiono=None,
                    powod_braku_kwoty=odmowa.opis(),
                )
            )
            continue
        zaplata = obliczenie.kwota("do_zaplaty").wartosc
        bez_wykazu = obliczenie.ustalenie("bez_wykazu").wartosc
        # Rok bez zapłaty i bez wykazu nie ma pozycji na liście.
        if zaplata == 0 and bez_wykazu is True:
            continue
        wplaty_roku = _czynne_wplaty(k, rok)
        if zaplata > 0:
            zostalo: Decimal | None = stan_dlugu(
                k,
                zaplata,
                termin.dzien,
                tuple(WplataNaDlug(dzien=wplata.data, kwota=wplata.kwota) for wplata in wplaty_roku),
                k.zegar.dzis(),
            ).pozostalo
            kwota: Decimal | None = zaplata
            nazwa = f"Opłata za środowisko za {rok}"
        else:
            zostalo = None
            kwota = None
            nazwa = f"Wykaz opłat za środowisko za {rok}"
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_ZOBOWIAZANIA,
                nazwa=nazwa,
                kwota=kwota,
                termin=termin,
                encja=ENCJA_ZOBOWIAZANIA,
                encja_id=str(rok),
                zostalo=zostalo,
                zalatwiono=_zalatwiono(k, rok, zostalo, wplaty_roku),
            )
        )
    return tuple(wynik)


def _oblicz_srodowisko(
    k: Kontekst, rok: int, oplaty: tuple[OplataRodzaju, ...], prog: Decimal | None
) -> Obliczenie:
    dzien = date(rok, 12, 31)
    return policz(
        OPLATA_SRODOWISKOWA,
        DaneSrodowiska(oplaty=oplaty, prog_uchwaly=prog),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def _oplaty_roku(k: Kontekst, rok: int) -> tuple[OplataRodzaju, ...]:
    okres = Okres.rok(rok)
    oplaty: list[OplataRodzaju] = []
    for wpis in usluga_zapisy.kwoty_wpisane(k, RODZAJ_WPLATY, okres):
        if wpis.okres != okres or wpis.kod == KOD_PROGU:
            continue
        rodzaj = _RODZAJE_PO_KODZIE.get(wpis.kod)
        if rodzaj is None:
            raise ValueError(f"W bazie jest opłata za nieznany rodzaj korzystania: {wpis.kod}.")
        oplaty.append(OplataRodzaju(rodzaj=rodzaj, kwota=wpis.kwota))
    return tuple(oplaty)


def _prog_roku(k: Kontekst, rok: int) -> Decimal | None:
    okres = Okres.rok(rok)
    for wpis in usluga_zapisy.kwoty_wpisane(k, RODZAJ_WPLATY, okres):
        if wpis.okres == okres and wpis.kod == KOD_PROGU:
            return wpis.kwota
    return None


def _czynne_wplaty(k: Kontekst, rok: int) -> tuple[Wplata, ...]:
    # Storno i wpłata, którą storno cofnął, nie liczą się do długu.
    wiersze = usluga_zapisy.wplaty(k, RODZAJ_WPLATY, rok)
    stornujace = {wiersz.koryguje_id for wiersz in wiersze if wiersz.rodzaj_zapisu is RodzajZapisu.STORNO}
    return tuple(
        wiersz
        for wiersz in wiersze
        if wiersz.rodzaj_zapisu is not RodzajZapisu.STORNO and wiersz.id not in stornujace
    )


def _zalatwiono(k: Kontekst, rok: int, zostalo: Decimal | None, wplaty_roku: tuple[Wplata, ...]) -> date | None:
    # Gdy coś zostało do zapłaty, sprawa nie jest załatwiona.
    if zostalo is not None and zostalo > 0:
        return None
    zlozone = tuple(
        z
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, RODZAJ_ZLOZENIA, str(rok))
        if z.status is not StatusZlozenia.ODRZUCONE
    )
    if not zlozone:
        return None
    dni = [min(z.zlozono for z in zlozone).astimezone(WARSZAWA).date()]
    if wplaty_roku:
        dni.append(max(wplata.data for wplata in wplaty_roku))
    return max(dni)
