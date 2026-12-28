# rejestr_vat

Rejestry sprzedaży i zakupu z kompletem pól wymaganych przez JPK_V7M(3)
(`eliczydlo/core/schematy_xsd/JPK_V7M(3)_schemat.xsd`).

Czysty konsument: zasilany z faktur sprzedaży i zakupu (`faktura_sprzedazy`,
`pozycja_faktury_sprzedazy`, `faktura_zakupu`) oraz z wpisów ręcznych: raportów kasy, dokumentów WEW, nabyć WNT i importu towarów, przemieszczeń i call-off. Nigdy
nie pisze do `kpir_wpis` — jedyny moduł piszący do KPIR to `kpir`.

## Ustalenia zweryfikowane wprost w schemie (nie z pamięci)

### MPP zniesione w ewidencji JPK_V7M

`JPK_V7M(3)_schemat.xsd` (obowiązuje od 01.02.2026) **nie
zawiera** elementu `MPP` ani w `SprzedazWiersz`, ani w `ZakupWiersz` — sprawdzone
grepem po całym pliku, zero wystąpień. Oznaczenie MPP w ewidencji JPK_V7M zostało
zniesione rozporządzeniem MF z 29.06.2021 (Dz.U. 2021 poz. 1179), obowiązuje od
01.07.2021 — schema (3) z 2025/2026 to potwierdza.

To jest **coś innego** niż adnotacja "mechanizm podzielonej płatności" na samej
fakturze (`P_18A` w FA(3), `faktury/fa3.py`). Obowiązek
adnotacji na fakturze i obowiązek oznaczenia w ewidencji JPK to dwa niezależne
reżimy — ten pierwszy przetrwał zniesienie drugiego. Tabele `rejestr_vat_*`
świadomie nie mają kolumny `mpp`.

### Oznaczenia dowodów — sprawdzone wprost w `TDowoduSprzedazy`/`TDowoduZakupu`

- Sprzedaż (`TDowoduSprzedazy`): `RO`, `WEW`, `FP`. `RO` to raport kasy wpisany
  przez człowieka (`rejestr_vat_raport_kasy`), `FP` to faktura do paragonu
  (`faktura_sprzedazy.faktura_do_paragonu`), `WEW` to dokument wewnętrzny.
- Zakup (`TDowoduZakupu`): `MK`, `VAT_RR`, `WEW`.
- Procedury sprzedaży w schemie: `WSTO_EE`, `IED`, `TP`, `TT_WNT`, `TT_D`,
  `MR_T`, `MR_UZ`, `I_42`, `I_63`, `B_SPV`, `B_SPV_DOSTAWA`, `B_MPV_PROWIZJA`.
  `WSTO_EE` niesie wiersz z WSTO/TBE, który zostaje w ewidencji po polskiej stawce (§ 10 ust. 4 pkt 2a
  rozporządzenia). Sprzedaż OSS (WSTO, TBE) w kraju konsumenta nie wchodzi do K_11 (§ 10 ust. 1 pkt 3
  rozporządzenia, od 1.01.2022 z wyłączeniem procedur z działu XII rozdziału 6a): wiersz zostaje bez kwot K
  (`oss_procedura`), a JPK go pomija. „W procedurze" znaczy WSTO/TBE ze stawką państwa z dnia sprzedaży
  w rejestracji OSS (`oss.sprzedaz.rejestracja_na`); sprzedaż przed rejestracją albo po jej zakończeniu idzie do K_11
  jak `np I`. Deklaracja VIU-DO jest poza rejestrem, w poleceniu `oss`. Wiersz niesie `oss_netto`: netto w złotych pozycji OSS wyjęte z K przy zasileniu (wiersze sprzed migracji 0343 mają 0). Uzgodnienie KPiR z JPK i proporcja art. 90 czytają ją z wiersza, a nie z dat rejestracji. Wiersz sprzed migracji 0343 (albo po zmianie dat bez przeliczenia) czeka na `oss przelicz-wiersze`: JPK za otwarty okres takiego wiersza nie buduje się, dopóki wiersz nie zostanie przeliczony, bo K_11 niósłby sprzedaż z procedury. Wiersz w złożonym JPK albo z wysyłką bez wyniku zostaje jak jest i trafia na listę korekty poza programem.
  Z oznaczeń procedur program zapisuje w JPK tylko `WSTO_EE` i `TP`. Pozostałych (`IED`, `TT_WNT`, `TT_D`, `MR_T`, `MR_UZ`, `I_42`, `I_63`, `B_SPV`, `B_SPV_DOSTAWA`, `B_MPV_PROWIZJA`) nie zapisuje, więc takie transakcje trzeba rozliczyć poza programem. Marży i bonów nie obsługuje. `TP` (powiązania,
  art. 32 ust. 2 pkt 1 ustawy o VAT) — kolumna `tp` istnieje, domyślnie `0`
  (nabywca będący podmiotem powiązanym ze sprzedawcą dostaje fakturę
  z `tp=1`). Znacznik
  ustawia wystawiający: `--tp` w CLI albo „Nabywca to podmiot powiązany (TP)”
  w kreatorze na stronie; kody GTU tak samo (`--gtu`, pola wyboru), sprawdzane
  `kody_gtu()` PRZED wysyłką do KSeF.

### GTU_10 — dotyczy DOSTAWY, nie usługi budowlanej

GTU_10 (§ 10 ust. 3 rozporządzenia MF z 15.10.2019 w sprawie
szczegółowego zakresu danych zawartych w deklaracjach i w ewidencji VAT)
obejmuje **dostawę** budynków, budowli i gruntów oraz ich części i udziałów w
nich (art. 43 ust. 1 pkt 10 i 10a oraz art. 113 ust. 13 pkt 1 lit. c ustawy o
VAT) — czyli sprzedaż NIERUCHOMOŚCI jako towaru.

Usługa budowlana nie jest sprzedażą nieruchomości. Faktura za usługę
budowlaną **nie ma GTU_10** i zwykle żadnego GTU (usługi budowlane nie są
w katalogu GTU_01-GTU_13). GTU_10 wystąpi wyłącznie, gdy przedmiotem
faktury jest sprzedaż samego gruntu, budynku albo budowli; program tego nie
wyklucza: `gtu` jest parametrem `zasilanie_sprzedaz()`, nie wartością na
sztywno.

### Zakup w walucie obcej (księgi spółki)

Rejestr VAT trzyma złotówki. `zasilanie_zakup(kwoty_pln=(netto, vat))` przyjmuje
kwoty już przeliczone na złote kursem dekretu zakupu; ten sam przelicznik idzie do
dekretu, więc kwota podatku w księdze i w rejestrze jest jedna. Bez `kwoty_pln`
rejestr bierze kwoty z faktury. Fakturę w walucie obcej sam przelicza kursem VAT (art. 31a), a bez tego kursu odmawia przed zapisem.

### Odliczenie VAT — pełne/częściowe/brak

Schema nie ma osobnej flagi "pełne/częściowe/brak odliczenia" — to wynika
wprost z WYSOKOŚCI kwoty w `K_41`/`K_43` względem netto zakupu w `K_40`/`K_42`.
`rejestr_vat.model.zasilanie_zakup()` koduje tę decyzję jawnie
(`prawo_do_odliczenia`):

- **pełne** — cały VAT do `K_41`/`K_43`.
- **częściowe** — `proporcja` (prewspółczynnik art. 86 ust. 2a albo
  współczynnik art. 90 ustawy o VAT) mnoży WYŁĄCZNIE kwotę VAT; netto do
  `K_40`/`K_42` zawsze w pełnej wysokości (tak liczy to schema — te pola to
  wartość netto zakupu, nie "netto proporcjonalne do prawa odliczenia").
- **brak** — `K_40`-`K_43` puste. Faktura zostaje w `rejestr_vat_zakup` dla
  audytu, ale generator `jpk.v7m` pomija taki wiersz w ewidencji zakupu —
  bez prawa do odliczenia nie ma podstawy do wykazania żadnej z tych kwot.

`K_40`/`K_41` (środek trwały) vs `K_42`/`K_43` (pozostałe towary/usługi)
wybiera parametr `srodek_trwaly`. Koszt KPiR środka o wartości początkowej
powyżej 10 000 zł (netto + VAT nieodliczony) nie idzie do kolumn kosztowych:
liczą go odpisy z ewidencji ŚT w `kpir` (art. 22d ust. 1 PIT). Do progu
włącznie koszt wchodzi jak dotąd. Ten sam próg liczy `kpir` dla każdego zakupu
z flagą środka; VAT nieodliczony w kosztach KPiR (art. 23 ust. 1 pkt 43 lit. a
tiret drugie PIT) opisuje `kpir/README.md`.

### Pojazd, proporcja i korekty (`rejestr_vat/korekty.py`)

Składniki odliczenia, które wynikają z przepisu, liczy `korekty.py`, a nie
wołający:

