"""Reguły odsetek handlowych i rekompensaty za koszty odzyskiwania należności.

Czysty rachunek, bez zapisu i bez sieci.
"""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_handlowe import DaneOdsetekHandlowych, DaneRekompensaty, RodzajDluznika
from eliczydlo.moduly.ordynacja.podstawy_handlowe import (
    TH_2,
    TH_3_1,
    TH_4_3_A,
    TH_4_3_B,
    TH_7_1,
    TH_7_1_PKT_1,
    TH_8_1,
    TH_8_1_PKT_1,
    TH_10_1,
    TH_10_1A,
)
from eliczydlo.moduly.ordynacja.reguly_odsetki_roczne import odsetki_surowe
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Najstarsze obwieszczenie o stopie handlowej obowiązuje od 1.01.2024, a starszej wartości program nie zna.
OD_HANDLOWYCH = date(2024, 1, 1)

KLUCZ_TERMINU_KURSU = "ordynacja.dzien_kursu_rekompensaty"

_STAWKA_LECZNICZA = "ordynacja.odsetki_handlowe_leczniczy"
_STAWKA_POZOSTALA = "ordynacja.odsetki_handlowe"
_TABELA_REKOMPENSATY = "ordynacja.rekompensata_handlowa"

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.nie_transakcja_handlowa",
    "ordynacja.swiadczenie_niespelnione",
    "ordynacja.dlug_w_upadlosci",
    "ordynacja.odsetki_umowne",
)

_UWAGA_WPLATY = (
    "Wpłata zmniejsza należność główną. Ustawa nie mówi o kolejności zaliczania, więc przyjęto, "
    "że wpłata idzie na dług główny."
)
_UWAGA_UMOWA = (
    "Umowa ustala wyższe odsetki, ale przy dłużniku będącym podmiotem publicznym liczy się stopa ustawowa, "
    "bo art. 8 ust. 1 nie ma zastrzeżenia o wyższych odsetkach."
)
_UWAGA_KOSZTY = (
    "Jedna umówiona część świadczenia to jedna rekompensata. "
    "Koszty odzyskiwania ponad tę kwotę (art. 10 ust. 2) nie są tu policzone."
)


def _stawka(dluznik: RodzajDluznika) -> tuple[str, Podstawa]:
    # Publiczny podmiot leczniczy ma niższą stopę z art. 4 pkt 3 lit. a, pozostali dłużnicy z lit. b.
    match dluznik:
        case RodzajDluznika.PUBLICZNY_LECZNICZY:
            return _STAWKA_LECZNICZA, TH_4_3_A
        case RodzajDluznika.NIEPUBLICZNY | RodzajDluznika.PUBLICZNY:
            return _STAWKA_POZOSTALA, TH_4_3_B
        case _:
            assert_never(dluznik)


def _podstawy_odsetek(dluznik: RodzajDluznika) -> tuple[Podstawa, Podstawa]:
    # Art. 7 dotyczy dłużnika niepublicznego, art. 8 podmiotu publicznego. Zwraca przepis o spełnieniu i o okresie.
    match dluznik:
        case RodzajDluznika.NIEPUBLICZNY:
            return TH_7_1_PKT_1, TH_7_1
        case RodzajDluznika.PUBLICZNY | RodzajDluznika.PUBLICZNY_LECZNICZY:
            return TH_8_1_PKT_1, TH_8_1
        case _:
            assert_never(dluznik)


