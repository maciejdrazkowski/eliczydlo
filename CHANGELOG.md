# Historia zmian

Plik prowadzi zmiany widoczne dla użytkownika, od wersji 0.1.0. Nowe wpisy trafiają do sekcji „Nieopublikowane” na górze, a przy wydaniu sekcja staje się numerem wersji. Sposób prowadzenia: [Keep a Changelog](https://keepachangelog.com/pl/1.1.0/), numeracja wersji: [SemVer](https://semver.org/lang/pl/). Wydania z plikami do pobrania są na stronie repozytorium w zakładce Releases.

## Nieopublikowane

### Dodano

- Składki płatnika (DRA) w wierszu poleceń: `podatki qr-przelew --rodzaj skladki_zus_platnika` zapisuje kod QR z kwotą jak na ekranie DRA, a `podatki wplata dodaj --rodzaj skladki_zus_platnika` zapisuje wpłatę tą samą drogą co `place wplata` (dekret spółki, kol. 15 JDG). Wpłata DRA z wiersza poleceń nie przyjmuje `--plik` ani `--uwagi`.
- Wpłata składek płatnika na rachunek składkowy ZUS (`place wplata --okres --data --kwota`). W spółce wpłata zamyka rozrachunek z ZUS (Wn 225 = Ma 130). W JDG wpis KPiR kol. 15 (składki płatnika pracowników) powstaje w miesiącu należności, gdy wpłaty do terminu DRA pokrywają całe należne (art. 22 ust. 6bb zdanie pierwsze ustawy o PIT). Gdy do terminu nic nie wpłacono, a wpłaty po terminie domykają całe należne, wpis powstaje w miesiącu wpłaty (art. 22 ust. 6bb zdanie drugie w zw. z art. 23 ust. 1 pkt 55a ustawy o PIT). Częściowa zapłata nie daje wpisu i wymaga decyzji właściciela. W spółce wpłata po terminie, która domyka należne, odwraca nkup tej DRA w dniu wpłaty.
- Zaległość „ZUS DRA / wpłata” w skrzynce i zaległościach: IX.02 z zatwierdzonych list minus wpłaty za okres.
- Nkup spółki za składki płatnika nieopłacone w terminie DRA (`place nkup --okres`), art. 15 ust. 4h i art. 16 ust. 1 pkt 57a ustawy o CIT, ujęcie w dniu końca miesiąca należności. Nkup i jego odwrócenie są wiązane po identyfikatorze DRA (migracja 0087, tabele `nkup_dra` i `odwrocenie_nkup`), a nie przez szukanie tekstu w opisie: ręczna zmiana opisu nie odbiera odwrócenia.
- Ręczny nkup spółki (`cit roznica dodaj --rodzaj nkup --dra RRRR-MM`) wymaga okresu DRA. Zapis tworzy wiązanie w `nkup_dra` w tej samej transakcji, więc po wpłacie domykającej DRA nkup się odwraca. Program odmawia bez wiersza, gdy: brak DRA, DRA nie ma zatwierdzonej listy płatnika, termin DRA jeszcze nie minął, składki zapłacono w terminie w całości, zapłacono częściowo do terminu, zapłacono po terminie w całości (koszt wchodzi w miesiącu wpłaty), albo za tę DRA nkup już jest; data ujęcia musi leżeć w podanym okresie obrotowym. Warunki DRA są jedną funkcją, którą wołają ręczny nkup i automat (`place nkup`), więc nie rozjeżdżają się. `--dra` przy innym rodzaju też odmawia. CLI, strona i okno (formularz w zakładce „Różnice” na ekranie „Podatek CIT”, okres z ekranu) wołają tę samą funkcję domenową `uslugi.place.dodaj_nkup_reczny` przez adapter `klienci.polecenia.dodaj_nkup_reczny`.
- Automat nkup (`place nkup`) zapisuje różnicę i wiązanie `nkup_dra` w jednej transakcji: błąd przy zapisie wiązania nie zostawia wiersza różnicy.
- Kod QR przelewu składek płatnika na rachunek składkowy ZUS z kwotą IX.02 pomniejszoną o wpłaty.
- Księgowanie zatwierdzonej listy płac (`place lista zaksieguj`): w JDG wpis KPiR kol. 14, w spółce dekret z Wn = Ma na koniec miesiąca należności. Wynagrodzenie pracownika trafia do miesiąca należności, gdy wypłata jest do 10. dnia następnego miesiąca (art. 22 ust. 6ba ustawy o PIT); zlecenie i członek zarządu trafiają w dniu dowodu (art. 22 ust. 6b): w dacie rachunku, jeśli jest wpisana na pozycji (`place lista pozycja --data-rachunku`), a bez niej w dniu zatwierdzenia listy. Lista mieszana księguje się dwoma wpisami KPiR, każdy z własnym wiązaniem. Program odmawia wypłaty pracownika po terminie (wtedy całej listy), zamkniętego miesiąca któregokolwiek wpisu oraz różnych albo częściowych dat rachunku w zleceniach; druga próba księgowania to odmowa bez duplikatu. Lista zapisuje dzień zatwierdzenia (migracja 0082), a wiązania z dwoma wpisami i datę rachunku (migracja 0083).
- Ekran „Płace > Lista płac” w oknie i na stronie: nowa lista, pozycje z datą rachunku, wydruk z usługi, zatwierdzenie i zaksięgowanie. Ekran niczego nie liczy; kwoty na ekranie są równe wydrukowi.
- Ekran „Płace > DRA i RCA płatnika” w oknie i na stronie, w torze obu ksiąg: spółka z osobami zgłoszonymi składa tu plik KEDU, odnotowanie, wpłatę składek, nkup i kod QR. Panel na Podatkach zostaje dla JDG. Spółka bez osób zgłoszonych widzi powód odmowy z usługi.
- Roczna deklaracja PIT-4R(13) dla płatnika z zatwierdzonych list płac (`place pit4r zbuduj --rok --plik`): zaliczki według miesiąca wypłaty, XML sprawdzony schematem XSD, wydruk kontrolny, termin 1 lutego po roku; `place pit4r odnotuj` zapisuje złożenie z SHA-256 pliku. Odmowa, gdy lista za rok jest robocza, brak zatwierdzonej listy albo rok jeszcze się nie skończył (art. 42 ust. 1a ustawy o PIT).
- DRA i RCA płatnika (spółki z o.o. albo JDG z pracownikami) z osobami zgłoszonymi (`zus dra-rca-kedu --okres RRRR-MM`): plik KEDU 5.7 z jedną deklaracją ZUSDRA (sumy wszystkich osób) i jednym raportem ZUSRCA na każdą parę osoba + kod tytułu, budowany z zatwierdzonych list płac za wypłaty w miesiącu. Plik sprawdza XSD przed zapisem, a sumy DRA muszą zgadzać się z blokami RCA. Program nie wysyła: import do ePpłatnika robi właściciel. Spółka wymaga `[zus] nazwa_skrocona_platnika` w config.toml (bez wpisu odmowa, bez zgadywania nazwy). JDG jest płatnikiem osobą fizyczną z `[podatnik]`; jej właściciel jest w tej samej deklaracji jako osoba za siebie, z tymi samymi składkami i zdrowotną co w `zus dra-kedu`. `zus dra-kedu` odmawia za miesiąc z osobami zgłoszonymi i wskazuje tę deklarację. Odmawia przy roboczej liście za ten miesiąc, braku zatwierdzonej listy, listach z różnymi miesiącami należności, braku stopy wypadkowej oraz za umowę z kodem tytułu, która obejmuje miesiąc należności, a nie ma pozycji na zatwierdzonej liście (odmowa nazywa osobę i umowę). Umowa bez obowiązku składek (nieodpłatne powołanie) jest pomijana bez odmowy.
- PIT-11(29) płatnika (etap E4c, migracja 0076): `place pit11-adres --osoba PESEL --miejscowosc … --kod-pocztowy 00-000 --kod-urzedu KOD` zapisuje adres zamieszkania i kod urzędu skarbowego osoby z kartoteki; `place pit11 --rok RRRR [--osoba PESEL] --katalog DIR` wystawia plik informacji na osobę z zatwierdzonych list płac, sprawdzony XSD `PIT_11(29)_Z_v4-0E` (wzór w repo, źródło i data w README schematów). Brak adresu, urzędu, wydanej już informacji albo niezgodność z XSD to odmowa bez pliku. Zgodność z wzorem obowiązującym na konkretny rok nie jest potwierdzona u źródła, bo ELI jest niedostępne z tej sieci.
- Składki społeczne z działalności według kodu tytułu ZUS (05 10, 05 12, 05 40, 05 70, 05 90): zaliczka PIT, DRA i rozliczenie składki zdrowotnej odejmują je z kartoteki ubezpieczeń, a Fundusz Pracy i Fundusz Solidarnościowy liczy się od podstawy co najmniej minimalnego wynagrodzenia. Program odmawia, gdy brakuje zadeklarowanej podstawy, okres zaczyna się w trakcie miesiąca albo okresy jednego miesiąca mają różny tytuł, podstawę lub zakres składek.
- Ręczna suma składek za pierwszy niepełny miesiąc (`podatki skladka-reczna`, okno i strona): właściciel wpisuje jedną kwotę, sumę czterech składników za miesiąc, za który program odmawia. Zaliczka PIT i karta składki zdrowotnej liczą się z tej kwoty, a DRA za ten miesiąc nie powstaje z niej i składkę rozlicza się w e-Płatniku albo PUE ZUS.
- `SECURITY.md`: prywatne zgłaszanie luk przez GitHuba, spis rzeczy do zgłoszenia, danych, których nie wklejać, wspierane wersje i opis tego, co program robi z sekretami.
- `CONTRIBUTING.md`: jak uruchomić program i testy, jak przygotować zmianę i dlaczego nazwy w kodzie są po polsku.
- Szablony zgłoszeń „Błąd w programie” i „Propozycja zmiany” z ostrzeżeniem o danych i obowiązkowym potwierdzeniem, że zgłoszenie nie zawiera prawdziwych danych. Pytania podatkowe kierowane do Krajowej Informacji Skarbowej.
- `docs/PODPIS-KODU.md`: stan podpisu instalatora, role przy podpisie kodu i polityka prywatności. Strona i README mówią wprost, że program nie zastępuje księgowego.
- Wzór opisu wydania (`.github/wzor_wydania.md`) i grupy zmian w automatycznie generowanym opisie wydania (`.github/release.yml`).
- Kod QR przelewu w standardzie ZBP 2D (`podatki qr-przelew`) dla zobowiązań kroku 6: PIT-36L, VAT i zaliczka CIT na mikrorachunek podatkowy, składka zdrowotna na rachunek składkowy ZUS z config.toml. Kwota jest ta sama, co na ekranie Płatności, a plik PNG zapisuje się w dokumentach bieżącego roku, obok potwierdzeń przelewów. Przycisk „Kod QR” przy każdym wierszu ekranu Płatności — w oknie (podgląd obrazu) i na stronie (pobranie PNG) — woła ten sam adapter (`klienci.polecenia.zapisz_kod_qr_przelewu`), a wiersz poleceń tę samą funkcję `uslugi.przelew_qr.generuj` wprost.
- Kwartalna deklaracja VAT JPK_V7K(3) dla małego podatnika (art. 99 ust. 2 i 3 ustawy o VAT): plik z ewidencją za każdy miesiąc kwartału, deklaracja kwartalna tylko w pliku za ostatni miesiąc; wybór metody w profilu podatnika; walidacja XSD, podgląd i wysyłka testowa jak dla JPK_V7M; ekran „VAT i JPK" w oknie i na stronie, polecenia `jpk v7k` i `jpk wyslij-v7k`.
- Informacja podsumowująca VAT-UE i korekta VAT-UEK z rejestru sprzedaży (art. 100 i 101 ustawy o VAT): Grupa1 WDT i Grupa3 usługi art. 28b, wyłącznie przy nabywcy z numerem VAT UE z innego państwa UE; kwoty w pełnych złotych, zaokrąglane raz na sumie kontrahenta; plik XML sprawdzany schematami VAT-UE(5) v2-0E i VAT-UEK(5) v2-1E przed zapisem. Korekta liczy różnicę względem ostatnio złożonej informacji (BYŁO z odnotowanego złożenia, JEST z rejestru) za okres transakcji pierwotnej; odnotowanie złożenia wiąże wpis rejestru złożeń ze skrótem pliku, a obcy skrót jest odmową. Pozycja zaokrąglona do zera wypada z informacji z ostrzeżeniem, a ujemna suma kontrahenta i nabywca z polskim numerem VAT UE to odmowy. Program generuje plik i wydruk kontrolny, nie wysyła: formularz składa się w e-formularzu MF albo w e-Urzędzie Skarbowym. Termin w terminarzu i Skrzynce pracy: 25. dzień miesiąca następnego (art. 100 ust. 3), przesunięty na dzień roboczy. Polecenia `vat-ue generuj|zloz|lista|posrednik`, ekran „VAT-UE" w oknie i na stronie — wszystko woła tę samą usługę `uslugi.vat_ue`.

- Oś progów i terminów do końca roku (`podatki os-progi --rok RRRR`): próg skali, limit składki zdrowotnej, danina solidarnościowa i limit zwolnienia z VAT z zużyciem, zapasem i prognozą końca roku. Dochód z księgi ma zastrzeżenie „dolne oszacowanie”. Ta sama funkcja w oknie (Podatki, sekcja „Oś progów”) i na stronie (karta „Progi i terminy”). Brak zbiegu tytułów do ubezpieczeń odmawia tylko pozycji dochodowych (skala, danina); VAT i terminy liczą się dalej.
- Kartoteka płacowa płatnika: osoby zgłaszane przez płatnika (umowa o pracę, zlecenie, powołanie), ich umowy i stopa wypadkowa płatnika. Ekran „Osoby i umowy” w oknie i na stronie (dla jednoosobowej działalności i spółki). Polecenia w wierszu poleceń: `place umowa dodaj|lista|skoryguj|zakoncz` i `place stopa-wypadkowa dodaj|lista|skoryguj|zakoncz`. Korekta i zakończenie są odmową, gdy dotykają okresu rozliczonego w DRA (program nie przerabia złożonej deklaracji). Pracownik może być jednocześnie członkiem zarządu z wynagrodzeniem; program odmawia tylko nakładania umowy o pracę i zlecenia tej samej osoby u tego płatnika. Zlecenie przyjmuje oświadczenie o studiowaniu do 26 lat (zakres: zdrowotne). Zbieg z etatem jest odmową, bo wyłączenie zależy od miesięcznych kwot. Program odmawia też kodu tytułu niezgodnego z rodzajem umowy, powołania w jednoosobowej działalności i stopy bez źródła. PESEL na ekranie i na stronie jest zamaskowany.
- Zaliczka PIT-4 płatnika miesięcznie: termin 20. dnia miesiąca następującego po wypłacie (art. 38 ust. 1 i art. 42 ust. 1 ustawy o PIT) z sumy zaliczek zatwierdzonej listy płac, w terminarzu, skrzynce i zaległościach (wpłata na rodzaj `zaliczka_pit4`), kod QR na mikrorachunek z symbolem PIT-4R.
- Obowiązek płatnika składek w terminarzu: pozycja „ZUS DRA i RCA” pojawia się w skrzynce i zaległościach spółki tylko za miesiące, w których kartoteka płacowa ma kogoś do zgłoszenia — spółka bez osób zgłoszonych żadnej deklaracji nie składa (art. 4 pkt 2 i art. 46 ustawy o systemie ubezpieczeń społecznych). Termin zależy od formy prawnej, nie od rodzaju księgi: do 15. dnia następnego miesiąca dla osoby prawnej (art. 47 ust. 1 pkt 3), do 20. dla pozostałych (pkt 4), z przesunięciem na dzień roboczy. `zus dra-kedu` odmawia za miesiąc, w którym istnieją umowy z kodem tytułu, bo deklaracja właściciela nie opisuje obowiązków wobec nich; wcześniejszy plik dostaje nazwę `….nieaktualny`.
- Listy płac płatnika — obliczenie i zapis (migracja 0074): `place lista utworz` (miesiąc należności, data wypłaty), `place lista pozycja` (liczy kwoty umowy z kartoteki), `place lista zatwierdz`, `place lista wydruk` oraz odczyty `place lista spis` i `place lista pozycje`. Składki społeczne dzielą się między ubezpieczonego i płatnika według art. 16 u.s.u.s., składka zdrowotna liczy się od przychodu pomniejszonego o składki społeczne, KUP z rejestru reguł (250/300 zł, zlecenie 20% od przychodu po składkach), a zaliczka PIT pomniejsza się o 1/12 kwoty zmniejszającej przy oświadczeniu PIT-2 i nigdy nie wychodzi ujemna. Fundusz Pracy z Funduszem Solidarnościowym nalicza się od podstawy co najmniej minimalnego wynagrodzenia (jedną kwotą sumy stóp), składka FGŚP — od każdej podstawy emerytalno-rentowej według stawki z ustawy budżetowej (na rok bez ustawy program odmawia). Zatwierdzenie wpisuje kod tytułu z umowy w chwili zatwierdzenia i zamyka listę: druga zatwierdzka, edycja zatwierdzonej listy i pozycje przy złożonej DRA za miesiąc wypłaty są odmową, a kwoty w bazie i na wydruku są zawsze identyczne. Odmowy przed zapisem: oświadczenie o nieobecnościach inne niż „brak" (RSA poza zakresem), umowa nieobejmująca całego miesiąca należności, zlecenie z należnością do 200 zł (ryczałt 12%), brak stopy wypadkowej płatnika, brak reguły na rok, przychody ponad próg skali i podstawa ponad 30-krotność — obie z kwotą narastającą w komunikacie.

### Naprawiono

- Wyliczenia i Zamknięcie miesiąca JDG (kroki 4 i 7): odmowa PIT-36L (np. właściciel bez okresu ubezpieczenia od stycznia) nie przerywa ekranu. Karta PIT i składki zdrowotnej pokazuje myślnik z powodem, VAT liczy się dalej, a razem jest „—”. Kod QR pozycji bez kwoty podaje powód tej pozycji, a nie zgadywany tekst o stawkach profilu.
- Płatności miesiąca JDG: odmowa wyliczenia PIT-36L (np. właściciel bez okresu ubezpieczenia od stycznia) odmawia tylko PIT-36L i składki zdrowotnej, z powodem w nazwie pozycji. Składki płatnika DRA, zaliczka PIT-4 i VAT dostają swoje kwoty, a ich kody QR działają. Kwoty pozycji, które się liczą, nie zmieniają się.
- VAT i JPK: podatnik ze statusem zwolnionym albo niezarejestrowanym widzi „VAT nie dotyczy” z kwotą 0 zamiast komunikatu o braku profilu. Tytuł przelewu i kod QR VAT miesięcznego mają symbol JPK-V7M zamiast VAT-7.
- Danina solidarnościowa na osi progów dla formy liniowej odejmuje składkę zdrowotną zapłaconą w roku (art. 30h ust. 2 pkt 1 ustawy o PIT), tak jak zeznanie roczne.
- Oś progów: bieżący, częściowo wpisany miesiąc VAT dolicza brakujące tempo do prognozy (wcześniej liczył się jako pełny), a rok zakończony pokazuje zużycie bez prognozy i bez miesiąca przekroczenia.
- DRA: miesiąc poprzedzający ze stratą nie blokuje już deklaracji. W bloku XI dochód wynosi 0,00 zł, podstawa wymiaru to minimalne wynagrodzenie, a składka jest minimalna, zgodnie z FAQ ZUS.
- Danina solidarnościowa: wydruk nazywa wprost, czego nie liczy: straty z art. 9, IP Box, dochód ze skali z innych źródeł niż działalność (w tym z umowy o pracę) i składki społeczne z działalności. Wyjaśnia też, że składka zdrowotna na skali nie jest odliczana zgodnie z ustawą (art. 30c ust. 2 pkt 2 lit. a obejmuje tylko działalność liniową). Dotychczasowe zdanie o składkach społecznych z błędnym ustępem art. 30h ust. 3 zostało usunięte. Kwoty nie zmieniają się. Od daniny za rok 2027 straty pomniejszają podstawę, a IP Box do niej wchodzi (Dz.U. 2026 poz. 1585). Program nie ewidencjonuje strat ani IP Box.
- Profile ubezpieczeniowe (okno i strona): osoba z rolą „pracownik" widnieje teraz jako „Osoba zgłaszana przez płatnika". Ta sama rola kryje pracownika, zleceniobiorcę i członka zarządu z powołaniem — rodzaj stosunku pokazuje umowa w „Osobach i umowach", nie rola. Kwoty i liczby nie zmieniają się.

### Zmieniono

- Członek zarządu z wynagrodzeniem (powołanie) ma KUP 250 zł miesięcznie z art. 22 ust. 9 pkt 5 ustawy o PIT; program odmawia dla niego KUP 300 zł (dojazd, tylko pracownik) i KUP „brak”, bo koszty wynikają z ustawy. Zaliczka liczy się z art. 41 ust. 1 w PIT-4R wierszu 3 razem ze zleceniami.
- README i strona: wysyłka JPK_V7M do bramki działa tylko na środowisku testowym, plik do urzędu wysyła się ręcznie.

## 0.1.0

Pierwsze wydanie: program księgowy dla jednoosobowej działalności gospodarczej i spółki z o.o., z jedną logiką dla okna na Windows, strony w przeglądarce i wiersza poleceń.

### Jednoosobowa działalność (KPiR)

- Księga przychodów i rozchodów, remanenty, środki trwałe i wyposażenie, zamknięcie roku.
- Wyliczenia PIT (liniowy i skala), składka zdrowotna, zaliczki narastająco, informacje od płatników (PIT-11), zestawienie PIT-37 i zeznanie PIT-36L w XML.
- Rejestr VAT sprzedaży i zakupu. JPK_V7M, JPK_PKPiR i JPK_ST są sprawdzane schematem XSD przed wysyłką. Wysyłka do bramki JPK działa tylko na środowisku testowym, plik do urzędu wysyła się ręcznie.
- Plik KEDU z deklaracją ZUS DRA zawierającą tylko składkę zdrowotną (kod tytułu ubezpieczenia 05 10). Zaliczka PIT i DRA są liczone tylko przy zbiegu tytułów do ubezpieczeń: inny kod albo brak okresu ubezpieczenia w miesiącu kończy się odmową z komunikatem, co uzupełnić, a nie składkami społecznymi policzonymi jako zero.

### Spółka z o.o. (księgi handlowe)

- Plan kont i dziennik księgowań, dekretacja faktur, rozrachunki, amortyzacja, bilans otwarcia.
- Zamknięcie okresu, sprawozdanie finansowe, polityka rachunkowości.
- CIT: dochód podatkowy z wyniku bilansowego, zaliczki i dane do CIT-8.

### Faktury i KSeF

- Faktury sprzedaży w schemacie FA(3), wysyłka do KSeF, faktury korygujące i pobieranie faktur zakupu.
- Sprawdzenie NIP kontrahenta na białej liście podatników VAT.
- KSeF domyślnie w środowisku testowym. Przed wysyłką program pokazuje kontrahenta, kwotę brutto i środowisko, bo wysłanej faktury nie da się cofnąć.
- Przerwaną wysyłkę faktury da się rozstrzygnąć: program pyta KSeF o stan próby i nie wystawia faktury drugi raz.

### Wspólne

- Import wyciągów bankowych (MT940, CSV) i dopasowanie płatności do dokumentów.
- Rejestr dokumentów, umów i polis z terminami oraz skrzynka pracy z terminami i sprawami do decyzji.
- Kontrola miesiąca i rozliczenie miesiąca w siedmiu krokach.
- Kopie zapasowe bazy z szyfrowaniem po stronie klienta (rclone, remote typu `crypt`) oraz lokalne zrzuty bazy.
- Rejestr podmiotów: jedna instalacja obsługuje kilka firm, każda z własną bazą.
- Okno na Windows (PySide6), strona w przeglądarce (FastAPI i HTMX, logowanie hasłem, drugim składnikiem i kluczem dostępu) oraz wiersz poleceń. Zadania sieciowe wykonuje osobny proces kolejki, którego połączenia przechodzą przez proxy z listą dozwolonych domen.

### Okno z księgą na serwerze

- Okno na Windows może pracować z księgą na własnym serwerze: czyta kopię księgi pobieraną przez ssh kluczem ograniczonym do jednego polecenia (`eliczydlo zdalnie`), każdy zapis wykonuje serwer, a wysyłka do urzędu następuje dopiero po potwierdzeniu w oknie.
- Bez połączenia okno wstaje z ostatniej zapisanej kopii i pracuje tylko do odczytu.
- Pliki wytworzone na serwerze (JPK z UPO, wydruki, PDF faktury, sprawozdanie) okno pobiera i otwiera. Polecenie bez odpowiedzi w kreatorze faktury kończy się sprawdzeniem stanu polecenia, a nie ponowieniem wystawienia.

### Instalacja

- Instalator Windows `.exe` dla zwykłego użytkownika: bez Pythona i bez uprawnień administratora. Konfiguracja i dane leżą w katalogu użytkownika i zostają przy aktualizacji oraz odinstalowaniu. Przy pierwszym uruchomieniu okno pozwala założyć podmiot albo wskazać istniejący plik konfiguracji. Instrukcja: `docs/INSTALACJA-WINDOWS.md`.
- Instalacja na własnym serwerze od czystej maszyny (Debian 13 albo Ubuntu 24.04) do odinstalowania: usługi systemd, Caddy z certyfikatem HTTPS, konto z drugim składnikiem, kopie zapasowe i pobieranie faktur z KSeF według harmonogramu. Instrukcja: `docs/INSTALACJA-SERWERA.md`.
- Instalacja ze źródeł: Python 3.14 i zależności przypięte w plikach `src/requirements*.lock`.

### Bezpieczeństwo danych

- Hasło do certyfikatu KSeF w pliku `.p12` szyfrowane kluczem konta Windows (DPAPI); na serwerze sekrety są poświadczeniami systemd. Klucz prywatny nie jest zamieniany na tekst.
- Program nie wysyła autorom żadnych danych: nie ma telemetrii ani sprawdzania aktualizacji.

### Strona i dokumentacja

- Strona eliczydlo.pl w katalogu `strona/`, publikowana z repozytorium. README ze zrzutami ekranu okna i strony, odtwarzanymi skryptami na fikcyjnych firmach.
