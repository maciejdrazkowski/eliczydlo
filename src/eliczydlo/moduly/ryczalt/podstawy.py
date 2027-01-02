"""Wspólne odmowy ryczałtu: kod, komunikat i zdanie „co dalej”, oraz podstawy prawne reguł ryczałtu.

Paczka 2z4 importuje te obiekty zamiast pisać własne odpowiedniki. Kod spółki z o.o. jest jeden, także w JPK_EWP.
"""

from __future__ import annotations

from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.okres import Okres

U_WSPOLNIKA = OpisOdmowy(
    kod="ryczalt.u_wspolnika",
    komunikat="Ryczałt rozlicza każdy wspólnik osobno.",
    co_dalej="Wybierz wspólnika.",
    pole=None,
    przepisy=(),
)

INNA_FORMA = OpisOdmowy(
    kod="ryczalt.inna_forma",
    komunikat="W tym okresie podatek nie jest rozliczany ryczałtem.",
    co_dalej="Sprawdź formę opodatkowania w danych firmy.",
    pole=None,
    przepisy=(),
)

SPOLKA_ZOO = OpisOdmowy(
    kod="ryczalt.spolka_zoo",
    komunikat="Spółka z o.o. nie płaci ryczałtu od przychodów ewidencjonowanych.",
    co_dalej="Użyj rozliczenia CIT.",
    pole=None,
    przepisy=(),
)

BRAK_KURSU = OpisOdmowy(
    kod="ryczalt.brak_kursu",
    komunikat="Brakuje średniego kursu euro NBP.",
    co_dalej="Pobierz kurs NBP albo wpisz go z tabeli A.",
    pole=None,
    przepisy=(),
)

INNA_KSIEGA = OpisOdmowy(
    kod="ryczalt.inna_ksiega",
    komunikat="Ta firma nie prowadzi ewidencji przychodów ryczałtu.",
    co_dalej="Zapisz przychód w księdze prowadzonej przez firmę.",
    pole=None,
    przepisy=(),
)

# Zmniejszenie przychodu wynika z art. 14 ust. 1m PIT. Art. 6 ust. 1c i 1e ustawy o ryczałcie mówi o ujemnych różnicach kursowych i o przechodzeniu reszty na kolejne okresy.
U_6_1C = Podstawa("DU/1998/930", "art. 6 ust. 1c")
U_6_1E = Podstawa("DU/1998/930", "art. 6 ust. 1e")
PIT_14_1M = Podstawa("DU/1991/350", "art. 14 ust. 1m")

# Podstawy prawa do ryczałtu: dzień kursu euro, limit przychodu, rozpoczęcie działalności i karta podatkowa.
U_4_2 = Podstawa("DU/1998/930", "art. 4 ust. 2")
U_6_4_1A = Podstawa("DU/1998/930", "art. 6 ust. 4 pkt 1 lit. a")
U_6_4_1B = Podstawa("DU/1998/930", "art. 6 ust. 4 pkt 1 lit. b")
U_6_4_2 = Podstawa("DU/1998/930", "art. 6 ust. 4 pkt 2")
U_6_5 = Podstawa("DU/1998/930", "art. 6 ust. 5")
U_6_6 = Podstawa("DU/1998/930", "art. 6 ust. 6")
U_7_1 = Podstawa("DU/1998/930", "art. 7 ust. 1")
U_8_1_1 = Podstawa("DU/1998/930", "art. 8 ust. 1 pkt 1")