- **Pojazd** (art. 86a): człowiek wpisuje pojazd z zakupu poleceniem
  `korekty-vat pojazd` (`uslugi.korekty_vat.wejscie_pojazdu`). Udział 100 %
  wymaga przewozu co najmniej 10 osób łącznie z kierowcą albo wyłącznego użycia
  do działalności potwierdzonego ewidencją przebiegu; bez tego program odmawia.
  Każdy wiersz niesie rodzaj: `nabycie` (zakup pojazdu; zmiana wykorzystania daje korektę z art. 90b)
  albo `wydatek` (np. paliwo; odliczenie z wejścia, bez tej korekty).
  Pozostałe wydatki na pojazd idą z udziałem z rejestru stawek (dziś połową VAT,
  `VAT_UDZIAL_POJAZDU_MIESZANEGO`). Tabela `rejestr_vat_pojazd`
  (migracja 0164) przechowuje udział, a numer rejestracyjny albo VIN (migracja 0335) identyfikuje auto,
  bo wpis jest po fakturze. Obowiązek informacji VAT-26 (art. 86a ust. 12) ma tylko pojazd
  z udziałem 100 %, z ewidencją przebiegu i bez przewozu 10 osób (ust. 3 pkt 1 lit. b). Termin liczy `termin_vat26`,
  jeden na numer pojazdu, od pierwszego wydatku: do 25. dnia miesiąca po nim, a gdy to sobota, niedziela albo
  święto, do najbliższego dnia roboczego (art. 115 Ordynacji); nie później niż
  przesłanie JPK za ten miesiąc. Terminy idą do skrzynki i do `korekty-vat vat26`.
  Wpis pojazdu (udział 50 albo 100 %) idzie jedną drogą: `uslugi.korekty_vat.wejscie_pojazdu`.
  Ten sam udział biorą wybór „pojazd-50” w formularzach i zmiana przeznaczenia (art. 90b),
  przez `uslugi.korekty_vat.udzial_pojazdu_mieszanego`. Wpis pojazdu i wybór „pojazd-50” liczą odliczenie
  jako udział razy proporcja art. 90 (`uslugi.korekty_vat.odliczenie_pojazdu`); wybór z formularza zapisuje
  źródło `pojazd_86a` i udział przy wierszu (`udzial_pojazdu`, migracja 0452), więc korekta roczna go liczy.
  Zmiana wykorzystania pojazdu (art. 90b ust. 1 pkt 1 i 2) zapisuje odliczenie po zmianie razy proporcję z chwili
  nabycia (ust. 5), więc działa także przy proporcji poniżej 100 %, a sprzedaż zwolniona w roku zmiany jej nie blokuje.
  Korekta idzie w deklaracji za miesiąc zmiany, a przy JPK kwartalnym za ostatni miesiąc kwartału. Bez metody JPK
  w profilu program odmawia. Zmiana na brak odliczenia idzie torem art. 91 ust. 7 i odmawia, bo tej korekty dla pojazdu
  program jeszcze nie liczy.
  Szacunek proporcji z art. 90 ust. 8 podaje człowiek (`korekty-vat pojazd --szacunek`, przy wyborze z formularza
  `--proporcja-szacunkowa`), tylko gdy program proporcji nie zna: obrotu roku poprzedniego nie ma albo jest
  poniżej 30 000 zł, albo w roku poprzednim jest „np I” obok zwolnionej. Zakup z częściowym odliczeniem sprzed migracji 0407 bez źródła
  dostaje je przez `korekty-vat zrodlo uzupelnij` (`uslugi.korekty_vat.uzupelnij_zrodlo_proporcji`), która zmienia
  pole źródła (i zdejmuje udział `nieznany`): kwoty, proporcja i prawo zostają, a zapis idzie do dziennika zdarzeń.
  Program nie ma wyboru „pojazd tylko do sprzedaży opodatkowanej” (art. 90 ust. 1): każdy pojazd liczy się z proporcji art. 90,
  więc przy pojeździe używanym tylko do sprzedaży opodatkowanej K_44 na minus może wyjść za duża i trzeba ją sprawdzić ręcznie. Wpis pojazdu z prawem `brak` (proporcja 0 %) daje korektę
  na plus, a wiersz zakupu bez wpisu pojazdu z prawem `brak` to zakup bez prawa i korekty nie ma.
- **Proporcja** (art. 90 ust. 3 i 4): `proporcja_art90` dzieli obrót z prawem
  do odliczenia przez obrót ogółem i zaokrągla w górę do pełnego procenta.
  `uslugi.korekty_vat.proporcja_roku` liczy ją z rejestru sprzedaży roku
  poprzedniego. Z prawem: K_13 (0 %), K_15, K_17, K_19 (stawki), K_21 (WDT),
  K_22 (eksport), netto raportów kasy (RO) bez zwolnionych, sprzedaż OSS w procedurze (WSTO, TBE) i „np II” (K_12, art. 100 ust. 1 pkt 4, który jest też w K_11).
  Bez prawa: K_10 (zw) i zw z raportu kasy. „np I” to K_11 bez K_12: dawałoby prawo tylko przy
  czynności opodatkowanej w kraju (art. 86 ust. 8 pkt 1), a tego program nie wie.
  Bez zwolnień w roku wlicza się z prawem; przy zwolnieniach proporcji nie liczy
  i odmawia z komunikatem. Gdy nie ma zwolnień ani w roku poprzednim, ani w bieżącym, proporcja to 100 %
  z danych (art. 90 ust. 3), a nie szacunek z ust. 8: zwolnienie pojawiające się później w roku wyrówna korekta roczna. Sprzedaż SME (zwolnienie w innym państwie UE, art. 113b) nie ma żadnej kolumny K:
  wiersz zostaje bez kwot. Zw do nabywcy spoza Polski bez zapisanego XML odmawia zasilenia, bo nie wiadomo,
  czy to SME. Obrót poniżej
  30 000 zł albo brak obrotu to proporcja wyliczona szacunkowo z ust. 8 (zawiadomienie
  do 25. dnia następnego miesiąca): program go nie wylicza, a `korekty-vat proporcja`
  tylko to mówi. Wyłączenia z ust. 5 i 6 program nie zna, więc wchodzą do obrotu
  w pełnej wysokości. Ust. 10 pkt 1 (100 %: proporcja powyżej 98 %, nieodliczony
  VAT w roku poniżej 10 000 zł) i pkt 2 (0 %: proporcja nie wyższa niż 2 %) to
  prawo podatnika: `korekta_proporcji_ust10` podaje wartość, którą przepis
  dopuszcza, i nic nie zmienia sama.
- **Art. 91 ust. 7e (nieliczone w tym kroku)**: podatnik, który korzysta ze zwolnień
  z art. 43 ust. 1 pkt 3, art. 113 ust. 1 albo art. 113a ust. 1, “może” skorygować
  podatek naliczony za pozostały okres korekty w deklaracji za ostatni okres, w którym
  był czynnym podatnikiem VAT. To prawo, nie obowiązek. Kwota zależy od pozostałego
  okresu korekty środka (ust. 7a, rozkład K_44) i od wyboru podatnika, którego program
  nie zna. Program tej korekty nie wpisuje i nie liczy.
- **Korekta środka trwałego** (art. 91 ust. 2, 3, 7a, 7b i 7c): człowiek wpisuje zmianę
  prawa do odliczenia poleceniem `korekty-vat zmiana-przeznaczenia` (tabela
  `rejestr_vat_zmiana_przeznaczenia`, migracja 0164). Okres korekty to 5 lat od roku
  oddania do użytkowania, a 10 lat dla nieruchomości i prawa wieczystego użytkowania
  gruntu (art. 91 ust. 2 zdanie pierwsze; obie długości w rejestrze reguł
  `podatki/rejestr_regul.py`). Rok oddania to pierwszy rok okresu. Zmiana
  koryguje tylko lata okresu nie wcześniejsze niż rok zmiany. Roczna rata to jedna
  piąta (dziesiąta) VAT, każda w pierwszym okresie roku następnego, w K_44 (zmniejszenie
  prawa daje kwoty ze znakiem minus). Rok oddania bierze się z ewidencji środka
  (`data_przyjecia`); bez ewidencji podaje go człowiek (`--rok-oddania`). Rodzaju
  środka (`--nieruchomosc tak|nie`) ewidencja nie niesie, więc człowiek podaje go zawsze,
  poleceniem `korekty-vat dane-srodka` (okno i strona mają ten sam zapis) albo przy zmianie
  przeznaczenia. Dane zapisuje tabela `rejestr_vat_srodek_korekty` (migracja 0204). Zmiana
  przeznaczenia z innymi danymi niż zapisane to odmowa, bo korekty liczą się z jednych danych. Bez danych odmowa,
  nie wartość domyślna.
  Korekta z proporcji (zakup z częściowym odliczeniem ze źródłem art. 90 ust. 4 albo 8, środek trwały; art. 91 ust. 1
  i 3): za każdy rok k od roku oddania Y do Y+4 (do Y+9 dla nieruchomości) liczy się różnicę odliczenia tego roku, czyli
  nieodliczony VAT przy proporcji roku k minus przy proporcji zakupu, a w pierwszym okresie roku k+1 wchodzi jej jedna
  piąta (dziesiąta). Ostatni rok bierze resztę zaokrągleń, więc przy stałej proporcji suma części równa się całości co do
  grosza. Rok bez obrotu nie ma proporcji: jego część to pozycja do wyjaśnień w okresie, w którym by weszła. Samochód będący
  środkiem trwałym (wpis pojazdu w `rejestr_vat_pojazd` albo udział zapisany przy wierszu) liczy się z udziałem z art. 86a
  ust. 1: proporcja roku razy udział, także przy prawie pełnym. Art. 90b tu nie wchodzi, bo dotyczy zmiany wykorzystania,
  a nie proporcji. Środek z udziałem pojazdu `nieznany` (migracja 0452) albo ze źródłem `pojazd_86a` bez zapisanego udziału
  nie dostaje kwoty, tylko jedną pozycję do wyjaśnień w pierwszym okresie roku po zakupie. Zakup z połową VAT
  i zapisanym udziałem 50 % (bez wpisu pojazdu) liczy się w K_45 jak każdy wiersz z udziałem. Pozycja do wyjaśnień dla korekty
  z proporcji (udział nieznany, brak danych środka, zmiana przeznaczenia, zbycie) powstaje tylko wtedy, gdy korekta może być
  różna od zera: różnica proporcji albo rok bez obrotu. Gdy proporcja roku równa się wstępnej, pozycji nie ma. Brak danych
  środka (rok oddania albo rodzaj) daje pozycję w pierwszym okresie każdego roku od roku po zakupie, gdy różnica za rok
  poprzedni jest niezerowa albo nieznana: bez rodzaju przez najdłuższe 10 lat (art. 91 ust. 2), z rodzajem przez okres z
  tego rodzaju. Uzupełnienie danych zastępuje pozycje wyliczoną kwotą. Zbyty środek po roku zbycia pozycji nie daje. Przy udziale
  nieznanym zera nie da się stwierdzić (zapisana proporcja to już kwota po udziale), więc pozycja zostaje.
  Środek z WNT albo importu towarów z częściowym prawem liczy się tym samym wzorem z danych wpisanych poleceniem
  `korekty-vat dane-srodka-nabycia` (rok oddania, miesiąc, rodzaj); bez nich albo przy udziale `nieznany` idzie do wyjaśnień
  (rodzaj `srodek_nabycia`) bez kwoty K_44.
  Zbycie środka z ewidencji z częściowym odliczeniem, a samochodu z wpisem pojazdu także z pełnym, idzie do wyjaśnień w
  miesiącu zbycia (rodzaj `zbycie_w_okresie_korekty`), bez kwoty. Po sprzedaży (przyczyna `S` albo wkład niepieniężny `N`)
  wszystkich środków z faktury o wartości początkowej powyżej 15 000 zł program nie nalicza części rocznych za rok
  sprzedaży i lata następne: korekta za ten okres jest jednorazowa (art. 91 ust. 4 i 5), a program jej nie liczy. Przy
  innej przyczynie zbycia części roczne liczą się dalej.
  Korekta roczna K_45 bierze wyłącznie zakupy bez środków trwałych, a ta wyłącznie środki trwałe. Poprawka
  danych (`korekty-vat dane-srodka` przy wpisanych danych) przechodzi, dopóki JPK od tego okresu nie jest złożony, nie
  ma wysyłki bez wyniku i faktura nie ma zmiany przeznaczenia; ślad w dzienniku ma dane przed i po.
  Środek o wartości początkowej do 15 000 zł (netto plus VAT nieodliczony) ma korektę
  jednorazową z ust. 7b i 7c, bez okresu wieloletniego. Liczy się tylko zmiana wyłączna:
  na czynności opodatkowane (`--prawo pelne`) albo na zwolnione lub niepodlegające
  (`--prawo brak`). Zmiana częściowa (`czesciowe`) odmawia, bo jej korekta liczy się rocznie
  z ust. 1 i 2 zdanie trzecie. Korekta to różnica udziałów razy cały VAT z zakupu, w deklaracji
  za okres zmiany: miesiąc, a przy JPK_V7K kwartał, do którego miesiąc należy, bo
  harmonogram JPK sumuje miesiące kwartału. Kwota jest, gdy zmiana wypada w miesiącu, który
  kończy 12 miesiący od końca okresu rozliczeniowego oddania (u kwartalnego od końca kwartału)
  albo wcześniej. Później korekty nie ma, a zmiana i tak zapisuje stan (ust. 7c). Miesiąc oddania bierze się z ewidencji (`data_przyjecia`), a bez
  niej podaje go człowiek (`--miesiac-oddania`). Rodzaju nieruchomości przepis przy tej
  wartości nie pyta, więc program go nie wymaga. Zmiana przed miesiącem oddania nie ma
  podstawy w ust. 7c (termin liczy się od oddania) i odmawia. Brak profilu, z którego wiadomo, czy podatnik jest miesięczny, czy kwartalny,
  odmawia, bo od tego zależy koniec okresu. Przy wartości powyżej 15 000 zł zmiana w roku
  wcześniejszym niż rok oddania odmawia (kod `korekty.zmiana_przed_oddaniem`): okres z ust. 2 liczy
  się od roku oddania, a program tej korekty nie liczy. Kwoty wchodzą do JPK przez `jpk.dane.zbierz`.
