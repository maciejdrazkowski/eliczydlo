"""Stałe `Podstawa` modułu CIT. Dopisuje je każdy krok swoim fragmentem, a tekst aktów jest w DU/1992/86 (t.j. 2026 poz. 554)."""

from __future__ import annotations

from datetime import date

from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.wybor import Brak, Gdy, Stan

# Początek tekstu DU/2026/554, od którego program zna brzmienie art. 8 i art. 28h ustawy o CIT.
OD_ROKU_PODATKOWEGO = date(2026, 3, 18)
_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)

# Rok podatkowy i jego granice, art. 8.
CIT_8_1 = Podstawa("DU/1992/86", "art. 8 ust. 1")
CIT_8_2 = Podstawa("DU/1992/86", "art. 8 ust. 2")
CIT_8_2A = Podstawa("DU/1992/86", "art. 8 ust. 2a")
CIT_8_3 = Podstawa("DU/1992/86", "art. 8 ust. 3")
CIT_8_6 = Podstawa("DU/1992/86", "art. 8 ust. 6")

# Podatnicy CIT, art. 1 ust. 1. JDG i spółka cywilna nie są podatnikami tego podatku.
CIT_1_1 = Podstawa("DU/1992/86", "art. 1 ust. 1")
# Podatnik na ryczałcie nie podlega zasadom ogólnym, art. 28h ust. 1.
CIT_28H_1 = Podstawa("DU/1992/86", "art. 28h ust. 1")

# Ulga na złe długi, art. 18f i art. 25 ust. 19 ustawy o CIT.
CIT_18F_1_1 = Podstawa("DU/1992/86", "art. 18f ust. 1 pkt 1")
CIT_18F_1_2 = Podstawa("DU/1992/86", "art. 18f ust. 1 pkt 2")
CIT_18F_3 = Podstawa("DU/1992/86", "art. 18f ust. 3")
CIT_18F_8 = Podstawa("DU/1992/86", "art. 18f ust. 8")
CIT_18F_10_1 = Podstawa("DU/1992/86", "art. 18f ust. 10 pkt 1")
CIT_18F_10_2 = Podstawa("DU/1992/86", "art. 18f ust. 10 pkt 2")
CIT_18F_10_3 = Podstawa("DU/1992/86", "art. 18f ust. 10 pkt 3")
CIT_18F_11 = Podstawa("DU/1992/86", "art. 18f ust. 11")
CIT_18F_13 = Podstawa("DU/1992/86", "art. 18f ust. 13")
CIT_18F_17 = Podstawa("DU/1992/86", "art. 18f ust. 17")
CIT_18F_18 = Podstawa("DU/1992/86", "art. 18f ust. 18")
CIT_25_19_1 = Podstawa("DU/1992/86", "art. 25 ust. 19 pkt 1")
CIT_25_19_2 = Podstawa("DU/1992/86", "art. 25 ust. 19 pkt 2")

# Wspólne odmowy zapisane raz, bo każdy wybór modułu CIT odmawia tym samym kodem i tekstem.
BRAK_FORMA = Brak(
    gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
    stan=Stan.NIE_DOTYCZY,
    kod="cit.nie_podatnik",
    komunikat="Ta firma nie płaci CIT.",
    co_dalej="Sprawdź formę firmy w ustawieniach.",
    okno=_OKNO_OD_ROKU,
    przepisy=(CIT_1_1,),
)
BRAK_RYCZALT = Brak(
    gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT_ESTONSKI,)),
    stan=Stan.NIE_DOTYCZY,
    kod="cit.podatnik_na_ryczalcie",
    komunikat="Spółka jest na ryczałcie od dochodów spółek, więc nie liczy tego podatku.",
    co_dalej="Otwórz ryczałt od dochodów spółek.",
    okno=_OKNO_OD_ROKU,
    przepisy=(CIT_28H_1,),
)

# Usługi o niskiej wartości dodanej, art. 11f.
CIT_11F_1 = Podstawa("DU/1992/86", "art. 11f ust. 1")
CIT_11F_1_1 = Podstawa("DU/1992/86", "art. 11f ust. 1 pkt 1")
CIT_11F_1_1A = Podstawa("DU/1992/86", "art. 11f ust. 1 pkt 1 lit. a")
CIT_11F_1_1B = Podstawa("DU/1992/86", "art. 11f ust. 1 pkt 1 lit. b")
CIT_11F_1_2 = Podstawa("DU/1992/86", "art. 11f ust. 1 pkt 2")
CIT_11F_1_3 = Podstawa("DU/1992/86", "art. 11f ust. 1 pkt 3")
CIT_11F_2 = Podstawa("DU/1992/86", "art. 11f ust. 2")
CIT_11F_2_1 = Podstawa("DU/1992/86", "art. 11f ust. 2 pkt 1")
CIT_11F_2_2 = Podstawa("DU/1992/86", "art. 11f ust. 2 pkt 2")
CIT_11F_2_3 = Podstawa("DU/1992/86", "art. 11f ust. 2 pkt 3")
CIT_11F_2_4 = Podstawa("DU/1992/86", "art. 11f ust. 2 pkt 4")

# Pożyczki, art. 11g.
CIT_11G_1_1 = Podstawa("DU/1992/86", "art. 11g ust. 1 pkt 1")
CIT_11G_1_2 = Podstawa("DU/1992/86", "art. 11g ust. 1 pkt 2")
CIT_11G_1_3 = Podstawa("DU/1992/86", "art. 11g ust. 1 pkt 3")
CIT_11G_1_4 = Podstawa("DU/1992/86", "art. 11g ust. 1 pkt 4")
CIT_11G_1_5 = Podstawa("DU/1992/86", "art. 11g ust. 1 pkt 5")
# Stopa zmienna od roku podatkowego rozpoczętego po 31.12.2026.
CIT_11G_STOPA = Podstawa("DU/2026/1585", "art. 4 ust. 2 pkt 1")

