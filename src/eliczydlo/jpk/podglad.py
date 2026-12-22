"""Podgląd JPK_V7M(3) i UPO z samego pliku oraz kontrola deklaracji wobec ewidencji.

Moduł czyta WYŁĄCZNIE bajty pliku: nie zna bazy, konfiguracji ani rejestrów.
Dzięki temu ten sam podgląd służy plikowi wygenerowanemu przez program i plikowi
wskazanemu przez użytkownika (pobranemu z archiwum albo z innego programu), a
okno, strona i wiersz poleceń pokazują to samo.

Kontrola polega na zasadach z objaśnień MF do wzoru JPK_V7M(3): adnotacji
schemy `JPK_V7M(3)_schemat.xsd` (v1-0E) i broszury „JPK_VAT z deklaracją
[JPK_V7M(3), JPK_V7K(3)]” (styczeń 2026):

* pole P_n jest „zbiorczą wysokością ... wykazaną w K_n”, więc ma się równać
  sumie K_n z wierszy ewidencji sprzedaży zaokrąglonej do pełnego złotego tak
  samo jak generator (`jpk.dane.pole_deklaracji`); brakujące pole opcjonalne
  liczy się jak zero;
* w deklaracji nie uwzględnia się faktur oznaczonych FP (broszura, str. 58),
  więc wiersze `TypDokumentu = FP` omija się w sumach do kontroli pól P_ i w
  `PodatekNalezny`, ale liczy się je w `LiczbaWierszySprzedazy`;
* P_37, P_38 i P_48 są sumami innych pól P_ (adnotacje schemy);
* `SprzedazCtrl` i `ZakupCtrl` mają się zgadzać z liczbą wierszy i sumami K_
  wyliczonymi z ewidencji (tabele 9 i 12 broszury).

Pól P_51, P_53 i P_62 nie sprawdzamy: broszura 2026 podaje tylko ich nazwy,
bez wzorów, więc każdy wzór byłby domysłem programu. Każda rozbieżność to jedno
zdanie w `PodgladJPK.rozbieznosci`; pusta krotka znaczy zgodność.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from lxml import etree

from eliczydlo.bledy import VatJpkError
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.jpk.dane import pole_deklaracji


#: Nazwy pól deklaracji według objaśnień MF do wzoru: adnotacje
#: `xsd:documentation` schemy JPK_V7M(3) v1-0E z `core/schematy_xsd/`.
NAZWY_POL: dict[str, str] = {
    "P_10": "Wysokość podstawy opodatkowania z tytułu dostawy towarów oraz świadczenia usług na terytorium kraju, zwolnionych od podatku",
    "P_20": "Wysokość podatku należnego z tytułu dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 22% albo 23%, oraz korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "P_30": "Wysokość podatku należnego z tytułu importu usług nabywanych od podatników podatku od wartości dodanej, do których stosuje się art. 28b ustawy",
    "P_40": "Wartość netto z tytułu nabycia towarów i usług zaliczanych u podatnika do środków trwałych",
    "P_50": "Wysokość podatku objęta zaniechaniem poboru",
    "P_60": "Wysokość zwrotu do zaliczenia na poczet przyszłych zobowiązań podatkowych",
    "P_11": "Wysokość podstawy opodatkowania z tytułu dostawy towarów oraz świadczenia usług poza terytorium kraju",
    "P_12": "Wysokość podstawy opodatkowania z tytułu świadczenia usług, o których mowa w art. 100 ust. 1 pkt 4 ustawy",
    "P_13": "Wysokość podstawy opodatkowania z tytułu dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 0%",
    "P_14": "Wysokość podstawy opodatkowania z tytułu dostawy towarów, o której mowa w art. 129 ustawy",
    "P_15": "Wysokość podstawy opodatkowania z tytułu dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 5%, oraz korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "P_16": "Wysokość podatku należnego z tytułu dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 5%, oraz korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "P_17": "Wysokość podstawy opodatkowania z tytułu dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 7% albo 8%, oraz korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "P_18": "Wysokość podatku należnego z tytułu dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 7% albo 8%, oraz korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "P_19": "Wysokość podstawy opodatkowania z tytułu dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 22% albo 23%, oraz korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "P_21": "Wysokość podstawy opodatkowania z tytułu wewnątrzwspólnotowej dostawy towarów",
    "P_22": "Wysokość podstawy opodatkowania z tytułu eksportu towarów",
    "P_23": "Wysokość podstawy opodatkowania z tytułu wewnątrzwspólnotowego nabycia towarów",
    "P_24": "Wysokość podatku należnego z tytułu wewnątrzwspólnotowego nabycia towarów",
    "P_25": "Wysokość podstawy opodatkowania z tytułu importu towarów rozliczanego zgodnie z art. 33a ustawy",
    "P_26": "Wysokość podatku należnego z tytułu importu towarów rozliczanego zgodnie z art. 33a ustawy",
    "P_27": "Wysokość podstawy opodatkowania z tytułu importu usług, z wyłączeniem usług nabywanych od podatników podatku od wartości dodanej, do których stosuje się art. 28b ustawy",
    "P_28": "Wysokość podatku należnego z tytułu importu usług, z wyłączeniem usług nabywanych od podatników podatku od wartości dodanej, do których stosuje się art. 28b ustawy",
    "P_29": "Wysokość podstawy opodatkowania z tytułu importu usług nabywanych od podatników podatku od wartości dodanej, do których stosuje się art. 28b ustawy",
    "P_31": "Wysokość podstawy opodatkowania z tytułu dostawy towarów, dla których podatnikiem jest nabywca zgodnie z art. 17 ust. 1 pkt 5 ustawy",
    "P_32": "Wysokość podatku należnego z tytułu dostawy towarów, dla których podatnikiem jest nabywca zgodnie z art. 17 ust. 1 pkt 5 ustawy",
    "P_33": "Wysokość podatku należnego od towarów objętych spisem z natury, o którym mowa w art. 14 ust. 5 ustawy",
    "P_34": "Wysokość zwrotu odliczonej lub zwróconej kwoty wydanej na zakup kas rejestrujących, o którym mowa w art. 111 ust. 6 ustawy",
    "P_35": "Wysokość podatku należnego od wewnątrzwspólnotowego nabycia środków transportu, wykazana w wysokości podatku należnego z tytułu określonego w P_24, podlegająca wpłacie w terminie, o którym mowa w art. 103 ust. 3, w związku z ust. 4 ustawy",
    "P_36": "Wysokość podatku od wewnątrzwspólnotowego nabycia towarów, o których mowa w art. 103 ust. 5aa ustawy, podlegająca wpłacie w terminach, o których mowa w art. 103 ust. 5a i 5ac ustawy",
    "P_360": "Wysokość podatku od niezwróconej kaucji pobranej za produkty w opakowaniach na napoje objęte systemem kaucyjnym, podlegająca wpłacie przez podmiot reprezentujący, o którym mowa w art. 17b ustawy",
    "P_37": "Łączna wysokość podstawy opodatkowania. Suma kwot z P_10, P_11, P_13, P_15, P_17, P_19, P_21, P_22, P_23, P_25, P_27, P_29, P_31",
    "P_38": "Łączna wysokość podatku należnego. Suma kwot z P_16, P_18, P_20, P_24, P_26, P_28, P_30, P_32, P_33, P_34 pomniejszona o kwotę z P_35, P_36 i P_360",
    "P_39": "Wysokość nadwyżki podatku naliczonego nad należnym z poprzedniej deklaracji",
    "P_41": "Wysokość podatku naliczonego z tytułu nabycia towarów i usług zaliczanych u podatnika do środków trwałych",
    "P_42": "Wartość netto z tytułu nabycia pozostałych towarów i usług",
    "P_43": "Wysokość podatku naliczonego z tytułu nabycia pozostałych towarów i usług",
    "P_44": "Wysokość podatku naliczonego z tytułu korekty podatku naliczonego od nabycia towarów i usług zaliczanych u podatnika do środków trwałych",
    "P_45": "Wysokość podatku naliczonego z tytułu korekty podatku naliczonego od nabycia pozostałych towarów i usług",
    "P_46": "Wysokość podatku naliczonego z tytułu korekty podatku naliczonego, o której mowa w art. 89b ust. 1 ustawy",
    "P_47": "Wysokość podatku naliczonego z tytułu korekty podatku naliczonego, o której mowa w art. 89b ust. 4 ustawy",
    "P_48": "Łączna wysokość podatku naliczonego do odliczenia. Suma kwot z P_39, P_41, P_43, P_44, P_45, P_46 i P_47",
    "P_49": "Kwota wydana na zakup kas rejestrujących, do odliczenia w danym okresie rozliczeniowym pomniejszająca wysokość podatku należnego",
    "P_51": "Wysokość podatku podlegająca wpłacie do urzędu skarbowego",
    "P_52": "Kwota wydana na zakup kas rejestrujących, do odliczenia w danym okresie rozliczeniowym przysługująca do zwrotu w danym okresie rozliczeniowym lub powiększająca wysokość podatku naliczonego do przeniesienia na następny okres rozliczeniowy",
    "P_53": "Wysokość nadwyżki podatku naliczonego nad należnym",
    "P_54": "Wysokość nadwyżki podatku naliczonego nad należnym do zwrotu na rachunek wskazany przez podatnika",
    "P_540": "Zwrot na rachunek rozliczeniowy podatnika w terminie 15 dni: 1 - tak",
    "P_55": "Zwrot na rachunek VAT podatnika w terminie 25 dni: 1 - tak",
    "P_56": "Zwrot na rachunek rozliczeniowy podatnika w terminie 25 dni (art. 87 ust. 6 ustawy): 1 - tak",
    "P_560": "Zwrot na rachunek rozliczeniowy podatnika w terminie 40 dni: 1 - tak",
    "P_58": "Zwrot na rachunek rozliczeniowy podatnika w terminie 180 dni: 1 - tak",
    "P_59": "Zaliczenie zwrotu podatku na poczet przyszłych zobowiązań podatkowych: 1 - tak",
    "P_61": "Rodzaj przyszłego zobowiązania podatkowego",
    "P_62": "Wysokość nadwyżki podatku naliczonego nad należnym do przeniesienia na następny okres rozliczeniowy",
    "P_63": "Podatnik wykonywał w okresie rozliczeniowym czynności, o których mowa w art. 119 ustawy: 1 - tak",
    "P_64": "Podatnik wykonywał w okresie rozliczeniowym czynności, o których mowa w art. 120 ust. 4 lub 5 ustawy: 1 - tak",
    "P_65": "Podatnik wykonywał w okresie rozliczeniowym czynności, o których mowa w art. 122 ustawy: 1 - tak",
    "P_66": "Podatnik wykonywał w okresie rozliczeniowym czynności, o których mowa w art. 136 ustawy: 1 - tak",
    "P_660": "Podatnik ułatwiał w okresie rozliczeniowym dokonanie czynności, o których mowa w art. 109b ust. 4 ustawy: 1 - tak",
    "P_67": "Podatnik korzysta z obniżenia zobowiązania podatkowego, o którym mowa w art. 108d ustawy: 1 - tak",
    "P_68": "Wysokość korekty podstawy opodatkowania, o której mowa w art. 89a ust. 1 ustawy",
    "P_69": "Wysokość korekty podatku należnego, o której mowa w art. 89a ust. 1 ustawy",
    "P_ORDZU": "Uzasadnienie przyczyn złożenia korekty",
}

#: Nazwy kolumn ewidencji z tej samej schemy.
NAZWY_K: dict[str, str] = {
    "K_10": "Wysokość podstawy opodatkowania wynikająca z dostawy towarów oraz świadczenia usług na terytorium kraju, zwolnionych od podatku",
    "K_20": "Wysokość podatku należnego wynikająca z dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 22% albo 23%, z uwzględnieniem korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "K_30": "Wysokość podatku należnego wynikająca z importu usług nabywanych od podatników podatku od wartości dodanej, do których stosuje się art. 28b ustawy",
    "K_40": "Wartość netto wynikająca z nabycia towarów i usług zaliczanych u podatnika do środków trwałych",
    "K_11": "Wysokość podstawy opodatkowania wynikająca z dostawy towarów oraz świadczenia usług poza terytorium kraju",
    "K_12": "Wysokość podstawy opodatkowania wynikająca ze świadczenia usług, o których mowa w art. 100 ust. 1 pkt 4 ustawy",
    "K_13": "Wysokość podstawy opodatkowania wynikająca z dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 0%",
    "K_14": "Wysokość podstawy opodatkowania wynikająca z dostawy towarów, o której mowa w art. 129 ustawy",
    "K_15": "Wysokość podstawy opodatkowania wynikająca z dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 5%, z uwzględnieniem korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "K_16": "Wysokość podatku należnego wynikająca z dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 5%, z uwzględnieniem korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "K_17": "Wysokość podstawy opodatkowania wynikająca z dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 7% albo 8%, z uwzględnieniem korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "K_18": "Wysokość podatku należnego wynikająca z dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 7% albo 8%, z uwzględnieniem korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "K_19": "Wysokość podstawy opodatkowania wynikająca z dostawy towarów oraz świadczenia usług na terytorium kraju, opodatkowanych stawką 22% albo 23%, z uwzględnieniem korekty dokonanej zgodnie z art. 89a ust. 1 i 4 ustawy",
    "K_21": "Wysokość podstawy opodatkowania wynikająca z wewnątrzwspólnotowej dostawy towarów, o której mowa w art. 13 ust. 1 i 3 ustawy",
    "K_22": "Wysokość podstawy opodatkowania wynikająca z eksportu towarów",
    "K_23": "Wysokość podstawy opodatkowania wynikająca z wewnątrzwspólnotowego nabycia towarów",
    "K_24": "Wysokość podatku należnego wynikająca z wewnątrzwspólnotowego nabycia towarów",
    "K_25": "Wysokość podstawy opodatkowania wynikająca z importu towarów rozliczanego zgodnie z art. 33a ustawy, potwierdzona zgłoszeniem celnym lub deklaracją importową, o której mowa w art. 33b ustawy",
    "K_26": "Wysokość podatku należnego wynikająca z importu towarów rozliczanego zgodnie z art. 33a ustawy, potwierdzona zgłoszeniem celnym lub deklaracją importową, o której mowa w art. 33b ustawy",
    "K_27": "Wysokość podstawy opodatkowania wynikająca z importu usług, z wyłączeniem usług nabywanych od podatników podatku od wartości dodanej, do których stosuje się art. 28b ustawy",
    "K_28": "Wysokość podatku należnego wynikająca z importu usług, z wyłączeniem usług nabywanych od podatników podatku od wartości dodanej, do których stosuje się art. 28b ustawy",
    "K_29": "Wysokość podstawy opodatkowania wynikająca z importu usług nabywanych od podatników podatku od wartości dodanej, do których stosuje się art. 28b ustawy",
    "K_31": "Wysokość podstawy opodatkowania wynikająca z dostawy towarów, dla których podatnikiem jest nabywca zgodnie z art. 17 ust. 1 pkt 5 ustawy",
    "K_32": "Wysokość podatku należnego wynikająca z dostawy towarów, dla których podatnikiem jest nabywca zgodnie z art. 17 ust. 1 pkt 5 ustawy",
    "K_33": "Wysokość podatku należnego od towarów objętych spisem z natury, o którym mowa w art. 14 ust. 5 ustawy",
    "K_34": "Wysokość zwrotu odliczonej lub zwróconej kwoty wydanej na zakup kas rejestrujących, o którym mowa w art. 111 ust. 6 ustawy",
    "K_35": "Wysokość podatku należnego od wewnątrzwspólnotowego nabycia środków transportu, wykazana w wysokości podatku należnego z tytułu wewnątrzwspólnotowego nabycia towarów, podlegająca wpłacie w terminie, o którym mowa w art. 103 ust. 3, w związku z ust. 4 ustawy",
    "K_36": "Wysokość podatku należnego od wewnątrzwspólnotowego nabycia towarów, o których mowa w art. 103 ust. 5aa ustawy, podlegająca wpłacie w terminie, o którym mowa w art. 103 ust. 5a i 5ac ustawy",
    "K_360": "Wysokość podatku od niezwróconej kaucji pobranej za produkty w opakowaniach na napoje objęte systemem kaucyjnym, podlegająca wpłacie przez podmiot reprezentujący, o którym mowa w art. 17b ustawy",
    "K_41": "Wysokość podatku naliczonego przysługująca do odliczenia z podstaw określonych w art. 86 ust. 2 ustawy, na warunkach określonych w ustawie wynikająca z nabycia towarów i usług zaliczanych u podatnika do środków trwałych",
    "K_42": "Wartość netto wynikająca z nabycia pozostałych towarów i usług",
    "K_43": "Wysokość podatku naliczonego przysługująca do odliczenia z podstaw określonych w art. 86 ust. 2 ustawy, na warunkach określonych w ustawie wynikająca z nabycia pozostałych towarów i usług",
    "K_44": "Wysokość podatku naliczonego wynikająca z korekt podatku naliczonego, o których mowa w art. 90a-90c oraz art. 91 ustawy, z tytułu nabycia towarów i usług zaliczanych u podatnika do środków trwałych",
    "K_45": "Wysokość podatku naliczonego wynikająca z korekt podatku naliczonego, o których mowa w art. 90a-90c oraz art. 91 ustawy, z tytułu nabycia pozostałych towarów i usług",
    "K_46": "Wysokość podatku naliczonego wynikająca z korekty podatku naliczonego, o której mowa w art. 89b ust. 1 ustawy",
    "K_47": "Wysokość podatku naliczonego wynikająca z korekty podatku naliczonego, o której mowa w art. 89b ust. 4 ustawy",
}

#: Pola, których wartość jest sumą innych pól P_ (adnotacje schemy).
_SUMY_POL: dict[str, tuple[str, ...]] = {
    "P_37": (
        "P_10", "P_11", "P_13", "P_15", "P_17", "P_19", "P_21", "P_22", "P_23",
        "P_25", "P_27", "P_29", "P_31",
    ),
    "P_38": ("P_16", "P_18", "P_20", "P_24", "P_26", "P_28", "P_30", "P_32", "P_33", "P_34"),
    "P_48": ("P_39", "P_41", "P_43", "P_44", "P_45", "P_46", "P_47"),
}
#: Co odjemuje się od sumy pola złożonego: P_38 pomniejsza się o P_35, P_36, P_360.
_ODEJMOWANE_POLA: dict[str, tuple[str, ...]] = {
    "P_38": ("P_35", "P_36", "P_360"),
}
#: Kolumny sumowane w sumach kontrolnych (broszura, tabele 9 i 12).
_PODATEK_NALEZNY_K = (
    "K_16", "K_18", "K_20", "K_24", "K_26", "K_28", "K_30", "K_32", "K_33", "K_34",
)
_PODATEK_NALEZNY_ODEJMOWANE_K = ("K_35", "K_36", "K_360")
_PODATEK_NALICZONY_K = ("K_41", "K_43", "K_44", "K_45", "K_46", "K_47")
#: Podstawy netto sumowane w podglądzie jako „suma sprzedaży” i „suma zakupu”.
_SPRZEDAZ_NETTO_K = (
    "K_10", "K_11", "K_13", "K_15", "K_17", "K_19", "K_21", "K_22", "K_23", "K_25",
    "K_27", "K_29", "K_31",
)
_ZAKUP_NETTO_K = ("K_40", "K_42")
#: Pola wyboru („1 - tak”): pokazujemy „1”, nie liczymy jak kwoty.
_POLA_WYBORU = frozenset(
    {"P_540", "P_55", "P_56", "P_560", "P_58", "P_59", "P_63", "P_64", "P_65",
     "P_66", "P_660", "P_67"}
)
#: Pola tekstowe.
_POLA_TEKSTOWE = frozenset({"P_61", "P_ORDZU"})
#: Pola UPO, bez których plik nie jest UPO: to one są dowodem złożenia.
_WYMAGANE_UPO = frozenset({"Numer referencyjny", "Data i czas wpływu", "Skrót złożonego dokumentu"})
_ZERO = Decimal("0")
#: Zdanie przy deklaracji kwartalnej w pliku za ostatni miesiąc kwartału.
_KONTROLA_KWARTALNA = (
    "Kwoty deklaracji kwartalnej (P_) pokrywają trzy miesiące kwartału, więc nie są "
    "porównywane z ewidencją tego miesiąca. Kontrola obejmuje sumy P_37, P_38 i P_48 "
    "oraz sumy kontrolne ewidencji."
)


@dataclass(frozen=True)
class PoleDeklaracji:
    """Jedno pole części deklaracyjnej: wartość z pliku i wynik kontroli."""

    kod: str
    nazwa: str
    #: Napis do pokazania (kwota w złotych, „1” wyboru, tekst); pusty, gdy
    #: pola opcjonalnego nie ma w pliku.
    wartosc: str
    #: Suma z ewidencji albo suma pól P_, którą pole ma się równać; pusty,
    #: gdy pola nie sprawdzano.
    wyliczono: str
    #: `None` — pola nie sprawdzano (P_39, P_49, wybory zwrotu itp.).
    zgodne: bool | None


@dataclass(frozen=True)
class SumaKontrolna:
    """Jeden wiersz `SprzedazCtrl` albo `ZakupCtrl` wobec liczb wyliczonych
    z wierszy ewidencji."""

    nazwa: str
    w_pliku: str
    wyliczono: str
    zgodne: bool


@dataclass(frozen=True)
class SumaK:
    """Suma jednej kolumny K_ z wierszy ewidencji (w sprzedaży bez wierszy FP)."""

    kod: str
    nazwa: str
    kwota: Decimal


@dataclass(frozen=True)
class PodgladJPK:
    """Wynik przejrzenia pliku JPK_V7M(3): wszystko, co pokazują okno, strona
    i wiersz poleceń, w postaci gotowych napisów."""

    #: (nazwa pola, wartość) nagłówka dokumentu i nagłówka deklaracji.
    naglowek: tuple[tuple[str, str], ...]
    #: (nazwa pola, wartość) elementu `Podmiot1` (NIP, nazwa, e-mail...).
    podmiot: tuple[tuple[str, str], ...]
    deklaracja: tuple[PoleDeklaracji, ...]
    sumy_kontrolne: tuple[SumaKontrolna, ...]
    #: Sumy kolumn K_ różne od zera.
    sumy_k: tuple[SumaK, ...]
    liczba_wierszy_sprzedazy: int
    liczba_wierszy_zakupow: int
    #: Wiersze sprzedaży z oznaczeniem FP: są w liczbie wierszy, nie ma ich
    #: w deklaracji ani w `PodatekNalezny`.
    liczba_fp: int
    suma_netto_sprzedazy: Decimal
    suma_netto_zakupu: Decimal
    #: Zdania o rozbieżnościach; pusta krotka znaczy zgodność.
    rozbieznosci: tuple[str, ...]
    #: Zdanie o udziale zapłat MPP w podatku naliczonym (art. 108c ust. 2), niezależnie od zwrotu na rachunek VAT. Wylicza je usługa
    #: z bazy, nie plik, więc `None` także tam, gdzie podgląd idzie z samych bajtów.
    udzial_108c: str | None = None
    #: Zdanie o tym, że deklaracja kwartalna nie jest porównywana z ewidencją miesiąca; `None` poza takim plikiem.
    kontrola_kwartalna: str | None = None
    #: Pola P_ z wartością w pliku, których kontrola nie objęła (`zgodne is None`: brak wzoru w programie
    #: albo deklaracja kwartalna). Komunikat je wymienia, bo „zgadza się” dotyczyłoby tylko reszty.
    nie_objete: tuple[str, ...] = ()

    @property
    def zgodne(self) -> bool:
        return not self.rozbieznosci

    def tekst(self) -> str:
        """Cały podgląd jako tekst do wiersza poleceń i dziennika."""
        wiersze = ["Nagłówek:"]
        wiersze.extend(f"  {nazwa}: {wartosc}" for nazwa, wartosc in self.naglowek)
        wiersze.append("Podmiot:")
        wiersze.extend(f"  {nazwa}: {wartosc}" for nazwa, wartosc in self.podmiot)
        if self.deklaracja:
            wiersze.append("Część deklaracyjna (kwoty w złotych):")
            for pole in self.deklaracja:
                wiersz = f"  {pole.kod} {pole.nazwa}: {pole.wartosc or '(brak)'}"
                if pole.zgodne is True:
                    wiersz += f" = {pole.wyliczono}"
                elif pole.zgodne is False:
                    wiersz += f" != {pole.wyliczono}"
                wiersze.append(wiersz)
        else:
            # JPK_V7K za miesiąc 1 albo 2 kwartału: schemat nie ma Deklaracji.
            wiersze.append(
                "Część deklaracyjna: plik JPK_V7K za miesiąc inny niż ostatni "
                "kwartału zawiera tylko ewidencję; deklaracja kwartalna pójdzie "
                "w pliku za ostatni miesiąc kwartału (art. 99 ust. 2 ustawy o VAT)."
            )
        if self.kontrola_kwartalna:
            wiersze.append(self.kontrola_kwartalna)
        if self.udzial_108c:
            wiersze.append(self.udzial_108c)
        wiersze.append("Sumy kontrolne ewidencji:")
        wiersze.extend(
            f"  {s.nazwa}: w pliku {s.w_pliku}, wyliczono {s.wyliczono}"
            for s in self.sumy_kontrolne
        )
        wiersze.append("Sumy ewidencji:")
        wiersze.extend(f"  {k.kod} {k.nazwa}: {formatuj_kwote(k.kwota)} zł" for k in self.sumy_k)
        if self.liczba_fp:
            wiersze.append(
                f"Wiersze sprzedaży z oznaczeniem FP: {self.liczba_fp} (poza deklaracją "
                "i podatkiem należnym z ewidencji)"
            )
        if self.zgodne:
            wiersze.append("Kontrola: sprawdzone pola P_ i sumy kontrolne zgadzają się z ewidencją.")
        else:
            wiersze.append("Kontrola: ROZBIEŻNOŚCI:")
            wiersze.extend(f"  - {r}" for r in self.rozbieznosci)
        if self.nie_objete:
            wiersze.append("Pola w pliku, których kontrola nie objęła (program nie zna ich wzoru):")
            wiersze.extend(f"  - {p}" for p in self.nie_objete)
        return "\n".join(wiersze)


@dataclass(frozen=True)
class PodgladUPO:
    """Urzędowe poświadczenie odbioru e-Deklaracji jako gotowe napisy."""

    #: (nazwa pola, wartość) w kolejności UPO.
    pola: tuple[tuple[str, str], ...]
    #: Napis ponad polami, gdy UPO nie jest złożeniem (bramka testowa MF).
    uwaga: str | None = None

    @property
    def numer_referencyjny(self) -> str:
        return _wartosc_pola(self.pola, "Numer referencyjny")

    @property
    def data_wplyniecia(self) -> str:
        return _wartosc_pola(self.pola, "Data i czas wpływu")

    @property
    def skrot_dokumentu(self) -> str:
        return _wartosc_pola(self.pola, "Skrót złożonego dokumentu")

    def tekst(self) -> str:
        wiersze: list[str] = [self.uwaga] if self.uwaga else []
        wiersze.extend(f"{n}: {w}" for n, w in self.pola)
        return "\n".join(wiersze)


def _wartosc_pola(pola: tuple[tuple[str, str], ...], nazwa: str) -> str:
    for n, w in pola:
        if n == nazwa:
            return w
    return ""


def _lokalna(nazwa: object) -> str:
    return etree.QName(nazwa).localname if isinstance(nazwa, str) else ""


def _dzieci(element: etree._Element, nazwa: str) -> list[etree._Element]:
    return [d for d in element if _lokalna(d.tag) == nazwa]


def _dziecko(element: etree._Element | None, nazwa: str) -> etree._Element | None:
    if element is None:
        return None
    for d in element:
        if _lokalna(d.tag) == nazwa:
            return d
    return None


def _kod_systemowy_naglowka(root: etree._Element) -> str:
    """Atrybut `kodSystemowy` elementu `Naglowek/KodFormularza` ('JPK_V7M (3)',
    'JPK_V7K (3)') albo pusty napis, gdy elementu nie ma (plik bez nagłówka)."""
    naglowek = _dziecko(root, "Naglowek")
    kod = _dziecko(naglowek, "KodFormularza")
    if kod is None:
        return ""
    return str(kod.get("kodSystemowy") or "")


def _tekst(element: etree._Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    tekst = element.text.strip()
    return tekst or None


def _kwota(kod: str, tekst: str | None) -> Decimal:
    """Kwota z pola: brak pola to zero, a napis niebędący liczbą to odmowa."""
    if tekst is None:
        return _ZERO
    try:
        return Decimal(tekst)
    except InvalidOperation as blad:
        raise VatJpkError(
            f"Pole {kod} ma wartość {tekst!r}, która nie jest kwotą — plik nie jest "
            "poprawnym JPK_VAT.",
            kod="jpk.podglad_nie_jpk",
        ) from blad


def _parsuj(bajty: bytes, nazwa_pliku: str, kod_powodu: str) -> etree._Element:
    # Plik wskazany przez użytkownika jest obcego pochodzenia: bez encji
    # zewnętrznych, bez DTD i bez sieci — lxml nie ma prawa niczego dociągać.
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        return etree.fromstring(bajty, parser=parser)
    except etree.XMLSyntaxError as wyjatek:
        raise VatJpkError(
            f"Plik {nazwa_pliku} nie jest poprawnym XML: {wyjatek}", kod=kod_powodu
        ) from wyjatek


def _pelne_zlote(kwota: Decimal) -> str:
    """Pole P_ do pokazania: pełne złote, tak jak w pliku."""
    return str(int(pole_deklaracji(kwota)))


def _klucz_pola(kod: str) -> float:
    """Porządek pól jak w schemie: P_36 przed P_360 przed P_37, P_56 przed
    P_560 przed P_58. Trzycyfrowe pole z zerem na końcu (P_360, P_540,
    P_560, P_660) stoi zaraz za polem o dwóch pierwszych cyfrach."""
    liczba = kod[2:]
    if not liczba.isdigit():
        return float("inf")
    if len(liczba) == 3 and liczba.endswith("0"):
        return int(liczba[:2]) + 0.5
    return int(liczba)


def _opis_formularza(element: etree._Element) -> str:
    """„VAT-7 (kod systemowy VAT-7 (23), schemat 1-0E)”."""
    opis = _tekst(element) or ""
    systemowy = element.get("kodSystemowy")
    wersja = element.get("wersjaSchemy")
    dopelnienia = [f"kod systemowy {systemowy}" if systemowy else "", f"schemat {wersja}" if wersja else ""]
    dopelnienia = [d for d in dopelnienia if d]
    return f"{opis} ({', '.join(dopelnienia)})" if dopelnienia else opis


def _opis_celu(cel: str) -> str:
    return {"1": "1 (złożenie)", "2": "2 (korekta)"}.get(cel, cel)


def _sumy_ewidencji(ewidencja: etree._Element) -> tuple[dict[str, Decimal], int, list[etree._Element], list[etree._Element]]:
    """Sumy kolumn K_ z wierszy (w sprzedaży bez wierszy FP), liczba wierszy FP,
    lista wierszy sprzedaży i lista wierszy zakupu."""
    wiersze_sprzedazy = _dzieci(ewidencja, "SprzedazWiersz")
    wiersze_zakupu = _dzieci(ewidencja, "ZakupWiersz")
    sumy: dict[str, Decimal] = {}
    liczba_fp = 0

    def zsumuj(wiersz: etree._Element) -> None:
        for kolumna in wiersz:
            kod = _lokalna(kolumna.tag)
            if kod.startswith("K_"):
                sumy[kod] = sumy.get(kod, _ZERO) + _kwota(kod, _tekst(kolumna))

    for wiersz in wiersze_sprzedazy:
        if _tekst(_dziecko(wiersz, "TypDokumentu")) == "FP":
            liczba_fp += 1
            continue
        zsumuj(wiersz)
    for wiersz in wiersze_zakupu:
        zsumuj(wiersz)
    return sumy, liczba_fp, wiersze_sprzedazy, wiersze_zakupu


def _pola_deklaracji(
    pozycje: etree._Element, sumy_k: dict[str, Decimal], *, kwartalny: bool
) -> tuple[list[PoleDeklaracji], list[str]]:
    """Pola P_ z wartościami z pliku wraz z kontrolą; drugi element to zdania
    o rozbieżnościach. Przy `kwartalny` pola P_xx nie są porównywane z K_xx:
    deklaracja kwartalna niesie kwoty trzech miesięcy, a ewidencja pliku jednego.
    Sumy P_37, P_38 i P_48 z pól tego samego pliku zostają kontrolowane."""
    wartosci: dict[str, Decimal] = {}
    surowe: dict[str, str] = {}
    for pole in pozycje:
        kod = _lokalna(pole.tag)
        tekst = _tekst(pole)
        if tekst is None:
            continue
        surowe[kod] = tekst
        if kod.startswith("P_") and kod not in _POLA_WYBORU and kod not in _POLA_TEKSTOWE:
            wartosci[kod] = _kwota(kod, tekst)

    pola: list[PoleDeklaracji] = []
    rozbieznosci: list[str] = []
    for kod in sorted(NAZWY_POL, key=_klucz_pola):
        # Nazwa pola wyboru kończy się w schemie „: 1 - tak”; wartość „1”
        # pokazuje osobna kolumna, więc przyrostek zostaje w schemie.
        nazwa = NAZWY_POL[kod].removesuffix(": 1 - tak")
        if kod in _POLA_WYBORU or kod in _POLA_TEKSTOWE:
            if surowe.get(kod):
                pola.append(PoleDeklaracji(kod, nazwa, surowe[kod], "", None))
            continue
        w_pliku = wartosci.get(kod)
        wartosc_tekst = _pelne_zlote(w_pliku) if w_pliku is not None else ""
        wyliczono: Decimal | None = None
        zrodlo = ""
        if kod in _SUMY_POL:
            wyliczono = sum((wartosci.get(p, _ZERO) for p in _SUMY_POL[kod]), _ZERO) - sum(
                (wartosci.get(p, _ZERO) for p in _ODEJMOWANE_POLA.get(kod, ())), _ZERO
            )
            zrodlo = "suma pól " + ", ".join(_SUMY_POL[kod])
        elif not kwartalny and kod[2:].isdigit() and f"K_{kod[2:]}" in NAZWY_K:
            wyliczono = pole_deklaracji(sumy_k.get(f"K_{kod[2:]}", _ZERO))
            zrodlo = f"suma K_{kod[2:]} bez faktur FP"
        if wyliczono is None:
            pola.append(PoleDeklaracji(kod, nazwa, wartosc_tekst, "", None))
            continue
        wyliczono_tekst = _pelne_zlote(wyliczono)
        zgodne = (w_pliku if w_pliku is not None else _ZERO) == wyliczono
        pola.append(PoleDeklaracji(kod, nazwa, wartosc_tekst, wyliczono_tekst, zgodne))
        if not zgodne:
            rozbieznosci.append(
                f"{kod}: w pliku {wartosc_tekst or '0'} zł, {zrodlo} daje {wyliczono_tekst} zł."
            )
    return pola, rozbieznosci


def _naglowek(
    root: etree._Element, naglowek_dekl: etree._Element | None
) -> list[tuple[str, str]]:
    naglowek: list[tuple[str, str]] = []
    naglowek_root = _dziecko(root, "Naglowek")
    if naglowek_root is not None:
        kod_form = _dziecko(naglowek_root, "KodFormularza")
        if kod_form is not None:
            naglowek.append(("Formularz", _opis_formularza(kod_form)))
        for nazwa, element in (
            ("Wariant formularza", _dziecko(naglowek_root, "WariantFormularza")),
            ("Kod urzędu skarbowego", _dziecko(naglowek_root, "KodUrzedu")),
            ("Rok", _dziecko(naglowek_root, "Rok")),
            ("Miesiąc", _dziecko(naglowek_root, "Miesiac")),
            ("Data wytworzenia JPK", _dziecko(naglowek_root, "DataWytworzeniaJPK")),
            ("Nazwa systemu", _dziecko(naglowek_root, "NazwaSystemu")),
        ):
            tekst = _tekst(element)
            if tekst is not None:
                naglowek.append((nazwa, tekst))
    cel = _tekst(_dziecko(naglowek_root, "CelZlozenia"))
    if cel is not None:
        naglowek.append(("Cel złożenia (P_7)", _opis_celu(cel)))
    kod_dekl = _dziecko(naglowek_dekl, "KodFormularzaDekl")
    if kod_dekl is not None:
        naglowek.append(("Formularz deklaracji", _opis_formularza(kod_dekl)))
    wariant_dekl = _tekst(_dziecko(naglowek_dekl, "WariantFormularzaDekl"))
    if wariant_dekl is not None:
        naglowek.append(("Wariant deklaracji", wariant_dekl))
    # `Kwartal` w nagłówku JPK mają starsze wzory JPK_V7K; wzór (3) przeniósł
    # go do nagłówka deklaracji. Plik nosi go w jednym z tych dwóch miejsc.
    kwartal = _tekst(_dziecko(naglowek_root, "Kwartal")) or _tekst(_dziecko(naglowek_dekl, "Kwartal"))
    if kwartal is not None:
        naglowek.append(("Kwartał", kwartal))
    # `DataOd`/`DataDo` występują w starszych wzorach JPK_V7K; w (3) ich nie ma,
    # a czytane po nazwie lokalnej nie szkodzą żadnemu wzorowi.
    if naglowek_dekl is not None:
        for element in naglowek_dekl:
            kod = _lokalna(element.tag)
            if kod in ("DataOd", "DataDo"):
                tekst = _tekst(element)
                if tekst is not None:
                    naglowek.append(("Od" if kod == "DataOd" else "Do", tekst))
    return naglowek


def _podmiot(root: etree._Element) -> list[tuple[str, str]]:
    podmiot: list[tuple[str, str]] = []
    podmiot1 = _dziecko(root, "Podmiot1")
    if podmiot1 is None:
        return podmiot
    for element in podmiot1.iter():
        if isinstance(element.tag, str) and len(element) == 0:
            tekst = _tekst(element)
            if tekst:
                podmiot.append((_lokalna(element.tag), tekst))
    return podmiot


def _sumy_kontrolne(
    ewidencja: etree._Element,
    sumy_k: dict[str, Decimal],
    liczba_sprzedazy: int,
    liczba_zakupu: int,
) -> tuple[tuple[SumaKontrolna, ...], list[str]]:
    sprzedaz_ctrl = _dziecko(ewidencja, "SprzedazCtrl")
    zakup_ctrl = _dziecko(ewidencja, "ZakupCtrl")
    liczba_spr = _kwota(
        "LiczbaWierszySprzedazy", _tekst(_dziecko(sprzedaz_ctrl, "LiczbaWierszySprzedazy"))
    )
    nalezny = _kwota("PodatekNalezny", _tekst(_dziecko(sprzedaz_ctrl, "PodatekNalezny")))
    liczba_zak = _kwota(
        "LiczbaWierszyZakupow", _tekst(_dziecko(zakup_ctrl, "LiczbaWierszyZakupow"))
    )
    naliczony = _kwota("PodatekNaliczony", _tekst(_dziecko(zakup_ctrl, "PodatekNaliczony")))
    nalezny_wyliczony = sum((sumy_k.get(k, _ZERO) for k in _PODATEK_NALEZNY_K), _ZERO) - sum(
        (sumy_k.get(k, _ZERO) for k in _PODATEK_NALEZNY_ODEJMOWANE_K), _ZERO
    )
    naliczony_wyliczony = sum((sumy_k.get(k, _ZERO) for k in _PODATEK_NALICZONY_K), _ZERO)
    sumy = (
        SumaKontrolna(
            "Liczba wierszy sprzedaży (LiczbaWierszySprzedazy)",
            str(int(liczba_spr)),
            str(liczba_sprzedazy),
            liczba_spr == liczba_sprzedazy,
        ),
        SumaKontrolna(
            "Podatek należny według ewidencji (PodatekNalezny)",
            formatuj_kwote(nalezny),
            formatuj_kwote(nalezny_wyliczony),
            nalezny == nalezny_wyliczony,
        ),
        SumaKontrolna(
            "Liczba wierszy zakupu (LiczbaWierszyZakupow)",
            str(int(liczba_zak)),
            str(liczba_zakupu),
            liczba_zak == liczba_zakupu,
        ),
        SumaKontrolna(
            "Podatek naliczony według ewidencji (PodatekNaliczony)",
            formatuj_kwote(naliczony),
            formatuj_kwote(naliczony_wyliczony),
            naliczony == naliczony_wyliczony,
        ),
    )
    rozbieznosci = [
        f"{s.nazwa}: w pliku {s.w_pliku}, wyliczono {s.wyliczono}." for s in sumy if not s.zgodne
    ]
    return sumy, rozbieznosci


def przejrz_jpk(bajty: bytes, *, nazwa_pliku: str = "JPK_V7M") -> PodgladJPK:
    """Nagłówek, część deklaracyjną, sumy ewidencji i kontrolę pliku JPK_V7M(3)
    albo JPK_V7K(3).

    Elementy czytane są po nazwie lokalnej (jak wizualizacje MF): wzór z 2026 r.
    ma inną przestrzeń nazw niż wzór z 2023 r., a układ elementów jest ten sam.
    JPK_V7K za miesiąc 1 albo 2 kwartału nie ma elementu `Deklaracja` (schemat:
    `minOccurs="0"`). Taki plik, rozpoznany po kodzie systemowym nagłówka
    JPK_V7K (3), dostaje podgląd z samą ewidencją. Plik bez deklaracji, który
    nie jest V7K, pozostaje odmową."""
    root = _parsuj(bajty, nazwa_pliku, "jpk.podglad_nie_jpk")
    if _lokalna(root.tag) != "JPK":
        raise VatJpkError(
            f"Plik {nazwa_pliku} nie jest JPK_VAT: element główny to {_lokalna(root.tag)!r}, "
            "a powinien być „JPK”.",
            kod="jpk.podglad_nie_jpk",
        )
    ewidencja = _dziecko(root, "Ewidencja")
    if ewidencja is None:
        raise VatJpkError(
            f"Plik {nazwa_pliku} nie jest JPK_VAT z deklaracją: brakuje elementu „Ewidencja”.",
            kod="jpk.podglad_nie_jpk",
        )
    deklaracja = _dziecko(root, "Deklaracja")
    pozycje: etree._Element | None = None
    naglowek_dekl: etree._Element | None = None
    if deklaracja is None:
        if _kod_systemowy_naglowka(root) != "JPK_V7K (3)":
            raise VatJpkError(
                f"Plik {nazwa_pliku} nie jest JPK_VAT z deklaracją: brakuje elementu "
                "„Deklaracja”.",
                kod="jpk.podglad_nie_jpk",
            )
    else:
        naglowek_dekl = _dziecko(deklaracja, "Naglowek")
        pozycje = _dziecko(deklaracja, "PozycjeSzczegolowe")
        if naglowek_dekl is None or pozycje is None:
            brak = "Naglowek" if naglowek_dekl is None else "PozycjeSzczegolowe"
            raise VatJpkError(
                f"Plik {nazwa_pliku} ma uszkodzoną część deklaracyjną: brakuje elementu "
                f"„{brak}” w „Deklaracja”.",
                kod="jpk.podglad_nie_jpk",
            )
    sumy_k, liczba_fp, wiersze_sprzedazy, wiersze_zakupu = _sumy_ewidencji(ewidencja)
    kwartalny = pozycje is not None and _kod_systemowy_naglowka(root) == "JPK_V7K (3)"
    if pozycje is not None:
        pola, rozbieznosci = _pola_deklaracji(pozycje, sumy_k, kwartalny=kwartalny)
    else:
        # Plik V7K z samą ewidencją: pól P_ nie ma z czego czytać, ale sumy
        # kontrolne ewidencji (SprzedazCtrl/ZakupCtrl) są i podlegają kontroli.
        pola, rozbieznosci = [], []

    sumy_kontrolne, rozbieznosci_ctrl = _sumy_kontrolne(
        ewidencja, sumy_k, len(wiersze_sprzedazy), len(wiersze_zakupu)
    )
    rozbieznosci.extend(rozbieznosci_ctrl)

    sumy_k_wynik = tuple(
        SumaK(kod, NAZWY_K.get(kod, kod), kwota)
        for kod, kwota in sorted(sumy_k.items(), key=lambda kv: _klucz_pola(kv[0]))
        if kwota != _ZERO
    )
    return PodgladJPK(
        naglowek=tuple(_naglowek(root, naglowek_dekl)),
        podmiot=tuple(_podmiot(root)),
        deklaracja=tuple(pola),
        sumy_kontrolne=sumy_kontrolne,
        sumy_k=sumy_k_wynik,
        liczba_wierszy_sprzedazy=len(wiersze_sprzedazy),
        liczba_wierszy_zakupow=len(wiersze_zakupu),
        liczba_fp=liczba_fp,
        suma_netto_sprzedazy=sum((sumy_k.get(k, _ZERO) for k in _SPRZEDAZ_NETTO_K), _ZERO),
        suma_netto_zakupu=sum((sumy_k.get(k, _ZERO) for k in _ZAKUP_NETTO_K), _ZERO),
        rozbieznosci=tuple(rozbieznosci),
        kontrola_kwartalna=_KONTROLA_KWARTALNA if kwartalny else None,
        nie_objete=tuple(
            f"{p.kod} {p.nazwa}: {p.wartosc} zł"
            for p in pola
            if p.zgodne is None and p.wartosc and p.kod not in _POLA_WYBORU and p.kod not in _POLA_TEKSTOWE
        ),
    )


def przejrz_upo(bajty: bytes, *, nazwa_pliku: str = "UPO") -> PodgladUPO:
    """Czytelny podgląd UPO e-Deklaracji: numer referencyjny, data wpływu,
    skrót dokumentu i pozostałe pola „Potwierdzenie”.

    Elementy czytane są po nazwie lokalnej: schema UPO zmienia przestrzeń nazw
    z wersji na wersję, a układ pól jest ten sam.
    """
    root = _parsuj(bajty, nazwa_pliku, "jpk.podglad_nie_upo")
    potwierdzenie = (
        root if _lokalna(root.tag) == "Potwierdzenie" else _dziecko(root, "Potwierdzenie")
    )
    if potwierdzenie is None:
        raise VatJpkError(
            f"Plik {nazwa_pliku} nie jest UPO: element główny to {_lokalna(root.tag)!r}, "
            "a powinno być „Potwierdzenie”.",
            kod="jpk.podglad_nie_upo",
        )
    pola: list[tuple[str, str]] = []
    for nazwa, element in (
        ("Podmiot przyjmujący", _dziecko(potwierdzenie, "NazwaPodmiotuPrzyjmujacego")),
        ("Numer referencyjny", _dziecko(potwierdzenie, "NumerReferencyjny")),
        ("Data i czas wpływu", _dziecko(potwierdzenie, "DataWplyniecia")),
        ("Skrót złożonego dokumentu", _dziecko(potwierdzenie, "SkrotDokumentu")),
        ("Skrót dokumentu z podpisem", _dziecko(potwierdzenie, "SkrotZlozonejStruktury")),
        ("Struktura logiczna", _dziecko(potwierdzenie, "NazwaStrukturyLogicznej")),
        ("NIP1", _dziecko(potwierdzenie, "NIP1")),
        ("Kod urzędu skarbowego", _dziecko(potwierdzenie, "KodUrzedu")),
        ("Stempel czasu", _dziecko(potwierdzenie, "StempelCzasu")),
        ("Data i czas wystawienia", _pierwszy(root, "SigningTime")),
    ):
        tekst = _tekst(element)
        if tekst is not None:
            pola.append((nazwa, tekst))
        elif nazwa in _WYMAGANE_UPO:
            raise VatJpkError(
                f"Plik {nazwa_pliku} nie jest UPO e-Deklaracji: brak pola „{nazwa}”.",
                kod="jpk.podglad_nie_upo",
            )
    return PodgladUPO(pola=tuple(pola))


def _pierwszy(root: etree._Element, nazwa: str) -> etree._Element | None:
    """Pierwszy element o tej nazwie lokalnej w całym dokumencie (pole w
    podpisie, więc nie dziecko „Potwierdzenie”)."""
    for element in root.iter():
        if _lokalna(element.tag) == nazwa:
            return element
    return None
