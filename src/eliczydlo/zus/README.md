# Moduł zus

Pliki KEDU 5.7 dla ZUS i terminy zgłoszeń do ubezpieczeń. Wzory dokumentów są w rozporządzeniu
Ministra Rodziny, Pracy i Polityki Społecznej z 9.04.2026 (Dz.U. 2026 poz. 518), schemat w
`core/schematy_xsd/kedu_5_7.xsd`.

## Moduły

- `kedu.py`: deklaracja DRA za miesiąc (`buduj_xml`), w styczniu i w pierwszym miesiącu Małego ZUS Plus blok ZUSDRA2 (DRA cz. II, `DaneDraCz2`), zgłoszenia osobowe ZUA i ZZA
  (`buduj_zgloszenie_xml`), wyrejestrowanie ZWUA (`buduj_wyrejestrowanie_xml`), terminy (`termin_zgloszenia`, `termin_wyrejestrowania`).
- `kedu_platnika.py`: deklaracja DRA płatnika z pracownikami i imienne raporty RCA. Gdy właściciel JDG jest na Małym ZUS Plus w styczniu albo w pierwszym miesiącu tej formy, ten sam plik niesie ZUSRCA2 (RCA cz. II, `DaneDraCz2`, art. 18c ust. 9 pkt 1 u.s.u.s.) zamiast ZUSDRA2: osoby zgłoszone raportują w RCA, a DRA cz. II tylko dla właściciela bez osób (pkt 2, art. 47 ust. 2).

## Korekta DRA i zgłoszenia z kartoteki

- Numer deklaracji (I.p2.p1) jest w `DaneDRA.numer`: 01 pierwotna, 02 i dalej korekty (art. 47 ust. 3 u.s.u.s.).
  `numer_deklaracji_z_xml` czyta go z pliku złożonego; rejestr złożeń zapisuje go w `zlozenie.numer_dokumentu`
  (migracja 0127). Korekta (`zus dra-kedu --korekta`) bierze numer o jeden wyższy niż ostatnia złożona deklaracja.
- Usługi `uslugi.zus` przy zgłoszeniach: `zgloszenie_do_ubezpieczen` (ZUA, ZZA), `wyrejestrowanie_zwua`, a nad nimi `zgloszenie_zus`, którego wołają okno i strona (rodzaj wybiera funkcję: ZUA i ZZA,
  ZWUA; ZPA odmawia). Dane osoby i kod tytułu biorą się z kartoteki (okres ubezpieczenia właściciela albo umowa z
  listy płac), a data urodzenia z PESEL-u. `zgloszenie_do_ubezpieczen` i `wyrejestrowanie_zwua` przyjmują
  opcjonalnie `kod_tytulu` i `data` podane razem: wtedy tytuł nie jest czytany z kartoteki (ZUA: `data` to
  początek tytułu, ZWUA: ostatni dzień tytułu). Pliki idą do `dane/eksport/`, bez PESEL-u w nazwie.
  ZPA nie jest generowany: spółka wpisana do KRS zgłasza dane uzupełniające do naczelnika urzędu skarbowego (art. 43 ust. 5c u.s.u.s.),
  a `zus zgloszenie-platnika` odmawia kodem `zus.zgloszenie_zpa_krs`.

Program modeluje jedną działalność JDG, więc art. 9 ust. 3 ustawy o systemie ubezpieczeń społecznych (wybór
jednego tytułu, gdy właściciel prowadzi kilka rodzajów działalności) nie ma kroku: okres ubezpieczenia
właściciela jest jeden, a tytuł z niego.

## Zgłoszenie osobowe (ZUA, ZZA)

`buduj_zgloszenie_xml(rodzaj, osoba, kod_tytulu, data_powstania, *, dane_osobowe, podlega,
dobrowolne_chorobowe_od, nip_platnika, producent, symbol, wersja, katalog_xsd)` zwraca bajty KEDU z jednym
zgłoszeniem:

- `rodzaj`: `"ZUA"` (zgłoszenie do ubezpieczeń społecznych i zdrowotnego) albo `"ZZA"` (do
  ubezpieczenia zdrowotnego);
- `osoba`: `OsobaZgloszenia` (PESEL, nazwisko, imię, data urodzenia); PESEL jest sprawdzany
  cyfrą kontrolną i datą urodzenia;
- `kod_tytulu`: sześć cyfr kodu tytułu ubezpieczenia (załącznik nr 24 do DU/2026/518), np.
  `"011000"`;