- **Ulga na złe długi wierzyciela** (art. 89a ust. 1): `korekty-vat
  ulga-zle-dlugi` stosuje ulgę do faktury sprzedaży po 90 dniach od terminu
  płatności, gdy faktura nie jest zapłacona w całości. Ulga obejmuje część niezapłaconą (liczą się wyciąg, gotówka i ręczne wpisy). Korekta idzie ze znakiem minus do pól stawki faktury (23 %: K_19 i K_20; 8 %: K_17 i K_18; 5 %: K_15 i K_16)
  w okresie z `okres_ulgi_zle_dlugi`; zapłata późniejsza daje
  plus w okresie zapłaty (art. 89a ust. 4). Tabela `rejestr_vat_zle_dlugi`
  (migracja 0165).
- **Korekta nabywcy** (art. 89b ust. 1 i 4): faktura zakupu bez zapłaty w 90 dni
  od terminu daje K_46 ze znakiem minus w okresie minięcia 90 dni; zapłata później
  daje K_47 w okresie zapłaty. Wylicza się sama z dat i dopasowań, bez wpisu
  człowieka. Skrzynka pracy pokazuje każdą taką korektę w okresie jako pozycję
  „Korekta art. 89b” z terminem wysyłki JPK_V7M za ten okres.
- **Zmiana przeznaczenia towaru innego niż środek trwały** (art. 91 ust. 7b do
  7d): `zmiana_przeznaczenia` odmawia (kod `korekty.nie_srodek_trwaly`), bo program
  liczy korektę tylko dla środka trwałego (ust. 7a i 7b, 7c).

### Okres odliczenia zakupu z KSeF

Dzień wpływu zakupu z KSeF to dzień przydzielenia numeru KSeF (`data_nadania_numeru`, art.
106na ust. 3 ustawy o VAT), a nie moment przyjęcia do systemu. Okres odliczenia to późniejszy
z miesiąca wpływu i miesiąca wykonania (`data_wykonania`: P_6, a przy OkresFa koniec P_6_Do;
bez obu wykonanie w dniu wystawienia). Wykonanie kilka okresów po wpływie nie odmawia wpisu: prawo
powstaje w okresie wykonania (art. 86 ust. 10), a art. 86 ust. 11 dotyczy tylko odliczenia
spóźnionego. Zakup spoza KSeF zostaje przy dniu przyjęcia.

## WNT, import towarów (art. 33a) i dowody wywozu

Moduł `nabycie.py` i tabele `rejestr_vat_nabycie_towarow` (migracja 0167) oraz
`dowod_wdt_eksportu` (migracja 0168). Wiersz nabycia powstaje z ręcznie wpisanych
danych dokumentu (faktura dostawcy z UE, zgłoszenie celne), bo faktury z UE nie ma
w KSeF. Jeden wiersz niesie obie strony rejestru:

- WNT: sprzedażowa K_23 (podstawa) i K_24 (podatek), zakupowa K_42/K_43. Dostawca z numerem
  VAT UE z kraju UE; bez niego odmowa.
  Kwota po kursie NBP z dnia poprzedzającego obowiązek; obowiązek jak przy WDT
  (`podatki.momenty.obowiazek_wdt`).
- import art. 33a: K_25/K_26 i K_42/K_43 z IMP=1; numer zgłoszenia celnego w
  `dowod`, `NrKontrahenta` = `BRAK`. Obowiązek z dnia dopuszczenia.

Prawo do odliczenia VAT z nabycia wybiera człowiek przy zapisie WNT i importu (`--odliczenie`). Zmiana po zapisie
(`rejestr-vat nabycie-odliczenie`) obejmuje cały dokument: pozostałe stawki tej samej faktury i korekty, każda z VAT-em
liczonym z własnego podatku. Ewidencja zakupu bierze VAT ze wszystkich wierszy grupy, a wiersz z prawem `brak` wypada przed grupowaniem.

- `pelne`: cały VAT do K_43.
- `pojazd-50`: udział z rejestru stawek (dziś połowa VAT, bo pojazd przy użyciu mieszanym, art. 86a ust. 1) razy
  proporcja z art. 90 roku odliczenia. Liczy to ta sama funkcja co wpis pojazdu (`uslugi.korekty_vat.odliczenie_pojazdu`).
  Przy proporcji 80 % i VAT 230,00 zł odliczone jest 92,00 zł. Bez sprzedaży zwolnionej w obu latach proporcja to
  100 %, więc odlicza się sam udział: VAT 230,00 zł daje 115,00 zł. Gdy program proporcji nie zna, czyli przy
  sprzedaży zwolnionej i obrocie roku poprzedniego zerowym albo poniżej 30 000 zł, potrzebuje szacunku
  (`--proporcja-szacunkowa`), bez niego odmawia.
  Udział zapisuje się przy wierszu (`udzial_pojazdu` w `rejestr_vat_zakup` i `rejestr_vat_nabycie_towarow`,
  migracja 0452), a korekta roczna art. 91 ust. 1 liczy od niego. Wiersz sprzed migracji z częściowym prawem bez
  zapisanego udziału dostaje `nieznany`: korekta go nie liczy, tylko pokazuje przy korekcie jako pozycję do wyjaśnienia.
  Źródło zapisu to `pojazd_86a`, także przy szacunku.
- `proporcja-art90`: proporcja z art. 90 ust. 3 i 4, czyli obrót roku poprzedniego. Gdy obrotu nie ma albo jest
  poniżej 30 000 zł i nie ma danych na 100 %, proporcję szacunkową (art. 90 ust. 8) podaje podatnik w
  `--proporcja-szacunkowa`, np. 0,6 (źródło `szacunek_ust8`); bez niej program odmawia: nie zgaduje. Profil
  podatkowy nie przechowuje proporcji, więc jedyne źródło to ten obrót.
- Proporcja szacunkowa przy znanej proporcji odmawia (art. 90 ust. 9, obrót niereprezentatywny, program nie
  obsługuje), a przy `pelne` i `brak` też.
- Sprzedaż roku poprzedniego z „np I” obok zwolnionej: program nie zna proporcji i odmawia
  (`korekty.np_bez_wskazania`). Odmowa mówi, co zrobić: poprawia się tylko faktura błędnie oznaczona
  (usługa z art. 28b dla podatnika zidentyfikowanego do VAT UE, art. 100 ust. 1 pkt 4), a w pozostałych
  przypadkach podaje się szacunek jako proporcję z obrotu roku poprzedniego, policzoną z art. 90 ust. 3,
  z sprzedażą poza krajem w liczniku, jeżeli w kraju dawałaby prawo (art. 86 ust. 8 pkt 1). Ten szacunek
  przyjmują `pojazd-50` i `proporcja-art90`. Bez szacunku odmowa trwa. Korekta roczna i odczyt
  `korekty-vat proporcja` pokazują tę odmowę bez tej rady.
- `brak`: nic do K_43 (art. 88).

Netto idzie zawsze w pełnej wysokości, a do VAT naliczonego tylko odliczona część VAT, jak
przy zakupie (`rejestr_vat.model.vat_nieodliczony`). Dla środka trwałego netto do K_40, VAT do K_41;
dla pozostałych towarów netto do K_42, VAT do K_43. Wybór środka trwałego (`--srodek-trwaly tak|nie`,
to samo w oknie i na stronie) jest obowiązkowy przy zapisie. Przy `brak` wiersz nie wchodzi do
K_40-K_43 wcale. Podatek należny (K_24, K_26) nie zmienia się. Brak wyboru prawa albo środka to odmowa zapisu.

Wiersz zakupu zapisany dla dekretu, który potem stornowano, poprawia się ponownym zadekretowaniem
(`ksiegi dekret storno`, potem `ksiegi dekret zakup`). Prawo, proporcja i znacznik środka trwałego idą
do wiersza, para K_40/K_41 albo K_42/K_43 zostaje, a druga się zeruje. Zmiana trafia do dziennika
(`rejestr_vat_zakup_popraw_odliczenie`, wartości przed i po). Poprawa odmawia, gdy faktura ma wpis KPiR,
środek w ewidencji, korektę przeznaczenia albo wiersz pojazdu, gdy JPK niosący wiersz jest złożony albo
wysyłka na bramkę produkcyjną za ten okres nie ma wyniku (wtedy najpierw rozstrzygnij wysyłkę). JPK_V7K za
pierwszy albo drugi miesiąc kwartału niesie tylko swoją ewidencję, więc nie blokuje wiersza z innego
miesiąca; deklarację kwartalną niesie plik za ostatni miesiąc kwartału. Bez stornowanego dekretu sprzeczny
wiersz to odmowa, bez zmiany wiersza.

Wiersz zapisany przed migracją 0206 nie ma prawa do odliczenia. JPK za jego okres odmawia,
bo bez wyboru nie wiadomo, czy i ile VAT wchodzi do K_43. Wiersz zapisany przed migracją 0321 nie ma
wyboru środka trwałego (NULL), więc JPK za jego okres też odmawia, zanim cokolwiek wpisze do K_40-K_43.
Uzupełnienie obu wyborw naraz: `rejestr-vat nabycie-odliczenie --id N --odliczenie … --srodek-trwaly tak|nie`
(to samo w oknie i na stronie).
Informacja VAT-UE nie zależy od prawa do odliczenia i nie odmawia z tego powodu.

