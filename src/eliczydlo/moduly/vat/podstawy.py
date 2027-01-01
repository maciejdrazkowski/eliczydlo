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
VAT_106J_1_1 = Podstawa("DU/2004/535", "art. 106j ust. 1 pkt 1")
VAT_113_5 = Podstawa("DU/2004/535", "art. 113 ust. 5")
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
ART_106E_1_16 = Podstawa("DU/2004/535", "art. 106e ust. 1 pkt 16")
ART_106E_1_19A = Podstawa("DU/2004/535", "art. 106e ust. 1 pkt 19 lit. a")
ART_106E_1_27 = Podstawa("DU/2004/535", "art. 106e ust. 1 pkt 27")
# Przeliczenie kwot z walut i moment WDT: reguła liczy się od 2025 r., a dane terminów mają początek 1.02.2026.
# Dzień przed 1.02.2026 zgłasza więc brak wartości, a nie zgaduje terminu.
OD_PRZELICZEN = date(2025, 1, 1)
VAT_20_1 = Podstawa("DU/2004/535", "art. 20 ust. 1")
VAT_31A_1 = Podstawa("DU/2004/535", "art. 31a ust. 1")
VAT_106E_11_ZD3 = Podstawa("DU/2004/535", "art. 106e ust. 11 zd. 3")
