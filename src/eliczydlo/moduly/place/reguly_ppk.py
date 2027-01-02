"""Reguły PPK: obowiązek umowy o prowadzenie, stan uczestnictwa na dzień wypłaty i wpłaty za wypłatę.

Reguły czytają tylko dane z przekazanych wejść i przepisy. Zdarzenia z bazy i składanie danych są w `usluga_ppk`.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.place.dane_ppk import DaneStanuPpk, DaneUmowyPpk, DaneWplatPpk
from eliczydlo.moduly.place.podstawy import (
    PPK_2_1_18,
    PPK_7_1,
    PPK_13_1_1,
    PPK_15_1,
    PPK_15_2,
    PPK_16_1,
    PPK_23_2,
    PPK_23_5,
    PPK_23_6,
    PPK_23_8,
    PPK_23_9,
    PPK_23_11,
    PPK_26_1,
    PPK_27_1,
    PPK_27_2,
    PPK_27_5,
    PPK_28_1,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import Okno, dzien_przed
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny od początku 2026 roku, tak jak w pozostałych wyborach płac.
OD = date(2026, 1, 1)
OKNO = Okno(OD, None)


def _nie_wymagana(r: Rachunek, opis: str, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    r.ustal("wymagana", "Umowa o prowadzenie PPK jest wymagana", False, opis, przepisy)
    return r.wynik()


def obowiazek_umowy_ppk(r: Rachunek, d: DaneUmowyPpk) -> Obliczenie:
    # Kolejność jak w art. 2, 13, 15 i 16: pierwszy spełniony warunek kończy z wynikiem „nie wymagana”.
    if not d.osoba_zatrudniona:
        return _nie_wymagana(r, "Osoba nie jest osobą zatrudnioną w rozumieniu ustawy.", (PPK_2_1_18,))
    wiek_70 = r.przesun(
        "wiek_70", "Siedemdziesiąte urodziny", d.data_urodzenia, r.przepis("place.ppk_wiek_konca"), (PPK_15_1,)
    )
    if r.porownaj_dni(
        "ma_70", "Ukończone 70 lat najpóźniej w pierwszym dniu zatrudnienia", wiek_70, Relacja.NIE_WIEKSZE,
        d.dzien_zatrudnienia, (PPK_15_1,),
    ):
        return _nie_wymagana(r, "Osoba ukończyła 70 lat najpóźniej w pierwszym dniu zatrudnienia.", (PPK_15_1,))
    wiek_55 = r.przesun(
        "wiek_55", "Pięćdziesiąte piąte urodziny", d.data_urodzenia, r.przepis("place.ppk_wiek_wniosku"), (PPK_15_2,)
    )
    if not d.wniosek and r.porownaj_dni(
        "ma_55", "Ukończone 55 lat najpóźniej w pierwszym dniu zatrudnienia", wiek_55, Relacja.NIE_WIEKSZE,
        d.dzien_zatrudnienia, (PPK_15_2,),
    ):
        return _nie_wymagana(r, "Osoba ukończyła 55 lat i nie złożyła wniosku o PPK.", (PPK_15_2,))
    if d.mikro_wszyscy_zrezygnowali:
        return _nie_wymagana(
            r, "Mikroprzedsiębiorca, a wszystkie osoby zatrudnione złożyły deklarację.", (PPK_13_1_1,)
        )
    if d.rezygnacja:
        return _nie_wymagana(r, "Osoba złożyła rezygnację przed terminem zawarcia umowy.", (PPK_16_1,))
    koniec = r.przesun(
        "koniec_3_miesiecy", "Ostatni dzień 3 miesięcy zatrudnienia", dzien_przed(d.poczatek_liczenia),
        r.przepis("place.ppk_okres_zatrudnienia"), (PPK_16_1,),
    )
    termin = r.termin("place.termin_umowa_prowadzenie_ppk", koniec)
    r.termin("place.termin_umowa_zarzadzanie_ppk", termin.dzien)
    r.ustal(
        "wymagana", "Umowa o prowadzenie PPK jest wymagana", True,
        "Osoba zatrudniona nie ma umowy o prowadzenie PPK, a termin zawarcia liczy się od końca 3 miesięcy.",
        (PPK_7_1, PPK_16_1),
    )
    return r.wynik()


def stan_ppk(r: Rachunek, d: DaneStanuPpk) -> Obliczenie:
    if d.umowa_od is None:
        return _wplacac(r, False, "Nie ma umowy o prowadzenie PPK.", (PPK_28_1,))
    if not r.porownaj_dni(
        "umowa_od", "Umowa o prowadzenie PPK zawarta przed wypłatą", d.umowa_od, Relacja.NIE_WIEKSZE, r.dzien,
        (PPK_28_1,),
    ):
        return _wplacac(r, False, "Umowa o prowadzenie PPK jest późniejsza niż wypłata.", (PPK_28_1,))
    wiek_70 = r.przesun(
        "wiek_70", "Siedemdziesiąte urodziny", d.data_urodzenia, r.przepis("place.ppk_wiek_konca"), (PPK_23_8,)
    )
    wiek_55 = r.przesun(
        "wiek_55", "Pięćdziesiąte piąte urodziny", d.data_urodzenia, r.przepis("place.ppk_wiek_wniosku"), (PPK_23_9,)
    )
    if d.rezygnacja is None:
        return _wplacac(r, True, "Nie złożono rezygnacji z wpłat.", (PPK_23_2,))
    if d.wniosek is not None and r.porownaj_dni(
        "wniosek_po_rezygnacji", "Wniosek złożono po rezygnacji", d.rezygnacja, Relacja.MNIEJSZE, d.wniosek,
        (PPK_23_11,),
    ):
        start = r.poczatek_nastepnego_miesiaca("start_wplat", "Początek wpłat po wniosku", d.wniosek, (PPK_23_11,))
        wniosek_70 = r.porownaj_dni(
            "ma_70_przy_wniosku", "Ukończone 70 lat w dniu wniosku", wiek_70, Relacja.NIE_WIEKSZE, d.wniosek,
            (PPK_23_8,),
        )
        if r.porownaj_dni(
            "po_wniosku", "Początek wpłat z wniosku nie jest późniejszy niż wypłata", start, Relacja.NIE_WIEKSZE,
            r.dzien, (PPK_23_11,),
        ) and not wniosek_70:
            return _wplacac(r, True, "Wniosek o wpłaty złożono po rezygnacji, a wpłaty już się zaczęły.", (PPK_23_11,))
    koniec = r.koniec_roku("koniec_roku_cyklu", "Koniec roku początku cyklu", d.poczatek_cyklu, (PPK_23_5,))
    informacja = r.termin("place.termin_informacji_ppk", koniec)
    if r.porownaj_dni(
        "po_informacji", "Rezygnacja złożona po terminie informacji o cyklu", d.rezygnacja, Relacja.WIEKSZE,
        informacja.dzien, (PPK_23_6,),
    ):
        return _wplacac(r, False, "Rezygnacja po terminie informacji o cyklu to ponowna rezygnacja.", (PPK_23_6,))
    if r.porownaj_dni(
        "ma_70_przed_cyklem", "Ukończone 70 lat przed początkiem cyklu", wiek_70, Relacja.MNIEJSZE, d.poczatek_cyklu,
        (PPK_23_8,),
    ):
        return _wplacac(r, False, "Osoba ukończyła 70 lat przed początkiem cyklu, więc nie wpłaca się.", (PPK_23_8,))
    if r.porownaj_dni(
        "ma_55_przed_cyklem", "Ukończone 55 lat przed początkiem cyklu bez wniosku", wiek_55, Relacja.MNIEJSZE,
        d.poczatek_cyklu, (PPK_23_9,),
    ):
        return _wplacac(r, False, "Osoba ukończyła 55 lat przed początkiem cyklu i nie złożyła wniosku.", (PPK_23_9,))
    return _wplacac(r, True, "Rezygnacja była przed cyklem, a osoba nie ukończyła 70 lat.", (PPK_23_6,))


def _wplacac(r: Rachunek, wplacac: bool, opis: str, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    r.ustal("wplacac", "Wpłaty do PPK na dzień wypłaty", wplacac, opis, przepisy)
    return r.wynik()


def wplaty_ppk(r: Rachunek, d: DaneWplatPpk) -> Obliczenie:
    wynagrodzenie = r.dana("wynagrodzenie", "Wynagrodzenie w miesiącu wypłaty", d.wynagrodzenie, Jednostka.ZL)
    wczesniejsze = r.dana(
        "wynagrodzenie_wczesniejsze", "Wynagrodzenie wcześniejszych wypłat miesiąca", d.wynagrodzenie_wczesniejsze,
        Jednostka.ZL,
    )
    razem = r.suma("razem", "Wynagrodzenie miesiąca", wynagrodzenie, wczesniejsze, przepisy=(PPK_27_2,))
    prog = r.iloczyn(
        "prog", "Próg 1,2 minimalnego wynagrodzenia", r.przepis("rdzen.minimalne_wynagrodzenie"),
        r.przepis("place.ppk_krotnosc_minimalnego"), przepisy=(PPK_27_2,),
    )
    ponad_prog = r.porownaj(
        "ponad_prog", "Wynagrodzenie miesiąca ponad 1,2 minimalnego", razem, Relacja.WIEKSZE, prog,
        (PPK_27_2, PPK_27_5),
    )
    pelna = r.przepis("place.ppk_wplata_uczestnika")
    deklarowana = r.dana("podstawowa_deklarowana", "Wpłata podstawowa z deklaracji", d.podstawowa, Jednostka.ULAMEK)
    # Ponad próg wpłata wraca do 2 %, a obniżona deklaracja przestaje działać (art. 27 ust. 2 i 5).
    stawka = pelna if ponad_prog else deklarowana
    wplata_podstawowa = r.iloczyn(
        "wplata_podstawowa", "Wpłata podstawowa uczestnika", wynagrodzenie, stawka, przepisy=(PPK_27_1,)
    )
    wczesniej_jest = r.porownaj(
        "wczesniej_jest", "Wcześniejsze wypłaty w miesiącu", wczesniejsze, Relacja.WIEKSZE,
        r.zero("brak_wczesniejszych", "Brak wcześniejszych wypłat", "nie ma wcześniejszych wypłat", (PPK_27_5,)),
        (PPK_27_5,),
    )
    wczesniej_ponad = r.porownaj(
        "wczesniej_ponad", "Wcześniejsze wypłaty ponad próg", wczesniejsze, Relacja.WIEKSZE, prog, (PPK_27_5,)
    )
    podstawowa_nizej = r.porownaj(
        "podstawowa_nizej", "Wpłata podstawowa niższa niż 2 %", deklarowana, Relacja.MNIEJSZE, pelna, (PPK_27_5,)
    )
    if ponad_prog and podstawowa_nizej and wczesniej_jest and not wczesniej_ponad:
        roznica = r.roznica("roznica_do_pelnej", "Różnica do 2 %", pelna, deklarowana, przepisy=(PPK_27_5,))
        doplata = r.iloczyn(
            "doplata", "Dopłata za wcześniejsze wypłaty miesiąca", wczesniejsze, roznica, przepisy=(PPK_27_5,)
        )
    else:
        doplata = r.zero("doplata", "Dopłata za wcześniejsze wypłaty miesiąca", "brak dopłaty", (PPK_27_5,))
    dodatkowa = r.iloczyn(
        "dodatkowa_uczestnika", "Wpłata dodatkowa uczestnika", wynagrodzenie,
        r.dana("dodatkowa_uczestnika", "Wpłata dodatkowa uczestnika z deklaracji", d.dodatkowa_uczestnika, Jednostka.ULAMEK),
        przepisy=(PPK_27_1,),
    )
    suma_uczestnika = r.suma(
        "suma_uczestnika", "Wpłata uczestnika przed zaokrągleniem", wplata_podstawowa, doplata, dodatkowa,
        przepisy=(PPK_27_1,), jednostka=Jednostka.ZL,
    )
    wplata_uczestnika = r.zaokraglij(
        "wplata_uczestnika", "Wpłata uczestnika", suma_uczestnika, Zaokraglenie.GROSZ_OD_POLOWY, (PPK_27_1,)
    )
    stawka_pracodawcy = r.suma(
        "stawka_pracodawcy", "Wpłata pracodawcy w ułamku",
        r.przepis("place.ppk_wplata_pracodawcy"),
        r.dana(
            "dodatkowa_pracodawcy", "Wpłata dodatkowa pracodawcy z deklaracji", d.dodatkowa_pracodawcy,
            Jednostka.ULAMEK,
        ),
        przepisy=(PPK_26_1,), jednostka=Jednostka.ULAMEK,
    )
    surowa_pracodawcy = r.iloczyn(
        "wplata_pracodawcy_surowa", "Wpłata pracodawcy przed zaokrągleniem", wynagrodzenie, stawka_pracodawcy,
        przepisy=(PPK_26_1,),
    )
    wplata_pracodawcy = r.zaokraglij(
        "wplata_pracodawcy", "Wpłata pracodawcy", surowa_pracodawcy, Zaokraglenie.GROSZ_OD_POLOWY, (PPK_26_1,)
    )
    r.termin("place.termin_wplaty_ppk", r.dzien)
    return r.wynik(wplata_uczestnika, wplata_pracodawcy)


WYBOR_UMOWY_PPK: Wybor[DaneUmowyPpk] = Wybor(
    klucz="place.ppk_umowa",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=obowiazek_umowy_ppk, okno=OKNO),),
)

WYBOR_STANU_PPK: Wybor[DaneStanuPpk] = Wybor(
    klucz="place.ppk_stan",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=stan_ppk, okno=OKNO),),
)

WYBOR_WPLAT_PPK: Wybor[DaneWplatPpk] = Wybor(
    klucz="place.ppk_wplaty",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=wplaty_ppk, okno=OKNO),),
)
