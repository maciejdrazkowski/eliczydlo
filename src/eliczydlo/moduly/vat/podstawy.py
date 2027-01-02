"""Podstawy ustawy o VAT i aktów zmieniających, cytowane w regułach modułu vat."""

from __future__ import annotations

from datetime import date

from eliczydlo.silnik.podstawa import Podstawa

# Od tej daty obowiązują reguły wprowadzone ustawą z 2025 r. Starsze okresy wymagają przeczytania starszego tekstu.
OD = date(2026, 1, 1)
# Od 1.01.2027 zmienia się zakres przemieszczenia własnych towarów do UE i limit z nim związany.
OD_2027 = date(2027, 1, 1)
# Od tej daty znane są wyłączenia ze zwolnienia i powrót do zwolnienia, bo dopiero tekst z 26.08.2026 je opisuje.
OD_T = date(2026, 8, 26)
# Adnotacje na fakturze: tego tekstu nie przeczytano w starszym brzmieniu, więc reguła zaczyna się od stanu z sierpnia 2026 r.
OD_T = date(2026, 8, 26)

VAT_113_1 = Podstawa("DU/2004/535", "art. 113 ust. 1")
VAT_113_1A = Podstawa("DU/2004/535", "art. 113 ust. 1a")
VAT_113_9 = Podstawa("DU/2004/535", "art. 113 ust. 9")
VAT_113_10 = Podstawa("DU/2004/535", "art. 113 ust. 10")
VAT_113_11 = Podstawa("DU/2004/535", "art. 113 ust. 11")
VAT_113_11A = Podstawa("DU/2004/535", "art. 113 ust. 11a")
VAT_113_12 = Podstawa("DU/2004/535", "art. 113 ust. 12")
VAT_113_13 = Podstawa("DU/2004/535", "art. 113 ust. 13")
VAT_113A_1_PKT1 = Podstawa(
    "DU/2004/535",
    "art. 113a ust. 1 pkt 1",
    cytat="w tym wartość sprzedaży na terytorium kraju, z wyłączeniem podatku",
)
VAT_22_1_PKT1 = Podstawa("DU/2004/535", "art. 22 ust. 1 pkt 1")
VAT_113B_1 = Podstawa("DU/2004/535", "art. 113b ust. 1")
VAT_113B_2 = Podstawa("DU/2004/535", "art. 113b ust. 2")
VAT_113B_14 = Podstawa("DU/2004/535", "art. 113b ust. 14 pkt 1")
VAT_113B_18 = Podstawa("DU/2004/535", "art. 113b ust. 18")
P_2_1 = Podstawa("DU/2025/896", "art. 2 ust. 1")
P_2_2 = Podstawa("DU/2025/896", "art. 2 ust. 2")
Z_5 = Podstawa("DU/2026/1270", "art. 5")

# Korekta VAT z zakupu: do faktur korygujących wystawionych przed 1.02.2026 stosuje się dawne brzmienie przepisów.
OD_K = date(2025, 5, 16)
DAWNE_BRZMIENIE_DO = date(2026, 1, 31)
NOWE_BRZMIENIE_OD = date(2026, 2, 1)

