"""Reguła `pit.wylaczenie_kosztu`: czy wydatek jest kosztem uzyskania przychodów, według rodzaju z art. 23 ust. 1."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_wydatki import DaneNabytejWierzytelnosci, DaneWydatku, Nabycie, RodzajWydatku
from eliczydlo.moduly.pit.podstawy import (
    PIT_23_1_15,
    PIT_23_1_19,
    PIT_23_1_23,
    PIT_23_1_33,
    PIT_23_1_37,
    PIT_23_1_38,
    PIT_23_1_44,
    PIT_24E_1,
    PIT_24E_2,
    PIT_24E_4,
    PIT_24E_5,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_kosztow_ryczalt, brak_nie_osoba
from eliczydlo.silnik.firma import Ksiega, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Przed tym dniem program nie zna brzmienia przepisu, więc odmawia brakiem reguły zamiast liczyć.
OD = date(2024, 2, 6)

KODY_ODMOW: tuple[str, ...] = (
    "pit.kwota_ujemna",
    "pit.wydatek_brak_odpowiedzi",
    "pit.pakiet_za_maly",
    "pit.potracono_za_duzo",
)


def wylaczenie_kosztu(r: Rachunek, d: DaneWydatku) -> Obliczenie:
    if d.kwota < 0:
        # Zwrot wydatku to storno, a nie ujemny koszt, więc ujemnej kwoty program nie przyjmuje.
        raise Odmowa(
            "pit.kwota_ujemna",
            "Kwota nie może być ujemna.",
            "Podaj kwotę z dokumentu. Zwrot zapisz stornem.",
            pole="kwota",
        )
    kwota = r.dana("wydatek", "Wydatek", d.kwota, Jednostka.ZL)
    match d.rodzaj:
        case RodzajWydatku.REPREZENTACJA:
            return _nie_koszt(r, PIT_23_1_23, "Koszty reprezentacji nie są kosztem uzyskania przychodów.")
        case RodzajWydatku.GRZYWNA:
            return _nie_koszt(
                r,
                PIT_23_1_15,
                "Grzywna i kara pieniężna z postępowania nie są kosztem, także odsetki od nich.",
            )
        case RodzajWydatku.KARA_ZA_WADY_LUB_ZWLOKE:
            return _nie_koszt(
                r,
                PIT_23_1_19,
                "Kara umowna za wady albo zwłokę w dostawie lub usłudze nie jest kosztem.",
            )
        case RodzajWydatku.KARA_UMOWNA_INNA:
            # Przepis wymienia tylko kary za wady i zwłokę, więc inna kara umowna zostaje kosztem.
            return _koszt(r, kwota, PIT_23_1_19, "Kara umowna spoza wyliczenia w pkt 19 jest kosztem.")
        case RodzajWydatku.FINANSOWANIE_INWESTYCJI:
            if d.inwestycja_trwa is None:
                raise _brak_odpowiedzi("inwestycja_trwa", PIT_23_1_33)
            if d.inwestycja_trwa:
                return _nie_koszt(
                    r,
                    PIT_23_1_33,
                    "Odsetki od pożyczki na trwającą inwestycję zwiększają jej koszt, więc nie są kosztem teraz.",
                )
            return _koszt(r, kwota, PIT_23_1_33, "Odsetki od pożyczki na zakończoną inwestycję są kosztem.")
        case RodzajWydatku.SKLADKI_OD_NAGROD_Z_ZYSKU:
            return _nie_koszt(
                r,
                PIT_23_1_37,
                "Składki od nagród wypłaconych z dochodu po opodatkowaniu nie są kosztem.",
            )
        case RodzajWydatku.PAPIERY_WARTOSCIOWE:
            return _nie_koszt(
                r,
                PIT_23_1_38,
                "Wydatek na papiery wartościowe nie jest kosztem w tym roku.",
                przy_zbyciu=True,
            )
        case RodzajWydatku.UBYTEK_AKCYZOWY:
            if d.ubytek_zwolniony_z_akcyzy is None:
                raise _brak_odpowiedzi("ubytek_zwolniony_z_akcyzy", PIT_23_1_44)
            if not d.ubytek_zwolniony_z_akcyzy:
                return _nie_koszt(
                    r,
                    PIT_23_1_44,
                    "Ubytek akcyzowy nieobjęty zwolnieniem z akcyzy nie jest kosztem.",
                )
            return _koszt(r, kwota, PIT_23_1_44, "Ubytek akcyzowy objęty zwolnieniem z akcyzy jest kosztem.")
        case _:
            assert_never(d.rodzaj)


def _nie_koszt(r: Rachunek, podstawa: Podstawa, powod: str, *, przy_zbyciu: bool = False) -> Obliczenie:
    r.ustal("jest_kosztem", "Wydatek jest kosztem", False, powod, (podstawa,))
    if przy_zbyciu:
        # Wydatek wraca jako koszt przy zbyciu, więc program zapisuje to osobnym ustaleniem.
        r.ustal(
            "koszt_przy_zbyciu",
            "Koszt przy zbyciu",
            True,
            "Wydatek staje się kosztem przy odpłatnym zbyciu albo umorzeniu papierów wartościowych.",
            (podstawa,),
        )
    zero = r.zero("koszt", "Koszt uzyskania przychodów", powod, (podstawa,))
    return r.wynik(zero)


def _koszt(r: Rachunek, kwota: Kwota, podstawa: Podstawa, opis: str) -> Obliczenie:
    r.ustal("jest_kosztem", "Wydatek jest kosztem", True, opis, (podstawa,))
    koszt = r.suma("koszt", "Koszt uzyskania przychodów", kwota, przepisy=(podstawa,))
    return r.wynik(koszt)


def _brak_odpowiedzi(pole: str, podstawa: Podstawa) -> Odmowa:
    # Nieodpowiedziane pytanie to odmowa, bo brak odpowiedzi nie może się stać zerem ani „nie”.
    return Odmowa(
        "pit.wydatek_brak_odpowiedzi",
        "Brakuje odpowiedzi, od której zależy, czy wydatek jest kosztem.",
        "Uzupełnij wskazane pole.",
        pole=pole,
        przepisy=(podstawa,),
    )


# Jeden wiersz na grupę liczącą: firma na skali albo podatku liniowym oraz spółka cywilna z KPiR albo księgami
# liczą tę samą regułę. Ryczałt i spółka z o.o. dostają odmowę zamiast wyniku.
WYLACZENIE_KOSZTU = Wybor[DaneWydatku](
    klucz="pit.wylaczenie_kosztu",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)), wylaczenie_kosztu, Okno(OD, None)),
        Wiersz(
            Gdy(ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE), opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            wylaczenie_kosztu,
            Okno(OD, None),
        ),
        brak_kosztow_ryczalt(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA,),
)


def wierzytelnosc_nabyta(r: Rachunek, d: DaneNabytejWierzytelnosci) -> Obliczenie:
    _sprawdz_nieujemne(d)
    cena = r.dana("cena", "Cena nabycia", d.cena, Jednostka.ZL)
    potracone = r.dana("potracone_wczesniej", "Koszt potrącony wcześniej", d.potracone_wczesniej, Jednostka.ZL)
    if d.nabycie is Nabycie.PAKIET:
        liczba = r.dana("liczba", "Liczba wierzytelności w pakiecie", Decimal(d.liczba), Jednostka.SZTUKI)
        prog = r.przepis("pit.pakiet_wierzytelnosci_minimum")
        # Poniżej progu nie ma pakietu, więc każdą wierzytelność trzeba policzyć osobno, z jej ceną.
        if not r.porownaj(
            "pakiet", "Jest co najmniej 100 wierzytelności", liczba, Relacja.NIE_MNIEJSZE, prog, (PIT_24E_1,)
        ):
            raise Odmowa(
                "pit.pakiet_za_maly",
                "Pakiet ma mniej niż 100 wierzytelności.",
                "Policz każdą wierzytelność osobno, z jej własną ceną.",
                pole="liczba",
                przepisy=(PIT_24E_1,),
            )
        r.ustal("nabycie", "Sposób nabycia", "pakiet", "Nabycie pakietu wierzytelności.", (PIT_24E_1,))
    else:
        r.ustal("nabycie", "Sposób nabycia", "pojedyncza", "Nabycie pojedynczej wierzytelności.", (PIT_24E_5,))
    if r.porownaj(
        "potracono_za_duzo", "Potrącony koszt jest większy niż cena", potracone, Relacja.WIEKSZE, cena, (PIT_24E_4,)
    ):
        raise Odmowa(
            "pit.potracono_za_duzo",
            "Potrącony koszt jest większy niż cena.",
            "Sprawdź koszt potrącony w poprzednich okresach.",
            pole="potracone_wczesniej",
            przepisy=(PIT_24E_4,),
        )
    przychod = r.dana("przychod", "Przychód z wierzytelności w okresie", d.przychod_okresu, Jednostka.ZL)
    oplaty = r.dana("oplaty_i_odsetki", "Opłaty i odsetki po nabyciu", d.oplaty_i_odsetki, Jednostka.ZL)
    pozostala = r.roznica(
        "cena_pozostala", "Cena pomniejszona o potrącony koszt", cena, potracone, przepisy=(PIT_24E_4,)
    )
    # Koszt nie przekracza przychodu, bo ustawa potrąca go tylko do jego wysokości. Reszta ceny nie daje
    # w tym okresie ani kosztu, ani dochodu.
    koszt = r.mniejsza("koszt", "Koszt uzyskania przychodów", przychod, pozostala, przepisy=(PIT_24E_4,))
    dochod = r.roznica("dochod", "Dochód z wierzytelności", przychod, koszt, przepisy=(PIT_24E_1,))
    poza = r.suma("poza_rozliczeniem", "Opłaty i odsetki poza rozliczeniem", oplaty, przepisy=(PIT_24E_2,))
    return r.wynik(koszt, dochod, poza)


def _sprawdz_nieujemne(d: DaneNabytejWierzytelnosci) -> None:
    kwoty = (
        ("cena", d.cena),
        ("przychod_okresu", d.przychod_okresu),
        ("oplaty_i_odsetki", d.oplaty_i_odsetki),
        ("potracone_wczesniej", d.potracone_wczesniej),
    )
    for pole, kwota in kwoty:
        if kwota < 0:
            # Zwrot zapisuje się stornem, więc ujemnej kwoty program nie przyjmuje jako kosztu ani przychodu.
            raise Odmowa(
                "pit.kwota_ujemna",
                "Kwota nie może być ujemna.",
                "Podaj kwotę z dokumentu. Zwrot zapisz stornem.",
                pole=pole,
            )


# Art. 24e działa w brzmieniu z DU/2025/163, więc wcześniejsze okresy nie mają tu reguły.
OD_WIERZYTELNOSCI = date(2025, 1, 9)

WIERZYTELNOSC_NABYTA = Wybor[DaneNabytejWierzytelnosci](
    klucz="pit.wierzytelnosc_nabyta",
    od=OD_WIERZYTELNOSCI,
    wiersze=(
        Wiersz(
            Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            wierzytelnosc_nabyta,
            Okno(OD_WIERZYTELNOSCI, None),
        ),
        Wiersz(
            Gdy(ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE), opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            wierzytelnosc_nabyta,
            Okno(OD_WIERZYTELNOSCI, None),
        ),
        brak_kosztow_ryczalt(OD_WIERZYTELNOSCI),
        brak_nie_osoba(OD_WIERZYTELNOSCI),
    ),
    dotyczy=(Podmiot.FIRMA,),
)

WYBORY: tuple[Wybor[DaneWydatku] | Wybor[DaneNabytejWierzytelnosci], ...] = (
    WYLACZENIE_KOSZTU,
    WIERZYTELNOSC_NABYTA,
)