Stawka 23, 8 albo 5 % wynika z rodzaju towaru i wpisuje ją użytkownik; inne
stawki są odmową. Kurs i numer tabeli A podaje użytkownik. Program nie pobiera ich tu sam; propozycję daje `kurs nbp WALUTA --data RRRR-MM-DD`.
Bez nich dla waluty innej niż PLN odmowa.

Kilka stawek w jednym dokumencie (np. 23 % i 5 % na fakturze z UE): osobny wiersz na stawkę, bo klucz
unikalny to rodzaj, kontrahent, dowód i stawka wśród wierszy niewycofanych (migracja 0476). Druga stawka musi mieć te same daty,
walutę, kurs i prawo do odliczenia, inaczej odmowa (`rejestr_vat.nabycie_dokument`). JPK łączy wiersze
jednego dokumentu w jeden wiersz z sumami (`nabycie.zgrupuj_dokumenty`); VAT-UE sumuje je po kontrahencie.
Zmiana prawa do odliczenia obejmuje cały dokument, a znacznik środka trwałego tylko wskazany wiersz z jego korektami.
Stawki będące środkiem trwałym i pozostałe mają w ewidencji zakupu osobne wiersze (K_40/K_41 i K_42/K_43).
Gdy pierwsza stawka nie ma daty zapłaty, odmowa podaje polecenie `nabycie-odliczenie` z prawem, znacznikiem środka
trwałego i udziałem z jej wiersza, a nie z drugiej stawki. Ten sam wybór jest na ekranie VAT-UE w oknie i na stronie.

Korekta nabycia (`rejestr-vat nabycie-korekta --id N --dowod NOTA --data-wystawienia RRRR-MM-DD --kwota K
--przyczyna-od-wystawienia tak|nie [--data-przyczyny RRRR-MM-DD]`, to samo w oknie i na stronie): wiersz z kwotami
ujemnymi tej samej stawki, kontrahenta, prawa do odliczenia i znacznika środka trwałego co nabycie pierwotne, z numerem
noty. Okres korekty wyznacza dzień powstania przyczyny obniżenia (art. 30a ust. 1a ustawy o VAT), a nie data noty:
`tak` (przyczyna istniała od wystawienia nabycia, pomyłka od początku) zostawia korektę w okresie nabycia,
`nie` wymaga `--data-przyczyny` między obowiązkiem nabycia a datą noty. Brak odpowiedzi to odmowa
(`rejestr_vat.nabycie_korekta_przyczyna`). Korekta w walucie obcej idzie po kursie i tabeli nabycia pierwotnego
(art. 31b ust. 1). Limit liczy się w walucie nabycia (suma korekt w walucie nie przekracza kwoty nabycia), a nota,
która zamyka tę kwotę do zera, dostaje netto i VAT równe pozostałym złotym, więc suma korekt zgadza się co do grosza.
Nota wcześniejsza niż wystawienie nabycia pierwotnego albo z przyszłości odmawia (`rejestr_vat.nabycie_korekta_data_noty`).
W VAT-UE korekta należy do okresu nabycia pierwotnego, więc po złożeniu informacji zmienia ją VAT-UEK.
Korekta do okresu z złożonym JPK
wymaga `--potwierdzam-korekte-jpk` (zob. niżej). Okres ze złożonym JPK, albo wysłany bez wyniku, odmawia wpisu
wszelkiego nowego wiersza nabycia (WNT, import, korekta) z kodem `rejestr_vat.nabycie_okres_zlozony`. Potwierdzenie
(`--potwierdzam-korekte-jpk`, pole w oknie i na stronie) przepuszcza wiersz, a wynik mówi, że korektę ewidencji składa się
w ciągu 14 dni (art. 109 ust. 3e ustawy o VAT). Zdanie podaje `jpk wyslij`, gdy wysyłka idzie z programu, a w przeciwnym
razie mówi o podpisie i wysyłce poza programem. Błędne nabycie z takiego okresu wycofuje się bez potwierdzenia
(`rejestr-vat nabycie-wycofaj`), a poprawne wpisuje się potem z potwierdzeniem.
Usunięcie nabycia zapisanego po błędzie (`rejestr-vat nabycie-usun --id N`) działa tylko wtedy, gdy za okres
nie złożono JPK ani (przy WNT) informacji VAT-UE i nie ma wysyłki bez wyniku (`rejestr_vat.nabycie_po_zlozeniu`).
Wpisu wycofanego ani nabycia z korektami (także wycofanymi, bo wskazują jego `id`) usunąć się nie da. Pełny
wiersz idzie do dziennika (`rejestr_vat_nabycie_usuniete`). Po złożeniu okresu, przy korektach i dla dowodu
wywozu służy wycofanie (niżej). Nabycie z aktywnymi korektami wycofuje się dopiero po wycofaniu korekt
(`rejestr_vat.nabycie_korekty`), a nabycia wycofanego nie da się skorygować.

Data otrzymania dowodu nie może być z przyszłości (`rejestr_vat.dowod_przyszla_data`) ani wcześniejsza niż
dostawa z faktury (`rejestr_vat.dowod_data`). Dowód wywozu (`dowod_wdt_eksportu`) i stawka krajowa (`stawka_krajowa_pozycji`, migracja
0285; wcześniej jedna stawka na fakturę w `stawka_krajowa_wywozu`, migracja 0146). Przy każdym wpisie stawki program pyta o cenę pozycji (`netto` albo `brutto`, migracja 0341): brutto
wyciąga podstawę z kwoty z podatkiem (1230 zł brutto, 23 %: podstawa 1000 zł, VAT 230 zł). Dostawa WDT albo
eksportu (`0 WDT`, `0 EX`) wykazuje się ze stawką 0 % w okresie,
w którym dowód przyszedł przed terminem deklaracji za ten okres (`nabycie.termin_deklaracji`:
25. dzień następnego miesiąca, przesunięty na dzień roboczy). WDT i eksport wykazują się w miesiącu powstania obowiązku także przy kwartalnym rozliczeniu (objaśnienia do JPK, część II pkt 13), a termin dowodu zostaje terminem deklaracji za kwartał. Bez takiego dowodu dostawa
idzie do okresu następnego: WDT przy okresie miesięcznym do kolejnego po następnym (art. 42
ust. 12 pkt 2 ustawy o VAT), WDT przy okresie kwartalnym i eksport do następnego (art. 42 ust.
12 pkt 1, art. 41 ust. 7). Tam dowód przed terminem tego okresu daje 0 %, a brak dowodu
stawkę krajową (art. 41 ust. 7a). Stawki krajowej program nie zna, więc wpisuje ją człowiek
(`rejestr-vat stawka-krajowa`). Stawka jest na każdej pozycji `0 WDT` albo `0 EX` z osobna, bo zależy od
towaru (art. 42 ust. 12 pkt 1 i 2 ustawy o VAT); pozycje innych stawek w tej samej fakturze jej nie dostają.
Jedna stawka na całą fakturę (`--stawka`) to skrót, który wpisuje tę stawkę przy każdej takiej pozycji;
`--pozycja ID=STAWKA` podaje stawkę dla każdej pozycji osobno. Brak stawki dla którejś pozycji wywozu
odmawia zapisu całej faktury. Gdy za okres dostawa wchodzi ze stawką krajową i stawki dla pozycji nie ma, plik JPK za ten okres nie powstaje (`jpk.brak_stawki_krajowej`), a komunikat podaje numer faktury i polecenie `rejestr-vat stawka-krajowa`; VAT-UE tej dostawy nie odmawia, bo nie niesie stawki krajowej.
Bez stawki i bez `--stawka` albo `--pozycja` polecenie tylko pokazuje listę pozycji faktury (id, nazwa,
netto, stan stawki), tę samą co okno i strona; nic nie zapisuje.
Stawka wpisana przed pytaniem o cenę pozycji (migracja 0341 oznacza takie wiersze flagą `do_potwierdzenia`) wraca do
potwierdzenia, bo nie wiadomo, czy cena była netto, czy brutto. Plik JPK za okres z taką dostawą nie powstaje
(`jpk.brak_stawki_krajowej`), dopóki jej nie potwierdzisz: stoi w skrzynce jako „Stawka krajowa do potwierdzenia”. Podpowiedź
ma obecne stawki: `--stawka`, gdy pozycje mają jedną stawkę, a `--pozycja ID=STAWKA` dla każdej pozycji, gdy się różnią; zawsze z `--cena netto|brutto`.
VAT-UE dostaje za nią uwagę bez wzmianki o JPK, bo nie niesie stawki krajowej.
Kwoty krajowe liczą się z kwoty wiersza rejestru (`k_21` albo `k_22`), nie z pełnych wartości pozycji. Dla faktury
rozliczeniowej (ROZ) wiersz niesie resztę po zaliczkach (art. 106f ust. 3 ustawy o VAT). Przy kilku stawkach
kwota dzieli się proporcją wag grup (stawka, cena brutto), reszta groszowa idzie do ostatniej grupy, a VAT
liczy się raz na stawkę, do K_15-K_20. Wagi to netto pozycji korzenia, a dla korekty różnice jej par przed i po,
każda z pozycji korzenia po stawce towaru. Przykład: ROZ 600 zł po zaliczce 400 zł przy eksporcie 1000 zł, stawka 23 %:
K_19 = 600,00, K_20 = 138,00.

Łańcuch dostawy (korzeń i korekty typu 1 albo 2, także korekty korekt) to jedna dostawa WDT albo eksportu:

- każda faktura łańcucha z K_21 albo K_22 (korzeń i każda korekta) daje osobny wiersz ewidencji z własnym numerem
  i datą; korekta nie nadpisuje wiersza korzenia;
- okres i termin dowodu wywozu biorą się z korzenia (typ 1 wraca do okresu korzenia, także gdy korekta jest
  w późniejszym miesiącu);
- dowód jest jeden na łańcuch: najwcześniejsza data aktywnego dowodu danego rodzaju w całym łańcuchu. Brak
  dowodu na korzeniu i na korekcie oznacza brak dowodu dla wszystkich ogniw;
- stawka krajowa jest cechą towaru: wpisuje się ją na fakturze pierwotnej (`rejestr-vat stawka-krajowa --faktura
  KORZEN`). Wpis na korekcie odmawia. Stawkę krajową bierze się z pozycji korzenia: korekta z nową wartością pozycji
  dostaje stawkę tej pozycji, a jej pary przed i po muszą się dopasować do pozycji korzenia po treści (nazwa,
  ilość, jednostka, cena, netto, stawka). Brak dopasowania to odmowa z numerem korekty, bez zgadywania;
- korekta typu 2 zmienia podstawę w miesiącu swojego wystawienia M i ma stawkę dostawy. Gdy korzeń wychodzi z 0 %
  (także po dowodzie otrzymanym po terminie, art. 42 ust. 12a), korekta też ma 0 %, w późniejszym z okresów M i okresu
  wykazania korzenia. Bez 0 % idzie ze stawką krajową w późniejszym z okresów M i okresu, w którym korzeń wykazuje się bez
  dowodu (art. 29a ust. 17 i art. 42 ust. 12 ustawy o VAT);