- `data_powstania`: data powstania obowiązku ubezpieczenia. ZUA niesie ją w VI p1 i VII p1 (ubezpieczenie
  zdrowotne), ZZA w VI p1. Blok I p3 (data nadania) wypełnia ZUS, więc program jej nie wpisuje; I p1 (zgłoszenie)
  jest zaznaczone;
- `dane_osobowe`: `DaneZgloszenia` z karty osoby: blok IV (`t_DEOZ`) p2 nazwisko rodowe, p3 obywatelstwo,
  p4 płeć `K`/`M` (płeć program czyta z PESEL-u); kod wykonywanego zawodu (ZUA X p1, ZZA V p2); kod oddziału
  NFZ (ZUA VII p2, ZZA VI p2; wymagany, gdy ten blok jest w pliku); adres zameldowania (ZUA XI, ZZA VIII);
  adres zamieszkania (ZUA XII, ZZA IX) i do korespondencji (ZUA XIII, ZZA X), które podaje się tylko wtedy,
  gdy różnią się od zameldowania. Brak pola odmawia kodem `zus.zgloszenie_brak_danych` z nazwą pola.
  Dane wpisuje człowiek (`place osoba dane`, okno, strona); program ich nie zgaduje. Imienia p1 program nie wpisuje: kartoteka ma jedno imię,
  a schemat nie opisuje p1. Przyporządkowanie p2–p4 jest wnioskiem z nazw elementów schematu (`Nazwisko`,
  `Obywatelstwo`, `Plec`) i z kolejności art. 36 ust. 10 u.s.u.s.; schemat nie ma opisów pól, więc w
  decyzjach dla właściciela jest to pozycja do potwierdzenia na wzorze ZUA;
- `podlega`: składki obowiązkowe osoby (`emerytalne`, `rentowe`, `chorobowe`, `wypadkowe`, `zdrowotne`).
  ZUA zaznacza nimi VI p2–p5 (emerytalne, rentowe, chorobowe, wypadkowe); chorobowe pracownika jest
  obowiązkowe, zleceniobiorcy, właściciela i wspólnika już nie (dobrowolne).
- `dobrowolne_chorobowe_od`: wniosek o dobrowolne chorobowe. ZUA zaznacza VIII p5 i wpisuje od dnia w p6.
  `uslugi.zus` podaje dzień powstania obowiązku, gdy zgłoszenie jest w terminie (art. 14 ust. 1a u.s.u.s.), a po
  terminie dzień pliku, bo wtedy chorobowe nie zaczyna się przed złożeniem (ust. 1). ZZA wniosku nie niesie: podanie daty to odmowa.

Plik przechodzi walidację `kedu_5_7.xsd` przed zwróceniem. Niezgodny plik nie powstaje i funkcja
zgłasza błąd z kodem `zus.zgloszenie_niezgodne_z_schematem`.

Stopień niepełnosprawności i prawo do emerytury lub renty idą z historii statusu osoby do kodu tytułu (V p1 p2 i p3,
`place.kartoteka.kod_tytulu_dla_osoby`), ze statusem z miesiąca, którego dotyczy pozycja, a nie z bieżącej karty. Adresy, kod wykonywanego zawodu i kod oddziału NFZ idą z karty osoby do bloków wymienionych wyżej.
Końcówka kodu okresu właściciela (5. i 6. znak) wpisana przez człowieka musi być 00 albo zgadzać się ze statusem osoby. Inna odmawia kodem `zus.zgloszenie_koncowka_kodu` przed plikiem i wpisem, a komunikat podaje polecenie `place osoba status`. Kod umowy płacowej kończy się na 00, więc go to nie dotyczy.
`opis_zgloszenia` (konsola, okno, strona) przy każdym ZUA i ZZA mówi tylko o drugim imieniu, którego
kartoteka nie ma.

Program nie tworzy zgłoszenia umowy o dzieło (RUD): `zus zgloszenie` przyjmuje tylko ZUA i ZZA. Dla umowy o
dzieło polecenie odmawia kodem `zus.zgloszenie_brak_tytulu`, a okno i strona takiej umowy na liście zgłoszeń nie
pokazują. Schemat `kedu_5_7.xsd` nie ma typu RUD, więc generator go nie buduje (`zus.zgloszenie_brak_wzoru`, rzucany
wewnętrznie). RUD złóż na eZUS albo na formularzu z PDF.

## Wyrejestrowanie (ZWUA)

