"""Reguły terminów ZUS właściciela: składki, zgłoszenia, Mały ZUS Plus i początek chorobowego."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.zus.dane_terminy import (
    DaneChorobowego,
    DaneTerminu,
    DaneTerminuMzp,
    DaneZgloszenia,
    DrogaZgloszenia,
    Platnik,
    Zdarzenie,
)
from eliczydlo.moduly.zus.podstawy import (
    SUS_14_1,
    SUS_14_1A,
    SUS_18C_1,
    SUS_36_4,
    SUS_36_4B,
    SUS_36_11,
    SUS_36_13,
    SUS_36_14,
    SUS_36_14A_PKT1,
    SUS_36_14A_PKT2,
    SUS_36B_1,
    SUS_43_1,
    SUS_44_1,
    SUS_123,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.odmowa import Podstawa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Najstarszy przeczytany tekst SUS, DU/2024/497, ma stan prawny 3.04.2024.
OD = date(2024, 4, 3)

# Dokument zgłoszenia zależy od zdarzenia, jak w opisie kroku N07-2-1.
_DOKUMENT: dict[Zdarzenie, str] = {
    Zdarzenie.POWSTANIE_OBOWIAZKU: "ZUA albo ZZA",
    Zdarzenie.WYGASNIECIE_TYTULU: "ZWUA",
    Zdarzenie.ZMIANA_DANYCH: "ZUA ze zmianą",
    Zdarzenie.ZMIANA_TYTULU: "ZWUA i ZUA",
}

_PODSTAWY_ZGLOSZENIA: tuple[Podstawa, ...] = (SUS_36_4, SUS_36_11, SUS_36_13, SUS_43_1, SUS_44_1, SUS_123)
_PODSTAWY_MZP: tuple[Podstawa, ...] = (SUS_36_14A_PKT1, SUS_36_14A_PKT2, SUS_36_4B, SUS_123)
_PODSTAWY_DROGI: tuple[Podstawa, ...] = (SUS_36B_1, SUS_36_14)


def _skladki_zoo(r: Rachunek, d: DaneTerminu) -> Obliczenie:
    # Spółka z o.o. płaci z terminem osób prawnych (15.), a wspólnik za siebie z terminem pozostałych (20.).
    match d.platnik:
        case Platnik.FIRMA:
            klucz = "zus.termin_skladek_osoby_prawnej"
        case Platnik.WLASCICIEL:
            klucz = "zus.termin_skladek_pozostali"
        case _:
            assert_never(d.platnik)
    r.termin(klucz, d.miesiac.do, jako="zus.termin_skladek", wersja_na=r.dzien)
    return r.wynik()


def _skladki_pozostali(r: Rachunek, d: DaneTerminu) -> Obliczenie:
    r.termin("zus.termin_skladek_pozostali", d.miesiac.do, jako="zus.termin_skladek", wersja_na=r.dzien)
    return r.wynik()


def _zapisz_termin(r: Rachunek, klucz: str, termin: Termin) -> None:
    # Termin Małego ZUS Plus nie ma dnia najwcześniej, więc ustalenie zapisuje tylko dzień po przesunięciu i ustawowy.
    r.ustal(klucz, termin.nazwa, termin.dzien, "Dzień po przesunięciu.", termin.podstawy)
    r.ustal(f"{klucz}.ustawowy", f"{termin.nazwa}, dzień ustawowy", termin.dzien_ustawowy, "Dzień ustawowy.", termin.podstawy)


def _zgloszenie(r: Rachunek, d: DaneZgloszenia, droga: DrogaZgloszenia) -> Obliczenie:
    opis = f"Zdarzenie: {d.zdarzenie.name}."
    r.ustal("dokument", "Dokument zgłoszenia", _DOKUMENT[d.zdarzenie], opis, _PODSTAWY_ZGLOSZENIA)
    r.ustal("droga", "Droga zgłoszenia", droga.name, "Droga wynika z formy płatnika.", _PODSTAWY_DROGI)
    if d.mzp and d.zdarzenie in (Zdarzenie.ZMIANA_TYTULU, Zdarzenie.POWSTANIE_OBOWIAZKU):
        # Mały ZUS Plus ma własny termin, w styczniu zależny od dnia zmiany, więc bierze go reguła MZP.
        termin = r.policz(WYBOR_MZP, DaneTerminuMzp(zmiana=d.dzien), na_dzien=d.dzien).termin("zus.termin_zgloszenia")
        if termin is None:
            raise ValueError("Reguła Małego ZUS Plus nie zapisała terminu zgłoszenia.")
        _zapisz_termin(r, "zus.termin_zgloszenia", termin)
    else:
        r.termin("zus.termin_zgloszenia", d.dzien)
    return r.wynik()


def _zgloszenie_osoby(r: Rachunek, d: DaneZgloszenia) -> Obliczenie:
    return _zgloszenie(r, d, DrogaZgloszenia.CEIDG_ALBO_ZUS)


def _zgloszenie_wspolnika_zoo(r: Rachunek, d: DaneZgloszenia) -> Obliczenie:
    # Wspólnik spółki z o.o. zgłasza się za siebie do ZUS, bo nie jest wpisany do CEIDG jako przedsiębiorca.
    return _zgloszenie(r, d, DrogaZgloszenia.ZUS)


def _mzp(r: Rachunek, d: DaneTerminuMzp) -> Obliczenie:
    if d.zmiana.month != 1:
        r.termin("zus.termin_zgloszenia_mzp", d.zmiana, jako="zus.termin_zgloszenia")
        return r.wynik()
    # W styczniu termin to późniejszy z końca miesiąca i siódmego dnia, bo przepis każe dłuższy z tych terminów.
    koniec = r.termin("zus.termin_zgloszenia_mzp_styczen", d.zmiana, jako="zus.mzp_koniec_stycznia")
    siodmy = r.termin("zus.termin_zgloszenia_mzp", d.zmiana, jako="zus.mzp_siedem_dni")
    krotszy = r.porownaj_dni(
        "styczen_krotszy_niz_7_dni",
        "Koniec stycznia wcześniej niż siódmy dzień",
        koniec.dzien_ustawowy,
        Relacja.MNIEJSZE,
        siodmy.dzien_ustawowy,
        _PODSTAWY_MZP,
    )
    _zapisz_termin(r, "zus.termin_zgloszenia", siodmy if krotszy else koniec)
    return r.wynik()


def _chorobowe(r: Rachunek, d: DaneChorobowego) -> Obliczenie:
    if d.mzp_od_stycznia:
        wybor_terminu = r.policz(WYBOR_MZP, DaneTerminuMzp(zmiana=d.powstanie), na_dzien=d.powstanie)
    else:
        wybor_terminu = r.policz(
            WYBOR_ZGLOSZENIA,
            DaneZgloszenia(zdarzenie=Zdarzenie.POWSTANIE_OBOWIAZKU, dzien=d.powstanie, mzp=False),
            na_dzien=d.powstanie,
        )
    termin = wybor_terminu.termin("zus.termin_zgloszenia")
    if termin is None:
        raise ValueError("Reguła zgłoszenia nie zapisała terminu zgłoszenia.")
    _zapisz_termin(r, "zus.termin_zgloszenia", termin)
    w_terminie = d.zlozono <= termin.dzien
    # Złożone w terminie daje dzień wskazany, nie wcześniej niż powstanie. Po terminie liczy się późniejszy z dni.
    if w_terminie:
        chorobowe_od = max(d.wskazany_dzien, d.powstanie)
    else:
        chorobowe_od = max(d.wskazany_dzien, d.zlozono)
    r.ustal("w_terminie", "Złożono w terminie", w_terminie, "Złożenie nie później niż dnia terminu.", (SUS_14_1, SUS_14_1A))
    r.ustal("chorobowe_od", "Początek chorobowego", chorobowe_od, "Ustalony dzień objęcia chorobowym.", (SUS_14_1, SUS_14_1A))
    return r.wynik()


WYBOR_SKLADEK: Wybor[DaneTerminu] = Wybor(
    klucz="zus.termin_skladek",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=_skladki_zoo, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=_skladki_pozostali, okno=Okno(OD, None)),
    ),
)

WYBOR_ZGLOSZENIA: Wybor[DaneZgloszenia] = Wybor(
    klucz="zus.termin_zgloszenia",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=_zgloszenie_osoby, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=_zgloszenie_wspolnika_zoo, okno=Okno(OD, None)),
    ),
)

WYBOR_MZP: Wybor[DaneTerminuMzp] = Wybor(
    klucz="zus.termin_mzp",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=_mzp, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            stan=Stan.NIE_DOTYCZY,
            kod="zus.mzp_nie_dla_wspolnika",
            komunikat="Mały ZUS Plus nie dotyczy wspólnika spółki z o.o.",
            co_dalej="Zgłoś się z pełnymi składkami.",
            okno=Okno(OD, None),
            przepisy=(SUS_18C_1,),
        ),
    ),
)

WYBOR_CHOROBOWEGO: Wybor[DaneChorobowego] = Wybor(
    klucz="zus.poczatek_chorobowego",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=_chorobowe, okno=Okno(OD, None)),),
)