# Utrata ryczałtu: przyczyny z art. 8 ust. 1 i 2 oraz art. 22 ustawy o ryczałcie.
U_8_1_2 = Podstawa("DU/1998/930", "art. 8 ust. 1 pkt 2")
U_8_1_3_A = Podstawa("DU/1998/930", "art. 8 ust. 1 pkt 3 lit. a")
U_8_1_3_C = Podstawa("DU/1998/930", "art. 8 ust. 1 pkt 3 lit. c")
U_8_1_3_F = Podstawa("DU/1998/930", "art. 8 ust. 1 pkt 3 lit. f")
U_8_1_4 = Podstawa("DU/1998/930", "art. 8 ust. 1 pkt 4")
U_8_1_5 = Podstawa("DU/1998/930", "art. 8 ust. 1 pkt 5")
U_8_2 = Podstawa("DU/1998/930", "art. 8 ust. 2")
U_8_3 = Podstawa("DU/1998/930", "art. 8 ust. 3")
U_22_1 = Podstawa("DU/1998/930", "art. 22 ust. 1")
U_22_3 = Podstawa("DU/1998/930", "art. 22 ust. 3")

# Przychód wpisu z art. 14 ust. 1 PIT i udział wspólnika z art. 12 ust. 5 ustawy o ryczałcie.
PIT_14_1 = Podstawa("DU/1991/350", "art. 14 ust. 1")
U_12_5 = Podstawa("DU/1998/930", "art. 12 ust. 5")

# Zbycie składnika majątku. Lit. e dotyczy rzeczy po leasingu, a lit. f pozostałych ruchomych składników.
U_12_1_7_E = Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 7 lit. e")
U_12_1_7_F = Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 7 lit. f")
U_12_10 = Podstawa("DU/1998/930", "art. 12 ust. 10")
U_12_10_2 = Podstawa("DU/1998/930", "art. 12 ust. 10 pkt 2")
U_12_10A = Podstawa("DU/1998/930", "art. 12 ust. 10a")

# Art. 12 ust. 1 pkt 4 ustala limit przychodu i stawki punktu 4, a przychód porównuje się z tym limitem.
U_12_1_4 = Podstawa("DU/1998/930", "art. 12 ust. 1 pkt 4")
OP_12_4 = Podstawa("DU/1997/926", "art. 12 § 4")
PIT_10_2_4 = Podstawa("DU/1991/350", "art. 10 ust. 2 pkt 4")
PIT_14_2_19 = Podstawa("DU/1991/350", "art. 14 ust. 2 pkt 19")
PIT_21_1_131 = Podstawa("DU/1991/350", "art. 21 ust. 1 pkt 131")
PIT_30E = Podstawa("DU/1991/350", "art. 30e")
DU_2021_2105_51 = Podstawa("DU/2021/2105", "art. 51")

# Rozporządzenie o ewidencji z 2025 r.: termin zapisu (§ 6) i dopuszczalny udział błędów (§ 3 ust. 4 pkt 1).
R_6 = Podstawa("DU/2025/1294", "§ 6")
R_3_4_1 = Podstawa("DU/2025/1294", "§ 3 ust. 4 pkt 1")
# Rozporządzenie z 2021 r. obowiązywało do 31.12.2025, więc te podstawy dotyczą lat 2022 do 2025.
S21_6 = Podstawa("DU/2021/2414", "§ 6")
S21_11_3_1 = Podstawa("DU/2021/2414", "§ 11 ust. 3 pkt 1")
# Termin przypadający w sobotę albo dzień wolny przesuwa się na następny dzień roboczy.
OP_12_5 = Podstawa("DU/1997/926", "art. 12 § 5")

# Rozpoczęcie działalności w roku bez oświadczenia w terminie oznacza zasady ogólne, a nie ryczałt.
U_9_3 = Podstawa("DU/1998/930", "art. 9 ust. 3")

# Odliczenia od przychodu z art. 11 ustawy o ryczałcie i strata z art. 9 ust. 3 PIT. Ust. 3a to wydatki z art. 26hd PIT.
RYCZ_11_1 = Podstawa("DU/1998/930", "art. 11 ust. 1")
RYCZ_11_1A = Podstawa("DU/1998/930", "art. 11 ust. 1a")
RYCZ_11_3 = Podstawa("DU/1998/930", "art. 11 ust. 3")
RYCZ_11_3A = Podstawa("DU/1998/930", "art. 11 ust. 3a")
RYCZ_21_3 = Podstawa("DU/1998/930", "art. 21 ust. 3")
PIT_9_3 = Podstawa("DU/1991/350", "art. 9 ust. 3")

