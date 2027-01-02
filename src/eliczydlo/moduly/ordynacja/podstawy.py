"""Podstawy Ordynacji podatkowej, na które powołują się reguły wielu modułów."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Zaokrąglenie podstaw i kwot podatków do pełnych złotych, od 50 groszy w górę.
OP_63_1 = Podstawa("DU/1997/926", "art. 63 § 1")

# Art. 63 § 3 wyłącza zaokrąglenie do złotych przy zaliczaniu wpłaty, która nie pokrywa długu z odsetkami.
OP_63_3 = Podstawa("DU/1997/926", "art. 63 § 3")

# Art. 55 § 2: wpłata nie pokrywająca długu z odsetkami dzieli się proporcjonalnie na należność i odsetki.
OP_55_2 = Podstawa("DU/1997/926", "art. 55 § 2")

# Raty, na jakie rozłożono podatek albo zaległość, obejmują należność i odsetki za zwłokę.
OP_49_1 = Podstawa("DU/1997/926", "art. 49 § 1")

# Forma zapłaty podatku zależy od księgi, opłaty skarbowej i mikroprzedsiębiorcy.
OP_61_1 = Podstawa("DU/1997/926", "art. 61 § 1")
OP_61_1A = Podstawa("DU/1997/926", "art. 61 § 1a")
OP_61_1B = Podstawa("DU/1997/926", "art. 61 § 1b")
OP_61_3_1 = Podstawa("DU/1997/926", "art. 61 § 3 pkt 1")

# Wpłatę zalicza się najpierw na koszty doręczonego upomnienia. Wpłaty na import nie idą na inne długi.
OP_62_1A = Podstawa("DU/1997/926", "art. 62 § 1a")
OP_62_6 = Podstawa("DU/1997/926", "art. 62 § 6")

# Od czego liczą się odsetki i kiedy ich nie ma.
OP_53_1 = Podstawa("DU/1997/926", "art. 53 § 1")
OP_53_2 = Podstawa("DU/1997/926", "art. 53 § 2")
OP_53_4 = Podstawa("DU/1997/926", "art. 53 § 4")

# Odsetek poniżej trzykrotności opłaty za polecenie się nie nalicza.
OP_54_1_5 = Podstawa("DU/1997/926", "art. 54 § 1 pkt 5")

# Art. 56 i 56c: stawka odsetek zmienia się w dniu zmiany stopy lombardowej NBP.
OP_56_1 = Podstawa("DU/1997/926", "art. 56 § 1")
OP_56C = Podstawa("DU/1997/926", "art. 56c")

# Art. 56a i 56b: stawka obniżona i podwyższona to mnożnik stawki podstawowej.
OP_56A_1 = Podstawa("DU/1997/926", "art. 56a § 1")
OP_56B = Podstawa("DU/1997/926", "art. 56b")

# Obniżona stawka wymaga korekty w 6 miesięcy i zapłaty w 7 dni od jej złożenia.
OP_56A_1_PKT_1 = Podstawa("DU/1997/926", "art. 56a § 1 pkt 1")
OP_56A_1_PKT_2 = Podstawa("DU/1997/926", "art. 56a § 1 pkt 2")

# Art. 56b pkt 1-3: podwyższona stawka przy zaniżeniu ujawnionym przez organ, przy korekcie po czynnościach
# organu (z progiem 25 % i pięciokrotnością płacy) i przy braku deklaracji.
OP_56B_PKT_1 = Podstawa("DU/1997/926", "art. 56b pkt 1")
OP_56B_PKT_2 = Podstawa("DU/1997/926", "art. 56b pkt 2")
OP_56B_PKT_3 = Podstawa("DU/1997/926", "art. 56b pkt 3")

# Przy dodatkowym zobowiązaniu z VAT przepis art. 56b nie stosuje się.
OP_56BA = Podstawa("DU/1997/926", "art. 56ba")

# Art. 108c ust. 2 VAT: przy naliczonym z faktur zapłaconych mechanizmem podzielonej płatności art. 56b nie stosuje się.
ART_108C_UST_2_VAT = Podstawa("DU/2004/535", "art. 108c ust. 2")

# Termin na czynność z ustawy podatkowej przesuwa się na następny dzień roboczy.
OP_12_5 = Podstawa("DU/1997/926", "art. 12 § 5")

# Art. 57 § 2, 3, 5 i 7: stawka opłaty prolongacyjnej, dzień decyzji, klęska żywiołowa i uchwała gminy.
OP_57_2 = Podstawa("DU/1997/926", "art. 57 § 2")
OP_57_3 = Podstawa("DU/1997/926", "art. 57 § 3")
OP_57_5 = Podstawa("DU/1997/926", "art. 57 § 5")
OP_57_7 = Podstawa("DU/1997/926", "art. 57 § 7")

# Rozporządzenie o naliczaniu odsetek: wzór opłaty prolongacyjnej, początek i koniec okresu oraz osobno każda rata.
R_3 = Podstawa("DU/2005/1373", "§ 3")
R_11_1 = Podstawa("DU/2005/1373", "§ 11 pkt 1")
R_11_2 = Podstawa("DU/2005/1373", "§ 11 pkt 2")
R_12_1 = Podstawa("DU/2005/1373", "§ 12 ust. 1")
R_12_2 = Podstawa("DU/2005/1373", "§ 12 ust. 2")

# Art. 67a § 3-13 (wprowadzone przez DU/2026/875 art. 6): milczące załatwienie wniosku o umorzenie.
OP_67A_3 = Podstawa("DU/1997/926", "art. 67a § 3")
OP_67A_4 = Podstawa("DU/1997/926", "art. 67a § 4")
OP_67A_5 = Podstawa("DU/1997/926", "art. 67a § 5")
OP_67A_6 = Podstawa("DU/1997/926", "art. 67a § 6")
OP_67A_7 = Podstawa("DU/1997/926", "art. 67a § 7")
OP_67A_13 = Podstawa("DU/1997/926", "art. 67a § 13")

# Rozporządzenie o naliczaniu odsetek: wzór Kz × L × O / 365 i jego odmiany dla stawek obniżonej i podwyższonej.
ODS_2_1 = Podstawa("DU/2005/1373", "§ 2 ust. 1")
ODS_2A_1 = Podstawa("DU/2005/1373", "§ 2a ust. 1")
ODS_2B_1 = Podstawa("DU/2005/1373", "§ 2b ust. 1")

# Art. 13a ust. 1 ustawy o przeciwdziałaniu nadmiernym opóźnieniom w transakcjach handlowych.
OPOZ_13A_1 = Podstawa(
    "DU/2013/403",
    "art. 13a ust. 1",
    "w terminie do dnia 30 kwietnia roku bezpośrednio następującego po roku, "
    "w którym ich indywidualne dane zostały podane do publicznej wiadomości",
)

# Art. 81 § 2b: korekta z nadpłatą większą niż 10 000 zł składa się wraz z pisemnym uzasadnieniem.
OP_81_2B = Podstawa("DU/1997/926", "art. 81 § 2b")

# Art. 77 § 2 pkt 1 i 3: zwrot nadpłaty z korekty złożonej do upływu terminu zeznania.
OP_77_2_1 = Podstawa("DU/1997/926", "art. 77 § 2 pkt 1")
OP_77_2_3 = Podstawa("DU/1997/926", "art. 77 § 2 pkt 3")

# Urząd właściwy przy zmianie właściwości w trakcie okresu i po jego zakończeniu.
OP_18_1 = Podstawa("DU/1997/926", "art. 18 § 1")
OP_18A_1 = Podstawa("DU/1997/926", "art. 18a § 1")

# Art. 18 § 2 odsyła inny urząd do rozporządzenia, którego program nie zna. Zaliczek i zeznania rocznego nie wybiera.
OP_18_2 = Podstawa("DU/1997/926", "art. 18 § 2")

# Postępowanie albo kontrola wszczęta wcześniej zachowuje urząd mimo zmiany właściwości.
OP_18B_1 = Podstawa("DU/1997/926", "art. 18b § 1")

# Art. 45 ust. 1b ustawy o PIT: zeznanie roczne składa się urzędowi skarbowemu według miejsca zamieszkania.
PIT_45_1B = Podstawa("DU/1991/350", "art. 45 ust. 1b")

# Art. 45 ust. 1 zdanie drugie ustawy o PIT: zeznanie złożone przed 15 lutego uznaje się za złożone 15 lutego.
PIT_45_1 = Podstawa("DU/1991/350", "art. 45 ust. 1")

# Termin zachowany, gdy pismo przed jego upływem zostało wysłane, nadane albo złożone w jednej z dróg z pkt 1 i 2.
OP_12_6 = Podstawa("DU/1997/926", "art. 12 § 6")
OP_12_6_1 = Podstawa("DU/1997/926", "art. 12 § 6 pkt 1")
OP_12_6_2 = Podstawa("DU/1997/926", "art. 12 § 6 pkt 2")

# Art. 41 ustawy o doręczeniach elektronicznych: dowód otrzymania pisma wysłanego na adres do doręczeń elektronicznych.
DOR_41 = Podstawa("DU/2020/2320", "art. 41")

# Zawieszenie prawa do korekty w czasie postępowania albo kontroli i jego przywrócenie po zakończeniu.
OP_81B_1_1 = Podstawa("DU/1997/926", "art. 81b § 1 pkt 1")
OP_81B_1_2A = Podstawa("DU/1997/926", "art. 81b § 1 pkt 2 lit. a")
OP_81B_1_2B = Podstawa("DU/1997/926", "art. 81b § 1 pkt 2 lit. b")

# Jedna korekta w postępowaniu o unikanie opodatkowania, w 14 dni od doręczenia, z uzasadnieniem.
OP_81B_1A = Podstawa("DU/1997/926", "art. 81b § 1a")
OP_81B_1F = Podstawa("DU/1997/926", "art. 81b § 1f")

# Ustawa o KAS, kontrola celno-skarbowa: korekta w jej trakcie (art. 62 ust. 4, 4c) i po wyniku (art. 82 ust. 3, 4, art. 83 ust. 1a, 1c).
KAS_62_4 = Podstawa("DU/2016/1947", "art. 62 ust. 4")
KAS_62_4C = Podstawa("DU/2016/1947", "art. 62 ust. 4c")
KAS_82_3 = Podstawa("DU/2016/1947", "art. 82 ust. 3")
KAS_82_4 = Podstawa("DU/2016/1947", "art. 82 ust. 4")
KAS_83_1A = Podstawa("DU/2016/1947", "art. 83 ust. 1a")
KAS_83_1C = Podstawa("DU/2016/1947", "art. 83 ust. 1c")
KAS_83_3 = Podstawa("DU/2016/1947", "art. 83 ust. 3")

# Wpłata na mikrorachunek podatkowy każdego podatnika, płatnika i urzędu oraz składnia jego numeru.
OP_61B_1 = Podstawa("DU/1997/926", "art. 61b § 1")
OP_61B_2 = Podstawa("DU/1997/926", "art. 61b § 2")
# Art. 61b § 2 pkt 3: numer porządkowy rachunku, w którym jest identyfikator podatnika albo płatnika.
OP_61B_2_PKT_3 = Podstawa("DU/1997/926", "art. 61b § 2 pkt 3")
# Objaśnienie pola 09 formularza wpłaty (NIP albo PESEL, a litera N albo P) jest w załączniku nr 2 do DU/2026/537.
# Gramatyka nie zna pola, więc jednostką jest zał. 2.
OP_POLE_09 = Podstawa("DU/2026/537", "zał. 2")
# Załącznik do DU/2026/1510: symbol formularza na przelewie jest w wykazie rodzajów płatności (cz. II).
# Gramatyka nie przyjmuje załącznika bez numeru, więc jednostką jest zał. 1.
ZALACZNIK_DU_2026_1510 = Podstawa("DU/2026/1510", "zał. 1")

# Zwrot podatku w 30 dni od deklaracji, a oprocentowanie po tym terminie.
OP_76B_1A_PKT_2 = Podstawa("DU/1997/926", "art. 76b § 1a pkt 2")
OP_76B_1C_PKT_2 = Podstawa("DU/1997/926", "art. 76b § 1c pkt 2")

# Terminy zwrotu nadpłaty według przyczyny powstania i dnia, od którego liczy się termin.
OP_77_1_PKT_1 = Podstawa("DU/1997/926", "art. 77 § 1 pkt 1")
OP_77_1_PKT_2 = Podstawa("DU/1997/926", "art. 77 § 1 pkt 2")
OP_77_1_PKT_3 = Podstawa("DU/1997/926", "art. 77 § 1 pkt 3")
OP_77_1_PKT_4 = Podstawa("DU/1997/926", "art. 77 § 1 pkt 4")
OP_77_1_PKT_4A = Podstawa("DU/1997/926", "art. 77 § 1 pkt 4a")
OP_77_1_PKT_5 = Podstawa("DU/1997/926", "art. 77 § 1 pkt 5")
OP_77_1_PKT_5A = Podstawa("DU/1997/926", "art. 77 § 1 pkt 5a")
OP_77_1_PKT_6 = Podstawa("DU/1997/926", "art. 77 § 1 pkt 6")

# Nadpłata podlega oprocentowaniu jak zaległość, a nie podlega, gdy nie przekracza progu.
OP_78_1 = Podstawa("DU/1997/926", "art. 78 § 1")
OP_78_2 = Podstawa("DU/1997/926", "art. 78 § 2")

# Art. 78 § 3: od kiedy przysługuje oprocentowanie przy każdej przyczynie nadpłaty.
OP_78_3_PKT_1 = Podstawa("DU/1997/926", "art. 78 § 3 pkt 1")
OP_78_3_PKT_3_LIT_A = Podstawa("DU/1997/926", "art. 78 § 3 pkt 3 lit. a")
OP_78_3_PKT_3_LIT_B = Podstawa("DU/1997/926", "art. 78 § 3 pkt 3 lit. b")
# Art. 78 § 3 pkt 3 lit. c w brzmieniu do 30.09.2026 (DU/2025/111): korekta bez decyzji,
# gdy nadpłata nie została zwrócona w terminie zwrotu z przyczyny korekty bez decyzji.
OP_78_3_PKT_3_LIT_C = Podstawa("DU/1997/926", "art. 78 § 3 pkt 3 lit. c")
OP_78_3_PKT_3A = Podstawa("DU/1997/926", "art. 78 § 3 pkt 3a")
OP_78_3_PKT_3B_LIT_A = Podstawa("DU/1997/926", "art. 78 § 3 pkt 3b lit. a")
OP_78_3_PKT_3B_LIT_B = Podstawa("DU/1997/926", "art. 78 § 3 pkt 3b lit. b")
OP_78_3_PKT_4 = Podstawa("DU/1997/926", "art. 78 § 3 pkt 4")
OP_78_3_PKT_4A = Podstawa("DU/1997/926", "art. 78 § 3 pkt 4a")

# Art. 22 ustawy zmieniającej (DU/2026/846): nadpłata ze skorygowanej deklaracji sprzed 1.10.2026 ma stare zasady oprocentowania.
OP_22_DU_2026_846 = Podstawa("DU/2026/846", "art. 22")

# Art. 87 ustawy o VAT: zwrot VAT ma własne terminy i oprocentowanie, więc pierwszeństwo ma ta ustawa.
ART_87_VAT = Podstawa("DU/2004/535", "art. 87")
