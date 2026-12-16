<p align="center">
  <img src="docs/logo.svg" alt="" width="88" height="88">
</p>

<h1 align="center">eLiczydło</h1>

<p align="center">
  <strong>Otwarty program księgowy dla polskich małych firm.</strong><br>
  Faktury w KSeF, JPK_V7M, KPiR dla jednoosobowej działalności i pełna księgowość spółki z o.o.,<br>
  w oknie na Windows albo w przeglądarce.
</p>

<p align="center">
  <a href="https://eliczydlo.pl">Strona</a> ·
  <a href="docs/INSTALACJA-WINDOWS.md">Instalacja na Windows</a> ·
  <a href="docs/INSTALACJA-LINUX.md">Instalacja na Linuksie</a> ·
  <a href="docs/INSTALACJA-SERWERA.md">Instalacja na serwerze</a> ·
  <a href="#zrzuty-ekranu">Zrzuty ekranu</a> ·
  <a href="CHANGELOG.md">Historia zmian</a> ·
  <a href="LICENSE">Licencja MIT</a>
</p>

<p align="center">
  <a href="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/tests.yml"><img src="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/tests.yml/badge.svg" alt="Testy"></a>
  <a href="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/instalator-windows.yml"><img src="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/instalator-windows.yml/badge.svg" alt="Instalator Windows"></a>
  <a href="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/serwer.yml"><img src="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/serwer.yml/badge.svg" alt="Instalacja serwera"></a>
</p>

<p align="center">
  <a href="docs/zrzuty/okno-01-pulpit.png"><img src="docs/zrzuty/okno-01-pulpit.png" alt="Okno eLiczydła: pulpit fikcyjnej firmy z siedmioma krokami rozliczenia miesiąca i najbliższymi terminami ustawowymi" width="860"></a>
</p>

## W skrócie

<table>
<tr><td width="28%" valign="top"><strong>Dwie formy prawne</strong></td><td>jednoosobowa działalność (KPiR, PIT liniowy i skala, ZUS DRA) oraz spółka z o.o. (księgi handlowe, CIT) w jednym kodzie</td></tr>
<tr><td width="28%" valign="top"><strong>Urzędy</strong></td><td>faktury FA(3) w KSeF, miesięczny JPK_V7M i kwartalny JPK_V7K, JPK_PKPiR i JPK_ST sprawdzane schematem XSD przed wysyłką; JPK_EWP(4) ewidencji ryczałtu sprawdzany tym samym schematem przed zapisem pliku</td></tr>
<tr><td width="28%" valign="top"><strong>Trzy wejścia, jedna logika</strong></td><td>okno na Windows (PySide6), strona w przeglądarce (FastAPI i HTMX) i wiersz poleceń wołają te same funkcje</td></tr>
<tr><td width="28%" valign="top"><strong>Dane u Ciebie</strong></td><td>lokalna baza SQLite na własnym komputerze albo serwerze; z urzędami program łączy się wyłącznie na polecenie użytkownika</td></tr>
<tr><td width="28%" valign="top"><strong>Bez zgadywania</strong></td><td>brak wymaganej wartości to zatrzymanie z komunikatem, a KSeF jest domyślnie w środowisku testowym</td></tr>
</table>

Program jest jednostanowiskowy. Okno na Windows może też pracować z księgą na własnym serwerze: czyta jej kopię tylko do odczytu, a każdy zapis wykonuje serwer.

Dane w tym repozytorium (firmy, NIP, adresy, rachunki, numery faktur) są fikcyjne i służą tylko do testów oraz przykładów.

## Co robi

**Dla JDG**
- księga przychodów i rozchodów, remanenty, środki trwałe i wyposażenie, zamknięcie roku; stawkę amortyzacyjną składnika można zmienić na jeden rok podatkowy od 2027 (podwyższenie tylko w granicach art. 22i ust. 2 PIT z przypadkiem wskazanym przy zmianie, obniżenie dowolne), najpóźniej do terminu zeznania za ten rok; po złożeniu zeznania, przy odpisach już zaksięgowanych za ten rok albo po terminie zmiany nie ma, a stawka WNiP i stawka indywidualna nie podlegają zmianie na rok;
- zakończenie działalności: data zakończenia w configu (wpis KPiR po tej dacie jest odmawiany), spis z natury na dzień zakończenia ze stawkami VAT, podatek od spisu w P_33 deklaracji za okres zakończenia, wykaz składników majątku (art. 24 ust. 3a ustawy o PIT), wyrejestrowanie z VAT (VAT-Z do 2026, od 2027 wniosek o wykreślenie z CEIDG), PIT-4R przy zaprzestaniu płatnika i terminy, które z zakończenia wynikają;
- wyliczenia PIT (liniowy, skala), składka zdrowotna, zaliczki, informacje od płatników (PIT-11) i zestawienie PIT-37, zeznanie PIT-36L w XML, także przy stracie z działalności (strata idzie do poz. 31 i do PIT/B, a jej odliczenie w kolejnych latach z ewidencji strat), w którym informacja o sposobie wpłacania zaliczek (kwartalne z art. 44 ust. 3i, uproszczone z ust. 6d) idzie z profilu podatkowego (pozycje P_17 i P_18), oraz korekta złożonego zeznania (przy nadpłacie ponad próg z art. 81 § 2b Ordynacji program wymaga pisemnego uzasadnienia, a korekta JPK_V7M i JPK_V7K też); PIT-11 z umowy o pracę jest wymagany tylko przy zbiegu tytułów, czyli gdy okres 05 10 ma zapisaną podstawę z etatu albo zakres wyłącznie zdrowotny bez podstawy; sam kod 05 10 przy pełnym ZUS go nie wymaga;
- ryczałt od przychodów ewidencjonowanych (forma ryczałtu w profilu): zaliczka miesięczna z odliczeniem 50 % zapłaconej składki zdrowotnej (`ryczalt zaliczka --miesiac RRRR-MM`), składka zdrowotna za miesiąc (`ryczalt zdrowotna --miesiac RRRR-MM`) i roczna z dopłatą względem wpłat (`ryczalt zdrowotna-roczna --rok RRRR --miesiace N`; rok 2027 odmawia, dopóki nie ma kwoty przeciętnego wynagrodzenia). punkt 4 art. 12 ust. 1 z progiem 100 000 zł narastająco w roku (wpis przekraczający próg odmawia, bo plik ma jedną stawkę na wiersz; wpisy punktu 4 chronologicznie), a punkt 1b (najem, dzierżawa i własność intelektualna od podmiotu powiązanego, 17 %) tylko z flagą `--podmiot-powiazany` od 1.01.2027 r.; od 2027 r. nadwyżka punktu 4 od podmiotu powiązanego to 15 %. zaliczka kwartalna (`ryczalt zaliczka-kwartalna`, art. 21 ust. 1a) dla profilu z wpłatami kwartalnymi; PIT-28 wydrukiem (`ryczalt pit28 --rok RRRR`) i zeznaniem XML (`ryczalt pit28 --rok RRRR --xml`, wzór 14369 z 2026 r., zapis do `dane/eksport/RRRR-pit28.xml`, walidacja XSD przed zapisem; adres z `zeznanie_pit36_dane`, tym samym wpisem co PIT-36; zeznanie XML odmawia przy punkcie 4 i przy zmianie sposobu wpłat w roku); składka zdrowotna ryczałtu w pliku DRA w bloku XI: p12 forma ryczałt, p13 suma przychodów roku, p14 „false” (składka od przychodów bieżącego roku), p16 podstawa wymiaru, p17 należna składka (podstawa w p16, nie dochód; według EWD 2.27, załącznik 1, III.E).
- rejestr VAT sprzedaży i zakupu, miesięczny JPK_V7M i kwartalny JPK_V7K (deklaracja za cały kwartał w pliku za ostatni miesiąc kwartału) z walidacją względem schematu XSD; kwartalny JPK_V7K tylko dla małego podatnika (sprzedaż roku poprzedniego do 2 000 000 euro kursem NBP z 1. dnia roboczego października, potwierdzanym poleceniem `maly-podatnik kurs zapisz --rok RRRR`; bez kursu albo przy przekroczeniu program odmawia); podgląd z samego pliku z kontrolą pól P_ wobec ewidencji i czytelny podgląd UPO e-Deklaracji; wysyłka do bramki JPK działa dziś tylko na środowisku testowym, plik do urzędu wysyła się ręcznie (np. Klient JPK_WEB Ministerstwa Finansów);
- faktury sprzedaży w FA(3), wysyłka do KSeF, faktury korygujące, pobieranie faktur zakupu;
- plik KEDU z deklaracją ZUS DRA: składki społeczne z działalności we wszystkich tytułach grupy 05 — pełny ZUS i zbieg z etatem (05 10/05 12), ulga na start (05 40), składki preferencyjne (05 70/05 72) i Mały ZUS Plus (05 90/05 92) — plus Fundusz Pracy i Fundusz Solidarnościowy oraz blok X z podstawami składek. Listy płac prowadzi (`place lista utworz|nieobecnosc|nieobecnosc-usun|pozycja|zatwierdz|zaksieguj|wydruk|spis|pozycje` — obliczenie, zapis i księgowanie: w JDG wpis KPiR, w spółce dekret; deklaracja DRA i RCA płatnika (spółka albo JDG z pracownikami, z właścicielem w tej samej deklaracji): `zus dra-rca-kedu --okres RRRR-MM`, w oknie i na stronie ekran „Płace > DRA i RCA płatnika”, dostępny też dla spółki); złożenie tej DRA odnotowuje się tylko przez `zus dra-rca-kedu-zlozenie --sha256 …` (`zlozenia dodaj --rodzaj 'ZUS DRA'` za okres z plikiem płatnika odmawia). Korekty złożonej DRA (numer 02 i dalej) program nie robi: wymagają ePłatnika, a nowy plik zastępujący złożony to odmowa; roczną deklarację PIT-4R za rok z zatwierdzonych list płac (`place pit4r zbuduj --rok --plik`: XML sprawdzony schematem XSD, wydruk kontrolny; `place pit4r odnotuj` zapisuje złożenie z SHA-256 pliku). Program nie wykazuje w PIT-4R wynagrodzenia płatnika z art. 28 Ordynacji podatkowej i nie wysyła PIT-4R; płatnik składa plik sam, a w odmowach program mówi, czego brakuje (robocza lista za rok, brak zatwierdzonej listy, brak kodu urzędu);
- zgłoszenia ZUS w KEDU 5.7 z kartoteki: ZUA i ZZA (właściciel albo osoba z umowy płacowej), ZWUA z kodem przyczyny wyrejestrowania i ZPA spółki; plik przechodzi XSD, trafia do `dane/eksport/` i niczego nie wysyła: `zus zgloszenie --rodzaj ZUA|ZZA`, `zus wyrejestrowanie --przyczyna KOD`, `zus zgloszenie-platnika`; w oknie panel na ekranie Podatki pod DRA, na stronie karta „Składka zdrowotna”;
- kurs NBP faktury zakupu w walucie obcej, którego nie zapisał odbiór z KSeF: `kurs uzupelnij --faktura ID --z-nbp` (kurs z dnia roboczego przed wystawieniem) albo `kurs uzupelnij --faktura ID --kurs K --tabela T` (kurs wpisany z tabeli NBP). To samo w oknie („Uzupełnij kurs” na ekranie faktur zakupu) i na stronie (formularz w szczegółach faktury). Faktura z zapisanym kursem nie jest nadpisywana. Skrzynka pracy pokazuje faktury w walucie bez kursu;
- lista „Do zapłaty” (`kontrahenci do-zaplaty`, okno Kontrahenci i strona): przy fakturze powyżej 15 000 zł tytuł przelewu z numerem KSeF (art. 108g ustawy o VAT, od 1.01.2027) i komunikat MPP dla faktury z P_18A = 1; przelew za kilka faktur KSeF bez identyfikatora zbiorczego dostaje ostrzeżenie przy dopasowaniu wyciągu;
- reguły księgowania zakupu według NIP sprzedawcy (`kpir reguly-zakupu`): reguła podpowiada kolumnę KPiR i prawo do odliczenia VAT, nie księguje sama; propozycja po N jednakowych decyzjach (`[kpir] prog_reguly_zakupu`);
- kartoteka faktur: pozycje z cenami, kontrahenci z NIP, plany faktur (`faktury podobna` wzorem istniejącej faktury, szablony cykliczne `faktury cykliczne`) i zatwierdzenie planu `faktury wystaw-z-planu`. Plan czeka na zatwierdzenie i nie rezerwuje numeru ani nie wysyła nic do KSeF; odmowy (zamknięty miesiąc przychodu, brak remanentu, art. 9a, brak rachunku) padają przed numerem, a plan zostaje czekający. Daty podajesz jawnie (`--data-wystawienia`, `--data-sprzedazy`); spóźnione wystawienie nie przesuwa daty sprzedaży. Opis w `src/eliczydlo/faktury/README.md`;