# Wykaz środków trwałych: § 8 ust. 2 i 5 rozporządzenia o ewidencji (DU/2025/1294) oraz art. 22d PIT dla składników niskocennych.
R_8_2 = Podstawa("DU/2025/1294", "§ 8 ust. 2")
R_8_5_1 = Podstawa("DU/2025/1294", "§ 8 ust. 5 pkt 1")
R_8_5_2 = Podstawa("DU/2025/1294", "§ 8 ust. 5 pkt 2")
PIT_22D_1 = Podstawa("DU/1991/350", "art. 22d ust. 1")
PIT_22D_2 = Podstawa("DU/1991/350", "art. 22d ust. 2")

# Sankcja z art. 17: pięciokrotność stawki, granica 75 % przychodu, a przy sprzedaży rolnej bez granicy.
# Kwoty zaokrągla się do pełnych złotych według art. 63 § 1 Ordynacji podatkowej.
U_17_2 = Podstawa("DU/1998/930", "art. 17 ust. 2")
U_17_3 = Podstawa("DU/1998/930", "art. 17 ust. 3")
OP_63_1 = Podstawa("DU/1997/926", "art. 63 § 1")

# Zatory płatnicze: art. 11 ust. 4 do 21 ustawy o ryczałcie. Każdy ustęp ma osobną stałą, żeby ślad wskazywał właściwy przepis.
RYCZ_11_4 = Podstawa("DU/1998/930", "art. 11 ust. 4")
RYCZ_11_5 = Podstawa("DU/1998/930", "art. 11 ust. 5")
RYCZ_11_6 = Podstawa("DU/1998/930", "art. 11 ust. 6")
RYCZ_11_7 = Podstawa("DU/1998/930", "art. 11 ust. 7")
RYCZ_11_8 = Podstawa("DU/1998/930", "art. 11 ust. 8")
RYCZ_11_9 = Podstawa("DU/1998/930", "art. 11 ust. 9")
RYCZ_11_10 = Podstawa("DU/1998/930", "art. 11 ust. 10")
RYCZ_11_11 = Podstawa("DU/1998/930", "art. 11 ust. 11")
RYCZ_11_12 = Podstawa("DU/1998/930", "art. 11 ust. 12")
RYCZ_11_13 = Podstawa("DU/1998/930", "art. 11 ust. 13")
RYCZ_11_14 = Podstawa("DU/1998/930", "art. 11 ust. 14")
RYCZ_11_15 = Podstawa("DU/1998/930", "art. 11 ust. 15")
RYCZ_11_16 = Podstawa("DU/1998/930", "art. 11 ust. 16")
RYCZ_11_17 = Podstawa("DU/1998/930", "art. 11 ust. 17")
RYCZ_11_20 = Podstawa("DU/1998/930", "art. 11 ust. 20")
RYCZ_11_21 = Podstawa("DU/1998/930", "art. 11 ust. 21")
RYCZ_21_3F = Podstawa("DU/1998/930", "art. 21 ust. 3f")

# Zwolnienie nowych podatników z art. 21 ust. 6 do 13: warunki z ust. 6 do 9 i 12, oświadczenie, spłata i utrata.
RYCZ_21_6 = Podstawa("DU/1998/930", "art. 21 ust. 6")
RYCZ_21_6_1 = Podstawa("DU/1998/930", "art. 21 ust. 6 pkt 1")
RYCZ_21_7 = Podstawa("DU/1998/930", "art. 21 ust. 7")
RYCZ_21_8_1 = Podstawa("DU/1998/930", "art. 21 ust. 8 pkt 1")
RYCZ_21_8_2 = Podstawa("DU/1998/930", "art. 21 ust. 8 pkt 2")
RYCZ_21_8_3 = Podstawa("DU/1998/930", "art. 21 ust. 8 pkt 3")
RYCZ_21_8_4 = Podstawa("DU/1998/930", "art. 21 ust. 8 pkt 4")
RYCZ_21_9 = Podstawa("DU/1998/930", "art. 21 ust. 9")
RYCZ_21_10 = Podstawa("DU/1998/930", "art. 21 ust. 10")
RYCZ_21_11 = Podstawa("DU/1998/930", "art. 21 ust. 11")
RYCZ_21_12 = Podstawa("DU/1998/930", "art. 21 ust. 12")
RYCZ_21_13 = Podstawa("DU/1998/930", "art. 21 ust. 13")

