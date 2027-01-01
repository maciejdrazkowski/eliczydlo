"""Prawo do ryczałtu: czy ryczałt przysługuje w roku wyboru i czy przychody z poprzedniego roku mieszczą się w limicie.

Limit z art. 6 ust. 4 ustawy o ryczałcie jest w euro, a przelicza się go kursem z pierwszego dnia roboczego października
roku poprzedzającego rok podatkowy. Kurs i jego dzień podaje wołający, więc reguła nie czyta bazy kursów.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ryczalt.dane_prawo import DanePrawa
from eliczydlo.moduly.ryczalt.podstawy import (
    BRAK_KURSU,
    SPOLKA_ZOO,
    U_4_2,
    U_6_4_1A,
    U_6_4_1B,
    U_6_4_2,
    U_6_5,
    U_6_6,
    U_7_1,
    U_8_1_1,
    U_WSPOLNIKA,
)
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

OD = date(2024, 4, 11)


def _z_opisu(opis: OpisOdmowy, pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    # Wspólny opis odmowy nie niesie pola formularza, a ta odmowa wskazuje konkretne pole.
    return Odmowa(opis.kod, opis.komunikat, opis.co_dalej, pole=pole, przepisy=przepisy)


def _podane(*kwoty: Kwota | None) -> tuple[Kwota, ...]:
    return tuple(kwota for kwota in kwoty if kwota is not None)


def prawo_do_ryczaltu(r: Rachunek, d: DanePrawa) -> Obliczenie:
    # Karta podatkowa wyklucza ryczałt niezależnie od przychodów, więc sprawdza się ją jako pierwszą.
    if d.karta_teraz:
        r.ustal(
            "przysluguje",
            "Ryczałt przysługuje",
            False,
            "Podatnik płaci podatek w formie karty podatkowej, więc ryczałt nie przysługuje.",
            (U_8_1_1,),
        )
        return r.wynik()
    if d.rozpoczyna:
        if d.pierwszy_przychod is None:
            raise Odmowa(
                "ryczalt.brak_pierwszego_przychodu",
                "Brakuje dnia pierwszego przychodu.",
                "Podaj ten dzień.",
                pole="pierwszy_przychod",
                przepisy=(U_7_1,),
            )
        # Przy rozpoczęciu działalności limit nie obowiązuje, więc nie ma z czym porównywać przychodów.
        r.ustal(
            "bez_limitu",
            "Limit nie obowiązuje",
            True,
            "Przy rozpoczęciu działalności limit przychodu nie obowiązuje.",
            (U_6_4_2,),
        )
        r.ustal(
            "przysluguje",
            "Ryczałt przysługuje",
            True,
            "Działalność rozpoczęta w roku wyboru, więc ryczałt przysługuje.",
            (U_6_4_2,),
        )
        r.ustal(
            "ryczalt_od",
            "Ryczałt od dnia",
            d.pierwszy_przychod,
            "Ryczałt stosuje się od dnia uzyskania pierwszego przychodu.",
            (U_7_1,),
        )
        return r.wynik()

    if d.przychod_samodzielny is None and d.przychod_spolki is None:
        raise Odmowa(
            "ryczalt.brak_przychodu_roku",
            "Brakuje przychodu z poprzedniego roku.",
            "Podaj przychód z działalności samodzielnej albo spółki.",
            pole="przychod_samodzielny",
            przepisy=(U_6_4_1A, U_6_4_1B),
        )
    if d.kurs is None or d.dzien_kursu is None:
        raise _z_opisu(BRAK_KURSU, "kurs", (U_4_2,))

    # Dzień kursu wynika z art. 4 ust. 2, więc kurs z innego dnia nie nadaje się do limitu.
    t = r.termin("ryczalt.dzien_kursu_limitu", d.poczatek_roku)
    if d.dzien_kursu != t.dzien:
        raise Odmowa(
            "ryczalt.kurs_z_innego_dnia",
            "Kurs euro jest z innego dnia, niż wymaga ustawa.",
            "Podaj kurs z dnia wskazanego obok pola.",
            pole="dzien_kursu",
            przepisy=(U_4_2,),
        )

    samodzielny = (
        None
        if d.przychod_samodzielny is None
        else r.dana("przychod_samodzielny", "Przychód działalności samodzielnej", d.przychod_samodzielny, Jednostka.ZL)
    )
    spolki = (
        None
        if d.przychod_spolki is None
        else r.dana("przychod_spolki", "Przychód spółki", d.przychod_spolki, Jednostka.ZL)
    )
    limit_eur = r.przepis("ryczalt.limit_przychodu_eur")
    kurs = r.dana("kurs", "Kurs euro", d.kurs, Jednostka.ZL_ZA_EUR)
    # Limit liczy się bez zaokrąglenia, bo przepis nie nakazuje zaokrąglać kwoty w złotych.
    limit = r.przelicz("limit", "Limit w złotych", limit_eur, kurs, (U_6_4_1A, U_4_2))

    if d.karta_rok_wczesniej:
        # Przy karcie w roku poprzednim przychody sumuje się do jednego limitu, bo tak stanowi art. 6 ust. 6.
        razem = r.suma("razem", "Przychód razem", *_podane(samodzielny, spolki), przepisy=(U_6_6,))
        r.porownaj("przysluguje", "Ryczałt przysługuje", razem, Relacja.NIE_WIEKSZE, limit, (U_6_6,))
        return r.wynik(limit)

    # Działalność samodzielna i spółka mają osobne prawo, więc każda porównuje się z limitem osobno (art. 6 ust. 5).
    if samodzielny is not None:
        r.porownaj(
            "samodzielnie_miesci_sie",
            "Działalność samodzielna mieści się w limicie",
            samodzielny,
            Relacja.NIE_WIEKSZE,
            limit,
            (U_6_4_1A, U_6_5),
        )
    if spolki is not None:
        r.porownaj(
            "spolka_miesci_sie",
            "Spółka mieści się w limicie",
            spolki,
            Relacja.NIE_WIEKSZE,
            limit,
            (U_6_4_1B, U_6_5),
        )
    return r.wynik(limit)


PRAWO_DO_RYCZALTU = Wybor(
    klucz="ryczalt.prawo_do_ryczaltu",
    od=OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=(
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT, Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            regula=prawo_do_ryczaltu,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            stan=Stan.NIE_DOTYCZY,
            kod=U_WSPOLNIKA.kod,
            komunikat=U_WSPOLNIKA.komunikat,
            co_dalej=U_WSPOLNIKA.co_dalej,
            okno=Okno(OD, None),
            przepisy=U_WSPOLNIKA.przepisy,
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod=SPOLKA_ZOO.kod,
            komunikat=SPOLKA_ZOO.komunikat,
            co_dalej=SPOLKA_ZOO.co_dalej,
            okno=Okno(OD, None),
            przepisy=SPOLKA_ZOO.przepisy,
        ),
    ),
)
