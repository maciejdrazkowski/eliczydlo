"""Reguła oznaczenia płatności: czy w tytule przelewu trzeba podać numer KSeF faktury (art. 108g ustawy o VAT)."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.bank.dane_oznaczenie import DaneOznaczenia, DokumentPlacony, FakturaPlacona, SposobPlatnosci
from eliczydlo.moduly.bank.podstawy import PODSTAWA_108G_1, PODSTAWA_108G_2, PODSTAWA_108G_3
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Tabela zaczyna się 1.02.2026, od kiedy obowiązują faktury ustrukturyzowane. Sam obowiązek zaczyna się 1.01.2027 i czyta go przepis.
OD = date(2026, 2, 1)

OBOWIAZEK_NAZWA = "W tytule trzeba podać numer KSeF"
WYSTAWCA_NAZWA = "Numer podaje wystawca faktury"
ODDANIE_NAZWA = "Numer do tytułu"

# Faktury wystawione w KSeF, offline albo przy niedostępności systemu wchodzą w obowiązek. Awaria do nich nie należy.
_OBJETE = frozenset({DokumentPlacony.USTRUKTURYZOWANA, DokumentPlacony.OFFLINE24, DokumentPlacony.NIEDOSTEPNOSC})


def oznaczenie_platnosci(r: Rachunek, d: DaneOznaczenia) -> Obliczenie:
    # Przepis czyta się pierwszy, także przed 1.01.2027, żeby ślad pokazał, dlaczego obowiązku nie ma.
    if not r.obowiazuje("bank.numer_ksef_w_platnosci"):
        return _bez_obowiazku(r, "Przed 1 stycznia 2027 r. numeru KSeF w tytule nie trzeba podawać.")
    if d.sposob is SposobPlatnosci.BEZ_TYTULU:
        return _bez_obowiazku(r, "Płatność bez tytułu nie ma miejsca na numer.")
    if not _nabywca_czynny(r, d):
        return _bez_obowiazku(r, "Nabywca nie jest czynnym podatnikiem VAT w dniu płatności.")
    if not any(_objeta(faktura) for faktura in d.faktury):
        return _bez_obowiazku(r, "Żadna faktura nie wymaga numeru KSeF w tytule.")
    # Brak wykazu na dzień płatności nie rozstrzyga, więc zatrzymuje się przed wynikiem, a nie zgaduje.
    if d.odbiorca_czynny is None:
        raise _brak_statusu()
    if not d.odbiorca_czynny:
        return _bez_obowiazku(r, "Sprzedawca nie jest czynnym podatnikiem VAT w dniu płatności.")
    if d.sposob is SposobPlatnosci.POLECENIE_ZAPLATY:
        # Polecenie zapłaty wystawia wierzyciel, więc tytuł i numer podaje wystawca faktury (art. 108g ust. 2).
        r.ustal(
            "obowiazek",
            OBOWIAZEK_NAZWA,
            False,
            "Przy poleceniu zapłaty obowiązek ma wystawca faktury.",
            (PODSTAWA_108G_2,),
        )
        r.ustal("podaje_wystawca", WYSTAWCA_NAZWA, True, "Numer podaje wystawca faktury.", (PODSTAWA_108G_2,))
        return r.wynik()
    r.ustal(
        "obowiazek",
        OBOWIAZEK_NAZWA,
        True,
        "Płatność za faktury objęte obowiązkiem ma numer KSeF w tytule.",
        (PODSTAWA_108G_1,),
    )
    r.ustal("oznaczenie", ODDANIE_NAZWA, _oznaczenie(d), "Numer albo identyfikator zbiorczy do tytułu.", (PODSTAWA_108G_1,))
    return r.wynik()


def _bez_obowiazku(r: Rachunek, opis: str) -> Obliczenie:
    r.ustal("obowiazek", OBOWIAZEK_NAZWA, False, opis, (PODSTAWA_108G_1,))
    return r.wynik()


def _nabywca_czynny(r: Rachunek, d: DaneOznaczenia) -> bool:
    # Płatność za innego nabywcę liczy się z jego statusu, a płatność za własną fakturę z własnego.
    if d.cudzy_nabywca_czynny is not None:
        return d.cudzy_nabywca_czynny
    return r.cechy.vat is StatusVat.CZYNNY


def _objeta(faktura: FakturaPlacona) -> bool:
    # Faktura, którą komunikat wstrzymał przed KSeF, nie ma obowiązku (art. 108g ust. 4).
    return faktura.dokument in _OBJETE and not faktura.wstrzymana_komunikatem


def _oznaczenie(d: DaneOznaczenia) -> str:
    if d.identyfikator_zbiorczy is not None:
        return d.identyfikator_zbiorczy
    numery: list[str] = []
    for indeks, faktura in enumerate(d.faktury):
        if not _objeta(faktura):
            continue
        if faktura.nr_ksef is None:
            raise _brak_numeru(indeks)
        numery.append(faktura.nr_ksef)
    return ", ".join(numery)


def _brak_statusu() -> Odmowa:
    return Odmowa(
        "bank.brak_statusu_odbiorcy",
        "Nie sprawdzono, czy sprzedawca jest czynnym podatnikiem VAT w dniu płatności.",
        "Sprawdź go w wykazie podatników VAT.",
        pole="odbiorca_czynny",
        przepisy=(PODSTAWA_108G_3,),
    )


def _brak_numeru(indeks: int) -> Odmowa:
    return Odmowa(
        "bank.brak_numeru_ksef",
        "Faktura nie ma numeru KSeF, a trzeba go podać w tytule przelewu.",
        "Pobierz fakturę z KSeF albo poproś sprzedawcę o numer.",
        pole=f"faktury.{indeks}.nr_ksef",
        przepisy=(PODSTAWA_108G_1,),
    )


OZNACZENIE_PLATNOSCI = Wybor(
    "bank.oznaczenie_platnosci",
    od=OD,
    wiersze=(Wiersz(Gdy(), oznaczenie_platnosci, Okno(od=OD, do=None)),),
)
