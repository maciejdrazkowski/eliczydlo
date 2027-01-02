"""Usługa informacji o cenach transferowych: rok, zakres, wielkość firmy, złożenie i zobowiązanie w terminie.

Obowiązek bierze się z dokumentacji cen transferowych i transakcji roku, a wielkość firmy z odpowiedzi TPR.
Program nie tworzy pliku informacji, więc składa się ją poza programem, a tu tylko odnotowuje się złożenie.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime

from eliczydlo.moduly.cit import usluga_dokumentacja_tp, usluga_rok
from eliczydlo.moduly.cit.dane_dokumentacja_tp import PokazTransakcjeTp
from eliczydlo.moduly.cit.dane_tpr import (
    TEMAT_TPR,
    CofnietoZlozenieTpr,
    CofnijZlozenieTpr,
    DaneTpr,
    OdnotujTpr,
    OdpowiedziTpr,
    PokazTpr,
    ZapiszWielkoscTpr,
)
from eliczydlo.moduly.cit.odpowiedzi import odpowiedzi, zapisz_odpowiedzi
from eliczydlo.moduly.cit.reguly_tpr import (
    KLUCZ_TERMINU_CIT,
    KLUCZ_TERMINU_PIT,
    KLUCZ_WYNIKU_TERMINU,
    WYBOR_INFORMACJI_TPR,
)
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

# Rodzaj złożenia w rejestrze urzędu. Nazwa formularza, nie kod programu.
RODZAJ_ZLOZENIA_TPR = "TPR"
ENCJA_TPR = "TPR"
KLUCZ_ZOBOWIAZANIA_TPR = "cit.informacja_tpr"
NAZWA_ZOBOWIAZANIA_TPR = "Informacja o cenach transferowych (TPR)"
# Kody odmów, przy których lata bez danych nie dostają pozycji w zobowiązaniach, a nie przerywają listy.
_KODY_BRAKU_DANYCH = ("firma.brak_cech", "przepisy.brak_reguly")


def informacja_tpr(k: Kontekst, rok: Okres) -> Obliczenie:
    """Informacja za rok: czy się ją składa, jej zakres i termin. Niczego nie zapisuje."""
    koniec = rok.do
    return policz(
        WYBOR_INFORMACJI_TPR,
        _dane(k, rok),
        cechy=k.firma.na_dzien(koniec),
        na_dzien=koniec,
        przepisy=k.przepisy,
    )


def pokaz_tpr(k: Kontekst, p: PokazTpr) -> Obliczenie:
    return informacja_tpr(k, _rok(k, p.rok_koniec))


def zapisz_wielkosc_tpr(k: Kontekst, p: ZapiszWielkoscTpr) -> Obliczenie:
    rok = _rok(k, p.rok_koniec)
    # Odpowiedź i wynik idą w jednej transakcji, więc odmowa wyniku cofa zapis odpowiedzi.
    with transakcja(k.conn):
        zapisz_odpowiedzi(k, TEMAT_TPR, rok, OdpowiedziTpr(mikro_lub_maly=p.mikro_lub_maly))
        return informacja_tpr(k, rok)


def odnotuj_tpr(k: Kontekst, p: OdnotujTpr) -> int:
    rok = _rok(k, p.rok_koniec)
    # Ręczne złożenie nie ma godziny, więc zapisuje się o północy dnia, w którym je złożono.
    zlozono = datetime(p.zlozono.year, p.zlozono.month, p.zlozono.day, tzinfo=WARSZAWA)
    return usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj=RODZAJ_ZLOZENIA_TPR,
            okres=f"{rok.do.year:04d}",
            zlozono=zlozono,
            status=StatusZlozenia.WYSLANE,
            zrodlo=ZrodloZlozenia.RECZNIE,
            identyfikator=p.identyfikator,
            uwagi=None,
        ),
    )


def cofnij_zlozenie_tpr(k: Kontekst, p: CofnijZlozenieTpr) -> CofnietoZlozenieTpr:
    zlozenie = usluga_zlozenia.zlozenie(k, p.zlozenie_id)
    if zlozenie.rodzaj != RODZAJ_ZLOZENIA_TPR:
        raise Odmowa(
            "cit.tpr_zlozenie_obce",
            "To złożenie nie jest informacją o cenach transferowych.",
            "Wybierz złożenie TPR z listy.",
            pole="zlozenie_id",
        )
    usluga_zlozenia.cofnij_zlozenie(k, p.zlozenie_id, p.powod)
    return CofnietoZlozenieTpr(zlozenie_id=p.zlozenie_id)


def zobowiazania_tpr(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Pozycja za rok, gdy informacja się składa, a termin wypada w okresie. Kwoty nie ma, bo to nie należność."""
    wynik: list[Zobowiazanie] = []
    for rok, klucz_terminu in _roki_kandydaci(k, okres):
        # Najpierw termin z przepisów, żeby nie czytać odpowiedzi roku, który nie ma terminu w okresie.
        if not _termin_w_okresie(k, rok, okres, klucz_terminu):
            continue
        try:
            obliczenie = _licz_dla_zobowiazania(k, rok)
        except Odmowa as blad:
            if blad.kod in _KODY_BRAKU_DANYCH:
                continue
            raise
        if obliczenie.ustalenie("skladana").wartosc is not True:
            continue
        termin = obliczenie.termin(KLUCZ_WYNIKU_TERMINU)
        if termin is None or not okres.od <= termin.dzien <= okres.do:
            continue
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_ZOBOWIAZANIA_TPR,
                nazwa=NAZWA_ZOBOWIAZANIA_TPR,
                kwota=None,
                termin=termin,
                encja=ENCJA_TPR,
                encja_id=f"{rok.do.year:04d}",
                zalatwiono=_zalatwiono(k, rok),
            )
        )
    return tuple(wynik)


