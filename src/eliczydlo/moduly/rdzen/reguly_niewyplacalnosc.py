"""Reguły niewypłacalności i odpowiedzialności zarządu: kiedy dłużnik jest niewypłacalny, kto odpowiada za zaległości i do kiedy wydać decyzję."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.rdzen.dane_niewyplacalnosc import (
    DaneDecyzji,
    DaneNiewyplacalnosci,
    DaneOdpowiedzialnosci,
    RodzajDlugu,
)
from eliczydlo.moduly.rdzen.podstawy import (
    BRAK_ZOO,
    KC_864,
    KSH_299_1,
    KSH_299_2,
    KSH_299_4,
    OP_116_1,
    OP_116_1A,
    OP_116_2,
    OP_116_4,
    OP_118_1,
    PU_11_1,
    PU_11_1A,
    PU_11_2,
    PU_21_1,
    PU_21_2,
    PU_21_3,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_po
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

KLUCZ_OPOZNIENIA = "rdzen.niewyplacalnosc_opoznienie"
KLUCZ_MAJATKU = "rdzen.niewyplacalnosc_majatek"
KLUCZ_TERMINU_WNIOSKU = "rdzen.termin_wniosku_o_upadlosc"
KLUCZ_LAT_DECYZJI = "rdzen.decyzja_osoby_trzeciej_lata"

# Domniemanie z trzech i dwudziestu czterech miesięcy oraz termin 30 dni z tekstu DU/2026/913 (stan prawny 2026-06-10).
# Dzień wejścia DU/2024/794 (10.04.2024) nie potwierdzony tekstem. Przed tą datą przepis nie istnieje, więc reguła odmawia.
OD_NIEWYPLACALNOSCI = date(2026, 6, 10)
# Wyrok TK P 5/19 obowiązuje od 19.04.2023, a starszych tekstów nie czytano, więc wcześniej reguły nie ma.
OD_ODPOWIEDZIALNOSCI = date(2023, 4, 19)
OD_DECYZJI = date(2023, 10, 11)

# Kody odmów, które zgłaszają reguły tego pliku. Kody z `Brak` dokłada spis sam.
KODY_ODMOW: tuple[str, ...] = (
    "rdzen.brak_danych_niewyplacalnosci",
    "rdzen.brak_dnia_przewagi",
)


@dataclass(frozen=True, slots=True)
class _Warunek:
    klucz: str
    nazwa: str
    opis: str
    spelniony: bool
    przepisy: tuple[Podstawa, ...]


def _brak_danych(przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        kod="rdzen.brak_danych_niewyplacalnosci",
        komunikat="Nie ma danych do sprawdzenia.",
        przepisy=przepisy,
        co_dalej="Wpisz najstarszy niezapłacony termin albo majątek i długi.",
        pole="najstarszy_termin",
    )


def _plynnosc(r: Rachunek, d: DaneNiewyplacalnosci) -> date | None:
    # Utrata zdolności podana wprost zastępuje domniemanie, więc termin przy niej się nie liczy.
    if d.utrata_zdolnosci is not None:
        wczesniej = r.porownaj_dni(
            "utrata_przed_badaniem",
            "Utrata zdolności nie później niż dzień badania",
            d.utrata_zdolnosci,
            Relacja.NIE_WIEKSZE,
            r.dzien,
            (PU_11_1,),
        )
        return d.utrata_zdolnosci if wczesniej else None
    if d.najstarszy_termin is None:
        return None
    koniec = r.przesun(
        "opoznienie_koniec",
        "Koniec trzymiesięcznego opóźnienia",
        d.najstarszy_termin,
        r.przepis(KLUCZ_OPOZNIENIA),
        (PU_11_1A,),
    )
    przekroczone = r.porownaj_dni(
        "opoznienie_przekroczone",
        "Opóźnienie trwa dłużej niż trzy miesiące przed dniem badania",
        koniec,
        Relacja.MNIEJSZE,
        r.dzien,
        (PU_11_1A,),
    )
    return dzien_po(koniec) if przekroczone else None


def _majatek(r: Rachunek, d: DaneNiewyplacalnosci, dlugi: Decimal, majatek: Decimal) -> date | None:
    wieksze = r.porownaj(
        "dlugi_wieksze",
        "Długi przewyższają majątek",
        r.dana("dlugi", "Długi", dlugi, Jednostka.ZL),
        Relacja.WIEKSZE,
        r.dana("majatek", "Majątek", majatek, Jednostka.ZL),
        (PU_11_2,),
    )
    if not wieksze:
        return None
    if d.przewaga_od is None:
        raise Odmowa(
            kod="rdzen.brak_dnia_przewagi",
            komunikat="Nie wiadomo, od kiedy długi przewyższają majątek.",
            co_dalej="Wpisz ten dzień.",
            pole="przewaga_od",
            przepisy=(PU_11_2,),
        )
    koniec = r.przesun(
        "przewaga_koniec",
        "Koniec dwudziestu czterech miesięcy przewagi długów",
        d.przewaga_od,
        r.przepis(KLUCZ_MAJATKU),
        (PU_11_2,),
    )
    trwa = r.porownaj_dni(
        "przewaga_trwa",
        "Przewaga długów trwa dłużej niż dwadzieścia cztery miesiące przed dniem badania",
        koniec,
        Relacja.MNIEJSZE,
        r.dzien,
        (PU_11_2,),
    )
    return dzien_po(koniec) if trwa else None


def _niewyplacalnosc(r: Rachunek, bazy: tuple[date | None, ...], przepisy: tuple[Podstawa, ...]) -> bool:
    znane = tuple(b for b in bazy if b is not None)
    niewyplacalny = bool(znane)
    r.ustal(
        "niewyplacalny",
        "Dłużnik jest niewypłacalny",
        niewyplacalny,
        "Niewypłacalność zachodzi, gdy choćby jedna przesłanka ma podstawę.",
        przepisy,
    )
    if znane:
        # Wcześniejsza z podstaw wyznacza termin wniosku, bo od niej biegną trzydzieści dni.
        podstawa = min(znane)
        r.ustal(
            "podstawa_od",
            "Dzień podstawy do wniosku o upadłość",
            podstawa,
            "Od tego dnia biegnie termin wniosku o ogłoszenie upadłości.",
            (PU_21_1,),
        )
        r.termin(KLUCZ_TERMINU_WNIOSKU, podstawa)
    return niewyplacalny


def niewyplacalnosc_osoby(r: Rachunek, d: DaneNiewyplacalnosci) -> Obliczenie:
    # JDG i spółka cywilna nie mają majątku z art. 11 ust. 2, więc ocenia się tylko płynność.
    if d.utrata_zdolnosci is None and d.najstarszy_termin is None:
        raise _brak_danych((PU_11_1, PU_11_1A))
    plynnosc = _plynnosc(r, d)
    if r.cechy.forma is Forma.SPOLKA_CYWILNA:
        r.ustal(
            "dluznik_kazdy_wspolnik",
            "Dłużnik",
            "każdy wspólnik",
            "W spółce cywilnej dłużnikiem jest każdy wspólnik.",
            (KC_864,),
        )
    _niewyplacalnosc(r, (plynnosc,), (PU_11_1, PU_11_1A))
    return r.wynik()


def niewyplacalnosc_spolki(r: Rachunek, d: DaneNiewyplacalnosci) -> Obliczenie:
    # Długi i majątek muszą być podane razem, bo sama jedna kwota nie pozwala ocenić przesłanki z art. 11 ust. 2.
    if (d.dlugi is None) != (d.majatek is None):
        raise _brak_danych((PU_11_2,))
    if d.dlugi is None and d.utrata_zdolnosci is None and d.najstarszy_termin is None:
        raise _brak_danych((PU_11_1, PU_11_1A, PU_11_2))
    plynnosc = _plynnosc(r, d) if d.utrata_zdolnosci is not None or d.najstarszy_termin is not None else None
    majatek = _majatek(r, d, d.dlugi, d.majatek) if d.dlugi is not None and d.majatek is not None else None
    if _niewyplacalnosc(r, (plynnosc, majatek), (PU_11_1, PU_11_1A, PU_11_2)):
        r.ustal(
            "obowiazani_czlonkowie_zarzadu",
            "Obowiązani do wniosku o upadłość",
            "każdy członek zarządu, samodzielnie lub łącznie",
            "Członek odpowiada za szkodę, chyba że nie ponosi winy. Szkodę domniemywa się w wysokości niezaspokojonej wierzytelności.",
            (PU_21_2, PU_21_3),
        )
    return r.wynik()


def _przepisy(rodzaj: RodzajDlugu) -> tuple[Podstawa, ...]:
    match rodzaj:
        case RodzajDlugu.CYWILNY:
            return (KSH_299_1, KSH_299_2, KSH_299_4)
        case RodzajDlugu.PODATKOWY:
            return (OP_116_1, OP_116_2, OP_116_4)
        case _ as nieznany:
            assert_never(nieznany)


def _zwolniony(r: Rachunek, d: DaneOdpowiedzialnosci) -> bool:
    # Każdy warunek ma własne ustalenie, żeby ślad pokazał, który z nich zwolnił członka zarządu.
    match d.rodzaj:
        case RodzajDlugu.CYWILNY:
            warunki: tuple[_Warunek, ...] = (
                _Warunek(
                    "wniosek_w_czasie",
                    "Wniosek o upadłość zgłoszony w czasie",
                    "Wniosek zgłoszono w czasie, otwarto restrukturyzację albo zatwierdzono układ.",
                    d.wniosek_albo_restrukturyzacja_w_czasie,
                    (KSH_299_2,),
                ),
                _Warunek(
                    "brak_winy",
                    "Niezgłoszenie wniosku bez winy",
                    "Niezgłoszenie wniosku nastąpiło bez winy członka zarządu.",
                    d.bez_winy,
                    (KSH_299_2,),
                ),
                _Warunek(
                    "brak_szkody",
                    "Brak szkody wierzyciela",
                    "Wierzyciel nie poniósł szkody.",
                    d.bez_szkody,
                    (KSH_299_2,),
                ),
                _Warunek(
                    "egzekucja_przez_zarzad",
                    "Egzekucja przez zarząd przymusowy",
                    "Obowiązek powstał w czasie egzekucji przez zarząd przymusowy.",
                    d.egzekucja_przez_zarzad,
                    (KSH_299_4,),
                ),
                _Warunek(
                    "dlug_nie_istnieje",
                    "Wierzytelność nie istnieje, były członek",
                    "Były członek zarządu może wykazać, że wierzytelność nie istnieje, gdy proces ruszył po jego odejściu.",
                    d.dlug_nie_istnieje and d.byly_czlonek and d.postepowanie_po_odejsciu,
                    (KSH_299_1,),
                ),
            )
        case RodzajDlugu.PODATKOWY:
            warunki = (
                _Warunek(
                    "wniosek_w_czasie",
                    "Wniosek o upadłość zgłoszony w czasie",
                    "Wniosek zgłoszono w czasie, otwarto restrukturyzację albo zatwierdzono układ.",
                    d.wniosek_albo_restrukturyzacja_w_czasie,
                    (OP_116_1,),
                ),
                _Warunek(
                    "brak_winy",
                    "Niezgłoszenie wniosku bez winy",
                    "Niezgłoszenie wniosku nastąpiło bez winy członka zarządu.",
                    d.bez_winy,
                    (OP_116_1,),
                ),
                _Warunek(
                    "egzekucja_przez_zarzad",
                    "Egzekucja przez zarząd przymusowy",
                    "Obowiązek powstał w czasie egzekucji przez zarząd przymusowy.",
                    d.egzekucja_przez_zarzad,
                    (OP_116_1A,),
                ),
                _Warunek(
                    "wskazano_mienie",
                    "Wskazano mienie spółki",
                    "Członek zarządu wskazał mienie, z którego egzekucja pokryje zaległość w znacznej części.",
                    d.wskazano_mienie,
                    (OP_116_1,),
                ),
            )
        case _ as nieznany:
            assert_never(nieznany)
    for w in warunki:
        r.ustal(w.klucz, w.nazwa, w.spelniony, w.opis, w.przepisy)
    return any(w.spelniony for w in warunki)


def odpowiedzialnosc_zarzadu(r: Rachunek, d: DaneOdpowiedzialnosci) -> Obliczenie:
    przepisy = _przepisy(d.rodzaj)
    kwota = r.dana("kwota", "Zaległość spółki", d.kwota, Jednostka.ZL)
    # Oba warunki wejścia zapisuje się zawsze, żeby ślad pokazywał, dlaczego odpowiedzialność powstaje albo nie.
    r.ustal(
        "bezskutecznosc",
        "Egzekucja z majątku spółki bezskuteczna",
        d.egzekucja_bezskuteczna,
        "Egzekucja z majątku spółki okazała się bezskuteczna.",
        przepisy,
    )
    # Pole mówi, czy dług przypada na czas pełnienia funkcji, a nie kiedy przyszła egzekucja.
    # Przy długu podatkowym liczy się termin płatności (art. 116 § 2 Ordynacji), przy cywilnym powstanie zobowiązania.
    r.ustal(
        "w_kadencji",
        "Dług przypada na czas pełnienia funkcji członka zarządu",
        d.w_kadencji,
        "Dług przypada na czas pełnienia funkcji: termin płatności upływał w tym czasie albo zobowiązanie wtedy istniało.",
        przepisy,
    )
    if not d.egzekucja_bezskuteczna:
        do_zaplaty = r.zero(
            "do_zaplaty",
            "Do zapłaty",
            "Egzekucja z majątku spółki nie okazała się bezskuteczna.",
            przepisy,
            (kwota,),
        )
    elif not d.w_kadencji:
        do_zaplaty = r.zero(
            "do_zaplaty",
            "Do zapłaty",
            "Dług nie przypada na czas pełnienia funkcji członka zarządu.",
            przepisy,
            (kwota,),
        )
    elif _zwolniony(r, d):
        do_zaplaty = r.zero(
            "do_zaplaty",
            "Do zapłaty",
            "Członek zarządu uwalnia się od odpowiedzialności.",
            przepisy,
            (kwota,),
        )
    else:
        do_zaplaty = r.suma("do_zaplaty", "Do zapłaty", kwota, przepisy=przepisy)
    r.ustal(
        "solidarnie",
        "Odpowiedzialność solidarna",
        do_zaplaty.wartosc > 0,
        "Członkowie zarządu odpowiadają solidarnie za zaległość spółki.",
        przepisy,
    )
    return r.wynik(do_zaplaty)


def koniec_decyzji_osoby_trzeciej(r: Rachunek, d: DaneDecyzji) -> Obliczenie:
    # Rok powstania zaległości liczy się od dnia po terminie płatności, bo wtedy zaległość faktycznie powstaje.
    zaleglosc = dzien_po(r.dzien)
    r.ustal(
        "zaleglosc",
        "Dzień powstania zaległości",
        zaleglosc,
        "Zaległość powstaje dzień po terminie płatności.",
        (OP_118_1,),
    )
    koniec = r.koniec_roku("koniec_roku_zaleglosci", "Koniec roku powstania zaległości", zaleglosc, (OP_118_1,))
    r.przesun(
        "decyzja_najpozniej",
        "Decyzja o odpowiedzialności najpóźniej",
        koniec,
        r.przepis(KLUCZ_LAT_DECYZJI),
        (OP_118_1,),
    )
    return r.wynik()


NIEWYPLACALNOSC: Wybor[DaneNiewyplacalnosci] = Wybor(
    klucz="rdzen.niewyplacalnosc",
    od=OD_NIEWYPLACALNOSCI,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            regula=niewyplacalnosc_osoby,
            okno=Okno(od=OD_NIEWYPLACALNOSCI, do=None),
        ),
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            regula=niewyplacalnosc_spolki,
            okno=Okno(od=OD_NIEWYPLACALNOSCI, do=None),
        ),
    ),
)

ODPOWIEDZIALNOSC_ZARZADU: Wybor[DaneOdpowiedzialnosci] = Wybor(
    klucz="rdzen.odpowiedzialnosc_zarzadu",
    od=OD_ODPOWIEDZIALNOSCI,
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            regula=odpowiedzialnosc_zarzadu,
            okno=Okno(od=OD_ODPOWIEDZIALNOSCI, do=None),
        ),
        Brak(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            stan=Stan.NIE_DOTYCZY,
            kod=BRAK_ZOO[0],
            komunikat=BRAK_ZOO[1],
            co_dalej=BRAK_ZOO[2],
            okno=Okno(od=OD_ODPOWIEDZIALNOSCI, do=None),
        ),
    ),
)

KONIEC_DECYZJI_OSOBY_TRZECIEJ: Wybor[DaneDecyzji] = Wybor(
    klucz="rdzen.koniec_decyzji_osoby_trzeciej",
    od=OD_DECYZJI,
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            regula=koniec_decyzji_osoby_trzeciej,
            okno=Okno(od=OD_DECYZJI, do=None),
        ),
        Brak(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            stan=Stan.NIE_DOTYCZY,
            kod=BRAK_ZOO[0],
            komunikat=BRAK_ZOO[1],
            co_dalej=BRAK_ZOO[2],
            okno=Okno(od=OD_DECYZJI, do=None),
        ),
    ),
)

WYBORY: tuple[Wybor[DaneNiewyplacalnosci] | Wybor[DaneOdpowiedzialnosci] | Wybor[DaneDecyzji], ...] = (
    NIEWYPLACALNOSC,
    ODPOWIEDZIALNOSC_ZARZADU,
    KONIEC_DECYZJI_OSOBY_TRZECIEJ,
)