def _warunki(r: Rachunek, d: DaneOdsetekHandlowych) -> None:
    # Kolejność odmów jak w tabeli: strony, świadczenie, upadłość, a dla dłużnika niepublicznego umowna stopa.
    spelnienie, _ = _podstawy_odsetek(d.dluznik)
    if not d.obie_strony_objete:
        raise Odmowa(
            "ordynacja.nie_transakcja_handlowa",
            "Te odsetki należą się tylko między firmami i podmiotami publicznymi.",
            "Dla konsumenta policz zwykłe odsetki ustawowe.",
            pole="obie_strony_objete",
            przepisy=(TH_2,),
        )
    if not d.spelniono_swiadczenie:
        raise Odmowa(
            "ordynacja.swiadczenie_niespelnione",
            "Odsetki należą się dopiero po dostawie towaru albo wykonaniu usługi.",
            "Wróć tu po wykonaniu umowy.",
            pole="spelniono_swiadczenie",
            przepisy=(spelnienie,),
        )
    if d.upadlosc_lub_restrukturyzacja:
        raise Odmowa(
            "ordynacja.dlug_w_upadlosci",
            "Dług jest objęty upadłością albo restrukturyzacją.",
            "Zgłoś go w tym postępowaniu.",
            pole="upadlosc_lub_restrukturyzacja",
            przepisy=(TH_3_1,),
        )
    r.ustal(
        "warunki", "Warunki odsetek: strony, spełnienie świadczenia, brak upadłości", True,
        "Strony objęte ustawą, świadczenie spełnione, dług poza upadłością.", (TH_2, spelnienie, TH_3_1),
    )
    # Art. 7 ust. 1 wyklucza wyższe odsetki umowne, a art. 8 ust. 1 dla podmiotu publicznego tego nie ma.
    if d.dluznik is RodzajDluznika.NIEPUBLICZNY:
        if d.wyzsza_stopa_umowna:
            raise Odmowa(
                "ordynacja.odsetki_umowne",
                "Umowa ma wyższe odsetki niż ustawowe.",
                "Policz je według umowy.",
                pole="wyzsza_stopa_umowna",
                przepisy=(TH_7_1,),
            )
        r.ustal("umowna", "Strony nie uzgodniły wyższych odsetek", True, "Brak umowy z wyższą stopą.", (TH_7_1,))


def odsetki_handlowe_regula(r: Rachunek, d: DaneOdsetekHandlowych) -> Obliczenie:
    _warunki(r, d)
    klucz, podstawa = _stawka(d.dluznik)
    _, okres = _podstawy_odsetek(d.dluznik)
    if d.wyzsza_stopa_umowna:
        r.ustal("uwaga.umowa", "Umowa z wyższą stopą", _UWAGA_UMOWA, _UWAGA_UMOWA, (TH_8_1,))
    surowe = odsetki_surowe(
        r, d.odcinki, lambda czesc, jako: r.odcinki(klucz, czesc, jako=jako), (okres, podstawa)
    )
    # Zaokrąglenie raz, na końcu, bo przepis nie nakazuje zaokrąglać po każdym okresie.
    odsetki = r.zaokraglij("odsetki", "Odsetki handlowe", surowe, Zaokraglenie.GROSZ_OD_POLOWY, ())
    r.ustal("uwaga.wplaty", "Kolejność zaliczania wpłat", _UWAGA_WPLATY, _UWAGA_WPLATY, ())
    return r.wynik(odsetki)


def rekompensata_regula(r: Rachunek, d: DaneRekompensaty) -> Obliczenie:
    swiadczenie = r.dana("swiadczenie", "Wartość świadczenia pieniężnego", d.swiadczenie, Jednostka.ZL)
    euro = r.wiersz_tabeli(_TABELA_REKOMPENSATY, kwota=swiadczenie).kwota("kwota")
    # Dzień kursu liczy usługa, żeby pobrać kurs przed rachunkiem. Tu dzień trafia do śladu.
    r.termin(KLUCZ_TERMINU_KURSU, d.wymagalne_od, jako="dzien_kursu")
    kurs = r.dana("kurs_euro", "Średni kurs euro NBP", d.kurs_euro, Jednostka.ZL_ZA_EUR)
    surowa = r.przelicz(
        "rekompensata_surowa", "Rekompensata w złotych przed zaokrągleniem", euro, kurs, (TH_10_1A,)
    )
    rekompensata = r.zaokraglij(
        "rekompensata", "Rekompensata za koszty odzyskiwania", surowa, Zaokraglenie.GROSZ_OD_POLOWY, ()
    )
    r.ustal("uwaga.koszty", "Koszty ponad rekompensatę", _UWAGA_KOSZTY, _UWAGA_KOSZTY, (TH_10_1,))
    return r.wynik(rekompensata)


ODSETKI_HANDLOWE = Wybor(
    klucz="ordynacja.odsetki_handlowe",
    od=OD_HANDLOWYCH,
    wiersze=(Wiersz(gdy=Gdy(), regula=odsetki_handlowe_regula, okno=Okno(OD_HANDLOWYCH, None)),),
)

REKOMPENSATA_HANDLOWA = Wybor(
    klucz="ordynacja.rekompensata_handlowa",
    od=OD_HANDLOWYCH,
    wiersze=(Wiersz(gdy=Gdy(), regula=rekompensata_regula, okno=Okno(OD_HANDLOWYCH, None)),),
)