`buduj_wyrejestrowanie_xml(osoba, kod_tytulu, ostatni_dzien_tytulu, kod_przyczyny, *, nip_platnika,
producent, symbol, wersja, katalog_xsd)` zwraca bajty KEDU z ZWUA:

- `ostatni_dzien_tytulu`: ostatni dzień tytułu do ubezpieczeń. Wyrejestrowanie idzie z dniem
  następnym (poradnik ZUS ZWUA, przykład: zatrudniony do 12.01.2019 r., wyrejestrowany z dniem
  13.01.2019 r.), więc blok IV p2 dostaje dzień późniejszy;
- `kod_przyczyny`: kod z `KODY_PRZYCZYN_WYREJESTROWANIA` (blok IV p3, wykaz z załącznika nr 24 do
  DU/2026/518, pkt VII): 100 ustanie tytułu, 500 zgon, 600 inna, 700 zawieszenie działalności,
  750 zawieszenie statusu marynarza, 800 przejście zakładu pracy. Program nie wybiera przyczyny;
- kod tytułu z grupy 01 (pracownik) odmawia kodem `zus.zgloszenie_brak_bloku_v`: blok V (rozwiązanie
  stosunku pracy) nie jest wypełniany.

Termin zgłoszenia wyrejestrowania liczy `termin_wyrejestrowania(ostatni_dzien_tytulu, opis)`: 7 dni od
ostatniego dnia tytułu. Ustawa (art. 36 ust. 11 ustawy o systemie ubezpieczeń społecznych) liczy od
zaistnienia faktu wygaśnięcia tytułu bez wskazania dnia, więc wybrano wcześniejszy z dopuszczalnych
terminów.

## Zgłoszenie płatnika (ZPA)

Program nie buduje ZPA. Spółka wpisana do KRS nie zgłasza płatnika do ZUS: zgłasza dane uzupełniające (nazwę skróconą,
datę powstania obowiązku składek, rachunki, adres do korespondencji) do naczelnika urzędu skarbowego (art. 43 ust. 5c
u.s.u.s.). Polecenie `zus zgloszenie-platnika` odmawia kodem `zus.zgloszenie_zpa_krs`.

## Termin zgłoszenia

`termin_zgloszenia(data_powstania, opis, kod_tytulu=None)` zwraca parę `(data_ustawowa, opis)`: 7 dni od daty powstania
obowiązku (art. 36 ust. 4 ustawy o systemie ubezpieczeń społecznych). Mały ZUS Plus (kody 05 90 i 05 92)
zaczęty w styczniu ma termin późniejszy z dwóch: koniec stycznia albo 7 dni od powstania (art. 36 ust. 4b),
a `kod_tytulu` podaje się tylko dla ZUA. To termin ustawowy: funkcja go nie przesuwa.
Ustawa nie ma własnej reguły na dzień wolny, więc działa KPA przez art. 123 u.s.u.s.: koniec terminu przypadający na
sobotę albo dzień wolny przechodzi na następny dzień roboczy (art. 57 § 4 KPA). Przesunięcie robi wołający: para idzie do
`terminarz.najblizsze(terminy_jednorazowe=...)`, które zachowuje obie daty (`data` po przesunięciu, `data_ustawowa`
sprzed niego), albo datę przesuwa `terminarz.przesun_na_dzien_roboczy`.
Przykład: umowa od 4.01.2027 daje termin 11.01.2027; od 2.01.2027 daje 9.01.2027, sobotę, więc 11.01.2027
(poniedziałek). Od 17.12.2026 siódmy dzień to 24.12.2026 (Wigilia, dzień wolny od 2025 r.), a dalej 25.12
(piątek), 26.12 (sobota i święto), 27.12 (niedziela): termin 28.12.2026.

To samo przesunięcie dotyczy ZWUA: termin 7 dni od ostatniego dnia tytułu (`termin_wyrejestrowania`).

## Wspólnik jednoosobowej spółki z o.o.

`zgloszenie_wspolnika(cfg, conn, rodzaj, kod_przyczyny, dzis)` (wybór `wspolnik=True` w `zgloszenie_zus`) bierze
okres z `okres_wspolnika` właściciela (`podatki/wspolnik.py`, kod 05 43 00):

- ZUA: data powstania obowiązku to dzień wpisu do KRS, termin 7 dni od niego (art. 36 ust. 4 u.s.u.s.). Przy podstawie z etatu co najmniej minimalnej ZUA odmawia ze wskazówką na ZZA (`podatki.wspolnik_dobrowolny_przy_etacie`), bo składki społeczne są dobrowolne;
- ZWUA: ostatni dzień tytułu to dzień wykreślenia z KRS, włącznie; wyrejestrowanie idzie z dniem następnym, termin
  7 dni od wykreślenia (art. 36 ust. 11). Okres, który trwa, odmawia: najpierw wpis wykreślenia;
