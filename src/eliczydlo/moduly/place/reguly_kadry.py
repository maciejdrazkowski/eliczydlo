"""Reguły kadrowe płac: regulaminy, badania wstępne i walidacja zwolnienia z art. 21 PIT.

Progi i terminy są w `przepisy/dane/place.toml`. Wzór tu tylko porównuje i składa wynik.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane_kadry import DaneBadan, DaneRegulaminow, DodajZwolnienie, PunktArt21
from eliczydlo.moduly.place.podstawy import (
    KP_229_1,
    KP_229_1_1,
    KP_229_4,
    KP_229_6,
    KP_77_2_1,
    KP_94_3A_1,
    PIT_21_1_148,
    PIT_31A_8,
    USTAWA_MOBBING_6,
)
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Zmiany z ustawy DU/2026/1046 wchodzą w życie po 3 miesiącach, czyli 5.11.2026 (art. 6).
OD = date(2026, 11, 5)
KLUCZ_TERMINU_MOBBING = "place.termin_regulamin_mobbing"


def regulaminy(r: Rachunek, d: DaneRegulaminow) -> Obliczenie:
    liczba = r.dana("pracownicy", "Liczba pracowników", Decimal(d.pracownicy), Jednostka.SZTUKI)
    prog_wynagradzania = r.porownaj(
        "prog_wynagradzania",
        "Co najmniej próg regulaminu wynagradzania",
        liczba,
        Relacja.NIE_MNIEJSZE,
        r.przepis("place.prog_regulamin_wynagradzania"),
        (KP_77_2_1,),
    )
    r.ustal(
        "regulamin_wynagradzania",
        "Regulamin wynagradzania jest wymagany",
        prog_wynagradzania and not d.uklad_zbiorowy,
        "Próg osiągnięty, a układ zbiorowy pracy nie zastępuje regulaminu.",
        (KP_77_2_1,),
    )
    prog_mobbing = r.porownaj(
        "prog_mobbing",
        "Co najmniej próg regulaminu przeciwdziałania mobbingowi",
        liczba,
        Relacja.NIE_MNIEJSZE,
        r.przepis("place.prog_regulamin_mobbing"),
        (KP_94_3A_1, USTAWA_MOBBING_6),
    )
    wymagany_mobbing = prog_mobbing and not d.reguly_w_regulaminie_pracy
    r.ustal(
        "regulamin_mobbing",
        "Regulamin przeciwdziałania mobbingowi jest wymagany",
        wymagany_mobbing,
        "Próg osiągnięty, a reguły mobbingu nie są w regulaminie pracy.",
        (KP_94_3A_1, USTAWA_MOBBING_6),
    )
    if wymagany_mobbing:
        r.termin(KLUCZ_TERMINU_MOBBING, OD)
    return r.wynik()


def badania_wstepne(r: Rachunek, d: DaneBadan) -> Obliczenie:
    wymagane = True
    if d.koniec_poprzedniej is not None and d.to_samo_stanowisko:
        granica = r.przesun(
            "granica",
            "Ostatni dzień bez badań",
            d.koniec_poprzedniej,
            r.przepis("place.badania_przerwa"),
            (KP_229_1_1,),
        )
        w_przerwie = r.porownaj_dni(
            "przerwa",
            "Ponowne przyjęcie w ciągu 30 dni",
            d.dzien_dopuszczenia,
            Relacja.NIE_WIEKSZE,
            granica,
            (KP_229_1_1,),
        )
        wymagane = not w_przerwie
    r.ustal(
        "badania_wymagane",
        "Badania wstępne są wymagane",
        wymagane,
        "Przy przyjęciu na to samo stanowisko w przerwie badań nie ma.",
        (KP_229_1,),
    )
    dopuszczenie = not wymagane or (d.data_orzeczenia is not None and d.data_orzeczenia <= d.dzien_dopuszczenia)
    r.ustal(
        "dopuszczenie",
        "Wolno dopuścić do pracy",
        dopuszczenie,
        "Bez badań albo z orzeczeniem datowanym nie później niż dzień dopuszczenia.",
        (KP_229_4,),
    )
    r.ustal(
        "koszt_pracodawca",
        "Koszt badań ponosi pracodawca",
        True,
        "Badania wstępne są na koszt pracodawcy.",
        (KP_229_6,),
    )
    return r.wynik()


def sprawdz_zwolnienie(p: DodajZwolnienie, lata_ulgi: int) -> None:
    """Pierwsza odmowa wygrywa. Pozostałe zakresy, np. daty i lata w bazie, pilnuje schemat."""
    if p.punkt is PunktArt21.MLODZI_148 and p.stosuj:
        raise Odmowa(
            "place.zwolnienie_mlodzi",
            "Zwolnienie dla osób do 26 lat działa bez oświadczenia, zapisuje się tylko rezygnację.",
            "Przy rezygnacji odznacz stosowanie, a oświadczenie o pozostałych zwolnieniach zapisz jako stosowane.",
            pole="punkt",
            przepisy=(PIT_21_1_148,),
        )
    # Rok po powrocie jest tylko przy pkt 152, a wtedy oba lata są wymagane.
    wymaga_lat = p.punkt is PunktArt21.POWROT_152
    if wymaga_lat != (p.rok_od is not None) or (p.rok_od is None) != (p.rok_do is None):
        raise Odmowa(
            "place.zwolnienie_rok_brak",
            "To zwolnienie wymaga roku początku i roku końca, a inne zwolnienia ich nie mają.",
            "Wpisz oba lata przy powrocie do Polski, a w innym razie zostaw je puste.",
            pole="rok_od",
            przepisy=(PIT_31A_8,),
        )
    if p.rok_od is not None and p.rok_do is not None and p.rok_do > p.rok_od + lata_ulgi - 1:
        raise Odmowa(
            "place.zwolnienie_rok",
            "Zwolnienie po powrocie do Polski trwa najwyżej cztery kolejne lata.",
            "Popraw rok początku albo końca według oświadczenia osoby.",
            pole="rok_do",
            przepisy=(PIT_31A_8,),
        )


WYBOR_REGULAMINOW: Wybor[DaneRegulaminow] = Wybor(
    klucz="place.regulaminy",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=regulaminy, okno=Okno(OD, None)),),
)

WYBOR_BADAN: Wybor[DaneBadan] = Wybor(
    klucz="place.badania",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=badania_wstepne, okno=Okno(OD, None)),),
)
