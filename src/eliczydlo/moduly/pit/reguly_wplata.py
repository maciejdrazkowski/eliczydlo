"""Zaliczki PIT za okres: wymagana wpłata z progiem 1000 zł i prawo do zaliczek kwartalnych (art. 44 ust. 3g, 6, 15)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_wplata import DaneKwartalnych, DaneWplaty, TrybZaliczek
from eliczydlo.moduly.pit.podstawy import (
    PIT_5A_20,
    PIT_22K_11,
    PIT_44_3G,
    PIT_44_3I,
    PIT_44_7A,
    PIT_44_10,
    PIT_44_15,
)
from eliczydlo.moduly.pit.reguly_wspolne import f_osoba
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

# Zaliczki za okres działają od 1 stycznia 2026 r., jak pozostałe reguły podatku tej paczki.
OD = date(2026, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.kwartalne_niedozwolone",
    "pit.brak_odpowiedzi_dzialalnosc",
    "pit.brak_sprzedazy_poprzedniego_roku",
)

_BEZ_ZALICZKI = "okres zawieszony albo zwolniony"
_ZA_ZALICZKE_UPROSZCZONA = "przy zaliczkach uproszczonych nie ma dobrowolnej wpłaty"


def wplata_zaliczki(r: Rachunek, d: DaneWplaty) -> Obliczenie:
    # Termin zależy od trybu: uproszczone płaci się miesięcznie, jak miesięczne.
    klucz_terminu = "pit.zaliczka_kwartalna" if d.tryb is TrybZaliczek.KWARTALNE else "pit.zaliczka_miesieczna"
    r.termin(klucz_terminu, r.dzien)
    wczesniej = r.dana("wymagane_wczesniej", "Wymagane w poprzednich okresach roku", d.wymagane_wczesniej, Jednostka.ZL)
    razem = r.dana("wplacone_razem", "Wpłacone za okresy do tego włącznie", d.wplacone_razem, Jednostka.ZL)
    zero = r.zero("zero", "Zero", "zaliczka nie może być ujemna", (PIT_44_15,))
    # Podatek jest tylko tam, gdzie zwykła zaliczka liczy go od początku roku. Przy zawieszeniu i uproszczonej go nie ma.
    podatek: Kwota | None = None
    if d.bez_zaliczki:
        # Zawieszenie albo zwolnienie wyłącza okres, więc próg się nie sprawdza.
        wymagane = r.suma("wymagane", "Wymagane za okres", wczesniej, przepisy=(PIT_44_10, PIT_44_7A))
    elif d.tryb is TrybZaliczek.UPROSZCZONE:
        # Ust. 15 wymienia tylko zaliczki z ust. 3 i 3f do 3h, więc uproszczona nie ma progu.
        if d.zaliczka is None:
            # Zaliczka uproszczona bez kwoty to błąd danych, bo tylko ten tryb ją podaje.
            raise ValueError("Zaliczka uproszczona wymaga kwoty zaliczki za okres.")
        zaliczka = r.dana("zaliczka", "Zaliczka uproszczona za okres", d.zaliczka, Jednostka.ZL)
        wymagane = r.suma("wymagane", "Wymagane za okres", wczesniej, zaliczka, przepisy=(PIT_44_15,))
    else:
        if d.podatek_od_poczatku_roku is None:
            # Brak podatku przy zwykłej zaliczce to błąd programu, bo moduł zawsze go podaje.
            raise ValueError("Zaliczka bez uproszczenia wymaga podatku od początku roku.")
        podatek = r.dana("podatek", "Podatek od początku roku", d.podatek_od_poczatku_roku, Jednostka.ZL)
        wymagane = _wymagane_zwykle(r, podatek, d.wplacone_do_terminu, wczesniej, zero)
    nalezna = r.roznica("nalezna_za_okres", "Zaliczka, którą trzeba wpłacić za okres", wymagane, wczesniej, przepisy=(PIT_44_15,))
    zalegla_surowa = r.roznica("zalegla_surowa", "Wymagane wcześniej pomniejszone o wpłacone", wczesniej, razem, przepisy=(PIT_44_15,))
    zalegla = r.wieksza("zalegla_wczesniejsza", "Zaległe z wcześniejszych okresów", zalegla_surowa, zero, przepisy=(PIT_44_15,))
    do_zaplaty_surowa = r.roznica("do_zaplaty_surowa", "Wymagane pomniejszone o wpłacone", wymagane, razem, przepisy=(PIT_44_15,))
    do_zaplaty = r.wieksza("do_zaplaty", "Do zapłaty", do_zaplaty_surowa, zero, przepisy=(PIT_44_15,))
    if podatek is None:
        powod = _BEZ_ZALICZKI if d.bez_zaliczki else _ZA_ZALICZKE_UPROSZCZONA
        podstawy = (PIT_44_10, PIT_44_7A) if d.bez_zaliczki else (PIT_44_15,)
        dobrowolna = r.zero("dobrowolna", "Możesz wpłacić dobrowolnie", powod, podstawy)
    else:
        dobrowolna_surowa = r.roznica(
            "dobrowolna_surowa", "Podatek pomniejszony o wpłacone i dopłatę", podatek, razem, do_zaplaty, przepisy=(PIT_44_15,)
        )
        dobrowolna = r.wieksza("dobrowolna", "Możesz wpłacić dobrowolnie", dobrowolna_surowa, zero, przepisy=(PIT_44_15,))
    return r.wynik(wymagane, nalezna, zalegla, do_zaplaty, dobrowolna)


def _wymagane_zwykle(r: Rachunek, podatek: Kwota, wplacone_do_terminu: Decimal, wczesniej: Kwota, zero: Kwota) -> Kwota:
    do_terminu = r.dana("wplacone_do_terminu", "Wpłacone do terminu tego okresu", wplacone_do_terminu, Jednostka.ZL)
    roznica_surowa = r.roznica(
        "roznica_do_terminu", "Podatek pomniejszony o wpłaty do terminu", podatek, do_terminu, przepisy=(PIT_44_15,)
    )
    roznica = r.wieksza("roznica_do_progu", "Różnica do progu, nie mniej niż zero", roznica_surowa, zero, przepisy=(PIT_44_15,))
    prog = r.przepis("pit.prog_niewplacania")
    if r.porownaj("mozna_nie_wplacac", "Zaliczkę można nie wpłacać", roznica, Relacja.NIE_WIEKSZE, prog, (PIT_44_15,)):
        return r.suma("wymagane", "Wymagane za okres", wczesniej, przepisy=(PIT_44_15,))
    # Wymagane nigdy nie maleje, więc późniejsza strata nie kasuje zaległej zaliczki.
    return r.wieksza("wymagane", "Wymagane za okres", podatek, wczesniej, przepisy=(PIT_44_15,))


def zaliczki_kwartalne(r: Rachunek, d: DaneKwartalnych) -> Obliczenie:
    if _rozpoczyna(d):
        r.ustal(
            "kwartalne_dozwolone",
            "Zaliczki kwartalne dozwolone",
            True,
            "Działalność rozpoczęta w roku bez wcześniejszej działalności.",
            (PIT_44_3G,),
        )
    elif _maly_podatnik(r, d):
        r.ustal(
            "kwartalne_dozwolone",
            "Zaliczki kwartalne dozwolone",
            True,
            "Mały podatnik: sprzedaż w poprzednim roku nie przekracza limitu.",
            (PIT_44_3G,),
        )
    else:
        raise Odmowa(
            "pit.kwartalne_niedozwolone",
            "Zaliczki kwartalne może płacić mały podatnik albo osoba, która zaczyna działalność.",
            "Wybierz zaliczki miesięczne.",
            pole="sprzedaz_brutto_poprzedni_rok",
            przepisy=(PIT_44_3G, PIT_5A_20),
        )
    r.ustal(
        "wykazac_w_zeznaniu",
        "Wybór zaliczek kwartalnych wykazany w zeznaniu",
        True,
        "Wybór sposobu wpłacania zaliczek podaje się w zeznaniu.",
        (PIT_44_3I,),
    )
    return r.wynik()


def _rozpoczyna(d: DaneKwartalnych) -> bool:
    # Odpowiedź o wcześniejszej działalności liczy się tylko w roku rozpoczęcia, bo wtedy rozstrzyga o rozpoczynającym.
    if d.rozpoczecie.year != d.rok:
        return False
    if d.wczesniejsza_dzialalnosc is None:
        raise Odmowa(
            "pit.brak_odpowiedzi_dzialalnosc",
            "Podaj, czy Ty albo małżonek prowadziliście wcześniej działalność.",
            "Uzupełnij odpowiedź w ustawieniach zaliczek.",
            pole="wczesniejsza_dzialalnosc",
            przepisy=(PIT_22K_11,),
        )
    return not d.wczesniejsza_dzialalnosc


def _maly_podatnik(r: Rachunek, d: DaneKwartalnych) -> bool:
    if d.sprzedaz_brutto_poprzedni_rok is None:
        raise Odmowa(
            "pit.brak_sprzedazy_poprzedniego_roku",
            "Podaj sprzedaż z VAT za poprzedni rok i kurs euro.",
            "Uzupełnij dane w ustawieniach zaliczek.",
            pole="sprzedaz_brutto_poprzedni_rok",
            przepisy=(PIT_5A_20,),
        )
    if d.kurs_euro is None:
        raise Odmowa(
            "pit.brak_sprzedazy_poprzedniego_roku",
            "Podaj sprzedaż z VAT za poprzedni rok i kurs euro.",
            "Uzupełnij dane w ustawieniach zaliczek.",
            pole="kurs_euro",
            przepisy=(PIT_5A_20,),
        )
    limit_eur = r.przepis("pit.maly_podatnik_limit")
    kurs = r.dana("kurs_euro", "Kurs euro NBP z pierwszego dnia roboczego października", d.kurs_euro, Jednostka.ZL_ZA_EUR)
    limit_zl = r.przelicz("limit_zl", "Limit małego podatnika w złotych", limit_eur, kurs, (PIT_5A_20,))
    limit = r.zaokraglij("limit", "Limit w zaokrągleniu do 1000 zł", limit_zl, Zaokraglenie.TYSIAC_ZL_OD_POLOWY, (PIT_5A_20,))
    sprzedaz = r.dana("sprzedaz_poprzedni_rok", "Sprzedaż z VAT w poprzednim roku", d.sprzedaz_brutto_poprzedni_rok, Jednostka.ZL)
    return r.porownaj("sprzedaz_w_limicie", "Sprzedaż nie przekracza limitu", sprzedaz, Relacja.NIE_WIEKSZE, limit, (PIT_5A_20,))


WPLATA_ZALICZKI = Wybor[DaneWplaty](
    klucz="pit.wplata_zaliczki",
    od=OD,
    wiersze=f_osoba(OD, wplata_zaliczki, wplata_zaliczki, None),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

ZALICZKI_KWARTALNE = Wybor[DaneKwartalnych](
    klucz="pit.zaliczki_kwartalne",
    od=OD,
    wiersze=f_osoba(OD, zaliczki_kwartalne, zaliczki_kwartalne, None),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneWplaty] | Wybor[DaneKwartalnych], ...] = (WPLATA_ZALICZKI, ZALICZKI_KWARTALNE)