- ZZA przy tytule `jdg` (sama zdrowotna wspólnika); przy tytule `wspolnik` ZZA odmawia, bo zgłasza się ZUA. Przy podstawie z etatu co najmniej minimalnej ZZA idzie niezależnie od tytułu. Po zakończeniu JDG (`[dzialalnosc] data_zakonczenia`) tytuł nie rozstrzyga: ZUA idzie bez wyboru, a ZZA odmawia, chyba że etat co najmniej minimalny. ZPA nie jest
  generowany (art. 43 ust. 5c). Wspólnik i osoba z umowy naraz odmawiają.

Plik nosi klucz `wspolnik` (`ZUA-wspolnik-RRRR-MM-DD-KOD.xml`, identyfikator `wspolnik-RRRR-MM-DD-KOD`), żeby nie nadpisać ZUA właściciela z tej samej daty. KOD to sześć cyfr kodu tytułu (wspólnik: 054300).
ZUA i ZZA przy zbiegu z JDG wymagają tytułu składek w miesiącu wpisu (ta sama reguła co DRA): `wspolnik` zgłasza emerytalne, rentowe, wypadkowe i zdrowotną (VI p2, p3, p5 i VII) oraz chorobową wnioskiem w VIII, gdy odpowiedź w okresie to „tak”; `jdg` zgłasza się ZZA, tylko
zdrowotną, bo składki społeczne płaci JDG. Przed końcem JDG bez tytułu zgłoszenie odmawia z `podatki.wspolnik_tytul_nieustalony`; po jej końcu tytułu nie ma. ZWUA nie zależy od tytułu.

Zgłoszenia ZUA, ZZA i ZWUA wspólnika zapisują się w `wspolnik_zgloszenie`. Poprawka dat okresu i jego usunięcie odmawiają, gdy taki wiersz jest; poprawka z `--zgloszenie-nieaktualne` (okno i strona: pole zaznaczenia) zdejmuje zgłoszenia z bazy i oznacza ich pliki jako nieaktualne, a usunięcie okresu dalej odmawia. Zgłoszenia przygotowane przed tą tabelą migracja 0360 odtwarza z dziennika po dacie w nazwie pliku (z kodem tytułu albo bez niego). Okres, którego daty zmieniono przed migracją, takiego wiersza nie dostaje.

## Wspólnik w DRA właściciela

Okres wspólnika (`okres_wspolnika`) nachodzący na miesiąc DRA właściciela. Tytuł składek to zmiana w `wspolnik_tytul_skladek` (migracja 0360) obowiązująca od pierwszego dnia miesiąca: w danym miesiącu obowiązuje ostatnia zmiana nie późniejsza niż ten miesiąc. Kolumnę `okres_wspolnika.tytul_skladek` z migracji 0195 usuwa 0360, a jej wartość przechodzi na miesiąc początku okresu:

- tytuł `wspolnik`: kod tytułu w X.p1 to 05 43 00 (`0543`), a składki społeczne od najniższej podstawy pełnego ZUS (60 % prognozy) bez preferencji i bez Małego ZUS Plus. Chorobowa jest dobrowolna: program liczy ją (2,45 %), gdy odpowiedź w okresie to „tak” (`podatki wspolnik-okres --chorobowa tak|nie`), a bez odpowiedzi odmawia (`podatki.wspolnik_chorobowa_nieustalona`). Składki JDG w tym miesiącu nie wchodzą. Gdy właściciel ma za ten miesiąc podstawę z etatu co najmniej minimalnej, składki społeczne wspólnika są dobrowolne (art. 9 ust. 1 u.s.u.s.): program ich nie liczy ani nie zgłasza, DRA niesie kod 05 43 00 z zerem składek społecznych i zdrowotną wspólnika, a płatności i zaliczka PIT idą dalej z tym zerem. Odpowiedź o chorobową nie jest potrzebna (art. 11 ust. 2). Wyjaśnienie na ekranie zaliczki, na stronie, w karcie i we wydruku podaje obie kwoty (podstawę z etatu i minimalne wynagrodzenie) i mówi, że składki rozlicza się w e-Płatniku albo PUE ZUS. Bez podstawy z etatu i przy etacie poniżej minimum (art. 9 ust. 1a) składki są obowiązkowe.
- po zakończeniu JDG (`[dzialalnosc] data_zakonczenia`) tytuł nie rozstrzyga: składki liczą się jak przy `wspolnik`, a wybrany `jdg` i brak wyboru nie blokują DRA ani płatności.
- tytuł `jdg`: składki z działalności jak dotychczas; zmienia się tylko zdrowotna wspólnika.
- brak tytułu w miesiącu przy zbiegu z JDG przed jej końcem: odmowa `podatki.wspolnik_tytul_nieustalony` dla DRA i składek miesiąca, z poleceniem `podatki wspolnik-okres --tytul-skladek jdg|wspolnik`.

