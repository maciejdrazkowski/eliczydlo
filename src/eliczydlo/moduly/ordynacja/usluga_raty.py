"""Usługa wpłat na raty i stanu raty: zapis, storno i poprawka wpłaty, stan i odsetki raty, uzupełnienie decyzji, umowa z ZUS."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ordynacja import baza_decyzja, baza_raty, usluga_decyzja, usluga_raty_dra, usluga_raty_stan
from eliczydlo.moduly.ordynacja.dane_decyzja import NosicielRat, Rata, RataDecyzji, Zobowiazanie67a
from eliczydlo.moduly.ordynacja.dane_raty import (
    CofnijWplateRaty,
    DaneRaty,
    KwotyRaty,
    PoprawWplateRaty,
    UmowaRatZus,
    UzupelnijDecyzje,
    WplataRaty,
    ZaplacRate,
)
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
from eliczydlo.moduly.ordynacja.dane_zaliczenie import WplataNaDlug
from eliczydlo.moduly.ordynacja.reguly_odsetki import OD
from eliczydlo.moduly.ordynacja.reguly_raty import STAN_RATY
from eliczydlo.moduly.ordynacja.usluga_odsetki import odsetki_za_zwloke
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_po
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.data_z_przyszlosci",
    "ordynacja.wplata_raty_niedodatnia",
    "ordynacja.wplata_raty_nieznana",
    "ordynacja.rata_lokalna",
    "ordynacja.stan_raty_skladka",
    "ordynacja.odsetki_raty_skladka",
    "ordynacja.brak_terminu_pierwotnego",
    "ordynacja.decyzja_uzupelniona",
    *usluga_raty_dra.KODY_ODMOW,
)

TABELA_WPLAT = baza_raty.TABELA_WPLAT
# Przedrostek rodzaju wpłaty PCC: rodzaj ma postać `pcc:<czynność>`, więc liczy się każdy rodzaj z tym przedrostkiem.
PRZEDROSTEK_PCC = "pcc:"


def rodzaje_wplat(z: Zobowiazanie67a) -> tuple[str, ...]:
    match z:
        case Zobowiazanie67a.VAT:
            return ("vat",)
        case Zobowiazanie67a.PIT4:
            return ("pit4",)
        case Zobowiazanie67a.PCC:
            return (PRZEDROSTEK_PCC,)
        case Zobowiazanie67a.ZALICZKA_PIT:
            return ("pit_zaliczka",)
        case Zobowiazanie67a.DOPLATA_ZEZNANIA:
            return ("pit_roczny",)
        case Zobowiazanie67a.RYCZALT:
            return ("ryczalt",)
        case Zobowiazanie67a.RYCZALT_ROCZNY:
            return ("ryczalt_roczny",)
        case Zobowiazanie67a.ZALICZKA_CIT:
            return ("cit_zaliczka",)
        case Zobowiazanie67a.CIT_ROCZNY:
            return ("cit_roczny",)
        case Zobowiazanie67a.CIT_BUDYNKI:
            return ("cit_budynki",)
        case Zobowiazanie67a.CIT_EXIT:
            return ("cit_exit",)
        case Zobowiazanie67a.CIT_WYPLATY:
            return ("cit_wyplaty_wspolnikow",)
        case Zobowiazanie67a.CIT_ZRODLO:
            return ("cit_zrodlo",)
        case Zobowiazanie67a.CIT_RYCZALT:
            return (
                "cit_estonski_podzial",
                "cit_estonski_miesieczny",
                "cit_estonski_zmiana_wartosci",
                "cit_estonski_nieujawnione",
                "cit_estonski_zysk_netto",
                "cit_estonski_rozdysponowanie",
            )
        case Zobowiazanie67a.SKLADKA_ZDROWOTNA:
            return ("zus_zdrowotna",)
        case Zobowiazanie67a.ZUS_DRA:
            return ("zus_spoleczne", "zus_zdrowotna", "zus_fp_fs", "zus_platnika", "zus_bez_podzialu")
        case _:
            assert_never(z)


def stan_raty(k: Kontekst, rata_id: int, na: date, kwoty: KwotyRaty | None = None) -> Obliczenie:
    """Stan raty na dzień `na`. `kwoty` podaje tylko `zus` dla raty składki; dla podatku liczy to usługa."""
    rata = _rata(k, rata_id)
    if rata.rodzaj is RodzajUlgi.SKLADKA:
        if kwoty is None:
            raise Odmowa(
                "ordynacja.stan_raty_skladka",
                "Stan raty składek liczy się według zasad ZUS.",
                "Sprawdź ratę na liście terminów.",
                pole="rata_id",
            )
    elif kwoty is not None:
        raise ValueError("Kwoty składki podaje się tylko dla raty składki.")
    dzien = max(na, OD)
    return policz_regule(
        STAN_RATY,
        _dane_raty(k, rata, na, kwoty),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def wplaty_raty(k: Kontekst, rata_id: int) -> tuple[WplataRaty, ...]:
    return baza_raty.wplaty_czynne(k.conn, rata_id)


def zaplac_rate(k: Kontekst, p: ZaplacRate) -> WplataRaty:
    _sprawdz_wplate(k, p.data, p.kwota)
    rata = _rata(k, p.rata_id)
    if not p.mimo_wplaty:
        _sprawdz_rejestr(k, rata, p)
    uwaga = usluga_raty_dra.sprawdz_podzial(
        k, rata, baza_raty.wplaty_czynne(k.conn, p.rata_id), p.kwota, p.data, p.skladki
    )
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "ordynacja.rata_zaplac")
        wplata_id = baza_raty.dodaj_wplate(k.conn, p.rata_id, p.data, p.kwota, k.zegar.teraz())
        usluga_raty_dra.zapisz_podzial(k, wplata_id, p.skladki)
        wynik = WplataRaty(id=wplata_id, rata_id=p.rata_id, data=p.data, kwota=p.kwota, uwaga=uwaga)
        dziennik.zapisz(k, "ordynacja.rata_zaplac", TABELA_WPLAT, wplata_id, None, wynik)
    return wynik


def cofnij_wplate_raty(k: Kontekst, p: CofnijWplateRaty) -> int:
    wplata = _czynna_wplata(k, p.wplata_id)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "ordynacja.rata_wplata_cofnij")
        storno_id = baza_raty.storno_wplaty(k.conn, wplata.id, p.powod, k.zegar.teraz())
        usluga_raty_dra.storno_podzialu(k, wplata.id, storno_id, p.powod)
        dziennik.zapisz(k, "ordynacja.rata_wplata_cofnij", TABELA_WPLAT, storno_id, wplata, None, powod=p.powod)
    return storno_id


def popraw_wplate_raty(k: Kontekst, p: PoprawWplateRaty) -> int:
    wplata = _czynna_wplata(k, p.wplata_id)
    _sprawdz_wplate(k, p.data, p.kwota)
    # Poprawiana wpłata zostaje poza sumą, bo jej kwota idzie do nowej wpłaty.
    inne = tuple(w for w in baza_raty.wplaty_czynne(k.conn, wplata.rata_id) if w.id != wplata.id)
    uwaga = usluga_raty_dra.sprawdz_podzial(k, _rata(k, wplata.rata_id), inne, p.kwota, p.data, p.skladki)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "ordynacja.rata_wplata_popraw")
        storno_id = baza_raty.storno_wplaty(k.conn, wplata.id, p.powod, teraz)
        usluga_raty_dra.storno_podzialu(k, wplata.id, storno_id, p.powod)
        poprawka_id = baza_raty.poprawka_wplaty(k.conn, wplata.id, wplata.rata_id, p.data, p.kwota, p.powod, teraz)
        usluga_raty_dra.zapisz_podzial(k, poprawka_id, p.skladki)
        poprawka = WplataRaty(id=poprawka_id, rata_id=wplata.rata_id, data=p.data, kwota=p.kwota, uwaga=uwaga)
        dziennik.zapisz(k, "ordynacja.rata_wplata_popraw", TABELA_WPLAT, poprawka_id, wplata, poprawka, powod=p.powod)
    return poprawka_id


def odsetki_raty(k: Kontekst, z: Zobowiazanie, na: date) -> Obliczenie:
    """Odsetki od raty na dzień `na`, z kwotą `odsetki` do zapłaty. Zero, gdy rata nie jest po terminie."""
    rata = _rata(k, int(z.encja_id))
    if rata.rodzaj is RodzajUlgi.SKLADKA:
        raise Odmowa(
            "ordynacja.odsetki_raty_skladka",
            "Odsetki od składek liczy się według zasad ZUS.",
            "Sprawdź zaległość na liście składek.",
            pole="rata_id",
        )
    wynik = usluga_raty_stan.stan_po_terminie(k, rata.rata, rata.termin_pierwotny, na)
    if wynik is None:
        # Rata zapłacona w terminie albo `na` nie jest po terminie: odsetek nie ma.
        return odsetki_za_zwloke(k, Decimal(0), dzien_po(na), na)
    dlug, _ = wynik
    # Obliczenia przeplatają odcinki odsetek z zaliczeniami wpłat, więc bierze się ostatni odcinek z kwotą `odsetki`.
    for obliczenie in reversed(dlug.obliczenia):
        if any(kwota.klucz == "odsetki" for kwota in obliczenie.kwoty):
            return obliczenie
    raise ValueError("Stan długu po terminie bez odcinka odsetek to błąd programu.")


def uzupelnij_decyzje(k: Kontekst, p: UzupelnijDecyzje) -> None:
    decyzja = baza_decyzja.wczytaj_decyzje(k.conn, p.decyzja_id)
    if decyzja is None:
        raise Odmowa(
            "ordynacja.decyzja_nieznana",
            "Nie ma takiej decyzji.",
            "Odśwież listę i wybierz decyzję jeszcze raz.",
            pole="decyzja_id",
        )
    raty = baza_decyzja.raty_czynne(k.conn, NosicielRat.DECYZJA_ORGANU, decyzja.id)
    brakuje = decyzja.termin_pierwotny is None or any(rata.w_tym_odsetki is None for rata in raty)
    if not brakuje:
        raise Odmowa(
            "ordynacja.decyzja_uzupelniona",
            "Ta decyzja nie ma brakujących danych.",
            "Wycofaj ją i wpisz ponownie, jeśli jest błędna.",
            pole="decyzja_id",
        )
    for odsetki in p.odsetki_rat:
        rata = _rata_o_numerze(raty, odsetki.nr)
        if odsetki.w_tym_odsetki < 0 or odsetki.w_tym_odsetki > rata.kwota:
            raise Odmowa(
                "ordynacja.odsetki_raty",
                "Odsetki nie mogą być większe od raty.",
                "Popraw podział raty.",
                pole="odsetki_rat",
            )
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "ordynacja.decyzja_uzupelnij")
        # Uzupełnia się tylko puste pola, a wpisane wartości zostają.
        if decyzja.termin_pierwotny is None and p.termin_pierwotny is not None:
            baza_raty.uzupelnij_termin_pierwotny(k.conn, decyzja.id, p.termin_pierwotny)
        for odsetki in p.odsetki_rat:
            rata = _rata_o_numerze(raty, odsetki.nr)
            if rata.w_tym_odsetki is None:
                baza_raty.uzupelnij_odsetki_raty(k.conn, rata.id, odsetki.w_tym_odsetki)
        dziennik.zapisz(k, "ordynacja.decyzja_uzupelnij", "decyzja_organu", decyzja.id, None, p)


def umowa_rat_zus(
    k: Kontekst,
    zobowiazanie: Zobowiazanie67a,
    okres: Okres,
    na: date,
    wspolnik_id: str | None = None,
    osoba_id: int | None = None,
) -> UmowaRatZus | None:
    decyzja = usluga_decyzja._czynna(k, zobowiazanie, okres, wspolnik_id, osoba_id)
    if decyzja is None:
        return None
    zerwano = usluga_raty_stan.zerwano_skladki(k, decyzja.id, na) if decyzja.rodzaj is RodzajUlgi.SKLADKA else None
    return UmowaRatZus(
        wniosek=baza_raty.wniosek_decyzji(k.conn, decyzja.id),
        zerwana=zerwano is not None and na > zerwano,
    )


def _sprawdz_wplate(k: Kontekst, data: date, kwota: Decimal) -> None:
    if data > k.zegar.dzis():
        raise Odmowa(
            "ordynacja.data_z_przyszlosci",
            "Data wpłaty jest późniejsza niż dzisiaj.",
            "Zapisz wpłatę po jej wykonaniu.",
            pole="data",
        )
    if kwota <= 0:
        raise Odmowa(
            "ordynacja.wplata_raty_niedodatnia",
            "Wpłata musi być większa od zera.",
            "Popraw kwotę.",
            pole="kwota",
        )


def _sprawdz_rejestr(k: Kontekst, rata: RataDecyzji, p: ZaplacRate) -> None:
    # Ta sama wpłata może już być w rejestrze wpłat: suma wierszy tego rodzaju z dnia, okresu i osoby równa kwocie.
    suma = sum(
        (
            kwota
            for rodzaj, kwota in baza_raty.wplaty_rejestru_dnia(k.conn, p.data, rata.okres, rata.osoba_id)
            if _rodzaj_dotyczy(rata.zobowiazanie, rodzaj)
        ),
        Decimal(0),
    )
    if suma == p.kwota:
        raise Odmowa(
            "ordynacja.wplata_juz_zapisana",
            "Taka wpłata jest już w rejestrze wpłat.",
            "Wycofaj ją tam albo potwierdź, że to druga wpłata.",
            pole="kwota",
        )


def _rodzaj_dotyczy(z: Zobowiazanie67a, rodzaj: str) -> bool:
    # Przedrostek z dwukropkiem (`pcc:`) pasuje do każdego rodzaju z tym początkiem, np. `pcc:12`.
    return any(rodzaj.startswith(w) if w.endswith(":") else rodzaj == w for w in rodzaje_wplat(z))


def _rata(k: Kontekst, rata_id: int) -> RataDecyzji:
    wiersz = baza_decyzja.wczytaj_rate(k.conn, rata_id)
    if wiersz is None:
        raise Odmowa(
            "ordynacja.rata_nieznana",
            "Nie ma takiej raty.",
            "Odśwież listę zobowiązań i wybierz ratę jeszcze raz.",
            pole="rata_id",
        )
    if wiersz.nosiciel is NosicielRat.PODATEK_LOKALNY:
        raise Odmowa(
            "ordynacja.rata_lokalna",
            "To rata podatku lokalnego.",
            "Zapisz zapłatę na liście podatków lokalnych.",
            pole="rata_id",
        )
    return usluga_decyzja.rata(k, rata_id)


def _czynna_wplata(k: Kontekst, wplata_id: int) -> WplataRaty:
    wplata = baza_raty.wczytaj_wplate_czynna(k.conn, wplata_id)
    if wplata is None:
        raise Odmowa(
            "ordynacja.wplata_raty_nieznana",
            "Nie ma czynnej wpłaty na ratę o tym numerze.",
            "Odśwież listę wpłat i wybierz wpłatę jeszcze raz.",
            pole="wplata_id",
        )
    return wplata


def _rata_o_numerze(raty: tuple[Rata, ...], nr: int) -> Rata:
    for rata in raty:
        if rata.nr == nr:
            return rata
    raise Odmowa(
        "ordynacja.rata_nieznana",
        "Ta decyzja nie ma raty o tym numerze.",
        "Popraw numer raty.",
        pole="odsetki_rat",
    )


def _dane_raty(k: Kontekst, rata: RataDecyzji, na: date, kwoty: KwotyRaty | None) -> DaneRaty:
    r = rata.rata
    if r.w_tym_odsetki is None:
        raise Odmowa(
            "ordynacja.podzial_raty_nieznany",
            "Nie wiadomo, ile w racie jest podatku, a ile odsetek.",
            "Uzupełnij decyzję na liście decyzji.",
            pole="raty",
        )
    wplaty = baza_raty.wplaty_czynne(k.conn, r.id)
    if rata.rodzaj is RodzajUlgi.SKLADKA:
        zerwano = usluga_raty_stan.zerwano_skladki(k, r.nosiciel_id, na)
    else:
        kwoty = _kwoty_po_terminie(k, rata, na)
        zerwano = None
    return DaneRaty(
        kwota=r.kwota,
        w_tym_odsetki=r.w_tym_odsetki,
        rodzaj=rata.rodzaj,
        termin=r.termin,
        termin_pierwotny=rata.termin_pierwotny,
        wplaty=tuple(WplataNaDlug(dzien=wplata.data, kwota=wplata.kwota) for wplata in wplaty),
        zerwano=zerwano,
        na=na,
        kwoty=kwoty,
    )


def _kwoty_po_terminie(k: Kontekst, rata: RataDecyzji, na: date) -> KwotyRaty | None:
    # Po terminie pozostała kwota i należność idą z długu raty (art. 49 § 2, art. 55 § 2); przed terminem liczy je reguła.
    wynik = usluga_raty_stan.stan_po_terminie(k, rata.rata, rata.termin_pierwotny, na)
    if wynik is None:
        return None
    dlug, reszta = wynik
    return KwotyRaty(pozostalo=dlug.pozostalo + reszta, naleznosc_pozostala=dlug.pozostalo)
