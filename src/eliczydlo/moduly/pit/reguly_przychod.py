"""Reguły przychodów z art. 14 ust. 2 PIT: dotacje, kary, umorzenia, zwroty wierzytelności i świadczenia nieodpłatne."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_przychod import DanePrzychoduInnego, RodzajPrzychoduInnego
from eliczydlo.moduly.pit.podstawy import (
    PIT_11_2B,
    PIT_14_2A,
    PIT_14_2_2,
    PIT_14_2_4,
    PIT_14_2_5,
    PIT_14_2_6,
    PIT_14_2_7,
    PIT_14_2_8,
    PIT_14_2_9,
    PIT_14_2_10,
    PIT_14_3_6,
    PIT_14_3_13,
    PIT_14_9,
    PIT_21_1,
    PIT_45_1,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny tekstu DU/2025/163, najstarszego przeczytanego dla art. 14. Wcześniej przepisu nie ma.
OD = date(2025, 1, 9)

KODY_ODMOW: tuple[str, ...] = ("pit.przychod_brak_danych", "pit.wierzytelnosc_kwoty", "pit.kwota_ujemna")


def przychod_inny(r: Rachunek, d: DanePrzychoduInnego) -> Obliczenie:
    _sprawdz_nieujemne(d)
    kwota = r.dana("kwota", "Kwota", d.kwota, Jednostka.ZL)
    if d.zwolnione_art_21:
        # Zwolnienie wyłącza całą kwotę, więc pozostałe pola do liczenia nie są potrzebne.
        przychod = r.zero(
            "przychod", "Przychód", "Kwota jest zwolniona z podatku, art. 21 ust. 1.", (PIT_21_1,), (kwota,)
        )
        podstawa = PIT_21_1
    else:
        przychod = _przychod(r, d, kwota)
        podstawa = _podstawa(d.rodzaj)
    jest_przychodem = przychod.wartosc > Decimal(0)
    opis = "Przychód jest większy od zera." if jest_przychodem else "Przychód wynosi zero."
    r.ustal("jest_przychodem", "Kwota jest przychodem", jest_przychodem, opis, (podstawa,))
    return r.wynik(przychod)


def _przychod(r: Rachunek, d: DanePrzychoduInnego, kwota: Kwota) -> Kwota:
    rodzaj = d.rodzaj
    match rodzaj:
        case RodzajPrzychoduInnego.DOTACJA:
            return _dotacja(r, d, kwota)
        case RodzajPrzychoduInnego.ZOBOWIAZANIE_UMORZONE:
            return _umorzenie(r, d, kwota)
        case RodzajPrzychoduInnego.WIERZYTELNOSC_ZWROCONA:
            return _wierzytelnosc(r, d, kwota)
        case RodzajPrzychoduInnego.SWIADCZENIE_NIEODPLATNE:
            return _swiadczenie_nieodplatne(r, d, kwota)
        case (
            RodzajPrzychoduInnego.KARA_UMOWNA
            | RodzajPrzychoduInnego.ODSETKI_RACHUNKU
            | RodzajPrzychoduInnego.ZOBOWIAZANIE_PRZEDAWNIONE
            | RodzajPrzychoduInnego.WYNAGRODZENIE_PPE
            | RodzajPrzychoduInnego.WYNAGRODZENIE_PLATNIKA
        ):
            # Pozostałe rodzaje są przychodem w całej kwocie, bez korekt.
            return r.suma("przychod", "Przychód", kwota, przepisy=(_podstawa(rodzaj),))
        case _:
            assert_never(rodzaj)


def _dotacja(r: Rachunek, d: DanePrzychoduInnego, kwota: Kwota) -> Kwota:
    if d.na_srodek_trwaly is None:
        raise _brak_danych("na_srodek_trwaly", (PIT_14_2_2,))
    if d.z_agencji_z_budzetu is None:
        raise _brak_danych("z_agencji_z_budzetu", (PIT_14_3_13,))
    if not d.na_srodek_trwaly and not d.z_agencji_z_budzetu:
        return r.suma("przychod", "Przychód", kwota, przepisy=(PIT_14_2_2,))
    # Dotacja wyłączona z przychodu staje się przychodem dopiero po oświadczeniu złożonym w terminie.
    termin = r.termin("pit.dotacja_oswiadczenie", r.dzien)
    oswiadczenie = d.data_oswiadczenia
    if oswiadczenie is None:
        return r.zero(
            "przychod",
            "Przychód",
            "Nie złożono oświadczenia o zaliczeniu dotacji do przychodów.",
            (PIT_14_9,),
            (kwota,),
        )
    if not r.porownaj_dni(
        "oswiadczenie_w_terminie",
        "Oświadczenie złożone w terminie",
        oswiadczenie,
        Relacja.NIE_WIEKSZE,
        termin.dzien,
        (PIT_14_9, PIT_45_1),
    ):
        return r.zero("przychod", "Przychód", "Oświadczenie złożono po terminie.", (PIT_14_9,), (kwota,))
    return r.suma("przychod", "Przychód", kwota, przepisy=(PIT_14_2_2, PIT_14_9))


def _umorzenie(r: Rachunek, d: DanePrzychoduInnego, kwota: Kwota) -> Kwota:
    if d.umorzenie_wylaczone is None:
        raise _brak_danych("umorzenie_wylaczone", (PIT_14_2_6,))
    if d.umorzenie_wylaczone:
        return r.zero(
            "przychod",
            "Przychód",
            "Umorzenie jest w postępowaniu restrukturyzacyjnym albo upadłościowym, albo to pożyczka z Funduszu Pracy.",
            (PIT_14_2_6, PIT_14_3_6),
            (kwota,),
        )
    return r.suma("przychod", "Przychód", kwota, przepisy=(PIT_14_2_6,))


def _wierzytelnosc(r: Rachunek, d: DanePrzychoduInnego, kwota: Kwota) -> Kwota:
    if d.wierzytelnosc_ogolem is None:
        raise _brak_danych("wierzytelnosc_ogolem", (PIT_14_2_7,))
    if d.odpisano_w_kosztach is None:
        raise _brak_danych("odpisano_w_kosztach", (PIT_14_2_7,))
    calosc = r.dana("wierzytelnosc_ogolem", "Cała wierzytelność", d.wierzytelnosc_ogolem, Jednostka.ZL)
    odpisano = r.dana("odpisano_w_kosztach", "Odpisano w kosztach", d.odpisano_w_kosztach, Jednostka.ZL)
    # Odmowa obowiązuje także przy zerowej całości, bo wtedy każdy zwrot jest większy niż cała wierzytelność.
    if kwota.wartosc > calosc.wartosc or odpisano.wartosc > calosc.wartosc:
        raise Odmowa(
            "pit.wierzytelnosc_kwoty",
            "Zwrot i odpis nie mogą być większe niż cała wierzytelność.",
            "Popraw kwoty.",
            pole="kwota",
            przepisy=(PIT_14_2_7,),
        )
    if calosc.wartosc == 0:
        # Bez całości nie ma udziału do policzenia. Zwrot i odpis są zerem, bo wyżej większe wartości odmawiają.
        return r.zero(
            "przychod", "Przychód", "Cała wierzytelność wynosi zero.", (PIT_14_2_7,), (calosc,)
        )
    # Mnożenie idzie przed dzieleniem, żeby iloraz nie tracił groszy przed zaokrągleniem.
    surowy = r.proporcja(
        "przychod_surowy", "Przychód przed zaokrągleniem", odpisano, kwota, calosc, (PIT_14_2_7, PIT_14_2A)
    )
    # Przepis nie mówi o groszach, więc kwotę zaokrągla się do grosza od połowy, jak w całym module.
    return r.zaokraglij("przychod", "Przychód", surowy, Zaokraglenie.GROSZ_OD_POLOWY, ())


def _swiadczenie_nieodplatne(r: Rachunek, d: DanePrzychoduInnego, kwota: Kwota) -> Kwota:
    if d.odplatnosc is None:
        raise _brak_danych("odplatnosc", (PIT_14_2_8, PIT_11_2B))
    zaplata = r.dana("odplatnosc", "Zapłacona część", d.odplatnosc, Jednostka.ZL)
    nadwyzka = r.roznica("nadwyzka", "Wartość ponad zapłatę", kwota, zaplata, przepisy=(PIT_11_2B,))
    zero = r.zero("zero", "Zero", "Zapłata nie jest mniejsza od wartości świadczenia.", (PIT_11_2B,))
    return r.wieksza("przychod", "Przychód", nadwyzka, zero, przepisy=(PIT_14_2_8, PIT_11_2B))


def _podstawa(rodzaj: RodzajPrzychoduInnego) -> Podstawa:
    match rodzaj:
        case RodzajPrzychoduInnego.DOTACJA:
            return PIT_14_2_2
        case RodzajPrzychoduInnego.KARA_UMOWNA:
            return PIT_14_2_4
        case RodzajPrzychoduInnego.ODSETKI_RACHUNKU:
            return PIT_14_2_5
        case RodzajPrzychoduInnego.ZOBOWIAZANIE_UMORZONE | RodzajPrzychoduInnego.ZOBOWIAZANIE_PRZEDAWNIONE:
            return PIT_14_2_6
        case RodzajPrzychoduInnego.WIERZYTELNOSC_ZWROCONA:
            return PIT_14_2_7
        case RodzajPrzychoduInnego.SWIADCZENIE_NIEODPLATNE:
            return PIT_14_2_8
        case RodzajPrzychoduInnego.WYNAGRODZENIE_PPE:
            return PIT_14_2_9
        case RodzajPrzychoduInnego.WYNAGRODZENIE_PLATNIKA:
            return PIT_14_2_10
        case _:
            assert_never(rodzaj)


def _brak_danych(pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        "pit.przychod_brak_danych",
        "Brakuje danych do ustalenia przychodu.",
        "Uzupełnij wskazane pole.",
        pole=pole,
        przepisy=przepisy,
    )


def _sprawdz_nieujemne(d: DanePrzychoduInnego) -> None:
    pola: tuple[tuple[str, Decimal | None], ...] = (
        ("kwota", d.kwota),
        ("odplatnosc", d.odplatnosc),
        ("wierzytelnosc_ogolem", d.wierzytelnosc_ogolem),
        ("odpisano_w_kosztach", d.odpisano_w_kosztach),
    )
    for pole, wartosc in pola:
        if wartosc is not None and wartosc < 0:
            raise Odmowa(
                "pit.kwota_ujemna",
                "Kwota nie może być ujemna.",
                "Wpisz kwotę bez minusa.",
                pole=pole,
                przepisy=(),
            )


# Zestaw A: JDG i spółka cywilna, także na ryczałcie, bo art. 6 ust. 1 ustawy o ryczałcie odsyła do art. 14.
PRZYCHOD_INNY = Wybor[DanePrzychoduInnego](
    klucz="pit.przychod_inny",
    od=OD,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), przychod_inny, Okno(OD, None)),
        brak_nie_osoba(OD),
    ),
)

WYBORY: tuple[Wybor[DanePrzychoduInnego], ...] = (PRZYCHOD_INNY,)