- korekta, która jedną stawkę krajową podnosi, a drugą obniża, dzieli się według różnic pozycji po kursie faktury, także
  gdy suma zmian wynosi 0. Z kilku jednakowych pozycji faktury bierze się dowolną, jeśli mają tę samą stawkę krajową.
  Ta reguła to wykładnia do potwierdzenia przez księgowego.

WDT z dowodem przychodzącym po terminie okresu powstania obowiązku (art. 42 ust. 12a):

- dowód przed terminem okresu powstania: 0 % w tym okresie, bez korekty;
- dowód po terminie okresu powstania, a przed terminem okresu następnego (dla WDT przy okresie
  miesięcznym: kolejnego po następnym): 0 % wraca do okresu powstania korektą, a okres następny
  nie dostaje dostawy. Przykład: WDT 50 000 zł z 15.01.2027, dowód 10.03.2027. Korekta stycznia
  z P_21 = 50 000 zł, w marcu brak dostawy;
- dowód po terminie okresu następnego: okres następny już wykazał stawkę krajową (art. 42
  ust. 12 pkt 1 i 2). Korekta 0 % wraca do okresu powstania, a korekta okresu następnego
  usuwa z niego stawkę krajową, żeby dostawa była wykazana raz. Skrzynka pokazuje obie korekty.
  Przykład: WDT 50 000 zł z 15.01.2027, JPK miesięczny, dowód 10.05.2027 (termin za marzec
  26.04.2027). Marzec przed dowodem ma K_19 50 000 zł i K_20 11 500 zł; po dowodzie korekta
  stycznia z P_21 = 50 000 zł, a JPK za marzec nie zawiera tej dostawy.

Dowód po terminie pliku miesiąca powstania, ale przed terminem kwartału (podatnik kwartalny): korekta tego pliku; dla WDT także VAT-UE za ten miesiąc, a jeśli była już złożona, korekta VAT-UEK. Eksport z dowodem po terminie okresu następnego zostaje w tym okresie ze stawką krajową,
a korektę 0 % wskazuje skrzynka za miesiąc otrzymania dowodu (art. 41 ust. 9). Program korekty nie
generuje sam; pokazuje ją w skrzynce pracy razem z brakiem dowodu (z terminem) i brakiem stawki krajowej. Usługa np II z tej samej faktury (k_12) liczy się w miesiącu wiersza, także bez dowodu WDT. Informacja VAT-UE liczy WDT z łańcucha w okresie transakcji
pierwotnej: korekta zostaje w okresie korzenia, a bez dowodu na łańcuch wypada z informacji i trafia do wykluczeń
z numerem faktury.

Wejście: `rejestr-vat nabycie-wnt`, `rejestr-vat nabycie-import`, `rejestr-vat nabycie-odliczenie`,
`rejestr-vat import-uslug-odliczenie`, `rejestr-vat dowod-wdt`, `rejestr-vat stawka-krajowa`, `rejestr-vat nabycie-korekta`,
`rejestr-vat nabycie-usun`, `rejestr-vat nabycie-wycofaj` i `rejestr-vat dowod-wycofaj` w CLI. W oknie i na stronie „VAT-UE” są
te same formularze, o tej samej funkcji (`uslugi.towary_ue`, reguła 4 `AGENTS.md`). Wyjątek: prawo do odliczenia importu usług ustawia się w „Faktury zakupu”.

Wycofanie wpisu z błędem: `rejestr-vat nabycie-wycofaj --id ID --uzasadnienie TEKST` i
`rejestr-vat dowod-wycofaj --faktura ID --uzasadnienie TEKST` (okno i strona wołają te same funkcje).
Wiersz zostaje w tabeli z `wycofane_dnia` i uzasadnieniem, a ślad idzie do dziennika w tej samej transakcji.
Wycofany wpis nie wchodzi do VAT-UE, JPK, rejestru, korekt ani do listy brakujących dowodów; ten sam numer
dokumentu można wpisać od nowa (częściowe UNIQUE na wiersze nieskreślone, migracja 0356, ze stawką od 0476).
Działa także po złożeniu okresu: korektę VAT-UEK składa się ręcznie, program jej nie wysyła. Korektę JPK wysyła program,
gdy wysyłka idzie z programu; w pozostałych przypadkach składa się ją poza programem.
Data otrzymania dowodu nie może być z przyszłości. `nabycie-usun` zostaje dla pomyłki przed złożeniem: usuwa
wiersz z rejestru, a jego pełna treść zostaje w dzienniku (`rejestr_vat_nabycie_usuniete`).
## Import usług spoza KSeF: dzień obowiązku i dwa kursy

- Dzień obowiązku podatkowego to wcześniejsza z dat wykonania usługi i zapłaty (art. 19a ust. 1 i 8 ustawy o VAT; `podatki.momenty.data_obowiazku_vat`). Od niego zależy okres JPK_V7M (K_29/K_30 i K_42/K_43) i dzień kursu VAT: ostatni dzień roboczy przed nim (art. 31a ust. 1).
- Kurs kosztu PIT to kurs z dnia roboczego przed wystawieniem (art. 11a ust. 2 ustawy o PIT), a wpis KPiR tego importu idzie w miesiącu wystawienia. Oba kursy są zapisane osobno: `faktura_zakupu.kurs_nbp` (PIT) oraz `kurs_vat` (VAT, także w obu wierszach rejestru VAT).
- Od obowiązku z 1.01.2027 program pyta o zwolnienie u usługodawcy (art. 43 ust. 1 albo art. 113a ust. 1). „Tak” to art. 17 ust. 1k ustawy o VAT: nie ma wierszy importu w rejestrze ani w JPK_V7M, a koszt w KPiR zostaje.
- Prawo do odliczenia VAT z importu wybiera się przy zapisie faktury: `pelne`, `pojazd-50`
  (udział z rejestru, dziś połowa VAT, razy proporcja z art. 90, art. 86a), `proporcja-art90` (proporcja z art. 90
  z obrotu roku poprzedniego, zaokrąglona w górę) albo `brak` (art. 88). Od tego zależy K_43 (VAT naliczony), a K_42 to
  podstawa; przy `brak` K_42 i K_43 są puste. Należny VAT (K_29/K_30) się nie zmienia.
  Przykład: import 10 000 zł netto, 23 %, należny 2 300 zł; proporcja 40 % daje naliczony 920 zł.
- Faktura zapisana bez prawa (sprzed migracji 0216) blokuje JPK za swój okres komunikatem odmowy.
  Uzupełnia się ją przez `rejestr-vat import-uslug-odliczenie --faktura ID --odliczenie …`, w oknie („Prawo do odliczenia importu”) albo na stronie „Faktury zakupu”. Gdy zapłata nie była znana przy zapisie, dopisuje się ją w tym samym poleceniu z `--data-zaplaty RRRR-MM-DD`. Rok do proporcji z art. 90 to rok
  dnia obowiązku; faktura sprzed migracji 0144, która go nie ma, bierze rok z okresu swojego wiersza
  w rejestrze VAT (miesiąc, w którym import wykazano). K_42/K_43 idą z wiersza sprzedaży importu.
- Brak daty wykonania, kursu VAT dla waluty obcej albo odpowiedzi o zwolnieniu (od 2027) to odmowa z podaniem daty, dla której trzeba kursu.
- Zapłata przed wykonaniem jest traktowana jak zapłata całej faktury: program nie dzieli faktury na zaliczkę i resztę.
- Miejsce świadczenia: program nie rozpoznaje go sam. Bez potwierdzenia, że usługa ma miejsce świadczenia w Polsce (art. 28b ust. 1; `--potwierdzam-art-28b`, pole w oknie i na stronie), import to odmowa. Usługi o innym miejscu świadczenia, np. związane z nieruchomością jak hotel za granicą, nie wchodzą do rejestru.
- Zwolnienie u usługodawcy (art. 43 ust. 1, 113a) wyłącza import dopiero od 1.01.2027 (art. 17 ust. 1k w brzmieniu DU/2026/1270, art. 9 tej ustawy). Przed tą datą wybór „zwolniona” to odmowa, bo import usług nadal obowiązuje.
- Usługodawca bez numeru VAT UE: w polu numeru wpisz `BRAK`, tak jak w JPK. Wiersz idzie wtedy do K_27/K_28 (nie jest podatnikiem VAT UE), a `NrDostawcy` w JPK to BRAK. Program nie zgaduje, czy to podatnik: BRAK to wybór człowieka, bez niego z UE jest odmowa.
- Nieobsługiwane: import usług budowlanych, dla których obowiązek powstaje z chwilą wystawienia faktury (art. 19a ust. 5 pkt 3 lit. a). Program nie ma tu znacznika, więc taką fakturę trzeba sprawdzić ręcznie.

### Dokument wewnętrzny — nieodpłatne przekazanie i świadczenie bez faktury

`rejestr_vat.wewnetrzny` i polecenie `rejestr-vat dokument-wewnetrzny` wpisują
VAT należny od nieodpłatnego przekazania albo świadczenia (art. 7 ust. 2 i art. 8
ust. 2 ustawy o VAT). Nie ma faktury, więc nie ma wiersza `rejestr_vat_sprzedaz`.
Dokument idzie do `rejestr_vat_wewnetrzny` (migracja 0169) i do JPK jako
SprzedazWiersz z `TypDokumentu` WEW, `BFK` i `NrKontrahenta` BRAK.

- `przekazanie`: towar na cele osobiste wspólnika, pracownika itd. Podstawa to
  cena nabycia (art. 29a ust. 2). Wymaga prawa do odliczenia z nabycia.
- `prezent`: prezent o małej wartości na cele działalności. Wyłączony z art. 7
  ust. 2, gdy: w ewidencji, łącznie w roku tej osoby do 100 zł bez podatku
  (art. 7 ust. 4 pkt 1); albo poza ewidencją, jednostkowa cena nabycia do 20 zł
  (art. 7 ust. 4 pkt 2). Progi są w `podatki/rejestr_regul.py`. Wymaga prawa do
  odliczenia i liczby sztuk. Do sumy roku tej osoby liczą się nieanulowane prezenty
  w ewidencji i przekazania z prawem do odliczenia. Gdy suma z bieżącym przekracza
  100 zł, a są wcześniejsze prezenty zapisane bez VAT z powodu tego limitu, odmowa
  wskazuje tylko je wraz z datami zdarzeń: trzeba je anulować, wpisać ponownie jako
  przekazanie z prawem do odliczenia z tą samą datą zdarzenia (art. 19a ust. 1), a ten
  prezent też jako przekazanie. Gdy takich nie ma, prezent wchodzi z VAT. Odmowę
  wywołuje też przekazanie z prawem do odliczenia, gdy suma przekracza 100 zł, a są
  zwolnione prezenty tej osoby; bez nich przekazanie dostaje VAT. Zwolnione z
  zamkniętego miesiąca nie dają się anulować w programie: nie wywołują odmowy, a bieżący wpis dostaje VAT
  i uwagę z ich numerami do korekty JPK poza programem. Gdy JPK za ten
  okres jest już złożony, trzeba złożyć jego korektę.
