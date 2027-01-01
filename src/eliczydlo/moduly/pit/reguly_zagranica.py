"""Podatek od dochodów z zagranicy: odliczenie podatku zapłaconego za granicą osobno dla każdego kraju."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.ordynacja.podstawy import OP_63_1
from eliczydlo.moduly.pit.dane import DanePodatku
from eliczydlo.moduly.pit.dane_zagranica import DanePodatkuZagranicy, PodatekZagraniczny
from eliczydlo.moduly.pit.podstawy import PIT_27_8, PIT_27_9, PIT_30C_4
from eliczydlo.moduly.pit.reguly import OD, PODATEK_ROCZNY
from eliczydlo.moduly.pit.reguly_wspolne import f_osoba
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

KODY_ODMOW: tuple[str, ...] = ("pit.zagranica_ponad_dochod",)


def zagranica_skala(r: Rachunek, d: DanePodatkuZagranicy) -> Obliczenie:
    return _podatek_zagraniczny(r, d, PIT_27_9)


def zagranica_liniowy(r: Rachunek, d: DanePodatkuZagranicy) -> Obliczenie:
    # Na liniowym nie ma dochodu zwolnionego z art. 27 ust. 8, więc inna wartość to błąd wołającego, a nie wynik.
    if d.dochod_zwolniony != 0:
        raise ValueError("Dochód zwolniony z art. 27 ust. 8 dotyczy tylko skali.")
    return _podatek_zagraniczny(r, d, PIT_30C_4)


def sprawdz_kraje(d: DanePodatkuZagranicy, przepis: Podstawa) -> None:
    # Dochody krajów nie mogą przekroczyć dochodu łącznego, bo udział kraju w podatku byłby większy od całości.
    suma = sum((kraj.dochod for kraj in d.kraje), Decimal(0))
    if suma > d.dochod_laczny:
        raise Odmowa(
            "pit.zagranica_ponad_dochod",
            "Dochody z zagranicy są wyższe niż dochód, w którym powinny się zawierać.",
            "Sprawdź kwoty z zagranicy.",
            pole="kraje",
            przepisy=(przepis,),
        )


def _podatek_zagraniczny(r: Rachunek, d: DanePodatkuZagranicy, przepis: Podstawa) -> Obliczenie:
    sprawdz_kraje(d, przepis)
    dzielnik = r.dana("dzielnik", "Dzielnik podstawy", Decimal(2 if d.na_polowe else 1), Jednostka.SZTUKI)
    podstawa = r.dana("podstawa", "Podstawa po odliczeniach", d.podstawa, Jednostka.ZL)
    podatek_obliczony = _podatek_obliczony(r, d, podstawa, dzielnik)
    odliczenia = _odliczenia_krajow(r, d, podatek_obliczony, przepis)
    odliczenie = r.suma(
        "odliczenie_zagraniczne", "Podatek zapłacony za granicą do odliczenia", *odliczenia, przepisy=(przepis,)
    )
    po_odliczeniu = r.roznica(
        "podatek_po_odliczeniu", "Podatek po odliczeniu zagranicznego", podatek_obliczony, odliczenie
    )
    return r.wynik(podatek_obliczony, odliczenie, po_odliczeniu)


def _podatek_obliczony(r: Rachunek, d: DanePodatkuZagranicy, podstawa: Kwota, dzielnik: Kwota) -> Kwota:
    na_osobe = r.iloraz("podstawa_na_osobe", "Podstawa przypadająca na osobę", podstawa, dzielnik)
    if d.dochod_zwolniony == 0:
        przed = _podatek_od(r, "podatek_na_osobe", "Podatek od podstawy przypadającej na osobę", na_osobe)
        return r.iloczyn("podatek_obliczony", "Podatek obliczony", przed, dzielnik)
    # Dochód zwolniony wchodzi do podstawy tylko po to, by ustalić stopę. Podatek liczy się od podstawy bez niego.
    zwolniony = r.dana("dochod_zwolniony", "Dochód zwolniony z art. 27 ust. 8", d.dochod_zwolniony, Jednostka.ZL)
    suma = r.suma("suma_dochodow", "Podstawa z dochodem zwolnionym", podstawa, zwolniony, przepisy=(PIT_27_8,))
    suma_na_osobe = r.iloraz("suma_na_osobe", "Suma przypadająca na osobę", suma, dzielnik)
    przed_sumy = _podatek_od(r, "podatek_od_sumy", "Podatek od sumy przypadającej na osobę", suma_na_osobe)
    # Stopy nie zaokrągla się, bo przepis tego nie przewiduje.
    stopa = r.iloraz("stopa", "Stopa podatku", przed_sumy, suma_na_osobe, (PIT_27_8,))
    zaokraglona = r.zaokraglij(
        "podstawa_na_osobe_zaokraglona",
        "Podstawa przypadająca na osobę, zaokrąglona",
        na_osobe,
        Zaokraglenie.ZLOTY_OD_50_GR,
        (OP_63_1,),
    )
    return r.iloczyn("podatek_obliczony", "Podatek obliczony", zaokraglona, stopa, dzielnik, przepisy=(PIT_27_8,))


def _podatek_od(r: Rachunek, klucz: str, nazwa: str, dochod: Kwota) -> Kwota:
    # Podatek liczy ta sama reguła co zeznanie, więc stawki, progi i zaokrąglenia są jedne.
    o = r.policz(PODATEK_ROCZNY, DanePodatku(dochod=dochod.wartosc, inne_dochody=Decimal(0), odliczenia=Decimal(0)))
    return r.z_obliczenia(klucz, nazwa, o, "podatek_przed_zaokragleniem")


def _odliczenia_krajow(
    r: Rachunek, d: DanePodatkuZagranicy, podatek_obliczony: Kwota, przepis: Podstawa
) -> tuple[Kwota, ...]:
    laczny = r.dana("dochod_laczny", "Dochód łączny przed odliczeniami", d.dochod_laczny, Jednostka.ZL)
    wynik: list[Kwota] = []
    for kraj in d.kraje:
        wynik.append(_odliczenie_kraju(r, kraj, laczny, d.dochod_laczny, podatek_obliczony, przepis))
    return tuple(wynik)


def _odliczenie_kraju(
    r: Rachunek,
    kraj: PodatekZagraniczny,
    laczny: Kwota,
    dochod_laczny: Decimal,
    podatek_obliczony: Kwota,
    przepis: Podstawa,
) -> Kwota:
    nazwa_kraju = kraj.kraj
    dochod = r.dana(f"dochod/{nazwa_kraju}", f"Dochód z kraju {nazwa_kraju}", kraj.dochod, Jednostka.ZL)
    podatek = r.dana(f"podatek/{nazwa_kraju}", f"Podatek zapłacony w kraju {nazwa_kraju}", kraj.podatek, Jednostka.ZL)
    if dochod_laczny == 0:
        # Bez dochodu łącznego udział każdego kraju wynosi zero, a dzielenie przez zero nie ma sensu.
        limit = r.zero(
            f"limit/{nazwa_kraju}",
            f"Limit odliczenia z kraju {nazwa_kraju}",
            "Dochód łączny wynosi zero, więc udział kraju też wynosi zero.",
            (przepis,),
        )
    else:
        udzial = r.iloraz(f"udzial/{nazwa_kraju}", f"Udział dochodu z kraju {nazwa_kraju}", dochod, laczny, (przepis,))
        limit = r.iloczyn(
            f"limit/{nazwa_kraju}",
            f"Limit odliczenia z kraju {nazwa_kraju}",
            podatek_obliczony,
            udzial,
            przepisy=(przepis,),
        )
    return r.mniejsza(
        f"odliczenie/{nazwa_kraju}", f"Odliczenie z kraju {nazwa_kraju}", podatek, limit, przepisy=(przepis,)
    )


PODATEK_Z_ZAGRANICY = Wybor[DanePodatkuZagranicy](
    klucz="pit.podatek_z_zagranicy",
    od=OD,
    wiersze=f_osoba(OD, zagranica_skala, zagranica_liniowy, None),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DanePodatkuZagranicy], ...] = (PODATEK_Z_ZAGRANICY,)