Składki ZUS program rozstrzyga z kartoteki ubezpieczeń właściciela (profil ubezpieczeniowy: okres, kod tytułu, zadeklarowana podstawa, ulgi), nie z twierdzeń. Okres zaczynający się w trakcie miesiąca przy pełnym ZUS i składkach preferencyjnych liczy składki od najniższej podstawy zmniejszonej proporcjonalnie do dni (art. 18 ust. 9 ustawy o systemie ubezpieczeń społecznych), a zadeklarowana podstawa wyższa niż najniższa za taki miesiąc to odmowa. Ulga na start i składki preferencyjne wymagają odpowiedzi, czy działalność jest wykonywana na rzecz byłego pracodawcy, i nie przysługują, gdy poprzedni okres ubezpieczenia skończył się mniej niż 60 miesięcy wcześniej. Składka wypadkowa właściciela: do 9 ubezpieczonych (właściciel i osoby z kartoteki) stawka zryczałtowana 1,67 %; od 10 stopa wpisana z zawiadomienia ZUS (`place stopa-wypadkowa dodaj`), a bez niej odmowa. Przy zbiegu z etatem (zakres wyłącznie zdrowotna) składki społeczne z działalności wynoszą zero, ale tylko wtedy, gdy emerytalna i rentowa podstawa z etatu za miesiąc (`podatki okres-ubezpieczenia --podstawa-etat`) nie jest niższa od minimalnego wynagrodzenia (art. 9 ust. 1a ustawy o systemie ubezpieczeń społecznych); brak tej podstawy albo niższa podstawa to odmowa za miesiąc otwarty, a miesiąc zamknięty w KPiR zostaje bez zmian; ulga na start i preferencyjne wymagają zapisu ulgi, Mały ZUS Plus — wyliczenia podstawy wzorem art. 18c (`podatki mzp-podstawa`, dane od użytkownika albo z zamkniętego roku KPiR). Fundusz Pracy liczy się od podstawy co najmniej minimalnego wynagrodzenia u osób poniżej progu wiekowego (PESEL), przy roku bez ustawy budżetowej program odmawia. Brak okresu obejmującego miesiąc, kod bez pokrycia w kartotece albo miesiąc ze zmianą tytułu to odmowa wyliczenia zaliczki PIT i DRA. Okres, który zaczyna się w trakcie miesiąca, przy składkach społecznych z działalności (pełny ZUS, preferencyjna, Mały ZUS Plus) też jest odmową: art. 18 ust. 9 u.s.u.s. zmniejsza najniższą podstawę za taki miesiąc proporcjonalnie do dni, a program tej proporcji nie liczy. Składkę za ten miesiąc rozlicz w e-Płatniku albo w PUE ZUS. Ta odmowa blokuje też zaliczkę PIT liczoną narastająco za ten i kolejne miesiące tego roku kalendarzowego oraz podgląd i rozliczenie roczne składki zdrowotnej za rok składkowy obejmujący ten miesiąc; program ich nie wyliczy, więc policz je poza programem. Sumę czterech składników za ten miesiąc (emerytalne, rentowe, chorobowe, wypadkowe) można wpisać ręcznie (`podatki skladka-reczna`, okno, strona): odblokuje ona zaliczkę PIT i kartę składki zdrowotnej za ten miesiąc. DRA za ten miesiąc z tej sumy nie powstaje, bo program nie zna podziału na składniki. Okresy jednego miesiąca muszą mieć ten sam tytuł, zakres składek i zadeklarowaną podstawę; inaczej program odmawia.

Wspólnik jednoosobowej spółki z o.o. (tytuł 05 43 00, SUS art. 8 ust. 6 pkt 4 i art. 13 pkt 4a) to okres od wpisu do KRS do wykreślenia w kartotece właściciela, odrębny od okresów JDG (`okres_wspolnika`). Wpis i wykreślenie wpisuje człowiek: `podatki wspolnik-okres --od`, `podatki wspolnik-zamknij --do`, okno i strona (karta „Składka zdrowotna”). Składka zdrowotna wspólnika (art. 81 ust. 2za) to 9 % z 100 % przeciętnego wynagrodzenia z IV kwartału roku poprzedniego, liczona za pełny miesiąc: `podatki wspolnik-skladka --miesiac RRRR-MM`. Brak kwoty na rok to odmowa; okres kończący się w trakcie miesiąca też odmawia. Program prowadzi tę kartotekę przez JDG: wspólnik bez działalności w kartotece odmawia. ZUA (od wpisu) i ZWUA (po wykreśleniu) idą z `zus zgloszenie-wspolnika`, a składki społeczne wspólnika i zbieg z JDG liczy DRA, nie ta składka.

Wakacje składkowe (art. 17a) wpisuje właściciel jako ulgę `wakacje_skladkowe` na jeden pełny miesiąc: `podatki ulga-skladkowa --rodzaj wakacje_skladkowe --okres-ubezpieczenia ID --od RRRR-12-01 --do RRRR-12-31`, tak samo w oknie i na stronie. Za taki miesiąc składki z pełnego ZUS albo Małego ZUS Plus finansuje budżet (art. 16 ust. 4a): ubezpieczony płaci zero, podstawą przy pełnym ZUS jest 60 % prognozy (najniższa obowiązująca podstawa, art. 18d), a przy Małym ZUS Plus podstawa z art. 18c, a DRA wpisuje kwoty w kolumnie budżetu. Podstawa Małego ZUS Plus leży w widełkach 30 % i 60 % (art. 18c ust. 2): podstawa zapisana poza nimi jest zastępowana granicą, a nie odrzucana. Limit 36 miesięcy w 60 liczy się w okresach z art. 18c ust. 11b, a każdy okres zaczyna się od pierwszego miesiąca działalności po poprzednim. W DRA za styczeń i za pierwszy miesiąc Małego ZUS Plus w roku program dopisuje blok ZUSDRA2 (DRA cz. II: przychód i dochód za rok poprzedni, forma opodatkowania i podstawa na rok, art. 18c ust. 9 pkt 2 w zw. z art. 46 ust. 4 pkt 3a u.s.u.s.), biorąc kwoty z zamkniętego roku KPiR i profilu podatkowego; bez zamkniętego roku KPiR albo przy zmianie formy w roku program odmawia.

Składki społeczne właściciela w zeznaniu rocznym: wpłatę za każdy miesiąc wpisuje się w ewidencji wpłat (`podatki wplata dodaj --rodzaj skladki_spoleczne_wlasciciela --okres RRRR-MM --data RRRR-MM-DD --kwota KWOTA`, to samo w oknie i na stronie). PIT-36L, PIT-36 i roczne rozliczenie składki zdrowotnej odliczają je kasowo, według dnia wpłaty. Miesiąc bez pełnej wpłaty powoduje odmowę zeznania rocznego, z komunikatem, którym wpłatę dopisać.

