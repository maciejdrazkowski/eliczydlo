"""Reguły przychodu ryczałtu: zmniejszenie przychodu, którego reszta idzie do innej stawki albo na kolejny okres."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane_przychod import DaneRzetelnosci, DaneTerminuWpisu, DaneZmniejszenia
from eliczydlo.moduly.ryczalt.podstawy import (
    INNA_KSIEGA,
    OP_12_5,
    PIT_14_1M,
    R_3_4_1,
    R_6,
    S21_6,
    S21_11_3_1,
    SPOLKA_ZOO,
    U_6_1,
    U_6_1C,
    U_6_1E,
    U_15_1,
)
from eliczydlo.silnik.firma import Ksiega, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Od tej daty obowiązuje tekst ustawy o ryczałcie (DU/2024/776), na którym stoi reguła.
OD = date(2024, 4, 11)

PODSTAWY: tuple[Podstawa, ...] = (U_6_1C, U_6_1E, PIT_14_1M)


def zmniejszenie_przychodu(r: Rachunek, d: DaneZmniejszenia) -> Obliczenie:
    # Zerowe zmniejszenie nic nie zmienia, a ujemne dołożyłoby przychód zamiast go zmniejszyć.
    if d.zmniejszenie <= 0:
        raise _kwota_niedodatnia("zmniejszenie", PODSTAWY)
    _sprawdz_przychody(d, PODSTAWY)
    zmniejszenie = r.dana("zmniejszenie", "Kwota zmniejszenia", d.zmniejszenie, Jednostka.ZL)
    przychod_punktu = r.dana("przychod_punktu", "Przychód z tej samej stawki", d.przychod_punktu, Jednostka.ZL)
    przychod_innych = r.dana(
        "przychod_innych_punktow", "Przychód z innych stawek", d.przychod_innych_punktow, Jednostka.ZL
    )
    if r.porownaj(
        "miesci_sie_w_punkcie",
        "Zmniejszenie mieści się w przychodzie z tej stawki",
        zmniejszenie,
        Relacja.NIE_WIEKSZE,
        przychod_punktu,
        PODSTAWY,
    ):
        # Cała kwota mieści się w tej stawce, więc reszty nie ma i nie trzeba wskazywać innej stawki.
        z_punktu = r.suma("z_punktu", "Odjęte od tej samej stawki", zmniejszenie, przepisy=PODSTAWY)
        z_punktu_reszty = r.zero("z_punktu_reszty", "Odjęte od wskazanej stawki", "Nie ma reszty.", PODSTAWY)
        do_przeniesienia = r.zero("do_przeniesienia", "Przechodzi na następny okres", "Nie ma reszty.", PODSTAWY)
        return r.wynik(z_punktu, z_punktu_reszty, do_przeniesienia)
    z_punktu = r.mniejsza("z_punktu", "Odjęte od tej samej stawki", zmniejszenie, przychod_punktu, przepisy=PODSTAWY)
    reszta = r.roznica("reszta", "Reszta", zmniejszenie, z_punktu, przepisy=PODSTAWY)
    zero = r.zero("zero", "Zero", "Brak przychodu do porównania.", PODSTAWY)
    if not r.porownaj(
        "sa_inne_przychody", "Są przychody z innych stawek", przychod_innych, Relacja.WIEKSZE, zero, PODSTAWY
    ):
        # Bez innych przychodów reszta nie ma z czego się odjąć, więc przechodzi na kolejny okres.
        z_punktu_reszty = r.zero(
            "z_punktu_reszty", "Odjęte od wskazanej stawki", "Brak przychodów z innych stawek.", PODSTAWY
        )
        do_przeniesienia = r.suma("do_przeniesienia", "Przechodzi na następny okres", reszta, przepisy=PODSTAWY)
        return r.wynik(z_punktu, z_punktu_reszty, do_przeniesienia)
    # Gdy reszta obejmuje cały przychód z innych stawek, każda z nich spada do zera i nie ma czego wybierać.
    if r.porownaj(
        "reszta_obejmuje_inne", "Reszta obejmuje cały przychód z innych stawek", reszta, Relacja.NIE_MNIEJSZE,
        przychod_innych, PODSTAWY,
    ):
        z_punktu_reszty = r.suma("z_punktu_reszty", "Odjęte od innych stawek", przychod_innych, przepisy=PODSTAWY)
        do_przeniesienia = r.roznica(
            "do_przeniesienia", "Przechodzi na następny okres", reszta, z_punktu_reszty, przepisy=PODSTAWY
        )
        return r.wynik(z_punktu, z_punktu_reszty, do_przeniesienia)
    # Przepis nie mówi, od której stawki odjąć resztę, więc bez wskazanego punktu nie liczymy po cichu.
    if d.przychod_punktu_reszty is None:
        raise Odmowa(
            "ryczalt.zmniejszenie_inna_stawka",
            "Zmniejszenie jest większe niż przychód z tej stawki, a przepis nie wskazuje, od której stawki odjąć resztę.",
            "Wycofaj zmniejszenie i zapisz je ze wskazaną stawką dla reszty.",
            pole="przychod_punktu_reszty",
            przepisy=PODSTAWY,
        )
    przychod_reszty = r.dana(
        "przychod_punktu_reszty", "Przychód ze wskazanej stawki", d.przychod_punktu_reszty, Jednostka.ZL
    )
    # Reszta przechodzi na kolejny okres dopiero wtedy, gdy zabraknie przychodu ze wszystkich stawek (art. 6 ust. 1e).
    if not r.porownaj(
        "stawka_pokrywa_reszte", "Wskazana stawka pokrywa resztę", reszta, Relacja.NIE_WIEKSZE, przychod_reszty,
        PODSTAWY,
    ):
        raise Odmowa(
            "ryczalt.zmniejszenie_inna_stawka",
            "Wskazana stawka nie ma dość przychodu na resztę, a inne stawki jeszcze go mają.",
            "Wskaż stawkę z większym przychodem.",
            pole="przychod_punktu_reszty",
            przepisy=PODSTAWY,
        )
    z_punktu_reszty = r.suma("z_punktu_reszty", "Odjęte od innych stawek", reszta, przepisy=PODSTAWY)
    do_przeniesienia = r.zero("do_przeniesienia", "Przechodzi na następny okres", "Nie ma reszty.", PODSTAWY)
    return r.wynik(z_punktu, z_punktu_reszty, do_przeniesienia)


def _sprawdz_przychody(d: DaneZmniejszenia, przepisy: tuple[Podstawa, ...]) -> None:
    # Ujemny przychód nie ma sensu jako miejsce zmniejszenia, a odjęcie od niego dałoby wynik bez znaczenia.
    pola: list[tuple[str, Decimal]] = [
        ("przychod_punktu", d.przychod_punktu),
        ("przychod_innych_punktow", d.przychod_innych_punktow),
    ]
    if d.przychod_punktu_reszty is not None:
        pola.append(("przychod_punktu_reszty", d.przychod_punktu_reszty))
    for pole, wartosc in pola:
        if wartosc < 0:
            raise _kwota_ujemna(pole, przepisy)


def _kwota_niedodatnia(pole: str, przepisy: tuple[Podstawa, ...] = ()) -> Odmowa:
    return Odmowa(
        "ryczalt.kwota_niedodatnia",
        "Kwota musi być większa od zera.",
        "Popraw kwotę. Zwrot lub rabat zapisz jako zmniejszenie przychodu.",
        pole=pole,
        przepisy=przepisy,
    )


def _kwota_ujemna(pole: str, przepisy: tuple[Podstawa, ...] = ()) -> Odmowa:
    return Odmowa(
        "ryczalt.kwota_ujemna", "Ta kwota nie może być ujemna.", "Popraw kwotę.", pole=pole, przepisy=przepisy
    )


ZMNIEJSZENIE_PRZYCHODU = Wybor(
    klucz="ryczalt.zmniejszenie_przychodu",
    od=OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)), regula=zmniejszenie_przychodu, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(
                ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE),
                opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY, Opodatkowanie.U_WSPOLNIKOW),
            ),
            stan=Stan.NIE_DOTYCZY,
            kod=INNA_KSIEGA.kod,
            komunikat=INNA_KSIEGA.komunikat,
            co_dalej=INNA_KSIEGA.co_dalej,
            okno=Okno(OD, None),
            przepisy=(U_15_1,),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod=SPOLKA_ZOO.kod,
            komunikat=SPOLKA_ZOO.komunikat,
            co_dalej=SPOLKA_ZOO.co_dalej,
            okno=Okno(OD, None),
            przepisy=(U_6_1,),
        ),
    ),
)


# Rozporządzenie z 2021 r. obowiązuje do 31.12.2025, a z 2025 r. od 1.01.2026, więc obie wersje są w podstawach.
_PODSTAWY_WPISU: tuple[Podstawa, ...] = (S21_6, R_6, OP_12_5)
_PODSTAWY_RZETELNOSCI: tuple[Podstawa, ...] = (R_3_4_1, S21_11_3_1)


def termin_wpisu(r: Rachunek, d: DaneTerminuWpisu) -> Obliczenie:
    termin = r.termin("ryczalt.wpis_ewidencji", d.data_uzyskania)
    r.porownaj_dni(
        "w_terminie", "Wpis jest w terminie", d.data_wpisu, Relacja.NIE_WIEKSZE, termin.dzien, _PODSTAWY_WPISU
    )
    # Żadnej kwoty tu nie ma, więc wynik niesie tylko ustalenie o terminie.
    return r.wynik()


def rzetelnosc(r: Rachunek, d: DaneRzetelnosci) -> Obliczenie:
    if d.bledne_wpisy < 0:
        raise _kwota_ujemna("bledne_wpisy")
    bledne = r.dana("bledne_wpisy", "Błędne lub brakujące wpisy", d.bledne_wpisy, Jednostka.ZL)
    przychod = r.dana("przychod_ewidencji", "Przychód z ewidencji", d.przychod_ewidencji, Jednostka.ZL)
    # Tolerancja zależy od roku podatkowego, więc czyta się ją na koniec roku dnia liczenia.
    koniec = r.koniec_roku(
        "ryczalt.koniec_roku_podatkowego", "Koniec roku podatkowego", r.dzien, _PODSTAWY_RZETELNOSCI
    )
    tolerancja = r.przepis("ryczalt.tolerancja_ewidencji", koniec)
    granica = r.iloczyn("granica", "Dopuszczalna suma błędów", przychod, tolerancja, przepisy=_PODSTAWY_RZETELNOSCI)
    r.porownaj(
        "miesci_sie", "Błędy mieszczą się w granicy", bledne, Relacja.NIE_WIEKSZE, granica, _PODSTAWY_RZETELNOSCI
    )
    # Przekroczenie granicy nie przesądza nierzetelności, bo § 3 ust. 4 pkt 2 do 4 dają inne wyjścia.
    return r.wynik(granica)


def _brak_innej_ksiegi() -> Brak:
    # Wzór C: ewidencja ryczałtu nie dotyczy firmy prowadzącej KPiR ani księgi rachunkowej.
    return Brak(
        gdy=Gdy(ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE)),
        stan=Stan.NIE_DOTYCZY,
        kod=INNA_KSIEGA.kod,
        komunikat=INNA_KSIEGA.komunikat,
        co_dalej=INNA_KSIEGA.co_dalej,
        okno=Okno(OD, None),
    )


TERMIN_WPISU = Wybor[DaneTerminuWpisu](
    klucz="ryczalt.termin_wpisu",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)), regula=termin_wpisu, okno=Okno(OD, None)),
        _brak_innej_ksiegi(),
    ),
)

RZETELNOSC = Wybor[DaneRzetelnosci](
    klucz="ryczalt.rzetelnosc",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)), regula=rzetelnosc, okno=Okno(OD, None)),
        _brak_innej_ksiegi(),
    ),
)
