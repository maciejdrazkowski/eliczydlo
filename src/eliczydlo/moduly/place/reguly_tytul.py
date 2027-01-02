"""Tytuł ubezpieczeń z umowy i pozycji listy: kolejność warunków z ustawy systemowej, wynik bez kwot."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.place.dane import Objecie, TytulObcy
from eliczydlo.moduly.place.dane_tytul import DaneTytulu
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.moduly.place.podstawy import (
    SUS_6_1_1,
    SUS_6_1_4,
    SUS_6_4,
    SUS_8_2A,
    SUS_9_1,
    SUS_9_1A,
    SUS_9_1C,
    SUS_9_2,
    SUS_9_2A,
    SUS_9_2C,
    SUS_9_4,
    SUS_9_4A,
    SUS_9_4B,
    SUS_11_2,
    SUS_12_1,
    SUS_18_8,
)
from eliczydlo.moduly.place.reguly_student import student_do_26
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny od początku 2026 roku, tak jak w pozostałych wyborach płac.
OD = date(2026, 1, 1)


def _brak_podstawy_innego_tytulu() -> Odmowa:
    return Odmowa(
        "place.brak_podstawy_innego_tytulu",
        "Brakuje podstawy składek z drugiego tytułu.",
        "Wpisz podstawę z oświadczenia osoby, w przeliczeniu na miesiąc.",
        pole="podstawa_innego_tytulu",
        przepisy=(SUS_9_1, SUS_9_2),
    )


def _brak_kolejnosci_tytulow() -> Odmowa:
    return Odmowa(
        "place.brak_kolejnosci_tytulow",
        "Nie wiadomo, co zaczęło się pierwsze: działalność czy zlecenie.",
        "Zapytaj osobę i zaznacz odpowiedź.",
        pole="dzialalnosc_wczesniejsza",
        przepisy=(SUS_9_2,),
    )


def _er_dobrowolne(d: DaneTytulu) -> Objecie:
    # Dobrowolne emerytalne i rentowe powstają tylko na wniosek osoby.
    return Objecie.DOBROWOLNE if d.dobrowolne_er else Objecie.BRAK


def _chorobowe(er: Objecie, d: DaneTytulu) -> Objecie:
    # Dobrowolne chorobowe wymaga obowiązkowych emerytalnego i rentowego, bo wniosek dotyczy osób już w nich objętych.
    if er is Objecie.OBOWIAZKOWE and d.dobrowolne_chorobowe:
        return Objecie.DOBROWOLNE
    return Objecie.BRAK


def _wynik(
    r: Rachunek,
    er: Objecie,
    chorobowe: Objecie,
    zdrowotne: bool,
    jak_pracownik: bool,
    opis: str,
    przepisy: tuple[Podstawa, ...],
) -> Obliczenie:
    # Wypadkowe idzie od emerytalnego i rentowego, więc bez nich nie ma też wypadkowego.
    przepisy_chorobowego = (*przepisy, SUS_11_2) if chorobowe is Objecie.DOBROWOLNE else przepisy
    r.ustal("emerytalne_rentowe", "Emerytalne i rentowe", er.name, opis, przepisy)
    r.ustal("chorobowe", "Chorobowe", chorobowe.name, opis, przepisy_chorobowego)
    r.ustal("wypadkowe", "Wypadkowe", er is not Objecie.BRAK, opis, (*przepisy, SUS_12_1))
    r.ustal("zdrowotne", "Zdrowotne", zdrowotne, opis, przepisy)
    r.ustal("jak_pracownik", "Ubezpieczenia jak pracownika", jak_pracownik, opis, przepisy)
    return r.wynik()


def _umowa_o_prace(r: Rachunek, d: DaneTytulu) -> Obliczenie:
    # Pracownik podlega obowiązkowo także z prawem do emerytury, bo przy umowie o pracę nie ma wyjątku z art. 9 ust. 4.
    przepisy = (SUS_6_1_1, SUS_9_4) if d.prawo_do_emerytury else (SUS_6_1_1,)
    return _wynik(
        r, Objecie.OBOWIAZKOWE, Objecie.OBOWIAZKOWE, True, True,
        "Umowa o pracę: ubezpieczenia obowiązkowe jak pracownika.", przepisy,
    )


def _wlasny_pracodawca(r: Rachunek, d: DaneTytulu) -> Obliczenie:
    # Zlecenie albo dzieło dla pracodawcy, u którego osoba ma etat, traktuje się jak pracę. Wiek i nauka nie mają tu
    # znaczenia, bo wyjątek dla uczniów i studentów dotyczy zleceniobiorców bez takiego związku.
    przepisy = (SUS_8_2A, SUS_9_4B) if d.prawo_do_emerytury else (SUS_8_2A,)
    return _wynik(
        r, Objecie.OBOWIAZKOWE, Objecie.OBOWIAZKOWE, True, True,
        "Praca dla własnego pracodawcy: ubezpieczenia obowiązkowe jak pracownika.", przepisy,
    )


def _brak_tytulu(r: Rachunek) -> Obliczenie:
    # Dzieło bez związku z własnym pracodawcą nie rodzi obowiązku ubezpieczeń.
    return _wynik(r, Objecie.BRAK, Objecie.BRAK, False, False, "Umowa o dzieło bez własnego pracodawcy: brak tytułu.", ())


def _powolanie(r: Rachunek, d: DaneTytulu) -> Obliczenie:
    # Powołanie bez wynagrodzenia nie rodzi składek, a z wynagrodzeniem płaci się tylko zdrowotną.
    return _wynik(
        r, Objecie.BRAK, Objecie.BRAK, d.wynagradzany, False,
        "Powołanie: tylko zdrowotne, gdy wynagradzane.", (),
    )


def _inny_tytul(r: Rachunek, d: DaneTytulu, przepisy: tuple[Podstawa, ...], opis_tytulu: str) -> Obliczenie:
    if d.podstawa_innego_tytulu is None:
        raise _brak_podstawy_innego_tytulu()
    podstawa = r.dana("podstawa_innego_tytulu", "Podstawa z drugiego tytułu", d.podstawa_innego_tytulu, Jednostka.ZL)
    minimalne = r.przepis("rdzen.minimalne_wynagrodzenie")
    if r.porownaj(
        "inny_tytul_wystarcza", "Podstawa z drugiego tytułu osiąga minimalne wynagrodzenie",
        podstawa, Relacja.NIE_MNIEJSZE, minimalne, przepisy,
    ):
        er = _er_dobrowolne(d)
        opis = f"{opis_tytulu} Podstawa z drugiego tytułu osiąga minimalne wynagrodzenie: ubezpieczenia dobrowolne."
        return _wynik(r, er, _chorobowe(er, d), True, False, opis, przepisy)
    er = Objecie.OBOWIAZKOWE
    opis = f"{opis_tytulu} Podstawa z drugiego tytułu jest niższa od minimalnego wynagrodzenia: ubezpieczenia obowiązkowe."
    return _wynik(r, er, _chorobowe(er, d), True, False, opis, przepisy)


def _dzialalnosc_ulgowa(r: Rachunek, d: DaneTytulu) -> Obliczenie:
    # Zlecenie przy działalności ulgowej jest obowiązkowe z obu tytułów, bez względu na podstawę z działalności.
    przepisy = (SUS_9_2A, SUS_9_4A) if d.prawo_do_emerytury else (SUS_9_2A,)
    er = Objecie.OBOWIAZKOWE
    return _wynik(
        r, er, _chorobowe(er, d), True, False,
        "Działalność ulgowa: zlecenie obowiązkowe z obu tytułów.", przepisy,
    )


def _dzialalnosc_pelna(r: Rachunek, d: DaneTytulu) -> Obliczenie:
    zlecenie = r.dana("zlecenie", "Podstawa składek z umowy", d.podstawa, Jednostka.ZL)
    prognoza = r.przepis("rdzen.prognozowane_wynagrodzenie")
    udzial = r.przepis("zus.pelna_podstawa_udzial")
    prog = r.iloczyn("prog_dzialalnosci", "Próg działalności pełnej", prognoza, udzial, przepisy=(SUS_18_8,))
    if r.porownaj(
        "zlecenie_ponizej_progu", "Zlecenie poniżej progu działalności", zlecenie, Relacja.MNIEJSZE, prog, (SUS_9_2A,),
    ):
        # Gdy zlecenie jest poniżej progu, obowiązkowa jest działalność, a z umowy ubezpieczenia są tylko na wniosek.
        er = _er_dobrowolne(d)
        opis = "Zlecenie poniżej progu działalności: obowiązkowa jest działalność."
        return _wynik(r, er, _chorobowe(er, d), True, False, opis, (SUS_9_2A,))
    if d.dzialalnosc_wczesniejsza is None:
        raise _brak_kolejnosci_tytulow()
    # Zlecenie nie jest poniżej progu, więc rozstrzyga tytuł, który powstał najwcześniej.
    if d.dzialalnosc_wczesniejsza:
        er = _er_dobrowolne(d)
        opis = "Działalność powstała wcześniej: zlecenie jest tytułem dobrowolnym."
    else:
        er = Objecie.OBOWIAZKOWE
        opis = "Zlecenie powstało wcześniej: tytuł obowiązkowy."
    return _wynik(r, er, _chorobowe(er, d), True, False, opis, (SUS_9_2A, SUS_9_2))


def _zlecenie(r: Rachunek, d: DaneTytulu) -> Obliczenie:
    if d.uczen_lub_student and not d.umowa_uaktywniajaca and student_do_26(r, d.data_urodzenia, r.dzien):
        return _wynik(
            r, Objecie.BRAK, Objecie.BRAK, False, False,
            "Uczeń albo student do 26 lat: brak ubezpieczeń i zdrowotnego.", (SUS_6_4,),
        )
    if d.tytul_obcy is TytulObcy.ZASILEK_MACIERZYNSKI:
        # Zasiłek macierzyński sam obejmuje obowiązkowo emerytalne i rentowe, a z zlecenia tylko na wniosek.
        er = _er_dobrowolne(d)
        return _wynik(
            r, er, _chorobowe(er, d), True, False,
            "Zasiłek macierzyński: emerytalne i rentowe z zlecenia tylko na wniosek.", (SUS_9_1C,),
        )
    if d.tytul_obcy is TytulObcy.ETAT:
        return _inny_tytul(r, d, (SUS_9_1, SUS_9_1A), "Etat u innego płatnika.")
    if d.tytul_obcy is TytulObcy.WCZESNIEJSZE_ZLECENIE:
        return _inny_tytul(r, d, (SUS_9_2, SUS_9_2C), "Wcześniejsze zlecenie.")
    if d.tytul_obcy is TytulObcy.DZIALALNOSC and d.dzialalnosc_ulgowa:
        return _dzialalnosc_ulgowa(r, d)
    if d.tytul_obcy is TytulObcy.DZIALALNOSC and not d.prawo_do_emerytury:
        return _dzialalnosc_pelna(r, d)
    return _pozostale(r, d)


def _pozostale(r: Rachunek, d: DaneTytulu) -> Obliczenie:
    # Zleceniobiorca z prawem do emerytury albo renty podlega obowiązkowo z art. 9 ust. 4a, także przy działalności.
    # Pozostali bez innego tytułu podlegają z art. 6 ust. 1 pkt 4.
    przepisy = (SUS_9_4A, SUS_6_1_4) if d.prawo_do_emerytury else (SUS_6_1_4,)
    er = Objecie.OBOWIAZKOWE
    if d.tytul_obcy is TytulObcy.DZIALALNOSC:
        opis = "Zlecenie przy działalności osoby z prawem do emerytury albo renty: ubezpieczenia obowiązkowe."
    else:
        opis = "Zlecenie bez innego tytułu: ubezpieczenia obowiązkowe."
    return _wynik(r, er, _chorobowe(er, d), True, False, opis, przepisy)


def tytul_ubezpieczen(r: Rachunek, d: DaneTytulu) -> Obliczenie:
    match d.rodzaj:
        case RodzajUmowy.UMOWA_O_PRACE:
            return _umowa_o_prace(r, d)
        case RodzajUmowy.UMOWA_ZLECENIA | RodzajUmowy.UMOWA_O_DZIELO if d.wlasny_pracodawca:
            return _wlasny_pracodawca(r, d)
        case RodzajUmowy.UMOWA_O_DZIELO:
            return _brak_tytulu(r)
        case RodzajUmowy.POWOLANIE:
            return _powolanie(r, d)
        case RodzajUmowy.UMOWA_ZLECENIA:
            return _zlecenie(r, d)
        case _:
            assert_never(d.rodzaj)


WYBOR_TYTULU: Wybor[DaneTytulu] = Wybor(
    klucz="place.tytul_ubezpieczen",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=tytul_ubezpieczen, okno=Okno(OD, None)),),
)
