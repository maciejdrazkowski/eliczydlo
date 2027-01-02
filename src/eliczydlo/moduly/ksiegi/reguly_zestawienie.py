"""Reguła uzgodnienia ksiąg: dziennik i zestawienie zgadzają się po stronach, saldo otwarcia jest zbilansowane,
numeracja dekretów jest ciągła i nie ma roboczych dekretów. Reguła nie odmawia, tylko ustala wynik."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi.dane_zestawienie import DaneUzgodnienia
from eliczydlo.moduly.ksiegi.podstawy import ROK, UOR_13_5, UOR_14_1, UOR_14_2, UOR_18_1_3, UOR_24_3
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Ta sama data co początek danych ksiąg w pozostałych regułach modułu.
OD = date(2022, 11, 2)


def uzgodnienie(r: Rachunek, d: DaneUzgodnienia) -> Obliczenie:
    dziennik_wn = r.porownaj(
        "dziennik_zgodny_wn",
        "Dziennik i zestawienie zgadzają się po stronie Wn",
        r.dana("dziennik_wn", "Narastająco Wn w dzienniku", d.dziennik_wn, Jednostka.ZL),
        Relacja.ROWNE,
        r.dana("zestawienie_wn", "Narastająco Wn w zestawieniu", d.zestawienie_wn, Jednostka.ZL),
        (UOR_14_1,),
    )
    dziennik_ma = r.porownaj(
        "dziennik_zgodny_ma",
        "Dziennik i zestawienie zgadzają się po stronie Ma",
        r.dana("dziennik_ma", "Narastająco Ma w dzienniku", d.dziennik_ma, Jednostka.ZL),
        Relacja.ROWNE,
        r.dana("zestawienie_ma", "Narastająco Ma w zestawieniu", d.zestawienie_ma, Jednostka.ZL),
        (UOR_14_1,),
    )
    bo = r.porownaj(
        "bo_zgodne",
        "Saldo otwarcia: Wn równa się Ma",
        r.dana("bo_wn", "Saldo otwarcia Wn", d.bo_wn, Jednostka.ZL),
        Relacja.ROWNE,
        r.dana("bo_ma", "Saldo otwarcia Ma", d.bo_ma, Jednostka.ZL),
        (UOR_18_1_3,),
    )
    obroty = r.porownaj(
        "obroty_zgodne",
        "Obroty narastająco: Wn równa się Ma",
        r.dana("obroty_wn", "Narastająco Wn w zestawieniu", d.zestawienie_wn, Jednostka.ZL),
        Relacja.ROWNE,
        r.dana("obroty_ma", "Narastająco Ma w zestawieniu", d.zestawienie_ma, Jednostka.ZL),
        (UOR_18_1_3,),
    )
    salda = r.porownaj(
        "salda_zgodne",
        "Salda na koniec okresu: Wn równa się Ma",
        r.dana("saldo_wn_kwota", "Saldo końcowe Wn", d.saldo_wn, Jednostka.ZL),
        Relacja.ROWNE,
        r.dana("saldo_ma_kwota", "Saldo końcowe Ma", d.saldo_ma, Jednostka.ZL),
        (UOR_18_1_3,),
    )
    numeracja = r.porownaj(
        "numeracja_ciagla",
        "Dekrety i zwolnione numery dają najwyższy numer",
        r.suma(
            "dekrety_z_lukami",
            "Dekrety razem z numerami zwolnionymi przez robocze",
            r.dana("dekretow", "Zatwierdzone dekrety roku", _dziesietna(d.dekretow), Jednostka.SZTUKI),
            r.dana("luki_przeniesione", "Numery zwolnione przez robocze", _dziesietna(d.luki_przeniesione), Jednostka.SZTUKI),
            jednostka=Jednostka.SZTUKI,
        ),
        Relacja.ROWNE,
        r.dana("najwyzszy_numer", "Najwyższy numer dekretu", _dziesietna(d.najwyzszy_numer), Jednostka.SZTUKI),
        (UOR_14_2,),
    )
    bez_roboczych = r.porownaj(
        "bez_roboczych",
        "W roku nie ma roboczych dekretów",
        r.dana("roboczych", "Dekrety robocze", _dziesietna(d.roboczych), Jednostka.SZTUKI),
        Relacja.ROWNE,
        r.dana("zero_roboczych", "Oczekiwana liczba roboczych", _dziesietna(0), Jednostka.SZTUKI),
        (UOR_24_3,),
    )
    bezbledne = dziennik_wn and dziennik_ma and bo and obroty and salda and numeracja and bez_roboczych
    r.ustal(
        "bezbledne",
        "Księgi są bez błędów",
        bezbledne,
        "Wszystkie uzgodnienia są zgodne i nie ma roboczych dekretów.",
        (UOR_13_5, UOR_24_3),
    )
    return r.wynik()


def _dziesietna(liczba: int) -> Decimal:
    return Decimal(liczba)


WYBOR_UZGODNIENIE = Wybor[DaneUzgodnienia](
    klucz="ksiegi.uzgodnienie",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)), regula=uzgodnienie, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(ksiega=(Ksiega.KPIR, Ksiega.EWIDENCJA_RYCZALTU)),
            stan=Stan.NIE_DOTYCZY,
            kod="ksiegi.nie_prowadzi_ksiag",
            komunikat="Firma nie prowadzi ksiąg rachunkowych w tym dniu.",
            co_dalej="Jeżeli firma przeszła na księgi rachunkowe, zmień rodzaj księgi w danych firmy.",
            okno=Okno(OD, None),
            przepisy=(ROK,),
        ),
    ),
)
