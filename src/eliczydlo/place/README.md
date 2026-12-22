# Moduł `place`: obliczenia płac

Liczy listę płac (wynagrodzenie, składki, zaliczkę PIT), PIT-11 i PIT-4R z zatwierdzonych list. Kartoteka i usługi są w `uslugi/place.py`, a ten moduł trzyma reguły i obliczenia bez zapisu do bazy.

PIT-8AR w większości nie wynika z listy płac: `pit8ar.py` zapisuje i czyta wpisane przychody wierszy 14–17 w tabeli `pit8ar_przychod` (migracja 0210) i czyta zatwierdzone pozycje list, z których idą wiersz 1 (ryczałt 20 % nierezydenta, pozycje z podstawą `ryczalt_20`) i wiersz 6 (ryczałt zlecenia). Wiersz 1 nie przyjmuje wpisu ręcznego. Predykat ryczałtu jest w `obliczenia.czy_ryczalt_zlecenia` i działa tak samo przy liczeniu listy i przy wierszu 6. Podatek wiersza liczy `podatki/pit8ar.py`, a usługa `uslugi/place.py` łączy jedno z drugim.

## Pracownicze plany kapitałowe (PPK)

- Rodzaj wpłaty w umowie: `kartoteka.PPK_ZNANE` to `nie_uczestniczy` i `uczestniczy`. Wpłaty liczy program tylko dla umowy o pracę; przy innym rodzaju `uczestniczy` jest odmową.
- Wpłata podstawowa pracodawcy 1,5 % (art. 26 ust. 1 ustawy o PPK) jest kosztem pracodawcy na liście, w której została policzona. Przychodem pracownika jest w miesiącu przekazania wpłaty do instytucji finansowej (art. 11 ust. 1 i art. 12 ust. 1 ustawy o PIT). Ten przychód wchodzi do listy z wypłatą w tym miesiącu: do zaliczki, do limitu zwolnienia z art. 21 ust. 1 pkt 148 i 152–154 oraz do PIT-11 roku tej wypłaty. Nie wchodzi do podstawy składek ZUS.
- Dzień przekazania wpłat listy wpisuje się po jej zatwierdzeniu: `place lista przekazanie-ppk --lista N --data RRRR-MM-DD`, w oknie i na stronie tak samo. Bez wpisu program przyjmuje termin z ustawy (art. 28 ust. 4), czyli miesiąc po wypłacie. Dzień w miesiącu wypłaty albo wcześniej jest odmową: zatwierdzona lista tego miesiąca się nie przelicza. Przychód z jednej wpłaty wchodzi do jednej listy; zatwierdzenie listy odmawia, gdy lista następnego miesiąca już istnieje albo gdy umowa z przychodem nie ma na niej pozycji (wtedy dopisz pozycję z brutto 0, a bez wynagrodzenia w tym miesiącu program odmawia z powodu gotówki na zaliczkę).
- Listy sprzed migracji 0217 wliczają wpłatę w miesiącu wypłaty, jak wcześniej, i nie przyjmują dnia przekazania.
- Wpłata podstawowa uczestnika 2 % (art. 27 ust. 1) jest potrącana z wynagrodzenia po opodatkowaniu (art. 27 ust. 9): nie zmienia zaliczki, tylko zmniejsza netto.
- Program nie liczy obniżenia wpłaty uczestnika do 0,5 % (art. 27 ust. 2) ani wpłat dodatkowych; ich deklaracji nie przyjmuje.
- Termin wpłat: do 15. dnia miesiąca następującego po miesiącu wypłaty (art. 28 ust. 4). Terminarz (`terminarz/model.py`, `termin_wplat_ppk`) przesuwa go na dzień roboczy.
- Rezygnacja: data deklaracji z art. 23 ust. 2 zapisuje się w umowie tylko przy `nie_uczestniczy`. Po niej program nie liczy wpłat. Informacja o ponownym zapisie wypada do ostatniego dnia lutego co 4 lata (art. 23 ust. 5), a cykle liczone są od 2023 r., kiedy ten obowiązek wszedł w życie (art. 144 pkt 4). Pozycja pojawia się w Skrzynce pracy.
- Księgowanie listy: w spółce dekret ma wpłatę pracodawcy na koncie 405 (Wn) i wpłaty pracodawcy oraz uczestnika na koncie 240 (Ma), a netto jest już pomniejszone o wpłatę uczestnika. W JDG wpłata pracodawcy idzie do kol. 14 KPiR razem z brutto w miesiącu należności; wpłata uczestnika nie jest kosztem.

