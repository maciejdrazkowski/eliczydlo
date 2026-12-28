# `faktury`

Model faktury sprzedaży, numeracja ciągła, generator FA(3) XML, wizualizacja PDF.

## Numeracja

- Gdy `pierwsza_sprzedaz_wystawiona = false`, od rozpoczęcia działalności nie wystawiono żadnej
  faktury sprzedaży.
- Konsekwencja: **pierwsza faktura wystawiona przez program ma numer 1** w numeracji
  `FV/{rok}/{nn}` — nie trzeba nią obejmować żadnej wcześniejszej, ręcznie wystawionej faktury.
- Parametry `data_rozpoczecia` i `pierwsza_sprzedaz_wystawiona` są w `config.toml`
  (`[dzialalnosc]`), nie jako stałe w kodzie.
- Gdy `pierwsza_sprzedaz_wystawiona = true`, wystawianie odmawia przed rezerwacją numeru z kodem
  `faktury.numeracja_przed_programem`, dopóki baza programu nie ma żadnej faktury tej serii i roku. Wtedy
  program nie zna ostatniego numeru faktur sprzed programu i numerowałby od 1, czyli powtórzyłby numery w KSeF.
  Gdy faktura tej serii i roku już jest, program zna ostatni numer i numeruje dalej, więc klucz nie blokuje.
  Każdy rok liczy się osobno. Po przejściu na nowy rok klucz `true` odrzuci pierwszą fakturę tego roku; jeśli
  w nowym roku nie wystawiano faktur poza programem, ustaw `false`, a program numeruje od 1.
- Wznowienie szkicu zastępczej bierze wskazanie zapisane w szkicu. Gdy nowa treść ma innego nabywcę niż faktura
  odrzucona, program odmawia przed numerem: zastępczą wystawia się z `--zastepuje` (jawne zastąpienie) albo
  odpina wskazanie poleceniem `faktury odepnij-zastepowana --rok RRRR` (ślad w dzienniku zdarzeń).

## Adnotacje i wybory przy wystawieniu

Kilka adnotacji FA(3) zależy od wyboru człowieka, którego program nie zgaduje. Pusty wybór to odmowa, nie „nie”:

- **np I** (`P_18`, odwrotne obciążenie): wymagane „tak” albo „nie”, czy nabywca rozlicza podatek (art. 106e ust. 1 pkt 18). Przy np II zawsze tak; wskazanie poza np I to odmowa.
- **WDT** (`P_23`): wymagane „tak”/„nie”, czy wystawiający jest pośrednikiem w uproszczonej procedurze trójstronnej (art. 135 ust. 1 pkt 4 lit. b i c). Przy „tak” faktura niesie adnotację i stwierdzenie z art. 136 ust. 1 pkt 1 i 2 oraz numer VAT UE ostatniego w kolejności (pkt 4). Pierwszy nabywca musi mieć numer VAT UE; faktury pośrednika nie da się korygować tym programem. Flaga nie zmienia się po zapisaniu XML, bo P_23 jest już w dokumencie, a program nie oferuje jej zmiany na wystawionej fakturze.
- **Zwolnienie** (`P_19A`): podstawa to art. 113 ust. 1, a w roku rozpoczęcia działalności (`[dzialalnosc].data_rozpoczecia`) art. 113 ust. 9 (art. 106e ust. 1 pkt 19 lit. a). Nabywca z numerem VAT UE przy zwolnieniu: faktura się wystawia z ostrzeżeniem „UWAGA VAT UE”, bo program nie odróżnia towaru od usługi. Usługa dla podatnika z UE ma miejsce świadczenia w kraju nabywcy (art. 28b ust. 1 ustawy o VAT), więc wtedy stawka to np, a nie zwolnienie; przy dostawie towaru zwolnienie jest poprawne.
- **Zwolnienie SME** (`faktury wystaw --zwolnienie-sme KRAJ`, art. 113b ustawy o VAT): zamiast `P_19A` faktura niesie
  `P_19C` z numerem EX i państwem nabywcy. Przed rezerwacją numeru odmowa bez numeru EX, przy państwie spoza listy,
  przed dniem obowiązywania numeru i gdy sprzedaż przekroczy limit obrotu UE (100 000 euro, art. 113a ust. 1 pkt 1).
  Taka sprzedaż nie idzie do żadnej kolumny sprzedaży JPK (K_10, K_11, K_21): poza terytorium kraju bez prawa do odliczenia (art. 86 ust. 8 pkt 1 ustawy o VAT). Wiersz rejestru zostaje bez kwot, a sprzedaż wchodzi do obrotu UE i informacji kwartalnej. Nie wchodzi do limitu z art. 113.
  Państwo i numer EX korekty i fakturę podobną czytają z P_19C w XML faktury. Faktura w walucie innej niż PLN i EUR
  przelicza się kursem EBC tej waluty z pierwszego dnia roku (`sme kurs-waluty`). Bez niego odmawia się tylko tej faktury, a obrót roku pokazuje brak; kursu NBP z faktury nie używa się.
