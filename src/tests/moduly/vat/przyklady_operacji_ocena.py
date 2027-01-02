"""Przykłady operacji oceny przelewu i prezentów VAT dla wspólnego testu wejść.

Dane są fikcyjne. Przelew na rachunek spoza wykazu odpowiada za VAT dostawcy, gdy wykaz nie został sprawdzony
(art. 117ba § 3 Ordynacji podatkowej), więc przykład odmowy podaje wartość ponad próg 15 000 zł i brak wyniku wykazu.
Ewidencja prezentów na nowej firmie jest pusta.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat.dane_przekazanie import ListaSumOsob
from eliczydlo.moduly.vat.podstawy import (
    OP_117BA_1,
    OP_117BA_3_1,
    OP_117BA_3_2,
    OP_117BA_3_3,
    OP_117BA_3_4,
    OP_117BA_3_5,
    VAT_96_5,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.slad import Kwota, Obliczenie, Ustalenie
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Ocena przelewu i lista prezentów nic nie zapisują, więc przykład nie przygotowuje stanu."""


# Ślad oceny przelewu 10 000 zł od czynnego dostawcy: kwota nie przekracza progu z art. 19 pkt 2 Prawa przedsiębiorców,
# więc transakcja jest poza art. 117ba § 3 pkt 1 Ordynacji i ryzyka nie ma. Wykaz nie jest już brany pod uwagę.
_PROG_PRZELEWU = Kwota(
    klucz="pit.platnosc_prog_rachunku",
    nazwa="Próg jednorazowej wartości transakcji, od którego płatność idzie przez rachunek",
    wartosc=Decimal("15000"),
    jednostka=Jednostka.ZL,
    wzor="z przepisu, obowiązuje od 6.02.2024",
    skladniki=(),
    przepisy=(Podstawa(eli="DU/2018/646", jednostka="art. 19 pkt 2"),),
    zaokraglenie=None,
)
_WARTOSC_PRZELEWU = Kwota(
    klucz="wartosc_transakcji",
    nazwa="Wartość transakcji brutto",
    wartosc=Decimal("10000.00"),
    jednostka=Jednostka.ZL,
    wzor="10 000,00 zł",
    skladniki=(),
    przepisy=(),
    zaokraglenie=None,
)
OBLICZENIE_PRZELEWU = Obliczenie(
    regula="vat.rachunek_spoza_wykazu:rachunek_spoza_wykazu",
    dzien=date(2027, 3, 1),
    kwoty=(_PROG_PRZELEWU, _WARTOSC_PRZELEWU),
    ustalenia=(
        Ustalenie(
            klucz="dostawca_nieczynny",
            nazwa="Dostawca nie jest czynnym podatnikiem VAT",
            wartosc=False,
            opis="Warunek nie wyłącza ryzyka.",
            przepisy=(OP_117BA_1,),
        ),
        Ustalenie(
            klucz="do_progu",
            nazwa="Transakcja nie przekracza progu",
            wartosc=True,
            opis="10 000,00 zł ≤ 15 000,00 zł",
            przepisy=(OP_117BA_3_1,),
            skladniki=(_WARTOSC_PRZELEWU, _PROG_PRZELEWU),
        ),
        Ustalenie(
            klucz="ryzyko",
            nazwa="Możesz odpowiadać za VAT dostawcy",
            wartosc=False,
            opis="Odpowiedzialności nie ma.",
            przepisy=(
                OP_117BA_1,
                OP_117BA_3_1,
                OP_117BA_3_2,
                OP_117BA_3_3,
                OP_117BA_3_4,
                OP_117BA_3_5,
            ),
        ),
    ),
    wyniki=(),
)

