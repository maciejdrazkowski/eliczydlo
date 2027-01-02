"""Reguły likwidacji i upadłości spółki z o.o.: termin podziału majątku, warunki podziału i wniosek o wykreślenie."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_likwidacja import DaneLikwidacji, DaneUpadlosci, PrzyczynaRozwiazania, StanUpadlosci
from eliczydlo.moduly.rdzen.podstawy import (
    KSH_270_2,
    KSH_270_2_1,
    KSH_270_3,
    KSH_274_2,
    KSH_275_2,
    KSH_279,
    KSH_286_1,
    KSH_289_1,
    KSH_289_2,
    OP_116B_1,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_po
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Przepisy o likwidacji czyta się z tekstów od 17.12.2024 (Ordynacja art. 116b § 1), a przepisy o upadłości od 5.12.2023 (KSH).
OD_LIKWIDACJI = date(2024, 12, 17)
OD_UPADLOSCI = date(2023, 12, 5)

# Zakończenia, po których spółka nie ulega rozwiązaniu (art. 289 § 2 KSH).
_STANY_WYJATKU_289_2 = frozenset(
    {StanUpadlosci.ZASPOKOJENIE_WSZYSTKICH, StanUpadlosci.UKLAD, StanUpadlosci.UCHYLONA_ALBO_UMORZONA}
)

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.likwidacja_tylko_spolka",
    "rdzen.upadlosc_tylko_spolka",
    "rdzen.likwidacja_brak_wzorca",
    "rdzen.likwidacja_forma_uchwaly",
    "rdzen.likwidacja_ogloszenie_za_wczesne",
    "rdzen.likwidacja_brak_odpowiedzi_dlugi",
)


def likwidacja(r: Rachunek, d: DaneLikwidacji) -> Obliczenie:
    if d.przyczyna is PrzyczynaRozwiazania.UCHWALA_ELEKTRONICZNA:
        _sprawdz_uchwale_elektroniczna(d.umowa_z_wzorca)
    r.ustal(
        "oznaczenie_firmy", "Dopisek do nazwy firmy", "w likwidacji",
        "Firma w likwidacji dostaje dopisek do nazwy.", (KSH_274_2,),
    )
    # Odpowiedzialność dotyczy likwidatorów powołanych przez wspólników, nie przez sąd.
    r.ustal(
        "odpowiadaja_likwidatorzy", "Likwidatorzy odpowiadają za zaległości z czasu likwidacji",
        not d.likwidatorzy_sadowi, "Likwidatorzy powołani przez wspólników odpowiadają za zaległości.", (OP_116B_1,),
    )
    ogloszenie = d.ogloszenie
    r.ustal(
        "ogloszono", "Likwidacja jest ogłoszona", ogloszenie is not None,
        "Bez ogłoszenia terminy likwidacji jeszcze nie biegną.", (KSH_279,),
    )
    if ogloszenie is None:
        return r.wynik()
    if r.porownaj_dni(
        "ogloszenie_przed_otwarciem", "Ogłoszenie przed otwarciem likwidacji", ogloszenie, Relacja.MNIEJSZE, d.otwarcie,
    ):
        raise _ogloszenie_za_wczesne()
    # Terminy liczą się od ogłoszenia, więc według ogłoszenia wybiera się też wersję przepisu.
    r.termin("rdzen.likwidacja_wezwanie", ogloszenie, wersja_na=ogloszenie)
    t = r.termin("rdzen.likwidacja_podzial_majatku", ogloszenie, wersja_na=ogloszenie)
    r.ustal(
        "podzial_od", "Najwcześniejszy dzień podziału majątku", dzien_po(t.dzien),
        "Dzień po upływie sześciu miesięcy od ogłoszenia.", (KSH_286_1,),
    )
    podzial = d.podzial
    if podzial is None:
        return r.wynik()
    splacone = d.zobowiazania_splacone
    if splacone is None:
        raise _brak_odpowiedzi_dlugi()
    # Podział nie może nastąpić przed upływem sześciu miesięcy, więc dzień podziału musi być późniejszy niż termin.
    po_szesciu = r.porownaj_dni(
        "po_szesciu_miesiacach", "Podział po upływie sześciu miesięcy", podzial, Relacja.WIEKSZE, t.dzien, (KSH_286_1,),
    )
    # Majątku nie dzieli się, dopóki długi nie są spłacone, nawet po terminie.
    r.ustal(
        "wolno_dzielic", "Wolno podzielić majątek", po_szesciu and splacone,
        "Podział po terminie i po spłacie zobowiązań.", (KSH_275_2, KSH_286_1),
    )
    return r.wynik()


def upadlosc(r: Rachunek, d: DaneUpadlosci) -> Obliczenie:
    # Ogłoszenie upadłości rozwiązuje spółkę już w trwającym postępowaniu (art. 270 pkt 3),
    # więc trwające i zakończone bez wyjątku z art. 289 § 2 dają ten sam wynik.
    wyjatek = d.stan in _STANY_WYJATKU_289_2
    r.ustal(
        "rozwiazanie", "Spółka ulega rozwiązaniu z ogłoszeniem upadłości", not wyjatek,
        "Ogłoszenie upadłości rozwiązuje spółkę. Po zaspokojeniu wierzycieli, układzie albo uchyleniu lub umorzeniu spółka nie ulega rozwiązaniu.",
        (KSH_270_3, KSH_289_1, KSH_289_2),
    )
    # Wniosek składa syndyk (art. 289 § 1). Gdy spółka się nie rozwiązuje, wykreślenia nie ma, więc wniosku nie składa nikt.
    r.ustal(
        "wniosek_sklada", "Kto składa wniosek o wykreślenie z rejestru", "nikt" if wyjatek else "syndyk",
        "Wniosek o wykreślenie z rejestru składa syndyk. Gdy spółka się nie rozwiązuje, nikt.",
        (KSH_289_1, KSH_289_2),
    )
    return r.wynik()


def _sprawdz_uchwale_elektroniczna(umowa_z_wzorca: bool | None) -> None:
    # Uchwała elektroniczna wymaga umowy zawartej w S24. Brak informacji to pytanie, nie odpowiedź „nie”.
    if umowa_z_wzorca is None:
        raise Odmowa(
            "rdzen.likwidacja_brak_wzorca",
            "Nie wiadomo, czy umowę spółki zawarto w S24.",
            "Zapisz umowę spółki i jej formę.",
            pole="umowa_z_wzorca",
            przepisy=(KSH_270_2, KSH_270_2_1),
        )
    if not umowa_z_wzorca:
        raise Odmowa(
            "rdzen.likwidacja_forma_uchwaly",
            "Umowy nie zawarto w S24, więc uchwała wymaga protokołu notariusza.",
            "Wybierz uchwałę u notariusza.",
            pole="przyczyna",
            przepisy=(KSH_270_2, KSH_270_2_1),
        )


def _ogloszenie_za_wczesne() -> Odmowa:
    return Odmowa(
        "rdzen.likwidacja_ogloszenie_za_wczesne",
        "Ogłoszenie nie może być wcześniejsze niż otwarcie likwidacji.",
        "Sprawdź obie daty.",
        pole="ogloszenie",
    )


def _brak_odpowiedzi_dlugi() -> Odmowa:
    # Bez odpowiedzi program nie wie, czy majątek można podzielić, więc nie przyjmuje zera ani „nie”.
    return Odmowa(
        "rdzen.likwidacja_brak_odpowiedzi_dlugi",
        "Nie wiadomo, czy długi spółki są spłacone.",
        "Zaznacz tak albo nie.",
        pole="zobowiazania_splacone",
        przepisy=(KSH_275_2, KSH_286_1),
    )


_OKNO_LIKWIDACJI = Okno(od=OD_LIKWIDACJI, do=None)
_OKNO_UPADLOSCI = Okno(od=OD_UPADLOSCI, do=None)

# Likwidacja i upadłość dotyczą tylko spółki z o.o. Dla osób fizycznych i spółki cywilnej program mówi, co zrobić zamiast.
LIKWIDACJA = Wybor[DaneLikwidacji](
    klucz="rdzen.likwidacja",
    od=OD_LIKWIDACJI,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=likwidacja, okno=_OKNO_LIKWIDACJI),
        Brak(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            stan=Stan.NIE_DOTYCZY,
            kod="rdzen.likwidacja_tylko_spolka",
            komunikat="Ta likwidacja dotyczy spółki z o.o.",
            co_dalej="Zakończenie własnej działalności albo spółki cywilnej zapisz w ustawieniach firmy.",
            okno=_OKNO_LIKWIDACJI,
        ),
    ),
)

UPADLOSC = Wybor[DaneUpadlosci](
    klucz="rdzen.upadlosc",
    od=OD_UPADLOSCI,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=upadlosc, okno=_OKNO_UPADLOSCI),
        Brak(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            stan=Stan.NIE_DOTYCZY,
            kod="rdzen.upadlosc_tylko_spolka",
            komunikat="Program prowadzi upadłość tylko dla spółki z o.o.",
            co_dalej="Skutki ustal z syndykiem.",
            okno=_OKNO_UPADLOSCI,
        ),
    ),
)

WYBORY: tuple[Wybor[DaneLikwidacji] | Wybor[DaneUpadlosci], ...] = (LIKWIDACJA, UPADLOSC)
