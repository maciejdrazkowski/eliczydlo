"""Reguła zawieszenia działalności: czy wolno zawiesić, do kiedy i czy okres jest dość długi."""

from __future__ import annotations

import calendar
from datetime import date

from eliczydlo.moduly.rdzen.dane_dzialalnosc import DaneZawieszenia, Zatrudnienie
from eliczydlo.moduly.rdzen.podstawy_dzialalnosci import (
    KPA_57_3,
    KRS_20D,
    PP_22_1,
    PP_22_5,
    PP_23_1,
    PP_23_2,
    PP_23_3,
    PP_23_4,
    PP_24_3,
    PP_24_6,
    PP_24_7,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres, dzien_przed
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Zawieszenie z wnioskiem do KRS i termin z art. 23 ust. 2 weszły w życie 12.06.2024, więc wcześniej reguły nie ma.
OD = date(2024, 6, 12)

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.zawieszenie_pracownicy",
    "rdzen.wznowienie_przed_zawieszeniem",
    "rdzen.zawieszenie_brak_odpowiedzi",
    "rdzen.zawieszenie_wspolnicy",
    "rdzen.zawieszenie_brak_wniosku",
    "rdzen.zawieszenie_przed_wnioskiem",
    "rdzen.zawieszenie_za_dlugie",
    "rdzen.zawieszenie_za_krotkie",
)

_OPIS_OSTATNI = "Ostatni dzień zawieszenia to dzień przed wznowieniem."
_OPIS_OSTATNI_KRS = "Bez wniosku o wznowienie zawieszenie kończy się najpóźniej po 24 miesiącach."
_OPIS_BEZTERMINOWO = "Zawieszenie trwa bez terminu, aż przedsiębiorca złoży wniosek o wznowienie."
_OPIS_CALY_LUTY = "Okres obejmuje wyłącznie pełny luty, więc minimalny okres to liczba dni lutego."


def sprawdz_start(d: DaneZawieszenia, dzien: date) -> None:
    """Warunki wspólne dla każdej formy: firma nie może mieć pracujących, a wznowienie musi być po dniu zawieszenia."""
    if d.zatrudnienie is Zatrudnienie.PRACUJACY:
        raise Odmowa(
            "rdzen.zawieszenie_pracownicy",
            "Firma z pracującymi pracownikami nie może zawiesić działalności.",
            "Zawieszenie jest możliwe, gdy pracowników nie ma albo wszyscy są na urlopach rodzicielskich.",
            pole="zatrudnienie",
            przepisy=(PP_22_1,),
        )
    if d.dzien_wznowienia is not None and d.dzien_wznowienia <= dzien:
        raise Odmowa(
            "rdzen.wznowienie_przed_zawieszeniem",
            "Wznowienie musi być po dniu zawieszenia.",
            "Popraw jedną z dat.",
            pole="dzien_wznowienia",
        )


def zawieszenie_ceidg(r: Rachunek, d: DaneZawieszenia) -> Obliczenie:
    sprawdz_start(d, r.dzien)
    if r.cechy.forma is Forma.SPOLKA_CYWILNA:
        if d.wszyscy_wspolnicy is None:
            raise Odmowa(
                "rdzen.zawieszenie_brak_odpowiedzi",
                "Zaznacz, czy zawieszają wszyscy wspólnicy.",
                "Uzupełnij odpowiedź.",
                pole="wszyscy_wspolnicy",
            )
        if not d.wszyscy_wspolnicy:
            raise Odmowa(
                "rdzen.zawieszenie_wspolnicy",
                "Zawieszenie spółki cywilnej działa dopiero wtedy, gdy zawieszą wszyscy wspólnicy.",
                "Poczekaj na wnioski pozostałych wspólników.",
                pole="wszyscy_wspolnicy",
                przepisy=(PP_22_5,),
            )
    if d.dzien_wznowienia is None:
        r.ustal("bezterminowo", "Zawieszenie bez terminu", True, _OPIS_BEZTERMINOWO, (PP_23_1,))
        return r.wynik()
    koniec = dzien_przed(d.dzien_wznowienia)
    r.ustal("ostatni_dzien", "Ostatni dzień zawieszenia", koniec, _OPIS_OSTATNI, (PP_24_7,))
    okres = Okres(r.dzien, koniec)
    dlugosc = r.dni("dlugosc", "Długość zawieszenia", okres, (PP_23_1,))
    return _dlugosc_okresu(r, dlugosc, okres)