# Wyłączenia z lokalnej dokumentacji cen transferowych: usługi i pożyczki, art. 11n.
CIT_11N_11 = Podstawa("DU/1992/86", "art. 11n pkt 11")
CIT_11N_12 = Podstawa("DU/1992/86", "art. 11n pkt 12")

# Ryczałt od dochodów spółek: termin przyspieszony, gdy zdarzenie wypada przed zwykłym terminem rozdysponowania.
CIT_28T_3 = Podstawa("DU/1992/86", "art. 28t ust. 3")

# Powiązania w ryczałcie od dochodów spółek: próg 5 % według art. 28c pkt 1 i inne powiązanie z art. 11a.
CIT_28C_1 = Podstawa("DU/1992/86", "art. 28c pkt 1")
CIT_11A_1_4 = Podstawa("DU/1992/86", "art. 11a ust. 1 pkt 4")

# Warunki podatnika ryczałtu od dochodów spółek, art. 28j ust. 1.
CIT_28J_1_2 = Podstawa("DU/1992/86", "art. 28j ust. 1 pkt 2")
CIT_28J_1_2_G = Podstawa("DU/1992/86", "art. 28j ust. 1 pkt 2 lit. g")
CIT_28J_1_3_A = Podstawa("DU/1992/86", "art. 28j ust. 1 pkt 3 lit. a")
CIT_28J_1_3_B = Podstawa("DU/1992/86", "art. 28j ust. 1 pkt 3 lit. b")
# Brzmienie od 1.01.2027: w wydatkach liczą się też umowy o pracę, art. 2 pkt 15 lit. a DU/2026/1585.
CIT_28J_1_3_B_NOWE = Podstawa("DU/2026/1585", "art. 2 pkt 15 lit. a")
CIT_28J_1_4 = Podstawa("DU/1992/86", "art. 28j ust. 1 pkt 4")
CIT_28J_1_5 = Podstawa("DU/1992/86", "art. 28j ust. 1 pkt 5")
CIT_28J_1_6 = Podstawa("DU/1992/86", "art. 28j ust. 1 pkt 6")

# Rozpoczęcie działalności i mały podatnik, art. 28j ust. 2 i 3.
CIT_28J_2_1 = Podstawa("DU/1992/86", "art. 28j ust. 2 pkt 1")
CIT_28J_2_2 = Podstawa("DU/1992/86", "art. 28j ust. 2 pkt 2")
CIT_28J_3_1 = Podstawa("DU/1992/86", "art. 28j ust. 3 pkt 1")
CIT_28J_3_2 = Podstawa("DU/1992/86", "art. 28j ust. 3 pkt 2")

# Kapitał własny ryczałtu, art. 28d, i rok podatkowy, art. 28e, oraz podział zysku, art. 28m ust. 1 pkt 5.
CIT_28D_1_2 = Podstawa("DU/1992/86", "art. 28d ust. 1 pkt 2")
CIT_28D_2 = Podstawa("DU/1992/86", "art. 28d ust. 2")
CIT_28E_1 = Podstawa("DU/1992/86", "art. 28e ust. 1")
CIT_28M_1_5 = Podstawa("DU/1992/86", "art. 28m ust. 1 pkt 5")

# Wybór ryczałtu w trakcie roku, art. 28j ust. 5, uchylony od 1.01.2027 tą samą ustawą, art. 2 pkt 15 lit. b i art. 6.
CIT_28J_5 = Podstawa("DU/1992/86", "art. 28j ust. 5")
CIT_28J_5_UCHYLONY = Podstawa("DU/2026/1585", "art. 2 pkt 15 lit. b")
WEJSCIE_W_ZYCIE_2027 = Podstawa("DU/2026/1585", "art. 6")

# Sprawozdanie finansowe za 2026 przekazane Szefowi KAS do 31.01.2027, przepis przejściowy.
CIT_2026_5_1 = Podstawa("DU/2026/1585", "art. 5 ust. 1")

# Dochód z ryczałtu od dochodów spółek, art. 28m ust. 1 pkt 1 i 2, w tym zaliczka z ust. 2.
CIT_28M_1_1 = Podstawa("DU/1992/86", "art. 28m ust. 1 pkt 1")
CIT_28M_1_1_A = Podstawa("DU/1992/86", "art. 28m ust. 1 pkt 1 lit. a")
CIT_28M_1_1_B = Podstawa("DU/1992/86", "art. 28m ust. 1 pkt 1 lit. b")
CIT_28M_1_3 = Podstawa("DU/1992/86", "art. 28m ust. 1 pkt 3")
CIT_28M_1_4 = Podstawa("DU/1992/86", "art. 28m ust. 1 pkt 4")
CIT_28M_1_6 = Podstawa("DU/1992/86", "art. 28m ust. 1 pkt 6")
CIT_28M_2 = Podstawa("DU/1992/86", "art. 28m ust. 2")

# Ukryte zyski, art. 28m ust. 3 i jego punkty. Brzmienie od 1.01.2027 wprowadza art. 2 pkt 16 lit. a i b tej samej ustawy.
CIT_28M_3 = Podstawa("DU/1992/86", "art. 28m ust. 3")
CIT_28M_3_NOWE = Podstawa("DU/2026/1585", "art. 2 pkt 16 lit. a")
CIT_28M_3A_NOWE = Podstawa("DU/2026/1585", "art. 2 pkt 16 lit. b")
CIT_28M_3_PKT_1 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 1")
CIT_28M_3_PKT_2 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 2")
CIT_28M_3_PKT_3 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 3")
CIT_28M_3_PKT_4 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 4")
CIT_28M_3_PKT_5 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 5")
CIT_28M_3_PKT_6 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 6")
CIT_28M_3_PKT_7 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 7")
CIT_28M_3_PKT_8 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 8")
CIT_28M_3_PKT_9 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 9")
CIT_28M_3_PKT_10 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 10")
CIT_28M_3_PKT_11 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 11")
CIT_28M_3_PKT_12 = Podstawa("DU/1992/86", "art. 28m ust. 3 pkt 12")

