"""Usługa zawieszenia działalności: zapis, wznowienie, wycofanie i odczyty okresów dla innych modułów.

Zapis sprawdza wspólne warunki, regułę `rdzen.zawieszenie` od 12.06.2024 i nakładanie okresów.
Odczyty przycinają okresy do końca działalności, ale wiersz w bazie zostaje bez zmian.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import baza_dzialalnosc, reguly_dzialalnosc
from eliczydlo.moduly.rdzen.baza_firma import podmiot_wiersz
from eliczydlo.moduly.rdzen.dane_dzialalnosc import (
    DaneZawieszenia,
    ListaZawieszen,
    OkresZawieszenia,
    PodgladZawieszenia,
    PokazZawieszenia,
    Wznow,
    WierszZawieszenia,
    WycofajZawieszenie,
    Zatrudnienie,
    Zawies,
    ZapisaneZawieszenie,
)
from eliczydlo.moduly.rdzen.podstawy_dzialalnosci import SUS_36AA_1
from eliczydlo.moduly.rdzen.usluga_firma import poczatek_dzialalnosci
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres, dzien_przed
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.zawieszenie_poza_dzialalnoscia",
    "rdzen.zawieszenie_naklada_sie",
    "rdzen.opieka_nie_dla_spolki",
    "rdzen.zawieszenia_nie_ma",
    "rdzen.powod_pusty",
)

_KRS = "krs"
_CEIDG = "ceidg"
_PODSTAWA_CEIDG = "art. 23 ust. 1"
_PODSTAWA_KRS = "art. 23 ust. 2"
_PODSTAWA_OPIEKI = "SUS art. 36aa"
_UWAGA_DAWNE = "Warunków dla tak dawnego zawieszenia program nie sprawdził."
_UWAGA_30 = "Zawieszenie ma dokładnie 30 dni. Bezpieczniej podać dzień więcej."
_UWAGA_OPIEKA = "Sprawdź warunki zawieszenia na opiekę w dziale Rozliczenie."
_UWAGA_NIEZNANE = "Program nie zna wszystkich warunków tego zawieszenia. Sprawdź je we wniosku."
_SKUTEK_JDG = "Składki ZUS, zaliczki i amortyzacja za te dni policzą się od nowa."
_SKUTEK_KRS = "CIT i amortyzacja za te dni policzą się od nowa."
_DLUGOSC_OSTRZEZENIA = Decimal(30)


@dataclass(frozen=True, slots=True)
class _Sprawdzone:
    rejestr: str
    podstawa: str
    ostatni_dzien: date | None
    uwagi: tuple[str, ...]


def zawies(k: Kontekst, p: Zawies) -> ZapisaneZawieszenie:
    sprawdzone = _sprawdz_zawies(k, p)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.zawies")
        zawieszenie_id = baza_dzialalnosc.wstaw_okres(
            k.conn,
            k.zegar.teraz(),
            rejestr=sprawdzone.rejestr,
            podstawa=sprawdzone.podstawa,
            od=p.od,
            do=sprawdzone.ostatni_dzien,
            zatrudnienie=p.zatrudnienie,
            dzien_wniosku=p.dzien_wniosku,
            wszyscy_wspolnicy=p.wszyscy_wspolnicy,
            przychody_kasowo=p.przychody_kasowo,
        )
        wynik = ZapisaneZawieszenie(zawieszenie_id, p.od, sprawdzone.ostatni_dzien, sprawdzone.uwagi)
        dziennik.zapisz(k, "rdzen.zawies", "okres_zawieszenia", zawieszenie_id, None, wynik)
    return wynik


def podglad_zawies(k: Kontekst, p: Zawies) -> PodgladZawieszenia:
    sprawdzone = _sprawdz_zawies(k, p)
    return PodgladZawieszenia(
        od=p.od,
        ostatni_dzien=sprawdzone.ostatni_dzien,
        skutki=(_skutek(sprawdzone.rejestr),),
        uwagi=sprawdzone.uwagi,
    )


def wznow(k: Kontekst, p: Wznow) -> ZapisaneZawieszenie:
    w = _czynne(k, p.zawieszenie_id)
    krs = w.rejestr == _KRS
    sc = k.firma.na_dzien(w.od).forma is Forma.SPOLKA_CYWILNA
    if krs and p.dzien_wniosku is None:
        raise Odmowa(
            "rdzen.zawieszenie_brak_wniosku",
            "Podaj dzień złożenia wniosku do KRS.",
            "Uzupełnij datę.",
            pole="dzien_wniosku",
        )
    if krs and p.dzien_wniosku is not None and p.dzien_wniosku > p.dzien_wznowienia:
        raise Odmowa(
            "rdzen.wznowienie_przed_wnioskiem",
            "Wznowienie spółki nie może być przed dniem złożenia wniosku.",
            "Popraw datę.",
            pole="dzien_wznowienia",
        )
    # Wiersz przeniesiony ze starego programu może mieć puste pola. Liczymy je tak, jak przy zawieszeniu
    # bez tych danych, a użytkownik dostaje uwagę.
    zatrudnienie_brak = w.zatrudnienie is None
    wspolnicy_brak = sc and w.wszyscy_wspolnicy is None
    wniosek_brak = krs and w.dzien_wniosku is None
    dane = DaneZawieszenia(
        zatrudnienie=Zatrudnienie.BRAK if w.zatrudnienie is None else w.zatrudnienie,
        dzien_wznowienia=p.dzien_wznowienia,
        dzien_wniosku=w.od if wniosek_brak else w.dzien_wniosku,
        wszyscy_wspolnicy=True if wspolnicy_brak else w.wszyscy_wspolnicy,
    )
    o = _liczy(k, w.od, dane)
    koniec = dzien_przed(p.dzien_wznowienia)
    if _naklada_sie(k, w.od, koniec, pominiete=w.id):
        raise Odmowa(
            "rdzen.zawieszenie_naklada_sie",
            "Ten okres nakłada się na zapisane zawieszenie.",
            "Popraw daty albo wycofaj tamten okres.",
            pole="dzien_wznowienia",
        )
    uwagi = list(_uwagi_dat(w.od, o))
    if zatrudnienie_brak or wspolnicy_brak or wniosek_brak:
        uwagi.append(_UWAGA_NIEZNANE)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.wznow")
        baza_dzialalnosc.ustaw_wznowienie(k.conn, w.id, koniec, p.dzien_wniosku)
        przed = ZapisaneZawieszenie(w.id, w.od, w.do, ())
        wynik = ZapisaneZawieszenie(w.id, w.od, koniec, tuple(uwagi))
        dziennik.zapisz(k, "rdzen.wznow", "okres_zawieszenia", w.id, przed, wynik)
    return wynik


def wycofaj_zawieszenie(k: Kontekst, p: WycofajZawieszenie) -> None:
    _sprawdz_powod(p.powod)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.zawieszenie_wycofaj")
        w = _czynne(k, p.zawieszenie_id)
        baza_dzialalnosc.wycofaj(k.conn, w.id, k.zegar.teraz())
        przed = ZapisaneZawieszenie(w.id, w.od, w.do, ())
        dziennik.zapisz(k, "rdzen.zawieszenie_wycofaj", "okres_zawieszenia", w.id, przed, None, powod=p.powod)


def podglad_wycofaj_zawieszenie(k: Kontekst, p: WycofajZawieszenie) -> PodgladZawieszenia:
    _sprawdz_powod(p.powod)
    w = _czynne(k, p.zawieszenie_id)
    return PodgladZawieszenia(od=w.od, ostatni_dzien=w.do, skutki=(_skutek(w.rejestr),), uwagi=())


def lista_zawieszen(k: Kontekst, p: PokazZawieszenia) -> ListaZawieszen:
    wiersze = tuple(
        WierszZawieszenia(
            id=w.id,
            od=w.od,
            ostatni_dzien=w.do,
            dzien_wniosku=w.dzien_wniosku,
            opieka=w.podstawa == _PODSTAWA_OPIEKI,
            przychody_kasowo=w.przychody_kasowo,
        )
        for w in baza_dzialalnosc.zawieszenia_czynne(k.conn)
    )
    return ListaZawieszen(wiersze=wiersze, uwagi=())


def zawieszenia(k: Kontekst, okres: Okres) -> tuple[Okno, ...]:
    """Niewycofane okna zachodzące na okres, od najwcześniejszego. Okna nie są przycięte do okresu."""
    koniec = dzien_zaprzestania(k)
    wynik: list[Okno] = []
    for w in baza_dzialalnosc.zawieszenia_czynne(k.conn):
        okno = _okno(w, koniec)
        if okno is not None and okres.przytnij(okno) is not None:
            wynik.append(okno)
    return tuple(wynik)


def okresy_opieki(k: Kontekst) -> tuple[Okno, ...]:
    koniec = dzien_zaprzestania(k)
    wynik: list[Okno] = []
    for w in baza_dzialalnosc.zawieszenia_czynne(k.conn):
        okno = _okno(w, koniec)
        if w.podstawa == _PODSTAWA_OPIEKI and okno is not None:
            wynik.append(okno)
    return tuple(wynik)


def zawieszenia_z_odpowiedzia(k: Kontekst, okres: Okres) -> tuple[WierszZawieszenia, ...]:
    koniec = dzien_zaprzestania(k)
    wynik: list[WierszZawieszenia] = []
    for w in baza_dzialalnosc.zawieszenia_czynne(k.conn):
        okno = _okno(w, koniec)
        if okno is None or okres.przytnij(okno) is None:
            continue
        wynik.append(
            WierszZawieszenia(
                id=w.id,
                od=okno.od,
                ostatni_dzien=okno.do,
                dzien_wniosku=w.dzien_wniosku,
                opieka=w.podstawa == _PODSTAWA_OPIEKI,
                przychody_kasowo=w.przychody_kasowo,
            )
        )
    return tuple(wynik)


def dzien_zaprzestania(k: Kontekst) -> date | None:
    wartosc = podmiot_wiersz(k.conn)["data_zakonczenia"]
    return None if wartosc is None else date.fromisoformat(str(wartosc))


def _sprawdz_zawies(k: Kontekst, p: Zawies) -> _Sprawdzone:
    poczatek = poczatek_dzialalnosci(k)
    koniec_firmy = dzien_zaprzestania(k)
    if p.od < poczatek or (koniec_firmy is not None and p.od > koniec_firmy):
        raise Odmowa(
            "rdzen.zawieszenie_poza_dzialalnoscia",
            "W tym dniu firma nie prowadzi działalności.",
            "Sprawdź datę rozpoczęcia i zakończenia.",
            pole="od",
        )
    krs = k.firma.na_dzien(p.od).forma is Forma.SPOLKA_ZOO
    if p.opieka and krs:
        raise Odmowa(
            "rdzen.opieka_nie_dla_spolki",
            "Zawieszenie na opiekę nad dzieckiem nie dotyczy spółki z o.o.",
            "Zapisz zwykłe zawieszenie.",
            pole="opieka",
            przepisy=(SUS_36AA_1,),
        )
    dane = DaneZawieszenia(p.zatrudnienie, p.dzien_wznowienia, p.dzien_wniosku, p.wszyscy_wspolnicy)
    o = _liczy(k, p.od, dane)
    koniec = _ostatni(o, p.dzien_wznowienia)
    if _naklada_sie(k, p.od, koniec):
        raise Odmowa(
            "rdzen.zawieszenie_naklada_sie",
            "Ten okres nakłada się na zapisane zawieszenie.",
            "Popraw daty albo wycofaj tamten okres.",
            pole="od",
        )
    rejestr = _KRS if krs else _CEIDG
    if p.opieka:
        podstawa = _PODSTAWA_OPIEKI
    else:
        podstawa = _PODSTAWA_KRS if krs else _PODSTAWA_CEIDG
    uwagi = [_uwaga_wniosku(rejestr), *_uwagi_dat(p.od, o)]
    if p.opieka:
        uwagi.append(_UWAGA_OPIEKA)
    return _Sprawdzone(rejestr, podstawa, koniec, tuple(uwagi))


def _liczy(k: Kontekst, od: date, d: DaneZawieszenia) -> Obliczenie | None:
    """Reguła od 12.06.2024. Wcześniejszy okres idzie bez reguły, ale wspólne warunki sprawdza się zawsze."""
    reguly_dzialalnosc.sprawdz_start(d, od)
    if od < reguly_dzialalnosc.OD:
        return None
    return policz(
        reguly_dzialalnosc.ZAWIESZENIE,
        d,
        cechy=k.firma.na_dzien(od),
        na_dzien=od,
        przepisy=k.przepisy,
    )


def _ostatni(o: Obliczenie | None, wznowienie: date | None) -> date | None:
    if o is None:
        return None if wznowienie is None else dzien_przed(wznowienie)
    return _ostatni_z_reguly(o)


def _ostatni_z_reguly(o: Obliczenie) -> date | None:
    try:
        wartosc = o.ustalenie("ostatni_dzien").wartosc
    except KeyError:
        return None
    if not isinstance(wartosc, date):
        raise ValueError("Ustalenie ostatni_dzien nie jest datą, to błąd programu.")
    return wartosc


def _dlugosc(o: Obliczenie | None) -> Decimal | None:
    if o is None:
        return None
    try:
        return o.kwota("dlugosc").wartosc
    except KeyError:
        return None


def _uwagi_dat(od: date, o: Obliczenie | None) -> list[str]:
    uwagi: list[str] = []
    if od < reguly_dzialalnosc.OD:
        uwagi.append(_UWAGA_DAWNE)
    if _dlugosc(o) == _DLUGOSC_OSTRZEZENIA:
        uwagi.append(_UWAGA_30)
    return uwagi


def _uwaga_wniosku(rejestr: str) -> str:
    if rejestr == _KRS:
        return "Program nie wysyła wniosku. Złóż go w KRS. Złożenie odnotuj w operacji Odnotuj złożenie."
    return "Program nie wysyła wniosku. Złóż go w CEIDG. Złożenie odnotuj w operacji Odnotuj złożenie."


def _skutek(rejestr: str) -> str:
    return _SKUTEK_KRS if rejestr == _KRS else _SKUTEK_JDG


def _naklada_sie(k: Kontekst, od: date, koniec: date | None, *, pominiete: int | None = None) -> bool:
    do = date.max if koniec is None else koniec
    return any(
        w.id != pominiete and w.od <= do and (w.do is None or w.do >= od)
        for w in baza_dzialalnosc.zawieszenia_czynne(k.conn)
    )


def _okno(w: OkresZawieszenia, koniec_firmy: date | None) -> Okno | None:
    """Okno zawieszenia przycięte do końca działalności. Wiersz w bazie nie jest zmieniany."""
    do = w.do
    if koniec_firmy is not None and (do is None or do > koniec_firmy):
        do = koniec_firmy
    if do is not None and do < w.od:
        return None
    return Okno(w.od, do)


def _czynne(k: Kontekst, zawieszenie_id: int) -> OkresZawieszenia:
    w = baza_dzialalnosc.zawieszenie_czynne(k.conn, zawieszenie_id)
    if w is None:
        raise Odmowa(
            "rdzen.zawieszenia_nie_ma",
            "Nie ma czynnego zawieszenia o tym numerze.",
            "Wybierz je z listy.",
            pole="zawieszenie_id",
        )
    return w


def _sprawdz_powod(powod: str) -> None:
    if not powod.strip():
        raise Odmowa("rdzen.powod_pusty", "Wpisz powód wycofania.", "Uzupełnij pole.", pole="powod")
