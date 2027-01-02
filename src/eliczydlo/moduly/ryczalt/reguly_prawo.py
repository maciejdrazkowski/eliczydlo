"""Prawo do ryczałtu: czy ryczałt przysługuje w roku wyboru i czy przychody z poprzedniego roku mieszczą się w limicie.

Limit z art. 6 ust. 4 ustawy o ryczałcie jest w euro, a przelicza się go kursem z pierwszego dnia roboczego października
roku poprzedzającego rok podatkowy. Kurs i jego dzień podaje wołający, więc reguła nie czyta bazy kursów.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import assert_never

from eliczydlo.moduly.ryczalt.dane_prawo import DanePrawa, DaneUtraty, Przyczyna
from eliczydlo.moduly.ryczalt.podstawy import (
    BRAK_KURSU,
    INNA_FORMA,
    SPOLKA_ZOO,
    U_4_2,
    U_6_4_1A,
    U_6_1,
    U_6_4_1B,
    U_6_4_2,
    U_6_5,
    U_6_6,
    U_7_1,
    U_8_1_1,
    U_8_1_2,
    U_8_1_3_A,
    U_8_1_3_C,
    U_8_1_3_F,
    U_8_1_4,
    U_8_1_5,
    U_8_2,
    U_8_3,
    U_22_1,
    U_22_3,
    U_WSPOLNIKA,
    odmowa_brak_odpowiedzi,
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
        raise _z_opisu(BRAK_KURSU, "kurs" if d.kurs is None else "dzien_kursu", (U_4_2,))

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


def utrata_ryczaltu(r: Rachunek, d: DaneUtraty) -> Obliczenie:
    match d.przyczyna:
        case Przyczyna.KARTA:
            return _utrata(r, d.dzien, _poczatek_roku(d.dzien), (U_8_1_1,))
        case Przyczyna.ZWOLNIENIE_OKRESOWE:
            return _utrata(r, d.dzien, _poczatek_roku(d.dzien), (U_8_1_2,))
        case Przyczyna.APTEKA:
            return _po_roku_wczesniej(r, d, U_8_1_3_A)
        case Przyczyna.WARTOSCI_DEWIZOWE:
            return _po_roku_wczesniej(r, d, U_8_1_3_C)
        case Przyczyna.CZESCI_POJAZDOW:
            return _po_roku_wczesniej(r, d, U_8_1_3_F)
        case Przyczyna.AKCYZA:
            if d.tylko_energia_oze is None:
                raise replace(odmowa_brak_odpowiedzi("tylko_energia_oze"), przepisy=(U_8_1_4,))
            # Energia z odnawialnych źródeł jest wyjęta z zakazu, więc przy niej ryczałt przysługuje.
            if d.tylko_energia_oze:
                return _przysluguje(r, (U_8_1_4,))
            return _po_roku_wczesniej(r, d, U_8_1_4)
        case Przyczyna.MALZONEK:
            if d.malzonek_na_skali is None:
                raise replace(odmowa_brak_odpowiedzi("malzonek_na_skali"), przepisy=(U_8_1_5,))
            if d.malzonek_na_skali:
                return _utrata(r, d.dzien, d.dzien, (U_8_1_5,))
            return _przysluguje(r, (U_8_1_5,))
        case Przyczyna.PRACODAWCA:
            if d.czynnosci_ze_stosunku_pracy is None:
                raise replace(odmowa_brak_odpowiedzi("czynnosci_ze_stosunku_pracy"), przepisy=(U_8_2,))
            if d.czynnosci_ze_stosunku_pracy:
                return _utrata(r, d.dzien, d.dzien, (U_8_2,))
            return _przysluguje(r, (U_8_2,))
        case Przyczyna.NIESPELNIENIE_WARUNKOW_SPRZEDAZY:
            # Utrata dotyczy też działalności prowadzonej samodzielnie, bo art. 22 ust. 3 rozciąga ją na nią.
            return _utrata(r, d.dzien, d.dzien, (U_22_1, U_22_3))
        case _:
            assert_never(d.przyczyna)


def _utrata(r: Rachunek, dzien: date, od: date, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    r.ustal(
        "przysluguje",
        "Ryczałt nadal przysługuje",
        False,
        "Od tej przyczyny podatek liczy się na zasadach ogólnych, więc ryczałt przestaje przysługiwać.",
        przepisy,
    )
    r.ustal("ogolne_od", "Skala podatkowa od dnia", od, "Od tego dnia obowiązuje skala podatkowa.", przepisy)
    r.koniec_roku("ogolne_do", "Skala podatkowa do dnia", dzien, przepisy)
    return r.wynik()


def _przysluguje(r: Rachunek, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    r.ustal(
        "przysluguje",
        "Ryczałt nadal przysługuje",
        True,
        "Przyczyna utraty nie zachodzi, więc ryczałt przysługuje dalej.",
        przepisy,
    )
    return r.wynik()


def _po_roku_wczesniej(r: Rachunek, d: DaneUtraty, podstawa: Podstawa) -> Obliczenie:
    if d.byla_rok_wczesniej is None:
        raise replace(odmowa_brak_odpowiedzi("byla_rok_wczesniej"), przepisy=(podstawa, U_8_3))
    przepisy = (podstawa, U_8_3)
    # Przychód z tej przyczyny w roku poprzednim przesuwa utratę na 1 stycznia. Brak takiego przychodu daje utratę
    # od dnia przychodu, bo art. 8 ust. 3 liczy ją wtedy od tego dnia.
    if d.byla_rok_wczesniej:
        return _utrata(r, d.dzien, _poczatek_roku(d.dzien), przepisy)
    return _utrata(r, d.dzien, d.dzien, przepisy)


def _poczatek_roku(dzien: date) -> date:
    return date(dzien.year, 1, 1)


UTRATA_RYCZALTU = Wybor(
    klucz="ryczalt.utrata_ryczaltu",
    od=OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=(
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
            regula=utrata_ryczaltu,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            stan=Stan.NIE_DOTYCZY,
            kod=INNA_FORMA.kod,
            komunikat=INNA_FORMA.komunikat,
            co_dalej=INNA_FORMA.co_dalej,
            okno=Okno(OD, None),
            przepisy=(U_6_1,),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            stan=Stan.NIE_DOTYCZY,
            kod=U_WSPOLNIKA.kod,
            komunikat=U_WSPOLNIKA.komunikat,
            co_dalej=U_WSPOLNIKA.co_dalej,
            okno=Okno(OD, None),
            przepisy=(U_6_1,),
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