# Wyłączenia z ukrytych zysków i wydatków, art. 28m ust. 4, 4a i 5.
CIT_28M_4_1 = Podstawa("DU/1992/86", "art. 28m ust. 4 pkt 1")
CIT_28M_4_2A = Podstawa("DU/1992/86", "art. 28m ust. 4 pkt 2 lit. a")
CIT_28M_4_2B = Podstawa("DU/1992/86", "art. 28m ust. 4 pkt 2 lit. b")
CIT_28M_4_3 = Podstawa("DU/1992/86", "art. 28m ust. 4 pkt 3")
CIT_28M_4A_2 = Podstawa("DU/1992/86", "art. 28m ust. 4a pkt 2")

# Zmiana wartości składników majątku, art. 28m ust. 6 i 7.
CIT_28M_6 = Podstawa("DU/1992/86", "art. 28m ust. 6")
CIT_28M_7 = Podstawa("DU/1992/86", "art. 28m ust. 7")

# Kwoty z rozdziału 3a, które liczą się do nieujawnionych operacji.
CIT_28H_2 = Podstawa("DU/1992/86", "art. 28h ust. 2")

# Rozdysponowany dochód po wyjściu z ryczałtu, art. 28h ust. 3 i 4. Od 1.01.2027 ust. 4 ma brzmienie z DU/2026/1585.
CIT_28H_3 = Podstawa("DU/1992/86", "art. 28h ust. 3")
CIT_28H_4 = Podstawa("DU/1992/86", "art. 28h ust. 4")
CIT_28H_4_NOWE = Podstawa("DU/2026/1585", "art. 2 pkt 14")

# Podstawa ryczałtu od dochodów spółek, art. 28n ust. 1, korekty zagraniczne z ust. 4 do 6 i odliczenia z art. 28p.
CIT_28N_1_1 = Podstawa("DU/1992/86", "art. 28n ust. 1 pkt 1")
CIT_28N_1_2 = Podstawa("DU/1992/86", "art. 28n ust. 1 pkt 2")
CIT_28N_1_3 = Podstawa("DU/1992/86", "art. 28n ust. 1 pkt 3")
CIT_28N_1_4 = Podstawa("DU/1992/86", "art. 28n ust. 1 pkt 4")
CIT_28N_1_5 = Podstawa("DU/1992/86", "art. 28n ust. 1 pkt 5")
CIT_28N_4 = Podstawa("DU/1992/86", "art. 28n ust. 4")
CIT_28N_5 = Podstawa("DU/1992/86", "art. 28n ust. 5")
CIT_28N_6 = Podstawa("DU/1992/86", "art. 28n ust. 6")
CIT_28P_1 = Podstawa("DU/1992/86", "art. 28p ust. 1")
CIT_28P_2 = Podstawa("DU/1992/86", "art. 28p ust. 2")
CIT_28P_3 = Podstawa("DU/1992/86", "art. 28p ust. 3")

# Stawka ryczałtu: 10 % dla małego podatnika i rozpoczynającego, 20 % dla pozostałych, art. 28o ust. 1.
CIT_28O_1_1 = Podstawa("DU/1992/86", "art. 28o ust. 1 pkt 1")
CIT_28O_1_2 = Podstawa("DU/1992/86", "art. 28o ust. 1 pkt 2")

# Czteroletni okres ryczałtu i rezygnacja w CIT-8E, art. 28f ust. 1 i 2.
CIT_28F_1 = Podstawa("DU/1992/86", "art. 28f ust. 1")
CIT_28F_2 = Podstawa("DU/1992/86", "art. 28f ust. 2")

# Wyłączenia z ryczałtu, art. 28k ust. 1 pkt 1 do 6 i ust. 2. Pkt 3 po zmianie DU/2026/1542 art. 6 pkt 9 dotyczy tylko art. 17 ust. 1 pkt 34a.
CIT_28K_1_1 = Podstawa("DU/1992/86", "art. 28k ust. 1 pkt 1")
CIT_28K_1_2 = Podstawa("DU/1992/86", "art. 28k ust. 1 pkt 2")
CIT_28K_1_3 = Podstawa("DU/1992/86", "art. 28k ust. 1 pkt 3")
CIT_28K_1_4 = Podstawa("DU/1992/86", "art. 28k ust. 1 pkt 4")
CIT_28K_1_5 = Podstawa("DU/1992/86", "art. 28k ust. 1 pkt 5")
CIT_28K_1_5_A = Podstawa("DU/1992/86", "art. 28k ust. 1 pkt 5 lit. a")
CIT_28K_1_5_B = Podstawa("DU/1992/86", "art. 28k ust. 1 pkt 5 lit. b")
CIT_28K_1_5_C = Podstawa("DU/1992/86", "art. 28k ust. 1 pkt 5 lit. c")
CIT_28K_1_6 = Podstawa("DU/1992/86", "art. 28k ust. 1 pkt 6")
CIT_28K_1_6_A = Podstawa("DU/1992/86", "art. 28k ust. 1 pkt 6 lit. a")
CIT_28K_1_6_B = Podstawa("DU/1992/86", "art. 28k ust. 1 pkt 6 lit. b")
CIT_28K_2 = Podstawa("DU/1992/86", "art. 28k ust. 2")
# Dochody z zezwolenia SSE, art. 17 ust. 1 pkt 34, uchylone od 1.01.2027 przez DU/2026/1542 art. 6 (zmiana art. 17).
CIT_17_1_34 = Podstawa("DU/1992/86", "art. 17 ust. 1 pkt 34")
CIT_17_1_34A = Podstawa("DU/1992/86", "art. 17 ust. 1 pkt 34a")

