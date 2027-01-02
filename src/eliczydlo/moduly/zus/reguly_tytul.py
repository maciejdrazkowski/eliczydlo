"""Reguły tytułu podlegania właściciela: dni podlegania w miesiącu i zbieg tytułów z ustawy systemowej."""

from __future__ import annotations

from datetime import date
from enum import Enum, auto
from typing import assert_never

from eliczydlo.moduly.zus.dane_kartoteka import RodzajUlgi
from eliczydlo.moduly.zus.dane_tytul import DaneOkresuTytulu, DaneZbiegu, RodzajTytulu, Swiadczenie
from eliczydlo.moduly.zus.podstawy import (
    SUS_6_1_PKT5,
    SUS_8_6_PKT1,
    SUS_8_6_PKT4,
    SUS_8_11,
    SUS_9_1,
    SUS_9_1A,
    SUS_9_1C,
    SUS_9_2,
    SUS_9_2A,
    SUS_9_2C,
    SUS_9_3,
    SUS_9_4C,
    SUS_9_5,
    SUS_11_2,
    SUS_12_1,
    SUS_13_PKT4,
    SUS_13_PKT4A,
    SUS_13_PKT4B,
    SUS_13_PKT5,
    SUS_18_8,
)
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Stan prawny od 1.01.2025, tak jak w pozostałych regułach składek właściciela.
OD = date(2025, 1, 1)


class Objecie(Enum):
    # Obowiązek, dobrowolność albo brak tytułu dla emerytalnego i rentowego; wynik zbiegu, nie kartoteki.
    BRAK = auto()
    DOBROWOLNE = auto()
    OBOWIAZKOWE = auto()


def _podstawy_okresu(rodzaj: RodzajTytulu) -> tuple[Podstawa, ...]:
    match rodzaj:
        case RodzajTytulu.DZIALALNOSC:
            return (SUS_13_PKT4, SUS_8_6_PKT1)
        case RodzajTytulu.WSPOLNIK_JEDNOOSOBOWEJ_ZOO:
            return (SUS_13_PKT4A, SUS_8_6_PKT4)
        case RodzajTytulu.WSPOLNIK_SPOLKI_OSOBOWEJ:
            return (SUS_13_PKT4B, SUS_8_6_PKT4)
        case RodzajTytulu.OSOBA_WSPOLPRACUJACA:
            return (SUS_13_PKT5, SUS_8_11)
        case _:
            assert_never(rodzaj)


def okres_tytulu(r: Rachunek, d: DaneOkresuTytulu) -> Obliczenie:
    przepisy = _podstawy_okresu(d.rodzaj)
    dni_miesiaca = r.dni("dni_miesiaca", "Dni w miesiącu", d.miesiac, przepisy)
    czesc = d.miesiac.przytnij(Okno(d.poczatek, d.koniec))
    odjecia: list[Kwota] = []
    if czesc is None:
        dni_tytulu = r.zero(
            "dni_tytulu", "Dni tytułu w miesiącu", "Tytuł nie zachodzi na miesiąc.", przepisy, jednostka=Jednostka.DNI
        )
    else:
        dni_tytulu = r.dni("dni_tytulu", "Dni tytułu w miesiącu", czesc, przepisy)
        for i, okno in enumerate(d.zawieszenia):
            wspolna = czesc.przytnij(okno)
            if wspolna is not None:
                odjecia.append(r.dni(f"dni_zawieszenia.{i}", f"Dni zawieszenia {i + 1}", wspolna, przepisy))
    dni_podlegania = r.roznica("dni_podlegania", "Dni podlegania", dni_tytulu, *odjecia, przepisy=przepisy)
    r.porownaj(
        "pelny_miesiac", "Podlega cały miesiąc", dni_podlegania, Relacja.NIE_MNIEJSZE, dni_miesiaca, przepisy,
    )
    r.ustal(
        "podlega", "Podlega w miesiącu", dni_podlegania.wartosc > 0,
        "Dni podlegania są większe od zera.", przepisy,
    )
    return r.wynik(dni_podlegania)


