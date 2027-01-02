"""Reguła utraty zwolnienia inwestycji: kwota do zapłaty po utracie i termin jej zapłaty."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_inwestycje import PodstawaZwolnienia
from eliczydlo.moduly.pit.dane_inwestycje_utrata import DaneUtratyInwestycji
from eliczydlo.moduly.pit.podstawy import PIT_8_2, PIT_21_5C
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_spolka
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Utrata liczy się od 1.01.2026, tak jak zwolnienia, których dotyczy.
OD = date(2026, 1, 1)

# Klucz, pod którym reguła zapisuje termin zapłaty. Usługa czyta termin z obliczenia po tym kluczu.
KLUCZ_TERMINU = "termin_utraty"

KODY_ODMOW: tuple[str, ...] = (
    "pit.sse_utrata_od_2027",
    "pit.inwestycja_utrata_ryczalt",
)


def utrata_inwestycji(r: Rachunek, d: DaneUtratyInwestycji) -> Obliczenie:
    rok = d.dzien_utraty.year
    # Od 2027 r. ustawa mówi tylko o uchyleniu decyzji o wsparciu, więc zezwolenia strefowego nie ma jak rozliczyć.
    if d.podstawa is PodstawaZwolnienia.SSE and not r.obowiazuje("pit.sse_okres"):
        raise Odmowa(
            kod="pit.sse_utrata_od_2027",
            komunikat="Od 2027 roku ustawa nie mówi, jak rozliczyć cofnięte zezwolenie strefowe.",
            co_dalej="Zapytaj doradcę przed zapłatą.",
            pole="dzien_utraty",
            przepisy=(PIT_21_5C,),
        )
    if d.jedna_decyzja_albo_osobne_ksiegi:
        # Podatek niezapłacony od dochodu z tej decyzji to cała kwota do zapłaty.
        niezaplacony = r.dana(
            "podatek_niezaplacony", "Podatek niezapłacony od dochodu z decyzji", d.podatek_niezaplacony, Jednostka.ZL
        )
        do_zaplaty = r.suma("do_zaplaty", "Podatek do zapłaty", niezaplacony, przepisy=(PIT_21_5C,))
    else:
        # Bez osobnych ksiąg podatek liczy się z najwyższej pomocy przypadającej na udział wspólnika.
        pomoc = r.dana("max_pomoc", "Najwyższa pomoc publiczna firmy", d.max_pomoc, Jednostka.ZL)
        licznik = r.dana(
            "udzial_licznik", "Licznik udziału w dniu utraty", Decimal(d.udzial_licznik), Jednostka.ULAMEK
        )
        mianownik = r.dana(
            "udzial_mianownik", "Mianownik udziału w dniu utraty", Decimal(d.udzial_mianownik), Jednostka.ULAMEK
        )
        udzial = r.proporcja(
            "pomoc_udzialu", "Pomoc przypadająca na udział", pomoc, licznik, mianownik, przepisy=(PIT_21_5C, PIT_8_2)
        )
        do_zaplaty = r.zaokraglij(
            "do_zaplaty",
            "Podatek do zapłaty, zaokrąglony do grosza",
            udzial,
            Zaokraglenie.GROSZ_OD_POLOWY,
            (PIT_21_5C, PIT_8_2),
        )
    if d.dzien_utraty.month == 12:
        # Utrata w grudniu płaci się w zeznaniu za rok, więc termin jest zeznaniowy, a nie zaliczkowy.
        zeznanie = "pit.zeznanie_liniowe" if r.cechy.opodatkowanie is Opodatkowanie.LINIOWY else "pit.zeznanie_skala_termin"
        r.termin(zeznanie, date(rok, 12, 31), jako=KLUCZ_TERMINU, wersja_na=date(rok + 1, 4, 30))
    else:
        nastepny = r.poczatek_nastepnego_miesiaca(
            "nastepny_miesiac", "Pierwszy dzień miesiąca po utracie", d.dzien_utraty, ()
        )
        if d.wplaty_kwartalne:
            # Kwartał zawierający następny miesiąc, bo za cały kwartał płaci się zaliczkę od jego końca.
            koniec_kwartalu = ((nastepny.month - 1) // 3 + 1) * 3
            koniec = r.koniec_miesiaca(
                "koniec_okresu",
                "Koniec kwartału zawierającego następny miesiąc",
                date(nastepny.year, koniec_kwartalu, 1),
                (),
            )
            zaliczka = "pit.zaliczka_kwartalna"
        else:
            koniec = r.koniec_miesiaca("koniec_okresu", "Koniec następnego miesiąca", nastepny, ())
            zaliczka = "pit.zaliczka_miesieczna"
        r.termin(zaliczka, koniec, jako=KLUCZ_TERMINU)
    return r.wynik(do_zaplaty)


def _brak_ryczaltu() -> Brak:
    # Ust. 5c odsyła do zaliczek, których ryczałtowiec nie płaci, więc ustawa nie daje terminu.
    return Brak(
        gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
        stan=Stan.NIEOBSLUGIWANE,
        kod="pit.inwestycja_utrata_ryczalt",
        komunikat="Ustawa nie podaje terminu zapłaty dla ryczałtu.",
        co_dalej="Zapytaj doradcę, kiedy zapłacić ten podatek.",
        okno=Okno(OD, None),
        przepisy=(PIT_21_5C,),
    )


WYBOR_UTRATY = Wybor[DaneUtratyInwestycji](
    klucz="pit.inwestycja_utrata",
    od=OD,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)), utrata_inwestycji, Okno(OD, None)),
        _brak_ryczaltu(),
        brak_spolka(OD),
        brak_nie_osoba(OD),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneUtratyInwestycji], ...] = (WYBOR_UTRATY,)
