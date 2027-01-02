"""Reguły płatnika przy zasiłkach: termin wpłaty podatku, kto wypłaca zasiłek i wynagrodzenie płatnika."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.place.dane_platnik import (
    DanePlatnikaZasilkow,
    DaneTerminuPodatku,
    DaneWynagrodzeniaPlatnika,
    RodzajUbezpieczonego,
    Wyplacajacy,
)
from eliczydlo.moduly.place.podstawy import (
    WPL_1,
    ZAS_61_1_1,
    ZAS_61_1_2_A,
    ZAS_61_1_2_B,
    ZAS_61_1_2_C,
    ZAS_61_1_2_D,
    ZAS_61_1_2_E,
    ZAS_61_2,
    ZAS_61_4,
)
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Każda reguła ma swój dzień początku zgodny z tekstem aktu, z którego czyta wartości.
OD_TERMIN = date(2026, 4, 1)
OD_PLATNIK = date(2026, 6, 17)
OD_WYNAGRODZENIE = date(1999, 1, 1)

_PODSTAWY_ZAOKRAGLENIA: tuple[Podstawa, ...] = (WPL_1,)


def _termin_podatku(r: Rachunek, _: DaneTerminuPodatku) -> Obliczenie:
    r.termin("place.termin_podatku_art42", r.dzien)
    return r.wynik()


def _powod_zus(d: DanePlatnikaZasilkow) -> tuple[str, tuple[Podstawa, ...]] | None:
    # Po ustaniu ubezpieczenia zasiłek wypłaca ZUS, także przy ponad 20 ubezpieczonych, bo to zastrzeżenie wyprzedza próg.
    if d.po_ustaniu:
        return "Zasiłek za okres po ustaniu ubezpieczenia.", (ZAS_61_1_2_D,)
    match d.rodzaj:
        case RodzajUbezpieczonego.PRACOWNIK_ALBO_ZLECENIOBIORCA:
            pass
        case RodzajUbezpieczonego.PRZEDSIEBIORCA_ALBO_WSPOLPRACUJACY:
            return "Przedsiębiorca albo osoba z nim współpracująca.", (ZAS_61_1_2_B,)
        case RodzajUbezpieczonego.DUCHOWNY:
            return "Duchowny.", (ZAS_61_1_2_C,)
        case RodzajUbezpieczonego.PRACODAWCA_ZAGRANICZNY:
            return "Zatrudnienie u pracodawcy zagranicznego.", (ZAS_61_1_2_E,)
        case _:
            assert_never(d.rodzaj)
    if d.zus_wyplaca_od_poprzedniego_roku:
        return "ZUS wypłacał zasiłek przed 31 grudnia i go kontynuuje.", (ZAS_61_4,)
    return None


def _platnik(r: Rachunek, d: DanePlatnikaZasilkow) -> Obliczenie:
    if d.liczba_ubezpieczonych < 0:
        raise Odmowa(
            "place.liczba_ubezpieczonych_ujemna",
            "Liczba ubezpieczonych nie może być ujemna.",
            "Wpisz 0 albo więcej.",
            pole="liczba_ubezpieczonych",
        )
    liczba = r.dana(
        "liczba_ubezpieczonych", "Liczba ubezpieczonych", Decimal(d.liczba_ubezpieczonych), Jednostka.SZTUKI,
    )
    powod = _powod_zus(d)
    if powod is not None:
        opis, podstawy = powod
        wyplaca = Wyplacajacy.ZUS
    else:
        prog = r.przepis("place.zasilek_prog_liczby_ubezpieczonych")
        ponad = r.porownaj(
            "powyzej_progu", "Więcej niż 20 ubezpieczonych", liczba, Relacja.WIEKSZE, prog, (ZAS_61_1_1,),
        )
        if ponad:
            wyplaca = Wyplacajacy.PLATNIK
            opis = "Ponad 20 ubezpieczonych, płatnik wypłaca zasiłek."
            podstawy = (ZAS_61_1_1,)
        else:
            wyplaca = Wyplacajacy.ZUS
            opis = "Do 20 ubezpieczonych włącznie, ZUS wypłaca zasiłek."
            podstawy = (ZAS_61_1_2_A, ZAS_61_2)
    r.ustal("wyplaca", "Kto wypłaca zasiłek", wyplaca.value, opis, podstawy)
    return r.wynik()


def _wynagrodzenie(r: Rachunek, d: DaneWynagrodzeniaPlatnika) -> Obliczenie:
    kwoty: list[Kwota] = []
    for nr, wyplacone in enumerate(d.wyplacone):
        if wyplacone < 0:
            raise Odmowa(
                "place.kwota_ujemna",
                "Kwota wypłaconego zasiłku nie może być ujemna.",
                "Popraw wpis zasiłku.",
                pole="wyplacone",
            )
        kwoty.append(r.dana(f"swiadczenie.{nr}", "Wypłacony zasiłek", wyplacone, Jednostka.ZL))
    swiadczenia = r.suma("swiadczenia", "Wypłacone zasiłki", *kwoty)
    stawka = r.przepis("place.wynagrodzenie_platnika_stopa")
    surowe = r.iloczyn(
        "wynagrodzenie_surowe", "Wynagrodzenie przed zaokrągleniem", swiadczenia, stawka, przepisy=_PODSTAWY_ZAOKRAGLENIA,
    )
    # Przepis nie mówi o zaokrągleniu, a baza trzyma grosze, więc wynik idzie do grosza od połowy. Zapisujemy to w śladzie.
    r.ustal(
        "zaokraglenie_zalozenie",
        "Zaokrąglenie wynagrodzenia",
        "założenie: do grosza",
        "Przepis nie nakazuje zaokrąglenia, kwota idzie do grosza od połowy.",
        _PODSTAWY_ZAOKRAGLENIA,
    )
    wynagrodzenie = r.zaokraglij(
        "wynagrodzenie_platnika",
        "Wynagrodzenie płatnika",
        surowe,
        Zaokraglenie.GROSZ_OD_POLOWY,
        _PODSTAWY_ZAOKRAGLENIA,
    )
    return r.wynik(wynagrodzenie)


WYBOR_TERMINU_PODATKU: Wybor[DaneTerminuPodatku] = Wybor(
    klucz="place.termin_podatku",
    od=OD_TERMIN,
    wiersze=(Wiersz(gdy=Gdy(), regula=_termin_podatku, okno=Okno(OD_TERMIN, None)),),
)

WYBOR_PLATNIKA_ZASILKOW: Wybor[DanePlatnikaZasilkow] = Wybor(
    klucz="place.platnik_zasilkow",
    od=OD_PLATNIK,
    wiersze=(Wiersz(gdy=Gdy(), regula=_platnik, okno=Okno(OD_PLATNIK, None)),),
)

WYBOR_WYNAGRODZENIA_PLATNIKA: Wybor[DaneWynagrodzeniaPlatnika] = Wybor(
    klucz="place.wynagrodzenie_platnika",
    od=OD_WYNAGRODZENIE,
    wiersze=(Wiersz(gdy=Gdy(), regula=_wynagrodzenie, okno=Okno(OD_WYNAGRODZENIE, None)),),
)