**Dla spółki z o.o.**
- plan kont i dziennik księgowań, dekretacja faktur, rozrachunki, amortyzacja (stawkę na rok zmienia się tą samą funkcją co w KPiR, z terminem CIT-8 za rok obrotowy zamiast zeznania PIT), bilans otwarcia; faktura w walucie obcej jest odmawiana, bo program nie przelicza jej kursem: sprzedaż przed numerem i wysyłką do KSeF, zakup przed dekretem;
- otwarcie likwidacji (`ksiegi likwidacja otworz --data RRRR-MM-DD --podstawa …`, także w oknie Skrzynka i na stronie skrzynki): księgi zamykają się na dzień przed otwarciem (rok podatkowy kończy się tym dniem, CIT art. 8 ust. 6), a od dnia otwarcia prowadzi się okres likwidacji; zapisy po dniu przed otwarciem blokują zmianę granicy, a skrzynka liczy CIT-8, sprawozdanie i zgłoszenie do KRS w 7 dni; wykreślenie z KRS wpisuje się w datach zdarzeń podmiotu i nie rodzi zgłoszenia do CRBR (art. 59 ustawy o przeciwdziałaniu praniu pieniędzy go nie wymienia), a od otwarcia skrzynka pokazuje zgłoszenie zmiany osób reprezentujących do CRBR przez likwidatorów w 14 dni roboczych od dnia otwarcia (art. 60 ust. 1a pkt 1 i ust. 2 tej ustawy). Data otwarcia nie może być późniejsza niż dziś, bo zamknięcie ksiąg jest nieodwracalne: otwarcie wpisuje się w dniu uchwały albo później;
- zawieszenie działalności w KRS (`podatki zawieszenie dodaj`, także w oknie Skrzynka i na stronie skrzynki): koniec jest obowiązkowy, okres od 30 dni do 24 miesięcy (art. 23 ust. 2 ustawy Prawo przedsiębiorców); skutki dla JPK, faktur i zaliczki są te same co w CEIDG, a składki za właściciela dotyczą tylko JDG;
- zamknięcie okresu, sprawozdanie finansowe, polityka rachunkowości (zmiana obowiązuje od pierwszego dnia roku obrotowego; amortyzacja bilansowa tylko własna, bo dla spółki kapitałowej nie wolno jej równać do podatkowej);
- sprawozdanie załącznika nr 5 (wariant porównawczy): kolumna roku poprzedniego, pozycje zerowe w obu latach znikają, wiersze „w tym” pod B.V (emerytalne) i B.VI (wartość sprzedanych towarów); analitykę emerytalną konta 405 wskazuje polityka (`ksiegi polityka ustal --konto-emerytalne 405.<analityka>`), a przy kwocie na koncie 405 bez niej sprawozdanie odmawia;
- osoba odpowiedzialna za zapisy (`ksiegi osoba ustal`): bez wskazanej osoby program odmawia nowych dekretów, a istniejące zostają bez zmian; wydruk dziennika okresu (`ksiegi wydruk-dziennika`): strony numerowane, pierwsza i ostatnia oznaczona, suma ciągła zgodna z zestawieniem obrotów i sald;
- dokumentacja polityki rachunkowości (`ksiegi polityka dokumentacja --na-dzien`, także przycisk na ekranie sprawozdania i na stronie): zasady i uproszczenia, plan kont czynny na dzień, osoba odpowiedzialna, metody wyceny. Metodę wpisuje się przy zapisie polityki (`ksiegi polityka ustal --metoda-wyceny`); bez niej wydruk pokazuje brak wpisu, zamiast wstawić metodę domyślną;
- typ dowodu przy dekrecie (`ksiegi dekret ksieguj --typ-dowodu`, UoR art. 20): dowód zastępczy wymaga `--uzasadnienie-dowodu`, zbiorczy wymaga `--wykaz-dowodow`. Dekrety bez typu, w tym sprzed tej zmiany, zostają bez zmian;
- eksporty CSV ksiąg (zestawienie obrotów i sald, księga główna konta, dziennik) zaczynają się nagłówkiem pliku: jednostka, nazwa księgi, okres i program. Wydruk dziennika tekstowy ma nazwę jednostki, rodzaj księgi, program i datę sporządzenia na każdej stronie;
- raport kasowy: program nie ma modułu kasy (rejestru kasowego z dziennym stanem), więc raportu kasowego nie ma. Konto 100 „Kasa” z planu kont przyjmuje zapisy gotówkowe jak każdy dekret;
- kategoria jednostki z progów art. 3 ust. 1 pkt 1a i 1b (jednostka mikro albo mała: nieprzekroczenie co najmniej dwóch z trzech wielkości w roku bieżącym i poprzednim) i obowiązek badania przed zatwierdzeniem z art. 64 ust. 1 pkt 4 (kurs euro z dnia bilansowego roku poprzedniego podaje użytkownik): `ksiegi progi --okres N [--kurs-eur K]`. Zatrudnienie w etatach bierze się z kartoteki płac, a gdy kartoteka nie ma umów o pracę, z oświadczenia kierownika (`ksiegi zatrudnienie`); brak obu to odmowa, nie zero. Podpis sprawozdania, data sprawozdania z działalności i umowa o badanie wpisuje się przez `ksiegi podpis`. Zarząd: `--zarzad-jednoosobowy` albo pozostali członkowie zarządu wieloosobowego, każdy z oświadczeniem o spełnieniu wymagań albo odmową: `--czlonek "Anna Nowak:oswiadczenie" --czlonek "Piotr Kowal:odmowa"` (art. 52 ust. 2b); bez tego progi wskazują pozycję do zrobienia. Te same dane wpisuje się w oknie i na stronie w sekcji „Sprawozdanie finansowe”, która pokazuje też kategorię jednostki i pozycje do zrobienia. Sprawozdanie załącznika nr 5 odmawia spółce ponad progami małej. Program nie generuje XML e-Sprawozdania: wzór XSD nie został pobrany ze źródeł dozwolonych (crd.gov.pl, podatki.gov.pl), więc generator nie powstał;
- CIT: dochód podatkowy z wyniku bilansowego, zaliczki miesięczne albo kwartalne (kwartały roku kalendarzowego), zestawienie danych do CIT-8 oraz zeznanie CIT-8 jako plik XML zwalidowany schematem (formularz CIT-8(35) za 2026 r.; `cit cit8 eksport --rok`, okno „Zeznanie CIT-8”, strona `/cit/cit8`). Eksport wymaga odpowiedzi człowieka na pytania bez źródła w programie (`cit cit8 odpowiedz`), adresu siedziby z `[firma] siedziba_*` i odmawia przy zdarzeniach, których program nie liczy (zyski kapitałowe, bloki poz. 96–136, art. 15c, przeniesienie majątku). Straty z lat ubiegłych (art. 7 ust. 5) wpisuje `cit cit8 strata`, odliczenie `cit cit8 strata odlicz` (te same wpisy są w oknie „Zeznanie CIT-8” i na stronie `/cit/cit8`); załącznik CIT-8/O powstaje tylko dla odliczenia. Stawkę 9% program stosuje tylko po potwierdzeniu warunków (`cit stawka potwierdz`: brak wyłączeń z art. 19 ust. 1a i 1c oraz zysków kapitałowych) i gdy przychód roku mieści się w limicie 2 000 000 euro, przeliczonym kursem NBP z pierwszego dnia roboczego roku. Bez potwierdzenia albo kursu program odmawia, nie zgaduje stawki. Forma ryczałtu (estoński CIT) jest poza programem: program jej nie liczy.

