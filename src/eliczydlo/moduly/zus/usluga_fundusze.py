"""Usługa Funduszu Pracy i FS właściciela: rachunek za miesiąc, zapis i cofnięcie podstawy, gdy składki są wpisane ręcznie."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy
from eliczydlo.moduly.zus import (
    usluga_kartoteka,
    usluga_niezdolnosc,
    usluga_spoleczne,
    usluga_tytul,
    usluga_zaplata,
    usluga_zwolnienie,
)
from eliczydlo.moduly.zus.dane_fundusze import (
    CofnijPodstawe,
    DaneFunduszy,
    FunduszeWlasciciela,
    Plec,
    ZapiszPodstaweFp,
)
from eliczydlo.moduly.zus.dane_kartoteka import SkutekZapisu, WynikZapisu
from eliczydlo.moduly.zus.dane_tytul import OknoPodlegania
from eliczydlo.moduly.zus.reguly_fundusze import WYBOR_FUNDUSZE_WLASCICIELA
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

# Rodzaj i kod kwoty wpisanej, pod którymi trzyma się podstawę FP i FS za miesiąc.
RODZAJ_PODSTAWY_FP = "zus.podstawa_fp"
KOD_PODSTAWY_FP = "podstawa"
ZRODLO_RECZNE = "reczne"
# Ten sam kod co w `rdzen.usluga_zapisy`, żeby cofnięcie nieistniejącego wpisu zgłaszało jedną odmowę.
KOD_WPISU_NIE_MA = "rdzen.wpisu_nie_ma"


def fundusze_wlasciciela(k: Kontekst, osoba_id: int, miesiac: Okres) -> FunduszeWlasciciela:
    # Podstawę liczy się pierwszą, bo brak podstawy przy ręcznej kwocie składek jest odmową przed resztą.
    podstawa_er = _podstawa_er(k, osoba_id, miesiac)
    osoba = usluga_osoby.osoba(k, osoba_id)
    okna = usluga_tytul.podleganie(k, osoba_id, miesiac)
    niezdolne = usluga_niezdolnosc.dni_niezdolnosci_zbior(k, osoba_id, miesiac)
    dane = DaneFunduszy(
        podstawa_er=podstawa_er,
        inne_podstawy=_inne_podstawy(k, osoba_id, miesiac),
        dni_podstawy=dni_er_podstawy(okna, niezdolne),
        miesiac=miesiac,
        er_obowiazkowe=any(okno.er_obowiazkowe and not okno.zawieszone for okno in okna),
        zwolniony=usluga_zwolnienie.miesiac_zwolniony(k, osoba_id, miesiac),
        plec=_plec(osoba.kobieta),
        data_urodzenia=osoba.data_urodzenia,
    )
    obliczenie = policz(
        WYBOR_FUNDUSZE_WLASCICIELA,
        dane,
        cechy=k.firma.na_dzien(miesiac.do),
        na_dzien=miesiac.do,
        przepisy=k.przepisy,
    )
    return FunduszeWlasciciela(osoba_id, miesiac, obliczenie)


def dni_er_podstawy(okna: tuple[OknoPodlegania, ...], niezdolne: set[date]) -> int:
    """Dni miesiąca z obowiązkowym E i R, bez dni zawieszonych i dni niezdolności z zasiłkiem.

    Każdy dzień odejmuje się raz, nawet gdy jest jednocześnie zawieszony i niezdolny. Zawieszona część miesiąca
    nie ma podstawy, nawet gdy okno ma obowiązkowe E i R.
    """
    er: set[date] = set()
    zawieszone: set[date] = set()
    for okno in okna:
        dni = _dni_okresu(okno.okres)
        if okno.zawieszone:
            zawieszone |= dni
        elif okno.er_obowiazkowe:
            er |= dni
    return len(er - zawieszone - niezdolne)


def podglad_podstawa_fp_zapisz(k: Kontekst, p: ZapiszPodstaweFp) -> SkutekZapisu:
    if p.podstawa < 0:
        raise Odmowa(
            "zus.podstawa_fp_ujemna",
            "Podstawa nie może być ujemna.",
            "Wpisz zero albo kwotę dodatnią.",
            pole="podstawa",
        )
    usluga_osoby.osoba(k, p.osoba_id)
    skutek = usluga_zaplata.skutek_zmiany(k, p.osoba_id, p.miesiac)
    wpisana = usluga_zapisy.kwota_wpisana(k, RODZAJ_PODSTAWY_FP, KOD_PODSTAWY_FP, p.miesiac, p.osoba_id)
    przed = "Podstawy nie wpisano." if wpisana is None else f"Podstawa {kwota_tekst(wpisana)} zł."
    return SkutekZapisu(
        id=None,
        przed=przed,
        po=f"Podstawa FP i FS {kwota_tekst(p.podstawa)} zł za {p.miesiac.od:%m.%Y}.",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def zapisz_podstawa_fp(k: Kontekst, p: ZapiszPodstaweFp) -> WynikZapisu:
    podglad = podglad_podstawa_fp_zapisz(k, p)
    potwierdzenie.sprawdz(k, podglad)
    wpis = usluga_zapisy.wpisz_kwote(
        k, RODZAJ_PODSTAWY_FP, KOD_PODSTAWY_FP, p.miesiac, p.podstawa, ZRODLO_RECZNE, p.osoba_id,
    )
    return WynikZapisu(id=wpis, do_korekty=podglad.do_korekty, uwagi=podglad.uwagi)


def podglad_cofnij_podstawe_fp(k: Kontekst, p: CofnijPodstawe) -> SkutekZapisu:
    usluga_osoby.osoba(k, p.osoba_id)
    wpisana = usluga_zapisy.kwota_wpisana(k, RODZAJ_PODSTAWY_FP, KOD_PODSTAWY_FP, p.miesiac, p.osoba_id)
    if wpisana is None:
        raise Odmowa(
            KOD_WPISU_NIE_MA,
            "Za ten miesiąc nie ma wpisanej podstawy FP i FS.",
            "Wybierz miesiąc, w którym podstawę wpisano.",
            pole="miesiac",
        )
    skutek = usluga_zaplata.skutek_zmiany(k, p.osoba_id, p.miesiac)
    return SkutekZapisu(
        id=p.wpis_id,
        przed=f"Podstawa {kwota_tekst(wpisana)} zł.",
        po="Podstawy FP i FS za ten miesiąc nie będzie.",
        do_korekty=skutek.do_korekty,
        uwagi=skutek.uwagi,
    )


def cofnij_podstawe_fp(k: Kontekst, p: CofnijPodstawe) -> WynikZapisu:
    podglad = podglad_cofnij_podstawe_fp(k, p)
    potwierdzenie.sprawdz(k, podglad)
    usluga_zapisy.cofnij_kwote(k, p.wpis_id, p.powod)
    return WynikZapisu(id=p.wpis_id, do_korekty=podglad.do_korekty, uwagi=podglad.uwagi)


def _dni_okresu(okres: Okres) -> set[date]:
    return {okres.od + timedelta(days=n) for n in range((okres.do - okres.od).days + 1)}


def _plec(kobieta: bool) -> Plec:
    return Plec.KOBIETA if kobieta else Plec.MEZCZYZNA


def _podstawa_er(k: Kontekst, osoba_id: int, miesiac: Okres) -> Decimal:
    ostatni = usluga_spoleczne.skladki_spoleczne_okresu(k, osoba_id, miesiac)[-1]
    if ostatni.obliczenie is not None:
        return ostatni.obliczenie.kwota("podstawa_er").wartosc
    # Kwota składek wpisana ręcznie nie podaje podstawy, więc bierze się ją z osobnego zapisu podstawy FP i FS.
    wpisana = usluga_zapisy.kwota_wpisana(k, RODZAJ_PODSTAWY_FP, KOD_PODSTAWY_FP, miesiac, osoba_id)
    if wpisana is None:
        raise Odmowa(
            "zus.fundusze_bez_podstawy",
            "Przy ręcznej kwocie składek nie znamy podstawy FP i FS.",
            "Wpisz podstawę składek za ten miesiąc.",
            pole="miesiac",
        )
    return wpisana


def _inne_podstawy(k: Kontekst, osoba_id: int, miesiac: Okres) -> Decimal:
    # Brak etatu to zero, tak samo jak w podstawie składek społecznych.
    etat = usluga_kartoteka.podstawa_etatu(k, osoba_id, miesiac)
    zlecenia = sum((z.podstawa for z in usluga_kartoteka.zlecenia_obce(k, osoba_id, miesiac)), Decimal(0))
    return (Decimal(0) if etat is None else etat) + zlecenia