- **Prefiks PL** przed NIP sprzedawcy przy WDT, np II i pośredniku (art. 97 ust. 10 pkt 2 i 3, art. 136 ust. 1 pkt 3).
- **Kwota podatku w wierszu** (`P_11Vat`) przy stawkach z podatkiem, tak jak sumy `P_14`.
- **Metoda kasowa** (art. 21 ust. 1 ustawy o VAT, P_16 = 1): program rozlicza na niej tylko stawki 23, 8, 5, 0 i zw. WDT (0 WDT) nie jest na metodzie kasowej (art. 21 ust. 6 pkt 2 lit. b): faktura z WDT dostaje P_16 = 2, nie czyta profilu, a w rejestrze VAT ma `kasowa = 0` i obowiązek liczy się zwykłą drogą (funkcja `metoda_kasowa_dotyczy` w `faktury/model.py`, z której korzystają wystawienie i rejestr). Faktura z np I, np II albo eksportem (0 EX) odmawia przed rezerwacją numeru, bo `podatki.vat_kasowy` nie rozkłada tych kwot na zapłaty. Korekta (poza WDT) i faktura zaliczkowa albo rozliczeniowa na metodzie kasowej też odmawiają przed numerem. Nabywca z numerem VAT UE, nr_id albo bez identyfikatora nie jest sprawdzany w wykazie NIP, bo wykaz zna tylko polskie NIP: w rejestrze dostaje `nabywca_czynny = 0`, czyli pkt 2 (180 dni od wykonania). Krajowy nabywca z NIP musi mieć odpowiedź wykazu na dzień dostawy (czynny albo nie), inaczej odmowa przed numerem.
- **Termin wystawienia** (art. 106i ust. 1 i 3): 15. dzień miesiąca następnego po dostawie, a przy usłudze budowlanej 30 dni od wykonania. Gdy termin wypada w sobotę lub dzień wolny, przechodzi na następny dzień roboczy. Po terminie faktura się wystawia, ale wynik niesie ostrzeżenie.

## Model sprzedaży: B2B/B2G i sprzedaż konsumentom

Klienci to przede wszystkim firmy i instytucje publiczne (model B2B/B2G; program nie ma osobnego ustawienia
modelu sprzedaży). Sprzedaż konsumentom (nabywca bez NIP) jest obsługiwana w ograniczonym zakresie:

- **Nabywca bez identyfikatora** (krajowy albo spoza UE) to rodzaj identyfikatora `brak_id`: w FA(3) element `BrakID`,
  w rejestrze VAT numer kontrahenta BRAK. Nabywca spoza UE bez identyfikatora trafia tu, gdy użytkownik wybierze `brak_id` jawnie; pole NIP zostaje puste.
  Nabywca bez identyfikatora nie jest podatnikiem, więc P_18A to zawsze „2” (MPP nieobowiązkowy), także
  przy pozycji z załącznika 15 powyżej progu (art. 106e ust. 1 pkt 18a ustawy o VAT).