**Wspólne**
- import wyciągów bankowych (MT940, CSV) i dopasowanie płatności do dokumentów; przypisanie płatności w walucie obcej do faktury liczy różnicę kursową z art. 24c PIT (koszt albo przychód w KPiR w miesiącu zapłaty; przy rachunku w walucie faktury kurs NBP z dnia przed zapłatą podaje użytkownik);
- rejestr dokumentów, umów i polis z terminami;
- kartoteka płacowa płatnika: osoby zgłaszane przez płatnika (pracownik, zleceniobiorca, członek zarządu), ich umowy z okresami obowiązowania i stopa wypadkowa płatnika ze źródłem; odmowa zmiany okresu rozliczonego w DRA (korekty złożonej DRA program nie robi, wymagają ePłatnika); PESEL zawsze zamaskowany; polecenia `place umowa dodaj|lista|skoryguj|zakoncz` i `place stopa-wypadkowa dodaj|lista|skoryguj|zakoncz`, ekran „Osoby i umowy" w oknie i na stronie;
- zbieg z etatem i stawka godzinowa zlecenia na liście płac: przy oświadczeniu `zbieg_z_etatem` zlecenie niesie tylko zdrowotną, gdy podstawa emerytalna i rentowa z etatu u innego płatnika za miesiąc nie jest niższa od minimalnego wynagrodzenia (art. 9 ust. 1a ustawy o systemie ubezpieczeń społecznych), a niższa odmawia pozycji; każda pozycja zlecenia wymaga liczby godzin, a wynagrodzenie za godzinę nie może być niższe od minimalnej stawki godzinowej (art. 8a ustawy o minimalnym wynagrodzeniu: 31,40 zł w 2026 r., 32,30 zł w 2027 r.); wpisuje się je w pozycji: `place lista pozycja --podstawa-etatu KWOTA --godziny GODZINY`, w oknie w dialogu „Dodaj pozycję” i na stronie w formularzu pozycji;
- limit 30-krotności podstawy emerytalnej i rentowej (art. 19 ust. 1): składki emerytalne i rentowe liczą się tylko do limitu rocznego, a chorobowe, wypadkowe i FGŚP od całej podstawy; FP liczy się bez limitu (art. 259 ust. 1 ustawy o rynku pracy);
- zaliczka PIT powyżej progu skali 120 000 zł narastająco w roku wypłaty: 12 % od części dochodu do progu i 32 % od nadwyżki (art. 32 ust. 2 pkt 2-3 ustawy o PIT); w miesiącu, w którym dochód przekroczył próg, kwota zmniejszająca z oświadczenia PIT-2 nie pomniejsza zaliczki;
- stopa wypadkowa płatnika: przy do 9 ubezpieczonych program liczy 50 % najwyższej stopy grup (3,33 %) zaokrągloną zasadą matematyczną, czyli 1,67 %, i nie wymaga wpisu; od 10 ubezpieczonych stopę ustala ZUS, więc człowiek wpisuje ją ze zawiadomienia (art. 28 ust. 1 i 2 ustawy wypadkowej, § 6 ust. 2 rozporządzenia); wpisana stopa mieści się w zakresie 0,40 % do 8,12 % (art. 22 ust. 1 pkt 4 ustawy o systemie ubezpieczeń społecznych), a spoza zakresu program odmawia;
- zawiadomienie ZUS o stopie na następny rok przy płatniku od 10 ubezpieczonych: termin 20 kwietnia w terminarzu, bez przesunięcia (art. 32 ust. 1 ustawy wypadkowej);
- ZUS-IWA: płatnik, który ma średnio co najmniej 10 ubezpieczonych do wypadkowego w miesiącach zgłoszenia, ma w Skrzynce pracy termin informacji za rok, do 31 stycznia roku następnego (art. 28 ust. 2 i 3, art. 31 ust. 6 ustawy o ubezpieczeniach wypadkowych); nieprzerwane zgłoszenie od 1 stycznia do 31 grudnia i co najmniej 1 dzień w styczniu (art. 31 ust. 7) potwierdza człowiek poleceniem `place iwa potwierdz --rok RRRR`; bez potwierdzenia termin zostaje w Skrzynce z zaleceniem „sprawdź”, bez odmowy;
- zwolnienia z art. 21 ust. 1 pkt 152–154 (`place umowa zwolnienie --id N --rodzaj powrot_152|rodzina_153|emeryt_154 --data RRRR-MM-DD [--rok-od RRRR] [--dzieci N]`, okno Kartoteki, strona): zwolnienie działa od daty oświadczenia; pkt 152 to cztery lata od podanego roku, pkt 153 co najmniej czworo dzieci, pkt 154 wiek z PESEL i składka emerytalna w zakresie; bez oświadczenia zwolnienia nie ma, a brak roku albo liczby dzieci odmawia; limit 85 528 zł w roku jest wspólny z pkt 148 (art. 21 ust. 44); PIT-11 wykazuje to w P_114–P_116 i wskaźnikach P_118–P_120.
- status osoby: prawo do emerytury lub renty i stopień niepełnosprawności z orzeczenia (`place osoba status --pesel --prawo --stopien`, zał. nr 24 cz. I pkt 2 i 3 rozporządzenia o dokumentach rozliczeniowych) idą do piątego i szóstego znaku kodu tytułu w DRA i RCA; zakres składek się nie zmienia, bo u.s.u.s. nie wyłącza emerytów ani rencistów; bez wpisu kod jest jak dotąd (zera);
- pozycja za część miesiąca: umowa o pracę zatrudnionej od połowy miesiąca dostaje `--dni-przepracowane` (1 do 31); minimalne wynagrodzenie idzie proporcjonalnie do dni (4806 zł × dni / dni miesiąca, zaokrąglone do grosza) i wynagrodzenie poniżej tej kwoty program odmawia; bez dni umowa musi obejmować cały miesiąc;
- wpłaty PPK w umowie o pracę (`place umowa dodaj|skoryguj --ppk uczestniczy`): wpłata podstawowa pracodawcy 1,5 % i uczestnika 2 % wynagrodzenia (art. 26 ust. 1 i art. 27 ust. 1 ustawy o PPK); wpłata pracodawcy to przychód pracownika w PIT-11 i w podstawie zaliczki, wpłata uczestnika jest potrącana z wynagrodzenia po opodatkowaniu; wpłaty do instytucji finansowej do 15. dnia miesiąca następującego w terminarzu, z przesunięciem na dzień roboczy; rezygnacja (`--ppk nie_uczestniczy --ppk-rezygnacja RRRR-MM-DD`) i informacja o ponownym zapisie do końca lutego co 4 lata w Skrzynce pracy. Program nie zawiera umów o zarządzanie i prowadzenie PPK ani nie przekazuje wpłat instytucji; opis w `src/eliczydlo/place/README.md`;
- zasiłek chorobowy wypłacany przez ZUS: `place zasilek-zus dodaj --umowa --miesiac RRRR-MM --kod 313 --przyczyna-100 brak --od --do` wpisuje zasiłek do ZUSRSA kodem i okresem, bez dni i kwoty; przyczyna z art. 11 ust. 2 (`brak` 80 %, `ciaza`, `dawca`, `wypadek_w_drodze` 100 %) jest wymagana, bez niej odmowa; liczbę ubezpieczonych do chorobowego program liczy z umów płacowych (osoby z chorobowym obowiązkowym albo dobrowolnym) na 30 listopada roku poprzedniego, a gdy wtedy nikogo nie było, z pierwszego miesiąca zgłoszenia (art. 61 ust. 2); płatnik powyżej 20 wypłaca zasiłek: dni (do 31 w miesiącu, art. 11 ust. 4) i kwota (III.B p5 i p6) z podstawy z 12 zatwierdzonych list (art. 36, art. 38 ust. 1-3, art. 45 ust. 1; za każdy miesiąc odpowiedź „tak” albo „nie” o połowie czasu pracy i kwota uzupełnienia z art. 37 ust. 2 w `--czas-pracy`) idą do ZUSRSA, a DRA w bloku V zgłasza wypłacone zasiłki (V.01), wynagrodzenie płatnika (V.02: 0,1 % zasiłku 313 wg § 1 rozporządzenia MPiPS z 14.12.1998, Dz.U. 1998 nr 153 poz. 1005, gdy `[zus] platnik_pobiera_wynagrodzenie` = true) i sumę do potrącenia (V.05), którą odejmuje od IX.02 (art. 46 ust. 2 u.s.u.s.); brak 12 miesięcy wynagrodzenia z list to odmowa; ten sam zasiłek dopisuje panel „DRA i RCA płatnika” w oknie i na stronie (ta sama usługa), a pracownik, którego cały aktywny czas w miesiącu należności pokrywa zasiłek, nie ma pozycji na liście płac i wchodzi tylko do ZUSRSA. Gdy wszystkie osoby z umową są cały czas na zasiłku, DRA za miesiąc powstaje bez zatwierdzonej listy: osoby nie wchodzą do RCA (nie mają pozycji na liście), a DRA ma zerowe sumy i tylko RSA z zasiłkami, bo od zasiłku składek nie odprowadza się; luka w miesiącu (osoba bez zasiłku w części miesiąca) nadal odmawia. Nieobecności DRA za miesiąc wypłaty (331 z list i zasiłki ZUS) wypisuje `place nieobecnosci --okres RRRR-MM` i panel DRA; wpis z roboczej listy usuwa `place lista nieobecnosc-usun --id`, dopóki nie ma na niej pozycji tej umowy, a zasiłek `place zasilek-zus usun --id`, dopóki DRA za jego miesiąc nie jest złożona (złożona DRA zostaje bez zmian);
- zasiłki macierzyński i opiekuńczy wypłacane przez płatnika (`place zasilek-zus dodaj --kod 311|319|327|312`, kwoty i dni z tej samej podstawy co 313): kod 311 to zasiłek za urlop macierzyński, uzupełniający i ojcowski (art. 31 ust. 1, 100 %); kod 319 to zasiłek za urlop rodzicielski (art. 31 ust. 2, 70 %); kod 327 to zasiłek za urlop ojcowski (art. 31 ust. 1, 100 %); kod 312 to zasiłek opiekuńczy (art. 32, 80 % podstawy wg art. 35 ust. 1). Przy 311 i 319 wariant `standard` albo `art_30a` (art. 31 ust. 3, 81,5 %, wniosek z art. 30a): wariant wymaga daty porodu i daty złożenia wniosku, program liczy termin 21 dni po porodzie i odmawia wniosku złożonego po terminie. Podwyższenie do świadczenia rodzicielskiego (art. 31 ust. 3a-3c, kwota z art. 17c ust. 5 ustawy o świadczeniach rodzinnych, tekst jedn. Dz.U. 2026 poz. 1240: 1000,00 zł miesięcznie, bez waloryzacji, bezterminowo, liczone proporcjonalnie za dni) program dolicza do kwoty zasiłku; przy pełnym wymiarze czasu pracy podstawa wynosi co najmniej 4147,04 zł, więc przy zwykłym wymiarze podwyższenia zwykle nie ma. Podwyższenia nie pomniejsza się o zaliczkę na podatek dochodowy: art. 31 ust. 3a ustawy zasiłkowej jej nie przewiduje. Dzielnik 30 dni i zaokrąglenie do grosza (połówka w górę) to konwencja programu: ustawa zasiłkowa dla części miesiąca mówi tylko „proporcjonalnie” (art. 31 ust. 3c) i nie podaje zaokrąglenia. Przy podwyższeniu program pyta, czy matka pobiera zasiłek dla bezrobotnych w okresie z art. 225 ust. 1 ustawy o rynku pracy, w ciągu 30 dni po jego końcu albo w przedłużeniu (art. 17c ust. 6 ustawy o świadczeniach rodzinnych); przy „tak” trzeba podać kwotę tego zasiłku pomniejszoną o zaliczkę na PIT (`--kwota-zasilku-bezrobotnego`, w oknie i na stronie pole obok odpowiedzi); bez niej program odmawia i nie zgaduje. Wtedy świadczenie to różnica tej kwoty do 1000,00 zł, a nie 1000,00 zł. Brak odpowiedzi odmawia tylko przy podwyższeniu. Odpowiedź (`--pobiera-zasilek-bezrobotnych tak|nie`) to to samo pole w oknie i na stronie. Opiekuńczy: rodzaj opieki 2a i 2b (art. 32 ust. 1 pkt 2a i 2b, DU-2026-854) mają limit 30 dni w roku w grupie B (art. 33 ust. 1 pkt 1a); art. 34 (brak zasiłku, gdy w gospodarstwie są inni członkowie rodziny mogący zapewnić opiekę) nie obejmuje opieki nad chorym dzieckiem w wieku do 2 lat, czyli pkt 2a, a pkt 2b wyjątku nie ma; Przypadki art. 31 ust. 3f-3h, 4 i 4a program odmawia z nazwanym przepisem, a kod 329 (osobna wypłata podwyższenia po zasiłku) też jest odmawiany;
- PIT-11 na wniosek pracownika (art. 39 ust. 2 ustawy o PIT): `place pit11-wniosek --rok RRRR --osoba PESEL --data RRRR-MM-DD` zapisuje datę wniosku złożonego na piśmie, a termin informacji to 14 dni od tej daty; ten sam wpis jest w oknie „Płace — PIT-4R i PIT-11” („Wniosek o PIT-11…”) i na stronie. Skrzynka pokazuje termin, dopóki informacja za ten rok nie została wystawiona; drugi wniosek za ten sam rok to odmowa.
- PIT-4R, wiersz 11: wynagrodzenie płatnika z art. 28 § 1 Ordynacji podatkowej, 0,3 % pobranego podatku za każdy miesiąc od 2024 r., zaokrąglone do pełnego złotego (art. 63 § 1); program liczy je z zatwierdzonych list, a przysługuje ono tylko przy wpłacie w terminie, czego program nie sprawdza. Za lata 2022–2023 program odmawia, bo stawka tamtego okresu jest inna.
- PIT-8AR i PIT-8C: program ich nie wystawia, bo nie ma wzoru tych deklaracji na dany rok; `place pit8 --rodzaj 8AR|8C --rok RRRR` podaje, że składa się je w e-Deklaracjach, w formularzu interaktywnym. Wzoru PIT-8AR nie znaleziono na podatki.gov.pl (jest tam formularz PDF i interaktywny), więc wiersz PIT-8AR z wypłat niżej program podaje jako kwotę, a deklarację składa się w e-Deklaracjach.
- Dywidenda i zaliczka na dywidendę wspólnikowi (KSH art. 193-195, PIT art. 30a ust. 1 pkt 4): `place dywidenda --rodzaj dywidenda|zaliczka --wspolnik NAZWA --rok-obrotowy RRRR --uchwala RRRR-MM-DD --dzien-dywidendy RRRR-MM-DD --kwota ZŁ --wyplata RRRR-MM-DD` zapisuje wypłatę, podatek 19 % przy wypłacie, wpłatę do 20. dnia miesiąca następującego (art. 42 ust. 1) i PIT-8AR do końca stycznia roku następnego. Dzień dywidendy wypada w ciągu dwóch miesięcy od uchwały, zaliczka nie przekracza połowy zysku podanego w `--podstawa-zaliczki`. Bez daty wypłaty program odmawia, bo nie zgaduje dnia z uchwały. Tylko dla spółki z o.o.: jednoosobowa działalność nie ma wspólników i dostaje odmowę. Na ryczałcie od dochodów spółek dywidenda wymaga `--podzial NR` (pozycja podziału zysku z `estonski podstawa dodaj`) i `--udzial PROCENT` wspólnika; program pomniejsza PIT o 90 % (stawka 10 %) albo 70 % (stawka 20 %) ryczałtu od tego podziału (art. 30a ust. 19 PIT) i nie zejdzie poniżej zera. W oknie na ryczałcie program pyta o podział z listy i udział wspólnika, tylko gdy kartoteka CIT na dzień wypłaty to ryczałt. Na stronie ten sam formularz ma pola „Nr podziału zysku z ryczałtu” i „Udział wspólnika w zysku” oraz listę podziałów uchwalonych w roku strony; pola są zawsze widoczne, bo strona nie zna dnia wypłaty przed wysłaniem formularza. Zaliczka na dywidendę w ryczałcie jest odmawiana (art. 28p ust. 3 CIT, nieliczony). Wpis z 2027 r. stosuje zmianę DU/2026/1585 (art. 30a ust. 19a), która nie zmienia stawki 19 %. Ostrzeżenie z KSH art. 233 § 1 liczy się z bilansu za rok obrotowy, a bez ksiąg za ten rok program mówi, że go nie sprawdził.
- Estoński CIT (ryczałt od dochodów spółek, rozdział 6b CIT, CIT-8E): `estonski oswiadczenia --od RRRR-MM-DD --tak WARUNEK… [--nie WARUNEK…]` zapisuje odpowiedzi na sześć warunków wejścia (art. 28j i 28k); `estonski zawiadomienie --od RRRR-MM-DD --data-zlozenia RRRR-MM-DD --stawka maly|rozpoczynajacy|pozostaly` składa ZAW-RD i zapisuje ryczałt w kartotece CIT, odmawiając po końcu pierwszego miesiąca roku (art. 28j ust. 1 pkt 7), przy niespełnionym warunku, przy wyborze w trakcie roku i przy braku oświadczenia; `estonski podstawa dodaj --rodzaj podzielony_zysk|pokrycie_strat|ukryte_zyski|wydatki_niezwiazane --data RRRR-MM-DD --kwota ZŁ [--rok-zysku RRRR] --opis TEKST` liczy ryczałt 10 % albo 20 % i termin wpłaty (art. 28t: podział do końca trzeciego miesiąca roku po uchwale, ukryte zyski i wydatki do 20. dnia następnego miesiąca); `estonski podstawa zaplac --id NR --kwota ZŁ` zapisuje wpłatę (nadpłata odmawia, rozlicza ją CIT-8E); `estonski zestawienie --rok RRRR` pokazuje stan; `estonski cit8e --rok RRRR --imie I --nazwisko N --data-wypelnienia RRRR-MM-DD` zapisuje deklarację CIT-8E(5) do `biezace/<rok>/cit/`, zwalidowaną schematem MF `core/schematy_xsd/CIT-8E(5)_v1-0E_schemat.xsd` przed zapisem. Te same funkcje obsługują okno „Estoński CIT” i strona. Program nie wybiera formy za spółkę i nie zgaduje stawki: każdy warunek i status wpisuje człowiek, a brak wartości to odmowa. Wzór CIT-8E dotyczy roku podatkowego rozpoczętego po 31.12.2026 r. Plik JPK_KR_PD spółki na ryczałcie niesie `Znacznik_EST` z kartoteki CIT. Decyzje programu (mój wybór za właściciela): ryczałt zaczyna się 1 stycznia albo w dniu rozpoczęcia działalności (wybór w trakcie roku odmawia, bo art. 28j ust. 5 jest uchylony od 2027 r., a program nie prowadzi zamknięcia ksiąg na dzień wyboru); podział liczy się z roku zysku wypracowanego w okresie ryczałtu (zysk sprzed ryczałtu odmawia); zysk netto z ksiąg sprawdza się, gdy są księgi roku zysku, inaczej zostaje ostrzeżenie; CIT-8E wypełnia pola kwot w złotych (pełne złote zaokrąglone połówką w górę) i pole P_26 („bez załącznika CIT/EZ”), bo program nie generuje załącznika CIT/EZ; osoba do kontaktu i data wypełnienia są wpisywane przez człowieka; dane firmy do CIT-8E (siedziba, osoba odpowiedzialna) są te same co do JPK_KR_PD. Poza zakresem: wybór w trakcie roku, zaliczki na dywidendę w ryczałcie, podział wynikający z dywidend wypłacanych po zakończeniu ryczałtu (art. 28m ust. 1 pkt 5), korekty CIT-8E i załącznik CIT/EZ.
- Odsetki od pożyczki udzielonej spółce przez wspólnika: `place odsetki-wspolnika --wspolnik NAZWA --kwota ZŁ --wyplata RRRR-MM-DD`, 19 % przy wypłacie (art. 30a ust. 1 pkt 1). Ten sam ekran płatnika w oknie i na stronie: przyciski „Dywidenda…” i „Odsetki od pożyczki wspólnika…”. Tylko dla spółki z o.o.; JDG dostaje odmowę.
- Pożyczka między spółką a wspólnikiem (PCC): `place pozyczka-wspolnika --kierunek od_wspolnika|dla_wspolnika --wspolnik NAZWA --data RRRR-MM-DD --kwota ZŁ` zapisuje pożyczkę z datą i kwotą. Pożyczka od wspólnika jest zwolniona z PCC (art. 9 pkt 10 lit. i ustawy o PCC) i spółka nie wpisuje pozycji. Przy pożyczce dla wspólnika spółka też nie ma pozycji, a 0,5 % płaci wspólnik (art. 4 pkt 7). Spółka nie dostaje terminu w skrzynce, program pokazuje komunikat, kto płaci. Ten sam wpis w oknie i na stronie (przycisk „Pożyczka z wspólnikiem…” na ekranie płatnika). Tylko dla spółki z o.o.; JDG dostaje odmowę.
- księgowanie zatwierdzonej listy płac (`place lista zaksieguj`): w JDG wynagrodzenie pracownika do KPiR w miesiącu należności (wypłata do 10. dnia następnego miesiąca, art. 22 ust. 6ba), zlecenie i członek zarządu w dacie rachunku (`place lista pozycja --data-rachunku`) albo w dniu zatwierdzenia listy (art. 22 ust. 6b); lista mieszana to dwa wpisy KPiR; wypłata pracownika po terminie idzie w kol. 14 na miesiąc wypłaty (art. 23 ust. 1 pkt 55); w spółce dekret Wn = Ma na koniec miesiąca należności; odmowa przy zamkniętym miesiącu i rozbieżnych datach rachunku;
- zaliczka na liście płac: zlecenie do 200 zł od osoby niebędącej pracownikiem płatnika ryczałtem 12% przychodu (art. 30 ust. 1 pkt 5a, bez KUP i bez pomniejszenia z PIT-2); przychód osoby do ukończenia 26. roku życia w dniu wypłaty zwolniony z PIT do 85 528 zł w roku wypłaty, liczonych z zatwierdzonych list (art. 21 ust. 1 pkt 148 i ust. 44), a zatwierdzenie, które przekroczyłoby limit, jest odmową; składki i zdrowotna liczą się od całego brutto, a składki i KUP przypadające na część zwolnioną nie zmniejszają podstawy; zwolnienia z art. 21 ust. 1 pkt 152–154 z oświadczenia pracownika (`place umowa zwolnienie`) liczą się w tym samym limicie 85 528 zł co pkt 148;
- świadczenia na liście płac: natura wpisana przy pozycji (`place lista pozycja --natura`) wchodzi do przychodu, składek i zaliczki, a nie do gotówki netto; samochód służbowy do celów prywatnych (`--samochod do_60kw|powyzej_60kw|elektryczny`, art. 12 ust. 2a–2b: 250 albo 400 zł miesięcznie, 1/30 za dzień przy `--samochod-dni`) tylko dla pracownika; odpłatność pracownika za ten użytek (`--samochod-odplatnosc`, art. 12 ust. 2c) zmniejsza przychód, nie niżej niż zero; część z praw autorskich (`--autorskie`) z KUP 50% (art. 22 ust. 9 pkt 3) wyłącznie przy umowie z KUP `tworca`, a KUP pracownika, tworcy i zwolnienia z pkt 148 lit. a razem nie przekraczają pierwszego progu skali w roku (art. 22 ust. 9a i 9aa); umowa o dzieło (art. 13 pkt 8) bez składek i kodu tytułu, KUP 20% albo 50% z praw autorskich, odmowa, gdy ta sama osoba ma umowę o pracę u tego płatnika w okresie dzieła (art. 8 ust. 2a ustawy o systemie ubezpieczeń społecznych); PIT-2 u jednego, dwóch albo trzech płatników (`umowa dodaj --pit2-platnikow`, art. 31b ust. 3: 1/12, 1/24, 1/36) i wniosek o niepobieranie zaliczek (`--wniosek-31c tak`, art. 31c: zaliczka zero do 30 000 zł dochodu u płatnika w roku, potem zaliczka bez pomniejszenia z art. 31b);
- wynagrodzenie za czas choroby z listy płac (`place lista nieobecnosc --przyczyna`), ewidencja czasu pracy (`place lista ewidencja`) i ekwiwalent za urlop (`place lista ekwiwalent`): kwoty liczy program z art. 92 i 85 Kodeksu pracy oraz rozporządzenia urlopowego; odmawia bez ewidencji i bez przyczyny.
- kontrola miesiąca i rozliczenie miesiąca w siedmiu krokach;
- licznik limitu zwolnienia z VAT (art. 113): Skrzynka pracy ostrzega przy 80% i alarmuje przy 95% rocznego zużycia, a po przekroczeniu wskazuje czynność (numer i dzień), od której zwolnienie traci moc, obowiązek aktualizacji VAT-R przed dniem utraty prawa i skutek na rok następny (art. 113 ust. 1, 5 i 11); do sumy wchodzą sprzedaż krajowa, WDT (K_21) i eksport (K_22), a dostawa środka trwałego zbyta jedną fakturą z przychodem zaksięgowanym w KPiR nie wlicza się do limitu (art. 113 ust. 2 pkt 3), faktura z kilkoma pozycjami wlicza się w całości; w profilu JDG wskazany rodzaj działalności wyłączony z art. 113 ust. 13 (`podatki profil zapisz --wylaczenia-art113 uslugi_prawnicze`; w oknie Kartoteki — Profile podatkowe i na stronie pole jest aktywne przy statusie zwolniony) nie pozwala na status zwolniony, a przy statusie zwolniony odpowiedź (`brak` albo kody) jest wymagana; zgłoszenie VAT-R przed każdą zmianą statusu na czynny jest w Skrzynce pracy jako termin bez przesunięcia na dzień roboczy (art. 96 ust. 5); status VAT na dany dzień to zwolniony do dnia utraty, potem czynny albo `utrata` (bez VAT-R) lub `nieustalony` (brak profilu); faktura zwolniona, która sama przekracza limit albo wypada po jego przekroczeniu, jest odmawiana przed rezerwacją numeru (podlega VAT, art. 113 ust. 5; program nie wystawia jej jako zwolnionej i nie zgaduje stawki), a dokumenty już wystawione program nie przelicza; przy konfiguracji bez profili czynny podatnik z sumą powyżej limitu zobaczy pozycję „Do decyzji” do czasu dopisania profilu; gdy sprzedaż roku poprzedniego limit już przekroczyła, pozycja mówi wprost, że zwolnienie w tym roku nie przysługuje (szczegóły liczenia w docstringu `src/eliczydlo/uslugi/zwolnienie_vat.py`);
- informacja podsumowująca VAT-UE i korekta VAT-UEK z rejestru sprzedaży (art. 100 ust. 1 pkt 1 i 4, art. 100 ust. 3 i art. 101 ustawy o VAT): program liczy Grupa1 (WDT) i Grupa3 (usługi art. 28b) tylko przy nabywcy z numerem VAT UE z innego państwa UE, kwoty wylicza w pełnych złotych z zaokrągleniem raz na sumie kontrahenta i generuje plik XML sprawdzany schematami VAT-UE(5) v2-0E i VAT-UEK(5) v2-1E przed zapisem; korekta liczy różnicę względem ostatnio złożonej informacji (BYŁO z odnotowanego złożenia, JEST z rejestru) za okres transakcji pierwotnej; termin: 25. dzień miesiąca następnego, przesunięty na dzień roboczy, z pozycją w Skrzynce pracy dopóki złożenia nie ma. Plik składa właściciel w e-formularzu MF albo w e-Urzędzie Skarbowym — program nie wysyła. Poza zakresem: WNT (Grupa2) i call-off stock (Grupa4).
- zaległości po terminie (ZUS DRA, składka zdrowotna, zaliczka PIT, JPK_V7M, VAT) w Skrzynce, na Pulpicie, w oknie, na stronie i w `rozliczenie zaleglosci`; zaliczka PIT liczy się narastająco z progiem 1 000 zł, a odsetki za zwłokę od każdej pozycji według stawki z obwieszczenia MF, z progiem trzykrotności opłaty za polecenie (składki z progiem 1 % minimalnego wynagrodzenia). Gdy na dzień nie ma stawki albo opłaty, program odmawia odsetek i pokazuje to przy pozycji; zaległość zostaje;
- forma opodatkowania: zaliczka PIT, składka zdrowotna, wydruk zaliczki i rozliczenia rocznego PIT-36/PIT-36L liczą się wyłącznie z zapisanego profilu podatkowego (`podatki profil`); bez profilu na dany dzień program odmawia kodem `podatki.brak_profilu` i nie zakłada formy liniowej, a Skrzynka pracy pokazuje pozycję „Zablokowane” przy progu skali;
- WNT, import towarów z art. 33a i dowody wywozu dla stawki 0 %: kwoty do K_23-K_26 i K_42/K_43 z kursem NBP podanym przez użytkownika, a dowód wywozu daje stawkę 0 % w okresie, w którym przyszedł przed terminem deklaracji; bez dowodu dostawa idzie do następnego okresu, a potem ze stawką krajową wpisaną przez właściciela (`rejestr-vat nabycie-wnt|nabycie-import|dowod-wdt|stawka-krajowa`, ekran VAT-UE), a skrzynka pokazuje braki dowodów i stawek;
- kopie zapasowe bazy z szyfrowaniem po stronie klienta (rclone, remote typu `crypt`);
- rejestr podmiotów: jedna instalacja obsługuje kilka firm, każda ma własną bazę.
- eksport terminów podmiotu do kalendarza: plik iCalendar (.ics) z przypomnieniem dzień przed, ten sam przez CLI (`rozliczenie kalendarz`), przycisk w oknie i na stronie.
- kalendarz publikacji przepisowych: skrzynka pracy pokazuje roczną publikację, której rejestr reguł nie zna wartości na rok następny. Rozporządzenie o minimalnym wynagrodzeniu (ogłaszane do 15 września) jest w skrzynce od 16 września. Obwieszczenie o kwocie zdrowotnej (do końca roku) jest ostrzeżeniem od 1 grudnia do 31 grudnia, a od 1 stycznia program już odmawia liczenia z tej wartości. Przegląd potwierdza się w oknie, na stronie albo poleceniem `monitoring potwierdz --pozycja <identyfikator>`. Potwierdzenie działa do dnia odmowy; potem pozycja wraca. `monitoring stan` pokazuje cały kalendarz. Pozycja dotyczy tylko jednoosobowej działalności; spółka jej nie dostaje. Program niczego nie pobiera z sieci.
- zdarzenia spółki: wpis do KRS, zbycie udziałów, zmianę w KRS, umowę spółki i uchwałę zatwierdzającą sprawozdanie wpisuje człowiek poleceniem `zdarzenia dodaj`, w oknie albo na stronie skrzynki. Z tych dat skrzynka liczy terminy NIP, REGON, CRBR, KRS, otwarcia ksiąg, PCC od umowy S24 (art. 7 ust. 1 pkt 9 ustawy o PCC, 0,5 %) i zatwierdzenia sprawozdania. Bez uchwały termin złożenia w KRS nie jest policzalny i skrzynka pokazuje brak. Od 1.01.2027 skrzynka prosi o potwierdzenie kodu PKD 2025 (`zdarzenia pkd-potwierdz`).
- kod QR przelewu (standard ZBP 2D) dla zobowiązań miesiąca: PIT-36L (zaliczka z symbolem PPL przy podatku liniowym, PIT przy skali), zaliczka PIT-4 płatnika, VAT i zaliczka CIT (symbol CIT) na mikrorachunek podatkowy, składka zdrowotna i składki ZUS płatnika (DRA) na rachunek składkowy ZUS (`podatki qr-przelew --rodzaj skladki_zus_platnika`; przycisk „Kod QR” przy każdym wierszu kroku 6 w oknie i na stronie, a składki DRA również na ekranie DRA); program niczego nie płaci, kod wypełnia przelew w aplikacji banku.
- zmiana danych JDG (CEIDG i NIP): wpisujesz dzień zmiany, a skrzynka pracy pokazuje jeden termin, wniosek o zmianę wpisu w CEIDG w ciągu 7 dni od zmiany (termin bez przesunięcia na dzień roboczy); wniosek aktualizuje też dane zgłoszenia NIP, więc osobnego zgłoszenia NIP-8 nie ma; wpis trafia do dziennika zdarzeń (`podmiot zmiana-danych`, ekran Ustawienia firmy);
- podatki lokalne JDG (podatek od nieruchomości i od środków transportowych): wpisujesz decyzję albo deklarację z kwotami rat; każda rata to termin przesuwany na dzień roboczy (art. 12 Ordynacji podatkowej). Program nie liczy stawek i nie sprawdza górnych granic. Gdy w poprzednim roku podatek był wpisany, a za bieżący brak wpisu, skrzynka to pokazuje (`podatki-lokalne`, ekran Podatki lokalne).
- wspólnik jednoosobowej spółki z o.o. (kod 05 43 00): wpis i wykreślenie w KRS, zgłoszenia ZUA i ZWUA, składka zdrowotna wspólnika (9 % z 100 % przeciętnego wynagrodzenia z IV kwartału roku poprzedniego). Przy zbiegu z JDG wybierasz tytuł składek (`jdg` albo `wspolnik`): z wyborem `wspolnik` składki społeczne liczy się od najniższej podstawy pełnego ZUS, bez wyboru DRA i składki miesiąca odmawiają. Zawieszenie spółki (art. 13 pkt 4a ustawy o systemie ubezpieczeń społecznych) nie jest jeszcze w programie; ma je zadać B11.

