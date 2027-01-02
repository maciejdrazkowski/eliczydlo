"""Usługa zestawień ksiąg: dziennik, karta konta, zestawienie obrotów i sald, salda pomocnicze, liczba wpisów i uzgodnienie.

Odczyt nic nie zapisuje. Sumy liczy się w pamięci z jednego odczytu zapisów roku, więc liczba zapytań nie rośnie
z liczbą dekretów.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ksiegi import baza_zestawienie
from eliczydlo.moduly.ksiegi.baza_zestawienie import ZapisRoku
from eliczydlo.moduly.ksiegi.dane_dekret import Strona, ZrodloDekretu
from eliczydlo.moduly.ksiegi.dane_konto import KontoPlanu, RodzajKonta
from eliczydlo.moduly.ksiegi.dane_okres import OkresObrotowy
from eliczydlo.moduly.ksiegi.dane_zestawienie import (
    DekretOkresu,
    Dziennik,
    DaneUzgodnienia,
    FiltrDziennika,
    KartaKonta,
    KontoZSaldem,
    KsiegaPomocnicza,
    PokazDziennik,
    PokazKarteKonta,
    PowiazanieStorna,
    SaldaKsiegi,
    SaldoKonta,
    WierszDziennika,
    WierszKonta,
    WierszZestawienia,
    Zestawienie,
)
from eliczydlo.moduly.ksiegi.reguly_zestawienie import WYBOR_UZGODNIENIE
from eliczydlo.moduly.ksiegi.usluga_konto import konta
from eliczydlo.moduly.ksiegi.usluga_konto import konto as konto_po_numerze
from eliczydlo.moduly.ksiegi.usluga_okres import okres_obrotowy_na_dzien, okresy_obrotowe, wymagaj_ksiag
from eliczydlo.moduly.rdzen import usluga_zamkniecie, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajZapisu
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_przed
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.slad import Obliczenie

KODY_ODMOW: tuple[str, ...] = ("ksiegi.okres_poza_rokiem",)

_KSIEGI = "handlowe"


@dataclass(frozen=True, slots=True)
class _Bilans:
    """Wynik jednego odczytu roku: wszystkie kwoty w groszach, Wn minus Ma tam, gdzie to saldo."""

    rok: OkresObrotowy
    zapisy: tuple[ZapisRoku, ...]
    bo_wstepny: bool
    # Saldo otwarcia po ewentualnym przeniesieniu wyniku poprzedniego roku.
    otwarcie: dict[int, int]
    obroty_wn: dict[int, int]
    obroty_ma: dict[int, int]
    narastajaco_wn: dict[int, int]
    narastajaco_ma: dict[int, int]
    # Konta z zapisem w roku do końca okresu.
    ruch: frozenset[int]


# --- Dziennik ---


def dziennik(k: Kontekst, p: PokazDziennik) -> Dziennik:
    wymagaj_ksiag(k, p.okres.od)
    rok = _rok(k, p.okres)
    zapisy = baza_zestawienie.zapisy_roku(k.conn, rok.id)
    otwarcie = tuple(_wiersz_dziennika(z, 0, 0) for z in zapisy if z.zrodlo is ZrodloDekretu.BILANS_OTWARCIA)
    wiersze: list[WierszDziennika] = []
    stornowane: set[int] = set()
    bez_dowodu: set[int] = set()
    nar_wn = nar_ma = obr_wn = obr_ma = 0
    for z in zapisy:
        if z.zrodlo is ZrodloDekretu.BILANS_OTWARCIA or z.data_ujecia > p.okres.do:
            continue
        wn, ma = _strony(z)
        nar_wn += wn
        nar_ma += ma
        if z.data_ujecia < p.okres.od:
            continue
        obr_wn += wn
        obr_ma += ma
        wiersze.append(_wiersz_dziennika(z, nar_wn, nar_ma))
        if z.storno_numer is not None:
            stornowane.add(z.dekret_id)
        if z.rodzaj_dowodu is None:
            bez_dowodu.add(z.dekret_id)
    return Dziennik(
        okres=p.okres,
        otwarcie=otwarcie,
        wiersze=tuple(w for w in wiersze if _pasuje(w, p.filtr)),
        obroty_wn=_dec(obr_wn),
        obroty_ma=_dec(obr_ma),
        narastajaco_wn=_dec(nar_wn),
        narastajaco_ma=_dec(nar_ma),
        ile_stornowanych=len(stornowane),
        ile_bez_dowodu=len(bez_dowodu),
        uwagi=() if p.filtr is FiltrDziennika.WSZYSTKIE else ("Sumy obejmują cały okres.",),
    )


def _pasuje(w: WierszDziennika, filtr: FiltrDziennika) -> bool:
    match filtr:
        case FiltrDziennika.WSZYSTKIE:
            return True
        case FiltrDziennika.STORNOWANE:
            return w.wystornowany_przez is not None
        case FiltrDziennika.BEZ_DOWODU:
            return w.rodzaj_dowodu is None
        case _:
            assert_never(filtr)


def _wiersz_dziennika(z: ZapisRoku, nar_wn: int, nar_ma: int) -> WierszDziennika:
    wn, ma = _strony(z)
    return WierszDziennika(
        id=z.zapis_id,
        dekret_id=z.dekret_id,
        numer=z.numer,
        data_ujecia=z.data_ujecia,
        data_operacji=z.data_operacji,
        data_zaksiegowania=z.data_zaksiegowania,
        rodzaj_dowodu=z.rodzaj_dowodu,
        numer_dowodu=z.numer_dowodu,
        data_dowodu=z.data_dowodu,
        opis=z.opis,
        osoba=z.osoba,
        konto=z.konto_numer,
        wn=_dec(wn),
        ma=_dec(ma),
        wn_narastajaco=_dec(nar_wn),
        ma_narastajaco=_dec(nar_ma),
        bilans_otwarcia=z.zrodlo is ZrodloDekretu.BILANS_OTWARCIA,
        wystornowany_przez=_powiazanie(z.storno_numer, z.storno_data),
        storno_do=_powiazanie(z.koryguje_numer, z.koryguje_data) if z.rodzaj_zapisu is RodzajZapisu.STORNO else None,
    )


def _powiazanie(numer: int | None, dzien: date | None) -> PowiazanieStorna | None:
    if numer is None or dzien is None:
        return None
    return PowiazanieStorna(numer=numer, dzien=dzien)


# --- Karta konta ---


def karta_konta(k: Kontekst, konto: str, okres: Okres) -> KartaKonta:
    wymagaj_ksiag(k, okres.od)
    obiekt = konto_po_numerze(k, konto)
    b = _bilans(k, okres, bez_zamkniecia=False)
    poczatkowe = b.otwarcie.get(obiekt.id, 0)
    ruchy: list[tuple[ZapisRoku, int, int]] = []
    for z in b.zapisy:
        if z.konto_id != obiekt.id or z.zrodlo is ZrodloDekretu.BILANS_OTWARCIA or z.data_ujecia > okres.do:
            continue
        wn, ma = _strony(z)
        if z.data_ujecia < okres.od:
            poczatkowe += wn - ma
        else:
            ruchy.append((z, wn, ma))
    saldo = poczatkowe
    wiersze: list[WierszKonta] = []
    for z, wn, ma in ruchy:
        saldo += wn - ma
        wiersze.append(
            WierszKonta(
                id=z.zapis_id,
                dekret_id=z.dekret_id,
                numer=z.numer,
                data_ujecia=z.data_ujecia,
                opis=z.opis,
                wn=_dec(wn),
                ma=_dec(ma),
                saldo=_dec(saldo),
            )
        )
    uwagi = ("Saldo otwarcia zawiera wynik poprzedniego roku, bo on nie jest zamknięty.",) if b.bo_wstepny else ()
    return KartaKonta(
        konto=obiekt.numer,
        nazwa=obiekt.nazwa,
        saldo_poczatkowe=_dec(poczatkowe),
        wiersze=tuple(wiersze),
        saldo_koncowe=_dec(saldo),
        uwagi=uwagi,
    )


def karta_konta_csv(k: Kontekst, p: PokazKarteKonta) -> Plik:
    karta = karta_konta(k, p.konto, p.okres)
    bufor = io.StringIO()
    pisarz = csv.writer(bufor, delimiter=";")
    pisarz.writerow(["Data ujęcia", "Numer dekretu", "Opis", "Wn", "Ma", "Saldo"])
    pisarz.writerow(["", "", "Saldo początkowe", "", "", str(karta.saldo_poczatkowe)])
    for w in karta.wiersze:
        pisarz.writerow([w.data_ujecia.isoformat(), w.numer, w.opis, str(w.wn), str(w.ma), str(w.saldo)])
    return Plik(
        nazwa=f"karta_konta_{karta.konto}.csv",
        typ_mime="text/csv",
        tresc=bufor.getvalue().encode("utf-8"),
    )


# --- Zestawienie obrotów i sald ---


def zestawienie_obrotow_i_sald(k: Kontekst, okres: Okres, bez_zamkniecia: bool = False) -> Zestawienie:
    wymagaj_ksiag(k, okres.od)
    b = _bilans(k, okres, bez_zamkniecia)
    wiersze = tuple(
        _wiersz_zestawienia(konto, b)
        for konto in konta(k)
        if konto.id in b.ruch or b.otwarcie.get(konto.id, 0) != 0
    )
    return Zestawienie(okres=okres, wiersze=wiersze, razem=_razem(wiersze), bo_wstepny=b.bo_wstepny)


def _wiersz_zestawienia(konto: KontoPlanu, b: _Bilans) -> WierszZestawienia:
    bo = b.otwarcie.get(konto.id, 0)
    nar_wn = b.narastajaco_wn.get(konto.id, 0)
    nar_ma = b.narastajaco_ma.get(konto.id, 0)
    koniec = bo + nar_wn - nar_ma
    return WierszZestawienia(
        konto=konto.numer,
        nazwa=konto.nazwa,
        bo_wn=_dec(max(bo, 0)),
        bo_ma=_dec(max(-bo, 0)),
        obroty_wn=_dec(b.obroty_wn.get(konto.id, 0)),
        obroty_ma=_dec(b.obroty_ma.get(konto.id, 0)),
        narastajaco_wn=_dec(nar_wn),
        narastajaco_ma=_dec(nar_ma),
        saldo_wn=_dec(max(koniec, 0)),
        saldo_ma=_dec(max(-koniec, 0)),
    )


def _razem(wiersze: tuple[WierszZestawienia, ...]) -> WierszZestawienia:
    return WierszZestawienia(
        konto="",
        nazwa="Razem",
        bo_wn=sum((w.bo_wn for w in wiersze), Decimal(0)),
        bo_ma=sum((w.bo_ma for w in wiersze), Decimal(0)),
        obroty_wn=sum((w.obroty_wn for w in wiersze), Decimal(0)),
        obroty_ma=sum((w.obroty_ma for w in wiersze), Decimal(0)),
        narastajaco_wn=sum((w.narastajaco_wn for w in wiersze), Decimal(0)),
        narastajaco_ma=sum((w.narastajaco_ma for w in wiersze), Decimal(0)),
        saldo_wn=sum((w.saldo_wn for w in wiersze), Decimal(0)),
        saldo_ma=sum((w.saldo_ma for w in wiersze), Decimal(0)),
    )


# --- Salda na dzień, plan z saldami, salda pomocnicze ---


def konta_z_saldami(k: Kontekst, dzien: date) -> tuple[KontoZSaldem, ...]:
    wymagaj_ksiag(k, dzien)
    b = _bilans(k, Okres(dzien, dzien), bez_zamkniecia=False)
    wynik: list[KontoZSaldem] = []
    for konto in konta(k):
        bo = b.otwarcie.get(konto.id, 0)
        nar_wn = b.narastajaco_wn.get(konto.id, 0)
        nar_ma = b.narastajaco_ma.get(konto.id, 0)
        koniec = bo + nar_wn - nar_ma
        wynik.append(
            KontoZSaldem(
                konto=konto,
                obroty_wn=_dec(nar_wn),
                obroty_ma=_dec(nar_ma),
                saldo_wn=_dec(max(koniec, 0)),
                saldo_ma=_dec(max(-koniec, 0)),
            )
        )
    return tuple(wynik)


def salda_pomocnicze(k: Kontekst, dzien: date) -> tuple[SaldaKsiegi, ...]:
    grupy: defaultdict[str, list[SaldoKonta]] = defaultdict(list)
    for zs in konta_z_saldami(k, dzien):
        if zs.saldo_wn == 0 and zs.saldo_ma == 0:
            continue
        syntetyka = zs.konto.numer.partition(".")[0]
        grupy[syntetyka].append(
            SaldoKonta(konto=zs.konto.numer, nazwa=zs.konto.nazwa, saldo_wn=zs.saldo_wn, saldo_ma=zs.saldo_ma)
        )
    return tuple(
        SaldaKsiegi(
            ksiega=ksiega_pomocnicza(syntetyka),
            syntetyka=syntetyka,
            salda=tuple(salda),
            suma_wn=sum((s.saldo_wn for s in salda), Decimal(0)),
            suma_ma=sum((s.saldo_ma for s in salda), Decimal(0)),
        )
        for syntetyka, salda in sorted(grupy.items())
    )


def ksiega_pomocnicza(syntetyka: str) -> KsiegaPomocnicza:
    numer = int(syntetyka)
    match numer:
        case 10 | 20 | 70 | 75 | 80:
            return KsiegaPomocnicza.SRODKI_TRWALE
        case 200 | 201 | 210:
            return KsiegaPomocnicza.KONTRAHENCI
        case 230:
            return KsiegaPomocnicza.PRACOWNICY
        case 700 | 701:
            return KsiegaPomocnicza.SPRZEDAZ
        case 300 | 310 | 330:
            return KsiegaPomocnicza.ZAKUP
        case 100:
            return KsiegaPomocnicza.KASA
        case 730:
            return KsiegaPomocnicza.KOSZTY
        case _ if 400 <= numer <= 409:
            return KsiegaPomocnicza.KOSZTY
        case _:
            return KsiegaPomocnicza.INNE


# --- Dekrety roku, liczba wpisów, uzgodnienie ---


def dekrety_okresu(k: Kontekst, okres_obrotowy_id: int) -> tuple[DekretOkresu, ...]:
    return baza_zestawienie.dekrety_okresu(k.conn, okres_obrotowy_id)


def liczba_wpisow(k: Kontekst, okres: Okres) -> int:
    wymagaj_ksiag(k, okres.od)
    okres_obrotowy_na_dzien(k, okres.od)
    return baza_zestawienie.liczba_wpisow(k.conn, okres.od, okres.do)


def uzgodnij(k: Kontekst, okres: Okres) -> Obliczenie:
    wymagaj_ksiag(k, okres.do)
    rok = _rok(k, okres)
    dz = dziennik(k, PokazDziennik(okres=okres))
    razem = zestawienie_obrotow_i_sald(k, okres).razem
    liczniki = baza_zestawienie.liczniki_roku(k.conn, rok.id)
    dane = DaneUzgodnienia(
        dziennik_wn=dz.narastajaco_wn,
        dziennik_ma=dz.narastajaco_ma,
        zestawienie_wn=razem.narastajaco_wn,
        zestawienie_ma=razem.narastajaco_ma,
        bo_wn=razem.bo_wn,
        bo_ma=razem.bo_ma,
        saldo_wn=razem.saldo_wn,
        saldo_ma=razem.saldo_ma,
        dekretow=liczniki.zatwierdzonych,
        luki_przeniesione=_luki(k, rok),
        najwyzszy_numer=liczniki.najwyzszy_numer,
        roboczych=liczniki.roboczych,
    )
    return policz(WYBOR_UZGODNIENIE, dane, cechy=k.firma.na_dzien(okres.do), na_dzien=okres.do, przepisy=k.przepisy)


def _luki(k: Kontekst, rok: OkresObrotowy) -> int:
    # Ustawienie zapisuje krok z przeniesienia. Bez niego żaden numer nie jest zwolniony.
    wartosc = usluga_zapisy.ustawienie_na(k, f"ksiegi.luki_przeniesione:{rok.id}", rok.okres.do)
    return 0 if wartosc is None else int(wartosc)


# --- Wspólne ---


def _bilans(k: Kontekst, okres: Okres, bez_zamkniecia: bool) -> _Bilans:
    rok = _rok(k, okres)
    zapisy = baza_zestawienie.zapisy_roku(k.conn, rok.id)
    otwarcie: defaultdict[int, int] = defaultdict(int)
    for konto_id, strona, suma in baza_zestawienie.sumy_przed_rokiem(k.conn, rok.okres.od):
        otwarcie[konto_id] += _ze_znakiem(strona, suma)
    for z in zapisy:
        if z.zrodlo is ZrodloDekretu.BILANS_OTWARCIA:
            otwarcie[z.konto_id] += _ze_znakiem(z.strona, z.kwota_gr)
    wstepny = _przenies_wynik_wstepnie(k, rok, otwarcie)
    obr_wn: defaultdict[int, int] = defaultdict(int)
    obr_ma: defaultdict[int, int] = defaultdict(int)
    nar_wn: defaultdict[int, int] = defaultdict(int)
    nar_ma: defaultdict[int, int] = defaultdict(int)
    ruch: set[int] = set()
    for z in zapisy:
        if z.zrodlo is ZrodloDekretu.BILANS_OTWARCIA or z.data_ujecia > okres.do:
            continue
        if bez_zamkniecia and z.zrodlo is ZrodloDekretu.PRZENIESIENIE_WYNIKU:
            continue
        wn, ma = _strony(z)
        ruch.add(z.konto_id)
        nar_wn[z.konto_id] += wn
        nar_ma[z.konto_id] += ma
        if z.data_ujecia >= okres.od:
            obr_wn[z.konto_id] += wn
            obr_ma[z.konto_id] += ma
    return _Bilans(
        rok=rok,
        zapisy=zapisy,
        bo_wstepny=wstepny,
        otwarcie=otwarcie,
        obroty_wn=obr_wn,
        obroty_ma=obr_ma,
        narastajaco_wn=nar_wn,
        narastajaco_ma=nar_ma,
        ruch=frozenset(ruch),
    )


def _przenies_wynik_wstepnie(k: Kontekst, rok: OkresObrotowy, otwarcie: dict[int, int]) -> bool:
    # Dopóki poprzedni rok jest otwarty, jego wynik wisi na kontach wynikowych. Do salda otwarcia wchodzi na koncie 860,
    # tak jak zrobi to dekret przeniesienia po zamknięciu, więc kwoty są te same.
    poprzedni = _poprzedni_rok(k, rok)
    if poprzedni is None or usluga_zamkniecie.czy_zamknieta(k, _KSIEGI, poprzedni.okres.do):
        return False
    wynikowe = [konto for konto in konta(k) if konto.rodzaj is RodzajKonta.WYNIKOWE]
    wynik = sum((otwarcie.get(konto.id, 0) for konto in wynikowe), 0)
    for konto in wynikowe:
        otwarcie[konto.id] = 0
    if wynik != 0:
        konto_wyniku = konto_po_numerze(k, "860")
        otwarcie[konto_wyniku.id] = otwarcie.get(konto_wyniku.id, 0) + wynik
    return True


def _poprzedni_rok(k: Kontekst, rok: OkresObrotowy) -> OkresObrotowy | None:
    koniec = dzien_przed(rok.okres.od)
    return next((w for w in okresy_obrotowe(k) if w.okres.do == koniec), None)


def _rok(k: Kontekst, okres: Okres) -> OkresObrotowy:
    rok = okres_obrotowy_na_dzien(k, okres.od)
    if okres.do > rok.okres.do:
        raise Odmowa(
            "ksiegi.okres_poza_rokiem",
            "Podany okres nie mieści się w jednym roku obrotowym.",
            "Wybierz miesiąc albo okres z jednego roku.",
            pole="okres",
        )
    return rok


def _ze_znakiem(strona: Strona, kwota_gr: int) -> int:
    return kwota_gr if strona is Strona.WN else -kwota_gr


def _strony(z: ZapisRoku) -> tuple[int, int]:
    # Storno ma tę samą stronę i ujemną kwotę, więc zmniejsza obrót tej strony.
    return (z.kwota_gr, 0) if z.strona is Strona.WN else (0, z.kwota_gr)


def _dec(grosze: int) -> Decimal:
    return z_groszy(grosze)