- **Faktura do paragonu (FP)** jest dla nabywcy z NIP, z numerem VAT UE albo z identyfikatorem spoza UE, a także dla
  konsumenta bez identyfikatora (`brak_id`). Art. 106b ust. 5 ustawy o VAT wymaga, by paragon nieść numer, za pomocą
  którego nabywca jest zidentyfikowany na potrzeby podatku lub VAT. Program tego nie sprawdza na paragonie, tak jak przy
  NIP-ie: oznaczenie FP to deklaracja człowieka.
  FP nie wchodzi do sum deklaracji, bo sprzedaż jest już w raporcie kasy.
  W trybie `vat` FP przyjmuje stawki raportu kasy (23, 8, 5 i 0 %). Faktura do paragonu z 0 WDT, 0 EX, np I
  albo np II to odmowa przed numerem: raport kasy takiej sprzedaży nie niesie, więc jej kwota nie trafiłaby do
  deklaracji. W zwolnieniu (`zwolniony_113`) FP niesie `zw`: zwolniony nie składa JPK_V7M, więc kwota nie ginie
  w deklaracji. Stawka `zw` w trybie `vat` to odmowa. Raport kasy na `zw` (K_10) zapisuje tylko podatnik ze statusem
  czynnym VAT na dzień raportu; zwolniony dostaje odmowę, która wskazuje tę fakturę. FP nie idzie do KPiR,
  więc przychód z takiej sprzedaży nie wchodzi do KPiR automatycznie.
  FP z terminem płatności nie jest zapłacona przy kasie: PDF pokazuje termin i rachunek tak jak XML, a kafel mówi
  „DO ZAPŁATY”. Bez terminu PDF mówi „ZAPŁACONO” i „Zapłata: paragonem”.
- **Kasa fiskalna:** program nie prowadzi ewidencji kasy. Dobowy raport z kasy (RO) wpisuje człowiek,
  `rejestr-vat raport-kasy`; szczegóły w `rejestr_vat/README.md`.
- **Zwolnienie z obowiązku kas** (DU/2024/1902 § 3 ust. 1, 20 000 zł; w roku rozpoczęcia działalności proporcjonalnie do dni) program tylko
  sygnalizuje w Skrzynce pracy i przy zapisie raportu; decyzję podejmuje człowiek.

## Stawki 23 %, 8 % i 5 % z rejestru

Procent stawki podstawowej (23 %), obniżonej (8 %) i stawki 5 % czyta `rejestr_regul` na dzień P_6
(`faktury.model.procent_stawki`), nie z liczby wpisanej w kod. Zmiana wartości w rejestrze zmienia
kwotę VAT każdej faktury wystawionej od tego dnia. Brak reguły na P_6 to odmowa przed rezerwacją
numeru, bez zgadywania. Okna: 1.01.2011 do 31.12.2018 (art. 146a pkt 1 i 2 ustawy o VAT), 1.01.2019
do 31.12.2022 (art. 146aa ust. 1 pkt 1 i 2, ust. 1a: niedłużej niż do końca 2022 r.), 1.01.2023 do
31.12.2023 (art. 146ea pkt 1 i 2), od 1.01.2024 (art. 146ef ust. 1). Okna przylegają bez przerwy, więc
faktura z 2023 r. czyta 23 % i 8 % z art. 146ea. Przed 1.01.2011 reguły nie ma i faktura odmawia.
Stawka 5 % ma regułę od 1.01.2011 bez daty końca (art. 41 ust. 2a ustawy o VAT). Stawki 0, zw i zagraniczne nie wchodzą do rejestru i nie
zależą od daty. Kwota VAT pozycji zapisuje się w `pozycja_faktury_sprzedazy`, więc zmiana rejestru
nie przelicza wystawionych faktur.

## Zależności

`faktury` NIE zależy od `kpir`. Wywołuje `core.stop_9a` (współdzielone z
`kpir`) i `ksef.wyslij`/`ksef.auth`, a `faktury/wystaw.py` importuje też `kontrahenci`, `oss`, `podatki` i `dokumenty`. Zaksięgowanie przychodu w KPIR po udanym wystawieniu jest
sklejką w warstwie usług (`uslugi.faktury.wystaw_i_zaksieguj`, wspólną dla wiersza poleceń, okna i strony), analogicznie do wzorca
`podatki`/`kpir` — **zbudowane**. `faktury wystaw` woła ją automatycznie po każdym wystawieniu, więc
faktura zawsze ląduje w KPIR w tej samej operacji: numer KSeF (jeśli już znany, tryb `online`) trafia
od razu do kolumny 3, a dla trybu `offline` wpis powstaje z pustą kolumną 3, uzupełnianą później przez
`ksef dosylka` przez `kpir.zamkniecie.uzupelnij_nr_ksef` (jedyny dozwolony wyjątek od blokady
zamkniętego miesiąca z — działa niezależnie od tego, czy miesiąc jest już zamknięty, dowód w
`tests/test_integracja_faktury_kpir.py`). Powiązanie wpisu KPIR z fakturą idzie przez
`kpir_wpis.zrodlo_typ='faktura_sprzedazy'` + `zrodlo_id=faktura_sprzedazy.id` (istniejące pole, nie
nowa kolumna).

