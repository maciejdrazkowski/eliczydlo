"""Podstawy prawne modułu faktury: ustawa o VAT i rozporządzenie w sprawie wyłączeń z obowiązku KSeF."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

VAT_106GA_1 = Podstawa(
    "DU/2004/535", "art. 106ga ust. 1", "Podatnicy są obowiązani wystawiać faktury ustrukturyzowane przy użyciu Krajowego Systemu e-Faktur."
)
VAT_106GA_2_1 = Podstawa(
    "DU/2004/535",
    "art. 106ga ust. 2 pkt 1",
    "przez podatnika nieposiadającego siedziby działalności gospodarczej ani stałego miejsca prowadzenia działalności gospodarczej na terytorium kraju;",
)
VAT_106GA_2_2 = Podstawa(
    "DU/2004/535",
    "art. 106ga ust. 2 pkt 2",
    "przez podatnika nieposiadającego siedziby działalności gospodarczej na terytorium kraju, który posiada stałe miejsce prowadzenia działalności gospodarczej na terytorium kraju",
)
VAT_106GA_2_3 = Podstawa(
    "DU/2004/535",
    "art. 106ga ust. 2 pkt 3",
    "przez podatnika korzystającego z procedur szczególnych, o których mowa w dziale XII w rozdziałach 7, 7a i 9",
)
VAT_106GA_2_4 = Podstawa(
    "DU/2004/535",
    "art. 106ga ust. 2 pkt 4",
    "na rzecz nabywcy towarów lub usług będącego osobą fizyczną nieprowadzącą działalności gospodarczej;",
)
VAT_106GA_2_6 = Podstawa(
    "DU/2004/535", "art. 106ga ust. 2 pkt 6", "przez podatnika korzystającego ze zwolnienia, o którym mowa w art. 113a ust. 1."
)
VAT_106GA_4 = Podstawa(
    "DU/2004/535",
    "art. 106ga ust. 4",
    "W przypadku, o którym mowa w ust. 2 pkt 1, 2 i 4, podatnicy mogą wystawiać faktury ustrukturyzowane.",
)
VAT_106NG = Podstawa(
    "DU/2004/535",
    "art. 106ng",
    "W przypadku, o którym mowa w art. 106ne ust. 3, podatnik w okresie trwania awarii wystawia faktury w postaci papierowej lub faktury elektroniczne.",
)
VAT_106NDA_1 = Podstawa(
    "DU/2004/535",
    "art. 106nda ust. 1",
    "Podatnik obowiązany do wystawiania faktur ustrukturyzowanych może wystawiać faktury w postaci elektronicznej",
)
VAT_106NF_1 = Podstawa(
    "DU/2004/535",
    "art. 106nf ust. 1",
    "W okresie trwania awarii Krajowego Systemu e-Faktur, o której mowa w art. 106ne ust. 1, podatnik wystawia faktury w postaci elektronicznej",
)
VAT_106NH_1 = Podstawa(
    "DU/2004/535",
    "art. 106nh ust. 1",
    "W okresie trwania niedostępności Krajowego Systemu e-Faktur, o której mowa w art. 106ne ust. 4, podatnik wystawia faktury w postaci elektronicznej",
)
VAT_106E_1_1 = Podstawa("DU/2004/535", "art. 106e ust. 1 pkt 1", "datę wystawienia;")
VAT_106NA_1 = Podstawa(
    "DU/2004/535",
    "art. 106na ust. 1",
    "Fakturę ustrukturyzowaną uznaje się za wystawioną w dniu jej przesłania do Krajowego Systemu e-Faktur.",
)
VAT_106NA_3 = Podstawa(
    "DU/2004/535",
    "art. 106na ust. 3",
    "Faktura ustrukturyzowana jest uznana za otrzymaną przy użyciu Krajowego Systemu e-Faktur w dniu przydzielenia w tym systemie numeru identyfikującego tę fakturę.",
)
VAT_106NA_4 = Podstawa(
    "DU/2004/535",
    "art. 106na ust. 4",
    "W przypadku udostępnienia faktury ustrukturyzowanej nabywcy, o którym mowa w art. 106gb ust. 4, w sposób inny niż przy użyciu Krajowego Systemu e-Faktur, za datę otrzymania tej faktury uznaje się datę jej faktycznego otrzymania przez tego nabywcę.",
)
VAT_106NDA_10 = Podstawa(
    "DU/2004/535",
    "art. 106nda ust. 10",
    "Za datę wystawienia faktury, o której mowa w ust. 1, uznaje się datę, o której mowa w art. 106e ust. 1 pkt 1, wskazaną przez podatnika na tej fakturze.",
)
VAT_106NDA_11_1 = Podstawa(
    "DU/2004/535",
    "art. 106nda ust. 11",
    "Za datę otrzymania faktury, o której mowa w ust. 1, uznaje się datę przydzielenia numeru identyfikującego tę fakturę w Krajowym Systemie e-Faktur.",
)
VAT_106NDA_11_2 = Podstawa(
    "DU/2004/535",
    "art. 106nda ust. 11",
    "W przypadku udostępnienia faktury, o której mowa w ust. 1, na rzecz nabywcy, o którym mowa w art. 106gb ust. 4, w sposób inny niż przy użyciu Krajowego Systemu e-Faktur, za datę otrzymania tej faktury uznaje się datę faktycznego otrzymania tej faktury przez nabywcę.",
)
VAT_106NDA_16 = Podstawa(
    "DU/2004/535",
    "art. 106nda ust. 16",
    "Za fakturę, o której mowa w ust. 1, uznaje się także fakturę ustrukturyzowaną, jeżeli data jej przesłania do Krajowego Systemu e-Faktur jest późniejsza niż data, o której mowa w art. 106e ust. 1 pkt 1, wskazana na tej fakturze.",
)
VAT_106NF_9 = Podstawa(
    "DU/2004/535",
    "art. 106nf ust. 9",
    "Za datę wystawienia faktury, o której mowa w ust. 1, uznaje się datę, o której mowa w art. 106e ust. 1 pkt 1, wskazaną przez podatnika na tej fakturze.",
)
VAT_106NF_10 = Podstawa(
    "DU/2004/535",
    "art. 106nf ust. 10",
    "Za datę otrzymania faktury, o której mowa w ust. 1, uznaje się datę jej faktycznego otrzymania przez nabywcę. W przypadku gdy data otrzymania faktury, o której mowa w ust. 1, jest późniejsza niż data przydzielenia numeru identyfikującego tę fakturę w Krajowym Systemie e-Faktur, za datę otrzymania tej faktury przez nabywcę uznaje się datę przydzielenia tego numeru, z tym że w przypadku gdy faktura, o której mowa w ust. 1, została wystawiona na rzecz nabywcy, o którym mowa w art. 106gb ust. 4, który uzgodnił sposób udostępnienia inny niż przy użyciu Krajowego Systemu e-Faktur, za datę otrzymania tej faktury uznaje się datę jej faktycznego otrzymania.",
)
VAT_106NH_4 = Podstawa(
    "DU/2004/535",
    "art. 106nh ust. 4",
    "Do faktur, o których mowa w ust. 1, przepisy art. 106nda ust. 4–15 stosuje się odpowiednio.",
)
VAT_106NHA_1 = Podstawa(
    "DU/2004/535",
    "art. 106nha pkt 1",
    "przepisy art. 106nf ust. 4, 5, 7–11 i 13 stosuje się odpowiednio.",
)
VAT_106NDA_2 = Podstawa(
    "DU/2004/535",
    "art. 106nda ust. 2",
    "jest obowiązany niezwłocznie, niepóźniej niż w następnym dniu roboczym po dniu jej wystawienia, przesłać tę fakturę do Krajowego Systemu e-Faktur",
)
VAT_106NF_4 = Podstawa(
    "DU/2004/535",
    "art. 106nf ust. 4",
    "W terminie 7 dni roboczych od dnia zakończenia awarii Krajowego Systemu e-Faktur, o której mowa w ust. 1, wskazanego w komunikacie o zakończeniu tej awarii, podatnik jest obowiązany do przesłania do Krajowego Systemu e-Faktur faktur, o których mowa w ust. 1",
)
VAT_106NF_7 = Podstawa(
    "DU/2004/535",
    "art. 106nf ust. 7",
    "W przypadku gdy w okresie trwania awarii Krajowego Systemu e-Faktur, o której mowa w art. 106ne ust. 1, albo w terminie, o którym mowa w ust. 4 i 5, został zamieszczony komunikat o wystąpieniu awarii, o którym mowa w art. 106ne ust. 3, przepisów ust. 4–6 nie stosuje się.",
)
VAT_106NH_2 = Podstawa(
    "DU/2004/535",
    "art. 106nh ust. 2",
    "niepóźniej niż w następnym dniu roboczym po dniu zakończenia okresu trwania niedostępności Krajowego Systemu e-Faktur, o której mowa w art. 106ne ust. 4.",
)
VAT_106NH_3_2 = Podstawa(
    "DU/2004/535",
    "art. 106nh ust. 3 pkt 2",
    "przepisu ust. 2 nie stosuje się.",
)
VAT_106NHA_2 = Podstawa(
    "DU/2004/535",
    "art. 106nha pkt 2",
    "podatnik nie przesyła tej faktury do Krajowego Systemu e-Faktur.",
)
VAT_145L = Podstawa(
    "DU/2004/535",
    "art. 145l",
    "jeżeli łączna wartość sprzedaży wraz z kwotą podatku u tych podatników nie przekroczyła w 2024 r. kwoty 200 000 000 zł.",
)
VAT_145M_1 = Podstawa("DU/2004/535", "art. 145m ust. 1", "jest mniejsza lub równa 10 000 zł.")
VAT_145M_2 = Podstawa(
    "DU/2004/535",
    "art. 145m ust. 2",
    "traci prawo do wystawiania faktur elektronicznych oraz faktur w postaci papierowej począwszy od faktury, którą przekroczono wartość",
)
VAT_145N_1 = Podstawa(
    "DU/2004/535",
    "art. 145n ust. 1",
    "podatnicy obowiązani do wystawiania faktur ustrukturyzowanych mogą wystawiać:",
)
VAT_145N_1_1 = Podstawa(
    "DU/2004/535",
    "art. 145n ust. 1 pkt 1",
    "faktury elektroniczne lub faktury w postaci papierowej przy zastosowaniu kas rejestrujących;",
)
VAT_145N_1_2 = Podstawa(
    "DU/2004/535",
    "art. 145n ust. 1 pkt 2",
    "paragony fiskalne uznane za faktury wystawione zgodnie z art. 106e ust. 5 pkt 3.",
)
VAT_106NI_1 = Podstawa(
    "DU/2004/535",
    "art. 106ni ust. 1",
    "naczelnik urzędu skarbowego nakłada, w drodze decyzji, na podatnika karę pieniężną w wysokości do 100 % kwoty podatku wykazanego na tej fakturze wystawionej poza Krajowym Systemem e-Faktur.",
)
VAT_106NI_4 = Podstawa(
    "DU/2004/535",
    "art. 106ni ust. 4",
    "W przypadku niedopełnienia przez podatnika obowiązku, o którym mowa w art. 106ga ust. 1, art. 106nda ust. 2, art. 106nf ust. 4 lub art. 106nh ust. 2, nie wszczyna się postępowania w sprawach o przestępstwa skarbowe lub wykroczenia skarbowe.",
)
# Ustawa nowelizująca skreśla „lub 3” w art. 106ni ust. 1 pkt 2, więc awaria całkowita nie jest objęta karą za niezgodny wzór.
NOWELA_1745_2_1 = Podstawa(
    "DU/2026/1745",
    "art. 2 pkt 1",
    "w art. 1 w pkt 24, w art. 106ni w ust. 1 w pkt 2 skreśla się wyrazy „lub 3”",
)
VAT_109A = Podstawa(
    "DU/2004/535",
    "art. 109a",
    "organ podatkowy ustala temu podatnikowi dodatkowe zobowiązanie podatkowe w wysokości odpowiadającej 100 % kwoty podatku wykazanego na tej fakturze.",
)
WYL_2 = Podstawa("DU/2025/1740", "§ 2", "Obowiązku wystawiania faktur ustrukturyzowanych nie ma w przypadku:")
WYL_2_1 = Podstawa(
    "DU/2025/1740", "§ 2 pkt 1", "świadczenia usług przejazdu autostradą płatną"
)
WYL_2_2 = Podstawa(
    "DU/2025/1740", "§ 2 pkt 2", "świadczenia usług przewozu osób na dowolną odległość"
)
WYL_2_3 = Podstawa(
    "DU/2025/1740",
    "§ 2 pkt 3",
    "świadczenia usług w zakresie kontroli i nadzoru ruchu lotniczego, za które są pobierane opłaty trasowe",
)
WYL_2_4 = Podstawa(
    "DU/2025/1740",
    "§ 2 pkt 4",
    "świadczenia usług zwolnionych od podatku od towarów i usług na podstawie art. 43 ust. 1 pkt 7 i 37–41 ustawy",
)
WYL_2_5 = Podstawa(
    "DU/2025/1740",
    "§ 2 pkt 5",
    "dostawy towarów i świadczenia usług, udokumentowanych fakturami wystawianymi przez nabywcę towarów lub usług zgodnie z art. 106d ust. 1 ustawy",
)
WYL_2_6 = Podstawa(
    "DU/2025/1740",
    "§ 2 pkt 6",
    "jeżeli podatnik, który upoważnił nabywcę towarów lub usług do wystawiania faktur w jego imieniu i na jego rzecz, nie jest zidentyfikowany",
)
WYL_3 = Podstawa(
    "DU/2025/1740",
    "§ 3",
    "Faktury ustrukturyzowane można wystawiać, mimo braku obowiązku ich wystawiania na podstawie § 2 pkt 5, w przypadku wewnątrzwspólnotowej dostawy towarów",
)