- spółka cywilna (`forma_prawna = "sp_cywilna"`): prowadzi KPiR jak JDG, a PIT płacą wspólnicy. Ekran „Wspólnicy spółki cywilnej” (okno: Kartoteki; strona: ten sam ekran) pokazuje wspólników z udziałem L/M i formą opodatkowania, dopisuje wspólnika i liczy zaliczki PIT za miesiąc tą samą usługą co `spolka wspolnik dodaj` i `spolka zaliczki policz`. Ekrany PIT-u osoby fizycznej (Podatki, Ryczałt, Podsumowanie, Rozliczenie roczne, PIT-11 i danina, Podatki lokalne, Profile podatkowe, Profile ubezpieczeniowe) są tylko dla JDG i spółce się nie pokazują. Płatności miesiąca spółki zawierają VAT spółki z jej NIP-em; zaliczki wspólników są tam informacją, bez kodu QR. DRA płatnika (gdy spółka zatrudnia) idzie na NIP spółki i jej nazwę skróconą z `[zus] nazwa_skrocona_platnika`.
- czynności cywilnoprawne JDG (PCC): wpisujesz zakup rzeczy ruchomych od osoby prywatnej (płaci kupujący) albo pożyczkę zaciągniętą przez JDG (płaci biorący), z datą czynności, wartością i tym, kto pożycza. Program liczy podatek z reguł na dzień czynności: zwolnienie sprzedaży rzeczy ruchomych do 3000 zł od 3.11.2026 (wcześniej 1000 zł), zwolnienie pożyczki od osoby spoza I grupy do 1000 zł, pożyczka udzielona przez JDG bez pozycji. Termin 14 dni przesuwa się na dzień roboczy i trafia do skrzynki. Pożyczka od osoby z I grupy podatkowej jest odmową: jej zwolnienie zależy od kwoty wolnej i rachunku bankowego, a program tego nie liczy (`czynnosci-cywilnoprawne zapisz` i `lista`, ekran Czynności cywilnoprawne (PCC)).