Odmowy KPiR (zamknięty miesiąc przychodu, brak remanentu roku przychodu, data po zakończeniu
działalności) padają w `uslugi.faktury.wystaw_i_zaksieguj` PRZED rezerwacją numeru i wysyłką do KSeF, bo
ten sam predykat co plan (`uslugi.kartoteka.wymagaj_ksiegowania_przychodu_przed_numerem`). Odmowa, która
mimo to padnie po wysyłce, wraca w wyniku jako `odmowa_kpir`: rejestr VAT i PDF zostają zapisane, a
faktura jest na liście niezaksięgowanych. Zaliczka (ZAL) i faktura do paragonu (FP) nie idą do KPiR;
korekta zaliczki (KOR_ZAL, seria FK) i korekta FP dziedziczą to po korygowanej. Zaliczka, która pokryła
całe zamówienie, daje przychód dopiero przy wykonaniu: `faktury wykonanie-zaliczki --zaliczka ID [ID ...] --data
RRRR-MM-DD` (netto każdej zaliczki, dzień wykonania, `zrodlo_id` = id zaliczki). Jeden wpis w `--zaliczka` to jedna zaliczka pokrywająca zamówienie; kilka zaliczek tego samego nabywcy podajesz razem, gdy ich suma brutto równa się brutto zamówienia (każda niesie pełne zamówienie w XML). Wykonanie odmawia, gdy suma brutto zaliczek nie równa się brutto pozycji zamówienia z XML (`Zamowienie`), gdy zamówienia są różne albo gdy korekta czy ROZ tej zaliczki ma nierozstrzygniętą wysyłkę: zaliczka częściowa daje przychód w fakturze ROZ. Dla podatnika na ryczałcie wykonanie odmawia (KPiR, którego ryczałt nie prowadzi); przychód wpisuje w ewidencji ryczałtu sam. Faktura ROZ z zaliczką, której przychód jest już w KPiR, odmawia przed numerem. Faktura ROZ odmawia przed numerem także wtedy, gdy korekta którejś z jej zaliczek ma nierozstrzygniętą wysyłkę (najpierw `ksef rozstrzygnij`). Nierozliczone zaliczki są na
liście `faktury niezaksiegowane` jako informacja, nie jako blokada zamknięcia miesiąca.

Faktura podatnika na ryczałcie (FV, ROZ, korekta) idzie do KSeF i do rejestru VAT, ale nie do KPiR, bo ryczałt tej księgi nie prowadzi. Jej przychód podatnik wpisuje w ewidencji ryczałtu (`ryczalt przychod dodaj`, punkt art. 12 i dowód podaje sam); wynik wystawienia o tym przypomina. Program nie sprawdza jeszcze, czy każda taka faktura ma wpis w ewidencji.

- **`model.py`**: `DaneFaktury`/`Podmiot`/`PozycjaFaktury`. Status VAT sprzedawcy jest PARAMETREM
  (`tryb_vat: "vat" | "zwolniony_113"`), nie stałą — dziś (firma niezarejestrowana jako VAT czynny)
  używane jest `zwolniony_113`; po VAT-R przełącznik na `vat` nie wymaga zmiany kodu.
- **`numeracja.py`**: numeracja ciągła `FV/{rok}/{nn}`, odporna na przerwanie w połowie (transakcja
  `BEGIN IMMEDIATE`, żaden numer nie ginie ani się nie powtarza — dowód w
  `tests/test_faktury_numeracja.py`, w tym symulacja awarii między INSERT a COMMIT).
- **`fa3.py`**: generator XML FA(3) drzewem `lxml.etree` (bezpieczne escapowanie danych kontrahenta),
  zwalidowany wprost wobec `eliczydlo/core/schematy_xsd/schemat_FA(3)_v1-0E.xsd` dla obu trybów VAT.