W obu przypadkach składka zdrowotna wspólnika (100 % przeciętnego wynagrodzenia z IV kwartału roku poprzedniego, 9 %) idzie do VI.02 DRA i do bloku XI jako forma „bez formy opodatkowania” (p18 true, p19 podstawa, p20 kwota), obok formy JDG. Pozycja płatności ZUS (`uslugi.zus.skladki_zus_wlasciciela_do_zaplaty`) to IX.02 DRA bez zdrowotnej JDG, która ma własną pozycję, i ta sama kwota idzie do kodu QR. Gdy w miesiącu są osoby zgłoszone przez płatnika (kartoteka płacowa), DRA właściciela odmawia (`zus.dra_kedu_osoby`). Pozycji „Składki ZUS właściciela (DRA)” w płatnościach wtedy nie ma. Zostaje pozycja „Składki ZUS płatnika (DRA)” bez kwoty, z odmową `zus.dra_rca_wspolnik`: składki wspólnika w DRA płatnika (`dra-rca-kedu`) nie są jeszcze wpisane. Osoba z umową z obowiązkiem w miesiącu DRA, bez pozycji na zatwierdzonej liście i bez nieobecności w tej DRA, wchodzi do RCA z zerowym blokiem III: bez podstaw i składek, z kodem tytułu i bez III.C (art. 4 pkt 6 i art. 41 ust. 1 u.s.u.s.). Osoba cały czas na zasiłku ZUS za ten miesiąc bloku nie ma, jej zasiłek niesie RSA DRA miesiąca następnego. Blok III.B p29 idzie z kwotą 0,00. Bez zatwierdzonej listy z wypłatą potrzebne jest potwierdzenie płatnika (`zus potwierdz-brak-wyplat --okres RRRR-MM`, `uslugi.zus.potwierdz_brak_wyplat`); potwierdzenie to wpis w dzienniku zdarzeń, bez migracji. Spółka potwierdza tylko przy umowie w tym miesiącu i wtedy składa DRA z samymi zerowymi blokami takich osób; JDG dodatkowo z blokiem właściciela. Sprawdzić w Płatniku: czy ePłatnik przyjmuje DRA z zerowym blokiem osoby bez wypłaty w miesiącu rozpoczęcia umowy (schemat tego nie zabrania, źródła tego nie rozstrzygają).

## Klienci

Zgłoszenia z kartoteki mają trzy wejścia, każde z tą samą usługą:

- CLI: `zus zgloszenie --rodzaj ZUA|ZZA [--umowa ID]`, `zus wyrejestrowanie --przyczyna KOD [--umowa ID] [--okres ID]`,
  `zus zgloszenie-platnika` (odmowa: spółka z KRS), `zus zgloszenie-wspolnika --rodzaj ZUA|ZZA|ZWUA [--przyczyna KOD]`;
- okno: panel „Zgłoszenia ZUS (KEDU 5.7)” na ekranie „Osoby i umowy”, w sekcji pod kartą stopy wypadkowej
  (`gui/dialogi_zgloszenia_zus.py`), z wyborem osoby „Wspólnik jednoosobowej spółki z o.o.”; na ekranie Podatki
  zostaje panel „Wspólnik jednoosobowej spółki z o.o.” (`gui/dialogi_wspolnik.py`): wpis i wykreślenie w KRS oraz
  składka za miesiąc;
- strona: sekcja „Zgłoszenia ZUS” na ekranie „Osoby i umowy” (`POST /kartoteka-placowa/zgloszenie-zus`, wybór osoby
  `wspolnik`), a obok formularze `POST /podatki/wspolnik/okres`, `/podatki/wspolnik/zamknij` i `/podatki/wspolnik/skladka`
  na karcie „Składka zdrowotna” ekranu Podatki.

