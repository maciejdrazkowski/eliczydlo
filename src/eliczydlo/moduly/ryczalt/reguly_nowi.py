"""Zwolnienie nowych podatników ryczałtu (art. 21 ust. 6 do 12 ustawy o ryczałcie) i jego spłata w pięciu latach.

Reguła nic nie zapisuje i nie czyta bazy. Dane wchodzą jako `DaneNowych` albo `DaneSplaty`, a przepisy czyta przez `Rachunek`.
Każdy warunek ma własne ustalenie, a `prawo` składa je wszystkie razem.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane_nowi import DaneNowych, DaneSplaty
from eliczydlo.moduly.ryczalt.dane_ustalenia import SposobWplat
from eliczydlo.moduly.ryczalt.podstawy import (
    BRAK_KURSU,
    OP_12_5,
    OP_63_1,
    RYCZ_21_6,
    RYCZ_21_6_1,
    RYCZ_21_7,
    RYCZ_21_8_1,
    RYCZ_21_8_2,
    RYCZ_21_8_3,
    RYCZ_21_8_4,
    RYCZ_21_9,
    RYCZ_21_10,
    RYCZ_21_12,
    RYCZ_21_13,
)
from eliczydlo.moduly.ryczalt.reguly_wspolne import OD, formy_ryczaltu
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

KODY_ODMOW: tuple[str, ...] = ("ryczalt.nowi_brak_odpowiedzi", "ryczalt.nowi_utrata")

_POWOD_BRAK_MIESIECY = "Nie ma miesięcy przed rokiem, więc średnia wynosi zero."
_POWOD_BRAK_MAJATKU = "Nie ma rzeczy udostępnionych nieodpłatnie."


def zwolnienie_nowych(r: Rachunek, d: DaneNowych) -> Obliczenie:
    # Brak odpowiedzi zatrzymuje wynik, bo bez niej nie da się ustalić warunku.
    pierwszy_raz = d.pierwszy_raz
    if pierwszy_raz is None:
        raise _brak_odpowiedzi("pierwszy_raz", (RYCZ_21_7,))
    maly = d.maly_przedsiebiorca
    if maly is None:
        raise _brak_odpowiedzi("maly_przedsiebiorca", (RYCZ_21_8_2,))
    kurs_przychodu = d.kurs_przychodu
    if kurs_przychodu is None:
        raise _brak_kursu("kurs_przychodu", (RYCZ_21_8_1,))
    kurs_majatku = d.kurs_majatku
    if d.majatek != 0 and kurs_majatku is None:
        raise _brak_kursu("kurs_majatku", (RYCZ_21_8_3,))

    rok = d.rok.od.year
    miesiace = _miesiace_rozpoczete(d.rozpoczecie, rok)

    # Ustęp 6 pkt 1 i 2: rok zwolnienia zależy od pełnych miesięcy roku rozpoczęcia.
    dosc_pelnych = _dosc_pelnych_miesiecy(r, d)
    rok_zwolnienia = d.rozpoczecie.year + (1 if dosc_pelnych else 2)
    r.ustal(
        "rok_zwolnienia",
        "Rok korzystania ze zwolnienia",
        str(rok_zwolnienia),
        "Rok następny po roku rozpoczęcia, gdy działalność trwała 10 pełnych miesięcy, w innym razie dwa lata później.",
        (RYCZ_21_6,),
    )
    w_roku = rok == rok_zwolnienia
    r.ustal(
        "w_roku_zwolnienia",
        "Rok podatkowy jest rokiem zwolnienia",
        w_roku,
        "Zwolnienie przysługuje tylko w roku, który wynika z pełnych miesięcy.",
        (RYCZ_21_6,),
    )

    srednia = _srednia_eur(r, d.przychod, miesiace, kurs_przychodu)
    min_przychod = r.przepis("ryczalt.nowi_przychod_eur", jako="min_przychod")
    przychod_dosc = r.porownaj(
        "przychod_dosc",
        "Średniomiesięczny przychód co najmniej 1000 euro",
        srednia,
        Relacja.NIE_MNIEJSZE,
        min_przychod,
        (RYCZ_21_8_1,),
    )

    zatrudnienie = _zatrudnienie_dosc(r, d.etaty)
    majatek_ponizej = _majatek_ponizej(r, d.majatek, kurs_majatku)
    w_terminie = _oswiadczenie_w_terminie(r, d.dzien_oswiadczenia, rok)

    miesieczny = d.sposob is SposobWplat.MIESIECZNE
    r.ustal(
        "miesieczny",
        "Wpłaty ryczałtu miesięczne",
        miesieczny,
        "Zwolnienie zwalnia z obowiązków z ust. 1, więc przy sposobie kwartalnym nie przysługuje.",
        (RYCZ_21_6,),
    )
    r.ustal(
        "pierwszy_raz",
        "Podatnik i małżonek nie prowadzili działalności przez 3 lata",
        pierwszy_raz,
        "Odpowiedź o pierwszym rozpoczęciu działalności.",
        (RYCZ_21_7,),
    )
    r.ustal(
        "maly_przedsiebiorca",
        "Mały przedsiębiorca od rozpoczęcia do 1 stycznia roku",
        maly,
        "Odpowiedź o statusie małego przedsiębiorcy.",
        (RYCZ_21_8_2,),
    )

    # Pełne miesiące wyznaczyły już rok zwolnienia, więc tu wchodzi tylko to, czy rok podatkowy jest tym rokiem.
    prawo = (
        w_roku
        and przychod_dosc
        and zatrudnienie
        and maly
        and majatek_ponizej
        and w_terminie
        and miesieczny
        and pierwszy_raz
    )
    r.ustal(
        "prawo",
        "Prawo do zwolnienia nowych podatników",
        prawo,
        "Prawo przysługuje, gdy spełnione są wszystkie warunki.",
        (RYCZ_21_6,),
    )
    return r.wynik()


def splata_zwolnienia(r: Rachunek, d: DaneSplaty) -> Obliczenie:
    # Utrata prawa zatrzymuje spłatę, bo wtedy podatnik płaci cały ryczałt na zasadach ustępu 13.
    if d.utrata:
        raise Odmowa(
            "ryczalt.nowi_utrata",
            "Prawo do zwolnienia zostało utracone.",
            "Zapłać cały ryczałt z odsetkami według art. 21 ust. 13; policz go z doradcą.",
            pole="utrata",
            przepisy=(RYCZ_21_13,),
        )
    rok = d.rok.od.year
    pierwszy = d.rok_zwolnienia + 1
    ostatni = d.rok_zwolnienia + 5
    w_latach = pierwszy <= rok <= ostatni
    r.ustal(
        "w_latach_splaty",
        "Rok mieści się w pięciu latach po roku zwolnienia",
        w_latach,
        f"Spłata obowiązuje w latach od {pierwszy} do {ostatni}.",
        (RYCZ_21_10,),
    )
    if not w_latach:
        rata = r.zero("rata", "Rata spłaty", "Poza pięcioma latami po roku zwolnienia nie ma raty.", (RYCZ_21_10,))
        return r.wynik(rata)

    nalezny = r.dana("nalezny", "Należny ryczałt bez najmu", d.nalezny, Jednostka.ZL)
    procent = r.przepis("ryczalt.nowi_rata", jako="procent_raty")
    surowa = r.iloczyn("rata_surowa", "Należny razy udział raty", nalezny, procent, przepisy=(RYCZ_21_10,))
    rata = r.zaokraglij("rata", "Rata do pełnych złotych", surowa, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))
    return r.wynik(rata)


NOWI: Wybor[DaneNowych] = Wybor(
    klucz="ryczalt.nowi",
    od=OD,
    wiersze=formy_ryczaltu(zwolnienie_nowych),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

NOWI_SPLATA: Wybor[DaneSplaty] = Wybor(
    klucz="ryczalt.nowi_splata",
    od=OD,
    wiersze=formy_ryczaltu(splata_zwolnienia),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)


def _miesiace_rozpoczete(rozpoczecie: date, rok: int) -> int:
    # Liczy się każdy miesiąc, w którym działalność się zaczęła, od miesiąca startu do końca roku poprzedniego.
    return max(0, (rok - rozpoczecie.year) * 12 - (rozpoczecie.month - 1))


def _dosc_pelnych_miesiecy(r: Rachunek, d: DaneNowych) -> bool:
    # Start pierwszego dnia miesiąca daje jeden pełny miesiąc więcej, bo cały miesiąc startu jest pełny.
    start = d.rozpoczecie
    pelne = 13 - start.month if start.day == 1 else 12 - start.month
    pelne_kwota = r.dana("pelne_miesiace", "Pełne miesiące roku rozpoczęcia", Decimal(pelne), Jednostka.MIESIACE)
    min_miesiace = r.przepis("ryczalt.nowi_miesiace", jako="min_miesiace")
    return r.porownaj(
        "pelne_dosc",
        "Działalność trwała co najmniej 10 pełnych miesięcy",
        pelne_kwota,
        Relacja.NIE_MNIEJSZE,
        min_miesiace,
        (RYCZ_21_6_1,),
    )


def _srednia_eur(r: Rachunek, przychod: Decimal, miesiace: int, kurs: Decimal) -> Kwota:
    if miesiace == 0:
        return r.zero(
            "srednia_eur", "Średniomiesięczny przychód w euro", _POWOD_BRAK_MIESIECY, (RYCZ_21_8_1,),
            jednostka=Jednostka.EUR,
        )
    przychod_kwota = r.dana(
        "przychod", "Przychód od rozpoczęcia do końca roku poprzedniego", przychod, Jednostka.ZL,
    )
    liczba = r.dana("miesiace_rozpoczete", "Miesiące rozpoczęte od startu", Decimal(miesiace), Jednostka.MIESIACE)
    srednia_zl = r.iloraz("srednia_zl", "Średniomiesięczny przychód w złotych", przychod_kwota, liczba)
    kurs_kwota = r.dana(
        "kurs_przychodu", "Kurs euro z 31 grudnia roku przed rozpoczęciem", kurs, Jednostka.ZL_ZA_EUR,
    )
    return r.na_euro(
        "srednia_eur", "Średniomiesięczny przychód w euro", srednia_zl, kurs_kwota, (RYCZ_21_8_1,),
    )


def _zatrudnienie_dosc(r: Rachunek, etaty: tuple[Decimal, ...]) -> bool:
    min_etaty = r.przepis("ryczalt.nowi_etaty", jako="min_etaty")
    if not etaty:
        r.ustal(
            "zatrudnienie",
            "Zatrudnienie co najmniej 5 etatów w każdym miesiącu",
            False,
            "Brak danych o zatrudnieniu.",
            (RYCZ_21_8_2, RYCZ_21_12),
        )
        return False
    wyniki: list[bool] = []
    for numer, etat in enumerate(etaty, start=1):
        # Ustęp 12 pomija liczby po przecinku, a wartość poniżej jedności liczy się jako jeden.
        obciety = max(Decimal(int(etat)), Decimal(1))
        kwota = r.dana(f"etaty.{numer}", f"Etaty w miesiącu {numer} po obcięciu", obciety, Jednostka.SZTUKI)
        wyniki.append(
            r.porownaj(
                f"etaty_dosc.{numer}",
                f"Miesiąc {numer} ma co najmniej 5 etatów",
                kwota,
                Relacja.NIE_MNIEJSZE,
                min_etaty,
                (RYCZ_21_8_2, RYCZ_21_12),
            )
        )
    wynik = all(wyniki)
    r.ustal(
        "zatrudnienie",
        "Zatrudnienie co najmniej 5 etatów w każdym miesiącu",
        wynik,
        "Każdy miesiąc po obcięciu ma co najmniej 5 etatów.",
        (RYCZ_21_8_2, RYCZ_21_12),
    )
    return wynik


def _majatek_ponizej(r: Rachunek, majatek: Decimal, kurs: Decimal | None) -> bool:
    zl = r.dana("majatek", "Wartość rzeczy udostępnionych nieodpłatnie", majatek, Jednostka.ZL)
    limit = r.przepis("ryczalt.nowi_majatek_eur", jako="limit_majatku")
    if majatek == 0:
        wartosc = r.zero(
            "majatek_eur", "Wartość majątku w euro", _POWOD_BRAK_MAJATKU, (RYCZ_21_8_3,), jednostka=Jednostka.EUR,
        )
    else:
        if kurs is None:
            # Brak kursu przy majątku zatrzymuje regułę wcześniej, więc tu tylko błąd programu.
            raise ValueError("Majątek bez kursu euro dochodzi do warunku, to błąd programu.")
        kurs_kwota = r.dana("kurs_majatku", "Kurs euro z 31 grudnia roku poprzedniego", kurs, Jednostka.ZL_ZA_EUR)
        wartosc = r.na_euro("majatek_eur", "Wartość majątku w euro", zl, kurs_kwota, (RYCZ_21_8_3,))
    # Równo 10 000 euro to znaczna wartość, więc zwolnienie się nie należy.
    return r.porownaj(
        "majatek_ponizej",
        "Wartość majątku poniżej 10 000 euro",
        wartosc,
        Relacja.MNIEJSZE,
        limit,
        (RYCZ_21_8_3, RYCZ_21_9),
    )


def _oswiadczenie_w_terminie(r: Rachunek, dzien: date | None, rok: int) -> bool:
    termin = r.termin("ryczalt.nowi_termin_oswiadczenia", date(rok, 1, 1))
    if dzien is None:
        r.ustal(
            "w_terminie",
            "Oświadczenie złożone w terminie",
            False,
            "Oświadczenie nie zostało złożone.",
            (RYCZ_21_8_4,),
        )
        return False
    return r.porownaj_dni(
        "w_terminie",
        "Oświadczenie złożone w terminie",
        dzien,
        Relacja.NIE_WIEKSZE,
        termin.dzien,
        (RYCZ_21_8_4, OP_12_5),
    )


def _brak_odpowiedzi(pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        "ryczalt.nowi_brak_odpowiedzi",
        "Brakuje odpowiedzi o warunkach zwolnienia.",
        "Uzupełnij zaznaczone pole.",
        pole=pole,
        przepisy=przepisy,
    )


def _brak_kursu(pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(BRAK_KURSU.kod, BRAK_KURSU.komunikat, BRAK_KURSU.co_dalej, pole=pole, przepisy=przepisy)