Zasady, na których program stoi: nie zgaduje (brak wymaganej wartości to zatrzymanie z komunikatem), waliduje przed krokiem nieodwracalnym, a status na ekranie traktuje jako deklarację, nie dowód. Szczegóły w `AGENTS.md`.

Zawieszenie działalności wpisane do CEIDG (JDG) albo do KRS (spółka, koniec obowiązkowy, od 30 dni do 24 miesięcy) (`podatki zawieszenie dodaj`, `lista`, `usun`; ten sam zapis i usunięcie są w oknie profili podatkowych i na stronie) działa od daty zawieszenia tak: za miesiąc objęty zawieszeniem w całości nie ma JPK VAT (art. 99 ust. 7a ustawy o VAT), chyba że w tym miesiącu jest import usług (art. 99 ust. 7b pkt 3). Za taki miesiąc nie ma też składek, DRA ani zaliczki PIT (art. 44 ust. 10 ustawy o PIT). Zaliczka po wznowieniu wynika z podatku liczonego narastająco od początku roku, więc nadrabia zawieszony miesiąc (art. 44 ust. 13). DRA właściciela za zawieszony miesiąc program odmawia (art. 36a ust. 3 ustawy o systemie ubezpieczeń społecznych). Odpis amortyzacyjny przestaje przysługiwać od miesiąca następującego po miesiącu zawieszenia (art. 22c pkt 5 ustawy o PIT). Podstawa roczna składki zdrowotnej nie zawiera przychodów i kosztów z dni zawieszenia. Faktura z datą sprzedaży w zawieszeniu jest odmawiana przed numerem. Okres krótszy niż 30 dni, nakładający się na inny okres albo w czasie, gdy przedsiębiorca ma pracownika w umowie placowej, program odmawia. Program nie ewidencjonuje WNT ani nabyć towarów z odwrotnym obciążeniem, więc za zawieszony miesiąc z takim nabyciem program nie zgłosi obowiązku JPK z art. 99 ust. 7b pkt 2 i 3; trzeba go wtedy złożyć poza programem.

## Zrzuty ekranu

Zrzuty pokazują fikcyjne firmy (jednoosobową działalność „Jan Kowalski” i „Ramka sp. z o.o.”) w środowisku testowym KSeF. Kliknięcie otwiera zrzut w pełnym rozmiarze.

### Okno na Windows