Okno i strona wołają `klienci/polecenia.zapisz_zgloszenie_zus`, czyli `uslugi.zus.zgloszenie_zus`, który dla
rodzaju wybiera funkcję z CLI. Wysyłkę i wpis w rejestrze złożeń robi człowiek.

## Terminy zgłoszeń w skrzynce

- ZUA albo ZZA z umowy płacowej z kodem tytułu: 7 dni od `obowiazuje_od` umowy (`uslugi.zus.terminy_zgloszen_zus`),
  z przesunięciem z soboty i dnia wolnego na dzień roboczy (art. 57 § 4 KPA przez art. 123 u.s.u.s.). Umowa od 2.01.2027
  ma termin ustawowy 9.01.2027 (sobota), a termin efektywny 11.01.2027 (poniedziałek). Rodzaj: ZZA dla umowy z samym
  ubezpieczeniem zdrowotnym (powołanie z wynagrodzeniem, zlecenie w zbiegu z etatem), w pozostałych przypadkach ZUA.
  Pozycja znika, gdy złożenie jest odnotowane w rejestrze złożeń. Identyfikator to `umowa-ID-RRRR-MM-DD-KOD`: ID umowy,
  data powstania obowiązku i sześć cyfr kodu tytułu. Dla umowy 3 od 4.01.2027 z kodem 011000 to `umowa-3-2027-01-04-011000`.
  Złożone poza programem odnotuj samym identyfikatorem: `zlozenia dodaj --kanal inny --rodzaj ZUA --identyfikator
  umowa-3-2027-01-04-011000 --zlozono <data>`. Plik z programu (`dane/eksport/ZUA-umowa-3-2027-01-04-011000.xml`) odnotuj
  z tym samym identyfikatorem i `--plik-zlozony <ścieżka>`: sam identyfikator nie chroni pliku przed nadpisaniem.
  Korekta daty umowy albo zmiana kodu tytułu (0110 na 0411) daje inny identyfikator, więc zgłoszenie trzeba złożyć od nowa;
  złożenie innego pliku jej nie zdejmuje.
  Zaległości (terminy minione) nie obejmują umów sprzed `[dzialalnosc] data_rozpoczecia` (data rozpoczęcia działalności); termin, który jeszcze nie minął, skrzynka pokazuje także dla nich. Umowy bez kodu tytułu (nieodpłatne
  powołanie, umowa o dzieło) nie mają ZUA ani ZZA. ZUA właściciela JDG w skrzynce nie ma: jego zgłoszenie idzie
  przez wpis do CEIDG.
- ZWUA właściciela przy zakończeniu JDG: termin 7 dni od ostatniego dnia tytułu, czyli `[dzialalnosc] data_zakonczenia`
  z configu. `zus wyrejestrowanie` bez daty w kartotece bierze ten dzień (wyrejestrowanie z dnia następnego). Bierze
  najnowszy zakończony tytuł: okres przedłużony następnym okresem tego samego tytułu (ten sam kod i zakres od dnia
  następnego) nie jest wyrejestrowywany. Gdy ZWUA najnowszego zakończonego tytułu jest odnotowane, polecenie odmawia
  (`zus.zgloszenie_zlozone`) i wymienia starsze zakończone tytuły bez ZWUA (kod, ostatni dzień, numer okresu). Wskazanie
  `--okres ID` (w oknie pole „Okres (ZWUA)”, na stronie „Numer okresu właściciela”) bierze wybrany okres właściciela: musi mieć datę końca, nie być
  przedłużony i nie mieć odnotowanego ZWUA. Gdy okres
  właściciela ma inną datę końca niż config, generator odmawia bez pliku. Pozycja znika po odnotowaniu w rejestrze
  złożeń: plikiem `ZWUA-wlasciciel-RRRR-MM-DD-KOD.xml` z identyfikatorem `wlasciciel-RRRR-MM-DD-KOD` (z `--plik-zlozony`) albo
  samym identyfikatorem, gdy złożono poza programem. Identyfikator dotyczy jednego końca tytułu: ZWUA za okres
  kończący się 31.12.2026 (`wlasciciel-2027-01-01-051000`) nie zdejmuje ZWUA za okres kończący się 30.09.2027
  (`wlasciciel-2027-10-01-057000`).
- Przycisk „Przejdź” przy obu terminach prowadzi do ekranu „Osoby i umowy” (panel „Zgłoszenia ZUS”), w oknie i na
  stronie, dla JDG i spółki. Zgłoszenie składa się z kartoteki płacowej, nie z deklaracji podatkowych.