- `uzycie`: użycie towaru z przedsiębiorstwa na cele inne niż działalność (art. 8
  ust. 2 pkt 1). Podstawa to koszt świadczenia (art. 29a ust. 5). Wymaga prawa do
  odliczenia.
- `usluga`: nieodpłatne świadczenie usługi na cele osobiste albo inne niż
  działalność (art. 8 ust. 2 pkt 2). Podstawa to koszt świadczenia. Bez prawa do
  odliczenia.

Każdy dokument dostaje numer `WEW/RRRR/NNNN` w roku zdarzenia, także gdy VAT nie
powstaje (prezent w wyłączeniu, brak prawa do odliczenia). Taki wiersz ma puste
K_xx i powód w `powod_braku_vat`, a do JPK nie wchodzi.

Przemieszczenie, wysyłka call-off i zdarzenie call-off (przejęcie, powrót) też się anulują, z powodem, bez cofnięcia: `rejestr-vat przemieszczenie-anuluj --numer WEW/RRRR/NNNN --powod TEKST`, `rejestr-vat call-off anuluj --id N --powod TEKST` i `rejestr-vat call-off anuluj-zdarzenie --id N --powod TEKST` (numer zdarzenia podaje zapis przejęcia albo powrotu). Wpis zostaje z numerem i kwotami, a JPK_V7M, VAT-UE i limit zwolnienia go pomijają. Wysyłkę można anulować dopiero po anulowaniu jej przejęć, powrotów i WDT z art. 13 ust. 3. Migracja 0368 dodaje kolumnę `anulowany_powod` do trzech tabel.

Anulowanie: `rejestr-vat dokument-wewnetrzny-anuluj --numer WEW/RRRR/NNNN --powod TEKST` (to samo
w oknie Faktury zakupu i na stronie, z potwierdzeniem `ANULUJ <numer>`). Identyfikatorem jest numer,
bo id wiersza nie pokazuje się użytkownikowi. Wiersz zostaje z numerem, wypada z JPK i z limitu prezentów,
a zdarzenie idzie do dziennika z danymi przed (w tym kwoty K) i po. Cofnięcia nie ma; poprawny dokument
wystawia się od nowa. Prezenty wpisane po anulowanym, których opodatkowanie zależało od jego kwoty,
program nie przelicza.

Częściowe prawo do odliczenia daje VAT od całej ceny (art. 7 ust. 2 „w całości lub w części”,
art. 29a ust. 2) i zapisuje się jak pełne.

Odmowy, bez wartości domyślnej: brak prawa do odliczenia tam, gdzie jest wymagane; prezent
bez wskazania ewidencji albo liczby sztuk; brak progu w rejestrze reguł.

Granice tej wersji: nie rozpoznaje pojazdów (art. 8 ust. 5), więc użycie pojazdu
rozlicza się ręcznie; nie czyta prawa częściowego; eksport CSV rejestru sprzedaży i zakupu
(`rejestr-vat eksportuj-sprzedaz`, `eksportuj-zakup`) zawiera dokumenty wewnętrzne, WNT z przemieszczeń i WDT z
przemieszczeń w okresie, w którym JPK je wykazuje (`rejestr_vat.nabycie.wywoz_przemieszczen_do_okresu`): K_21 przy
dowodzie w terminie, K_15 do K_20 przy stawce krajowej w późniejszym okresie. Kwota dokumentów nie wchodzi do limitu
zwolnienia z art. 113 (`uslugi/zwolnienie_vat.py`).

## Raport kasy (RO) i faktura do paragonu (FP)

`rejestr-vat raport-kasy --data RRRR-MM-DD --brutto KWOTA --stawka 23|8|5|0|zw` (okno
„Raport kasy (RO)” na ekranie faktur sprzedaży i strona tego ekranu) zapisuje
dobowy raport z kasy rejestrującej w `rejestr_vat_raport_kasy` (migracja 0140) z
numerem `RO/RRRR/NNNN`. Człowiek wpisuje sumę brutto z raportu i stawkę; program
liczy netto (brutto × 100 / (100 + stawka), do grosza) i VAT (brutto − netto). Stawka `zw` (zwolniona, K_10)
nie ma VAT, a `0` (K_13) ma podatek 0: netto w obu przypadkach to brutto (migracja 0494).
Raport 1230,00 zł przy 23 % to K_19 1000,00 i K_20 230,00. Raport wchodzi do JPK
jako SprzedazWiersz z `TypDokumentu` RO, `BFK` i `NrKontrahenta` BRAK.

Faktura do paragonu (`faktury wystaw --fp`, pole „faktura do paragonu” w kreatorze)
dostaje w rejestrze `TypDokumentu` FP. Sprzedaż jest już w raporcie kasy, więc wiersz
FP zostaje w ewidencji, ale nie wchodzi do sum K_xx ani P_38. FP dostaje nabywca z NIP, z numerem
VAT UE albo z identyfikatorem spoza UE (`vat_ue`, `nr_id`), jeśli paragon niesie jego numer (art. 106b ust. 5
ustawy o VAT), oraz konsument bez NIP (`brak_id`). Program nie sprawdza paragonu, tylko przyjmuje oznaczenie FP.
FP w trybie `vat` tylko ze stawkami z `STAWKI_RAPORTU_KASY` (23, 8, 5, 0 % i zw): inna stawka to odmowa przed numerem, bo
raport kasy jej nie niesie, a wiersz FP nie wchodzi do sum K_xx. W zwolnieniu (`zwolniony_113`) FP niesie `zw`;
zwolniony nie składa JPK_V7M, a pozycja `zw` w trybie `vat` to odmowa (`sprawdz_tryb_stawek`).

Raport kasy na stawkę `zw` (K_10, bez podatku) zapisuje tylko podatnik ze statusem czynnym VAT na dzień raportu. Licznik limitu zwolnienia z art. 113 nie czyta raportów kasy, więc zwolniony dostaje odmowę (`uslugi.rejestr_vat._wymagaj_czynnego_vat_raportu`), która wskazuje fakturę w trybie `zwolniony_113` ze stawką `zw`. Stawki 23, 8, 5 i 0 % nie mają tego warunku.

Próg zwolnienia z obowiązku kas (`KASY_LIMIT_SPRZEDAZY_KONSUMENTOM`, 20 000 zł netto,
DU/2024/1902 § 3 ust. 1 pkt 1, zwolnienie nie dłużej niż do 31.12.2027) liczy się z netto
sprzedaży konsumentom (raporty RO i faktury do nabywców bez NIP). Storno stoi w miesiącu
raportu, którego dotyczy, i tam się wlicza.
`pozycje_limitu` podaje pozycje o progu: ostrzeżenie przy zapisie raportu i skrzynka pokazują
tę samą treść. Podatnik, który zaczął działalność w roku, ma próg w proporcji do dni od
`[dzialalnosc] data_rozpoczecia` do 31 grudnia; bez tej daty pozycja to mówi. Przekroczenie w listopadzie albo
grudniu daje jeden termin z § 5 i zdanie o bezpiecznej dacie 1 stycznia następnego roku.
Suma liczy tylko to, co wpisano w programie.

Błędny raport kasy: z otwartego miesiąca usuwa się go (`raport-kasy-usun`, ślad w dzienniku).
Z zamkniętego miesiąca usunąć się go nie da, więc wpisuje się storno (`raport-kasy-storno NUMER --data`,
migracja 0352): nowy wiersz RO z kwotami ze znakiem minus w okresie stornowanego raportu, także zamkniętym.
To korekta ewidencji za okres błędu (art. 109 ust. 3e ustawy o VAT), więc wiersz nosi datę i okres raportu,
a data storna idzie tylko do dziennika. Gdy JPK za ten okres jest złożony, komunikat wskazuje korektę w ciągu 14 dni.
Oryginał zostaje, a `koryguje_dowod` wiąże oba wiersze. Raport ma co najwyżej jedno storno, a storno nie da się stornować.

Zamknięty miesiąc nie przyjmuje nowego raportu, z jednym wyjątkiem: gdy z tego samego dnia jest stornowany raport,
`raport-kasy` przyjmuje poprawny, bo inaczej JPK miesiąca straciłby tę sprzedaż. Gdy JPK za ten okres jest złożony,
wynik wskazuje korektę. Każdy inny raport w zamkniętym miesiącu to odmowa, która podaje tę drogę.

Zapis RO i storno idą do `dziennik_zdarzen` w tej samej transakcji.

Raport RO i dokument WEW z datą po dzisiejszym dniu odmawiają przed zapisem, bo program wpisuje tylko zdarzenia, które już się stały. Dzień bierze się z zegara programu (`core.zegar`). Usunięcie albo storno raportu, którego przychód jest już w księdze, niczego nie księguje ani nie storna: podaje wpisy z numerem RO i polecenie ich wycofania. KPiR sumuje wpisy o tym dowodzie osobno dla każdego miesiąca: suma zero to zdanie, że przychód jest już wycofany, bez polecenia; suma dodatnia to jedno polecenie storna na tę sumę z listą Lp. Ryczałt podaje resztę wpisu po korektach, a zerowa reszta jest pomijana. Dekret spółki, który ma już storno, też jest pomijany.

## Dostawa towaru od podatnika bez siedziby w Polsce (art. 17 ust. 1 pkt 5, `rejestr_vat/towar_art17.py`)

Zakup towaru od podatnika bez siedziby i stałego miejsca prowadzenia działalności w Polsce, gdy nabywca jest czynnym podatnikiem VAT, rozlicza nabywca. Faktura jest zakupem spoza KSeF z flagą `art17_dostawa` (migracja 0248), a wiersze powstają po obu stronach ewidencji:

- sprzedażowa (`rejestr_vat_dostawa_art17`): K_31 podstawa i K_32 podatek należny, w deklaracji P_31 i P_32 (wchodzą do P_37 i P_38);
- zakupowa (`rejestr_vat_zakup`): K_42 i K_43 po prawie do odliczenia, a dla środka trwałego K_40 i K_41.

Koszt w KPiR to netto w złotych, a VAT nieodliczony (przy `brak` cały podatek) idzie do kosztu razem z netto.

Dzień obowiązku to dzień dostawy, a wcześniejsza zapłata go wyprzedza (art. 19a ust. 1 i 8). Data zapłaty jest opcjonalna: faktura jeszcze niezapłacona ma obowiązek w dniu dostawy i zostaje bez daty zapłaty. Zapłata przed dniem dostawy przyjmuje się tylko z potwierdzeniem, że zapłacono całą fakturę (`--zaplata-calosc`, pole w oknie i na stronie): wtedy obowiązek przypada w dniu zapłaty dla całej kwoty. Zapłaty części przed dostawą program nie liczy (nie zna kwoty zaliczki), więc odmawia. Od niego zależy miesiąc JPK i kurs VAT (dzień przed obowiązkiem, art. 31a ust. 1).