# Utrata prawa do ryczałtu, art. 28l ust. 1 pkt 1, 3 i 4 lit. a do d oraz ust. 2, czyli ponowne zawiadomienie.
CIT_28L_1_1 = Podstawa("DU/1992/86", "art. 28l ust. 1 pkt 1")
CIT_28L_1_3 = Podstawa("DU/1992/86", "art. 28l ust. 1 pkt 3")
CIT_28L_1_4 = Podstawa("DU/1992/86", "art. 28l ust. 1 pkt 4")
CIT_28L_1_4_A = Podstawa("DU/1992/86", "art. 28l ust. 1 pkt 4 lit. a")
CIT_28L_1_4_B = Podstawa("DU/1992/86", "art. 28l ust. 1 pkt 4 lit. b")
CIT_28L_1_4_C = Podstawa("DU/1992/86", "art. 28l ust. 1 pkt 4 lit. c")
CIT_28L_1_4_D = Podstawa("DU/1992/86", "art. 28l ust. 1 pkt 4 lit. d")
CIT_28L_2 = Podstawa("DU/1992/86", "art. 28l ust. 2")

# Oświadczenie wspólnika o podmiotach, w których ma udziały, art. 28s ust. 1 i 2.
CIT_28S_1 = Podstawa("DU/1992/86", "art. 28s ust. 1")
CIT_28S_2 = Podstawa("DU/1992/86", "art. 28s ust. 2")

# Dokumentacja cen transferowych, art. 11k do 11s. Progi, terminy i wyłączenia, w tekście DU/2026/554.
CIT_11K_1 = Podstawa("DU/1992/86", "art. 11k ust. 1")
CIT_11K_2 = Podstawa("DU/1992/86", "art. 11k ust. 2")
CIT_11K_2A = Podstawa("DU/1992/86", "art. 11k ust. 2a")
CIT_11N = Podstawa("DU/1992/86", "art. 11n")
CIT_11O_1 = Podstawa("DU/1992/86", "art. 11o ust. 1")
CIT_11P_1 = Podstawa("DU/1992/86", "art. 11p ust. 1")
CIT_11P_1_2 = Podstawa("DU/1992/86", "art. 11p ust. 1 pkt 2")
CIT_11Q_3A_1 = Podstawa("DU/1992/86", "art. 11q ust. 3a pkt 1")
CIT_11Q_3A_2 = Podstawa("DU/1992/86", "art. 11q ust. 3a pkt 2")
CIT_11Q_3B = Podstawa("DU/1992/86", "art. 11q ust. 3b")
CIT_11R = Podstawa("DU/1992/86", "art. 11r")
CIT_11S_1 = Podstawa("DU/1992/86", "art. 11s ust. 1")
CIT_11S_3 = Podstawa("DU/1992/86", "art. 11s ust. 3")

# Informacja o cenach transferowych, spółka z o.o., art. 11t. Dawne brzmienie ust. 2 pkt 7 i ust. 4 dotyczy lat
# rozpoczętych przed 1.01.2026, art. 4 ust. 1 ustawy z 2026 r. (DU/2026/1371).
CIT_11T_1 = Podstawa("DU/1992/86", "art. 11t ust. 1")
CIT_11T_2 = Podstawa("DU/1992/86", "art. 11t ust. 2")
CIT_11T_2_7 = Podstawa("DU/1992/86", "art. 11t ust. 2 pkt 7")
CIT_11T_2C = Podstawa("DU/1992/86", "art. 11t ust. 2c")
CIT_11T_2D = Podstawa("DU/1992/86", "art. 11t ust. 2d")
CIT_11T_4 = Podstawa("DU/1992/86", "art. 11t ust. 4")

# Mały podatnik, art. 4a pkt 10, i stawka CIT, art. 19 ust. 1 do 1e.
CIT_4A_10 = Podstawa("DU/1992/86", "art. 4a pkt 10")
CIT_19_1 = Podstawa("DU/1992/86", "art. 19 ust. 1")
CIT_19_1_1 = Podstawa("DU/1992/86", "art. 19 ust. 1 pkt 1")
CIT_19_1_2 = Podstawa("DU/1992/86", "art. 19 ust. 1 pkt 2")
CIT_19_1_2_A = Podstawa("DU/1992/86", "art. 19 ust. 1 pkt 2 lit. a")
CIT_19_1_2_B = Podstawa("DU/1992/86", "art. 19 ust. 1 pkt 2 lit. b")
CIT_19_1A = Podstawa("DU/1992/86", "art. 19 ust. 1a")
CIT_19_1A_1 = Podstawa("DU/1992/86", "art. 19 ust. 1a pkt 1")
CIT_19_1A_3 = Podstawa("DU/1992/86", "art. 19 ust. 1a pkt 3")
CIT_19_1A_4 = Podstawa("DU/1992/86", "art. 19 ust. 1a pkt 4")
CIT_19_1A_5 = Podstawa("DU/1992/86", "art. 19 ust. 1a pkt 5")
CIT_19_1C_1 = Podstawa("DU/1992/86", "art. 19 ust. 1c pkt 1")
CIT_19_1C_2A = Podstawa("DU/1992/86", "art. 19 ust. 1c pkt 2 lit. a")
CIT_19_1C_2B = Podstawa("DU/1992/86", "art. 19 ust. 1c pkt 2 lit. b")
CIT_19_1D = Podstawa("DU/1992/86", "art. 19 ust. 1d")
CIT_19_1E = Podstawa("DU/1992/86", "art. 19 ust. 1e")

# To samo dla podatników PIT, art. 23w do 23ze ustawy o PIT (DU/1991/350, tekst DU/2026/592).
PIT_23W_1 = Podstawa("DU/1991/350", "art. 23w ust. 1")
PIT_23W_2 = Podstawa("DU/1991/350", "art. 23w ust. 2")
PIT_23W_2A = Podstawa("DU/1991/350", "art. 23w ust. 2a")
PIT_23Z = Podstawa("DU/1991/350", "art. 23z")
PIT_23ZA_1 = Podstawa("DU/1991/350", "art. 23za ust. 1")
PIT_23ZB_1_2 = Podstawa("DU/1991/350", "art. 23zb ust. 1 pkt 2")
PIT_23ZB_1 = Podstawa("DU/1991/350", "art. 23zb ust. 1")
PIT_23ZC_3A_1 = Podstawa("DU/1991/350", "art. 23zc ust. 3a pkt 1")
PIT_23ZC_3A_2 = Podstawa("DU/1991/350", "art. 23zc ust. 3a pkt 2")
PIT_23ZC_3B = Podstawa("DU/1991/350", "art. 23zc ust. 3b")
PIT_23ZD = Podstawa("DU/1991/350", "art. 23zd")
PIT_23ZE_1 = Podstawa("DU/1991/350", "art. 23ze ust. 1")
PIT_23ZE_3 = Podstawa("DU/1991/350", "art. 23ze ust. 3")