- **`wystaw.py`**: orkiestracja — `core.stop_9a.sprawdz()` PRZED rezerwacją numeru (żeby blokada nie
  marnowała numeru), `kontrahenci.bialalista.sprawdz()` (wyłącznie ostrzeżenia), budowa+walidacja
  FA(3), zapis XML, wysyłka `ksef.wyslij` (tryb `online`) albo status `offline` (tryb `offline`, bez
  wysyłki — dosłanie to osobne polecenie `ksef dosylka`, patrz `ksef/README.md`). Tryb offline bez
  przypadku to offline24 (art. 106nda ust. 1-2 ustawy o VAT, t.j. Dz.U. 2026 poz. 1263): legalny
  w każdym roku, z dosyłką do KSeF niepóźniej niż w następnym dniu roboczym po dniu wystawienia;
  każdą fakturę offline z programu dosyła się w terminie (`ksef dosylka`), poza przypadkiem `komunikat`. Okresowy wyjątek z art. 145m ustawy
  o VAT (sprzedaż do 10 000 zł w miesiącu, do 31.12.2026) dotyczy tylko faktur elektronicznych i papierowych
  wystawianych poza KSeF. Program takich faktur nie wystawia i limitu nie liczy. Zadeklarowaną awarię podaje opcja
  `--awaria` o wartości: `awaria` (ogłoszona w Biuletynie Informacji Publicznej, art. 106ne ust. 1
  w zw. z art. 106nf, dosyłka 7 dni roboczych od zakończenia), `niedostepnosc` (art. 106nh, dosyłka
  następny dzień roboczy po zakończeniu) albo `komunikat` (ogłoszona w środkach przekazu,
  art. 106ng w zw. z art. 106nf ust. 7 i art. 106nha pkt 2, bez dosyłki). Przypadek zapisuje się
  w kolumnie `faktura_sprzedazy.offline_przypadek` (migracja 0052) i w dzienniku zdarzeń; walidacja
  wartości i wymagania trybu offline biegnie PRZED rezerwacją numeru.
- **`wizualizacja.py`**: PDF z kodem QR KOD I (`segno`, URL z `ksef/kody_qr.py`, opis w
  `ksef/README.md`) i z KOD II dla faktury offline, gdy jest certyfikat offline (`core.sekrety`,
  `ksef-offline-{środowisko}.p12`). Etykieta pod KOD I to numer KSeF, a gdy go nie ma: `"OFFLINE"` dla faktury offline i `"BEZ NUMERU"` dla faktury wysłanej online, pod KOD II
  `"CERTYFIKAT"`. Szata graficzna należy do podmiotu: sekcja `[faktura]` w config.toml (`logo`,
  `znak_wodny`, `kolory`, `kontakt`; REGON w stopce z `[firma] regon`), czytana przez
  `marka_z_konfiguracji()` PRZED wysyłką do KSeF. Bez sekcji — ten sam układ bez logo, w czerni.
  Obrazy marki leżą obok configu (`marka/`), nie w gicie. Nazwy pozycji łamią się w wiersze
  (nigdy nie są obcinane), tabela przechodzi na kolejne strony, stopka numeruje „strona x z n”.

### Realny E2E na `api-test.ksef.mf.gov.pl`

`tests/test_faktury_wystaw_e2e_ksef_test.py` (`pytest -m ksef_test`) wystawia i wysyła fakturę jako
sprzedawca testowy (NIP 1122003017, self-signed certyfikat testowy) przez pełny łańcuch
`faktury.wystaw.wystaw()` — przykładowy wynik: numer KSeF
`1122003017-20260825-967E7C800000-E0`, status `przyjeta` (UPO odebrane w tej samej sesji).

### Blokady

- Faktura offline bez numeru KSeF i bez certyfikatu offline: PDF nie powstaje (`faktury.pdf_bez_kodu_ii`,
  przy wystawieniu pole `sciezka_pdf` puste). PDF powstaje po dosłaniu, przy odtworzeniu z numerem KSeF.

## Plany faktur (kartoteka)