<table>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-02-skrzynka-pracy.png"><img src="docs/zrzuty/okno-02-skrzynka-pracy.png" alt="Skrzynka pracy" width="400"></a><br><sub>Skrzynka pracy zbiera terminy i sprawy do decyzji, a przy każdej pozycji prowadzi do ekranu, na którym ją załatwisz.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-03-faktury-sprzedazy.png"><img src="docs/zrzuty/okno-03-faktury-sprzedazy.png" alt="Faktury sprzedaży w oknie" width="400"></a><br><sub>Faktury sprzedaży z numerem KSeF, statusem wysyłki i stanem zaksięgowania.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-04-kreator-faktury.png"><img src="docs/zrzuty/okno-04-kreator-faktury.png" alt="Kreator faktury" width="400"></a><br><sub>Kreator faktury w oknie: pozycje z ilością, jednostką, ceną netto, stawką VAT i znacznikiem załącznika 15.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-05-potwierdzenie-wysylki-ksef.png"><img src="docs/zrzuty/okno-05-potwierdzenie-wysylki-ksef.png" alt="Potwierdzenie wysyłki do KSeF" width="400"></a><br><sub>Przed wysyłką do KSeF program pokazuje kontrahenta, kwotę brutto i środowisko, bo wysłanej faktury nie da się wycofać.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-06-faktury-zakupu.png"><img src="docs/zrzuty/okno-06-faktury-zakupu.png" alt="Faktury zakupu" width="400"></a><br><sub>Faktury zakupu z numerami KSeF: pobiera je przycisk „Pobierz z KSeF”, a do KPiR przenosi „Zaksięguj do KPIR”.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-07-podatki.png"><img src="docs/zrzuty/okno-07-podatki.png" alt="Podatki" width="400"></a><br><sub>Zaliczka na PIT liniowy narastająco: przychód, koszty, składka zdrowotna i kwota do zapłaty z opisem, skąd się wzięła.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-08-vat-i-jpk.png"><img src="docs/zrzuty/okno-08-vat-i-jpk.png" alt="VAT i JPK w oknie" width="400"></a><br><sub>Rejestry VAT sprzedaży i zakupu za miesiąc z sumami pól JPK_V7M oraz pliki JPK_V7M, JPK_PKPiR i JPK_ST.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-09-srodki-trwale.png"><img src="docs/zrzuty/okno-09-srodki-trwale.png" alt="Środki trwałe" width="400"></a><br><sub>Ewidencja środków trwałych z KŚT, metodą i stawką amortyzacji oraz odpisem miesięcznym.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-10-plan-kont-spolki.png"><img src="docs/zrzuty/okno-10-plan-kont-spolki.png" alt="Plan kont spółki" width="400"></a><br><sub>Spółka z o.o.: plan kont z rodzajem konta i stroną salda.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-11-dziennik-spolki.png"><img src="docs/zrzuty/okno-11-dziennik-spolki.png" alt="Dziennik spółki" width="400"></a><br><sub>Spółka z o.o.: dziennik z dekretami z kolejnych miesięcy roku obrotowego.</sub></td>
</tr>
</table>

### Strona w przeglądarce

<table>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/strona-01-logowanie.png"><img src="docs/zrzuty/strona-01-logowanie.png" alt="Logowanie" width="400"></a><br><sub>Logowanie: hasło, a po nim drugi składnik (klucz dostępu albo kod z aplikacji).</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/strona-02-pulpit.png"><img src="docs/zrzuty/strona-02-pulpit.png" alt="Pulpit strony" width="400"></a><br><sub>Pulpit: przychód i koszty miesiąca, najbliższy termin, blokady i siedem kroków miesiąca.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/strona-03-faktury-sprzedazy.png"><img src="docs/zrzuty/strona-03-faktury-sprzedazy.png" alt="Faktury sprzedaży na stronie" width="400"></a><br><sub>Faktury sprzedaży z podziałem na miesiące, statusem w KSeF i stanem ksiąg.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/strona-04-wystawienie-faktury.png"><img src="docs/zrzuty/strona-04-wystawienie-faktury.png" alt="Wystawienie faktury" width="400"></a><br><sub>Wystawienie faktury: nabywca, sprawdzenie NIP na białej liście VAT, daty i status VAT sprzedawcy.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/strona-04b-wystawienie-faktury-pozycje.png"><img src="docs/zrzuty/strona-04b-wystawienie-faktury-pozycje.png" alt="Pozycje faktury" width="400"></a><br><sub>Pozycje faktury ze stawką VAT i znacznikiem załącznika 15; wysyłka do KSeF następuje dopiero po podsumowaniu.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/strona-05-vat-i-jpk.png"><img src="docs/zrzuty/strona-05-vat-i-jpk.png" alt="VAT i JPK na stronie" width="400"></a><br><sub>VAT i JPK za wybrany miesiąc: rejestry sprzedaży i zakupu z kwotami według pól JPK_V7M.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/strona-06-kpir.png"><img src="docs/zrzuty/strona-06-kpir.png" alt="KPiR" width="400"></a><br><sub>KPiR za rok: zapisy z przychodem i kosztami narastająco oraz eksport do CSV.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/strona-07-ustawienia-firmy.png"><img src="docs/zrzuty/strona-07-ustawienia-firmy.png" alt="Ustawienia firmy" width="400"></a><br><sub>Ustawienia firmy: dane rejestrowe z <code>config.toml</code>; strona przygotowuje tekst zmiany, a plik zmienia użytkownik.</sub></td>
</tr>
</table>

### Okno z księgą na serwerze

<details>
<summary>Pięć zrzutów: kopia księgi z serwera, potwierdzenie wysyłki, praca bez połączenia</summary>
<br>

<table>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-zdalne-01-pulpit-z-kopia-z-serwera.png"><img src="docs/zrzuty/okno-zdalne-01-pulpit-z-kopia-z-serwera.png" alt="Pulpit okna z kopią z serwera" width="400"></a><br><sub>Okno czyta kopię księgi pobraną z serwera. Pigułka pod paskiem środowiska pokazuje, z kiedy jest kopia, a przycisk „Odśwież kopię” pobiera nową.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-zdalne-02-potwierdzenie-wysylki-jpk.png"><img src="docs/zrzuty/okno-zdalne-02-potwierdzenie-wysylki-jpk.png" alt="Potwierdzenie wysyłki JPK_V7M" width="400"></a><br><sub>Wysyłkę do urzędu serwer wykonuje dopiero po potwierdzeniu w oknie: dialog pokazuje okres, kwoty i środowisko.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-zdalne-03-bez-polaczenia-tylko-do-odczytu.png"><img src="docs/zrzuty/okno-zdalne-03-bez-polaczenia-tylko-do-odczytu.png" alt="Okno bez połączenia, tylko do odczytu" width="400"></a><br><sub>Bez połączenia z serwerem okno wstaje z ostatniej zapisanej kopii i pracuje tylko do odczytu.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-zdalne-04-pierwsze-uruchomienie.png"><img src="docs/zrzuty/okno-zdalne-04-pierwsze-uruchomienie.png" alt="Pierwsze uruchomienie" width="400"></a><br><sub>Pierwsze uruchomienie po instalacji: wskazanie istniejącego configu albo założenie nowego podmiotu.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-zdalne-05-nie-wiadomo-czy-dotarlo.png"><img src="docs/zrzuty/okno-zdalne-05-nie-wiadomo-czy-dotarlo.png" alt="Kreator faktury: nie wiadomo, czy dotarło" width="400"></a><br><sub>Gdy polecenie poszło do serwera, a odpowiedź nie wróciła, kreator faktury nie ponawia go sam: blokuje ponowne wystawienie i pyta serwer o stan polecenia.</sub></td>
<td width="50%"></td>
</tr>
</table>

</details>

## Instalacja

Dwie gotowe drogi dla użytkownika:

- **Windows:** instalator `.exe`, bez Pythona i bez uprawnień administratora: [`docs/INSTALACJA-WINDOWS.md`](docs/INSTALACJA-WINDOWS.md).
- **Linux (Ubuntu, Kubuntu):** skrypt `src/packaging/linux/instaluj.sh` dla bieżącego użytkownika, bez roota, z Pythonem 3.14: [`docs/INSTALACJA-LINUX.md`](docs/INSTALACJA-LINUX.md).
- **Własny serwer:** strona w przeglądarce na serwerze z Linuksem (systemd, Caddy, kopie zapasowe, pobieranie z KSeF według harmonogramu), od czystej maszyny do odinstalowania: [`docs/INSTALACJA-SERWERA.md`](docs/INSTALACJA-SERWERA.md). Potrzebny jest serwer z dostępem root, hosting współdzielony nie wystarczy.
- **Okno na Windows z księgą na serwerze:** obie drogi naraz. Serwer daje oknu dostęp przez ssh kluczem, który uruchamia wyłącznie `eliczydlo zdalnie` (punkt 10 instrukcji serwera), a okno dostaje w configu sekcję `[zdalny]` (sekcja „Praca z księgą na serwerze” instrukcji Windows). Okno czyta kopię księgi pobraną z serwera, każdy zapis zleca serwerowi, wysyłkę do urzędu dopiero po potwierdzeniu, a bez sieci pracuje tylko do odczytu.

Instrukcje sprawdza GitHub Actions na czystych maszynach (`instalator-windows.yml`, `instalator-linux.yml`, `serwer.yml`).

Serwer MCP do odczytu (`eliczydlo mcp`, dla klientów MCP, np. aplikacji desktopowych) działa z kodu źródłowego, nie z instalatora. Opis podłączenia: [`docs/MCP-ODCZYT.md`](docs/MCP-ODCZYT.md).

**Ze źródeł.** Wymagany jest Python 3.14. Zależności są przypięte w plikach `src/requirements*.lock`.

```bash
cd src
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate

# sama logika, CLI i strona:
pip install -r requirements-web.lock
pip install --no-deps -e .

# dodatkowo okno (PySide6):
pip install -r requirements-gui.lock
pip install --no-deps -e .
```

Zależności deweloperskie (pytest, mypy, hypothesis) są w extras `dev` w `src/pyproject.toml`.

## Konfiguracja

Przykładowa konfiguracja z danymi fikcyjnymi leży w `config.toml` w korzeniu repozytorium. Najważniejsze sekcje:

| Sekcja | Zawartość |
|---|---|
| `[firma]` | nazwa, NIP, REGON, PKD, forma prawna (`jdg`, `sp_zoo` albo `sp_cywilna`), adres, adres siedziby w polach `siedziba_*` (województwo, powiat, gmina, miejscowość, kod pocztowy, nr domu; ulica i nr lokalu opcjonalnie) — eksport CIT-8 i JPK_KR_PD |
| `[podatnik]` | dane osoby fizycznej prowadzącej działalność |
| `[dzialalnosc]` | data rozpoczęcia, data zakończenia (dopisywana ręcznie po `dzialalnosc zakonczenie`), model sprzedaży, status VAT |
| `[sciezki]` | baza, eksporty, katalog dokumentów bieżących |
| `[sekrety]` | katalog z certyfikatem KSeF i tokenami (poza repozytorium) |
| `[ksef]` | środowisko domyślne (`test` albo `prod`) i adresy API |
| `[backup]` | zrzuty lokalne, rclone, cele kopii |
| `[jpk]` | kod urzędu skarbowego (lista z oficjalnego wykazu MF; kod spoza wykazu odmawia przy zapisie ustawień), dane autoryzujące bramkę |
| `[zdalny]` | tylko w oknie z księgą na serwerze: `ssh`, `host`, `polecenie`, `katalog_kopii` |

Program nie podstawia wartości domyślnych dla pól wymaganych: brak wartości kończy się komunikatem, co uzupełnić. Plik wskazujesz opcją `--config` albo zmienną środowiskową `ELICZYDLO_CONFIG`. Sekretów (certyfikaty `.p12`, hasła, tokeny) nie wpisuje się do `config.toml`, tylko do katalogu z sekcji `[sekrety]`.

Wersja dla serwera (`deploy/config-serwer.toml`) różni się ścieżkami, źródłem sekretów i harmonogramem.