# Informacja o cenach transferowych, JDG i spółka cywilna, art. 23zf. Dawne brzmienie ust. 2 pkt 7 i ust. 4 dotyczy
# lat rozpoczętych przed 1.01.2026, art. 4 ust. 1 ustawy z 2026 r. (DU/2026/1371).
PIT_23ZF_1 = Podstawa("DU/1991/350", "art. 23zf ust. 1")
PIT_23ZF_2 = Podstawa("DU/1991/350", "art. 23zf ust. 2")
PIT_23ZF_2_7 = Podstawa("DU/1991/350", "art. 23zf ust. 2 pkt 7")
PIT_23ZF_2C = Podstawa("DU/1991/350", "art. 23zf ust. 2c")
PIT_23ZF_2D = Podstawa("DU/1991/350", "art. 23zf ust. 2d")
PIT_23ZF_3 = Podstawa("DU/1991/350", "art. 23zf ust. 3")
PIT_23ZF_4 = Podstawa("DU/1991/350", "art. 23zf ust. 4")

# Różnice podatkowe: wynik okresu z przychodów i kosztów spoza ksiąg, art. 7 ust. 2 i 3.
CIT_7_2 = Podstawa("DU/1992/86", "art. 7 ust. 2")
CIT_7_3 = Podstawa("DU/1992/86", "art. 7 ust. 3")

# Koszt uzyskania przychodów równy odpisom z art. 16a do 16m, art. 15 ust. 6.
CIT_15_6 = Podstawa("DU/1992/86", "art. 15 ust. 6")

# Koszt z dopłat i zysku zatrzymanego, art. 15cb: koszt roku, limit, pokrycie straty, 3 lata, zwrot, przejęcie.
CIT_15CB_1 = Podstawa("DU/1992/86", "art. 15cb ust. 1")
CIT_15CB_2 = Podstawa("DU/1992/86", "art. 15cb ust. 2")
CIT_15CB_3 = Podstawa("DU/1992/86", "art. 15cb ust. 3")
CIT_15CB_4 = Podstawa("DU/1992/86", "art. 15cb ust. 4")
CIT_15CB_5 = Podstawa("DU/1992/86", "art. 15cb ust. 5")
CIT_15CB_7 = Podstawa("DU/1992/86", "art. 15cb ust. 7")
CIT_15CB_8 = Podstawa("DU/1992/86", "art. 15cb ust. 8")
CIT_15CB_10 = Podstawa("DU/1992/86", "art. 15cb ust. 10")

# Wydatki niestanowiące kosztów, art. 16 ust. 1. Każdy punkt ma własną stałą, bo kategorie NKUP cytują je osobno.
CIT_16_1 = Podstawa("DU/1992/86", "art. 16 ust. 1")
CIT_16_1_14 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 14")
CIT_16_1_15 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 15")
CIT_16_1_18 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 18")
CIT_16_1_28 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 28")
CIT_16_1_46 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 46")
CIT_16_1_54 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 54")
CIT_16_1_57 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 57")
CIT_16_1_57A = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 57a")
CIT_16_1_57AA = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 57aa")

# Odsetki naliczone, lecz niezapłacone albo umorzone, pkt 11; odsetki od własnego kapitału, pkt 13.
CIT_16_1_11 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 11")
CIT_16_1_13 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 13")
# Finansowanie dłużne na nabycie spółki i na transakcje kapitałowe, pkt 13e i 13f.
CIT_16_1_13E = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 13e")
CIT_16_1_13F = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 13f")
# Kolejne finansowanie dłużne, ust. 1d i 1e, wprowadzone ustawą DU/2026/1585 art. 2 pkt 5 lit. b; stosowane od roku po 31.12.2026.
CIT_16_1_1D = Podstawa("DU/1992/86", "art. 16 ust. 1d")
CIT_16_1_1E = Podstawa("DU/1992/86", "art. 16 ust. 1e")
# Odpisy aktualizujące należności, pkt 26a, i ich uprawdopodobnienie w ust. 2a pkt 1.
CIT_16_1_26A = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 26a")
CIT_16_2A_1 = Podstawa("DU/1992/86", "art. 16 ust. 2a pkt 1")

# Samochody osobowe: limit wartości, składka, opłaty, używanie i udział wyłączony z kosztów.
CIT_16_1_4 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 4")
CIT_16_1_49 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 49")
CIT_16_1_49A = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 49a")
CIT_16_1_51 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 51")
CIT_16_5B = Podstawa("DU/1992/86", "art. 16 ust. 5b")
CIT_16_5E = Podstawa("DU/1992/86", "art. 16 ust. 5e")
CIT_16_5F = Podstawa("DU/1992/86", "art. 16 ust. 5f")
CIT_16_5G = Podstawa("DU/1992/86", "art. 16 ust. 5g")
# Zgoda Komisji Europejskiej dla samochodów elektrycznych, od której zależy limit dotychczasowy.
CIT_2018_2159_15_2 = Podstawa("DU/2018/2159", "art. 15 ust. 2")