def _dobrowolne(r: Rachunek, d: DaneZbiegu, opis: str, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    return _wynik(r, d, Objecie.DOBROWOLNE, opis, przepisy)


def _obowiazkowe(r: Rachunek, d: DaneZbiegu, opis: str, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    return _wynik(r, d, Objecie.OBOWIAZKOWE, opis, przepisy)


def _wynik(
    r: Rachunek, d: DaneZbiegu, er: Objecie, opis: str, przepisy: tuple[Podstawa, ...]
) -> Obliczenie:
    # Chorobowe z działalności idzie tylko razem z obowiązkowymi emerytalnym i rentowym (art. 11 ust. 2).
    if d.wniosek_chorobowe and er is not Objecie.OBOWIAZKOWE:
        raise _chorobowe_bez_obowiazku()
    er_obowiazkowe = er is Objecie.OBOWIAZKOWE
    # Dobrowolne emerytalne i rentowe powstają tylko na wniosek, więc bez wniosku nie ma ich wcale.
    er_dobrowolne = er is Objecie.DOBROWOLNE and d.wniosek_er
    r.ustal("er_obowiazkowe", "Emerytalne i rentowe obowiązkowo", er_obowiazkowe, opis, przepisy)
    r.ustal("er_dobrowolne", "Emerytalne i rentowe dobrowolnie", er_dobrowolne, opis, przepisy)
    r.ustal("chorobowe", "Chorobowe", er_obowiazkowe and d.wniosek_chorobowe, opis, (*przepisy, SUS_11_2))
    # Wypadkowe idzie od emerytalnego i rentowego, więc bez nich go nie ma.
    r.ustal("wypadkowe", "Wypadkowe", er_obowiazkowe or er_dobrowolne, opis, (*przepisy, SUS_12_1))
    r.ustal("podstawa_rozstrzygniecia", "Podstawa rozstrzygnięcia", opis, opis, przepisy)
    return r.wynik()


def zbieg_tytulow(r: Rachunek, d: DaneZbiegu) -> Obliczenie:
    if not d.wybrany_tytul:
        # Druga działalność bez wybranego tytułu nie rodzi emerytalnego ani rentowego (art. 9 ust. 3).
        return _wynik(
            r, d, Objecie.BRAK, "Nie wybrano tego tytułu składek: emerytalne i rentowe z tego tytułu nie dotyczą.",
            (SUS_9_3,),
        )
    minimalne = r.przepis("rdzen.minimalne_wynagrodzenie")
    if d.swiadczenie in (Swiadczenie.EMERYTURA, Swiadczenie.INNA_RENTA):
        return _dobrowolne(
            r, d, "Emerytura albo renta: emerytalne i rentowe tylko na wniosek.", (SUS_9_5,),
        )
    # Renta z tytułu niezdolności do pracy nie zmienia obowiązku z działalności (art. 9 ust. 4c), więc idzie dalej.
    if d.swiadczenie is Swiadczenie.RENTA_NIEZDOLNOSC and d.rodzaj is not RodzajTytulu.DZIALALNOSC:
        return _dobrowolne(
            r, d, "Renta z tytułu niezdolności do pracy: emerytalne i rentowe tylko na wniosek.", (SUS_9_5,),
        )
    if d.macierzynski:
        return _dobrowolne(
            r, d, "Zasiłek macierzyński: emerytalne i rentowe tylko na wniosek.", (SUS_9_1C,),
        )
    if d.podstawa_etatu is not None:
        etat = r.dana("etat", "Podstawa z etatu", d.podstawa_etatu, Jednostka.ZL)
        if not r.porownaj(
            "etat_ponizej_minimum", "Etat poniżej minimalnego wynagrodzenia", etat, Relacja.MNIEJSZE, minimalne,
            (SUS_9_1A,),
        ):
            return _dobrowolne(
                r, d, "Etat od minimalnego wynagrodzenia: emerytalne i rentowe tylko na wniosek.", (SUS_9_1,),
            )
    if d.podstawa_zlecenia is None:
        return _obowiazkowe(r, d, "Bez zbiegu: obowiązek z tego tytułu.", (SUS_6_1_PKT5,))
    if d.zlecenie_od is None:
        raise _brak_dnia_zlecenia()
    zlecenie = r.dana("zlecenie", "Podstawa składek z zlecenia", d.podstawa_zlecenia, Jednostka.ZL)
    if d.rodzaj is RodzajTytulu.DZIALALNOSC and d.podstawa_ulgowa:
        return _obowiazkowe(
            r, d, "Działalność ze składkami preferencyjnymi: obowiązek mimo zlecenia.", (SUS_9_2A,),
        )
    if d.rodzaj is RodzajTytulu.OSOBA_WSPOLPRACUJACA:
        if r.porownaj(
            "zlecenie_ponizej_minimum", "Zlecenie poniżej minimalnego wynagrodzenia", zlecenie, Relacja.MNIEJSZE,
            minimalne, (SUS_9_2C,),
        ):
            return _obowiazkowe(
                r, d, "Zlecenie poniżej minimalnego wynagrodzenia: obowiązek z tytułu współpracy.", (SUS_9_2C,),
            )
    else:
        prognoza = r.przepis("rdzen.prognozowane_wynagrodzenie")
        udzial = r.przepis("zus.pelna_podstawa_udzial")
        prog = r.iloczyn("prog_dzialalnosci", "Próg działalności", prognoza, udzial, przepisy=(SUS_18_8,))
        if r.porownaj(
            "zlecenie_ponizej_progu", "Zlecenie poniżej progu działalności", zlecenie, Relacja.MNIEJSZE, prog,
            (SUS_9_2A,),
        ):
            return _obowiazkowe(
                r, d, "Zlecenie poniżej progu działalności: obowiązek z działalności.", (SUS_9_2A,),
            )
    wczesniejsze = r.porownaj_dni(
        "zlecenie_wczesniejsze", "Zlecenie powstało przed tym tytułem", d.zlecenie_od, Relacja.MNIEJSZE,
        d.tytul_od, (SUS_9_2,),
    )
    if d.wybor_zlecenia or wczesniejsze:
        return _dobrowolne(
            r, d, "Pierwszeństwo ma zlecenie albo zlecenie wybrano: ten tytuł tylko na wniosek.", (SUS_9_2,),
        )
    return _obowiazkowe(r, d, "Ten tytuł powstał najwcześniej: obowiązek.", (SUS_9_2,))


def kod_dla(rodzaj: RodzajTytulu, ulga: RodzajUlgi | None, swiadczenie: Swiadczenie) -> str:
    renta = swiadczenie is Swiadczenie.RENTA_NIEZDOLNOSC
    match rodzaj:
        case RodzajTytulu.OSOBA_WSPOLPRACUJACA:
            return "0511"
        case RodzajTytulu.WSPOLNIK_JEDNOOSOBOWEJ_ZOO | RodzajTytulu.WSPOLNIK_SPOLKI_OSOBOWEJ:
            return "0543"
        case RodzajTytulu.DZIALALNOSC:
            match ulga:
                case RodzajUlgi.ULGA_NA_START:
                    return "0540"
                case RodzajUlgi.PREFERENCYJNE:
                    return "0572" if renta else "0570"
                case RodzajUlgi.MZP:
                    return "0592" if renta else "0590"
                case None:
                    return "0512" if renta else "0510"
                case _:
                    assert_never(ulga)
        case _:
            assert_never(rodzaj)


def _chorobowe_bez_obowiazku() -> Odmowa:
    return Odmowa(
        "zus.chorobowe_bez_obowiazku",
        "Chorobowe z działalności wymaga obowiązkowych ubezpieczeń emerytalnego i rentowych.",
        "Usuń chorobowe z zakresu tego okresu.",
        pole="wniosek_chorobowe",
        przepisy=(SUS_11_2,),
    )


def _brak_dnia_zlecenia() -> Odmowa:
    return Odmowa(
        "zus.brak_dnia_zlecenia",
        "Brakuje dnia rozpoczęcia zlecenia.",
        "Podaj dzień z umowy.",
        pole="zlecenie_od",
        przepisy=(SUS_9_2,),
    )


def brak_wyboru_tytulu() -> Odmowa:
    return Odmowa(
        "zus.brak_wyboru_tytulu",
        "Masz dwie działalności i nie wybrano, z której płacisz składki.",
        "Wybierz tytuł składek od wskazanego miesiąca.",
        pole="tytul",
        przepisy=(SUS_9_3,),
    )


def brak_prawa_do_swiadczenia() -> Odmowa:
    return Odmowa(
        "zus.brak_prawa_do_swiadczenia",
        "Nie podano, czy ta osoba ma prawo do emerytury albo renty.",
        "Uzupełnij status osoby.",
        pole="osoba_id",
        przepisy=(SUS_9_5,),
    )


def brak_rodzaju_renty() -> Odmowa:
    return Odmowa(
        "zus.brak_rodzaju_renty",
        "Nie podano, jaka to renta.",
        "Wybierz: renta z tytułu niezdolności do pracy albo inna.",
        pole="rodzaj",
        przepisy=(SUS_9_4C,),
    )


def brak_odpowiedzi(pole: str) -> Odmowa:
    return Odmowa(
        "zus.brak_odpowiedzi",
        "Brakuje odpowiedzi, od której zależy wynik.",
        "Odpowiedz tak albo nie.",
        pole=pole,
        przepisy=(),
    )


WYBOR_OKRESU_TYTULU: Wybor[DaneOkresuTytulu] = Wybor(
    klucz="zus.okres_tytulu",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(Wiersz(gdy=Gdy(), regula=okres_tytulu, okno=Okno(OD, None)),),
)

WYBOR_ZBIEGU: Wybor[DaneZbiegu] = Wybor(
    klucz="zus.zbieg",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(Wiersz(gdy=Gdy(), regula=zbieg_tytulow, okno=Okno(OD, None)),),
)