Plan (`plan_faktury`) to przygotowana faktura, która czeka na zatwierdzenie. Przygotowuje go
`faktury podobna` (wzorem istniejącej faktury) albo szablon cykliczny; zatwierdza
`faktury wystaw-z-planu`, a okno i strona wołają ten sam adapter `klienci.polecenia.wystaw_fakture_z_planu`.
Plan „podobnej” z usługą z art. 19a ust. 3 i 4 albo ust. 5 pkt 4 nie niesie okresu rozliczeniowego: zatwierdzenie
przyjmuje go jako `--okres-od` i `--okres-do` (koniec równy dacie sprzedaży, także po `--data-sprzedazy`), a bez okresu
odmawia przed numerem i mówi, gdzie go podać.
Tak samo potwierdzenie wywozu (`--potwierdzenie-wywozu`, okno, strona): plan nie niesie go z faktury 0 EX do nabywcy z UE.
Z faktury w walucie obcej albo z pozycją OSS `faktury podobna` odmawia przy zapisie: kurs i stawka państwa
konsumenta zależą od dnia nowej faktury, więc taką fakturę wystawia się zwykłym formularzem. `faktury podobna`
pyta o JST i GV (`--jst tak|nie --gv tak|nie`, przy „tak” `--jst-nip`, `--jst-nazwa`, `--gv-nip`, `--gv-nazwa`) tak
jak szablon: odpowiedzi starej faktury w XML nie są dowodem (program wpisywał tam „nie” bez pytania), więc brak
odpowiedzi to odmowa przed numerem i przed zapisem planu (kod `kartoteka.znaczniki_brak`). Szablon cykliczny
przyjmuje NIP nabywcy tylko z dziesięcioma cyframi (myślniki i spacje zdejmuje) i tryb VAT zgodny ze stawkami.
Szablon niesie odpowiedzi na znaczniki JST i GV (kolumny `jst`, `gv` i NIP oraz nazwy Podmiot3; NULL to brak
odpowiedzi). Przy zakładaniu szablonu (`faktury cykliczne dodaj --jst tak|nie --gv tak|nie`) odpowiedź jest
wymagana, a poleceniem `faktury cykliczne znaczniki --id N` uzupełnia się ją w starym szablonie. Plan bez
odpowiedzi odmawia przed numerem i wskazuje to polecenie; plan z szablonu bierze brakującą odpowiedź z szablonu
w chwili wystawienia. Rolę Podmiot3 ustala znacznik (8 dla JST, 10 dla GV). Przy GV „tak” faktura dotyczy członka grupy VAT: nabywcą jest grupa, a członek idzie do Podmiot3 z rolą 10. Program odmawia przed numerem, gdy NIP członka równa się NIP nabywcy.
Zmiana odpowiedzi w szablonie idzie do planów tego szablonu w stanie `czeka` (w tej samej transakcji, z numerami planów w dzienniku zdarzeń); plany `wystawiana`, `wystawiona` i `odrzucona` zostają jak były. Plan „podobna” nie ma szablonu, więc brak odpowiedzi w jego nagłówku to odmowa z poleceniem: odrzucić plan i przygotować „podobną” ponownie. Podgląd planu pokazuje odpowiedzi tak, jak pójdą na fakturę.

Stany: `czeka` -> `wystawiana` -> `wystawiona` (ma numer) albo `odrzucona` (KSeF odmówił). `porzucona`
to jawne odrzucenie przez właściciela, także rozstrzygnięcie `wystawiana` bez wyniku.

Przed oznaczeniem planu jako `wystawiana` biegną wszystkie odmowy, które mogą paść bez skutku:

- `uslugi.kartoteka.wymagaj_ksiegowania_przychodu_przed_numerem`: zamknięty okres przychodu na OBU
  torach przez jeden predykat `uslugi.zamkniecie_okresu.czy_miesiac_zamkniety` (księgi handlowe pyta
  o miesiąc daty sprzedaży, bo dekretacja wybiera okres po niej; kod `kartoteka.plan_okres_zamkniety`),
  a na torze KPiR dodatkowo data po zakończeniu działalności (`kpir.po_zakonczeniu`, bramka
  `uslugi.kpir.wymagaj_przed_zakonczeniem`) i brak remanentu początkowego roku przychodu (data przychodu z
  `data_przychodu_pit`);