# Stawki amortyzacyjne, art. 16i: podwyższanie według Wykazu, zmiana stawki i wejście w życie ust. 9 z DU/2026/1585.
CIT_16I_2_1_A = Podstawa("DU/1992/86", "art. 16i ust. 2 pkt 1 lit. a")
CIT_16I_2_1_B = Podstawa("DU/1992/86", "art. 16i ust. 2 pkt 1 lit. b")
CIT_16I_2_2 = Podstawa("DU/1992/86", "art. 16i ust. 2 pkt 2")
CIT_16I_2_3 = Podstawa("DU/1992/86", "art. 16i ust. 2 pkt 3")
CIT_16I_3 = Podstawa("DU/1992/86", "art. 16i ust. 3")
CIT_16I_4 = Podstawa("DU/1992/86", "art. 16i ust. 4")
CIT_16I_5 = Podstawa("DU/1992/86", "art. 16i ust. 5")
CIT_16I_9 = Podstawa("DU/1992/86", "art. 16i ust. 9")
CIT_16I_9_WPROWADZENIE = Podstawa("DU/2026/1585", "art. 2 pkt 8")

# Indywidualne stawki używanych i ulepszonych środków trwałych, art. 16j.
CIT_16J_1 = Podstawa("DU/1992/86", "art. 16j ust. 1")
CIT_16J_1_1 = Podstawa("DU/1992/86", "art. 16j ust. 1 pkt 1")
CIT_16J_1_4 = Podstawa("DU/1992/86", "art. 16j ust. 1 pkt 4")

# Wartości niematerialne i prawne, art. 16m ust. 1 i 2.
CIT_16M_1 = Podstawa("DU/1992/86", "art. 16m ust. 1")
CIT_16M_2 = Podstawa("DU/1992/86", "art. 16m ust. 2")

# Kwalifikacja składnika i wartość początkowa, art. 16a do 16g.
CIT_16A_1 = Podstawa("DU/1992/86", "art. 16a ust. 1")
CIT_16A_2 = Podstawa("DU/1992/86", "art. 16a ust. 2")
CIT_16B_1 = Podstawa("DU/1992/86", "art. 16b ust. 1")
CIT_16B_2 = Podstawa("DU/1992/86", "art. 16b ust. 2")
CIT_16C_1 = Podstawa("DU/1992/86", "art. 16c pkt 1")
CIT_16C_2A = Podstawa("DU/1992/86", "art. 16c pkt 2a")
CIT_16C_3 = Podstawa("DU/1992/86", "art. 16c pkt 3")
CIT_16D_1 = Podstawa("DU/1992/86", "art. 16d ust. 1")
CIT_16D_2 = Podstawa("DU/1992/86", "art. 16d ust. 2")
CIT_16G_1_1 = Podstawa("DU/1992/86", "art. 16g ust. 1 pkt 1")
CIT_16G_1_1A = Podstawa("DU/1992/86", "art. 16g ust. 1 pkt 1a")
CIT_16G_1_2 = Podstawa("DU/1992/86", "art. 16g ust. 1 pkt 2")
CIT_16G_1_3 = Podstawa("DU/1992/86", "art. 16g ust. 1 pkt 3")
CIT_16G_1_4 = Podstawa("DU/1992/86", "art. 16g ust. 1 pkt 4")
CIT_16G_1_4B = Podstawa("DU/1992/86", "art. 16g ust. 1 pkt 4b")
CIT_16G_1_5 = Podstawa("DU/1992/86", "art. 16g ust. 1 pkt 5")
CIT_16G_3 = Podstawa("DU/1992/86", "art. 16g ust. 3")
CIT_16G_5 = Podstawa("DU/1992/86", "art. 16g ust. 5")
CIT_16G_6 = Podstawa("DU/1992/86", "art. 16g ust. 6")
CIT_16G_9 = Podstawa("DU/1992/86", "art. 16g ust. 9")
CIT_16G_13 = Podstawa("DU/1992/86", "art. 16g ust. 13")

# Odpis podatkowy: firma z leasingu, jednorazowy odpis, rata, stawki i limit degresywny, art. 16b, 16d, 16f, 16h, 16i i 16k.
CIT_16B_2_2_B = Podstawa("DU/1992/86", "art. 16b ust. 2 pkt 2 lit. b")
CIT_16F_3 = Podstawa("DU/1992/86", "art. 16f ust. 3")
CIT_16H_1_1 = Podstawa("DU/1992/86", "art. 16h ust. 1 pkt 1")
CIT_16H_1_3 = Podstawa("DU/1992/86", "art. 16h ust. 1 pkt 3")
CIT_16I_1 = Podstawa("DU/1992/86", "art. 16i ust. 1")
CIT_16K_1 = Podstawa("DU/1992/86", "art. 16k ust. 1")
CIT_16_1_48 = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 48")

# Przejście na ryczałt od dochodów spółek: dochód z ostatniego roku przed ryczałtem, art. 7aa ust. 2 do 4.
CIT_7AA_2_1 = Podstawa("DU/1992/86", "art. 7aa ust. 2 pkt 1")
CIT_7AA_2_2 = Podstawa("DU/1992/86", "art. 7aa ust. 2 pkt 2")
CIT_7AA_2_3 = Podstawa("DU/1992/86", "art. 7aa ust. 2 pkt 3")
CIT_7AA_4_1 = Podstawa("DU/1992/86", "art. 7aa ust. 4 pkt 1")
CIT_7AA_4_2 = Podstawa("DU/1992/86", "art. 7aa ust. 4 pkt 2")
# Zapłata przy przejściu: wygaśnięcie po czterech latach ryczałtu, raty na dwa lata i przekształcenie, art. 7aa ust. 5 i 9 pkt 4.
CIT_7AA_5_1 = Podstawa("DU/1992/86", "art. 7aa ust. 5 pkt 1")
CIT_7AA_5_2 = Podstawa("DU/1992/86", "art. 7aa ust. 5 pkt 2")
CIT_7AA_9_4 = Podstawa("DU/1992/86", "art. 7aa ust. 9 pkt 4")

