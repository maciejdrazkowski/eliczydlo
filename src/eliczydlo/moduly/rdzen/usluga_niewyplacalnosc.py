"""Usługa niewypłacalności i odpowiedzialności zarządu: sprawdzenie bez zapisu, ostrzeżenie w obliczeniach, koniec ostrzeżenia i zobowiązanie do wniosku.

Sprawdzenia niczego nie zapisują. Ostrzeżenie zapisuje się w transakcji razem z dziennikiem, a złożenie i oświadczenie zapisują usługi rdzenia.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import assert_never

from eliczydlo.moduly.rdzen import baza_niewyplacalnosc as baza
from eliczydlo.moduly.rdzen import usluga_zapisy, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_niewyplacalnosc import (
    DaneDecyzji,
    DaneNiewyplacalnosci,
    DaneOdpowiedzialnosci,
    KoniecOstrzezenia,
    SprawdzNiewyplacalnosc,
    SprawdzOdpowiedzialnosc,
    SprawdzTerminDecyzji,
    ZamknijOstrzezenie,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.moduly.rdzen.reguly_niewyplacalnosc import (
    KONIEC_DECYZJI_OSOBY_TRZECIEJ,
    NIEWYPLACALNOSC,
    ODPOWIEDZIALNOSC_ZARZADU,
)
from eliczydlo.moduly.rdzen.walidacja_spolki import wymagaj_dnia, wymagaj_kwoty
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.obliczenie import wczytaj_obliczenie, zapisz_obliczenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KLUCZ_ZOBOWIAZANIA = "rdzen.wniosek_o_upadlosc"
KLUCZ_TERMINU_WNIOSKU = "rdzen.termin_wniosku_o_upadlosc"
RODZAJ_UPADLOSC = "UPADLOSC"
RODZAJ_OSWIADCZENIA = "niewyplacalnosc"
WARTOSC_USTALA = "ustala"
_TABELA = "obliczenie_zapisane"
# Oświadczenie o ustaniu nie ma dnia w kluczu, więc szuka się go po numerze ostrzeżenia we wszystkich dniach.
_WSZYSTKIE_DNI = Okres(od=date(1900, 1, 1), do=date(2999, 12, 31))

# Kody odmów usługi. Kody reguł zgłasza `reguly_niewyplacalnosc.KODY_ODMOW`.
KODY_ODMOW: tuple[str, ...] = (
    "rdzen.brak_podstawy_upadlosci",
    "rdzen.brak_ostrzezenia",
)


def sprawdz_niewyplacalnosc(k: Kontekst, p: SprawdzNiewyplacalnosc) -> Obliczenie:
    for pole, kwota in (("dlugi", p.dlugi), ("majatek", p.majatek)):
        if kwota is not None:
            wymagaj_kwoty(kwota, pole)
    return policz(
        NIEWYPLACALNOSC,
        DaneNiewyplacalnosci(
            najstarszy_termin=p.najstarszy_termin,
            utrata_zdolnosci=p.utrata_zdolnosci,
            dlugi=p.dlugi,
            majatek=p.majatek,
            przewaga_od=p.przewaga_od,
        ),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )


def zapisz_ostrzezenie(k: Kontekst, p: SprawdzNiewyplacalnosc) -> int:
    wymagaj_dnia(k, p.dzien, "dzien")
    obliczenie = sprawdz_niewyplacalnosc(k, p)
    if not _bool(obliczenie, "niewyplacalny"):
        raise Odmowa(
            kod="rdzen.brak_podstawy_upadlosci",
            komunikat="Z tych danych nie wynika obowiązek wniosku.",
            co_dalej="Nic nie trzeba zapisywać.",
        )
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.niewyplacalnosc_zapisz")
        obliczenie_id = zapisz_obliczenie(
            k.conn,
            obliczenie,
            rodzaj=baza.RODZAJ_OSTRZEZENIA,
            okres=Okres(od=p.dzien, do=p.dzien),
            teraz=k.zegar.teraz(),
        )
        dziennik.zapisz(k, "rdzen.niewyplacalnosc_zapisz", _TABELA, obliczenie_id, None, p)
    return obliczenie_id


def zamknij_ostrzezenie(k: Kontekst, p: ZamknijOstrzezenie) -> None:
    if not baza.jest_ostrzezenie(k.conn, p.obliczenie_id):
        raise Odmowa(
            kod="rdzen.brak_ostrzezenia",
            komunikat="Nie ma takiego ostrzeżenia.",
            co_dalej="Wybierz ostrzeżenie z listy.",
            pole="obliczenie_id",
        )
    wymagaj_dnia(k, p.dzien, "dzien")
    match p.sposob:
        case KoniecOstrzezenia.WNIOSEK_ZLOZONY:
            usluga_zlozenia.zapisz_zlozenie(
                k,
                NoweZlozenie(
                    kanal=KanalZlozenia.URZAD,
                    rodzaj=RODZAJ_UPADLOSC,
                    okres=_okres_ostrzezenia(p.obliczenie_id),
                    zlozono=_poczatek_dnia(p.dzien),
                    status=StatusZlozenia.WYSLANE,
                    zrodlo=ZrodloZlozenia.RECZNIE,
                ),
            )
        case KoniecOstrzezenia.STAN_USTAL:
            usluga_zapisy.zapisz_oswiadczenie(
                k,
                RODZAJ_OSWIADCZENIA,
                str(p.obliczenie_id),
                Okres(od=p.dzien, do=p.dzien),
                WARTOSC_USTALA,
                p.dzien,
            )
        case _ as nieznany:
            assert_never(nieznany)


def zobowiazania_niewyplacalnosc(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    # Liczy się najnowsze ostrzeżenie, bo kolejne zastępuje wcześniejsze w tej samej sprawie.
    numer = baza.najnowsze_ostrzezenie(k.conn)
    if numer is None:
        return ()
    obliczenie = wczytaj_obliczenie(k.conn, numer)
    # Obliczenie bez śladu (przeniesione) nie ma terminu, więc nie tworzy pozycji.
    if obliczenie is None:
        return ()
    termin = obliczenie.termin(KLUCZ_TERMINU_WNIOSKU)
    if termin is None or not okres.od <= termin.dzien <= okres.do:
        return ()
    return (
        Zobowiazanie(
            klucz=KLUCZ_ZOBOWIAZANIA,
            nazwa="Wniosek o ogłoszenie upadłości",
            kwota=None,
            termin=termin,
            encja=_TABELA,
            encja_id=str(numer),
            zalatwiono=_zalatwiono(k, numer),
        ),
    )


def sprawdz_odpowiedzialnosc(k: Kontekst, p: SprawdzOdpowiedzialnosc) -> Obliczenie:
    wymagaj_kwoty(p.kwota, "kwota")
    return policz(
        ODPOWIEDZIALNOSC_ZARZADU,
        DaneOdpowiedzialnosci(
            rodzaj=p.rodzaj,
            kwota=p.kwota,
            egzekucja_bezskuteczna=p.egzekucja_bezskuteczna,
            w_kadencji=p.w_kadencji,
            wniosek_albo_restrukturyzacja_w_czasie=p.wniosek_albo_restrukturyzacja_w_czasie,
            bez_winy=p.bez_winy,
            bez_szkody=p.bez_szkody,
            wskazano_mienie=p.wskazano_mienie,
            egzekucja_przez_zarzad=p.egzekucja_przez_zarzad,
            byly_czlonek=p.byly_czlonek,
            postepowanie_po_odejsciu=p.postepowanie_po_odejsciu,
            dlug_nie_istnieje=p.dlug_nie_istnieje,
        ),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )


def sprawdz_termin_decyzji(k: Kontekst, p: SprawdzTerminDecyzji) -> Obliczenie:
    return policz(
        KONIEC_DECYZJI_OSOBY_TRZECIEJ,
        DaneDecyzji(),
        cechy=k.firma.na_dzien(p.termin_platnosci),
        na_dzien=p.termin_platnosci,
        przepisy=k.przepisy,
    )


def _zalatwiono(k: Kontekst, numer: int) -> date | None:
    # Odrzucone złożenie nie załatwia wniosku, a liczy się najwcześniejszy dzień z pozostałych.
    dni = [
        z.zlozono.astimezone(WARSZAWA).date()
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, RODZAJ_UPADLOSC, _okres_ostrzezenia(numer))
        if z.status is not StatusZlozenia.ODRZUCONE
    ]
    dni.extend(
        wpis.od
        for wpis in usluga_zapisy.oswiadczenia(k, RODZAJ_OSWIADCZENIA, _WSZYSTKIE_DNI)
        if wpis.kod == str(numer) and wpis.wartosc == WARTOSC_USTALA
    )
    return min(dni, default=None)


def _okres_ostrzezenia(numer: int) -> str:
    # Złożenie wiąże się z ostrzeżeniem przez numer, bo ostrzeżenie nie ma dnia, który by je odróżnił.
    return f"niewyplacalnosc:{numer}"


def _poczatek_dnia(dzien: date) -> datetime:
    # Ręczne złożenie nie ma godziny, więc zapisuje się o północy dnia, w którym je złożono.
    return datetime(dzien.year, dzien.month, dzien.day, tzinfo=WARSZAWA)


def _bool(obliczenie: Obliczenie, klucz: str) -> bool:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} nie jest prawdą ani fałszem, to błąd programu.")
    return wartosc
