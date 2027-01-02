"""Stawka odpisów od wartości niematerialnych i prawnych, prawa do lokalu użytkowego i wartości firmy (PIT, KPiR)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.kpir.dane_srodki import RodzajWnip, SposobPowstania
from eliczydlo.moduly.kpir.dane_srodki_wnip import DaneWartosciFirmy, DaneWnip
from eliczydlo.moduly.kpir.podstawy import (
    PIT_22B_2_1,
    PIT_22B_2_1A,
    PIT_22G_10,
    PIT_22M_1_1,
    PIT_22M_1_2,
    PIT_22M_1_3,
    PIT_22M_1_4,
    PIT_22M_2,
    PIT_22M_3,
    PIT_22M_4,
    ZMIANA_WARTOSC_FIRMY_2027,
)
from eliczydlo.moduly.kpir.reguly_srodki_wspolne import odpisy_pit
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

# Początek tekstu DU/2024/226, od którego program zna te przepisy.
OD_AMORTYZACJI = date(2024, 2, 9)
KONIEC_2026 = date(2026, 12, 31)
OD_2027 = date(2027, 1, 1)

KODY_ODMOW: tuple[str, ...] = ("kpir.brak_sposobu_wyceny", "kpir.brak_okresu_wnip", "kpir.okres_za_krotki")


def _stawka_lokalu(r: Rachunek, d: DaneWnip) -> Obliczenie:
    if d.wartosc_z_22g_10 is None:
        raise Odmowa(
            "kpir.brak_sposobu_wyceny",
            "Nie wiadomo, jak ustalono wartość prawa do lokalu.",
            "Zaznacz, czy użyto wzoru z art. 22g ust. 10.",
            pole="wartosc_z_22g_10",
            przepisy=(PIT_22G_10,),
        )
    r.ustal(
        "wartosc_z_22g_10", "Wartość ustalona wzorem z art. 22g ust. 10", d.wartosc_z_22g_10,
        "Zaznaczenie z przyjęcia składnika", (PIT_22M_4, PIT_22G_10),
    )
    # Wartość ustalona wzorem daje niższą stawkę, bo dla niej ustawa przewiduje 1,5 % zamiast 2,5 %.
    if d.wartosc_z_22g_10:
        stawka = r.przepis("kpir.lokal_uzytkowy_stawka_uproszczona", jako="stawka")
    else:
        stawka = r.przepis("kpir.lokal_uzytkowy_stawka", jako="stawka")
    return r.wynik(stawka)


def _stawka_okresu(r: Rachunek, d: DaneWnip, klucz: str, podstawa: Podstawa, *, z_umowa: bool) -> Obliczenie:
    if d.okres_miesiecy is None:
        raise Odmowa(
            "kpir.brak_okresu_wnip",
            "Nie podano okresu amortyzacji.",
            "Wpisz liczbę miesięcy.",
            pole="okres_miesiecy",
            przepisy=(podstawa,),
        )
    minimum = r.przepis(klucz)
    dozwolony = minimum
    # Umowa krótsza od ustawowego minimum ogranicza okres tylko w dół, nigdy go nie wydłuża.
    if z_umowa and d.okres_umowy_miesiecy is not None:
        umowa = r.dana(
            "okres_umowy", "Okres używania praw z umowy", Decimal(d.okres_umowy_miesiecy), Jednostka.MIESIACE,
        )
        if r.porownaj(
            "umowa_krotsza", "Okres z umowy krótszy niż ustawowy", umowa, Relacja.MNIEJSZE, minimum, (PIT_22M_2,),
        ):
            dozwolony = umowa
    okres = r.dana("okres_miesiecy", "Okres amortyzacji", Decimal(d.okres_miesiecy), Jednostka.MIESIACE)
    if not r.porownaj(
        "okres_dozwolony", "Okres nie krótszy niż dozwolony", okres, Relacja.NIE_MNIEJSZE, dozwolony, (podstawa,),
    ):
        raise Odmowa(
            "kpir.okres_za_krotki",
            "Wybrany okres amortyzacji jest krótszy niż dozwolony.",
            "Wpisz okres nie krótszy niż wskazany.",
            pole="okres_miesiecy",
            przepisy=(podstawa,),
        )
    dwanascie = r.dana("miesiace_w_roku", "Miesiące w roku", Decimal(12), Jednostka.MIESIACE)
    # Stawka zostaje bez zaokrąglenia; grosze zaokrągla dopiero kwota odpisu.
    stawka = r.iloraz("stawka", "Stawka roczna", dwanascie, okres, przepisy=(PIT_22M_3,))
    return r.wynik(stawka, dozwolony)


def stawka_wnip(r: Rachunek, d: DaneWnip) -> Obliczenie:
    rodzaj = d.rodzaj
    match rodzaj:
        case RodzajWnip.SPOLDZIELCZE_LOKAL_UZYTKOWY:
            return _stawka_lokalu(r, d)
        case RodzajWnip.OPROGRAMOWANIE_PRAWA_AUTORSKIE:
            return _stawka_okresu(r, d, "kpir.wnip_oprogramowanie_min", PIT_22M_1_1, z_umowa=False)
        case RodzajWnip.FILMY_EMISJA:
            return _stawka_okresu(r, d, "kpir.wnip_filmy_min", PIT_22M_1_2, z_umowa=True)
        case RodzajWnip.PRACE_ROZWOJOWE:
            return _stawka_okresu(r, d, "kpir.wnip_prace_rozwojowe_min", PIT_22M_1_3, z_umowa=False)
        case RodzajWnip.WARTOSC_FIRMY | RodzajWnip.POZOSTALE:
            return _stawka_okresu(r, d, "kpir.wnip_pozostale_min", PIT_22M_1_4, z_umowa=False)
        case _:
            assert_never(rodzaj)


def _wartosc_firmy(
    r: Rachunek, d: DaneWartosciFirmy, *, odpis_od_korzystania: bool, przepisy_zmiany: tuple[Podstawa, ...],
) -> Obliczenie:
    sposob = d.sposob_powstania_firmy
    przepisy: tuple[Podstawa, ...] = (PIT_22B_2_1, *przepisy_zmiany)
    match sposob:
        case SposobPowstania.KUPNO:
            amortyzowana = True
        case SposobPowstania.ODPLATNE_KORZYSTANIE_ODPISY_KORZYSTAJACEGO:
            amortyzowana = odpis_od_korzystania
        case SposobPowstania.PRZENIESIENIE_Z_UE_OPODATKOWANE:
            amortyzowana = True
            przepisy = (PIT_22B_2_1A, *przepisy_zmiany)
        case SposobPowstania.INNY:
            amortyzowana = False
        case _:
            assert_never(sposob)
    r.ustal(
        "amortyzowana", "Wartość firmy podlega odpisom", amortyzowana, "Zależy od sposobu powstania firmy", przepisy,
    )
    return r.wynik()


def wartosc_firmy_2024(r: Rachunek, d: DaneWartosciFirmy) -> Obliczenie:
    return _wartosc_firmy(r, d, odpis_od_korzystania=True, przepisy_zmiany=())


def wartosc_firmy_2027(r: Rachunek, d: DaneWartosciFirmy) -> Obliczenie:
    # Przepis przejściowy nie zachowuje odpisu od korzystania, więc od 2027 r. ustaje także dla korzystania przyjętego
    # wcześniej.
    return _wartosc_firmy(r, d, odpis_od_korzystania=False, przepisy_zmiany=(ZMIANA_WARTOSC_FIRMY_2027,))


WYBOR_STAWKI_WNIP = Wybor[DaneWnip](
    klucz="kpir.stawka_wnip",
    od=OD_AMORTYZACJI,
    wiersze=odpisy_pit(stawka_wnip, Okno(OD_AMORTYZACJI, None)),
)

WYBOR_WARTOSCI_FIRMY = Wybor[DaneWartosciFirmy](
    klucz="kpir.wartosc_firmy",
    od=OD_AMORTYZACJI,
    wiersze=(
        odpisy_pit(wartosc_firmy_2024, Okno(OD_AMORTYZACJI, KONIEC_2026))
        + odpisy_pit(wartosc_firmy_2027, Okno(OD_2027, None))
    ),
)