# Strata z lat przed ryczałtem: odliczenie w dwóch latach wstecz, utrata prawa i warunek czterech lat, art. 7 ust. 7 i 8.
CIT_7_7_1 = Podstawa("DU/1992/86", "art. 7 ust. 7 pkt 1")
CIT_7_7_2 = Podstawa("DU/1992/86", "art. 7 ust. 7 pkt 2")
CIT_7_8 = Podstawa("DU/1992/86", "art. 7 ust. 8")

# Skutki wyjścia z ryczałtu: przychody spoza wyniku, fundusz i koszty z okresu ryczałtu, art. 12 ust. 1 i art. 16 ust. 1.
CIT_12_1_6C = Podstawa("DU/1992/86", "art. 12 ust. 1 pkt 6c")
CIT_12_1_12 = Podstawa("DU/1992/86", "art. 12 ust. 1 pkt 12")
CIT_16_1_48C = Podstawa("DU/1992/86", "art. 16 ust. 1 pkt 48c")

# Podstawa i podatek zaokrąglane do pełnych złotych w ten sam sposób co w pozostałych podatkach.
OP_63_1 = Podstawa("DU/1997/926", "art. 63 § 1")

# Podatek od przychodów z budynków, art. 24b ustawy o CIT: stawka, zwolnienia, przychód, podstawa i termin.
CIT_24B_1_3 = Podstawa("DU/1992/86", "art. 24b ust. 1 pkt 3")
CIT_24B_2 = Podstawa("DU/1992/86", "art. 24b ust. 2")
CIT_24B_6 = Podstawa("DU/1992/86", "art. 24b ust. 6")
CIT_24B_7 = Podstawa("DU/1992/86", "art. 24b ust. 7")
CIT_24B_8 = Podstawa("DU/1992/86", "art. 24b ust. 8")
CIT_24B_9 = Podstawa("DU/1992/86", "art. 24b ust. 9")
CIT_24B_10 = Podstawa("DU/1992/86", "art. 24b ust. 10")

# Podatek od dochodów z niezrealizowanych zysków, art. 24f i 24g ustawy o CIT: stawka, dochód, odliczenie i okres.
CIT_24F_1 = Podstawa("DU/1992/86", "art. 24f ust. 1")
CIT_24F_5 = Podstawa("DU/1992/86", "art. 24f ust. 5")
CIT_24F_10 = Podstawa("DU/1992/86", "art. 24f ust. 10")
CIT_24F_11 = Podstawa("DU/1992/86", "art. 24f ust. 11")
CIT_24G_1 = Podstawa("DU/1992/86", "art. 24g ust. 1")

# Informacja o zakładach położonych poza gminą siedziby, art. 28 ust. 1. Ust. 2 stosuje to samo do ryczałtu.
CIT_28_1 = Podstawa("DU/1992/86", "art. 28 ust. 1")

# Podatek u źródła od wypłat spółki, art. 21, 22 i 26 ustawy o CIT, oraz ordynacja przy zaokrągleniu podstawy.
CIT_21_3 = Podstawa("DU/1992/86", "art. 21 ust. 3")
CIT_22_1 = Podstawa("DU/1992/86", "art. 22 ust. 1")
CIT_22_4 = Podstawa("DU/1992/86", "art. 22 ust. 4")
CIT_26_1 = Podstawa("DU/1992/86", "art. 26 ust. 1")
CIT_26_1C = Podstawa("DU/1992/86", "art. 26 ust. 1c")
CIT_26_1I = Podstawa("DU/1992/86", "art. 26 ust. 1i")
CIT_26_1M = Podstawa("DU/1992/86", "art. 26 ust. 1m")
CIT_26_2E = Podstawa("DU/1992/86", "art. 26 ust. 2e")
CIT_26_2G = Podstawa("DU/1992/86", "art. 26 ust. 2g")
CIT_26_2I = Podstawa("DU/1992/86", "art. 26 ust. 2i")

# Przerzucone dochody, art. 24aa ust. 1 do 4, 10 i 15: stawka, udział przychodów, przekazanie, koszty i raj podatkowy.
CIT_24AA_1 = Podstawa("DU/1992/86", "art. 24aa ust. 1")
CIT_24AA_2_1 = Podstawa("DU/1992/86", "art. 24aa ust. 2 pkt 1")
CIT_24AA_2_2 = Podstawa("DU/1992/86", "art. 24aa ust. 2 pkt 2")
CIT_24AA_2_3 = Podstawa("DU/1992/86", "art. 24aa ust. 2 pkt 3")
CIT_24AA_2_4 = Podstawa("DU/1992/86", "art. 24aa ust. 2 pkt 4")
CIT_24AA_10 = Podstawa("DU/1992/86", "art. 24aa ust. 10")
CIT_24AA_15 = Podstawa("DU/1992/86", "art. 24aa ust. 15")

# Zaliczka spółki nieruchomościowej od zbycia udziałów, art. 26aa ust. 1 do 3 i art. 27 ust. 1e.
CIT_26AA_1 = Podstawa("DU/1992/86", "art. 26aa ust. 1")
CIT_26AA_1_2 = Podstawa("DU/1992/86", "art. 26aa ust. 1 pkt 2")
# Zbywca będący osobą fizyczną: próg i okno zaliczki z art. 41 ustawy o PIT, gdy zbycie dokonuje spółka nieruchomościowa.
PIT_41_4G = Podstawa("DU/1991/350", "art. 41 ust. 4g")
PIT_41_4H = Podstawa("DU/1991/350", "art. 41 ust. 4h")
ORD_63_1 = Podstawa("DU/1997/926", "art. 63 § 1")

