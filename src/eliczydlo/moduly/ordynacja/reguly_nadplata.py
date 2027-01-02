"""Reguły korekty zeznania, zwrotu nadpłaty i urzędu okresu: wybory Ordynacji podatkowej."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_nadplata import (
    DaneKorekty,
    DaneUrzeduOkresu,
    DaneZwrotu,
    MomentZmiany,
    Sprawa,
    SposobZlozenia,
)
from eliczydlo.moduly.ordynacja.podstawy import (
    OP_18A_1,
    OP_18B_1,
    OP_18_1,
    OP_18_2,
    OP_77_2_1,
    OP_77_2_3,
    OP_81_2B,
    PIT_45_1B,
)
from eliczydlo.moduly.pit.reguly_wspolne import f_osoba
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Od dnia stanu prawnego DU/2026/622 znamy brzmienie przepisów, na których stoją te reguły.
OD = date(2026, 4, 21)

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.zwrot_korekty_po_terminie",
    "ordynacja.brak_urzedu_po_zmianie",
    "ordynacja.urzad_podatku_dochodowego",
)


def uzasadnienie_korekty(r: Rachunek, d: DaneKorekty) -> Obliczenie:
    # Próg z art. 81 § 2b liczy się od nadpłaty (art. 72 § 1 pkt 1), czyli od kwoty wpłaconej ponad należną po korekcie.
    # Spadek zobowiązania nadpłatą nie jest, więc zostaje w śladzie tylko jako informacja.
    nadplata_korekty = r.dana(
        "nadplata_z_korekty", "Nadpłata wykazana w korekcie", d.nadplata_z_korekty, Jednostka.ZL
    )
    przed = r.dana("zobowiazanie_przed", "Zobowiązanie przed korektą", d.zobowiazanie_przed, Jednostka.ZL)
    po = r.dana("zobowiazanie_po", "Zobowiązanie po korekcie", d.zobowiazanie_po, Jednostka.ZL)
    r.roznica("spadek_zobowiazania", "Spadek zobowiązania", przed, po)
    # Suma z jednej pozycji przenosi nadpłatę z korekty do śladu pod nazwą `nadplata`.
    nadplata = r.suma("nadplata", "Nadpłata z korekty", nadplata_korekty)
    prog = r.przepis("ordynacja.uzasadnienie_korekty_prog")
    r.porownaj("wymagane", "Korekta wymaga uzasadnienia", nadplata, Relacja.WIEKSZE, prog, (OP_81_2B,))
    return r.wynik()


UZASADNIENIE_KOREKTY = Wybor[DaneKorekty](
    klucz="ordynacja.uzasadnienie_korekty",
    od=OD,
    wiersze=(Wiersz(Gdy(), uzasadnienie_korekty, Okno(OD, None)),),
)


def _odmowa_podatku_dochodowego(przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        "ordynacja.urzad_podatku_dochodowego",
        "Dla podatku dochodowego obowiązują osobne zasady wyboru urzędu.",
        "Dla zeznania użyj urzędu z dnia jego złożenia.",
        pole="sprawa",
        przepisy=przepisy,
    )


def _urzad(d: DaneUrzeduOkresu) -> tuple[str, tuple[Podstawa, ...]]:
    # Urząd, który prowadzi postępowanie albo kontrolę, zachowuje sprawę mimo zmiany adresu.
    if d.urzad_postepowania is not None:
        return d.urzad_postepowania, (OP_18B_1,)
    match d.moment:
        case MomentZmiany.BEZ_ZMIANY:
            return d.urzad_pierwszego_dnia, ()
        case MomentZmiany.W_OKRESIE:
            return d.urzad_pierwszego_dnia, (OP_18_1,)
        case MomentZmiany.PO_OKRESIE:
            if d.urzad_po_zmianie is None:
                raise Odmowa(
                    "ordynacja.brak_urzedu_po_zmianie",
                    "Podaj urząd właściwy po zmianie adresu.",
                    "Wybierz urząd z listy.",
                    pole="urzad_po_zmianie",
                    przepisy=(OP_18A_1,),
                )
            return d.urzad_po_zmianie, (OP_18A_1,)
        case _:
            assert_never(d.moment)


def urzad_okresu(r: Rachunek, d: DaneUrzeduOkresu) -> Obliczenie:
    # Art. 18 § 2 odsyła te przypadki do rozporządzenia, którego program nie zna, więc zaliczki i zeznania rocznego
    # program nie przypisuje do urzędu. Zeznanie ma własny urząd z art. 45 ust. 1b ustawy o PIT.
    if d.sprawa is Sprawa.ZALICZKA_DOCHODOWA:
        raise _odmowa_podatku_dochodowego((OP_18_2,))
    if d.sprawa is Sprawa.PODATEK_DOCHODOWY_ROKU:
        raise _odmowa_podatku_dochodowego((OP_18_2, PIT_45_1B))
    urzad, przepisy = _urzad(d)
    r.ustal(
        "urzad",
        "Urząd właściwy dla okresu",
        urzad,
        "Urząd wybrany według postępowania albo momentu zmiany adresu.",
        przepisy,
    )
    return r.wynik()


URZAD_OKRESU = Wybor[DaneUrzeduOkresu](
    klucz="ordynacja.urzad_okresu",
    od=OD,
    wiersze=(Wiersz(Gdy(), urzad_okresu, Okno(OD, None)),),
)


def _klucz_terminu(d: DaneZwrotu) -> str:
    match d.sposob:
        case SposobZlozenia.ELEKTRONICZNIE:
            return "ordynacja.zwrot_korekty_elektronicznej" if d.korekta else "ordynacja.zwrot_pit_elektroniczny"
        case SposobZlozenia.PAPIEROWO:
            return "ordynacja.zwrot_korekty" if d.korekta else "ordynacja.zwrot_zeznania"
        case _:
            assert_never(d.sposob)


def zwrot_nadplaty_pit(r: Rachunek, d: DaneZwrotu) -> Obliczenie:
    # Art. 77 § 2 dotyczy tylko korekty złożonej do upływu terminu zeznania. Późniejsza korekta ma inny termin,
    # którego program tu nie liczy.
    if d.korekta and d.zlozono > d.termin_zlozenia:
        raise Odmowa(
            "ordynacja.zwrot_korekty_po_terminie",
            "Tej korekty nie złożono w terminie zeznania, więc nie znamy dnia zwrotu.",
            "Zapytaj urząd o termin zwrotu.",
            pole="zlozono",
            przepisy=(OP_77_2_1, OP_77_2_3),
        )
    r.termin(_klucz_terminu(d), d.uznane_za_zlozone, jako="termin_zwrotu")
    return r.wynik()


# Osoba płaci według skali, liniowo albo ryczałtem, a zwrot liczy się tak samo w każdej z tych form.
ZWROT_NADPLATY_PIT = Wybor[DaneZwrotu](
    klucz="ordynacja.zwrot_nadplaty_pit",
    od=OD,
    wiersze=f_osoba(OD, zwrot_nadplaty_pit, zwrot_nadplaty_pit, zwrot_nadplaty_pit),
)

WYBORY: tuple[Wybor[DaneKorekty] | Wybor[DaneUrzeduOkresu] | Wybor[DaneZwrotu], ...] = (
    UZASADNIENIE_KOREKTY,
    URZAD_OKRESU,
    ZWROT_NADPLATY_PIT,
)