# Zwolnienie przychodów z art. 21 ust. 1 pkt 148 i 152 do 154 PIT. Ust. 44 ogranicza sumę zwolnień do 85 528 zł.
PIT_21_44 = Podstawa("DU/1991/350", "art. 21 ust. 44")

# Dochody zagraniczne: wyłączenie z art. 27 ust. 8, odliczenie z ust. 9 i ulga abolicyjna z art. 27g ust. 1 i 2.
PIT_27_8 = Podstawa("DU/1991/350", "art. 27 ust. 8")
PIT_27_9 = Podstawa("DU/1991/350", "art. 27 ust. 9")
PIT_27G_1 = Podstawa("DU/1991/350", "art. 27g ust. 1")
PIT_27G_2 = Podstawa("DU/1991/350", "art. 27g ust. 2")

# Wolne zawody, stawka zastępcza i zwolnienia z art. 10 ustawy o ryczałcie (N02-1-3).
U_4_1_11 = Podstawa("DU/1998/930", "art. 4 ust. 1 pkt 11")
U_12_3 = Podstawa("DU/1998/930", "art. 12 ust. 3")

# Okres rozliczenia: limit kwartalnych wpłat (ust. 1b), terminy wpłat (ust. 1 i 1a) i po zawieszeniu (ust. 1g do 1i).
RYCZ_21_1 = Podstawa("DU/1998/930", "art. 21 ust. 1")
RYCZ_21_1A = Podstawa("DU/1998/930", "art. 21 ust. 1a")
RYCZ_21_1B = Podstawa("DU/1998/930", "art. 21 ust. 1b")
RYCZ_21_1G = Podstawa("DU/1998/930", "art. 21 ust. 1g")
RYCZ_21_1H = Podstawa("DU/1998/930", "art. 21 ust. 1h")
RYCZ_21_1I = Podstawa("DU/1998/930", "art. 21 ust. 1i pkt 1")

# JPK_EWP: obowiązek z art. 66 ust. 1 pkt 1 i 2 ustawy DU/2021/2105, urząd z art. 15 ust. 13 i termin z art. 15 ust. 12
# ustawy o ryczałcie, wykaz środków trwałych zwolniony rozporządzeniem DU/2026/1697.
JPK_66_1_1 = Podstawa("DU/2021/2105", "art. 66 ust. 1 pkt 1")
JPK_66_1_2 = Podstawa("DU/2021/2105", "art. 66 ust. 1 pkt 2")
JPK_15_13 = Podstawa("DU/1998/930", "art. 15 ust. 13")
JPK_WYKAZ = Podstawa("DU/2026/1697", "§ 1")
JPK_STAWKI = Podstawa("DU/2025/1294", "zał. 1")


def odmowa_miesiace_otwarte(miesiace: tuple[Okres, ...]) -> Odmowa:
    lista = ", ".join(f"{miesiac.od.month:02d}.{miesiac.od.year}" for miesiac in miesiace)
    return Odmowa("ryczalt.miesiace_otwarte", f"Otwarte miesiące: {lista}.", "Zamknij je po kolei.", pole="rok")


def odmowa_brak_odpowiedzi(pole: str) -> Odmowa:
    return Odmowa("ryczalt.brak_odpowiedzi", "Bez tej odpowiedzi nie da się ustalić wyniku.", "Odpowiedz tak albo nie.", pole=pole)
