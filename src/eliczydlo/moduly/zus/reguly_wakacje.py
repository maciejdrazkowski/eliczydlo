"""Reguła wakacji składkowych: zwolnienie z E, R i W za jeden pełny miesiąc (art. 17a SUS)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.zus.dane_wakacje import DaneWakacji
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

OD_WAKACJI = date(2025, 2, 7)

PODSTAWA_17A_1_PKT_1 = Podstawa(eli="DU/1998/887", jednostka="art. 17a ust. 1 pkt 1")
PODSTAWA_17A_1_PKT_2 = Podstawa(eli="DU/1998/887", jednostka="art. 17a ust. 1 pkt 2")
PODSTAWA_17A_1_PKT_3 = Podstawa(eli="DU/1998/887", jednostka="art. 17a ust. 1 pkt 3")
PODSTAWA_17A_3 = Podstawa(eli="DU/1998/887", jednostka="art. 17a ust. 3")
PODSTAWA_17B_2 = Podstawa(eli="DU/1998/887", jednostka="art. 17b ust. 2")
PODSTAWA_36D_1 = Podstawa(eli="DU/1998/887", jednostka="art. 36d ust. 1")

KODY_ODMOW: tuple[str, ...] = (
    "zus.wakacje_termin_wniosku",
    "zus.wakacje_bez_skladek",
    "zus.wakacje_za_duzo_osob",
    "zus.wakacje_przychod",
    "zus.wakacje_brak_odpowiedzi",
    "zus.wakacje_byly_pracodawca",
    "zus.wakacje_bez_ubezpieczenia",
    "zus.wakacje_wykorzystane",
    "zus.wakacje_brak_limitu_pomocy",
    "zus.wakacje_limit_pomocy",
)


def wakacje_skladkowe(r: Rachunek, d: DaneWakacji) -> Obliczenie:
    _sprawdz_termin(r, d)
    if not d.skladki_nalezne_w_miesiacu:
        raise Odmowa(
            "zus.wakacje_bez_skladek",
            "W tym miesiącu nie ma obowiązkowych składek społecznych.",
            "Wybierz miesiąc z pełnymi składkami.",
            pole="miesiac",
        )
    _sprawdz_ubezpieczonych(r, d)
    limit_zl = _sprawdz_przychod(r, d)
    _sprawdz_pracodawce(d)
    if not d.podlegal_w_poprzednim:
        raise Odmowa(
            "zus.wakacje_bez_ubezpieczenia",
            "W miesiącu przed wnioskiem nie było ubezpieczeń z działalności.",
            "Złóż wniosek po pełnym miesiącu ubezpieczenia.",
        )
    if d.wykorzystane_w_roku:
        raise Odmowa(
            "zus.wakacje_wykorzystane",
            "Zwolnienie na ten rok jest już wykorzystane.",
            "Wybierz miesiąc w innym roku.",
            pole="miesiac",
        )
    return _zwolnienie_skladek(r, d, limit_zl)


def _sprawdz_termin(r: Rachunek, d: DaneWakacji) -> None:
    # Wniosek składa się w miesiącu poprzedzającym miesiąc zwolnienia (art. 36d ust. 1).
    koniec_poprzedniego = d.miesiac.od - timedelta(days=1)
    poczatek_poprzedniego = date(koniec_poprzedniego.year, koniec_poprzedniego.month, 1)
    od_ok = r.porownaj_dni(
        "zus.wakacje_termin_od", "Wniosek nie przed początkiem miesiąca poprzedzającego",
        poczatek_poprzedniego, Relacja.NIE_WIEKSZE, d.zlozono, przepisy=(PODSTAWA_36D_1,),
    )
    do_ok = r.porownaj_dni(
        "zus.wakacje_termin_do", "Wniosek nie po końcu miesiąca poprzedzającego",
        d.zlozono, Relacja.NIE_WIEKSZE, koniec_poprzedniego, przepisy=(PODSTAWA_36D_1,),
    )
    if not (od_ok and do_ok):
        raise Odmowa(
            "zus.wakacje_termin_wniosku",
            "Wniosek składa się w miesiącu poprzedzającym miesiąc zwolnienia.",
            "Wybierz miesiąc następny po dniu złożenia.",
            pole="zlozono",
        )


def _sprawdz_ubezpieczonych(r: Rachunek, d: DaneWakacji) -> None:
    limit = r.przepis("zus.wakacje_limit_osob")
    ubezpieczeni = r.dana(
        "ubezpieczeni", "Zgłoszeni ubezpieczeni w miesiącu przed wnioskiem",
        Decimal(d.ubezpieczeni), Jednostka.SZTUKI,
    )
    if not r.porownaj(
        "zus.wakacje_za_duzo_osob", "Liczba ubezpieczonych nie wyższa niż limit",
        ubezpieczeni, Relacja.NIE_WIEKSZE, limit, przepisy=(PODSTAWA_17A_1_PKT_1,),
    ):
        raise Odmowa(
            "zus.wakacje_za_duzo_osob",
            "W poprzednim miesiącu zgłoszonych było więcej niż 10 osób.",
            "Złóż wniosek po miesiącu, w którym było najwyżej 10 osób.",
        )


def _sprawdz_przychod(r: Rachunek, d: DaneWakacji) -> Kwota:
    # Wystarcza jeden dodatni przychód w granicy limitu. Dwa zera też się mieszczą.
    limit_eur = r.przepis("zus.wakacje_limit_przychodu")
    kurs = r.dana("kurs_euro", "Kurs euro NBP z końca roku przed wnioskiem", d.kurs_euro, Jednostka.ZL_ZA_EUR)
    limit_zl = r.przelicz(
        "limit_przychodu_zl", "Limit przychodu w złotych", limit_eur, kurs, przepisy=(PODSTAWA_17A_1_PKT_2,),
    )
    dodatnie = [przychod for przychod in (d.przychod_rok_1, d.przychod_rok_2) if przychod > 0]
    if dodatnie:
        najmniejszy = r.dana(
            "przychod_najmniejszy_dodatni", "Najmniejszy dodatni przychód z działalności",
            min(dodatnie), Jednostka.ZL,
        )
        if not r.porownaj(
            "zus.wakacje_przychod", "Przychód nie wyższy niż limit", najmniejszy,
            Relacja.NIE_WIEKSZE, limit_zl, przepisy=(PODSTAWA_17A_1_PKT_2,),
        ):
            raise Odmowa(
                "zus.wakacje_przychod",
                "Przychód w obu latach nie spełnia warunku 2 mln euro.",
                "Sprawdź przychody i kurs euro.",
                pole="przychod_rok_1",
            )
    return limit_zl


def _sprawdz_pracodawce(d: DaneWakacji) -> None:
    if d.dla_bylego_pracodawcy is None:
        raise Odmowa(
            "zus.wakacje_brak_odpowiedzi",
            "Nie podano, czy działalność była wykonywana dla byłego pracodawcy.",
            "Odpowiedz tak albo nie.",
            pole="dla_bylego_pracodawcy",
        )
    if d.dla_bylego_pracodawcy:
        raise Odmowa(
            "zus.wakacje_byly_pracodawca",
            "Zwolnienie nie przysługuje przy pracy dla byłego pracodawcy.",
            "Zapłać składki za ten miesiąc.",
            pole="dla_bylego_pracodawcy",
        )


def _zwolnienie_skladek(r: Rachunek, d: DaneWakacji, limit_zl: Kwota) -> Obliczenie:
    if d.de_minimis_wolne is None:
        raise Odmowa(
            "zus.wakacje_brak_limitu_pomocy",
            "Nie podano wolnego limitu pomocy de minimis.",
            "Wpisz wolny limit w złotych.",
            pole="de_minimis_wolne",
        )
    skladki = r.dana("skladki", "Składki za miesiąc objęte zwolnieniem", d.skladki, Jednostka.ZL)
    limit = r.dana("de_minimis_wolne", "Wolny limit pomocy de minimis", d.de_minimis_wolne, Jednostka.ZL)
    if not r.porownaj(
        "zus.wakacje_limit_pomocy", "Składki nie wyższe niż wolny limit", skladki,
        Relacja.NIE_WIEKSZE, limit, przepisy=(PODSTAWA_17B_2,),
    ):
        raise Odmowa(
            "zus.wakacje_limit_pomocy",
            "Wolny limit pomocy jest niższy niż składki za ten miesiąc.",
            "Wybierz miesiąc, w którym limit wystarczy.",
            pole="de_minimis_wolne",
        )
    zwolnione = r.suma("zwolnione_skladki", "Składki zwolnione z E, R i W", skladki, przepisy=(PODSTAWA_17A_1_PKT_1,))
    # Chorobowe zwalnia się tylko przy obu miesiącach z chorobowym (art. 17a ust. 3).
    r.ustal(
        "chorobowe_zwolnione", "Chorobowe zwolnione",
        d.chorobowe_w_poprzednim and d.chorobowe_w_miesiacu_wniosku,
        "Chorobowe zwolnione tylko wtedy, gdy oba miesiące mają chorobowe.",
        (PODSTAWA_17A_3,),
    )
    return r.wynik(zwolnione, limit_zl)


WYBOR_WAKACJE: Wybor[DaneWakacji] = Wybor(
    klucz="zus.wakacje_skladkowe",
    od=OD_WAKACJI,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), wakacje_skladkowe, Okno(od=OD_WAKACJI, do=None)),
        Brak(
            Gdy(forma=(Forma.SPOLKA_ZOO,)),
            Stan.NIE_DOTYCZY,
            "zus.wakacje_nie_dla_wspolnika",
            "Wakacje składkowe przysługują tylko z działalności gospodarczej, a nie ze wspólnictwa w spółce z o.o.",
            "Zapłać składki za ten miesiąc.",
            Okno(od=OD_WAKACJI, do=None),
            (PODSTAWA_17A_1_PKT_3,),
        ),
    ),
)
