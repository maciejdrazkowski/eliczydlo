"""Reguły zasiłku macierzyńskiego z podwyższeniem do 1000 zł i wyrównania do 100 % podstawy."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.place.dane_macierzynski import (
    DaneMacierzynskiego,
    DaneWyrownania,
    RodzajMacierzynskiego,
    Wniosek30a,
)
from eliczydlo.moduly.place.podstawy import (
    SR_17C_6,
    SR_17C_7,
    ZAS_31_1,
    ZAS_31_3A,
    ZAS_31_3B,
    ZAS_31_3C,
    ZAS_31_3H,
    ZAS_31_4,
    ZAS_31_4A,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Każda reguła ma swój dzień początku zgodny z tekstem aktu, z którego czyta wartości.
OD_ZASILEK = date(2026, 8, 5)
OD_WYROWNANIE = date(2026, 6, 17)

_RODZICIELSKIE = (RodzajMacierzynskiego.RODZICIELSKI, RodzajMacierzynskiego.RODZICIELSKI_DRUGIEGO_RODZICA)


def _zasilek(r: Rachunek, d: DaneMacierzynskiego) -> Obliczenie:
    _sprawdz_okres(d)
    _sprawdz_wymiar(d)
    if d.wniosek is not None:
        _sprawdz_wniosek(r, d.wniosek)
    stawka = _stawka(r, d)
    podstawa = r.dana("podstawa", "Podstawa wymiaru zasiłku", d.podstawa, Jednostka.ZL)
    miesieczny = r.iloczyn("miesieczny", "Zasiłek za pełny miesiąc", podstawa, stawka, przepisy=(ZAS_31_1,))
    dni = r.dni("dni_zasilku", "Dni zasiłku", d.okres, (ZAS_31_1,))
    dzielnik = r.dana("dni_w_miesiacu_zasilku", "Dzielnik dni zasiłku", Decimal(30), Jednostka.DNI)
    surowy = r.iloraz(
        "zasilek_surowy", "Zasiłek za dni",
        r.iloczyn("zasilek_za_dni", "Zasiłek za pełny miesiąc razy dni", miesieczny, dni),
        dzielnik, przepisy=(ZAS_31_1,),
    )
    podwyzszenie = _podwyzszenie(r, d, miesieczny, dni)
    zasilek: Kwota = surowy
    if d.wymiar_pracy > 0:
        # Praca w czasie urlopu rodzicielskiego zmniejsza obie kwoty o swój udział w etacie.
        czesc = _czesc_bez_pracy(r, d.wymiar_pracy)
        zasilek = r.iloczyn("zasilek_po_wymiarze", "Zasiłek po pracy w czasie urlopu", surowy, czesc, przepisy=(ZAS_31_4A,))
        podwyzszenie = r.iloczyn(
            "podwyzszenie_po_wymiarze", "Podwyższenie po pracy w czasie urlopu", podwyzszenie, czesc, przepisy=(ZAS_31_4A,),
        )
    zasilek_do_grosza = r.zaokraglij(
        "zasilek_macierzynski", "Zasiłek macierzyński do grosza (założenie: do grosza)",
        zasilek, Zaokraglenie.GROSZ_OD_POLOWY, (),
    )
    podwyzszenie_do_grosza = r.zaokraglij(
        "podwyzszenie", "Podwyższenie do grosza (założenie: do grosza)",
        podwyzszenie, Zaokraglenie.GROSZ_OD_POLOWY, (),
    )
    do_wyplaty = r.suma("do_wyplaty", "Do wypłaty", zasilek_do_grosza, podwyzszenie_do_grosza, przepisy=(ZAS_31_3B,))
    r.ustal("finansowanie", "Źródło finansowania", _finansowanie(d), _opis_finansowania(d), (ZAS_31_3H, ZAS_31_3B))
    r.ustal("kod", "Kod zasiłku w RSA", _kod(d.rodzaj), "Kod zasiłku według rodzaju urlopu", (ZAS_31_1,))
    return r.wynik(zasilek_do_grosza, podwyzszenie_do_grosza, do_wyplaty)


def _sprawdz_okres(d: DaneMacierzynskiego) -> None:
    # Usługa dzieli okres na miesiące, więc reguła dostaje jeden miesiąc i odmawia, gdy go nie ma.
    if d.okres.od.year != d.okres.do.year or d.okres.od.month != d.okres.do.month:
        raise Odmowa(
            "place.okres_poza_miesiacem",
            "Okres musi mieścić się w jednym miesiącu.",
            "Podziel okres.",
            pole="okres",
        )


def _sprawdz_wymiar(d: DaneMacierzynskiego) -> None:
    if not Decimal(0) <= d.wymiar_pracy < Decimal(1):
        raise Odmowa(
            "place.wymiar_pracy_bledny",
            "Wymiar pracy musi być od 0 do mniej niż 1.",
            "Wpisz część etatu, na przykład 0,5.",
            pole="wymiar_pracy",
        )
    if d.wymiar_pracy > 0 and d.rodzaj not in _RODZICIELSKIE:
        raise Odmowa(
            "place.wymiar_pracy_nie_dotyczy",
            "Zasiłek zmniejsza się tylko przy pracy w czasie urlopu rodzicielskiego.",
            "Wpisz 0.",
            pole="wymiar_pracy",
        )


def _sprawdz_wniosek(r: Rachunek, w: Wniosek30a) -> None:
    if w.zlozono < w.porod:
        raise Odmowa(
            "place.wniosek_30a_przed_porodem",
            "Wniosek jest wcześniejszy niż poród.",
            "Popraw jedną z dat.",
            pole="wniosek.zlozono",
        )
    termin = r.termin("place.zasilek_termin_wniosku_30a_dni", w.porod, wersja_na=w.zlozono)
    if w.zlozono > termin.dzien:
        raise Odmowa(
            "place.wniosek_30a_po_terminie",
            "Wniosek o 81,5 % złożono później niż 21 dni po porodzie.",
            "Licz zasiłek bez tego wniosku.",
            pole="wniosek.zlozono",
        )


def _stawka(r: Rachunek, d: DaneMacierzynskiego) -> Kwota:
    match d.rodzaj:
        case RodzajMacierzynskiego.OJCOWSKI | RodzajMacierzynskiego.UZUPELNIAJACY:
            return r.przepis("place.zasilek_macierzynski_stopa_100")
        case RodzajMacierzynskiego.MACIERZYNSKI:
            if d.wniosek is not None:
                return r.przepis("place.zasilek_macierzynski_stopa_art_30a")
            return r.przepis("place.zasilek_macierzynski_stopa_100")
        case RodzajMacierzynskiego.RODZICIELSKI:
            # Wyższa stawka przysługuje tylko, gdy wniosek złożono, a urlop nie wypada w pierwszym roku życia.
            if d.wniosek is not None and d.rodzicielski_w_pierwszym_roku:
                return r.przepis("place.zasilek_macierzynski_stopa_art_30a")
            return r.przepis("place.zasilek_macierzynski_stopa_rodzicielski")
        case RodzajMacierzynskiego.RODZICIELSKI_DRUGIEGO_RODZICA:
            return r.przepis("place.zasilek_macierzynski_stopa_rodzicielski")
        case _:
            assert_never(d.rodzaj)


def _podwyzszenie(r: Rachunek, d: DaneMacierzynskiego, miesieczny: Kwota, dni: Kwota) -> Kwota:
    if d.zasilek_bezrobotnej is None:
        bezrobotnej = r.zero("zasilek_bezrobotnej", "Zasiłek dla bezrobotnych", "Matka nie pobiera zasiłku dla bezrobotnych.", (SR_17C_6,))
    else:
        bezrobotnej = r.dana("zasilek_bezrobotnej", "Zasiłek dla bezrobotnych po zaliczce", d.zasilek_bezrobotnej, Jednostka.ZL)
    swiadczenie = r.przepis("rdzen.swiadczenie_rodzicielskie")
    po_bezrobotnej = r.roznica(
        "swiadczenie_po_bezrobotnej", "Świadczenie po zasiłku dla bezrobotnych", swiadczenie, bezrobotnej, przepisy=(SR_17C_6,),
    )
    nieujemne = r.wieksza(
        "swiadczenie_nieujemne", "Świadczenie nie mniej niż zero", po_bezrobotnej,
        r.zero("zero_swiadczenia", "Zero", "Zasiłek dla bezrobotnych nie jest mniejszy niż świadczenie.", (SR_17C_6,)),
        przepisy=(SR_17C_6,),
    )
    roznica = r.roznica(
        "roznica_do_swiadczenia", "Świadczenie minus zasiłek za pełny miesiąc", nieujemne, miesieczny, przepisy=(ZAS_31_3A,),
    )
    za_miesiac = r.wieksza(
        "podwyzszenie_miesieczne", "Podwyższenie za pełny miesiąc", roznica,
        r.zero("zero_podwyzszenia", "Zero", "Zasiłek nie jest niższy niż świadczenie.", (ZAS_31_3A,)),
        przepisy=(ZAS_31_3A,),
    )
    # Dzielnik to liczba dni kalendarzowego miesiąca, bo tak liczy ustawa o świadczeniu rodzicielskim.
    dni_miesiaca = r.dni(
        "dni_miesiaca", "Dni miesiąca kalendarzowego", Okres.miesiac(d.okres.od.year, d.okres.od.month), (SR_17C_7,),
    )
    return r.proporcja("podwyzszenie_za_dni", "Podwyższenie za dni zasiłku", za_miesiac, dni, dni_miesiaca, (ZAS_31_3C, SR_17C_7))


def _czesc_bez_pracy(r: Rachunek, wymiar: Decimal) -> Kwota:
    jeden = r.dana("jeden", "Jeden", Decimal(1), Jednostka.ULAMEK)
    udzial = r.dana("wymiar_pracy", "Część etatu w czasie urlopu", wymiar, Jednostka.ULAMEK)
    return r.roznica("czesc_bez_pracy", "Część zasiłku bez pracy", jeden, udzial, przepisy=(ZAS_31_4A,))


def _finansowanie(d: DaneMacierzynskiego) -> str:
    if d.ojciec_a_matka_nieubezpieczona and d.rodzaj in _RODZICIELSKIE:
        return "budżet państwa"
    return "ubezpieczenie chorobowe"


def _opis_finansowania(d: DaneMacierzynskiego) -> str:
    if d.ojciec_a_matka_nieubezpieczona and d.rodzaj in _RODZICIELSKIE:
        return "Zasiłek finansuje budżet państwa, bo ojciec albo matka nie podlegał ubezpieczeniu."
    return "Zasiłek finansuje ubezpieczenie chorobowe. Podwyższenie zawsze finansuje budżet państwa."


def _kod(rodzaj: RodzajMacierzynskiego) -> str:
    match rodzaj:
        case RodzajMacierzynskiego.MACIERZYNSKI:
            return "311"
        case RodzajMacierzynskiego.UZUPELNIAJACY:
            return "325"
        case RodzajMacierzynskiego.OJCOWSKI:
            return "327"
        case RodzajMacierzynskiego.RODZICIELSKI | RodzajMacierzynskiego.RODZICIELSKI_DRUGIEGO_RODZICA:
            return "319"
        case _:
            assert_never(rodzaj)


def _wyrownanie(r: Rachunek, d: DaneWyrownania) -> Obliczenie:
    if d.rodzicielski_w_pierwszym_roku:
        raise Odmowa(
            "place.wyrownanie_nie_przysluguje",
            "W pierwszym roku życia dziecka pobrano zasiłek za urlop rodzicielski.",
            "Nie zapisuj wniosku o wyrównanie.",
            pole="rodzicielski_poza_firma",
        )
    rok = r.dana("rok_zycia", "Rok życia dziecka", Decimal(1), Jednostka.LATA)
    granica = r.przesun("koniec_pierwszego_roku", "Koniec pierwszego roku życia", d.porod, rok, (ZAS_31_4,))
    if r.porownaj_dni("wniosek_przed_rokiem", "Wniosek przed końcem pierwszego roku", r.dzien, Relacja.MNIEJSZE, granica, (ZAS_31_4,)):
        raise Odmowa(
            "place.wyrownanie_przed_rokiem",
            "Dziecko nie skończyło jeszcze roku, więc nie wiadomo, czy wyrównanie się należy.",
            "Zapisz wniosek po pierwszych urodzinach.",
            pole="zlozono",
        )
    stawka = r.przepis("place.wyrownanie_macierzynskiego_stawka")
    dzielnik = r.dana("dzielnik_dni", "Dzielnik dni zasiłku", Decimal(30), Jednostka.DNI)
    naleznosci: list[Kwota] = []
    wyplacone: list[Kwota] = []
    for nr, czesc in enumerate(d.czesci):
        dni = r.dni(f"dni.{nr}", f"Dni części {nr + 1}", czesc.okres, (ZAS_31_4,))
        podstawa = r.dana(f"podstawa.{nr}", f"Podstawa części {nr + 1}", czesc.podstawa, Jednostka.ZL)
        za_dni = r.iloczyn(f"za_dni.{nr}", f"Podstawa razy dni części {nr + 1}", podstawa, dni, stawka, przepisy=(ZAS_31_4,))
        naleznosci.append(r.iloraz(f"naleznosc.{nr}", f"Należność za część {nr + 1}", za_dni, dzielnik, przepisy=(ZAS_31_4,)))
        wyplacone.append(r.dana(f"wyplacono.{nr}", f"Wypłacono za część {nr + 1}", czesc.wyplacono, Jednostka.ZL))
    naleznosc = r.suma("naleznosc_razem", "Należny zasiłek z części", *naleznosci, przepisy=(ZAS_31_4,))
    zaplacono = r.suma("zaplacono", "Wypłacony zasiłek z podwyższeniem", *wyplacone, przepisy=(ZAS_31_4,))
    roznica = r.roznica("roznica_wyrownania", "Należność minus wypłacono", naleznosc, zaplacono, przepisy=(ZAS_31_4,))
    nieujemne = r.wieksza(
        "wyrownanie_nieujemne", "Wyrównanie nie mniej niż zero", roznica,
        r.zero("zero_wyrownania", "Zero", "Wypłacono co najmniej tyle, ile się należy.", (ZAS_31_4,)),
        przepisy=(ZAS_31_4,),
    )
    wyrownanie = r.zaokraglij(
        "wyrownanie", "Wyrównanie do grosza (założenie: do grosza)", nieujemne, Zaokraglenie.GROSZ_OD_POLOWY, (),
    )
    return r.wynik(wyrownanie)


WYBOR_ZASILKU_MACIERZYNSKIEGO: Wybor[DaneMacierzynskiego] = Wybor(
    klucz="place.zasilek_macierzynski",
    od=OD_ZASILEK,
    wiersze=(Wiersz(gdy=Gdy(), regula=_zasilek, okno=Okno(OD_ZASILEK, None)),),
)

WYBOR_WYROWNANIA_MACIERZYNSKIEGO: Wybor[DaneWyrownania] = Wybor(
    klucz="place.wyrownanie_macierzynskiego",
    od=OD_WYROWNANIE,
    wiersze=(Wiersz(gdy=Gdy(), regula=_wyrownanie, okno=Okno(OD_WYROWNANIE, None)),),
)
