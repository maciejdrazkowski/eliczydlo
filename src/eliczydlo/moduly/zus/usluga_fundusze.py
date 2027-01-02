"""Usługa Funduszu Pracy i FS właściciela: rachunek za miesiąc i zapis podstawy, gdy składki są wpisane ręcznie."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import TabelaWpisu
from eliczydlo.moduly.zus import (
    usluga_kartoteka,
    usluga_niezdolnosc,
    usluga_spoleczne,
    usluga_tytul,
    usluga_zaplata,
    usluga_zwolnienie,
)
from eliczydlo.moduly.zus.dane_fundusze import (
    DaneFunduszy,
    FunduszeWlasciciela,
    Plec,
    WynikPodstawyFp,
    ZapiszPodstaweFp,
)
from eliczydlo.moduly.zus.dane_kartoteka import SkutekZapisu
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


def fundusze_wlasciciela(k: Kontekst, osoba_id: int, miesiac: Okres) -> FunduszeWlasciciela:
    osoba = usluga_osoby.osoba(k, osoba_id)
    okna = usluga_tytul.podleganie(k, osoba_id, miesiac)
    # Dni E i R z oknami podlegania; zawieszona część miesiąca ma `podlega=False`, więc nie wchodzi tu.
    dni_er = sum((okno.okres.do - okno.okres.od).days + 1 for okno in okna if okno.er_obowiazkowe)
    # Niezdolność z zasiłkiem zmniejsza dni tylko w tych dniach, w których podlega się E i R, więc nie zejdzie poniżej zera.
    dni_podstawy = max(0, dni_er - usluga_niezdolnosc.dni_niezdolnosci(k, osoba_id, miesiac))
    dane = DaneFunduszy(
        podstawa_er=_podstawa_er(k, osoba_id, miesiac),
        inne_podstawy=_inne_podstawy(k, osoba_id, miesiac),
        dni_podstawy=dni_podstawy,
        miesiac=miesiac,
        er_obowiazkowe=dni_er > 0,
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


def zapisz_podstawa_fp(k: Kontekst, p: ZapiszPodstaweFp) -> WynikPodstawyFp:
    podglad = podglad_podstawa_fp_zapisz(k, p)
    potwierdzenie.sprawdz(k, podglad)
    wpis = usluga_zapisy.wpisz_kwote(
        k, RODZAJ_PODSTAWY_FP, KOD_PODSTAWY_FP, p.miesiac, p.podstawa, ZRODLO_RECZNE, p.osoba_id,
    )
    return WynikPodstawyFp(id=wpis, tabela=TabelaWpisu.KWOTA_WPISANA)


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
