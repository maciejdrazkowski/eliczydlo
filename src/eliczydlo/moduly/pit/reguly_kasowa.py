"""Reguła `pit.metoda_kasowa`: czy przychody rozlicza się metodą kasową w roku, art. 14c ustawy o PIT."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_kasowa import DaneMetodyKasowej
from eliczydlo.moduly.pit.podstawy import PIT_14C_1, PIT_14C_1_1, PIT_14C_1_2, PIT_14C_1_3, PIT_14C_11, RYC_6_1G
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Metoda kasowa działa od 1.01.2025, bo przepis wszedł w życie tego dnia.
OD = date(2025, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.kasowa_brak_przychodu",
    "pit.kasowa_ksiegi",
    "pit.kasowa_tylko_samodzielna",
    "pit.kasowa_warunki",
    "pit.kasowa_brak_daty",
    "pit.kasowa_rezygnacja_po_terminie",
    "pit.kasowa_brak_odpowiedzi",
)

_OPIS_STOSOWANIA = (
    "Metoda obowiązuje, gdy przychód mieści się w limicie, wybór jest złożony albo wynika z lat poprzednich "
    "i nie złożono rezygnacji w terminie."
)


def metoda_kasowa(r: Rachunek, d: DaneMetodyKasowej) -> Obliczenie:
    termin = _termin_wyboru(r, d)
    przychod = _przychod(r, d)
    limit = r.przepis("pit.kasowa_limit_przychodu", jako="limit_przychodu")
    limit_zachowany = r.porownaj(
        "limit_zachowany", "Przychód mieści się w limicie", przychod, Relacja.NIE_WIEKSZE, limit, (PIT_14C_1_1,)
    )
    rezygnacja_w_terminie: bool | None = None
    if d.data_rezygnacji is not None:
        termin_rezygnacji = r.termin("pit.kasowa_rezygnacja", r.dzien)
        rezygnacja_w_terminie = r.porownaj_dni(
            "rezygnacja_w_terminie",
            "Rezygnacja złożona w terminie",
            d.data_rezygnacji,
            Relacja.NIE_WIEKSZE,
            termin_rezygnacji.dzien,
            (PIT_14C_11,),
        )
    oswiadczenie_w_terminie: bool | None = None
    if d.data_oswiadczenia is not None:
        oswiadczenie_w_terminie = r.porownaj_dni(
            "oswiadczenie_w_terminie",
            "Oświadczenie złożone w terminie",
            d.data_oswiadczenia,
            Relacja.NIE_WIEKSZE,
            termin,
            (PIT_14C_1_3,),
        )
    wybor_zlozony = oswiadczenie_w_terminie is True or d.wybor_z_lat
    wynik = limit_zachowany and wybor_zlozony and rezygnacja_w_terminie is not True
    r.ustal(
        "stosuje",
        "Metoda kasowa obowiązuje w tym roku",
        wynik,
        _OPIS_STOSOWANIA,
        (PIT_14C_1, PIT_14C_11, *_podstawy_ryczaltu(r)),
    )
    return r.wynik()


def brak_kasowa_ksiegi(od: date) -> Brak:
    # Przy księgach rachunkowych nie ma metody kasowej w PIT, bo przychody rozlicza się w dniu ich powstania.
    return Brak(
        gdy=Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.kasowa_ksiegi",
        komunikat="Przy księgach rachunkowych nie ma metody kasowej w PIT.",
        co_dalej="Rozliczaj przychody w dniu ich powstania.",
        okno=Okno(od, None),
        przepisy=(PIT_14C_1_2,),
    )


def brak_kasowa_spolka(od: date) -> Brak:
    # Metoda kasowa dotyczy tylko działalności prowadzonej samodzielnie, a spółka cywilna jest inną konstrukcją.
    return Brak(
        gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.kasowa_tylko_samodzielna",
        komunikat="Metoda kasowa jest tylko dla działalności prowadzonej samodzielnie.",
        co_dalej="Rozliczaj przychody spółki w dniu ich powstania.",
        okno=Okno(od, None),
        przepisy=(PIT_14C_1,),
    )


# Wiersz nie niesie przepisu, więc podstawę ryczałtu dokłada sama reguła (`_podstawy_ryczaltu`).
METODA_KASOWA = Wybor[DaneMetodyKasowej](
    klucz="pit.metoda_kasowa",
    od=OD,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KPIR,)), metoda_kasowa, Okno(OD, None)),
        Wiersz(Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)), metoda_kasowa, Okno(OD, None)),
        brak_kasowa_ksiegi(OD),
        brak_kasowa_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA,),
)

WYBORY: tuple[Wybor[DaneMetodyKasowej], ...] = (METODA_KASOWA,)


def _termin_wyboru(r: Rachunek, d: DaneMetodyKasowej) -> date:
    # Oświadczenie za rok z rozpoczęciem działalności liczy się od tego dnia, a w grudniu do końca roku.
    if d.rozpoczecie is None:
        return r.termin("pit.kasowa_wybor", r.dzien).dzien
    if d.rozpoczecie.month == 12:
        return r.termin("pit.kasowa_wybor_grudzien", d.rozpoczecie).dzien
    return r.termin("pit.kasowa_wybor_start", d.rozpoczecie).dzien


def _przychod(r: Rachunek, d: DaneMetodyKasowej) -> Kwota:
    if d.przychod_poprzedni is not None:
        return r.dana("przychod_poprzedni", "Przychód za poprzedni rok", d.przychod_poprzedni, Jednostka.ZL)
    if d.rozpoczecie is None:
        # Bez przychodu i bez początku w tym roku nie wiadomo, czy limit jest zachowany, więc nie liczy od zera.
        raise Odmowa(
            "pit.kasowa_brak_przychodu",
            "Brakuje przychodu za poprzedni rok.",
            "Wpisz przychód z działalności prowadzonej samodzielnie.",
            pole="przychod_poprzedni",
            przepisy=(PIT_14C_1_1,),
        )
    return r.zero(
        "przychod_poprzedni",
        "Przychód za poprzedni rok",
        "Działalność zaczęta w tym roku, więc przychodu za poprzedni rok nie ma.",
        (PIT_14C_1_1,),
    )


def _podstawy_ryczaltu(r: Rachunek) -> tuple[Podstawa, ...]:
    # Wybór na ryczałcie opiera się na art. 6 ust. 1g ustawy o ryczałcie, więc ta podstawa idzie do wyniku.
    return (RYC_6_1G,) if r.cechy.ksiega is Ksiega.EWIDENCJA_RYCZALTU else ()
