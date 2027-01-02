"""Usługa decyzji organu i rat: zapis i cofnięcie, sumy dla rozliczeń, lista decyzji i zobowiązania rat. Zapis idzie w transakcji."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ordynacja import baza_decyzja as baza
from eliczydlo.moduly.ordynacja import baza_umorzenie
from eliczydlo.moduly.ordynacja import usluga_raty_stan
from eliczydlo.moduly.ordynacja.dane_decyzja import (
    DanePodzialuRaty,
    DecyzjaNaLiscie,
    DecyzjaOrganu,
    NosicielRat,
    NowaRata,
    Rata,
    RataDecyzji,
    UlgaWSplacie,
    WycofajDecyzje,
    WynikDecyzji,
    Zobowiazanie67a,
    ZapiszDecyzje,
)
from eliczydlo.moduly.ordynacja.dane_raty import WplataRaty
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.moduly.ordynacja.podstawy import OP_12_5, OP_49_1
from eliczydlo.moduly.ordynacja.reguly_decyzja import PODZIAL_RATY
from eliczydlo.moduly.ordynacja.reguly_raty import termin_po_zerwaniu
from eliczydlo.moduly.ordynacja.reguly_odsetki import OD
from eliczydlo.moduly.rdzen.usluga_osoby import osoba, osoba_wspolnika
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.decyzja_jest",
    "ordynacja.decyzja_bez_wspolnika",
    "ordynacja.decyzja_dwie_osoby",
    "ordynacja.decyzja_osoba",
    "ordynacja.raty_suma",
    "ordynacja.raty_kolejnosc",
    "ordynacja.raty_numer",
    "ordynacja.raty_sa",
    "ordynacja.kwota_raty",
    "ordynacja.odsetki_raty",
    "ordynacja.decyzja_okres",
    "ordynacja.decyzja_rodzaj",
    "ordynacja.podzial_raty_nieznany",
    "ordynacja.decyzja_ma_wplaty",
    "ordynacja.decyzja_nieznana",
    "ordynacja.rata_nieznana",
)

_WZOR_OKRESU_MIESIECZNEGO = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
_WZOR_OKRESU_ROCZNEGO = re.compile(r"[0-9]{4}")


def okres_zobowiazania(zobowiazanie: Zobowiazanie67a, okres: Okres) -> str:
    # Rozliczenia roczne mają jeden okres w roku, a kwartał zapisuje się pod swoim ostatnim miesiącem.
    if _roczne(zobowiazanie):
        return f"{okres.do.year:04d}"
    return f"{okres.do.year:04d}-{okres.do.month:02d}"


def zapisz_decyzje(k: Kontekst, p: ZapiszDecyzje) -> int:
    _sprawdz_okres(p.zobowiazanie, p.okres)
    _sprawdz_rodzaj(p.zobowiazanie, p.rodzaj)
    osoba_id = _osoba_zapisu(k, p)
    if baza.czynna_decyzja(k.conn, p.zobowiazanie, p.okres, osoba_id) is not None:
        raise Odmowa(
            "ordynacja.decyzja_jest",
            "Decyzja dla tego zobowiązania i okresu jest już zapisana.",
            "Wycofaj starą decyzję, jeśli nowa ją zastępuje.",
            pole="okres",
        )
    _sprawdz_pozycje(p.raty)
    _sprawdz_sume(p.raty, p.kwota)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "ordynacja.decyzja_zapisz")
        decyzja_id = baza.dodaj_decyzje(k.conn, p, osoba_id, k.zegar.teraz())
        zapisz_raty_w_transakcji(k, NosicielRat.DECYZJA_ORGANU, decyzja_id, p.raty)
    return decyzja_id


def zapisz_raty_w_transakcji(
    k: Kontekst, nosiciel: NosicielRat, nosiciel_id: int, raty: tuple[NowaRata, ...]
) -> tuple[Rata, ...]:
    # Wołający trzyma transakcję, bo rata bez decyzji albo bez podatku to dane bez sensu.
    wymagaj_aktywnej(k.conn, "ordynacja.raty_zapisz")
    if baza.raty_czynne(k.conn, nosiciel, nosiciel_id):
        raise Odmowa("ordynacja.raty_sa", "Raty są już zapisane.", "Najpierw je cofnij.", pole="raty")
    _sprawdz_pozycje(raty)
    teraz = k.zegar.teraz()
    for rata in raty:
        termin = k.przepisy.termin("rdzen.dzien_roboczy", rata.termin_podany).dzien
        baza.dodaj_rate(k.conn, nosiciel, nosiciel_id, rata, termin, teraz)
    return baza.raty_czynne(k.conn, nosiciel, nosiciel_id)


def raty(k: Kontekst, nosiciel: NosicielRat, nosiciel_id: int) -> tuple[Rata, ...]:
    return baza.raty_czynne(k.conn, nosiciel, nosiciel_id)


def cofnij_raty_w_transakcji(k: Kontekst, nosiciel: NosicielRat, nosiciel_id: int, powod: str) -> None:
    wymagaj_aktywnej(k.conn, "ordynacja.raty_cofnij")
    baza.cofnij_raty(k.conn, nosiciel, nosiciel_id, powod, k.zegar.teraz())


def wycofaj_decyzje(k: Kontekst, p: WycofajDecyzje) -> None:
    decyzja = baza.wczytaj_decyzje(k.conn, p.decyzja_id)
    if decyzja is None:
        raise Odmowa(
            "ordynacja.decyzja_nieznana",
            "Nie ma takiej decyzji.",
            "Odśwież listę i wybierz decyzję jeszcze raz.",
            pole="decyzja_id",
        )
    if any(_zaplacono(k, rata.id) != 0 for rata in baza.raty_czynne(k.conn, NosicielRat.DECYZJA_ORGANU, decyzja.id)):
        raise Odmowa(
            "ordynacja.decyzja_ma_wplaty",
            "Raty tej decyzji mają wpłaty.",
            "Najpierw cofnij wpłaty.",
            pole="decyzja_id",
        )
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "ordynacja.decyzja_wycofaj")
        cofnij_raty_w_transakcji(k, NosicielRat.DECYZJA_ORGANU, decyzja.id, p.powod)
        baza.wycofaj_decyzje(k.conn, decyzja.id, p.powod, k.zegar.teraz())


def objete_decyzja(
    k: Kontekst,
    zobowiazanie: Zobowiazanie67a,
    okres: Okres,
    wspolnik_id: str | None = None,
    osoba_id: int | None = None,
) -> Decimal:
    osoba_decyzji = _osoba_odczytu(k, wspolnik_id, osoba_id)
    okres_kartoteki = okres_zobowiazania(zobowiazanie, okres)
    # Umorzona należność zdejmuje się z zobowiązania także wtedy, gdy nie ma decyzji o ratach.
    razem = Decimal(0)
    for umorzenie in baza_umorzenie.czynne_umorzenia(k.conn, zobowiazanie, okres_kartoteki, osoba_decyzji):
        razem += umorzenie.naleznosc
    decyzja = baza.czynna_decyzja(k.conn, zobowiazanie, okres_kartoteki, osoba_decyzji)
    if decyzja is None:
        return razem
    for rata in baza.raty_czynne(k.conn, NosicielRat.DECYZJA_ORGANU, decyzja.id):
        obliczenie = _podzial(k, decyzja, rata, baza.wplaty_raty(k.conn, rata.id))
        razem += obliczenie.kwota("naleznosc_raty").wartosc
    return razem


def zaplacono_ratami(
    k: Kontekst,
    zobowiazanie: Zobowiazanie67a,
    okres: Okres,
    wspolnik_id: str | None = None,
    osoba_id: int | None = None,
) -> Decimal:
    decyzja = _czynna(k, zobowiazanie, okres, wspolnik_id, osoba_id)
    if decyzja is None:
        return Decimal(0)
    razem = Decimal(0)
    for rata in baza.raty_czynne(k.conn, NosicielRat.DECYZJA_ORGANU, decyzja.id):
        obliczenie = _podzial(k, decyzja, rata, baza.wplaty_raty(k.conn, rata.id))
        zaplacona = obliczenie.kwota("naleznosc_zaplacona").wartosc
        if decyzja.rodzaj is not RodzajUlgi.SKLADKA:
            # Po terminie część należności to należność raty bez długu, bo odsetki z wpłat idą poza nią.
            wynik = usluga_raty_stan.stan_po_terminie(k, rata, decyzja.termin_pierwotny, k.zegar.dzis())
            if wynik is not None:
                zaplacona = obliczenie.kwota("naleznosc_raty").wartosc - wynik[0].pozostalo
        razem += zaplacona
    return razem


def decyzje(k: Kontekst) -> WynikDecyzji:
    wiersze: list[DecyzjaNaLiscie] = []
    uwagi: list[str] = []
    for decyzja in baza.czynne_decyzje(k.conn):
        raty_decyzji = baza.raty_czynne(k.conn, NosicielRat.DECYZJA_ORGANU, decyzja.id)
        zaplacono = Decimal(0)
        nastepna: date | None = None
        do_uzupelnienia = decyzja.termin_pierwotny is None
        for rata in raty_decyzji:
            wplaty = baza.wplaty_raty(k.conn, rata.id)
            suma = _suma(wplaty)
            zaplacono += suma
            if rata.w_tym_odsetki is None:
                do_uzupelnienia = True
            if suma < rata.kwota and (nastepna is None or rata.termin < nastepna):
                nastepna = rata.termin
        if do_uzupelnienia:
            uwagi.append(f"Decyzja {decyzja.id} wymaga uzupełnienia: podziału raty albo pierwotnego terminu.")
        wiersze.append(
            DecyzjaNaLiscie(
                id=decyzja.id,
                zobowiazanie=decyzja.zobowiazanie,
                okres=decyzja.okres,
                osoba=_nazwa(k, decyzja.osoba_id),
                rodzaj=decyzja.rodzaj,
                data_decyzji=decyzja.data_decyzji,
                kwota=decyzja.kwota,
                zaplacono=zaplacono,
                nastepna_rata=nastepna,
                do_uzupelnienia=do_uzupelnienia,
            )
        )
    return WynikDecyzji(wiersze=tuple(wiersze), uwagi=tuple(uwagi))


def decyzje_ulgi(
    k: Kontekst,
    zobowiazanie: Zobowiazanie67a,
    okres: Okres,
    wspolnik_id: str | None = None,
    osoba_id: int | None = None,
) -> tuple[UlgaWSplacie, ...]:
    decyzja = _czynna(k, zobowiazanie, okres, wspolnik_id, osoba_id)
    if decyzja is None:
        return ()
    terminy = [rata.termin for rata in baza.raty_czynne(k.conn, NosicielRat.DECYZJA_ORGANU, decyzja.id)]
    if not terminy:
        return ()
    return (UlgaWSplacie(wydano=decyzja.data_decyzji, ostatni_termin=max(terminy)),)


def rata(k: Kontekst, rata_id: int) -> RataDecyzji:
    wybrana = baza.wczytaj_rate(k.conn, rata_id)
    if wybrana is None or wybrana.nosiciel is not NosicielRat.DECYZJA_ORGANU:
        raise Odmowa(
            "ordynacja.rata_nieznana",
            "Nie ma takiej raty decyzji.",
            "Odśwież listę zobowiązań i wybierz ratę jeszcze raz.",
            pole="rata_id",
        )
    decyzja = baza.wczytaj_decyzje(k.conn, wybrana.nosiciel_id)
    if decyzja is None:
        raise Odmowa(
            "ordynacja.rata_nieznana",
            "Decyzja tej raty jest wycofana.",
            "Odśwież listę zobowiązań.",
            pole="rata_id",
        )
    return RataDecyzji(
        rata=wybrana,
        liczba_rat=len(baza.raty_czynne(k.conn, NosicielRat.DECYZJA_ORGANU, decyzja.id)),
        zobowiazanie=decyzja.zobowiazanie,
        okres=decyzja.okres,
        osoba_id=decyzja.osoba_id,
        rodzaj=decyzja.rodzaj,
        termin_pierwotny=decyzja.termin_pierwotny,
        zaplacono=_zaplacono(k, rata_id),
    )


def zobowiazania_rat(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    pary = baza.raty_czynne_decyzji(k.conn)
    liczby: dict[int, int] = {}
    for _, decyzja in pary:
        liczby[decyzja.id] = liczby.get(decyzja.id, 0) + 1
    wynik: list[Zobowiazanie] = []
    dzis = k.zegar.dzis()
    for rata, decyzja in pary:
        if not okres.od <= rata.termin <= okres.do:
            continue
        # Składka zerwanego układu ZUS jest w całości wymagalna, a jej raty po zerwaniu dostają dzień po zerwaniu.
        zerwano = (
            usluga_raty_stan.zerwano_skladki(k, decyzja.id, dzis) if decyzja.rodzaj is RodzajUlgi.SKLADKA else None
        )
        zostalo, zalatwiono, powod = _stan_raty_na_liscie(k, rata, decyzja, dzis)
        nazwa = _nazwa_raty(k, rata, decyzja, liczby[decyzja.id])
        dzien = rata.termin
        if zerwano is not None and zostalo is not None and zostalo > 0 and rata.termin > zerwano:
            dzien = termin_po_zerwaniu(rata.termin, zerwano)
            nazwa += ", cała reszta jest wymagalna"
        wynik.append(
            Zobowiazanie(
                klucz="ordynacja.rata",
                nazwa=nazwa,
                kwota=rata.kwota,
                termin=Termin(
                    klucz="ordynacja.rata",
                    nazwa="Termin raty z decyzji organu",
                    najwczesniej=None,
                    dzien_ustawowy=rata.termin_podany,
                    dzien=dzien,
                    podstawy=(OP_49_1, OP_12_5),
                ),
                encja="rata",
                encja_id=str(rata.id),
                zostalo=zostalo,
                zalatwiono=zalatwiono,
                powod_braku_kwoty=powod,
            )
        )
    return tuple(wynik)


def _czynna(
    k: Kontekst,
    zobowiazanie: Zobowiazanie67a,
    okres: Okres,
    wspolnik_id: str | None,
    osoba_id: int | None,
) -> DecyzjaOrganu | None:
    osoba_decyzji = _osoba_odczytu(k, wspolnik_id, osoba_id)
    return baza.czynna_decyzja(k.conn, zobowiazanie, okres_zobowiazania(zobowiazanie, okres), osoba_decyzji)


def _osoba_odczytu(k: Kontekst, wspolnik_id: str | None, osoba_id: int | None) -> int | None:
    if wspolnik_id is not None and osoba_id is not None:
        raise Odmowa(
            "ordynacja.decyzja_dwie_osoby",
            "Podano jednocześnie wspólnika i osobę.",
            "Zostaw jedno z tych pól.",
            pole="osoba_id",
        )
    if osoba_id is not None:
        return osoba_id
    return osoba_wspolnika(k, wspolnik_id)


def _osoba_zapisu(k: Kontekst, p: ZapiszDecyzje) -> int | None:
    if p.wspolnik_id is not None and p.osoba_id is not None:
        raise Odmowa(
            "ordynacja.decyzja_dwie_osoby",
            "Podano jednocześnie wspólnika i osobę.",
            "Zostaw jedno z tych pól.",
            pole="osoba_id",
        )
    forma = k.firma.na_dzien(p.data_decyzji).forma
    if p.osoba_id is not None:
        if not (_skladkowe(p.zobowiazanie) and forma is Forma.SPOLKA_ZOO):
            raise Odmowa(
                "ordynacja.decyzja_osoba",
                "Osobę wskazuje się tylko przy składkach jedynego wspólnika spółki z o.o.",
                "Usuń wybór osoby.",
                pole="osoba_id",
            )
        return p.osoba_id
    if p.wspolnik_id is None:
        if forma is Forma.SPOLKA_CYWILNA and _wymaga_wspolnika(p.zobowiazanie):
            raise Odmowa(
                "ordynacja.decyzja_bez_wspolnika",
                "Tę należność płaci wspólnik, a nie spółka.",
                "Wybierz wspólnika z decyzji.",
                pole="wspolnik_id",
            )
        return None
    return osoba_wspolnika(k, p.wspolnik_id)


def _sprawdz_okres(zobowiazanie: Zobowiazanie67a, okres: str) -> None:
    if _roczne(zobowiazanie):
        poprawny = _WZOR_OKRESU_ROCZNEGO.fullmatch(okres) is not None
    else:
        poprawny = _WZOR_OKRESU_MIESIECZNEGO.fullmatch(okres) is not None
    if not poprawny:
        raise Odmowa(
            "ordynacja.decyzja_okres",
            "Okres nie pasuje do tego zobowiązania.",
            "Podaj rok albo miesiąc.",
            pole="okres",
        )


def _sprawdz_rodzaj(zobowiazanie: Zobowiazanie67a, rodzaj: RodzajUlgi) -> None:
    if (rodzaj is RodzajUlgi.SKLADKA) != _skladkowe(zobowiazanie):
        raise Odmowa(
            "ordynacja.decyzja_rodzaj",
            "Ten rodzaj ulgi nie pasuje do zobowiązania.",
            "Dla składek wybierz ulgę w składkach.",
            pole="rodzaj",
        )


def _sprawdz_pozycje(raty: tuple[NowaRata, ...]) -> None:
    widziane: set[int] = set()
    poprzedni: date | None = None
    for numer, rata in enumerate(raty):
        if rata.kwota <= 0:
            raise Odmowa(
                "ordynacja.kwota_raty",
                "Kwota raty musi być większa od zera.",
                "Popraw kwotę.",
                pole=f"raty.{numer}.kwota",
            )
        if rata.w_tym_odsetki < 0 or rata.w_tym_odsetki > rata.kwota:
            raise Odmowa(
                "ordynacja.odsetki_raty",
                "Odsetki nie mogą być większe od raty.",
                "Popraw podział raty.",
                pole=f"raty.{numer}.w_tym_odsetki",
            )
        if rata.nr in widziane:
            raise Odmowa(
                "ordynacja.raty_numer",
                "Numer raty się powtarza.",
                "Nadaj każdej racie inny numer.",
                pole=f"raty.{numer}.nr",
            )
        widziane.add(rata.nr)
        if poprzedni is not None and rata.termin_podany <= poprzedni:
            raise Odmowa(
                "ordynacja.raty_kolejnosc",
                "Terminy rat muszą rosnąć.",
                "Popraw daty.",
                pole=f"raty.{numer}.termin_podany",
            )
        poprzedni = rata.termin_podany


def _sprawdz_sume(raty: tuple[NowaRata, ...], kwota: Decimal) -> None:
    if not raty or sum((rata.kwota for rata in raty), Decimal(0)) != kwota:
        raise Odmowa(
            "ordynacja.raty_suma",
            "Suma rat różni się od kwoty z decyzji.",
            "Popraw kwoty rat.",
            pole="raty",
        )


def _podzial(
    k: Kontekst, decyzja: DecyzjaOrganu, rata: Rata, wplaty: tuple[WplataRaty, ...]
) -> Obliczenie:
    if rata.w_tym_odsetki is None:
        raise Odmowa(
            "ordynacja.podzial_raty_nieznany",
            "Nie wiadomo, ile w racie jest podatku, a ile odsetek.",
            "Uzupełnij decyzję na liście decyzji.",
            pole="raty",
        )
    # Dzień liczenia to ostatnia wpłata, a bez wpłat dzień decyzji, i nie wcześniej niż początek reguły.
    dzien = max(max((wplata.data for wplata in wplaty), default=decyzja.data_decyzji), OD)
    dane = DanePodzialuRaty(kwota=rata.kwota, w_tym_odsetki=rata.w_tym_odsetki, zaplacono=_suma(wplaty))
    return policz_regule(PODZIAL_RATY, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _zaplacono(k: Kontekst, rata_id: int) -> Decimal:
    return _suma(baza.wplaty_raty(k.conn, rata_id))


def _suma(wplaty: tuple[WplataRaty, ...]) -> Decimal:
    return sum((wplata.kwota for wplata in wplaty), Decimal(0))


def _stan_raty_na_liscie(
    k: Kontekst, rata: Rata, decyzja: DecyzjaOrganu, dzis: date
) -> tuple[Decimal | None, date | None, OpisOdmowy | None]:
    # Spóźniona rata bez pierwotnego terminu albo podziału nie ma kwoty, a lista pokazuje, czego brakuje.
    try:
        return (
            usluga_raty_stan.zostalo_raty(k, rata, decyzja, dzis),
            usluga_raty_stan.zalatwiono_raty(k, rata, decyzja),
            None,
        )
    except Odmowa as odmowa:
        return None, None, odmowa.opis()


def _nazwa(k: Kontekst, osoba_id: int | None) -> str | None:
    if osoba_id is None:
        return None
    dane = osoba(k, osoba_id)
    return f"{dane.imie} {dane.nazwisko}"


def _nazwa_raty(k: Kontekst, rata: Rata, decyzja: DecyzjaOrganu, liczba: int) -> str:
    nazwa = f"Rata {rata.nr} z {liczba}: {etykieta_zobowiazania(decyzja.zobowiazanie)} za {decyzja.okres}"
    if decyzja.termin_pierwotny is not None:
        nazwa += f", pierwotny termin {decyzja.termin_pierwotny:%d.%m.%Y}"
    wspolnik = _nazwa(k, decyzja.osoba_id)
    if wspolnik is not None:
        nazwa += f", wspólnik {wspolnik}"
    return nazwa


def _roczne(zobowiazanie: Zobowiazanie67a) -> bool:
    match zobowiazanie:
        case Zobowiazanie67a.DOPLATA_ZEZNANIA | Zobowiazanie67a.RYCZALT_ROCZNY | Zobowiazanie67a.CIT_ROCZNY:
            return True
        case _:
            return False


def _skladkowe(zobowiazanie: Zobowiazanie67a) -> bool:
    match zobowiazanie:
        case Zobowiazanie67a.SKLADKA_ZDROWOTNA | Zobowiazanie67a.ZUS_DRA:
            return True
        case _:
            return False


def _wymaga_wspolnika(zobowiazanie: Zobowiazanie67a) -> bool:
    # W spółce cywilnej te należności płaci wspólnik, a nie spółka.
    match zobowiazanie:
        case (
            Zobowiazanie67a.ZALICZKA_PIT
            | Zobowiazanie67a.DOPLATA_ZEZNANIA
            | Zobowiazanie67a.RYCZALT
            | Zobowiazanie67a.RYCZALT_ROCZNY
            | Zobowiazanie67a.SKLADKA_ZDROWOTNA
        ):
            return True
        case _:
            return False


def etykieta_zobowiazania(zobowiazanie: Zobowiazanie67a) -> str:
    match zobowiazanie:
        case Zobowiazanie67a.VAT:
            return "VAT"
        case Zobowiazanie67a.ZALICZKA_PIT:
            return "zaliczka PIT"
        case Zobowiazanie67a.DOPLATA_ZEZNANIA:
            return "dopłata z zeznania"
        case Zobowiazanie67a.ZALICZKA_CIT:
            return "zaliczka CIT"
        case Zobowiazanie67a.CIT_ROCZNY:
            return "CIT roczny"
        case Zobowiazanie67a.SKLADKA_ZDROWOTNA:
            return "składka zdrowotna"
        case Zobowiazanie67a.ZUS_DRA:
            return "ZUS DRA"
        case Zobowiazanie67a.RYCZALT:
            return "ryczałt"
        case Zobowiazanie67a.RYCZALT_ROCZNY:
            return "ryczałt roczny"
        case Zobowiazanie67a.PIT4:
            return "PIT-4"
        case Zobowiazanie67a.PCC:
            return "PCC"
        case Zobowiazanie67a.CIT_RYCZALT:
            return "CIT ryczałt"
        case Zobowiazanie67a.CIT_BUDYNKI:
            return "CIT od budynków"
        case Zobowiazanie67a.CIT_EXIT:
            return "CIT od wyjścia"
        case Zobowiazanie67a.CIT_ZRODLO:
            return "CIT u źródła"
        case Zobowiazanie67a.CIT_WYPLATY:
            return "CIT od wypłat"
        case _:
            assert_never(zobowiazanie)