VAT_29A_17 = Podstawa("DU/2004/535", "art. 29a ust. 17")
VAT_86_1 = Podstawa("DU/2004/535", "art. 86 ust. 1")
VAT_86_10 = Podstawa("DU/2004/535", "art. 86 ust. 10")
VAT_86_10B_1 = Podstawa("DU/2004/535", "art. 86 ust. 10b pkt 1")
VAT_86_10E = Podstawa("DU/2004/535", "art. 86 ust. 10e")
VAT_86_19A = Podstawa("DU/2004/535", "art. 86 ust. 19a")
VAT_88_1 = Podstawa("DU/2004/535", "art. 88 ust. 1")
VAT_91_2 = Podstawa("DU/2004/535", "art. 91 ust. 2")
VAT_91_7 = Podstawa("DU/2004/535", "art. 91 ust. 7")
VAT_91_7A = Podstawa("DU/2004/535", "art. 91 ust. 7a")
VAT_91_7C = Podstawa("DU/2004/535", "art. 91 ust. 7c")
VAT_91_7D = Podstawa("DU/2004/535", "art. 91 ust. 7d")
VAT_91_7E = Podstawa("DU/2004/535", "art. 91 ust. 7e")
VAT_91_1A = Podstawa("DU/2004/535", "art. 91 ust. 1a")
VAT_91_1B = Podstawa("DU/2004/535", "art. 91 ust. 1b")
VAT_91_3 = Podstawa("DU/2004/535", "art. 91 ust. 3")
VAT_91_4 = Podstawa("DU/2004/535", "art. 91 ust. 4")
VAT_91_5 = Podstawa("DU/2004/535", "art. 91 ust. 5")
VAT_106J_1_1 = Podstawa("DU/2004/535", "art. 106j ust. 1 pkt 1")
VAT_113_5 = Podstawa("DU/2004/535", "art. 113 ust. 5")
VAT_113_4 = Podstawa("DU/2004/535", "art. 113 ust. 4")
# Zgłoszenie VAT-R i jego zmiana: art. 96 ust. 3 i 3c (podmioty zwolnione, SME), ust. 5 (terminy), ust. 12 (zmiana danych).
VAT_96_3 = Podstawa("DU/2004/535", "art. 96 ust. 3")
VAT_96_3C = Podstawa("DU/2004/535", "art. 96 ust. 3c")
VAT_96_5 = Podstawa("DU/2004/535", "art. 96 ust. 5")
VAT_96_12 = Podstawa("DU/2004/535", "art. 96 ust. 12")
USTAWA_2023_1598_11 = Podstawa("DU/2023/1598", "art. 11")
USTAWA_2021_2076_1_4_A = Podstawa("DU/2021/2076", "art. 1 pkt 4 lit. a")
VAT_88_4 = Podstawa("DU/2004/535", "art. 88 ust. 4")
# Proporcja do odliczenia: art. 86 ust. 2e i 2g dla działalności, art. 90 ust. 4 dla sprzedaży i ust. 8 do 10 dla szacunku i uproszczenia.
VAT_86_2E = Podstawa("DU/2004/535", "art. 86 ust. 2e")
VAT_86_2G = Podstawa("DU/2004/535", "art. 86 ust. 2g")
VAT_90_4 = Podstawa("DU/2004/535", "art. 90 ust. 4")
VAT_90_8 = Podstawa("DU/2004/535", "art. 90 ust. 8")
VAT_90_9 = Podstawa("DU/2004/535", "art. 90 ust. 9")
VAT_90_10_1 = Podstawa("DU/2004/535", "art. 90 ust. 10 pkt 1")
VAT_90_10_2 = Podstawa("DU/2004/535", "art. 90 ust. 10 pkt 2")
# Rozporządzenie o ewidencji VAT: oznaczenia wpisu sprzedaży i zakupu, GTU, powiązanie i metoda kasowa.
JPK_10_3 = Podstawa("DU/2019/1988", "§ 10 ust. 3")
JPK_10_4_3 = Podstawa("DU/2019/1988", "§ 10 ust. 4 pkt 3")
JPK_10_4B = Podstawa("DU/2019/1988", "§ 10 ust. 4b")
JPK_10_5 = Podstawa("DU/2019/1988", "§ 10 ust. 5")
JPK_11_2_1 = Podstawa("DU/2019/1988", "§ 11 ust. 2 pkt 1")
JPK_11_8 = Podstawa("DU/2019/1988", "§ 11 ust. 8")
ART_19A_1 = Podstawa("DU/2004/535", "art. 19a ust. 1")
ART_19A_5 = Podstawa("DU/2004/535", "art. 19a ust. 5")
ART_19A_5_PKT_3 = Podstawa("DU/2004/535", "art. 19a ust. 5 pkt 3")
ART_19A_7 = Podstawa("DU/2004/535", "art. 19a ust. 7")
ART_19A_8 = Podstawa("DU/2004/535", "art. 19a ust. 8")
ART_19A_5_PKT_4 = Podstawa("DU/2004/535", "art. 19a ust. 5 pkt 4")
ART_19A_5A = Podstawa("DU/2004/535", "art. 19a ust. 5a")
ART_106I_3_PKT_4 = Podstawa("DU/2004/535", "art. 106i ust. 3 pkt 4")
ART_106E_1_16 = Podstawa("DU/2004/535", "art. 106e ust. 1 pkt 16")
ART_106E_1_19A = Podstawa("DU/2004/535", "art. 106e ust. 1 pkt 19 lit. a")
ART_106E_1_27 = Podstawa("DU/2004/535", "art. 106e ust. 1 pkt 27")
# Przeliczenie kwot z walut i moment WDT: reguła liczy się od 2025 r., a dane terminów mają początek 1.02.2026.
# Dzień przed 1.02.2026 zgłasza więc brak wartości, a nie zgaduje terminu.
OD_PRZELICZEN = date(2025, 1, 1)
VAT_2_22 = Podstawa(
    "DU/2004/535",
    "art. 2 pkt 22",
    "sprzedaży – rozumie się przez to odpłatną dostawę towarów i odpłatne świadczenie usług na terytorium kraju, eksport towarów oraz wewnątrzwspólnotową dostawę towarów;",
)
VAT_20_1 = Podstawa("DU/2004/535", "art. 20 ust. 1")
VAT_31A_1 = Podstawa("DU/2004/535", "art. 31a ust. 1")
VAT_31A_2 = Podstawa("DU/2004/535", "art. 31a ust. 2")
VAT_31A_2A = Podstawa("DU/2004/535", "art. 31a ust. 2a")
VAT_31A_2B = Podstawa("DU/2004/535", "art. 31a ust. 2b")
VAT_31A_2C = Podstawa("DU/2004/535", "art. 31a ust. 2c")
VAT_31A_2D = Podstawa("DU/2004/535", "art. 31a ust. 2d")
VAT_31A_4 = Podstawa("DU/2004/535", "art. 31a ust. 4")
VAT_31B_1 = Podstawa("DU/2004/535", "art. 31b ust. 1")
VAT_31B_2 = Podstawa("DU/2004/535", "art. 31b ust. 2")
VAT_31B_3 = Podstawa("DU/2004/535", "art. 31b ust. 3")
VAT_31B_4 = Podstawa("DU/2004/535", "art. 31b ust. 4")
VAT_106E_11_ZD3 = Podstawa("DU/2004/535", "art. 106e ust. 11")
# Dane o imporcie towarów i terminach z nim związanych obowiązują od 1.02.2026 (DU/2026/1263).
OD_D1 = date(2026, 2, 1)
ART_33A_1 = Podstawa("DU/2004/535", "art. 33a ust. 1")
ART_33A_2 = Podstawa("DU/2004/535", "art. 33a ust. 2")
ART_33A_2_PKT_1 = Podstawa("DU/2004/535", "art. 33a ust. 2 pkt 1")
ART_33A_2_PKT_3 = Podstawa("DU/2004/535", "art. 33a ust. 2 pkt 3")
ART_33A_2A = Podstawa("DU/2004/535", "art. 33a ust. 2a")
ART_33A_2D = Podstawa("DU/2004/535", "art. 33a ust. 2d")
ART_33A_3 = Podstawa("DU/2004/535", "art. 33a ust. 3")
# Od 1.01.2027 zgłoszenie uzupełniające i rozliczenie zamknięcia przez przedstawiciela liczą się jak zgłoszenie celne.
USTAWA_2026_1270_ART_1_PKT_11_A = Podstawa("DU/2026/1270", "art. 1 pkt 11 lit. a")
# Odpowiedzialność za VAT dostawcy przy przelewie na rachunek spoza wykazu: § 1 i wyłączenia z § 3 Ordynacji.
OP_117BA_1 = Podstawa("DU/1997/926", "art. 117ba § 1")
OP_117BA_3_1 = Podstawa("DU/1997/926", "art. 117ba § 3 pkt 1")
OP_117BA_3_2 = Podstawa("DU/1997/926", "art. 117ba § 3 pkt 2")
OP_117BA_3_3 = Podstawa("DU/1997/926", "art. 117ba § 3 pkt 3")
OP_117BA_3_4 = Podstawa("DU/1997/926", "art. 117ba § 3 pkt 4")
OP_117BA_3_5 = Podstawa("DU/1997/926", "art. 117ba § 3 pkt 5")
# Wykaz podmiotów VAT: dzień sprawdzenia nie wcześniej niż w okresie 5 lat przed rokiem sprawdzenia.
VAT_96B_2 = Podstawa("DU/2004/535", "art. 96b ust. 2")
# Pojazdy: ewidencja przebiegu, VAT-26 i korekta po zmianie przeznaczenia (art. 86a i 90b).
VAT_86A_5_1 = Podstawa("DU/2004/535", "art. 86a ust. 5 pkt 1")
VAT_86A_5_2A = Podstawa("DU/2004/535", "art. 86a ust. 5 pkt 2 lit. a")
VAT_86A_5_2B = Podstawa("DU/2004/535", "art. 86a ust. 5 pkt 2 lit. b")
VAT_86A_12 = Podstawa("DU/2004/535", "art. 86a ust. 12")
VAT_86A_13 = Podstawa("DU/2004/535", "art. 86a ust. 13")
VAT_90B_1 = Podstawa("DU/2004/535", "art. 90b ust. 1")
VAT_90B_4 = Podstawa("DU/2004/535", "art. 90b ust. 4")
VAT_90B_6 = Podstawa("DU/2004/535", "art. 90b ust. 6")
# Informacja VAT-UE: rodzaje transakcji w art. 100 ust. 1, numer kontrahenta w ust. 8 pkt 2, trójstronność w ust. 9 i rozliczenie przez nabywcę w ust. 10.
ART_100_1 = Podstawa("DU/2004/535", "art. 100 ust. 1")
ART_100_1_PKT_1 = Podstawa("DU/2004/535", "art. 100 ust. 1 pkt 1")
ART_100_1_PKT_2 = Podstawa("DU/2004/535", "art. 100 ust. 1 pkt 2")
ART_100_1_PKT_4 = Podstawa("DU/2004/535", "art. 100 ust. 1 pkt 4")
ART_100_8_PKT_2 = Podstawa("DU/2004/535", "art. 100 ust. 8 pkt 2")
ART_100_9 = Podstawa("DU/2004/535", "art. 100 ust. 9")
ART_100_10 = Podstawa("DU/2004/535", "art. 100 ust. 10")
# Nieodpłatne przekazania: towary i usługi na cele osobiste, prezenty o małej wartości i próbki (art. 7 i 8).
VAT_7_2 = Podstawa("DU/2004/535", "art. 7 ust. 2")
VAT_7_4_1 = Podstawa("DU/2004/535", "art. 7 ust. 4 pkt 1")
VAT_7_4_2 = Podstawa("DU/2004/535", "art. 7 ust. 4 pkt 2")
VAT_7_7 = Podstawa("DU/2004/535", "art. 7 ust. 7")
VAT_8_2 = Podstawa("DU/2004/535", "art. 8 ust. 2")
VAT_8_5 = Podstawa("DU/2004/535", "art. 8 ust. 5")
VAT_29A_2 = Podstawa("DU/2004/535", "art. 29a ust. 2")
VAT_29A_5 = Podstawa("DU/2004/535", "art. 29a ust. 5")
# Mały podatnik i metoda kasowa: limit sprzedaży (art. 2 pkt 25), zawiadomienie i dzień graniczny 180 dni (art. 21 ust. 1),
# rezygnacja po 12 miesiącach (art. 21 ust. 3) i utrata metody (art. 21 ust. 4).
VAT_2_25_A = Podstawa("DU/2004/535", "art. 2 pkt 25 lit. a")
VAT_2_25_B = Podstawa("DU/2004/535", "art. 2 pkt 25 lit. b")
# Okres kwartalny i miesięczny: art. 99 ust. 2 do 5 (zawiadomienie, załącznik 15, import, naruszenie płatności, powrót).
VAT_99_3_PKT_2 = Podstawa("DU/2004/535", "art. 99 ust. 3 pkt 2")
VAT_99_3A = Podstawa("DU/2004/535", "art. 99 ust. 3a")
VAT_99_3A_PKT_1 = Podstawa("DU/2004/535", "art. 99 ust. 3a pkt 1")
VAT_99_3A_PKT_2 = Podstawa("DU/2004/535", "art. 99 ust. 3a pkt 2")
VAT_99_3E = Podstawa("DU/2004/535", "art. 99 ust. 3e")
VAT_99_4 = Podstawa("DU/2004/535", "art. 99 ust. 4")
VAT_99_4A = Podstawa("DU/2004/535", "art. 99 ust. 4a")
VAT_99_4B = Podstawa("DU/2004/535", "art. 99 ust. 4b")
VAT_99_6 = Podstawa("DU/2004/535", "art. 99 ust. 6")
VAT_21_1 = Podstawa("DU/2004/535", "art. 21 ust. 1")
VAT_21_1_PKT_1 = Podstawa("DU/2004/535", "art. 21 ust. 1 pkt 1")
VAT_21_1_PKT_2 = Podstawa("DU/2004/535", "art. 21 ust. 1 pkt 2")
VAT_21_3 = Podstawa("DU/2004/535", "art. 21 ust. 3")
VAT_21_4 = Podstawa("DU/2004/535", "art. 21 ust. 4")
# Sprzedaż wysyłkowa do UE (art. 22a, 130c-130d, 138a-138h): miejsce WSTO, OSS i IOSS oraz ich terminy.
VAT_22_1_PKT_1A = Podstawa("DU/2004/535", "art. 22 ust. 1 pkt 1a")
VAT_22A_1 = Podstawa("DU/2004/535", "art. 22a ust. 1")
VAT_22A_1_PKT_2 = Podstawa("DU/2004/535", "art. 22a ust. 1 pkt 2")
VAT_22A_1_PKT_3 = Podstawa("DU/2004/535", "art. 22a ust. 1 pkt 3")
VAT_22A_2 = Podstawa("DU/2004/535", "art. 22a ust. 2")
VAT_22A_3 = Podstawa("DU/2004/535", "art. 22a ust. 3")
VAT_22A_3A = Podstawa("DU/2004/535", "art. 22a ust. 3a")
VAT_22A_5 = Podstawa("DU/2004/535", "art. 22a ust. 5")
VAT_130C_2 = Podstawa("DU/2004/535", "art. 130c ust. 2")
VAT_130C_3 = Podstawa("DU/2004/535", "art. 130c ust. 3")
VAT_130D_3 = Podstawa("DU/2004/535", "art. 130d ust. 3")
VAT_138A_PKT_2 = Podstawa("DU/2004/535", "art. 138a pkt 2")
VAT_138B_1 = Podstawa("DU/2004/535", "art. 138b ust. 1")
VAT_138B_1A = Podstawa("DU/2004/535", "art. 138b ust. 1a")
VAT_138G_2 = Podstawa("DU/2004/535", "art. 138g ust. 2")
VAT_138G_3 = Podstawa("DU/2004/535", "art. 138g ust. 3")
