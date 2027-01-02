"""Reguła `pit.metoda_kasowa`: czy przychody rozlicza się metodą kasową w roku, art. 14c ustawy o PIT."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_kasowa import DaneKosztuKasowego, DaneMetodyKasowej, DanePrzychoduKasowego
from eliczydlo.moduly.pit.podstawy import (
    PIT_14C_1,
    PIT_14C_1_1,
    PIT_14C_1_2,
    PIT_14C_1_3,
    PIT_14C_3,
    PIT_14C_4B,
    PIT_14C_11,
    RYC_6_1G,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa, Termin
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Metoda kasowa działa od 1.01.2025, bo przepis wszedł w życie tego dnia.
OD = date(2025, 1, 1)

KOD_LIKWIDACJA = "pit.kasowa_likwidacja_przed_faktura"
KOD_UDZIAL = "pit.kasowa_udzial"

KODY_ODMOW: tuple[str, ...] = (
    "pit.kasowa_brak_przychodu",
    "pit.kasowa_ksiegi",
    "pit.kasowa_tylko_samodzielna",
    "pit.kasowa_warunki",
    "pit.kasowa_brak_daty",
    "pit.kasowa_rezygnacja_po_terminie",
    "pit.kasowa_brak_odpowiedzi",
    KOD_LIKWIDACJA,
    KOD_UDZIAL,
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
            termin.dzien,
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

def _termin_wyboru(r: Rachunek, d: DaneMetodyKasowej) -> Termin:
    # Oświadczenie za rok z rozpoczęciem działalności liczy się od tego dnia, a w grudniu do końca roku.
    if d.rozpoczecie is None:
        return r.termin("pit.kasowa_wybor", r.dzien)
    if d.rozpoczecie.month == 12:
        return r.termin("pit.kasowa_wybor_grudzien", d.rozpoczecie)
    return r.termin("pit.kasowa_wybor_start", d.rozpoczecie)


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


_OPIS_OBEJMUJE_PRZYCHOD = (
    "Metoda kasowa obejmuje fakturę, gdy nabywca jest przedsiębiorcą, faktura jest w terminie i nie ma wyłączenia."
)
_OPIS_DZIEN_PRZYCHODU = (
    "Przychód powstaje w dniu zapłaty, jeśli była przed najpóźniejszym dniem. Jeśli wcześniej była likwidacja, "
    "przychód powstaje w dniu likwidacji. W pozostałych przypadkach przychód powstaje w najpóźniejszym dniu."
)
_OPIS_OBEJMUJE_KOSZT = "Metoda kasowa obejmuje koszt, gdy sprzedawca jest przedsiębiorcą i koszt nie jest amortyzacją."
_OPIS_NIE_POTRACALNY = "Bez zapłaty koszt nie jest jeszcze do odliczenia."
_OPIS_POTRACALNY = "Koszt jest zapłacony, więc można go odliczyć."
_OPIS_DZIEN_KOSZTU = (
    "Koszt odlicza się w dniu zapłaty, ale nie wcześniej niż w dniu poniesienia. "
    "Po zapłacie w późniejszym okresie koszt przypada na koniec ostatniego okresu."
)


def data_przychodu_kasowego(r: Rachunek, d: DanePrzychoduKasowego) -> Obliczenie:
    # Odmowy idą przed liczeniem, bo zła data albo udział dałyby wynik bez ostrzeżenia.
    if d.udzial_powiazanego is not None and not 0 <= d.udzial_powiazanego <= 1:
        raise Odmowa(
            KOD_UDZIAL,
            "Udział musi być od 0 % do 100 %.",
            "Popraw udział.",
            pole="udzial_powiazanego",
            przepisy=(PIT_14C_1,),
        )
    if d.data_likwidacji is not None and d.data_likwidacji < r.dzien:
        raise Odmowa(
            KOD_LIKWIDACJA,
            "Likwidacja nie może być wcześniejsza niż faktura.",
            "Popraw datę likwidacji albo faktury.",
            pole="data_likwidacji",
            przepisy=(PIT_14C_3,),
        )
    powiazanie_wylacza = False
    if d.udzial_powiazanego is not None:
        udzial = r.dana("udzial_powiazanego", "Udział nabywcy w powiązaniu", d.udzial_powiazanego, Jednostka.ULAMEK)
        powiazanie_wylacza = r.porownaj(
            "powiazanie_wylacza",
            "Powiązanie wyłącza metodę kasową",
            udzial,
            Relacja.NIE_MNIEJSZE,
            r.przepis("pit.kasowa_powiazany_udzial"),
            (PIT_14C_1,),
        )
    ma_zastosowanie = (
        d.nabywca_przedsiebiorca
        and d.faktura_w_terminie
        and not d.kraj_szkodliwej_konkurencji
        and not d.srodek_trwaly
        and not powiazanie_wylacza
    )
    r.ustal(
        "ma_zastosowanie",
        "Metoda kasowa obejmuje tę fakturę",
        ma_zastosowanie,
        _OPIS_OBEJMUJE_PRZYCHOD,
        (PIT_14C_1, *_podstawy_ryczaltu(r)),
    )
    if not ma_zastosowanie:
        # Bez metody kasowej dzień przychodu liczy wywołujący według pit.data_przychodu.
        return r.wynik()
    najpozniej = r.przesun(
        "najpozniej", "Najpóźniejszy dzień przychodu", r.dzien, r.przepis("pit.kasowa_lata"), (PIT_14C_3,)
    )
    data = najpozniej
    if d.data_zaplaty is not None and r.porownaj_dni(
        "zaplata_przed_granica",
        "Zapłata przed upływem dwóch lat",
        d.data_zaplaty,
        Relacja.NIE_WIEKSZE,
        najpozniej,
        (PIT_14C_3,),
    ):
        data = d.data_zaplaty
    if d.data_likwidacji is not None and r.porownaj_dni(
        "likwidacja_przed_data",
        "Likwidacja przed tym dniem",
        d.data_likwidacji,
        Relacja.MNIEJSZE,
        data,
        (PIT_14C_3,),
    ):
        data = d.data_likwidacji
    r.ustal("data", "Dzień przychodu", data, _OPIS_DZIEN_PRZYCHODU, (PIT_14C_3,))
    return r.wynik()


def data_kosztu_kasowego(r: Rachunek, d: DaneKosztuKasowego) -> Obliczenie:
    ma_zastosowanie = d.sprzedawca_przedsiebiorca and not d.amortyzacja
    r.ustal(
        "ma_zastosowanie",
        "Metoda kasowa obejmuje ten koszt",
        ma_zastosowanie,
        _OPIS_OBEJMUJE_KOSZT,
        (PIT_14C_1,),
    )
    if not ma_zastosowanie:
        # Bez metody kasowej dzień kosztu liczy wywołujący według pit.data_kosztu.
        return r.wynik()
    if d.data_zaplaty is None:
        r.ustal("potracalny", "Koszt można już odliczyć", False, _OPIS_NIE_POTRACALNY, (PIT_14C_4B,))
        return r.wynik()
    zaplata = d.data_zaplaty
    data = (
        zaplata
        if r.porownaj_dni(
            "zaplata_po_poniesieniu",
            "Zapłata nie wcześniej niż poniesienie kosztu",
            zaplata,
            Relacja.NIE_MNIEJSZE,
            r.dzien,
            (PIT_14C_4B,),
        )
        else r.dzien
    )
    if d.koniec_ostatniego_okresu is not None and r.porownaj_dni(
        "zaplata_po_ostatnim_okresie",
        "Zapłata po ostatnim okresie rozliczeniowym",
        zaplata,
        Relacja.WIEKSZE,
        d.koniec_ostatniego_okresu,
        (PIT_14C_4B,),
    ):
        data = d.koniec_ostatniego_okresu
    r.ustal("potracalny", "Koszt można już odliczyć", True, _OPIS_POTRACALNY, (PIT_14C_4B,))
    r.ustal("data", "Dzień kosztu", data, _OPIS_DZIEN_KOSZTU, (PIT_14C_4B,))
    return r.wynik()


def brak_kosztu_kasowego_ryczalt(od: date) -> Brak:
    # Przy ewidencji ryczałtu program nie ustala kosztów podatkowych, więc dnia kosztu też nie liczy.
    return Brak(
        gdy=Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.ryczalt_bez_kosztow",
        komunikat="Przy ryczałcie nie ustala się dochodu ani kosztów podatkowych.",
        co_dalej="Otwórz ewidencję ryczałtu.",
        okno=Okno(od, None),
    )


PRZYCHOD_KASOWY = Wybor[DanePrzychoduKasowego](
    klucz="pit.data_przychodu_kasowego",
    od=OD,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KPIR,)), data_przychodu_kasowego, Okno(OD, None)),
        Wiersz(
            Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)), data_przychodu_kasowego, Okno(OD, None)
        ),
        brak_kasowa_ksiegi(OD),
        brak_kasowa_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA,),
)

KOSZT_KASOWY = Wybor[DaneKosztuKasowego](
    klucz="pit.data_kosztu_kasowego",
    od=OD,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.JDG,), ksiega=(Ksiega.KPIR,)), data_kosztu_kasowego, Okno(OD, None)),
        brak_kosztu_kasowego_ryczalt(OD),
        brak_kasowa_ksiegi(OD),
        brak_kasowa_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA,),
)

WYBORY: tuple[Wybor[DaneMetodyKasowej] | Wybor[DanePrzychoduKasowego] | Wybor[DaneKosztuKasowego], ...] = (
    METODA_KASOWA,
    PRZYCHOD_KASOWY,
    KOSZT_KASOWY,
)