Program odmawia, gdy brakuje warunku, którego nie umie ustalić: stawki 23, 8 albo 5 (wpisuje człowiek), oświadczenia dostawcy (brak siedziby w Polsce, a stałe miejsce nie uczestniczy w dostawie, art. 17 ust. 1a; brak rejestracji VAT w Polsce; dostawa nie jest WDT ani sprzedażą na odległość; towar nie jest gazem, energią ani bonem w rozumieniu lit. a), prawa do odliczenia, kursów NBP w walucie obcej, a także gdy nabywca nie jest czynnym podatnikiem VAT, na fakturze jest polski VAT albo dostawca jest z Polski. Od 1.01.2027 w art. 17 ust. 1 pkt 5 lit. a i b zmieniają się wyrazy (DU/2026/1270, skreślenie wyrazów w tiret pierwszym); treść oświadczenia trzeba wtedy przejrzeć z nową wersją przepisu.

Zapisanej dostawy program nie koryguje kwotą: nie ma faktury korygującej na minus (netto musi być dodatnie). Błędną dostawę wycofuje się w całości poleceniem `rejestr-vat dostawa-art17-anuluj` (niżej) i wpisuje od nowa; korekta JPK_V7M za okres dostawy składa się w ciągu 14 dni (art. 109 ust. 3e ustawy o VAT).

Dostawa z art. 17 znosi zwolnienie z JPK w czasie zawieszenia działalności (art. 99 ust. 7a i 7b pkt 3), więc za okres z taką dostawą trzeba złożyć JPK (`podatki.profil`).

Wycofanie dostawy po zapisie: `rejestr-vat dostawa-art17-anuluj --id FAKTURA_ID --data RRRR-MM-DD --powod TEKST` (CLI, okno i strona wołają tę samą funkcję `uslugi.rejestr_vat.wycofaj_zakup_poza_ksef`). Okno pyta tak/nie z numerem faktury i datą, strona wymaga potwierdzenia `ANULUJ DOSTAWĘ ART17 <id>` przed zapisem (zdalne okno: `zdalne.WYMAGAJA_POTWIERDZENIA`), a CLI przyjmuje te same argumenty i flagę `--potwierdzam-inny-rok`. Brak albo zła fraza nic nie zapisuje. Oba wiersze rejestru (`rejestr_vat_dostawa_art17` i `rejestr_vat_zakup`) i faktura dostają znacznik z powodem i datą, a faktura traci klucz KSeF (zostaje ślad z jej id), więc tę samą dostawę można wpisać ponownie. Wiersze nie znikają, bo JPK może już pójść. Zamknięty miesiąc obowiązku VAT dostawy odmawia wycofania (`rejestr_vat.zamkniety_miesiac`), tak jak przy dokumencie WEW: omyłkę koryguje się w jej miesiącu. Zamknięty miesiąc storna w KPiR też odmawia (`kpir.miesiac_zamkniety`), bo program go nie otwiera. Storno kosztu idzie do KPiR w miesiącu wycofania (`kpir.model.zaksieguj_storno_zakupu`): dzieli kwotę jak korektę, czyli koszty tego miesiąca zmniejsza najwyżej do ich wysokości, a nadwyżkę daje do przychodu w kol. 10 (art. 22 ust. 7c i 7d PIT). Pierwotny wpis zostaje. Zapłaty z wyciągu tej dostawy są rozpinane (`_rozepnij_zaplaty`): pozycje wracają do nierozliczonych, a każda różnica kursowa stornuje się wpisem KPiR w miesiącu późniejszej z dat: wycofania albo zapłaty. Kosztowa część takiego storna dzieli pulę kosztów miesiąca razem ze storno zakupu (`kpir.model.zaksieguj_storno_roznicy_kursowej`), więc łączne zmniejszenie nie schodzi poniżej zera. Gdy ten miesiąc jest zamknięty, wycofanie odmawia całości, bez zapisu, i nie podpowiada innej daty: program nie otwiera zamkniętego miesiąca, a omyłkę koryguje się w miesiącu zakupu. Komunikat wycofania wymienia osobno pozycje wyciągu (wracają do nierozliczonych) i zapłaty gotówkowe bez rachunku (zostają przy fakturze), każdą z datą i kwotą. Dostawa przyjęta jako środek trwały nie ma storna: program odmawia i nic nie zapisuje, bo nie cofa odpisów. Wycofanej faktury nie księguje się w KPiR i nie zmienia się jej prawa do odliczenia: `uslugi.kpir.zaksieguj_zakup_i_eksportuj` odmawia przed zapisem (`kpir.faktura_wycofana`), a lista faktur do księgowania jej nie pokazuje.

Storno w innym roku niż zakup odmawia, dopóki właściciel tego nie potwierdzi: okno pyta i ponawia wycofanie, strona ma do tego pole wyboru, a CLI flagę `--potwierdzam-inny-rok`. Storno w innym miesiącu niż zakup, gdy miesiąc KPiR zakupu jest otwarty, dostaje zdanie o art. 22 ust. 7c: omyłkę koryguje się w miesiącu zakupu. Dostawa opłacona przelewem rozdzielonym na kilka faktur (`wyciag_pozycja_przypisanie_zakup`) odmawia przed zapisem. `bank cofnij-rozdzial-zakupu` zdejmuje przydziały całego przelewu, więc odmowa wymienia pozostałe faktury z tej zapłaty i mówi, że trzeba je rozdzielić ponownie (`bank rozdziel-zakupu`).

Wycofanie importu usług (`rejestr-vat import-uslug-anuluj`) idzie przez tę samą funkcję z rodzajem `import-uslug`, a dostawa z art. 17 z rodzajem `dostawa-art17`. Rodzaj niezgodny z fakturą odmawia przed zapisem i podaje właściwe polecenie (`rejestr_vat.rodzaj_wycofania`). Wiersz rejestru VAT, jeśli jest, dostaje znacznik; import podatnika nieczynnego wiersza nie ma, a jego podatek wykazuje się w VAT-9M, więc zamknięty miesiąc odmawia ze wskazaniem tej deklaracji, nie JPK. Storno kosztu idzie do kol. 8 KPiR jako „import usług wycofany”, a nie „dostawa”.

## Przemieszczenie towarów i magazyn call-off (`rejestr_vat/przemieszczenia.py`)

Przemieszczenie własnego towaru do innego państwa UE nie ma faktury, więc jego dowodem
jest dokument WEW z tą samą numeracją co `rejestr_vat_wewnetrzny` (`WEW/RRRR/NNNN`).
Tabela `rejestr_vat_przemieszczenie` (migracja 0243) ma trzy rodzaje:

- `wdt` (art. 13 ust. 3): K_21 (0 %) w okresie obowiązku (15. dzień następnego miesiąca, art. 20 ust. 1), gdy dowód wywozu przyszedł w terminie (niżej), VAT-UE grupa 1 z numerem
  VAT UE podatnika w tym państwie. Podstawa to cena nabycia albo koszt wytworzenia (art.
  29a ust. 3), VAT 0 zł.
- `wnt` (art. 11 ust. 1): K_23 podstawa, K_24 VAT po stawce krajowej, okres jak przy WDT. Przy
  pełnym prawie do odliczenia K_42/K_43 (zakup WEW w JPK, `TypDokumentu` WEW, `LpZakupu` ciągły
  z zakupami). VAT-UE grupa 2.
- `wylaczenie` (art. 13 ust. 4 pkt 6-8): bez kwot i bez VAT-UE, tylko ewidencja z art. 109
  ust. 9 i 10 (naprawa) albo 9a i 10a (użycie) z datą powrotu. Pkt 8 obejmuje użycie najwyżej przez 24 miesiące,
  więc datą powrotu późniejszą odmawia. Inne punkty art. 13 ust. 4
  idą fakturą i program ich nie przyjmuje tym dokumentem.

Wyłączenie wymaga opisu towaru i jego ilości (migracja 0368, kolumny `opis` i `ilosc`); bez nich program odmawia. Dzień powrotu, którego nie znano przy wpisie, zapisuje `rejestr-vat wylaczenie powrot --dowod WEW/RRRR/NNNN --data RRRR-MM-DD` (ta sama data reguły co przy wpisie, nie w przyszłości, pkt 8 w 24 miesiące). Gdy warunki wyłączenia ustały przed powrotem (zbycie, zniszczenie, dalsza wysyłka), `rejestr-vat wylaczenie ustanie --dowod ... --data ... --nr-vat-ue ...` wpisuje WDT z kwotą wyłączenia i obowiązkiem w dniu ustania (art. 13 ust. 5 i art. 20 ust. 4 ustawy o VAT); WDT ma wiersz `wylaczenie_id` na wyłączenie, a wyłączenie z WDT nie daje się już zamknąć powrotem. Anulowanie wyłączenia z żywym WDT z ustania jest odmową, więc najpierw anuluje się WDT. `rejestr-vat wylaczenie otwarte` pokazuje wyłączenia bez powrotu i bez ustania. Ta sama lista jest w oknie (Faktury zakupu) i na stronie (`/faktury-zakup/wylaczenia-otwarte`).

Dowód wywozu do WDT z przemieszczenia wpisuje się po numerze WEW: `rejestr-vat przemieszczenie-dowod --numer WEW/RRRR/NNNN --data-otrzymania RRRR-MM-DD --dokument TEKST` (art. 42 ust. 1 pkt 2 i ust. 14 ustawy o VAT). Dowód przed terminem deklaracji za miesiąc obowiązku daje K_21 w tym miesiącu. Dowód po terminie wraca korektą za miesiąc obowiązku (art. 42 ust. 12a): program ostrzega, że 0 % wykazuje się korektą deklaracji i informacji podsumowującej. Bez dowodu do terminu WDT wchodzi ze stawką krajową w okresie następnym: przy miesięcznym rozliczeniu kolejnym po następnym miesiącu, przy kwartalnym następnym kwartałem (art. 42 ust. 12 pkt 1 i 2). Program ostrzega wtedy o numerze WEW i wpisuje w komunikacie polecenie dowodu.