## Uruchomienie

**Wiersz poleceń**

```bash
cd src
python -m eliczydlo --help                 # lista grup poleceń
python -m eliczydlo --config ../config.toml diagnostyka --help
python -m eliczydlo --config ../config.toml kpir --help
python -m eliczydlo --config ../config.toml kpir reguly-zakupu --help   # reguły księgowania zakupu według NIP
```

Najczęstsze grupy: `faktury`, `ksef`, `kpir`, `ksiegi`, `cit`, `podatki`, `jpk`, `rejestr-vat`, `bank`, `dokumenty`, `zus`, `backup`, `diagnostyka`, `rozliczenie`, `prognoza`, `podmiot`. Pełną listę pokazuje `--help`, a opis każdej grupy `python -m eliczydlo <grupa> --help`.

```bash
python -m eliczydlo --config ../config.toml podatki urzady --szukaj bolesławiec
python -m eliczydlo --config ../config.toml rozliczenie kalendarz --od 2026-01-01 --do 2026-12-31
python -m eliczydlo --config ../config.toml podatki qr-przelew --okres 2026-08 --rodzaj vat
python -m eliczydlo --config ../config.toml prognoza gotowki
```

`prognoza gotowki` pokazuje saldo z wyciągów oraz wpływy i wydatki w oknach 30 i 90 dni; dzień prognozy podaje `--na-dzien RRRR-MM-DD`, a bez tej opcji jest to dzisiejsza data. W spółce z o.o. wydatki to zaliczka CIT (termin 20. dnia następnego miesiąca, przesunięty na dzień roboczy) i VAT z rejestru sprzedaży (termin 25. dnia); składki zdrowotnej właściciela prognoza nie wlicza. Zaległe faktury zakupu według ksiąg (termin przed dniem prognozy, bez pozycji wyciągu) stoją poza sumami obu okien, z własną linią i kwotą. Zaległa składka zdrowotna z ewidencji wpłat (termin ustawowy 20. dnia następnego miesiąca, przesunięty na dzień roboczy) stoi tak samo: poza sumami, z własną linią i kwotą; zaległości VAT i zaliczki PIT nadal wliczają się do wydatków okna 30. Należności i zakupy w walucie obcej nie wchodzą do sum w złotych i stoją obok z własną walutą. Szacunek wpłat miesiąca otwartego bierze kwoty z ostatniego zamkniętego miesiąca i jest tak oznaczony; gdy takiego miesiąca nie ma, wpłata stoi bez kwoty z powodem. Ten sam odczyt jest na ekranie „Prognoza gotówki” i na stronie `/prognoza-gotowki`. Prognoza liczy się dla podmiotu prowadzącego KPiR (JDG). Dla spółki (księgi handlowe, CIT, VAT) test potwierdza, że prognoza nie niesie składki zdrowotnej właściciela; kwoty zaliczki CIT i VAT spółki nie mają jeszcze testu i nie są potwierdzone.

Pierwsze polecenie pokazuje kody i nazwy urzędów skarbowych z oficjalnego wykazu Ministerstwa Finansów (`podatki urzady` bez `--szukaj` wypisuje całość), drugie zapisuje plik iCalendar (.ics) z terminami podmiotu za podany okres w dokumentach bieżącego roku i wypisuje jego ścieżkę, trzecie zapisuje kod QR przelewu (PNG, standard ZBP 2D) dla jednego zobowiązania kroku 6 — `--rodzaj` przyjmuje `zaliczka_pit`, `zaliczka_pit4`, `vat`, `zaliczka_cit`, `skladka_zdrowotna` albo `skladki_zus_platnika` (składki DRA za miesiąc wypłaty), a składka zdrowotna i składki DRA wymagają numeru rachunku składkowego w config.toml (`[zus] rachunek_skladkowy`), którego ZUS nie pozwala wyliczyć. To samo robi przycisk „Kod QR” w wierszu zobowiązania na ekranie Płatności (krok 6): w oknie z podglądem obrazu, na stronie z pobraniem PNG; okno i strona wołają ten sam adapter (`klienci.polecenia.zapisz_kod_qr_przelewu`), a CLI tę samą funkcję `uslugi.przelew_qr.generuj` wprost.

**Okno**
```bash
cd src
python -m eliczydlo.gui
```

Okno ma ekrany: Pulpit, Faktury sprzedaży i zakupu, Bank, Prognoza gotówki, Kontrahenci, Dokumenty, Księga (KPiR), Środki trwałe, Remanenty, Podatki, VAT i JPK, Rozliczenie miesiąca i roku, Zamknięcia, Centrum (podmioty, ustawienia firmy, kopie zapasowe, diagnostyka), a dla spółki także dziennik, obroty i salda, plan kont, sprawozdanie i CIT.

**Strona**

Ta sama logika jest dostępna przez przeglądarkę (FastAPI i HTMX, logowanie z hasłem, 2FA i kluczem dostępu). Aplikację tworzy fabryka `eliczydlo.web.aplikacja:utworz_aplikacje`:

```bash
cd src
python -m uvicorn --factory eliczydlo.web.aplikacja:utworz_aplikacje --host 127.0.0.1 --port 8000
```

Zadania sieciowe (pobieranie z KSeF, wysyłki) wykonuje osobny proces kolejki: `eliczydlo-worker`. Przykładowe jednostki systemd, fragment Caddy i skrypty instalacji są w `deploy/`. Wszystkie domeny i ścieżki w nich są przykładowe i trzeba je dostosować.

Okno, strona i CLI wołają te same funkcje, więc wynik operacji nie zależy od tego, skąd ją uruchomiono.

## Plany faktur

Faktura sprzedaży może najpierw być planem: `faktury podobna` (wzór istniejącej faktury)
albo `faktury cykliczne uruchom` (szablony). Wystawia ją dopiero zatwierdzenie: `faktury wystaw-z-planu`,
strona Faktury sprzedaży albo lista planów. Odmowy przed numerem (rachunek własny, zamknięty miesiąc,
art. 9a, otwarta próba KSeF) nie zużywają numeru, a ta sama logika działa w CLI, oknie i na stronie.
Stany, daty i odmowy: `src/eliczydlo/faktury/README.md`, sekcja „Plany faktur (kartoteka)”.

## Testy

```bash
cd src
python -m pytest -q -p no:cacheprovider
```

Bez PySide6 pliki testów okna pomijają się same. Testy uderzające w prawdziwe usługi (`ksef_test`, `rclone_test`, `siec_test`) są domyślnie wyłączone (`src/tests/POMINIETE.md`). Testy GUI wymagają `QT_QPA_PLATFORM=offscreen` na maszynie bez ekranu.

Katalogi `src/tests/golden/` i `src/tests/golden_pole/` zawierają wzorce porównywane bajt w bajt (JPK, PIT, deklaracje) na danych fikcyjnych. Zestaw biegnie w GitHub Actions przy każdym pushu na `main` (`.github/workflows/tests.yml`).

## Struktura

```
src/eliczydlo/   pakiet programu (core, uslugi, klienci, gui, web, worker, moduły domenowe)
src/tests/        testy i wzorce
src/scripts/      narzędzia deweloperskie
docs/             instrukcje instalacji, logo i zrzuty ekranu (README i strona)
strona/           strona eliczydlo.pl: jedna statyczna karta, publikowana na GitHub Pages
deploy/           pliki wdrożenia na serwer Linux
src/packaging/    instalator Windows (PyInstaller, Inno Setup)
config.toml       przykładowa konfiguracja
```

Opisy poszczególnych modułów są w plikach `README.md` w katalogach pakietu.

Strona eliczydlo.pl leży w `strona/` i nie ma własnych zrzutów: workflow `strona.yml` przy publikacji dokłada `docs/zrzuty/` jako `zrzuty/`, a `.github/sprawdz_strone.py` sprawdza ją przed publikacją (podgląd lokalny: skopiuj `strona/` i `docs/zrzuty/` jako `zrzuty/` do jednego katalogu i uruchom w nim `python3 -m http.server`).

Zrzuty w `docs/zrzuty/` odtwarzają skrypty, które same zakładają fikcyjną firmę w katalogu tymczasowym: `src/scripts/zrzuty_strony.py` (strona, bezgłowe Chromium, pliki `strona-*`) oraz `src/scripts/zrzuty_gui.py` i `src/scripts/zrzuty_gui_spolka.py` (okno, wszystkie ekrany do katalogów roboczych, z których wybrane kadry trafiają tu jako `okno-*`), a `src/scripts/zrzuty_gui_zdalne.py` okno z księgą na serwerze (serwerem jest udawane łącze testów, kadry `okno-zdalne-*`). Skrypty okna uruchamia się z `QT_QPA_PLATFORM=offscreen`; poza Windows Qt rysuje wtedy krój zastępczy zamiast Segoe UI.

## Bezpieczeństwo danych

Program pracuje na danych finansowych i osobowych. Do repozytorium nie wolno dodawać skanów, PDF, obrazów, baz, certyfikatów, tokenów ani haseł (`.gitignore` to wymusza). Wyjątkiem są ilustracje samego programu i zrzuty ekranu w `docs/zrzuty/` z danymi fikcyjnymi. Przed operacją na prawdziwej bazie zrób zrzut (`backup zrzut`). KSeF w środowisku `prod` przyjmuje faktury nieodwołalnie, dlatego domyślne środowisko to `test`.

Lukę w zabezpieczeniach zgłasza się prywatnie. Jak to zrobić i czego nie wklejać, opisuje [`SECURITY.md`](SECURITY.md).

## Zgłaszanie błędów i pomoc

- **Błąd w programie albo brakująca funkcja:** zgłoszenie na GitHubie z formularza „Błąd w programie” albo „Propozycja zmiany”. Zgłoszenia są publiczne: nie wklejaj do nich NIP-u, kwot, faktur ani innych prawdziwych danych firmy, tylko zmyślony przykład, na którym błąd też występuje.
- **Luka w zabezpieczeniach:** zgłoś ją prywatnie, nie na publicznym zgłoszeniu. Jak to zrobić i czego nie wklejać, opisuje [`SECURITY.md`](SECURITY.md).
- **Pytanie o własne podatki:** program nie udziela porad podatkowych; zwróć się do Krajowej Informacji Skarbowej albo do księgowego.
- **Chcesz pomóc w rozwoju:** jak uruchomić program i testy oraz jak przygotować zmianę, opisuje [`CONTRIBUTING.md`](CONTRIBUTING.md), a zasady pracy nad kodem [`AGENTS.md`](AGENTS.md).
- **Historia zmian:** [`CHANGELOG.md`](CHANGELOG.md).

## Licencja

MIT, pełny tekst w pliku `LICENSE`. Program wolno używać, zmieniać, rozpowszechniać i sprzedawać, także w programach zamkniętych, pod warunkiem dołączenia informacji o prawach autorskich i tekstu licencji. Program jest bez gwarancji.

**Program nie zastępuje księgowego ani doradcy podatkowego: za deklaracje, faktury i wpłaty odpowiada ten, kto je składa i wysyła, więc przed wysyłką do urzędu sprawdź wynik.**