## Umowa o dzieło i zasiłek płatnika

- Umowa o dzieło bez związku z własnym pracodawcą nie ma kodu tytułu i nie ma składek. Jej pozycja idzie do PIT-4R (zaliczka) i PIT-11, nie do DRA ani RCA. Dzieło z własnym pracodawcą (art. 8 ust. 2a ustawy o systemie ubezpieczeń społecznych) program odmawia przy zapisie, bo kartoteka płatnika zna umowę o pracę tej osoby.
- Drugi przypadek z art. 8 ust. 2a, czyli dzieło z innym podmiotem wykonywane na rzecz własnego pracodawcy wykonawcy, płatnik nie widzi w swojej kartotece, więc pyta wykonawcę. Pole `dzielo_na_rzecz_pracodawcy` (migracja 0219, tabela `umowa_placowa`) jest wymaganą odpowiedzią przy zapisie i korekcie umowy o dzieło. „Tak” nie blokuje zapisu, ale odmawia pozycji listy i jej zatwierdzeniu z komunikatem, że takie dzieło rozlicza pracodawca jako stosunek pracy. Brak odpowiedzi w umowie sprzed migracji odmawia zatwierdzenia listy z poleceniem `place umowa skoryguj --id N --dzielo-na-rzecz-pracodawcy tak|nie`.
- Zasiłek płatnika (kody 311, 319, 327 w RSA) wchodzi do przychodu pozycji. Zasiłek macierzyński zwalnia się z art. 21 ust. 1 pkt 148 lit. e (osoba do 26. roku życia) albo z pkt 152–154 lit. d, w tym samym rocznym limicie 85 528 zł co wynagrodzenie; zwolnienie idzie po wynagrodzeniu i wpłacie PPK. Zasiłek chorobowy (313) i pozostałe nie są zwolnione.
- Pozycja z zasiłkiem płatnika może mieć brutto 0, gdy cała należność za miesiąc to zasiłek.
- Zasiłek macierzyński według art. 31 ust. 3f-4a liczy `zasilki.kwota_macierzynskiego` z pól `PolaMacierzynskiego`: część drugiego rodzica (70 %), brak wykorzystania urlopu rodzicielskiego w pierwszym roku (70 %), wyrównanie do 100 % (311 z art. 30a) i zmniejszenie przy pracy (319). Pola bez wartości domyślnej; `sprawdz_pola_macierzynskiego` odmawia, gdy brakuje albo nie pasują do kodu.
- Składka FEP (`obliczenia.wylicz`, `fep_aktywny`) to 1,5 % podstawy E/R po limicie z rejestru `FEP_STAWKA`, koszt płatnika. Znacznik osoby (`place.fep`, tabela `ubezpieczony_fep`) wskazuje, od którego dnia składka się zaczyna; liczy się za cały miesiąc, w którym dzień przypada.

Czego moduł nie robi: nie sprawdza obowiązku zawarcia umowy o zarządzanie PPK (art. 7 ust. 1) ani umowy o prowadzenie PPK (art. 8 ust. 1, 10 dni roboczych), nie stosuje wyłączenia dla mikroprzedsiębiorcy (art. 13 ust. 1 pkt 1) i nie przekazuje wpłat instytucji finansowej.

## Wpłaty płatnika: PFRON, ZFŚS

`pfron.py` liczy wpłatę na PFRON za miesiąc (art. 21 ust. 1 i 2 ustawy o rehabilitacji): 40,65 % przeciętnego wynagrodzenia kwartalnego razy brakujące etaty do wskaźnika 6 %, od 25 etatów. `zfss.py` liczy odpis na ZFŚS za rok (art. 3, 5 i 6 ustawy o ZFŚS): obowiązek od 50 etatów na 1 stycznia albo fundusz na wniosek, odpis 37,5 % wyższej z podstaw z art. 5 ust. 2 razy przeciętne etaty, raty 75 % do 31 maja i reszta do 30 września. Moduł nie czyta bazy: etaty i wpisy kartoteki podaje `uslugi/place.py`, a wartości z `podatki/rejestr_regul.py`. Brak wartości kwartalnej albo rocznej w rejestrze to odmowa z komunikatem, nie zero.