def _licz_dla_zobowiazania(k: Kontekst, rok: Okres) -> Obliczenie:
    dane = _dane(k, rok)
    # Obowiązek i termin nie zależą od wielkości firmy, więc pozycja nie czeka na tę odpowiedź.
    # Zakres wymaga jej dopiero w karcie informacji, a tam odmowa mówi, czego brakuje.
    if dane.mikro_lub_maly is None:
        dane = replace(dane, mikro_lub_maly=False)
    return policz(
        WYBOR_INFORMACJI_TPR,
        dane,
        cechy=k.firma.na_dzien(rok.do),
        na_dzien=rok.do,
        przepisy=k.przepisy,
    )


def _dane(k: Kontekst, rok: Okres) -> DaneTpr:
    transakcje = usluga_dokumentacja_tp.lista_transakcji_tp(k, PokazTransakcjeTp(od=rok.od, do=rok.do)).wiersze
    obowiazek = usluga_dokumentacja_tp.dokumentacja_tp(k, rok).ustalenie("lokalna_wymagana").wartosc
    return DaneTpr(
        poczatek_roku=rok.od,
        koniec_roku=rok.do,
        obowiazek_dokumentacji=obowiazek is True,
        # Zwolnienie dotyczy tylko podmiotu powiązanego, tak jak w dokumentacji, więc liczy się tylko taka transakcja.
        transakcje_zwolnione=any(t.powiazany and t.zwolnienie for t in transakcje),
        mikro_lub_maly=odpowiedzi(k, TEMAT_TPR, rok).mikro_lub_maly,
    )


def _rok(k: Kontekst, rok_koniec: date) -> Okres:
    """Rok informacji, który kończy się tego dnia. Spółka ma rok z ksiąg, JDG i spółka cywilna kalendarzowy."""
    if k.firma.na_dzien(rok_koniec).forma is Forma.SPOLKA_ZOO:
        rok = usluga_rok.rok_podatkowy(k, rok_koniec)
    else:
        rok = Okres.rok(rok_koniec.year)
    if rok.do != rok_koniec:
        raise Odmowa(
            "cit.tpr_rok_nie_konczy_sie",
            f"Rok podatkowy nie kończy się {rok_koniec:%d.%m.%Y}.",
            "Podaj koniec roku podatkowego.",
            pole="rok_koniec",
        )
    return rok


def _roki_kandydaci(k: Kontekst, okres: Okres) -> tuple[tuple[Okres, str], ...]:
    """Lata z kluczem terminu, które mogą mieć termin w okresie.

    Spółka ma lata z ksiąg, JDG i spółka cywilna kalendarzowe. Termin wypada jedenaście miesięcy po końcu roku,
    więc lata zaczynają się dwa lata przed okresem.
    """
    try:
        forma = k.firma.na_dzien(okres.do).forma
    except Odmowa as blad:
        # Firma bez cech tego dnia jeszcze nie istniała, więc nie ma informacji za żaden rok.
        if blad.kod != "firma.brak_cech":
            raise
        return ()
    if forma is Forma.SPOLKA_ZOO:
        return tuple((wpis.okres, KLUCZ_TERMINU_CIT) for wpis in ksiegi_usluga.okresy_obrotowe(k))
    return tuple((Okres.rok(rok), KLUCZ_TERMINU_PIT) for rok in range(okres.od.year - 2, okres.do.year + 1))


def _termin_w_okresie(k: Kontekst, rok: Okres, okres: Okres, klucz: str) -> bool:
    try:
        termin = k.przepisy.termin(klucz, rok.do)
    except Odmowa:
        # Termin sprzed pierwszej wersji przepisu nie istnieje, więc rok nie ma pozycji w okresie.
        return False
    return okres.od <= termin.dzien <= okres.do


def _zalatwiono(k: Kontekst, rok: Okres) -> date | None:
    # Odrzucone złożenie nie załatwia informacji, a liczy się najwcześniejsze z pozostałych.
    zlozone = tuple(
        z
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, RODZAJ_ZLOZENIA_TPR, f"{rok.do.year:04d}")
        if z.status is not StatusZlozenia.ODRZUCONE
    )
    if not zlozone:
        return None
    return min(z.zlozono for z in zlozone).astimezone(WARSZAWA).date()