Stawkę krajową (23, 8 albo 5 %) wpisuje człowiek: `rejestr-vat przemieszczenie-stawka --numer WEW/RRRR/NNNN --stawka 23|8|5`, tak samo w oknie (przycisk „Stawka krajowa przemieszczenia”) i na stronie. Stawka jest potrzebna tylko w okresie, w którym dostawa wchodzi ze stawką krajową. Przed tym okresem można ją podać albo nie. Gdy jej brakuje w tym okresie, plik JPK za ten okres nie powstaje: odmowa podaje numer WEW i polecenie uzupełnienia. VAT-UE tej dostawy nie odmawia: pomija ją z ostrzeżeniem z numerem WEW, bo VAT-UE nie niesie stawki krajowej (art. 100 ust. 1 pkt 1 ustawy o VAT). Sam wpis przemieszczenia bez dowodu i bez stawki nie jest zablokowany.
WDT z przemieszczenia bez dowodu w miesiącu obowiązku wypada z JPK i VAT-UE z uwagą, a dowód po terminie
daje korektę z art. 42 ust. 12a z uwagą. W kwartalnym rozliczeniu dowód po terminie ewidencji za miesiąc obowiązku, a przed terminem deklaracji kwartału, też wymaga korekty JPK_V7K za ten miesiąc: skrzynka ją pokazuje, dopóki po dowodzie nie złożono JPK_V7K za ten miesiąc. Żadna z tych uwag nie odmawia pliku.

Magazyn call-off wysłany z Polski (art. 13h-13l) to tabela `rejestr_vat_call_off`:
wysyłka jest ewidencjonowana (art. 109 ust. 11c), a termin przejęcia to 12 miesięcy od
wprowadzenia do magazynu (art. 13i). Przejęcie w terminie zamyka wysyłkę. Po terminie bez
przejęcia powstaje WDT z art. 13 ust. 3 dnia następnego po upływie terminu (art. 13l ust. 1)
przez `call-off rozlicz`, którego dzień nie może być późniejszy niż dziś: WDT nie wpisuje się z wyprzedzeniem. Przejęcie może być częściowe (art. 13i), powrót (art. 13l ust. 2) i
ustanie warunków przed terminem (art. 13k) mogą dotyczyć części wartości (`call-off powrot|ustanie --wartosc`, pusta kwota to cała pozostała wartość); reszta wysyłki zostaje otwarta i zamyka się dopiero, gdy pozostała wartość spadnie do zera. Bez rozliczenia JPK i VAT-UE za okres konwersji nie powstają
(`sprawdz_zaleglosci`), a skrzynka pokazuje wysyłkę po terminie. Zastąpienie nabywcy (art. 13j) jest poza zakresem
programu: wysyłka nie zmienia nabywcy, a zmianę rozlicza użytkownik poza programem, w tym w VAT-UE (P_Cc). Numer VAT UE podatnika w kraju magazynu nie jest wymagany przy wysyłce (art. 13h ust. 2 go nie wymaga); WDT z ustania i rozliczenia go wymaga, gdy wysyłka go nie ma, i podaje się go wtedy w `call-off ustanie|rozlicz --nr-vat-wlasny`. Numery zdarzeń (przejęcie, powrót) podaje `call-off lista`, także dla wysyłek zamkniętych; są potrzebne do `call-off anuluj-zdarzenie`.

Wysyłka do magazynu wchodzi do VAT-UE grupy 4 (schema VAT-UE(5) v2-0E) bez kwoty, z
flagą 1 w miesiącu wysyłki. Powrót towaru to ta sama grupa z flagą 2 (P_Cd = 2) w miesiącu powrotu
(art. 100 ust. 3 pkt 2), jedna pozycja na kontrahenta i miesiąc. Sama zmiana tej grupy to odmowa VAT-UEK z listą pozycji i kodem; zmiana mieszana idzie plikiem bez grupy 4 z ostrzeżeniem, a korektę pozycji odnotowuje `vat-ue odnotuj-call-off`.
Migracja 0243 przebudowuje `vat_ue_informacja_pozycja`, żeby CHECK przyjął grupę CO (wzór 0167),
a 0290 dopuszcza w niej flagę 2.

Limit zwolnienia (art. 113 ust. 1a) liczy WDT z przemieszczenia od 1.01.2027 (`uslugi.zwolnienie_vat`).

Dowód wywozu WDT z przemieszczenia (art. 13 ust. 3, art. 42 ust. 14 ustawy o VAT odsyła do ust. 12) wpisuje `rejestr-vat przemieszczenie-dowod --numer WEW/RRRR/NNNN --data-otrzymania RRRR-MM-DD --dokument TEKST` (migracja 0424, tabela `dowod_wywozu_przemieszczenia`, jeden dowód na przemieszczenie). To ta sama reguła co dla WDT z faktury (`nabycie.wykazania`): dowód przed terminem deklaracji daje 0 % w okresie obowiązku, dowód po terminie wykazuje się korektą (art. 42 ust. 12a), a bez dowodu WDT idzie ze stawką krajową w okresie z art. 42 ust. 12, czyli dwa okresy dalej dla miesięcznego rozliczenia. Stawkę krajową wpisuje `rejestr-vat przemieszczenie-stawka --numer WEW/RRRR/NNNN --stawka 23|8|5`; bez niej dostawa nie wchodzi do JPK. Informacja VAT-UE liczy taki WDT tylko w okresie, w którym wykazano go ze stawką 0 %; bez dowodu w terminie wypada z informacji i jest w wykluczeniach z podaniem komendy. Przemieszczenia zapisane przed migracją 0424 bez dowodu i stawki zostają przy 0 % (JPK nie zmienia ich po cichu), a skrzynka pokazuje je jako pozycję do uzupełnienia. Dowodu nie cofa się: błędny wpis wymaga anulowania przemieszczenia (`przemieszczenie-anuluj`) i wpisu od nowa. Lista pozycji bez dowodu jest w skrzynce (`brak_dowodu`, `brak_stawki`, `korekta`).

Status VAT: WDT i WNT z przemieszczenia, wysyłka call-off oraz WDT z ustania i rozliczenia call-off wymagają statusu czynnego VAT na dzień zdarzenia (kartoteka `podatki.profil`). Dla podatnika zwolnionego z art. 113 program odmawia bez zapisu, także gdy WNT chce wpisać z prawem do odliczenia: progu WNT dla zwolnionego nie liczy. Wyłączenie z art. 13 ust. 4 nie jest WDT, więc status go nie blokuje.
Dostawa towarów z art. 17 ust. 1 pkt 5 ma osobną ścieżkę (sekcja „Dostawa towaru od podatnika bez siedziby w Polsce”).

WNT z przemieszczenia (`rejestr-vat przemieszczenie --rodzaj wnt --odliczenie`): `tak` to pełne prawo (cały VAT do K_43), `nie` to brak. `czesciowe` wymaga `--proporcja` (ułamek między 0 a 1, np. 0,6 albo 60%): K_42 to pełna wartość, a K_43 to VAT razy proporcja. Bez proporcji program odmawia bez zapisu. Zapłata towaru z art. 17 przed dniem dostawy przechodzi tylko z `--zaplata-calosc` (zapłacono całą fakturę). Bez tego potwierdzenia to odmowa.

Metoda kasowa nabywcy (art. 86 ust. 10e ustawy o VAT): zakup zapisany w czasie metody kasowej dostaje `kasowa = 1` (migracja 0239), a jego kwoty są kwotami całej faktury. Odliczenie idzie w okresie zapłaty, więc JPK nie bierze tego wiersza z okresu wpływu, tylko części z zapłat (`podatki.vat_kasowy.zakupy_okresu`) bez oznaczenia MK, chyba że dostawca jest na metodzie kasowej (niżej). Zakup w walucie obcej na metodzie kasowej z prawem do odliczenia odmawia wpisu, bo kursu zapłaty program nie zna. Import usług, dostawa z art. 17 ust. 1 pkt 5, WNT i import towarów z prawem do odliczenia (inne niż `brak`) odmawiają przed zapisem, gdy na metodzie kasowej zapłaty nie ma albo przypada w późniejszym kwartale niż dzień obowiązku (`import_uslug.sprawdz_kasowy_zakup`, kod `rejestr_vat.kasowy_import`). Ta sama reguła kwartału obejmuje wszystkie cztery rodzaje. Datę zapłaty WNT i importu towarów niesie wiersz nabycia (`rejestr_vat_nabycie_towarow.data_zaplaty`, migracja 0486): podaje się ją przy zapisie albo przy zmianie prawa, a na dokumencie pierwotnym obowiązuje dla wszystkich stawek. Korekta nabycia daty nie niesie. Zmiana prawa zwiększająca VAT do odliczenia przechodzi tą samą regułą, zmniejszająca (także na `brak`) przechodzi bez daty. Odmowa obejmuje VAT należny z dokumentu. Wiersze zapisane przed migracją 0486 mają `data_zaplaty` puste: program takiej zapłaty nie zgaduje, więc zakup z prawem na metodzie kasowej bez daty zostaje w ostrzeżeniu JPK_V7K. Przy prawie `brak` wiersz do JPK nie wchodzi, więc waluta obca nie odmawia z tego powodu, a odpowiedź z XML nie daje `kasowa` ani MK. Metoda kasowa sprzedawcy (P_16 = 1 w XML zakupu, art. 21 ust. 1 i art. 86 ust. 10 w zw. z ust. 10e) daje `kasowa = 1` i `DokumentZakupu` = MK tak samo, także gdy profil nabywcy jest memoriałowy, bo odliczenie idzie z zapłat z `podatki.vat_kasowy`. MK bierze się tylko z P_16 dostawcy albo z jawnie podanego `dokument_zakupu = 'MK'` dla faktury spoza KSeF. Wiersz zapisany przed tą regułą bez MK naprawia `korekty-vat mk uzupelnij --faktura-zakup NR` (`uslugi.vat_kasowy.uzupelnij_mk_zakupu`): wpisuje tylko `kasowa = 1` i MK, zostawia kwoty i KPiR, a odmawia, gdy okres jest już w złożonym JPK, zakup jest w walucie obcej albo XML nie mówi P_16 = 1. `uslugi.vat_kasowy.zaplac_zakup` wymaga tylko wiersza z `kasowa = 1`, nie metody w profilu nabywcy. Zakup z KSeF bez czytelnego pliku XML przy prawie do odliczenia odmawia zasilania (`faktury.zakup_bez_xml` przy braku pliku, `faktury.zakup_xml_nieczytelny` przy pliku, którego nie da się czytać jako FA(3)), bo bez XML nie wiadomo, czy sprzedawca ma P_16. Przy prawie `brak` XML nie jest czytany. Zakup spoza KSeF bez pliku nie ma odpowiedzi o P_16: idzie bez MK i bez zgadywania. Korekta zakupu z ujemnym brutto zmniejsza odliczenie w tej części, w jakiej zapłaty faktury pierwotnej przekraczają należność po korekcie: zakup 1230 zł z korektą -123 zł i zapłatą 1107 zł nie ma czego zmniejszać, a przy zapłacie 1230 zł zmniejszenie to cała korekta, w okresie korekty albo późniejszej zapłaty. Pierwotna (numery KSeF z każdego `DaneFaKorygowanej` w XML korekty) bez metody kasowej liczy się jak zapłacona. Korekta zbiorcza odmawia JPK tylko wtedy, gdy zapłacono część należności i wynik zależy od podziału kwoty, którego XML nie podaje.
