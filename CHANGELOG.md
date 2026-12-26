# Historia zmian

Plik prowadzi zmiany widoczne dla użytkownika, od wersji 0.1.0. Nowe wpisy trafiają do sekcji „Nieopublikowane” na górze, a przy wydaniu sekcja staje się numerem wersji. Sposób prowadzenia: [Keep a Changelog](https://keepachangelog.com/pl/1.1.0/), numeracja wersji: [SemVer](https://semver.org/lang/pl/). Wydania z plikami do pobrania są na stronie repozytorium w zakładce Releases.

## Nieopublikowane

### Nowe

- Spółka: konto 250 „Pożyczki udzielone krótkoterminowe” w planie kont. Pożyczka ze spłatą w ciągu 12 miesięcy jest w bilansie w krótkoterminowych aktywach finansowych (B.III.A), a nie w środkach pieniężnych (B.III.A.1) ani w należnościach (B.II). Na analityce konta, np. `250.01`, otwiera się rozrachunek z pożyczkobiorcą.

### Wymaga działania przy aktualizacji

- Spółka z własnym kontem 250 bez wskazanej pozycji w sprawozdaniu: program nadal go nie przejmuje i przed sprawozdaniem prosi o wskazanie (`ksiegi konto sprawozdanie --numer 250 --jak KONTO`). Pożyczki krótkoterminowe z własnych kont, wskazane dotąd jak 100, wskaż jak 250. Migracja 0487 dopisuje konto 250 tylko tam, gdzie go nie ma.

## 0.2.1 (2026-12-23)

### Najważniejsze zmiany

- Samochód osobowy w spółce: brakujące koszty ponad limit dopisuje się jednym zatwierdzeniem po podglądzie, a przed ręcznym wpisem, który mógłby policzyć ten sam limit drugi raz, program pyta. Wpis zrobiony, zanim był odpis, pokazuje w ostrzeżeniu.
- Robocza lista płac: po zmianie danych pozycje przelicza się po podglądzie jednym zatwierdzeniem, bez usuwania i dodawania. Pozycje, których program nie może odtworzyć, wymienia z powodem i wskazówką.
- Pozycja faktury w wierszu poleceń ma czytelny zapis `klucz=wartość`.
- Baza danych nie zmienia budowy: wydanie nie ma nowych migracji wobec 0.2.0. Przy pracy z serwerem okno i serwer aktualizuje się razem, jak przy każdym wydaniu.

### Wymaga działania przy aktualizacji

- Polecenia `faktury wystaw`, `faktury zaliczka`, `faktury rozliczenie` i `faktury cykliczne dodaj`: długi zapis pozycji z dwukropkami (6, 7 i 10 członów) już nie działa. Gdy wpis wygląda jak dawny zapis, program odmawia i podaje tę samą pozycję w nowym zapisie. Skrypty z takim zapisem trzeba poprawić. Jeżeli któraś wartość zawiera cudzysłów, apostrof, `$`, odwrócony apostrof, `\`, `%` albo `!`, podpowiedź jest zapisana dla bash, a w PowerShellu i cmd cytowanie trzeba poprawić ręcznie. Krótki zapis z pięcioma członami działa jak dotąd.
- Spółka z samochodem osobowym: ręczny koszt niepodatkowy (nkup, bez DRA) bez numeru dekretu jest odrzucany w okresie obrotowym, w którym jest odpis samochodu osobowego, dopóki nie odpowiesz, czym jest. Przy koszcie ponad limit podaj numer dekretu odpisu (`--dekret`). Przy innym koszcie dodaj `--inny-koszt-niz-limit-samochodu`, a w oknie i na stronie zaznacz „To inny koszt niż limit odpisu samochodu”. Obu odpowiedzi naraz podać nie można. Popraw skrypty z `cit roznica dodaj --rodzaj nkup`.
- Spółka z samochodem osobowym: sprawdź ręczne koszty niepodatkowe bez numeru dekretu poleceniem `cit roznica lista --okres ID` albo w ewidencji różnic. Lista nie pokazuje numeru dekretu, więc rozpoznasz je po opisie; numery takich wierszy podaje też ostrzeżenie po odpisie i podgląd naprawy limitu. Jeżeli ręczny wpis to ta sama nadwyżka ponad limit, którą program ujął z odpisu albo którą ma dopisać naprawa, usuń go (`cit roznica usun --id NUMER`), bo inaczej kwota liczy się dwa razy. Jeżeli to inny koszt, usuń go i wpisz ponownie z potwierdzeniem, że to inny koszt; do tego czasu program będzie go wymieniał w ostrzeżeniach. W zamkniętym okresie program wpisu nie usunie. Gdy CIT-8 za ten rok jest złożony, a kwota była policzona podwójnie, złóż korektę.

### Nowe

- Prawo do odliczenia importu usług: datę zapłaty faktury z importu usług można dopisać albo zmienić po zapisie poleceniem `rejestr-vat import-uslug-odliczenie --faktura ID --odliczenie PRAWO --data-zaplaty RRRR-MM-DD`, w oknie „Prawo do odliczenia importu usług” (pole „Data zapłaty całości (metoda kasowa)”) i na stronie faktur zakupu. Inna data zastępuje zapisaną, a stara zostaje w dzienniku. Data, która przesuwa dzień obowiązku podatkowego, jest odrzucana i nic nie zostaje zapisane.
- Pozycja faktury w wierszu poleceń w zapisie `klucz=wartość`: `--pozycja "nazwa='Audyt strony, etap 1' ilosc=1 jm=usł. cena=5200,00 vat=23"`. Nazwa może zawierać dwukropek. Dodatkowe klucze to `zalacznik15`, `rodzaj` oraz razem `oss-rodzaj`, `oss-stawka` i `oss-zrodlo`. Nieznany, powtórzony albo brakujący klucz to odmowa z jego nazwą. Faktury cykliczne nadal nie przyjmują oznaczenia OSS.
- Samochód osobowy w spółce: `ksiegi amortyzacja limit-samochodu --srodek N` pokazuje, które koszty ponad limit trzeba dopisać albo poprawić, i nic nie zapisuje. To samo polecenie z `--zatwierdz KOD` zapisuje wszystkie kroki naraz. W oknie służy do tego przycisk „Napraw limit samochodu…”, na stronie sekcja „Napraw limit samochodu” na karcie składnika. Naprawa wymaga wpisanego napędu. Nie zmienia okresów zamkniętych, miesięcy z wpisem o innym tytule na dekrecie odpisu ani ręcznych wpisów bez numeru dekretu. Gdy stan zmienił się od podglądu, program odmawia i nic nie zapisuje.
- Robocza lista płac: `place lista przelicz --lista N` pokazuje kwoty przed i po przeliczeniu, pozycje bez zmian oraz pozycje poza planem z drogą ręczną, i nic nie zapisuje. Z `--zatwierdz KOD` zapisuje dokładnie ten podgląd. Przeliczone pozycje dostają nowe numery, pozycje poza planem zostają bez zmian, a lista nadal jest robocza. Gdy stan zmienił się od podglądu, program odmawia. W oknie służy do tego przycisk „Przelicz listę…”, na stronie sekcja „Przelicz listę”. W oknie pracującym z serwerem także podgląd wymaga połączenia.
- Ostrzeżenie o ręcznym koszcie samochodu: po odpisie, który dopisał koszt ponad limit, program wymienia ręczne koszty niepodatkowe bez numeru dekretu z tego okresu obrotowego, z numerem wiersza, datą, kwotą i opisem (najwyżej pięć najnowszych, resztę podaje liczbą). Takie wpisy pokazuje też podgląd naprawy limitu i komunikat po zapisaniu napędu, gdy w ich okresie są odpisy do poprawienia. Program sam ich nie usuwa. Wpisy potwierdzone jako inny koszt nie są wymieniane.

### Zmienione

- VAT, nabycia z UE na metodzie kasowej: gdy druga stawka dokumentu ma datę zapłaty, a pierwsza jej nie ma, odmowa podaje polecenie `rejestr-vat nabycie-odliczenie` z `--data-zaplaty` dla pierwszej stawki, bo data idzie na cały dokument. Data zapłaty późniejsza niż dziś jest odrzucana także przy `kpir zaksieguj zakup-zagraniczny --data-zaplaty`.
- VAT, zakupy na metodzie kasowej w zamkniętym okresie: ostrzeżenie mówi, za które okresy JPK jest już złożony albo wysłany, a przy rozliczeniu kwartalnym wskazuje też deklarację w pliku za ostatni miesiąc kwartału, z poleceniem `jpk v7k --okres` (i `jpk wyslij-v7k --okres`, gdy program wysyła sam). Przy korekcie zakupu, która zmniejsza odliczenie, komunikat wyjaśnia, że liczy się ona nie wcześniej niż w okresie jej otrzymania.
- KSeF, zakupy bez czytelnego pliku XML: zamknięcie okresu i bramka miesiąca wymieniają takie zakupy z opisem „bez czytelnego pliku XML” i nie zamykają okresu, w którym mogą leżeć. Odmowa podaje drogę: przywrócić plik i zadekretować, a gdy kopii nie ma, `ksiegi dekret zakup --odliczenie brak` albo `ksef pomin`.
- KPiR, korekta kosztu VAT po dopisaniu zapłaty: na metodzie kasowej korekta idzie w miesiąc zapłaty, gdy jest późniejszy niż miesiąc kosztu, bo przyczyną jest dokument zapłaty, a nie błąd. Zamknięty miesiąc korekty odmawia i nic nie zapisuje.
- CIT i JPK_KR_PD: plik JPK_KR_PD za okres z wpisem ewidencji różnic bez odpowiedzi się nie generuje, a odmowa podaje miejsce odpowiedzi: okno „Podatek CIT”, zakładka „Różnice”, przycisk „Uzupełnij odpowiedź…”, na stronie sekcja „Odpowiedź na wpis sprzed rozróżnienia” albo polecenie `cit roznica uzupelnij --id ID`.
- Bank, MPP: odmowa przy fakturze bez kwoty w złotych nazywa przyczynę, czyli brak czytelnego pliku XML zakupu albo brak kursu, a nie jedno ogólne zdanie o kursie.
- Płatności miesiąca: gdy kod QR przelewu nie może powstać, tabela podaje powód, np. brak `[zus] rachunek_skladkowy` w config.toml.
- DRA i RCA płatnika: zasiłek płatnika przypisany do wcześniejszej złożonej DRA, która nie ma go w pliku albo nie ma pliku, pokazuje się w wykazie nieobecności z uwagą, ale do bieżącej DRA nie wchodzi. Zasiłek bez pozycji na liście zostaje na wykazie w każdej kolejnej DRA, aż dostanie pozycję albo zostanie usunięty.
- Płace i ZUS: `place zasilek-zus` i `place lista zatwierdz` wypisują `UWAGA:`, gdy nie udało się oznaczyć pliku DRA jako nieaktualnego albo zmienić jego nazwy; zapis wtedy się udaje.
- VAT spółki z o.o.: rady o braku metody JPK, nieustalonym statusie i utracie zwolnienia wskazują kartotekę statusu VAT spółki, bo spółka nie ma profilu podatkowego. Przy wpisie bez odpowiedzi rada podaje `vat-spolki popraw`, a przy pustej kartotece `vat-spolki ustal`, z datą i statusem, które wpisuje właściciel.
- Samochód osobowy w spółce: po podaniu albo zmianie napędu program wymienia miesiące, w których w ewidencji różnic brakuje kosztu ponad limit albo jego kwota jest inna niż powinna, z numerami wierszy i sposobami naprawy. Dekret odpisu samochodu przyjmuje jeden koszt niepodatkowy (nkup). Etykiety podają art. 16 ust. 1 pkt 4 ustawy o CIT zamiast przepisu z ustawy o PIT.
- Start programu: bez `config.toml` okno „Brak ustawień programu” podaje dwie drogi: „Wskaż istniejący config.toml…” albo „Załóż nowy podmiot…”. Błędny plik daje ekran „Błąd w config.toml” z krokami: poprawić plik i nie ruszać bazy.
- Historia: operacje, encje i źródła w oknie i na stronie mają polskie nazwy, np. „Zamknięcie miesiąca” i „wiersz poleceń”, a pola stanu przed i po zmianie są wypisane jako „nazwa: wartość”. Dopisanie daty zapłaty faktury zakupu ma nazwę „Ustawiono datę zapłaty faktury zakupu”.
- Profile podatkowe i wniosek o certyfikat KSeF: statusy VAT i częstotliwość JPK są po polsku, a wybór typu certyfikatu pokazuje etykiety „Authentication (certyfikat do logowania)” i „Offline (podpis KOD II przy fakturach offline24)”.
- Sprawozdanie: wczytuje się przy każdym wejściu, a gdy nie może powstać, napis nad tabelami mówi dlaczego; obok są przyciski „Odśwież” i „Eksportuj”. Stopka pulpitu i pigułka kopii pokazują czas polski.
- KPiR: pusty ekran wskazuje przycisk „Zaksięguj przychód…”, który księguje przychód bez faktury.
- Ewidencja różnic CIT: tabela ma kolumny „Nr” i „Brakuje”, a `cit roznica lista --okres` przy wpisie bez kompletu danych pisze „brakuje: …”.
- Strzałki w polach liczb i dat oraz w listach są czytelniejsze.
- Tabele: szerokości kolumn dopasowują się do okna, a ucięta komórka ma podpowiedź z pełnym tekstem.
- Pola z przykładem w tekście, np. przy DRA, korektach VAT, OSS, remanencie i skrzynce, mają krótki podpis, a pełna reguła jest w podpowiedzi.
- Terminarz: tytuł okresu w pliku ICS stoi w cudzysłowie, a UID wpisów zostaje bez zmian, więc ponowny eksport aktualizuje te same wpisy.
- Baner nieustalonego statusu VAT firmy i spółki podaje, co uzupełnić: w spółce kartotekę statusu VAT, w firmie profil albo pozycje Skrzynki pracy.
- CIT: w okresie obrotowym z odpisem samochodu osobowego ręczny koszt niepodatkowy bez numeru dekretu wymaga numeru dekretu odpisu albo potwierdzenia, że to inny koszt. Numer dekretu, który nie jest odpisem samochodu osobowego, jest odrzucany. Wpis z podstawą prawną limitu odpisu bez numeru dekretu też jest odrzucany. Koszty z DRA, leasingu i używania samochodu działają jak dotąd.
- Lista płac: gdy robocza lista nie daje się zatwierdzić, bo dane pozycji się zmieniły, komunikat wskazuje najpierw przeliczenie listy, a usunięcie i ponowne dodanie pozycji dopiero wtedy, gdy przeliczenie nie wystarczy.
- Pełna lista zmian 0.2.0 jest ułożona od nowa: najważniejsze i wymagające działania na górze, reszta według obszarów, poprawki wersji pośrednich na końcu.

### Naprawione

- Konfiguracja: brak `[sciezki] baza_danych` albo `[firma] nip` zatrzymuje start z nazwą klucza i pliku; wcześniej ekran pokazywał to jak awarię bazy.
- Propozycje reguł zakupu: błędny `[kpir] prog_reguly_zakupu` w config.toml nie zatrzymuje okna faktur zakupu, a nagłówek propozycji, `kpir reguly-zakupu lista` i potwierdzenie księgowania podają powód wyłączenia.
- Menu boczne: pozycja, której nazwa się nie mieści, ma podpowiedź z pełną nazwą, a menu przewija się do otwartego ekranu, także gdy otwarto go przyciskiem z innego ekranu.
- Skrzynka pracy: zdanie o liczbie pozycji odmienia się po polsku („22 pozycje czekają”, „25 pozycji czeka”), waga pokazuje się jako „Wysoka”, „Średnia” albo „Niska” zgodnie z rodzajem słowa „waga”, a nazwa okresu w zdaniach stoi w cudzysłowie.
- Bank: liczba pozycji do przejrzenia i liczba propozycji odmieniają się po polsku („22 pozycje czekają”, „2 propozycje czekają”).
- Samochód osobowy w spółce: koszt ponad limit można było bez żadnego komunikatu wpisać drugi raz ręcznie, bez numeru dekretu. Teraz program przed takim wpisem pyta, a o dawnych ręcznych wpisach ostrzega.

## 0.2.0 (2026-12-23)

### Najważniejsze zmiany

- Płace i ZUS: kartoteka osób i umów, listy płac z zasiłkami, DRA i RCA płatnika w KEDU 5.7, zgłoszenia ZUS oraz PIT-4R, PIT-11 i PIT-8AR.
- Zeznania w XML: PIT-36 na skali z ulgami i rozliczeniem wspólnym, PIT-28 dla ryczałtu i CIT-8, obok PIT-36L.
- Ryczałt od przychodów ewidencjonowanych: przychody, zaliczki, zaległości i zeznanie PIT-28.
- VAT: JPK_V7K dla małego podatnika, VAT-UE, metoda kasowa, WDT i eksport, OSS i IOSS.
- Losy firmy: zakończenie i zawieszenie działalności, przekształcenie w spółkę i likwidacja spółki.
- Spółka z o.o.: status VAT z pilnowaniem limitu, e-Sprawozdanie XML, a dziennik, plan kont i okresy obrotowe także w oknie i na stronie.
- Faktury i KSeF: offline24, korekty zaliczek i rozliczeń, faktury cykliczne, VAT RR, identyfikator zbiorczy i ponowienie wysyłki.
- Bank: import wyciągów w oknie, rozdzielanie wpłat na kilka faktur, podzielona płatność (MPP) i lista „Do zapłaty” z gotowym tytułem przelewu.
- Terminy: zaległości z odsetkami, ostrzeżenia o limitach, korespondencja z urzędem z terminami w Skrzynce pracy.
- Linux: instalacja z paczki wydania. Sprawdzenie nowej wersji i kopia bazy przed aktualizacją.
- Przed przejściem z 0.1.0 zrób kopię bazy i przeczytaj listę poniżej: część zapisów trzeba uzupełnić albo sprawdzić.

### Wymaga działania przy aktualizacji

- **Kopia bazy i config.** Przed aktualizacją zrób kopię w starym programie. W PowerShell na Windows: `& "$env:LOCALAPPDATA\Programs\eLiczydło\eliczydlo.exe" backup zrzut`. Ze źródeł: `python -m eliczydlo --config <config.toml> backup zrzut`, w środowisku wersji 0.1.0. Skopiuj też `config.toml`. Nowa wersja może migrować bazę przy starcie (`[baza] migracja_przy_starcie`), więc kopia musi być gotowa przed pierwszym uruchomieniem; to jedyny powrót do 0.1.0. Polecenie `aktualizacja kopia` działa dopiero od 0.2.0.
- **Sekrety.** Stary wspólny katalog sekretów nie jest już czytany. Przed aktualizacją przenieś `*.wniosek.pem` do `{[sekrety] katalog}/{NIP}/`. Dla tego pliku program ścieżek nie poda, więc przenieś go przed aktualizacją. Pozostałe pliki (`ksef-*.p12`, `ksef-offline-*.p12`, `secrets.toml`, `klucz-gus.txt`) przenieś po aktualizacji: program odmawia i podaje obie ścieżki.
- **Kopia w chmurze.** Wysyłka odmawia, gdy żaden cel nie jest aktywny (0.1.0 pomijała nieaktywny cel bez błędu), gdy aktywny cel nie szyfruje albo jego ścieżka nie zaczyna się od `rclone_remote_crypt`. Sprawdź cele w `config.toml`. Domyślny cel ze wzorca przechodzi bez zmian.
- **Serwer i bramka JPK.** Po aktualizacji dopisz w `config.toml` klucz `[jpk] srodowisko_domyslne = "test"` albo `"prod"`. Bez niego wysyłka JPK odmawia. Z 0.1.0 zmień też adresy `[jpk.bramka]` na te z szablonu: `base_url_test = "https://test-e-dokumenty.mf.gov.pl"` i `base_url_prod = "https://e-dokumenty.mf.gov.pl"`, bez `/api` na końcu. Przy starych adresach program odmawia wysyłki i podaje nowe, ale sam ich nie zmieni. Wersja 0.1.0 nie miała klucza `[jpk] srodowisko_domyslne`: środowisko JPK brała z `[ksef]`, więc po przejściu KSeF na produkcję JPK też szło na produkcję. Środowisko JPK wybierasz teraz osobno.
- **Wysyłka JPK bez tokenu e-US.** Wersja 0.1.0 wysyłała JPK tokenem e-US. Nowa wersja tego trybu nie ma. Wysyłka JDG idzie na dane autoryzujące osoby fizycznej: NIP z `[firma]`, imię, nazwisko i datę urodzenia z `[podatnik]` oraz `[jpk] kwota_przychodu_RRRR`. Kwota to przychód z zeznania PIT za rok o dwa lata wcześniejszy niż rok wysyłki, np. `kwota_przychodu_2025` w 2027 r., zapisany w cudzysłowie. Brak kwoty to odmowa z nazwą klucza. Dla spółki z o.o. program odmawia tego trybu; bramka wymaga pliku podpisanego podpisem kwalifikowanym albo pieczęcią elektroniczną spółki.
- **Nazwa skrócona płatnika.** Każda DRA, także właściciela bez pracowników, wymaga `[zus] nazwa_skrocona_platnika` w `config.toml`: nazwy z ePłatnika, do 31 znaków. Bez niej program odmawia.
- **Spółka z o.o.: osoba odpowiedzialna i samochody.** Przed pierwszym księgowaniem wskaż osobę odpowiedzialną za księgi: `ksiegi osoba ustal --nazwa NAZWA --od RRRR-MM-DD`. Dekret bez osoby obowiązującej w dniu księgowania program odmawia. Każdemu samochodowi osobowemu z 0.1.0 wpisz napęd poleceniem `ksiegi amortyzacja samochod --srodek N --naped spalinowy|elektryczny|wodorowy`, a przy napędzie spalinowym także `--emisja-co2 G`. Bez tego program odmawia odpisu, także poniżej limitu.
- **Faktury offline z 0.1.0.** Nie mają zapisanego środowiska KSeF, więc dosyłka je pomija. Wpisz je przed dosyłką: `ksef srodowisko-offline --faktura-id ID --srodowisko test|prod`, w oknie albo na stronie.
- **Zakupy z KSeF w walucie obcej.** 0.1.0 zapisywała ich kwoty w KPiR i rejestrze VAT tak, jakby były w złotych. Program nie przelicza dawnych wpisów, sprawdź je ręcznie.
- **Zapłaty walutowe.** Częściowe zapłaty w złotych za faktury walutowe zapisane jako cała faktura sprawdź ręcznie.
- **Usługi spoza KSeF.** Faktury z `kpir zaksieguj zakup-zagraniczny` zapisane w 0.1.0 nie mają wybranego prawa do odliczenia i blokują JPK za swój okres. Uzupełnij je poleceniem `rejestr-vat import-uslug-odliczenie`, w oknie albo na stronie.
- **Dostawcy na metodzie kasowej.** Zakup od takiego dostawcy zapisany w 0.1.0 nie ma oznaczenia MK i blokuje JPK za niezłożony okres. `korekty-vat mk uzupelnij` bez numeru wypisuje takie zakupy, a z `--faktura-zakup NR` naprawia wskazany.
- **Samochody osobowe.** 0.1.0 nie stosowała limitu odpisów, a 0.2.0 nie koryguje odpisów już zaksięgowanych, sprawdź je. Samochód o wartości powyżej limitu (150 000 zł dla przyjętych przed 2026 r., 100 000 zł później) nie ma z 0.1.0 zapisanej kategorii, więc program odmawia mu kolejnych odpisów. Kategorię dopisuje się poleceniem `srodki-trwale uzupelnij --id N --kategoria-samochodu a|b|c --rok-eksportu RRRR` (w oknie w „Uzupełnij metadane JPK_ST…” i na stronie w formularzu metadanych JPK_ST). Zapisanej kategorii program nie zmienia.
- **Dawne wpisy KPiR.** Wpisy z miesiącem w złym formacie (np. `2026-3`) nie są przeliczane ani wskazywane, sprawdź je przed zamknięciem roku. Sprawdź też zbycia zapisane z przychodem 0 oraz zakupy firmy bez prawa do odliczenia, które weszły do kosztów bez VAT.
- **Zasiłki z ZUS w RSA.** Dotyczy tylko płatników, którzy używali wersji z repozytorium między 10 grudnia 2026 r. a wydaniem 0.2.0 (0.1.0 nie miała DRA płatnika). Tamte wersje wpisywały zasiłek z ZUS do RSA za następny miesiąc, a 0.2.0 wpisuje go za miesiąc choroby. Uruchom `place nieobecnosci --okres RRRR-MM` za każdy miesiąc ze złożoną DRA: słowo KOREKTA wskazuje osobę, okres i DRA do poprawienia w ePłatniku.
- **Stawki krajowe WDT i eksportu.** Dotyczy tylko używających wersji z repozytorium między 16 grudnia 2026 r. a wydaniem 0.2.0 (0.1.0 nie miała tych stawek). Każda wpisana wcześniej stawka czeka na potwierdzenie, bo program nie pytał, czy cena zawiera podatek. Do tego czasu dostawa nie wchodzi do JPK. Wpisz stawkę ponownie, w oknie, na stronie albo poleceniem `rejestr-vat stawka-krajowa --faktura ID --cena netto|brutto --stawka 23|8|5`; przy różnych stawkach pozycji zamiast `--stawka` podaj `--pozycja ID=STAWKA` dla każdej z nich.
- **Ekwiwalent za urlop.** Dotyczy tylko używających wersji z repozytorium między 16 grudnia 2026 r. a wydaniem 0.2.0 (0.1.0 nie miała list płac). Dawna suma wynagrodzeń z 12 miesięcy nie przechodzi, bo program liczy teraz od podstawy miesięcznej, a kwota z sumy była 12 razy za wysoka. Lista robocza z dawnym wpisem się nie zatwierdzi. Wpisz na niej ekwiwalent ponownie: `place lista ekwiwalent --lista N --umowa N --dni N --podstawa-miesieczna KWOTA`; jeśli pozycja tej umowy już jest na liście, najpierw ją usuń (`place lista pozycja-usun`), a potem dodaj od nowa. Kwoty na listach zatwierdzonych zostają bez zmian, więc sprawdź je.
- **CIT.** Podstawa liczy się z obrotów okresu obrotowego, a podatek na koncie 870 jej nie obniża. Zaliczki i ewidencję roczną policzone wcześniej sprawdź przed wpłatą.

### Nowe

**Podatki**

- PIT-36 na skali w XML z załącznikami PIT/B i PIT/O (ulga na dzieci, IKZE, darowizny, internet), rozliczeniem wspólnym i wydrukiem. Ulgi odsetkowej (PIT/D) program nie obsługuje. Program pyta o samotne wychowywanie i orzeczenie dziecka tylko wtedy, gdy od tego zależy ulga.
- Ryczałt: ewidencja przychodów (z najmem prywatnym wybieranym przy wpisie), zaliczki miesięczne i kwartalne, składka zdrowotna, PIT-28 w XML i wydruk z ewidencji. PIT-28 pokazuje zaliczki faktycznie wpłacone, a przy brakach w składkach odmawia i podaje polecenie, którym dopisać wpłatę. Zmiana ze skali albo liniowego na ryczałt od dnia innego niż 1 stycznia jest odmawiana, poza pierwszym profilem w roku startu.
- Kwartalne zaliczki PIT. W roku rozpoczęcia działalności program potrzebuje odpowiedzi o wcześniejszej działalności, inaczej nie podaje terminu ani kwoty.
- CIT-8 za 2026 w XML z odpowiedziami, stratami z lat ubiegłych i CIT-8/O, także na stronie. Stratę odlicza się w pięciu kolejnych latach: do 50 % straty w roku albo raz do 5 000 000 zł, a resztę w pozostałych latach do 50 % rocznie.
- PIT-4R(13), PIT-11(29) i PIT-8AR(14) z zatwierdzonych list płac, odsetek i dywidend, miesięczna PIT-4 z terminem 20. dnia oraz IFT-1R i IFT-2R dla nierezydentów.
- Zakończenie działalności JDG: data zakończenia, spis z natury na ten dzień (`dzialalnosc spis`), P_33 i terminy. Po zapisie program podaje wiersz `data_zakonczenia`, który wklejasz do `config.toml`.
- Zawieszenie z CEIDG: program zapisuje okres i liczy jego skutki dla JPK, składek, zaliczki, odpisów i faktur, także przy metodzie kasowej w PIT.
- Poprawa profilu podatkowego w miejscu (`podatki profil popraw`), także w oknie i na stronie.
- Składki społeczne właściciela JDG zapisane w ewidencji wpłat odliczają się kasowo w PIT-36L, PIT-36 i przy składce zdrowotnej.
- Estoński CIT: status stawki za rok wybiera się obowiązkowo.
- Kontrole i postępowania: za objęty nimi okres program odmawia korekty JPK_V7M, JPK_V7K i PIT-36L. Raty i odroczenia z decyzji organu się zapisuje, raty program nie zgaduje.
- CIT art. 38ae od 2027 r.: program pyta o przychód roku poprzedniego względem progu 50 mln euro (750 mln dla grupy).
- PCC od pożyczki, zakupu rzeczy ruchomych i umowy spółki oraz podatki lokalne, także dla spółki cywilnej.

**VAT i JPK**

- JPK_V7K: kwartalna deklaracja VAT dla małego podatnika ze zwrotem w 25, 40 i 180 dni (`jpk v7k`, `jpk wyslij-v7k`), z korektami.
- VAT-UE i korekta VAT-UEK z rejestru sprzedaży. Program sprawdza plik schematem i niczego nie wysyła, formularz składasz w e-formularzu MF albo w e-Urzędzie Skarbowym.
- Nabycia z UE, import towarów, WDT i eksport. Przy nabyciu wybierasz odliczenie w całości, pojazd w 50 %, proporcją albo wcale; bez wyboru program nic nie zapisze. Stawka 0 % WDT i eksportu wymaga dowodu wywozu w terminie, a bez niego dostawa idzie ze stawką krajową wpisaną przy każdej pozycji.
- Metoda kasowa sprzedaży dla małego podatnika na profilu kwartalnym i metoda kasowa nabywcy: VAT liczy się od zapłaty. Przy profilu miesięcznym, sprzedaży ponad limit, walucie obcej albo nieznanym nabywcy sprzedaż kasowa jest odmawiana.
- OSS i IOSS: zgłoszenia, deklaracje VIU-DO i VIOSS-DO, zestawienia w euro. Fakturę OSS wystawisz w oknie, na stronie i z wiersza poleceń, z rodzajem sprzedaży i stawką państwa.
- Status VAT spółki z o.o. (zwolnienie z art. 113, VAT-R, brak rejestracji) z częstotliwością JPK i metodą kasową. Faktura ponad limit zwolnienia jest odmawiana przed numerem. Zwolnienie SME (art. 113b) z numerem EX, limitem 100 000 euro i kursem EBC.
- Magazyn call-off (przejęcie częściowe, powrót, ustanie warunków) i przemieszczenie własnych towarów bez faktury, z ewidencją i pozycjami VAT-UE.
- Korekta nabycia z UE zbiorczą notą dostawcy. Dokumenty wewnętrzne (WEW) można anulować po numerze.
- Zakup towaru od podatnika bez siedziby w Polsce z odwrotnym obciążeniem (art. 17 ust. 1 pkt 5).
- Korekty odliczenia: zmiana przeznaczenia środka trwałego, proporcja roczna (art. 91), pojazdy (art. 90b), ulga na złe długi (art. 89a i 89b). Terminy VAT-26 w oknie i na stronie.
- Zmiana pojazdu z pełnego odliczenia na 50 % i odwrotnie liczy korektę z chwili nabycia.
- Rachunek VAT: wnioski o przekazanie środków, obniżenie przy zapłacie przed terminem i P_67 w JPK_V7M.
- Nadpłata z korekty JPK_V7M wraca w Skrzynce z terminem zwrotu 2 albo 3 miesiące od korekty.

**Płace i ZUS**

- Kartoteka płacowa (`place umowa`): umowa o pracę, zlecenie, dzieło i powołanie, stopa wypadkowa, status emeryta, rencisty i niepełnosprawności, rezydencja podatkowa i adresy do zgłoszeń. Nierezydent dostaje ryczałt 20 %, a zmiana rezydencji po policzeniu pozycji wymaga dodania jej od nowa.
- Lista płac (`place lista`, okno i strona): składki, KUP (także twórcy), zaliczka PIT, FP, FS, FGŚP i FEP, zbieg z etatem, limit 30-krotności, stawka godzinowa zlecenia, PPK, studenci do 26 lat, wynagrodzenie w naturze i prywatny użytek samochodu. Zatwierdzoną listę księguje `place lista zaksieguj`: w KPiR albo dekretem w spółce.
- Składka zdrowotna z umowy o pracę i zlecenia obniża się do zaliczki z art. 83 ustawy o świadczeniach.
- Zwolnienia z art. 21 ust. 1 pkt 152 do 154 z oświadczenia pracownika, do 85 528 zł w roku. Minimalne wynagrodzenie za część miesiąca liczy się proporcjonalnie.
- Choroba i zasiłki: wynagrodzenie chorobowe (80 % albo 100 %, limit 33 albo 14 dni), zasiłki chorobowy, wypadkowy, macierzyński, rodzicielski, ojcowski i opiekuńczy od płatnika albo z ZUS, z limitami dni i podstawą z poprzednich 12 miesięcy.
- Ekwiwalent za niewykorzystany urlop (`place lista ekwiwalent`).
- Umowa o dzieło wymaga odpowiedzi, czy jest na rzecz własnego pracodawcy. Przy „tak” program odmawia pozycji listy.
- DRA i RCA płatnika z zatwierdzonych list (`zus dra-rca-kedu --okres RRRR-MM`), DRA korygująca, nieobecności w RSA, odnotowanie złożenia, wpłata składek i kod QR. Spółka nieopłacone w terminie składki ujmuje w nkup. Import do ePłatnika robisz sam.
- Zgłoszenia ZUA, ZZA i ZWUA w KEDU 5.7 na ekranie „Osoby i umowy”. Program niczego nie wysyła do ZUS.
- Ulgi w składkach: wakacje składkowe, Mały ZUS Plus, składki preferencyjne przez 24 miesiące. Wspólnik spółki z o.o. przy zbiegu z JDG wybiera tytuł składek.
- Ulga na start i składki preferencyjne liczą 24 miesiące od pierwotnej ulgi, także po podziale okresu. Wakacje składkowe można zapisać za jeden miesiąc w roku.
- Wniosek pracownika o PIT-11 (art. 39 ust. 2) z terminem 14 dni.
- Wpłata na PFRON, odpis na ZFŚS, potwierdzenie ciągłości ZUS IWA (`place iwa potwierdz`).
- Dywidendy z zysku spółki na ryczałcie z pomniejszeniem PIT (art. 30a ust. 19) i odsetki od pożyczki wspólnika w PIT-8AR.
- Stawki na 2025 r., bez których nie zatwierdzisz list za ten rok.

**Faktury i KSeF**

- Offline24 w kreatorze z dniem dosyłki oraz dosyłka w oknie i na stronie.
- Ponowienie wysyłki szkicu, którego próba nie zostawiła wyniku (`faktury ponow-wysylke --id N` albo „Ponów wysyłkę…” w oknie). Idzie ta sama treść do tego samego środowiska, więc druga faktura nie powstaje. Zaliczka ZAL w spółce wymaga przy tym formy zapłaty. Szkic, który nie doszedł do KSeF i nie da się go ponowić, zamyka `faktury zamknij-szkic`.
- Nowe rodzaje i tryby: faktury zaliczkowe (ZAL) i rozliczeniowe (ROZ) z korektami, faktura do paragonu (FP), korekta na ekranie „Korekta faktury”, faktury w walucie obcej.
- Faktury cykliczne, kartoteka pozycji i plan „podobnej” faktury w oknie i na stronie. GTU, TP i usługa budowlana nie mają wartości domyślnej.
- Faktury VAT RR od rolnika ryczałtowego: rejestr rolników, wystawienie do 7. dnia od nabycia z klasą albo jakością produktu, korekta, zapłata ze zwrotem 7 % i wydruk.
- Identyfikator zbiorczy KSeF dla 2 do 500 faktur jednego dostawcy, używany w tytule przelewu.
- Ręczna karta kontrahenta oraz dodawanie umów i polis w oknie i na stronie.
- Wysyłka faktury e-mailem i teka dla księgowej.
- Wniosek o certyfikat KSeF przez API, z okna, strony albo wiersza poleceń.

**KPiR i koszty**

- Ręczny przychód bez faktury z numerem dowodu w oknie i na stronie.
- Korekta kosztu przy zapłacie poza MPP i korekta błędu rachunkowego przy zamkniętym miesiącu.
- Środki trwałe: kategorie samochodów z limitami, amortyzacja degresywna i jednorazowa, zbycie i likwidacja z okna i strony, ewidencja wyposażenia także w oknie i na stronie.
- Zakup od dostawcy w walucie obcej: brakujący kurs dopisze `kurs uzupelnij` z NBP albo z numerem tabeli, w oknie i na stronie.
- Środek trwały opłacony częściowo gotówką powyżej progu dostaje korektę odpisów.
- Remanenty miesięczne obok spisu początkowego i końcowego.

**Księgi i CIT**

- Dziennik i plan kont w oknie i na stronie: dekret bez wartości domyślnych, storno osobnym dekretem, bilans otwarcia. Obroty, salda i księga konta do CSV.
- Okres obrotowy z pieczęcią i rozliczeniem wyniku, polityka rachunkowości z historią wersji, sprawozdanie ze statusem jednostki mikro albo małej i e-Sprawozdanie XML.
- Likwidacja spółki: otwarcie, ogłoszenie, obowiązki likwidatorów i ich terminy. Dywidenda i zaliczka w czasie likwidacji są odmawiane. Zawieszenie działalności w KRS.
- Przekształcenie JDG w spółkę: koniec KPiR dzień przed wpisem i CIT 19 % w roku wpisu i następnym.
- Kartoteka CIT bez wartości domyślnych, ulga na złe długi (art. 18f) po obu stronach, ewidencja różnic i strat, wycena zobowiązań walutowych na dzień bilansowy (`ksiegi wycena zobowiazania`).
- Spółka cywilna: wspólnicy od dnia przystąpienia, ich składki i zaliczki.
- JPK_KR_PD dla spółki: znaczniki kont, korekty zapisywane obok złożonego pliku i odmowa, gdy brakuje numeru dowodu.

**Bank**

- Import CSV i MT940 w oknie oraz CSV na stronie. Walutę rachunku, której wyciąg nie podaje, ustawiasz sam.
- Rozdzielenie wpłaty na kilka faktur sprzedaży (`bank rozdziel --pozycja ID --faktura ID:KWOTA`) i wypłaty na kilka faktur zakupu (`bank rozdziel-zakupu`). Nadpłata wymaga zgody, a raport rozrachunków pokazuje kwotę do zwrotu.
- Różnice kursowe od zapłat walutowych i znacznik MPP ustawiany także po fakcie (`bank mpp`).
- Lista „Do zapłaty” z tytułem przelewu z numerem KSeF i komunikatem MPP. Od 1.01.2027 program ostrzega przy przelewie za kilka faktur bez identyfikatora zbiorczego.

**Terminy i skrzynka**

- Zaległości: zaliczka narastająco, odsetki za zwłokę od każdej pozycji według obwieszczenia MF, przedawnienie, składki płatnika. Brak stawki odsetek to odmowa.
- Skrzynka pracy: limit zwolnienia z VAT przy 80 % i 95 %, ZUA z umowy w 7 dni, CRBR w 14 dni roboczych od zmiany w KRS, informacja o cenach transferowych, kary za faktury poza KSeF od 2028 r.
- Roczne terminy płatnika (PIT-4R, PIT-11, PIT-8AR, IFT) zostają w Skrzynce, dopóki nie odnotujesz złożenia. Spółka na ryczałcie dostaje termin CIT-8E.
- Korespondencja z urzędem: pełnomocnictwa, interpretacje, pisma i MDR z terminami (`ordynacja …`, okno i strona). Odpowiedź bez dowodu otrzymania nie zdejmuje terminu.
- Wydruk zaległości i osi progów (`podatki os-progi`), prognoza gotówki, „ile odłożyć” i wezwania do zapłaty.

**Okno, strona, serwer i instalacja**

- Nowe ekrany w oknie i na stronie między innymi dla listy płac, DRA i RCA, osób i umów, ryczałtu, CIT-8, OSS, VAT-UE, zwolnienia SME i korespondencji z urzędem. Wszystkie wołają te same funkcje co wiersz poleceń.
- Eksporty do pobrania z okna i strony: PDF KPiR, zamknięcia miesięcy, środki trwałe, rejestry VAT, wyciągi i zestawienia CIT.
- Kody QR przelewów dla podatków i składek.
- Wysyłka plików do chmury z okna i strony po potwierdzeniu.
- Linux (Ubuntu, Kubuntu): instalacja z paczki wydania bez gita, z poleceniami `eliczydlo` i `eliczydlo-okno`. Serwer instaluje się z tagu wydania.
- Zapisane pliki zgłoszeń ZUS, PIT-4R i PIT-8AR trafiają do dziennika zdarzeń z sumą SHA-256.
- Sprawdzenie nowej wersji (`aktualizacja sprawdz`) i kopia przed aktualizacją (`aktualizacja kopia --wersja vX.Y.Z`). Przy starcie program pyta o wersję tylko po włączeniu w configu.
- Serwer MCP tylko do odczytu dla asystentów (`docs/MCP-ODCZYT.md`).
- `SECURITY.md` z zasadami zgłaszania luk.

### Zmienione

**Bramka JPK**

- Config z 0.1.0 z adresem bramki `bramka-test.jpk.mf.gov.pl` albo `bramka.jpk.mf.gov.pl` (`[jpk.bramka]`) nie jest już wysyłany pod ten adres. Wysyłka i sprawdzenie statusu odmawiają przed siecią i przed zapisem próby, a komunikat podaje adresy do wpisania. Program nie podmienia adresu po cichu.

**Podatki i VAT**

- Zaplanowanie zmiany i poprawa profilu nie wymagają już formy, statusu VAT, częstotliwości JPK ani danych urzędu.
- Zeznanie PIT-36L przy stracie pokazuje ją w poz. 31 zamiast odmawiać.
- Korekta deklaracji z nadpłatą ponad 10 000 zł wymaga od 1.10.2026 pisemnego uzasadnienia.
- Ulga na start i składki preferencyjne wymagają `--byly-pracodawca tak|nie`. Przy „tak” program odmawia ulgi.
- JPK_V7M wygenerowany przed zmianą ewidencji, zwrotu albo ustawień nie idzie do urzędu. Wygeneruj go od nowa.
- Formularz zakupu nie zaznacza prawa do odliczenia z góry. Zakup od podatnika zwolnionego wchodzi do KPiR z całą kwotą brutto.
- Import usług od firmy nieczynnej w VAT nie odlicza VAT: cały wchodzi do kosztu, a program podaje termin VAT-9M.
- Zmiana prawa do odliczenia importu usług w innym miesiącu pyta, czy to poprawa błędu.
- Poprawa kosztu zakupu z błędu rachunkowego przy zamkniętym miesiącu wchodzi do dochodu roku pierwotnego. Gdy zeznanie za ten rok jest złożone, program wskazuje jego korektę.
- Zakup z KSeF z prawem do odliczenia, którego XML nie da się odczytać, jest odmawiany.
- Usunięcie wpisu rejestru sprzedaży dla faktury, która weszła do ksiąg albo JPK, jest odmawiane do przedawnienia.
- Zwolnienie z art. 113 dla nabywcy z numerem VAT UE nie blokuje faktury. Program ostrzega, bo przy usłudze miejscem świadczenia jest kraj nabywcy.
- Termin JPK_PKPiR i JPK_EWP to raz w roku 30 kwietnia, przesuwany na dzień roboczy, a nie stała data 30.04.2027. Za 2026 r. tylko dla firm z JPK_V7M, inne składają pierwszy plik za 2027 r. JPK_ST za lata 2026 do 2028 nie obowiązuje JDG.
- Limit samochodu z lit. b wymaga dowodu emisji, a lit. c obejmuje każdy inny samochód osobowy (Dz.U. 2026 poz. 1585).

**Płace i ZUS**

- Okres ubezpieczenia zaczynający się w trakcie miesiąca nie jest już odmową: podstawa zmniejsza się proporcjonalnie do dni.
- Zmiana okresu ubezpieczenia albo podstawy Małego ZUS Plus w rozliczonym miesiącu wymaga potwierdzenia korekty DRA (`--potwierdzam-korekte-dra`).
- Na liście profili ubezpieczeniowych rola „pracownik” to teraz „Osoba zgłaszana przez płatnika”.

**Faktury, KPiR i księgi**

- Kolumna 5 KPiR i JPK_PKPiR dla usługodawcy bez numeru VAT to sam kod kraju (np. DE, US), a nie „USBRAK”. Kod „EL” jest odrzucany, Grecja to GR.
- Likwidacja samochodu wymaga odpowiedzi o ubezpieczeniu dobrowolnym (`--ubezpieczony-dobrowolnie`). Przy „nie” koszt wynosi 0.
- Zaliczka CIT nie obniża dochodu o amortyzację bez zaksięgowanego odpisu i wymienia takie miesiące.
- Eksport CIT-8 zapisuje stratę dopiero po końcu okresu obrotowego.
- Sprawozdanie bez roku poprzedniego w księgach odmawia i wskazuje braki zamiast wpisywać zera.
- Plany kont z 0.1.0 dostają konta 138 i 802.
- Zamknięcie roku odmawia, dopóki zobowiązania w walucie obcej nie mają wyceny na dzień bilansowy. Odmowa podaje rozrachunki i polecenie wyceny.
- Dekret zakupu musi mieć to samo prawo do odliczenia i proporcję co wiersz rejestru VAT, inaczej jest odmawiany.
- Kontrahent z kropką albo literą w NIP dostaje konto `200.CHE123456789`. Kont z dawnym kluczem program nie przenumerowuje.

**Bank**

- Zatwierdzenie dopasowania pyta o MPP (`bank rozstrzygnij --mpp tak|nie`). Dla faktury z P_18A powyżej 15 000 zł bez `/VAT/` w opisie nie ma odpowiedzi domyślnej.
- Zapłata z rachunku w złotych za fakturę walutową wymaga kwoty w walucie faktury (`--kwota-waluty`).

**Okno**

- Okno mieści się na ekranie 1180 x 820 px. Przyciski przechodzą do następnej linii, długie zdania się zawijają, a wysokie ekrany przewijają się w pionie. Dotyczy to też okna pracującego na kopii z serwera, także bez połączenia.
- KPiR, Skrzynka pracy oraz Obroty i salda: szczegóły wybranego wiersza są pod listą, a lista ma pełną szerokość.
- Kreator faktury nie ucina komunikatów z prawej strony, a listy przy pozycjach pokazują cały wybór.
- Okno „DRA i RCA płatnika”: wniosek o wyrównanie do 100 % ma własny miesiąc należności, pole zasiłku mówi o miesiącu choroby, a po dopisaniu albo usunięciu zasiłku przy złożonej DRA okno pisze, co sprawdzić lub skorygować w ePłatniku.

**Wiersz poleceń**

- Odmowa wypisuje `BŁĄD: …` i kończy się kodem różnym od 0 zamiast śladu stosu albo cichego sukcesu. Nierozpoznane polecenie to błąd, a samo `eliczydlo` drukuje pomoc. Sprawdź skrypty, które zakładały stare kody wyjścia.

### Naprawione

**Podatki**

- Niezapłacona zaliczka PIT (także za grudzień) nie znika z listy zaległości po zeznaniu złożonym przed 15 lutego.
- Wpłata zaliczki PIT albo ryczałtu z datą po złożeniu zeznania (także przed 15 lutego) zapisuje się i zdejmuje pozycję z listy zaległości. Odmowa zostaje tylko dla wpłaty z datą przed złożeniem zeznania, bo zmieniłaby jego kwoty. Wpłaty z dnia złożenia, która już jest w rejestrze, nie da się usunąć ani zmienić, bo mogła wejść do zeznania.
- Zapłacone zaliczki od przychodu i odsetki od zaliczek po zeznaniu są liczone osobno (rodzaj wpłaty `odsetki_zaliczek_pit`). Należność z zeznania odejmuje zaliczki z PIT-11 i małżonka, a gdy program nie umie policzyć podatku, zaległe zaliczki zostają na liście z zastrzeżeniem.
- e-Deklaracja: status numeru w toku pokazuje plik i okres tego numeru, a nie ostatnio wysłanego zeznania.
- Wydruk daniny solidarnościowej nazywa wprost, czego nie liczy: dochodu z kapitałów pieniężnych, z zagranicznej jednostki kontrolowanej i, od daniny za 2027 r., z IP Box.
- Wpłata zaliczki w oknie Podatki: odmowa wraca do ekranu, a przyciski działają po zmianie podmiotu.
- Zaliczka CIT przy zaliczkach kwartalnych odejmuje podatek do końca poprzedniego kwartału, a nie miesiąca.
- Zaliczka CIT na ekranie Płatności i w kodzie QR liczy resztę po wpłatach, a nie całą należność.
- Wpłata zaliczki CIT za miesiąc dzielący dwa okresy obrotowe nie liczy się do obu. Dawną wpłatę uzupełnisz `podatki wplata uzupelnij-okres`.
- Korekta CIT z amortyzacji bierze zaksięgowany odpis, a koszt po końcu planu bilansowego trafia do korekty.
- Strata CIT sprzed 1.01.2019 jest odmawiana, a straty z 2024 i 2025 r. liczą limity z roku powstania.
- Wyjaśnienie składek społecznych na ekranie Podatki podaje kwotę z przecinkiem i nie pokazuje nazw funkcji z kodu.

**VAT i JPK**

- Druga korekta tego samego okresu dostaje nazwę `_korekta2` i nie nadpisuje pierwszej ani jej UPO.
- Zamknięcie nierozstrzygniętej próby numerem referencyjnym zapisuje przyjętą wysyłkę w rejestrze, a ponowna wysyłka tego samego pliku jest odmawiana.
- Korekta JPK z nadpłatą ponad 10 000 zł niesie uzasadnienie w pliku.
- Nadwyżka z P_39 czyści się po zmianie okresu i po zapisie.
- Zakup bez numeru dostawcy zatrzymuje JPK i nazywa dowód zamiast odrzucać plik ogólnym komunikatem.
- Faktury od usługodawców bez numeru VAT od różnych firm nie kolidują ze sobą.
- Ponowne zadekretowanie faktury zakupu po stornie zapisuje w rejestrze VAT nowe kwoty.
- Zwykły zakup nie idzie już do K_40 i K_41 zamiast K_42 i K_43, a szczegóły faktury pokazują „Nie” dla zakupu bez środka trwałego.
- Faktura sprzedaży offline, której KSeF nadał numer przy dosyłce, idzie do JPK z numerem KSeF.
- Termin VAT-26 nie obejmuje pojazdu dla 10 osób, a kreator faktury w oknie ma GTU i TP i odmawia nieznanego kodu.
- Dowody bez numeru KSeF (RO, WEW, import towarów, faktury offline) dostają w JPK oznaczenia zgodne ze schematem (DI, BFK, OFF).
- Na metodzie kasowej import usług, dostawa z art. 17, WNT i import towarów z prawem do odliczenia, ale bez zapłaty w kwartale dnia obowiązku albo wcześniej, są odmawiane przed zapisem, bo odliczenie powstaje najwcześniej w rozliczeniu za okres zapłaty (art. 86 ust. 10e). VAT należny z takiego dokumentu wykaż poza programem w okresie obowiązku, bez względu na zapłatę. Odmowa nie zmienia rejestru, a JPK_V7K ostrzega o starszych zakupach, które tej reguły nie spełniają. WNT i import towarów mają nową, nieobowiązkową datę zapłaty (`--data-zaplaty`, pole w oknie i na stronie): zapłacone w kwartale dnia obowiązku albo wcześniej wpisują się jak dotąd. Zmiana prawa, która zmniejsza odliczenie, przechodzi bez daty.
- Stawki 23 % i 8 % sprzed 2024 r. są w rejestrze reguł, więc starsze faktury i import usług nie zatrzymują się na braku stawki.
- „Zapisz nadwyżkę” w oknie JPK zapisuje P_39 za okres z pola okresu.
- Zakup w walucie obcej liczy VAT i netto po właściwych kursach (art. 31a). Bez kursu VAT program odmawia, a brakujący kurs możesz dopisać w oknie i na stronie.
- Błąd usługi VIES nie oznacza już braku rejestracji VAT UE kontrahenta.
- Odpowiedź bramki JPK bez czytelnej treści kończy się jako „nie zgłoszono” zamiast błędem programu.
- Biała lista VAT działa pod nowym adresem `wykazpodatnikowvat.mf.gov.pl`. Lista domen proxy idzie na nowy host.
- JPK_KR_PD bierze D_9 z osoby odpowiedzialnej zapisanej na każdym dekrecie, a nie z jednej wartości `[firma] osoba_odpowiedzialna`: po zmianie osoby w ciągu roku plik wskazuje osobę z dnia zaksięgowania każdego zapisu. Dekret sprzed migracji 0182 bez osoby dostaje wartość z configu, a bez niej program odmawia.

**Faktury i KSeF**

- Niedomknięty zapis po wysyłce nie daje drugiej faktury: program podaje numer KSeF, zakazuje ponownego wystawienia i wskazuje `faktury dokoncz-ksiegowanie`. Odmowa KPiR pada przed numerem i wysyłką.
- Okno korekty pamięta każdą fakturę z niepełnym zapisem w KSeF, więc tej samej korekty nie wyślesz drugi raz.
- Odmowa KSeF blokuje ponowną wysyłkę tylko przy kodach 410, 415, 430 i 450. Duplikat (440) i błędy serwera zostawiają próbę otwartą.
- Fakturę uznaje się za doszłą tylko wtedy, gdy skrót z metadanych KSeF zgadza się z naszym XML.
- Dosyłka offline wysyła tylko do środowiska wystawienia. Jedna faktura z problemem nie zatrzymuje partii, a błąd przy kolejnej nie gubi uzupełnień poprzednich.
- Faktura zastępująca odrzuconą zdejmuje ujęcie całego łańcucha z KPiR i rejestru VAT i nie przechodzi na innego nabywcę.
- Pobieranie z KSeF po nieudanym oknie nie pomija faktur z przerwy, a import historii przyjmuje faktury bez NIP nabywcy.
- Wznowiony szkic odtwarza datę sprzedaży, walutę, kraj i nabywcę. GTU i TP zaznaczasz ponownie. Wznowienie po próbie wysyłki z tą samą treścią przechodzi, a z inną korygowaną albo zastępowaną fakturą jest odmawiane przed numerem.
- Korekta KOR liczy próg MPP od całej faktury po korekcie.
- Błąd PDF albo eksportu zostaje w dzienniku i na liście braków, więc domkniesz go przyciskiem „Dokończ księgowanie”.
- „Sprawdź NIP” w kreatorze sprawdza kontrahenta na datę sprzedaży.
- `pierwsza_sprzedaz_wystawiona = true` wstrzymuje wystawianie tylko wtedy, gdy baza nie ma faktury tej serii i roku.
- Usługa w okresach bez daty sprzedaży jest odmawiana przed wysyłką w oknie i na stronie.
- Próbna wysyłka na testowy KSeF nie trafia do rejestru złożeń.
- Po kodzie 440 program podaje numer faktury, która już jest w KSeF, i gotowe polecenie rozstrzygnięcia. Gdy pod tym numerem jest inny dokument, próbę zamyka `ksef odrzuc-numer-zajety` i można wystawić fakturę zastępczą. Ręczne rozstrzygnięcie przyjmuje tylko napis w postaci numeru KSeF.
- PDF faktury drukuje podmiot trzeci z XML pod danymi sprzedawcy i nabywcy.
- Okno pobierania z KSeF pokazuje nieudaną naprawę wiersza, a błąd jednego wiersza nie przerywa pobierania.
- Dosyłka odmawiana przed pierwszą wysyłką wraca z pierwotnym komunikatem, a przerwana partia podaje numery KSeF faktur już przyjętych.
- Faktury spoza KSeF nie niosą już sztucznego numeru `POZA-KSEF/…` w tytule przelewu ani na liście „Do zapłaty”.

**KPiR, koszty i księgi**

- Grudniowa sprzedaż domknięta w styczniu zapisuje przychód w roku sprzedaży.
- Ręczny przychód z fakturą odrzuconą albo roboczą jest odmawiany z podaniem, co zrobić.
- Kwota w `kpir remanent-koncowy --pozycja` zapisana jako „1.500” jest odmową, a „12,50” to 12,50 zł.
- Remanent początkowy na 31.12 roku poprzedniego jest spisem początkowym roku.
- Zbycie wyłącza z podstawy składki zdrowotnej przychód faktury razem z kosztem i wymaga kwoty przychodu.
- Karta i ewidencja środków pokazują następny odpis, a nie pierwszą ratę planu.
- Częściowe odliczenie VAT w spółce: nieodliczony VAT idzie na koszt, a konto 222 ma tylko część odliczoną. Dawnych dekretów program nie przelicza.
- Sprawozdanie: zmiana okresu albo podmiotu nie zostawia wydruku ani podpisu z poprzedniego wyboru, a odmowa bilansu pokazuje swój powód.
- Faktura po zwykłej korekcie nie blokuje zamknięcia okresu spółki.
- Sprzedaż i usługa z końca roku z fakturą ze stycznia nie zostają poza zamkniętym rokiem.
- `kpir zamknij` z okresem w złym formacie odmawia zamiast zgłaszać sukces.
- Dekret faktury po korekcie bierze kwoty po korekcie.
- Sprawozdanie: własne konto syntetyczne można przypisać jak wzorcowe, także do wierszy „w tym”.
- Płatności miesiąca: gdy któraś kwota jest nieznana, sumy pokazują kreskę i nazwę brakującej kwoty, a nie sumę reszty. Odmowa PIT-36L nie zatrzymuje liczenia VAT.
- Zaliczka PIT na skali ma w przelewie i kodzie QR symbol `PIT`, a bank rozpoznaje taki przelew.
- Księgi spółki: część zapłaty zaksięgowana jako różnica kursowa nie zdejmuje już długu przy kolejnym rozliczeniu tą samą pozycją wyciągu.
- Rozrachunki: stornowana wpłata nie zdejmuje długu z faktury, pozycja wyciągu w obcej walucie nie jest dekretowana jak złote, a długa lista zapisów w oknie się przewija.
- Drugi podział wyniku z datą wcześniejszą niż poprzedni jest odmawiany zamiast zdejmować ten sam wynik z konta 860 drugi raz.
- Korekta zakupu, której faktura korygowana nie jest w programie, odmawia przed zapisem z czytelnym komunikatem.

**Płace, bank, terminy, okno i serwer**

- Stopa wypadkowa właściciela JDG od 10 ubezpieczonych to stopa płatnika z zawiadomienia ZUS. Bez niej program odmawia składek, zaliczki i DRA.
- DRA: miesiąc po stracie nie blokuje deklaracji. Spółka wysyła kodem 3 (do 15. dnia), pozostali płatnicy kodem 6 (do 20. dnia).
- Dane do ZUS: czyste pole w formularzu nie kasuje zapisanych adresów.
- Dwie identyczne operacje bez salda w jednym wyciągu nie giną, a ponowny import (także wyciągu zapisanego starszym programem) nic nie dopisuje.
- Przelew, którego opis wskazuje fakturę zakupu zapłaconą gotówką albo kartą, trafia do przejrzenia z tą fakturą i powodem, że nie ma już czego zapłacić.
- Rachunkowi bez waluty można ją ustawić, a pole „Uzgodnione w banku” pokazuje liczbę (np. „1 z 2”) zamiast „niedostępne”.
- Rejestr dokumentów: data musi istnieć w kalendarzu, NIP zapisuje się bez myślników i „PL”, a wznowienie szkicu nie kasuje skanu powiązanego ręcznie.
- Miesiąc sprzed rozpoczęcia działalności nie przerywa już stanu miesiąca, a zaległości spółki kończą się z wykreśleniem z KRS.
- Faktura zakupu wyzerowana korektą albo zapłacona nie przyjmuje kolejnego przelewu i nie wraca na listę „Do zapłaty”.
- Kompletna waluta rachunku (trzy wielkie litery) jest wymagana przy jego dodaniu, a „Rozlicz rozrachunek” pyta o pozycję wyciągu, więc wpłata nie księguje się drugi raz.
- Odmowa na ekranie nie zostawia zablokowanych przycisków.
- Ekran „VAT i JPK” nie pisze już o braku profilu podatkowego, zanim odczyta metodę JPK przyciskiem „Pokaż rejestry”. Spółkę odsyła do kartoteki statusu VAT na tym samym ekranie, bo „Profili podatkowych” nie ma ona w menu.
- W Historii widać nazwę operacji, a w rozliczeniu rocznym nazwę załącznika także w wąskim oknie.
- Okno zdalne czyta PIT-11, dane JPK i wezwanie z serwera. Zerwany zapis po zalogowaniu daje wynik nierozstrzygnięty zamiast „nic nie zostało wykonane”.
- Okno zdalne zapisuje e-Deklaracje testowe z plikiem z laptopa bez odmowy „Kopia nieaktualna”, a na serwerze proxy przepuszcza testową bramkę e-Deklaracji.
- Ekrany bez połączenia z serwerem mówią o braku połączenia i nie pokazują starego wyniku jako aktualnego.
- Kafel formatu hasła `.p12` w diagnostyce pokazuje faktyczny format zamiast zawsze DPAPI.
- Kopia bazy ma losową nazwę roboczą, więc dwa zrzuty w tej samej sekundzie sobie nie szkodzą.
- Zakładanie podmiotu w katalogu innego podmiotu mówi, czyj to katalog.
- Brak danych w `config.toml` pokazuje się w Skrzynce raz, a nie za każdy niezamknięty miesiąc.
- Skrzynka spółki: zaliczka CIT za ostatni miesiąc nie znika po samym złożeniu CIT-8, dwa okresy obrotowe zaczynające się w tym samym roku nie dzielą jednego złożenia, a polecenie eksportu CIT-8 podaje rok końca okresu.
- Okno zdalne: dokończenie księgowania faktury sprzedaży bez GTU i TP dociera do serwera.
- ZUA, ZZA i ZWUA właściciela: końcówka kodu okresu (5. i 6. znak) inna niż 00 musi zgadzać się ze statusem osoby, a gdy nie, zgłoszenie odmawia przed plikiem i mówi, jaki status wpisać (`place osoba status`). Dawniej status zastępował wpisaną końcówkę bez ostrzeżenia: kod 051002 przy statusie 00 dawał plik z 051000.
- Okno zbycia składnika mówi, co znaczy wpisana kwota.
- Lista rzeczy do powiązania z dokumentem pokazuje kwotę w walucie tej rzeczy, a nie zawsze w złotych.
- Strona: nieistniejący dokument daje komunikat zamiast błędu 500, a „Ustawienia firmy” pokazują liczbę dni na zgłoszenie zmiany zamiast znacznika szablonu.
- Strona: w pozycji faktury blok „Procedura OSS” i „Rodzaj pozycji z załącznika 15” zajmują cały wiersz, a pola OSS stoją obok siebie na szerokim ekranie.
- Strona: lista faktur sprzedaży mieści się w karcie, a plakietka „BRAK” w kolumnie Księgi jest cała.
- Strona VAT i JPK: w nagłówku zostaje wybór miesiąca, a eksport CSV rejestrów sprzedaży i zakupów ma własną kartę pod nagłówkiem.
- Strona KPiR: korekta VAT po utracie zwolnienia ma własną kartę pod zapisem przychodu, a podtytuł nie mówi już „tylko do odczytu”, skoro ekran ma formularze zapisu.
- Przy `[baza] migracja_przy_starcie = true` okno, CLI, strona i kolejka robią przed pierwszą migracją po aktualizacji zrzut bazy, tak jak `eliczydlo serwis migruj`. Gdy zrzut się nie uda, baza zostaje bez zmian i program podaje przyczynę.
- Okno startowe zakłada podmiot tak samo jak `eliczydlo podmiot zaloz`.
- Okno: kolumna Kontrahent w fakturach sprzedaży, Sprzedawca w fakturach zakupu i Adres w kontrahentach nie zwężają się do kilkunastu pikseli; tabela przewija się w poziomie.
- Okno, środki trwałe: nazwa składnika ma czytelne 180 px, a data przyjęcia i stawka są całe; tabela przewija się w poziomie.
- Okno, plan kont: nazwa konta ma 220 px, a rodzaj i saldo są całe; tabela przewija się w poziomie.
- Okno, dziennik: data operacji jest cała, a nie ucinana do „2026-01-…”.
- JPK_KR_PD: wpis ewidencji różnic z 0.1.0 bez charakteru przychodu albo roku ujęcia kosztu nie trafia już po cichu do K_2 albo K_8. Plik się nie generuje, dopóki wpis nie ma odpowiedzi; program podaje numery wpisów i polecenie `cit roznica uzupelnij`. Odpowiedź dopisuje się także po zamknięciu okresu, raz i tylko w brakującym polu. Koszt można oznaczyć też jako nieujęty w księgach (K_8) zamiast podawać rok.
- Sprawozdanie: konto własne 138 albo 802 o innej nazwie nie idzie po samym numerze na pozycję konta wzorcowego. Program odmawia i podaje, jak wskazać pozycję, tak jak przy kontach 246 i 821.
- Zakup z KSeF pobrany w 0.1.0 nie ma daty wykonania w bazie. Dopóki nie jest w księgach, kurs VAT, okres VAT i dzień dekretu biorą datę wykonania z P_6 albo z OkresFa w zapisanym pliku XML, a nie datę wystawienia. Bez pliku albo z nieczytelnym plikiem program odmawia, zanim cokolwiek zapisze. Zakupy już zaksięgowane i wiersze rejestru VAT zostają bez zmian.
- Samochód elektryczny (KŚT 745) przyjęty bez kategorii nie idzie do kosztów w całości bez pytania. Odpis ponad najniższy limit czeka na odpowiedź: kategoria a, b albo c, albo „nie_osobowy” (`srodki-trwale uzupelnij`). Przy przyjęciu odpowiedź zapisuje się sama. Odpisy zaksięgowane w pełnej kwocie przed odpowiedzią program wymienia w dzienniku i ich nie przelicza. Spółka podaje napęd dla samochodu osobowego albo „nie_osobowy”.
- Zakup z KSeF, którego data wykonania z XML wskazuje zamknięty okres KPiR albo zamknięty okres spółki, jest odrzucany przed zapisem, a odmowa nie zostawia daty wykonania ani wpisu dziennika. Gdy okres VAT zakupu (wpływ albo wykonanie) ma już złożony JPK, wpis KPiR przechodzi, a program mówi wprost, w którym okresie wiersz został ujęty i jakim poleceniem zrobić korektę JPK.

Pełna lista zmian tego wydania: https://github.com/maciejdrazkowski/eliczydlo/blob/main/docs/ZMIANY-0.2.0.md

## 0.1.0

Pierwsze wydanie: program księgowy dla jednoosobowej działalności gospodarczej i spółki z o.o., z jedną logiką dla okna na Windows, strony w przeglądarce i wiersza poleceń.

### Jednoosobowa działalność (KPiR)

- Księga przychodów i rozchodów, remanenty, środki trwałe i wyposażenie, zamknięcie roku.
- Wyliczenia PIT (liniowy i skala), składka zdrowotna, zaliczki narastająco, informacje od płatników (PIT-11), zestawienie PIT-37 i zeznanie PIT-36L w XML.
- Rejestr VAT sprzedaży i zakupu. JPK_V7M, JPK_PKPiR i JPK_ST są sprawdzane schematem XSD przed wysyłką. Wysyłka do bramki JPK działa na środowisku testowym i produkcyjnym (`jpk wyslij --srodowisko test|prod`); wysyłka na produkcję składa deklarację w urzędzie.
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
