"""Reguła zasiłku opiekuńczego: wiek dziecka, art. 34, limity dni w grupach i roku oraz kwota do grosza."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.place.dane_nieobecnosci import RodzajOpieki
from eliczydlo.moduly.place.dane_opieka import DaneOpieki, WykorzystaneDni
from eliczydlo.moduly.place.podstawy import (
    ZAS_11_5,
    ZAS_32_1_PKT_1,
    ZAS_32_1_PKT_2,
    ZAS_32_1_PKT_2A,
    ZAS_32_1_PKT_2B,
    ZAS_33_1_PKT_1,
    ZAS_33_1_PKT_1A,
    ZAS_33_1_PKT_2,
    ZAS_33_2,
    ZAS_34,
    ZAS_35_1,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Zasiłek opiekuńczy liczy się z tekstu DU/2026/854, od stanu prawnego 17.06.2026.
OD_OPIEKI = date(2026, 6, 17)


def sprawdz_dni_ujemne(w: WykorzystaneDni) -> None:
    # Dni u innych płatników nie mogą być ujemne, bo ujemny limit zawyżałby zasiłek.
    for nazwa, liczba in (("dzieci", w.dzieci), ("niepelnosprawne", w.niepelnosprawne), ("inni", w.inni)):
        if liczba < 0:
            raise Odmowa(
                "place.dni_ujemne",
                "Liczba dni nie może być ujemna.",
                "Wpisz 0 albo więcej.",
                pole=f"dni_u_innych.{nazwa}",
            )


def _zasilek(r: Rachunek, d: DaneOpieki) -> Obliczenie:
    _sprawdz_okres(d.okres)
    sprawdz_dni_ujemne(d.wykorzystane)
    dni = r.dni("dni_okresu", "Dni okresu", d.okres)
    if d.rodzaj is RodzajOpieki.INNY_CZLONEK:
        if d.urodzenie_dziecka is not None:
            raise Odmowa(
                "place.urodzenie_nie_dotyczy",
                "Datę urodzenia podaje się tylko przy opiece nad dzieckiem.",
                "Wyczyść to pole.",
                pole="urodzenie_dziecka",
            )
        # Inni członkowie rodziny nie mają wyjątku z art. 34, więc samo wpisanie innych opiekunów blokuje zasiłek.
        zablokowany = d.inni_moga_zapewnic_opieke
    else:
        if d.urodzenie_dziecka is None:
            raise Odmowa(
                "place.brak_urodzenia_dziecka",
                "Nie podano daty urodzenia dziecka.",
                "Wpisz datę urodzenia.",
                pole="urodzenie_dziecka",
            )
        _sprawdz_wiek(r, d, d.urodzenie_dziecka)
        zablokowany = _zablokowany_art34(r, d)
    # Dni objęte art. 34 nie są dniami ponad limit, więc przy blokadzie nie dostają żadnej reszty.
    dopuszczone = (
        r.zero(
            "dni_dopuszczone", "Dni dopuszczone", "Inni członkowie rodziny mogą zapewnić opiekę.", (ZAS_34,),
            jednostka=Jednostka.DNI,
        )
        if zablokowany
        else dni
    )
    wolne_w_grupie = _wolne_w_grupie(r, d.rodzaj, d.wykorzystane)
    wolne_lacznie = _wolne_lacznie(r, d)
    mniejsza = r.mniejsza(
        "dni_do_limitu", "Dni mieszczące się w limitach", dopuszczone, wolne_w_grupie, wolne_lacznie,
        przepisy=(ZAS_33_1_PKT_1, ZAS_33_2),
    )
    zero = r.zero("zero_dni", "Zero dni", "Wyczerpany limit nie daje ujemnych dni.", (ZAS_33_2,), jednostka=Jednostka.DNI)
    dni_zasilku = r.wieksza("dni_zasilku", "Dni zasiłku", mniejsza, zero, przepisy=(ZAS_33_2,))
    r.roznica("dni_ponad_limit", "Dni ponad limit", dopuszczone, dni_zasilku, przepisy=(ZAS_33_2,))
    stawka = r.przepis("place.zasilek_opiekunczy_stopa")
    podstawa = r.dana("podstawa_zasilku", "Podstawa wymiaru zasiłku", d.podstawa, Jednostka.ZL)
    miesieczny = r.iloczyn("zasilek_miesieczny", "Zasiłek miesięczny", podstawa, stawka, przepisy=(ZAS_35_1,))
    dzielnik = r.przepis("place.dni_miesiaca_zasilkowego")
    surowy = r.proporcja(
        "zasilek_surowy", "Zasiłek za dni", miesieczny, dni_zasilku, dzielnik, przepisy=(ZAS_35_1, ZAS_11_5),
    )
    zasilek = r.zaokraglij("zasilek_opiekunczy", "Zasiłek opiekuńczy", surowy, Zaokraglenie.GROSZ_OD_POLOWY, (ZAS_35_1,))
    return r.wynik(zasilek)


def _sprawdz_okres(okres: Okres) -> None:
    # Miesiąc zasiłkowy jest jednostką reguły, a okres przez dwa miesiące dzieli usługa.
    if (okres.od.year, okres.od.month) != (okres.do.year, okres.do.month):
        raise Odmowa(
            "place.okres_poza_miesiacem",
            "Zasiłek liczy się w jednym miesiącu kalendarzowym.",
            "Podziel okres na miesiące.",
            pole="okres",
        )


def _sprawdz_wiek(r: Rachunek, d: DaneOpieki, urodzenie: date) -> None:
    wiek, przepisy = _wiek(r, d.rodzaj)
    urodziny = r.przesun("urodziny", "Urodziny, od których zasiłek się nie należy", urodzenie, wiek, przepisy)
    przed_urodzinami = r.porownaj_dni(
        "ostatni_dzien_przed_urodzinami", "Ostatni dzień okresu przed urodzinami", d.okres.do, Relacja.MNIEJSZE,
        urodziny, przepisy,
    )
    if not przed_urodzinami:
        raise Odmowa(
            "place.dziecko_za_duze",
            "W tym okresie dziecko ma już tyle lat, że zasiłek się nie należy.",
            "Skróć okres do dnia przed urodzinami albo zmień rodzaj opieki.",
            pole="okres",
        )


def _wiek(r: Rachunek, rodzaj: RodzajOpieki) -> tuple[Kwota, tuple[Podstawa, ...]]:
    match rodzaj:
        case RodzajOpieki.DZIECKO_DO_8:
            return r.przepis("place.opieka_wiek_zamkniecie"), (ZAS_32_1_PKT_1,)
        case RodzajOpieki.CHORE_DZIECKO_DO_14:
            return r.przepis("place.opieka_wiek_chore"), (ZAS_32_1_PKT_2,)
        case RodzajOpieki.DZIECKO_NIEPELNOSPRAWNE_2A | RodzajOpieki.DZIECKO_NIEPELNOSPRAWNE_2B:
            return r.przepis("place.opieka_wiek_niepelnosprawne"), (ZAS_32_1_PKT_2A, ZAS_32_1_PKT_2B)
        case RodzajOpieki.INNY_CZLONEK:
            raise ValueError("Inny członek rodziny nie ma wieku dziecka.")
        case _:
            assert_never(rodzaj)


def _zablokowany_art34(r: Rachunek, d: DaneOpieki) -> bool:
    # Art. 34: gdy inni członkowie mogą zapewnić opiekę, zasiłek się nie należy.
    # Wyjątek dotyczy chorego dziecka do 2 lat, a nie każdego dziecka.
    if not d.inni_moga_zapewnic_opieke:
        return False
    if d.rodzaj not in (RodzajOpieki.CHORE_DZIECKO_DO_14, RodzajOpieki.DZIECKO_NIEPELNOSPRAWNE_2A):
        return True
    if d.urodzenie_dziecka is None:
        return True
    wyjatek = r.przepis("place.zasilek_opieka_chore_dziecko_wiek_lat")
    drugie_urodziny = r.przesun(
        "drugie_urodziny", "Drugie urodziny dziecka", d.urodzenie_dziecka, wyjatek, (ZAS_34,),
    )
    przed_drugimi = r.porownaj_dni(
        "ostatni_dzien_przed_drugimi_urodzinami", "Ostatni dzień okresu przed drugimi urodzinami", d.okres.do,
        Relacja.MNIEJSZE, drugie_urodziny, (ZAS_34,),
    )
    return not przed_drugimi


def _wolne_w_grupie(r: Rachunek, rodzaj: RodzajOpieki, w: WykorzystaneDni) -> Kwota:
    # Każda grupa ma własny limit z art. 33 ust. 1, a wykorzystane dni liczy się w tej samej grupie.
    match rodzaj:
        case RodzajOpieki.DZIECKO_DO_8 | RodzajOpieki.CHORE_DZIECKO_DO_14:
            limit = r.przepis("place.zasilek_opieka_limit_grupa_a")
            zuzyte, przepis = w.dzieci, ZAS_33_1_PKT_1
        case RodzajOpieki.DZIECKO_NIEPELNOSPRAWNE_2A | RodzajOpieki.DZIECKO_NIEPELNOSPRAWNE_2B:
            limit = r.przepis("place.zasilek_opieka_limit_grupa_b")
            zuzyte, przepis = w.niepelnosprawne, ZAS_33_1_PKT_1A
        case RodzajOpieki.INNY_CZLONEK:
            limit = r.przepis("place.zasilek_opieka_limit_grupa_c")
            zuzyte, przepis = w.inni, ZAS_33_1_PKT_2
        case _:
            assert_never(rodzaj)
    wykorzystane = r.dana("wykorzystane_w_grupie", "Dni już wykorzystane w grupie", Decimal(zuzyte), Jednostka.DNI)
    return r.roznica("wolne_w_grupie", "Dni w limicie grupy", limit, wykorzystane, przepisy=(przepis,))


def _wolne_lacznie(r: Rachunek, d: DaneOpieki) -> Kwota:
    # Łączny limit 60 dni obejmuje dzieci z art. 32 ust. 1 pkt 1 i 2, a 30 dni dotyczy wyłącznie osób z pkt 2a, 2b i 3.
    w = d.wykorzystane
    z_dziecmi = d.rodzaj in (RodzajOpieki.DZIECKO_DO_8, RodzajOpieki.CHORE_DZIECKO_DO_14) or w.dzieci > 0
    limit = (
        r.przepis("place.zasilek_opieka_limit_laczny")
        if z_dziecmi
        else r.przepis("place.zasilek_opieka_limit_bez_grupy_a")
    )
    zuzyte = r.dana(
        "wykorzystane_lacznie", "Dni już wykorzystane w roku", Decimal(w.dzieci + w.niepelnosprawne + w.inni), Jednostka.DNI,
    )
    return r.roznica("wolne_lacznie", "Dni w łącznym limicie", limit, zuzyte, przepisy=(ZAS_33_2,))


WYBOR_ZASILEK_OPIEKUNCZY: Wybor[DaneOpieki] = Wybor(
    klucz="place.zasilek_opiekunczy",
    od=OD_OPIEKI,
    wiersze=(Wiersz(gdy=Gdy(), regula=_zasilek, okno=Okno(OD_OPIEKI, None)),),
)