def zawieszenie_krs(r: Rachunek, d: DaneZawieszenia) -> Obliczenie:
    sprawdz_start(d, r.dzien)
    if d.dzien_wniosku is None:
        raise Odmowa(
            "rdzen.zawieszenie_brak_wniosku",
            "Podaj dzień złożenia wniosku do KRS.",
            "Uzupełnij datę.",
            pole="dzien_wniosku",
        )
    if not r.porownaj_dni(
        "po_wniosku", "Zawieszenie nie zaczyna się przed wnioskiem", r.dzien, Relacja.NIE_MNIEJSZE, d.dzien_wniosku,
        (PP_24_3,),
    ):
        raise Odmowa(
            "rdzen.zawieszenie_przed_wnioskiem",
            "Zawieszenie spółki nie może zacząć się przed dniem złożenia wniosku.",
            "Popraw datę.",
            pole="dzien_wniosku",
            przepisy=(PP_24_3,),
        )
    najpozniej = r.przesun(
        "najpozniejszy_dzien",
        "Najpóźniejszy dzień zawieszenia",
        r.dzien,
        r.przepis("rdzen.zawieszenie_krs_miesiace"),
        (PP_23_2, PP_23_4, KPA_57_3, KRS_20D),
    )
    if d.dzien_wznowienia is None:
        r.ustal("ostatni_dzien", "Ostatni dzień zawieszenia", najpozniej, _OPIS_OSTATNI_KRS, (PP_24_6, KRS_20D))
        return r.wynik()
    koniec = dzien_przed(d.dzien_wznowienia)
    r.ustal("ostatni_dzien", "Ostatni dzień zawieszenia", koniec, _OPIS_OSTATNI, (PP_24_7,))
    okres = Okres(r.dzien, koniec)
    dlugosc = r.dni("dlugosc", "Długość zawieszenia", okres, (PP_23_1,))
    if not r.porownaj_dni(
        "w_granicy", "Koniec nie jest później niż najpóźniejszy dzień", koniec, Relacja.NIE_WIEKSZE, najpozniej,
        (PP_23_2,),
    ):
        raise Odmowa(
            "rdzen.zawieszenie_za_dlugie",
            "Spółka z o.o. może zawiesić działalność najwyżej na 24 miesiące.",
            "Podaj wcześniejszy dzień wznowienia.",
            pole="dzien_wznowienia",
            przepisy=(PP_23_2,),
        )
    return _dlugosc_okresu(r, dlugosc, okres)


def _dlugosc_okresu(r: Rachunek, dlugosc: Kwota, okres: Okres) -> Obliczenie:
    if _caly_luty(okres):
        # Przepis przyjmuje wtedy liczbę dni lutego, więc krótszy okres niż 30 dni jest dopuszczony.
        r.ustal("caly_luty", "Okres obejmuje cały luty", True, _OPIS_CALY_LUTY, (PP_23_3,))
        return r.wynik(dlugosc)
    minimum = r.przepis("rdzen.zawieszenie_minimum_dni")
    if not r.porownaj("dosc_dlugie", "Zawieszenie trwa co najmniej minimum", dlugosc, Relacja.NIE_MNIEJSZE, minimum,
                      (PP_23_1,)):
        raise Odmowa(
            "rdzen.zawieszenie_za_krotkie",
            f"Zawieszenie musi trwać co najmniej {minimum.wartosc} dni.",
            "Podaj późniejszy dzień wznowienia.",
            pole="dzien_wznowienia",
            przepisy=(PP_23_1,),
        )
    return r.wynik(dlugosc)


def _caly_luty(okres: Okres) -> bool:
    if okres.od.month != 2 or okres.od.day != 1:
        return False
    return okres.do == date(okres.od.year, 2, calendar.monthrange(okres.od.year, 2)[1])


ZAWIESZENIE = Wybor(
    klucz="rdzen.zawieszenie",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=zawieszenie_ceidg, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=zawieszenie_krs, okno=Okno(OD, None)),
    ),
)

WYBORY: tuple[Wybor[DaneZawieszenia], ...] = (ZAWIESZENIE,)