# Zgłoszenie po utracie zwolnienia: firma zwolniona od 1.01.2026 traci zwolnienie 16.06.2027, w środę.
# Termin, dzień przed zdarzeniem, to wtorek 15.06.2027 bez przesunięcia (art. 96 ust. 5 pkt 2 ustawy o VAT).
_PODSTAWA_TERMINU_UTRATY = Podstawa(eli="DU/2004/535", jednostka="art. 96 ust. 5 pkt 2")
OBLICZENIE_VAT_R_UTRATY = Obliczenie(
    regula="vat.vat_r:vat_r",
    dzien=date(2027, 6, 16),
    kwoty=(),
    ustalenia=(
        Ustalenie(
            klucz="obowiazek",
            nazwa="Trzeba złożyć zgłoszenie",
            wartosc=True,
            opis="Zdarzenie wymaga zgłoszenia VAT-R albo jego aktualizacji.",
            przepisy=(VAT_96_5,),
        ),
        Ustalenie(
            klucz="rodzaj_zgloszenia",
            nazwa="Co złożyć",
            wartosc="aktualizacja VAT-R",
            opis="Rodzaj zależy od tego, czy firma jest już zarejestrowana.",
            przepisy=(VAT_96_5,),
        ),
        Ustalenie(
            klucz="vat.vat_r_utrata_zwolnienia",
            nazwa="Termin aktualizacji VAT-R przed utratą zwolnienia",
            wartosc=date(2027, 6, 15),
            opis="Dzień po przesunięciu.",
            przepisy=(_PODSTAWA_TERMINU_UTRATY,),
        ),
        Ustalenie(
            klucz="vat.vat_r_utrata_zwolnienia.ustawowy",
            nazwa="Termin aktualizacji VAT-R przed utratą zwolnienia, dzień ustawowy",
            wartosc=date(2027, 6, 15),
            opis="Dzień ustawowy.",
            przepisy=(_PODSTAWA_TERMINU_UTRATY,),
        ),
    ),
    wyniki=(),
)


PRZYKLADY_OCENA: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="vat.przelew_ocen",
        opis="Przelew 20 000 zł na rachunek spoza wykazu, wykaz nie został sprawdzony: odmowa, bo nie wiadomo, "
        "czy rachunek jest w wykazie.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dostawca_czynny", "tak"),
            ("kontrahent_przedsiebiorca", "tak"),
            ("wartosc_transakcji", "20000.00"),
            ("wykaz", "NIE_SPRAWDZONO"),
            ("mpp", "nie"),
            ("rozlicza_nabywca", "nie"),
            ("rachunek_banku_z_informacja", "nie"),
            ("zlecenie", "2027-03-01"),
            ("pierwsza_zaplata", "2027-03-01"),
            ("zawiadomienie", ""),
        ),
        wynik=None,
        kod_odmowy="vat.wykaz_nieznany",
    ),
    PrzykladOperacji(
        klucz="vat.przelew_ocen",
        opis="Przelew 10 000 zł od czynnego dostawcy na rachunek spoza wykazu: transakcja nie przekracza "
        "15 000 zł, więc nie ma ryzyka.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dostawca_czynny", "tak"),
            ("kontrahent_przedsiebiorca", "tak"),
            ("wartosc_transakcji", "10000.00"),
            ("wykaz", "NIE_MA"),
            ("mpp", "nie"),
            ("rozlicza_nabywca", "nie"),
            ("rachunek_banku_z_informacja", "nie"),
            ("zlecenie", "2027-03-01"),
            ("pierwsza_zaplata", "2027-03-01"),
            ("zawiadomienie", ""),
        ),
        wynik=OBLICZENIE_PRZELEWU,
    ),
    PrzykladOperacji(
        klucz="vat.vat_r_termin",
        opis="Utrata zwolnienia 1 czerwca 1999 r., przed założeniem firmy: odmowa, firma nie ma cech na ten dzień.",
        przygotuj=_bez_stanu,
        teksty=(("zdarzenie", "UTRATA_ZWOLNIENIA"), ("dzien", "1999-06-01")),
        wynik=None,
        kod_odmowy="firma.brak_cech",
    ),
    PrzykladOperacji(
        klucz="vat.vat_r_termin",
        opis="Utrata zwolnienia 16 czerwca 2027 r. u firmy zwolnionej z VAT: trzeba złożyć aktualizację VAT-R "
        "do 15 czerwca 2027 r.",
        przygotuj=_bez_stanu,
        teksty=(("zdarzenie", "UTRATA_ZWOLNIENIA"), ("dzien", "2027-06-16")),
        wynik=OBLICZENIE_VAT_R_UTRATY,
    ),
    PrzykladOperacji(
        klucz="vat.prezenty",
        opis="Prezenty osób za 2027 rok na nowej firmie: lista jest pusta.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2027"),),
        wynik=ListaSumOsob(wiersze=()),
    ),
)
