"""Reguły umowy z członkiem zarządu, oświadczenia jedynego wspólnika i zakazu konkurencji."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_umowy_zarzadu import (
    DaneKonkurencji,
    DaneKontroliUmowy,
    DaneOswiadczenia,
    FormaCzynnosci,
    Reprezentant,
)
from eliczydlo.moduly.rdzen.podstawy import (
    BRAK_ZOO,
    KSH_156,
    KSH_173_1,
    KSH_203_1,
    KSH_210_1,
    KSH_210_2,
    KSH_210_3,
    KSH_211_1,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu KSH: DU/2000/1037 t.j. 2024 poz. 18, od 5.12.2023.
OD = date(2023, 12, 5)

_TYLKO_ZOO = Gdy(forma=(Forma.SPOLKA_ZOO,))

_BRAK_ZOO = Brak(
    gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
    stan=Stan.NIE_DOTYCZY,
    kod=BRAK_ZOO[0],
    komunikat=BRAK_ZOO[1],
    co_dalej=BRAK_ZOO[2],
    okno=Okno(OD, None),
)

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.wymagany_akt_notarialny",
    "rdzen.zly_reprezentant",
    "rdzen.wynagrodzenie_ponad_uchwale",
    "rdzen.oswiadczenie_niewazne",
)


def umowa_z_zarzadem(r: Rachunek, d: DaneKontroliUmowy) -> Obliczenie:
    if d.jedyny_wspolnik_i_zarzad:
        # Jedyny wspólnik, który jest zarazem członkiem zarządu, zawiera umowę w akcie albo we wzorcu z systemu.
        if d.forma not in (FormaCzynnosci.AKT_NOTARIALNY, FormaCzynnosci.WZORZEC_S24):
            raise Odmowa(
                "rdzen.wymagany_akt_notarialny",
                "Ta umowa wymaga aktu notarialnego.",
                "Zawrzyj ją u notariusza.",
                pole="forma",
                przepisy=(KSH_210_2, KSH_210_3),
            )
        if d.forma is FormaCzynnosci.AKT_NOTARIALNY:
            r.ustal(
                "notariusz_zawiadamia_sad",
                "Notariusz zawiadamia sąd rejestrowy",
                True,
                "Przy akcie notarialnym notariusz zawiadamia sąd rejestrowy o każdej takiej czynności.",
                (KSH_210_2,),
            )
    elif d.reprezentant is Reprezentant.ZARZAD:
        raise Odmowa(
            "rdzen.zly_reprezentant",
            "Umowę z członkiem zarządu podpisuje rada nadzorcza albo pełnomocnik z uchwały.",
            "Powołaj pełnomocnika uchwałą.",
            pole="reprezentant",
            przepisy=(KSH_210_1,),
        )
    if d.wynagrodzenie is not None and d.wynagrodzenie_maks is not None:
        wynagrodzenie = r.dana("wynagrodzenie", "Wynagrodzenie członka zarządu", d.wynagrodzenie, Jednostka.ZL)
        maks = r.dana("wynagrodzenie_maks", "Maksymalne wynagrodzenie z uchwały", d.wynagrodzenie_maks, Jednostka.ZL)
        if not r.porownaj(
            "w_uchwale",
            "Wynagrodzenie nie przekracza kwoty z uchwały",
            wynagrodzenie,
            Relacja.NIE_WIEKSZE,
            maks,
            (KSH_203_1,),
        ):
            raise Odmowa(
                "rdzen.wynagrodzenie_ponad_uchwale",
                "Wynagrodzenie przekracza kwotę z uchwały.",
                "Zmniejsz je albo zmień uchwałę.",
                pole="wynagrodzenie",
                przepisy=(KSH_203_1,),
            )
    r.ustal(
        "umowa_dozwolona",
        "Umowa może być zawarta",
        True,
        "Umowa spełnia wymogi formy, reprezentacji i wynagrodzenia z uchwały.",
        (KSH_210_1,),
    )
    return r.wynik()


def oswiadczenie_wspolnika(r: Rachunek, d: DaneOswiadczenia) -> Obliczenie:
    if d.jedyny_wspolnik and d.forma is FormaCzynnosci.USTNA:
        raise Odmowa(
            "rdzen.oswiadczenie_niewazne",
            "Oświadczenie jedynego wspólnika wobec spółki musi być na piśmie.",
            "Sporządź je na piśmie.",
            pole="forma",
            przepisy=(KSH_173_1,),
        )
    r.ustal(
        "wykonuje_prawa_zgromadzenia",
        "Jedyny wspólnik wykonuje prawa zgromadzenia",
        d.jedyny_wspolnik,
        "W spółce jednoosobowej jedyny wspólnik wykonuje uprawnienia zgromadzenia wspólników.",
        (KSH_156,),
    )
    return r.wynik()


def zakaz_konkurencji(r: Rachunek, d: DaneKonkurencji) -> Obliczenie:
    od_progu = False
    if d.udzial is not None:
        udzial = r.dana("udzial", "Udział w spółce konkurencyjnej", d.udzial, Jednostka.ULAMEK)
        prog = r.przepis("rdzen.konkurencja_udzial")
        od_progu = r.porownaj(
            "udzial_od_progu",
            "Udział nie jest mniejszy niż próg",
            udzial,
            Relacja.NIE_MNIEJSZE,
            prog,
            (KSH_211_1,),
        )
    zakaz = d.spolka_osobowa_lub_organ or d.powoluje_zarzad or od_progu
    r.ustal(
        "zakaz",
        "Zakaz konkurencji",
        zakaz,
        "Członek zarządu nie może bez zgody spółki działać konkurencyjnie.",
        (KSH_211_1,),
    )
    r.ustal(
        "potrzebna_zgoda",
        "Potrzebna zgoda spółki",
        zakaz and not d.zgoda,
        "Zgodę na działalność konkurencyjną daje organ uprawniony do powołania zarządu, chyba że umowa stanowi inaczej.",
        (KSH_211_1,),
    )
    return r.wynik()


W_UMOWA_ZARZADU: Wybor[DaneKontroliUmowy] = Wybor(
    klucz="rdzen.umowa_z_zarzadem",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=umowa_z_zarzadem, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)

W_OSWIADCZENIE: Wybor[DaneOswiadczenia] = Wybor(
    klucz="rdzen.oswiadczenie_wspolnika",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=oswiadczenie_wspolnika, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)

W_KONKURENCJA: Wybor[DaneKonkurencji] = Wybor(
    klucz="rdzen.zakaz_konkurencji",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=zakaz_konkurencji, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)