- `uslugi.faktury.sprawdz_przed_numerem`: art. 9a, domyślny rachunek własny, wpis `[faktura]`
  w configu i otwarta próba KSeF na niedokończonym szkicu. Ten sam warunek `wystaw` sprawdza
  ponownie w swojej transakcji.

Awaria PRZED wysyłką, przy której nic nie wyszło poza szkicem `robocza` (liczniki prób KSeF i faktur
poza `robocza` się nie zmieniły), cofa plan do `czeka` (`cofnij_wystawianie_przed_ksef`). Następne
wystawienie wznawia ten sam numer. Awaria po próbie wysyłki albo po zapisie faktury zostawia plan
`wystawiana`, bo powtórka wystawiłaby drugą taką samą fakturę. Wznowienie (`faktury plan wznow --id`,
okno i strona) najpierw pyta KSeF o numer tej faktury: doszła, to domyka księgi bez wysyłki; nie doszła,
to szkic zostaje z tym samym numerem, a plan `wystawiana` czeka na ponowienie wysyłki (`faktury ponow-wysylke --id`),
potem na wznowienie. Plan z fakturą w toku nie da się porzucić
(`faktury plan odrzuc` odmawia), bo mogła już wyjść do KSeF.

Szkic zamknięty poleceniem `faktury zamknij-szkic` (opis w `ksef/README.md`) przy wznowieniu daje plan `odrzucona`. Z tego planu nie wystawi się drugiej faktury: `odrzucona` nie wraca do `czeka`, a szkic z próbą wysyłki tam nie wraca (`cofnij_plan_do_czeka`).

Komunikat ma dwa warianty. Rozpoznaje je wpis dziennika `faktura_szkic_zamkniety` i to, czy była próba wysyłki, nie powód. Po próbie, która nie doszła, komunikat mówi o zamknięciu po próbie wysyłki, a zastępczą wystawia się poleceniem `faktury wystaw ... --zastepuje NUMER`, z nowym numerem. Bez próby (szkic nie wyszedł do KSeF) komunikat mówi o zamknięciu bez wysyłki do KSeF: `--zastepuje` pojawia się tylko wtedy, gdy szkic zastępował inną fakturę, a w pozostałych przypadkach wystawia się nową fakturę bez zastępowania. Szkic bez próby wysyłki z zapisanym nabywcą zamyka się bez pytania KSeF w każdym trybie. Wystawienie dla innego nabywcy albo z inną korygowaną fakturą odmawia `faktury.szkic_innego_nabywcy` przed rezerwacją numeru, a odpięcie wskazania zastępowanej zdejmuje też nabywcę szkicu bez próby.

Daty: `--data-wystawienia` nie rusza daty sprzedaży. Data przychodu w PIT to wcześniejsza z dat
sprzedaży i wystawienia (art. 14 ust. 1c ustawy o PIT), a data sprzedaży trafia na fakturę
(art. 106e ust. 1 pkt 3 ustawy o VAT). Zmienia ją wyłącznie jawne `--data-sprzedazy` (CLI, okno i strona).

Art. 9a przy zatwierdzeniu: nabywca z listy `[podatki] nip_pracodawcow` wymaga potwierdzenia. Listy nie czyta spółka z o.o. (`forma_prawna = "sp_zoo"`): płaci CIT i nie ma pracodawcy w rozumieniu art. 9a ust. 3 PIT, więc jej faktura nie czeka na potwierdzenie.
Okno pokazuje ostrzeżenie w osobnym pytaniu przed pytaniem o wysyłkę, a strona odmawia bez zaznaczenia
potwierdzenia, zanim plan trafi do kolejki. CLI: `faktury wystaw-z-planu --potwierdz-9a`.

Ponowienie `faktury podobna` z tą samą fakturą i datą wystawienia jest odmawiane, dopóki pierwszy
plan czeka (`kartoteka.plan_juz_czeka`). Drugi plan dałby drugą taką samą fakturę.

`faktury cykliczne uruchom` drukuje przed zapisem zaległe terminy bez planu; sprzed miesiąca
`--do`. Program nie wie, czy wystawiono je poza nim, więc przygotuje plan na każdy z nich. Okno i strona
pokazują te same terminy przed zapisem i wymagają potwierdzenia, zanim cokolwiek zapiszą. Zbędny plan
odrzuca `faktury plan odrzuc --id`; odrzucony termin nie wraca.