# Obowiązki przy podatku u źródła: oświadczenie, zawiadomienie, IFT-2R i CIT-10Z, art. 26 ust. 3a, 3b, 3f, 7a do 7c, 7g.
CIT_26_3A = Podstawa("DU/1992/86", "art. 26 ust. 3a")
CIT_26_3B = Podstawa("DU/1992/86", "art. 26 ust. 3b")
CIT_26_3F = Podstawa("DU/1992/86", "art. 26 ust. 3f")
CIT_26_7A = Podstawa("DU/1992/86", "art. 26 ust. 7a")
CIT_26_7B = Podstawa("DU/1992/86", "art. 26 ust. 7b")
CIT_26_7C = Podstawa("DU/1992/86", "art. 26 ust. 7c")
CIT_26_7G = Podstawa("DU/1992/86", "art. 26 ust. 7g")
CIT_26A_1 = Podstawa("DU/1992/86", "art. 26a ust. 1")
# Zwrot podatku, art. 28b ust. 1 i 2 pkt 2. Terminy opinii i zwrotu mają podstawy w tabeli przepisów.
CIT_28B_1 = Podstawa("DU/1992/86", "art. 28b ust. 1")
CIT_28B_2_2 = Podstawa("DU/1992/86", "art. 28b ust. 2 pkt 2")

# Darowizny, art. 18 ust. 1 do 1k: odliczenie od dochodu i wyszczególnienie darowizn otrzymanych.
CIT_18_1_1 = Podstawa("DU/1992/86", "art. 18 ust. 1 pkt 1")
CIT_18_1_7 = Podstawa("DU/1992/86", "art. 18 ust. 1 pkt 7")
CIT_18_1_8 = Podstawa("DU/1992/86", "art. 18 ust. 1 pkt 8")
CIT_18_1A = Podstawa("DU/1992/86", "art. 18 ust. 1a")
CIT_18_1C = Podstawa("DU/1992/86", "art. 18 ust. 1c")
CIT_18_1CA = Podstawa("DU/1992/86", "art. 18 ust. 1ca")
CIT_18_1E_1 = Podstawa("DU/1992/86", "art. 18 ust. 1e pkt 1")
CIT_18_1EB = Podstawa("DU/1992/86", "art. 18 ust. 1eb")
CIT_18_1F_1 = Podstawa("DU/1992/86", "art. 18 ust. 1f pkt 1")
CIT_18_1F_2 = Podstawa("DU/1992/86", "art. 18 ust. 1f pkt 2")
CIT_18_1K = Podstawa("DU/1992/86", "art. 18 ust. 1k")

# Zagraniczna jednostka kontrolowana, art. 24a: punkty ust. 3 według państw, kontroli, podatku, przychodów i aktywów.
CIT_24A_3_1 = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 1")
CIT_24A_3_2 = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 2")
CIT_24A_3_3A = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 3 lit. a")
CIT_24A_3_3B = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 3 lit. b")
CIT_24A_3_3C = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 3 lit. c")
CIT_24A_3_4A = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 4 lit. a")
CIT_24A_3_4B = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 4 lit. b")
CIT_24A_3_4C = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 4 lit. c")
CIT_24A_3_4D = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 4 lit. d")
CIT_24A_3_5A = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 5 lit. a")
CIT_24A_3_5B = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 5 lit. b")
CIT_24A_3_5C = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 5 lit. c")
CIT_24A_3_5D = Podstawa("DU/1992/86", "art. 24a ust. 3 pkt 5 lit. d")
# Jednostka z państwa bez wymiany informacji nie jest kontrolowana, gdy podatnik wykaże brak któregoś warunku pkt 3, art. 24a ust. 10.
CIT_24A_10 = Podstawa("DU/1992/86", "art. 24a ust. 10")
# Rejestr zagranicznych jednostek, art. 24a ust. 13.
CIT_24A_13 = Podstawa("DU/1992/86", "art. 24a ust. 13")
# Działalność gospodarcza w UE albo EOG wyłącza przepisy ust. 1, art. 24a ust. 16.
CIT_24A_16 = Podstawa("DU/1992/86", "art. 24a ust. 16")
# Podatek od dochodu CFC, art. 24a ust. 1, 4, 5, 6a, 8, 9, 11 i 12 oraz termin zeznania z art. 27 ust. 2a.
CIT_24A_1 = Podstawa("DU/1992/86", "art. 24a ust. 1")
CIT_24A_4 = Podstawa("DU/1992/86", "art. 24a ust. 4")
CIT_24A_5 = Podstawa("DU/1992/86", "art. 24a ust. 5")
CIT_24A_6A = Podstawa("DU/1992/86", "art. 24a ust. 6a")
CIT_24A_8 = Podstawa("DU/1992/86", "art. 24a ust. 8")
CIT_24A_9 = Podstawa("DU/1992/86", "art. 24a ust. 9")
CIT_24A_11 = Podstawa("DU/1992/86", "art. 24a ust. 11")
CIT_24A_12 = Podstawa("DU/1992/86", "art. 24a ust. 12")
CIT_27_2A = Podstawa("DU/1992/86", "art. 27 ust. 2a")

# Informacja o grupie podmiotów, ustawa o wymianie informacji podatkowych z innymi państwami: obowiązek, progi i zakres grupy.
WIM_82_1_1B = Podstawa("DU/2017/648", "art. 82 ust. 1 pkt 1 lit. b")
WIM_82_1_1C = Podstawa("DU/2017/648", "art. 82 ust. 1 pkt 1 lit. c")
WIM_82_2_1 = Podstawa("DU/2017/648", "art. 82 ust. 2 pkt 1")
WIM_82_2_2 = Podstawa("DU/2017/648", "art. 82 ust. 2 pkt 2")
WIM_82_3 = Podstawa("DU/2017/648", "art. 82 ust. 3")
# Dominująca jednostka poza Polską: o obowiązku polskiej jednostki decyduje art. 84 tej ustawy.
WIM_84 = Podstawa("DU/2017/648", "art. 84")

# Schemat podatkowy (MDR), Ordynacja podatkowa: obowiązek promotora i korzystającego oraz informacja po terminie.
ORD_86B_2 = Podstawa("DU/1997/926", "art. 86b § 2")
ORD_86B_3 = Podstawa("DU/1997/926", "art. 86b § 3")
ORD_86C_1 = Podstawa("DU/1997/926", "art. 86c § 1")
ORD_86C_5 = Podstawa("DU/1997/926", "art. 86c § 5")
