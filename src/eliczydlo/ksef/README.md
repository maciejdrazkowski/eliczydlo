# `ksef`

Auth (challenge → XAdES-BES → token sesyjny), pull faktur zakupowych, push FA(3), UPO, tryb
offline24. Uwierzytelnianie i pobieranie (`auth.py`, `pull.py`) jest
zweryfikowane na żywym `api-test.ksef.mf.gov.pl`. Wysyłka
(`wyslij.py`) i dosyłka faktur offline24 (`dosylka.py`) też
(patrz sekcje niżej). Certyfikat do logowania i certyfikat offline (podpis KOD II) da się pozyskać przez API
(`certyfikaty.py`, sekcja niżej). KOD I i KOD II na wydruku liczy `kody_qr.py` (sekcja
"Kody QR KOD I / KOD II").

## Wnioski o certyfikaty (`certyfikaty.py`)

`python -m eliczydlo ksef certyfikat-wniosek --typ authentication|offline --nazwa NAZWA
[--srodowisko test|demo]` — droga wejścia do KSeF bez pliku .p12 z aplikacji web. Program
uwierzytelnia się podpisem XAdES (certyfikat, który już ma), składa wniosek o certyfikat
typu **Authentication** (logowanie) albo **Offline** (podpis KOD II przy fakturach
offline24), czeka na wystawienie i zapisuje certyfikat z kluczem do katalogu sekretów:
`ksef-{srodowisko}.p12` (czytany od razu przez `ksef.auth`) albo
`ksef-offline-{srodowisko}.p12`. Plik czekający na wystawienie
(`ksef-{srodowisko}-{typ}.wniosek.pem`) powstaje PRZED złożeniem wniosku; dokończenie
przerwanego biegu to ta sama komenda z `--referencja NR` (bez `--nazwa`). Produkcja
(`--srodowisko prod`) odmawia: pierwsza autoryzacja na produkcji wymaga osobnego
sprawdzenia przed pierwszą wysyłką.

Granice wynikające z dokumentacji MF i OpenAPI 2.0:

- wniosek idzie wyłącznie po sesji z podpisu XAdES (token KSeF nie pozwala), a dane DN do CSR
  pochodzą z `/certificates/enrollments/data`, czyli z certyfikatu użytego do uwierzytelnienia;
  zmiana ich w CSR = odrzucenie wniosku;
- przez API nie ma logowania Profilem Zaufanym, więc PIERWSZY certyfikat podmiotu wymaga
  certyfikatu do podpisu z innego źródła (podpis kwalifikowany, pieczęć firmowa albo certyfikat
  z aplikacji web). Każdy następny wniosek chodzi już z certyfikatu wewnętrznego KSeF;
- limity wniosków i certyfikatów („canRequest") sprawdzone przed złożeniem; POST wniosku jest
  celowo poza listą ponowień 429 (`ponawianie.BEZPIECZNE_WYWOLANIA`), bo tworzy zasób.

Zweryfikowane E2E na żywym `api-test.ksef.mf.gov.pl` (testy `ksef_test` w
`tests/test_ksef_certyfikaty_e2e.py`): Authentication i Offline kończą plikiem .p12, kolejne
uwierzytelnienie biegnie z pliku, nie z fallbacku.

## Kody QR KOD I / KOD II (`kody_qr.py`)

KOD I to link do faktury w KSeF: `https://{host}/invoice/{NIP}/{DD-MM-RRRR}/{skrót}`.
Skrót to SHA-256 pliku faktury w Base64URL bez dopełnienia. Host zależy od środowiska:
`test` daje `qr-test.ksef.mf.gov.pl`, `demo` daje `qr-demo.ksef.mf.gov.pl`, `prod` daje
`qr.ksef.mf.gov.pl` (tabela z `kody-qr.md`).

KOD II jest tylko przy fakturze offline (`tryb_wystawienia = 'offline'`):
`https://{host}/certificate/Nip/{NIP}/{NIP}/{numer seryjny}/{skrót}/{podpis}`. Podpis liczy się
z ciągu bez `https://` i bez końcowego `/`. ECDSA P-256 daje r || s po 32 bajty (IEEE P1363),
RSA daje RSASSA-PSS z SHA-256, MGF1 z SHA-256 i solą 32 bajty. Oba w Base64URL bez dopełnienia.
Numer seryjny to numer X.509 certyfikatu offline w hex, wielkimi literami.

Certyfikat offline czyta się z `ksef-offline-{środowisko}.p12` w katalogu sekretów, bez hasła
(tak zapisuje go `ksef certyfikat-wniosek --typ offline`). Brak pliku nie blokuje wystawienia,
ale faktura offline bez numeru KSeF nie dostaje PDF-u (`faktury.wizualizacja.pdf_bez_kodu_ii`).
Uszkodzony albo nieczytelny plik nie blokuje wystawienia: PDF nie powstaje. Przed dosyłką nie da się o ten PDF poprosić.
Przyczynę odmowy PDF-u pokazuje wynik `ksef dosylka` (`wizualizacja.powod_odmowy`).

## Dosyłka faktur offline24

`python -m eliczydlo ksef dosylka [--srodowisko test|prod]` — mitygacja ryzyka nr 3 planu (awaria
KSeF w dniu wystawienia). Znajduje wszystkie `faktura_sprzedazy` ze `status='offline'` poza
przypadkiem `komunikat` (kolumna `offline_przypadek`, migracja 0052: awaria ogłoszona w środkach
społecznego przekazu, art. 106ne ust. 3 w zw. z art. 106ng, art. 106nf ust. 7 i art. 106nha pkt 2
ustawy o VAT — dosyłki nie ma wcale, więc taka faktura nigdy nie wraca na tę listę), wysyła
DOKŁADNIE ten sam plik XML, który powstał przy `faktury wystaw --tryb offline` (bez ponownego
budowania faktury — treść offline nie może się zmienić między wystawieniem a dosłaniem), aktualizuje
status/numer KSeF/UPO. Termin dosyłki offline24 (następny dzień roboczy po dniu wystawienia,
art. 106nda ust. 2) liczy `dosylka.termin_dosylki_offline24` — korzysta z niego skrzynka pracy
(źródło „Dosyłki offline24”). Skrzynka pokazuje fakturę niedosłaną od razu po wystawieniu, z terminem, a po terminie jako „po terminie”. Operuje
bezpośrednio na SQL `faktura_sprzedazy`, tak jak `pull.py` operuje na `faktura_zakupu` — bez
importu modułu `faktury`.

Zmiana przypadku po wystawieniu i data zakończenia przyczyny:
`python -m eliczydlo ksef przypadek --faktura ID [--awaria awaria|niedostepnosc|komunikat|offline24]
[--zakonczono RRRR-MM-DD] [--poczatek RRRR-MM-DD]` — jedna funkcja `uslugi.ksef.zadeklaruj_przypadek_offline` (reguła 4),
kolumny `offline_przypadek`/`offline_przypadek_zakonczono` (migracja 0052/0053) i dziennik zdarzeń
zmieniają się razem. Data zakończenia pochodzi z komunikatu MF (art. 106ne ust. 1 i 4) i jest
walidowana: nie z przyszłości, nie przed datą wystawienia, tylko dla przypadków z dosyłką liczoną
od zakończenia. Przejście offline24 na `niedostepnosc` wymaga `--poczatek` (data początku niedostępności
z komunikatu MF): faktura musi być wystawiona w okresie niedostępności (początek nie później niż wystawienie,
art. 106nh ust. 1), a art. 106nha przenosi tylko na awarię i komunikat. Bez daty program odmawia i zostawia termin offline24. Termin liczy `terminarz.swieta.dzien_roboczy_numer`: awaria — 7. dzień roboczy od
zakończenia (art. 106nf ust. 4), niedostępność i offline24 — następny dzień roboczy (art. 106nh
ust. 2, art. 106nda ust. 2). `dosylka` tej daty nie wymaga — wysyłka przed terminem jest legalna.
Skrzynka pracy pokazuje awarię i niedostępność bez daty jako pozycję bez terminu („Do decyzji"),
a po wpisaniu daty — skrzynka liczy termin: do jego upływu pokazuje „czeka na wysłanie”, a po nim „po terminie”.

Po udanej dosyłce (`uslugi.ksef.dosylka_i_eksportuj`; CLI tylko drukuje wynik) uzupełnia kolumnę 3 (nr KSeF)
odpowiadającego wpisu KPIR przez `kpir.zamkniecie.uzupelnij_nr_ksef` — działa niezależnie od tego,
czy miesiąc jest już zamknięty (dowód: `tests/test_integracja_faktury_kpir.py`, scenariusz z
zamkniętym miesiącem). Testy: `tests/test_ksef_dosylka.py` (mock).

Środowisko faktury offline: dosyłka wysyła ją tylko do środowiska zapisanego przy wystawieniu
(`faktura_sprzedazy.srodowisko_offline`, migracja 0277). Wiersz bez środowiska albo z innym niż wybrane
jest pomijany z powodem (`status == 'pominieta'`), a reszta partii idzie dalej. Środowisko wiersza sprzed
migracji ustawia człowiek: `python -m eliczydlo ksef srodowisko-offline --faktura-id ID --srodowisko test|prod`
(`klienci.polecenia.ustaw_srodowisko_offline`, to samo w oknie i na stronie).

Zmiana już zapisanego środowiska wymaga potwierdzenia, które pokazuje stare i nowe środowisko: w CLI flaga
`--potwierdzam` (bez niej program podaje stare i nowe i nic nie zmienia), w oknie pytanie z obiema wartościami,
na stronie napis `ZMIEN ŚRODOWISKO NUMER Z STARE NA NOWE`, który odmowa podaje przed zapisem. Po każdej próbie
wysyłki (otwartej albo zamkniętej) zmiana jest odmawiana zawsze, także z potwierdzeniem: próba mogła już
dojść do KSeF w zapisanym środowisku. Każdy zapis idzie do dziennika z poprzednią wartością.

## Przerwana wysyłka: otwarta próba i wyjście z niej (`proba.py`, `rozstrzygnij.py`)

Przed każdym żądaniem wysyłkowym powstaje wiersz `proba_wysylki_ksef` (migracja 0014),
zatwierdzony PRZED wyjściem do sieci. Wiersz bez `zakonczono_ts` znaczy „wyszliśmy do KSeF i nie
wiemy, co się stało" — i blokuje kolejną wysyłkę tej faktury. Blokują ją OBIE ścieżki:
`faktury.wystaw` (online) i `ksef.dosylka` (offline24), przez wspólną straż
`ksef.proba.odmow_gdy_otwarta`. Dosyłka sprawdza całą partię PRZED uwierzytelnieniem, więc
odmowa nigdy nie zostawia części faktur wysłanej.

Wyjście z tego stanu to cztery polecenia:

```
python -m eliczydlo ksef proby                       # co jest zablokowane i dlaczego
python -m eliczydlo ksef rozstrzygnij --proba ID     # zapytaj KSeF o rzeczywisty stan
python -m eliczydlo ksef rozstrzygnij-recznie --proba ID \
    (--doszla --nr-ksef NUMER | --nie-doszla) --potwierdzam --uzasadnienie "..."
python -m eliczydlo ksef odrzuc-numer-zajety --proba ID --potwierdzam --uzasadnienie "..."
```

- **Odpowiedź 440** (duplikat) zostawia próbę otwartą. Gdy pod numerem faktury jest w KSeF INNY
  dokument, `odrzuc-numer-zajety` zamyka próbę wynikiem `odrzucona` i ustawia fakturze status
  `odrzucona` z powodem, tak jak odrzucenie przez KSeF. Faktura zastępcza wystawia się wtedy
  zwykłą drogą (`faktury wystaw --zastepuje NUMER`). Droga działa tylko dla próby z zapisaną odpowiedzią
  440 (`ksef.proba.dostala_duplikat`), wymaga `--potwierdzam` i uzasadnienia, a faktura nie może mieć
  numeru KSeF. Po odrzuceniu ujęcie faktury (KPiR, rejestr VAT, dekrety) zdejmuje się tą samą drogą co przy dosyłce; porażka storna i eksportu wraca w wyniku, a odrzucenie zostaje. Ponowienie zdjęcia: `python -m eliczydlo ksef zdejmij-ujecie --faktura ID`. Ta sama usługa jest w oknie („Numer zajęty przez inny dokument”, „Zdejmij ujęcie…”) i na stronie.
  W dosyłce taka faktura zostaje offline z powodem, a reszta partii idzie dalej.

- **Ponowienie szkicu po próbie zamkniętej jako „nie doszła”** (`faktury.wystaw.ponow_wysylke_zapisanej`):
  szkic (`robocza`) z zamkniętą próbą (wynik `blad`, `proba.WYNIK_NIE_DOSZLA`) wysyła się DOKŁADNIE tym samym
  zapisanym XML, bez formularza. Trzy drogi tej samej funkcji: `python -m eliczydlo faktury ponow-wysylke --id N`,
  przycisk „Ponów wysyłkę…” w oknie (zaznaczony szkic) i „Ponów wysyłkę” na karcie faktury na stronie. Strona
  zleca ją przez kolejkę (rodzaj `ksef_ponow_wysylke`). Szkic bez próby albo z otwartą próbą takiej akcji nie ma.
  Faktura ZAL w księgach spółki wymaga formy zapłaty (`--forma-zaplaty rachunek|kasa|mpp`, pole w oknie i na stronie),
  bo od niej zależy konto wpłaty; bez formy odmowa `faktury.forma_zaplaty_brak` stoi przed wysyłką. Usługa decyduje,
  czy forma jest potrzebna (`forma_zaplaty_zaliczki_wymagana`), klienci tego nie liczą.
  Po przyjęciu księgowanie domyka `faktury dokoncz-ksiegowanie` (dla ZAL w spółce także z `--forma-zaplaty`). Szkic bez wpisu `faktura_zbudowana` wznawia się
  tylko, gdy skrót wiersza `dokument` zgadza się z plikiem pod `sciezka_xml` (`proba._zapisana_tresc_z_dokumentu`).

- **Zamknięcie szkicu, którego nie da się ponowić** (`python -m eliczydlo faktury zamknij-szkic --id N --uzasadnienie "..." --potwierdzam`,
  dla `prod` także `--potwierdzam-srodowisko`): szkic (`robocza`, online, bez numeru KSeF), w którym każda próba jest otwarta albo
  zamknięta jako „nie doszła”, zamyka się jako `odrzucona` z powodem. Najpierw to samo zapytanie KSeF o KAŻDĄ próbę
  szkicu (okno każdej), bo każda mogła dojść. Znaleziona faktura, błąd albo brak odpowiedzi, a także karencja 30 minut
  od pierwszej próby, to odmowa i nic nie zapisane. Zamknięta próba zostaje z historią (wynik i czas bez zmian), zamyka
  się tylko otwarta. Świeży odczyt w transakcji sprawdza, że zestaw prób się nie zmienił. Ta sama usługa jest w oknie
  („Zamknij szkic…”) i na stronie (rodzaj kolejki `ksef_zamknij_szkic`, potwierdzenie frazą `ZAMKNIJ SZKIC ŚRODOWISKO NUMER`).
  Szkic bez próby wysyłki (`robocza`, bez numeru KSeF, z zapisanym nabywcą) zamyka się bez logowania i bez pytania KSeF,
  w jednej transakcji, po świeżym sprawdzeniu stanu. Dziennik dostaje `faktura_szkic_zamkniety` z `proba_id` None i pustą listą prób;
  fraza to wtedy `ZAMKNIJ SZKIC NUMER`. Okno, strona i CLI pokazują to samo zdanie o zastępstwie (`polecenie_zamiast_zamknietego_szkicu`):
  po próbie za numer szkicu (`--zastepuje`); bez próby za zastępowaną fakturę, jeśli szkic jakąś zastępował, a w pozostałych
  przypadkach nową fakturę bez zastępowania. Taki szkic nie trafia na listę `faktury odrzucone` i nie blokuje JPK.

- **`rozstrzygnij`** pyta `POST /invoices/query/metadata` z `subjectType=Subject1` (podmiot 1 =
  sprzedawca, czyli my — `pull` używa `Subject2`, bo tam chodzi o zakupy), w oknie ±48 h wokół
  `rozpoczeto_ts`, po `dateType=Invoicing`. Naszą fakturę rozpoznaje po `invoiceNumber` (numer
  własny, `P_2` w FA(3), czyli `faktura_sprzedazy.numer`) plus `seller.nip`, gdy KSeF go zwraca.
  Uznanie za doszłą wymaga też zgodnego skrótu: pole `invoiceHash` z metadanych (base64 SHA-256, to samo
  kodowanie co w żądaniu wysyłki) musi być równe skrótowi naszego XML. Brak pola, brak pliku XML albo
  niezgodność daje `nierozstrzygniete` z numerem KSeF do ręcznego sprawdzenia. Pole opisuje schemat
  `InvoiceMetadata` w opisie API KSeF.
  Trzy wyniki: **doszła** (zamyka próbę, ustawia `status='przyjeta'` i `nr_ksef` w jednej
  transakcji, uzupełnia kolumnę 3 KPIR), **nie doszła** (zamyka próbę jako `blad` — faktura
  odblokowana do ponownej wysyłki), **nierozstrzygnięte** (NIC nie zapisuje).
  Każda wątpliwość — niedostępny KSeF, odrzucone zapytanie, próba młodsza niż 30 minut — daje
  „nierozstrzygnięte", nigdy „nie doszła": błędne „nie doszła" produkuje duplikat w rejestrze
  krajowym, czyli dokładnie to, przed czym broni cały mechanizm. UPO nie jest przy tym pobierane —
  rozstrzygnięcie ustala numer KSeF, nie dokument UPO.
- **`rozstrzygnij-recznie`** zapisuje to, co człowiek zastał w aplikacji KSeF — droga awaryjna na
  wypadek niedostępnego KSeF przy napiętym terminie. Wymaga jawnego `--potwierdzam` i
  `--uzasadnienie`. W dzienniku zdarzeń ląduje jako osobna operacja
  `faktura_proba_rozstrzygnieta_recznie` (automatyczna to `faktura_proba_rozstrzygnieta`), z polem
  `sposob: "reczny"` — decyzja człowieka jest odróżnialna od ustalenia programu. Przy `--doszla`
  numer musi mieć 35 znaków, NIP sprzedawcy faktury na początku i poprawną sumę kontrolną CRC-8
  (`ksef/numer.py`, `blad_numeru_ksef`); inaczej odmowa przed zapisem, z podaniem powodu.

Testy: `tests/test_ksef_rozstrzygnij.py`.

### Stronicowanie (`hasMore`) przy zapytaniu o metadane

`pull._zapytaj_metadane` i `rozstrzygnij._zapytaj_o_nasze_faktury` pytają KSeF stronami
(`pageOffset`/`pageSize`) i idą po kolejne strony, dopóki odpowiedź niesie `hasMore: true`.
Implementacja była poprawna, ale bez testu ćwiczącego więcej niż jedną stronę — luka
zamknięta testami `test_pull_scala_faktury_z_wielu_stron_odpowiedzi`
(`tests/test_ksef_pull.py`) i `test_zapytaj_o_nasze_faktury_scala_wyniki_z_wielu_stron`
(`tests/test_ksef_rozstrzygnij.py`): obie sprawdzają, że druga strona jest w ogóle poproszona i że
wynik ze WSZYSTKICH stron trafia do jednego, sklejonego rezultatu.

### Wiele otwartych prób na jedną fakturę

Baza nie dopuszcza dwóch otwartych prób na jedną fakturę: unikalny indeks z migracji 0025 (`WHERE zakonczono_ts IS NULL`) odrzuca drugą. Przy normalnej pracy druga próba nie powstaje, bo `ksef.proba.odmow_gdy_otwarta` blokuje wysyłkę, dopóki pierwsza otwarta próba tej samej faktury nie zostanie zamknięta. Druga próba może powstać dopiero po zamknięciu pierwszej. Wtedy `rozstrzygnij` mogłoby zapisać numer KSeF inny niż już zapisany w fakturze: punkt 1 poniżej odmawia takiego zapisu.

Dwie poprawki w `rozstrzygnij.py`, obie „program ma odmawiać, gdy nie wie, a nie zgadywać":

1. **`_zamknij`** odmawia (`KsefError`, kod `ksef.rozstrzygnij`) zapisania numeru KSeF, jeżeli faktura ma już
   zapisany numer RÓŻNY od tego, który to rozstrzygnięcie właśnie chce zapisać. Ten sam numer
   (powtórne potwierdzenie tej samej prawdy) jest dozwolony i idempotentny — straż łapie
   ROZBIEŻNOŚĆ, nie każdy drugi zapis. Test: `test_druga_otwarta_proba_z_innym_numerem_ksef_jest_odrzucana`
   / `test_druga_otwarta_proba_z_tym_samym_numerem_ksef_jest_idempotentna`.
2. **`_dopasuj`** (dopasowanie faktury w odpowiedzi KSeF po `invoiceNumber`+NIP) zwracał kiedyś
   pierwsze trafienie z brzegu — gdyby KSeF zwrócił WIĘCEJ NIŻ JEDNO dopasowanie (co samo w sobie
   wyglądałoby na duplikat w rejestrze krajowym), program cicho wybierałby jedno z nich zamiast to
   zgłosić. Teraz więcej niż jedno dopasowanie daje `nierozstrzygniete` z jawnym opisem obu numerów
   KSeF. Test: `test_wiele_dopasowan_w_ksef_daje_nierozstrzygniete`.

Poza tymi dwiema poprawkami: rozstrzygnięcie „nie doszła” nie zmienia statusu ani `nr_ksef` faktury. Zamyka próbę, a faktura wraca do wysyłki.
Podwójne zaksięgowanie do KPIR nie grozi — `uslugi.ksef._uzupelnij_kolumne3` jest idempotentne
(kolumna 3 raz wypełniona nie jest nadpisywana).

### Routing błędu domenowego w oknie prób KSeF

`gui.dialogi_proby_ksef.PrzerwaneWysylkiDialog` rejestruje wszystkie cztery swoje polecenia
(`_POL_LISTA`, `_POL_ZAPYTAJ`, `_POL_ZAPISZ_RECZNIE`, `_POL_ODRZUC_ZAJETY`) w `RouterBledow` już od pierwszej wersji —
ścieżka udana (trzy wyniki „Zapytaj KSeF") miała testy, ale ścieżka błędu (np. próba rozstrzygnięta
przez inny proces MIĘDZY odświeżeniem listy dialogu a kliknięciem — `wczytaj_probe` rzuca wtedy
`KsefError` z kodem `ksef.rozstrzygnij`, „już rozstrzygnięta") nie miała żadnego testu. Domknięte testem
`test_zapytaj_ksef_gdy_proba_juz_rozstrzygnieta_pokazuje_blad_domenowy`
(`tests/test_gui_ksef_rozstrzyganie.py`) — potwierdza, że taki błąd leci przez `RouterBledow` do
DOKŁADNIE jednego okna `pokaz_blad_domenowy`, a dialog nie zostaje zablokowany w stanie „zajęty".

## Ponawianie po HTTP 429 (`ponawianie.py`)

KSeF limituje żądania w przesuwnym oknie dla pary kontekst i adres IP, a po
przekroczeniu odpowiada `429 Too Many Requests` z nagłówkiem `Retry-After`
(liczba sekund w OpenAPI KSeF 2.0; RFC 9110 dopuszcza też datę HTTP) i
blokuje dostęp na ten czas, wydłużając blokadę przy każdym kolejnym
przekroczeniu (`limity/limity-api.md` w CIRFMF/ksef-api). Dlatego wywołania
bezpieczne czekają tyle, ile mówi KSeF, i ponawiają.

- **Jedno miejsce:** `ksef/ponawianie.py`, funkcja `wywolaj_z_ponowieniem`.
  Ponawia wyłącznie wywołania z listy `BEZPIECZNE_WYWOLANIA` (metoda i
  ścieżka jak w OpenAPI): uwierzytelnienie (`/auth/*`), certyfikaty MF,
  otwarcie i zamknięcie sesji, status sesji, listy faktur sesji, UPO,
  `/invoices/query/metadata`, `/invoices/ksef/{ksefNumber}`, `GET /collective-identifiers/ksef/{ksefNumber}`, `POST /collective-identifiers/invoices` (członkowie identyfikatora zbiorczego) oraz `/certificates/limits`, `/certificates/enrollments/data`, `/certificates/enrollments/{referenceNumber}` i `/certificates/retrieve`. Wywołanie
  spoza listy wraca z pierwszą odpowiedzią, także gdy jest to 429.
- **Nigdy POST faktury:** wysłanie faktury
  (`POST /sessions/online/{referenceNumber}/invoices`) idzie do KSeF wprost,
  bez ponowienia. 429 na tym kroku kończy wysyłkę jak każde inne odrzucenie:
  `KsefError` z kodem `ksef.wyslij`, otwarta próba i rozstrzygnięcie przez `ksef rozstrzygnij`
  (sekcja wyżej). Testy:
  `test_post_faktury_z_429_nie_jest_ponawiany_i_konczy_sie_wyjatkiem_wysylki`
  i `test_dosylka_po_429_na_wyslaniu_faktury_zostawia_probe_otwarta`.
- **Czas:** `Retry-After` w sekundach albo jako data HTTP (różnica wobec
  zegara; data z przeszłości to 0). Brak albo nieczytelny nagłówek: 5 s
  (`ODSTEP_DOMYSLNY_S`), w dzienniku zapisane jako `zrodlo_czasu: "domyslny"`.
- **Limity jednego wywołania:** najwyżej 5 ponowień (`MAKS_PROB`) i 120 s
  łącznego czekania (`LIMIT_CZASU_S`); czekanie, które przekroczyłoby limit,
  w ogóle się nie zaczyna. Po wyczerpaniu limitu wywołanie kończy się
  wyjątkiem dziedziny wołającego (`KsefError` z kodami `ksef.auth`, `ksef.pull`,
  `ksef.wyslij`, a w `rozstrzygnij` `httpx.HTTPStatusError`, czyli
  „nierozstrzygniete") z komunikatem o liczbie ponowień, łącznym czekaniu
  i limicie.
- **Dziennik zdarzeń:** przed każdym czekaniem wpis `ksef_ponowienie`
  (`encja = ksef`; `dane_po`: metoda, ścieżka, numer próby, czas czekania,
  źródło czasu, surowy `Retry-After`). Wpis powstaje tylko, gdy wołający
  podał `conn`: `pull`, `dosylka`, `rozstrzygnij` i `faktury.wystaw` podają,
  narzędzia bez bazy (skrypty) nie.

Testy: `tests/test_ksef_ponawianie.py` (atrapa transportu, zegar i sen
podstawione, żaden test nie śpi) oraz po jednym teście w
`tests/test_ksef_dosylka.py` i `tests/test_ksef_rozstrzygnij.py`.

## Wysyłka faktur sprzedaży

Sesja interaktywna (`sesja-interaktywna.md`): pobranie klucza publicznego MF
(`usage=SymmetricKeyEncryption`) → AES-256 klucz+IV → szyfrowanie klucza RSA-OAEP-SHA256 →
`POST /sessions/online` (formCode FA(3) + blok szyfrowania) → szyfrowanie faktury AES-256-CBC/PKCS7
→ `POST .../invoices` → `POST .../close` → polling `GET /sessions/{ref}` do kodu 200 →
`GET /sessions/{ref}/invoices` (numer KSeF) → `GET /sessions/{ref}/upo/{ref}` (UPO, jeśli już
opublikowane w tej samej sesji — jeśli nie, `wynik.upo_xml` jest `None`, a `wynik.przyjeta` mówi
wprost, czy numer KSeF już przyszedł).

Narzędzie danych testowych `src/scripts/ksef_testdata.py` wysyła faktury tym
samym łańcuchem (patrz „Dane testowe środowiska testowego" niżej).

### Realny E2E — dowód

`tests/test_faktury_wystaw_e2e_ksef_test.py` (`pytest -m ksef_test`), przez pełny łańcuch
`faktury.wystaw.wystaw()` jako testowy sprzedawca (NIP 1122003017, self-signed certyfikat
testowy — dozwolony wyłącznie na środowisku testowym):

- numer KSeF: `1122003017-20260825-967E7C800000-E0`
- status: `przyjeta` (UPO odebrane w tej samej sesji)
- XML FA(3) zwalidowany wobec `eliczydlo/core/schematy_xsd/schemat_FA(3)_v1-0E.xsd` PRZED wysyłką

Atrapa transportu nie jest dowodem — dowodem działania wysyłki jest tylko ten realny E2E.

## Uwierzytelnienie (`auth.py`)

Łańcuch `challenge → XAdES-BES → token sesyjny → odświeżanie`, zweryfikowany E2E na
środowisku testowym. Certyfikat: `core.sekrety.wczytaj_certyfikat_ksef()`
(plik `ksef-{srodowisko}.p12` w katalogu sekretów) z fallbackiem na self-signed cert **wyłącznie
na środowisku testowym** — produkcja bez prawdziwego certyfikatu KSeF rzuca `KsefError` (kod `ksef.auth`)
zamiast cichego fallbacku (pierwszą autoryzację produkcyjną trzeba sprawdzić osobno:
self-signed dowodzi tylko formatu podpisu, nie łańcucha zaufania OCSP/CRL).

## Pobieranie faktur zakupowych (`pull.py`)

`python -m eliczydlo ksef pull [--srodowisko test|prod] [--raport] [--od-daty YYYY-MM-DD]`

- **Mechanizm**: `POST /invoices/query/metadata` (SubjectType=Subject2 — nabywca) +
  `GET /invoices/ksef/{ksefNumber}` per faktura. Świadomie NIE asynchroniczny eksport paczek
  (`/invoices/exports`, szyfrowanie AES/RSA paczki) — dokumentacja MF rekomenduje to podejście
  wyłącznie dla dużego wolumenu; dla pojedynczych faktur dziennie rekomenduje wprost synchroniczne
  pobieranie per dokument (`limity/limity-api.md`).
- **Ciągłość**: punkt startowy to `data_rozpoczecia` z `config.toml` (pierwszy pull) albo
  `permanentStorageHwmDate` zapisany po poprzednim pull-u (`ksef_stan_pobierania`, per środowisko).
  Zakres `(HWM, teraz]` jest świadomie sprawdzany ponownie przy każdym pull-u — scenariusz "do
  Teraz" z `pobieranie-faktur/hwm.md` (CIRFMF/ksef-api) — duplikaty odfiltrowane po `nr_ksef`.
- **Idempotencja**: `nr_ksef` jest kluczem naturalnym (`UNIQUE` w `faktura_zakupu`); faktura już
  obecna w bazie nie jest pobierana ponownie, poza wierszem z niezgodnym skrótem (patrz „Naprawa wiersza”).
- **Kwarantanna**: faktura niezgodna z XSD FA(3) jest mimo to zapisana (oryginał = dowód) i oznaczona
  `status_walidacji_xsd='blad'` z listą błędów — nie przerywa reszty pull-a.
- **Rodzaj faktury**: rodzaj zapisuje się w pisowni schematu FA(3) (`Kor` jako `KOR`, `KorZal` jako `KOR_ZAL`). Nieznany rodzaj zatrzymuje fakturę i punkt pobierania; trafia do `WynikPull.nieznany_rodzaj`, a nie do `konflikty_rejestru`, i CLI, okno oraz strona pokazują go osobno.
- **Niezgodny skrót**: faktura, której bajty nie zgadzają się z własnym skrótem SHA-256 z nagłówka KSeF
  (`x-ms-meta-hash`), NIE trafia do `faktura_zakupu` ani do kwarantanny XSD. Bajty zostają na dysku jako
  dowód w `20_BIEZACE/{rok}/koszty/skrot-niezgodny/{nr_ksef}-{skrót bajtów}.xml` (nazwa niesie skrót,
  więc ponowna próba z innymi bajtami nie nadpisuje dowodu). Pull zwraca ją w `skrot_niezgodny`
  z powodem; CLI, okno i strona pokazują ją osobno od błędów XSD. Punkt ciągłości nie przesuwa się za
  nią (jak przy konflikcie z rejestrem), więc następny pull pobiera ją ponownie, a pozostałe faktury z tego
  pobrania wchodzą normalnie.
- **Naprawa wiersza**: wiersz już w bazie z `hash_sha256_zgodny = 0` pull pobiera ponownie po numerze KSeF.
  Gdy KSeF podaje zgodne bajty, a faktura nie jest zaksięgowana (ani w KPiR, ani w dzienniku, ani w rejestrze
  VAT, ani jako środek trwały), bajty w `koszty/` zastępują się nowymi, poprzednie idą do dowodu,
  a skrót wiersza i dokumentu w rejestrze dostaje wartość z nowych bajtów (`naprawione`). Zaksięgowany wiersz
  zostaje bez zmian i jest zgłoszony na liście `skrot_niezgodny`. Naprawa nie wymaga migracji.
  Naprawa przelicza też `data_wykonania` z nowych bajtów. Błąd jednego wiersza (sieć, odpowiedź KSeF 4xx/5xx,
  odczyt pliku) nie przerywa naprawy ani pobierania nowych faktur: powód idzie do `naprawa_bledy` (CLI, okno,
  strona, dziennik `ksef_pull_naprawa_blad`), a wiersz zostaje bez zmian do następnego pobrania.
- **Kurs i okres**: faktura w walucie obcej dostaje przy odbiorze kurs średni NBP z ostatniego dnia
  roboczego przed wystawieniem (`kurs_nbp`, `tabela_nbp`, `netto_pln`, art. 11a ust. 2 PIT). Brak
  kursu (NBP nie odpowiedział) nie wycofuje odbioru; KPiR odmówi księgowania tej faktury, dopóki
  kurs nie będzie w bazie. Taka faktura jest pozycją skrzynki („Faktura w walucie bez kursu NBP”),
  a `python -m eliczydlo kurs uzupelnij --faktura ID --z-nbp` (albo `--kurs K --tabela T`) zapisuje
  kurs, tabelę i netto w złotych tak samo jak odbiór. Z XML zapisywana jest data wykonania (`data_wykonania`): P_6, a przy
  OkresFa jego koniec (P_6_Do); bez obu zostaje pusta, czyli wykonanie w dniu wystawienia.
- **Wyjście**: XML w `20_BIEZACE/{rok}/koszty/{nr_ksef}.xml`, rekord w `faktura_zakupu`, indeks w
  `dane/eksport/faktury-zakup.csv` (deterministyczny, regenerowany po każdym pull-u i po wycofaniu dostawy art. 17,
  która ma w `status_ksiegowania` znacznik `wycofana`), wpisy w
  `dziennik_zdarzen` (`ksef_pull_start`, `ksef_pull_faktura`/`ksef_pull_kwarantanna`,
  `ksef_pull_skrot_niezgodny` (dowód), `ksef_pull_naprawa_skrotu`, `ksef_pull_koniec`).

### Harmonogram Windows

Program NIE tworzy zaplanowanego zadania sam — to zmiana ustawień systemu, robi ją świadomie
użytkownik. Gotową komendę ze ścieżkami TEJ instalacji wypisuje `python -m eliczydlo harmonogram
pokaz`; komenda przepisana stąd na sztywno przestaje pasować po przeniesieniu katalogu i
zadanie codziennie kończy się błędem, którego nikt nie ogląda.

Po zarejestrowaniu zadania rozstrzyga `python -m eliczydlo harmonogram sprawdz`, nie
`Get-ScheduledTaskInfo`. Zadanie, które codziennie wywala się na wygasłym tokenie, wygląda w
Harmonogramie identycznie jak działające — milczy tylko `dziennik_zdarzen` (`ksef_pull_koniec`).

### Środowisko testowe nie jest izolowane

`CIRFMF/ksef-api/srodowiska.md`: dane na `api-test.ksef.mf.gov.pl` **nie są odizolowane między
integratorami** — `ksef pull --srodowisko test` może znaleźć faktury zaadresowane do naszego NIP-u
przez kogokolwiek innego testującego integrację z KSeF, nie tylko nasze. Faktury z
`scripts/ksef_testdata.py` mają sprzedawcę „Seed Test Sprzedawca" i fikcyjny NIP; są
rozpoznawalne i nieprzeznaczone do księgowania.

## Dane testowe środowiska testowego (`scripts/ksef_testdata.py`)

Z katalogu `src`: `python scripts/ksef_testdata.py [--nabywca-nip NIP] [--liczba-faktur N]`.
Skrypt zakłada na środowisku testowym osobę nabywcy (NIP z `[firma] nip`) i fikcyjnego
sprzedawcy (losowy NIP i PESEL z poprawną sumą kontrolną), potem wystawia faktury FA(3) od
sprzedawcy do nabywcy łańcuchem `ksef.auth` i `ksef.wyslij`. Na wyjściu:
`nr_ksef=... numer_faktury=... sprzedawca_nip=... nabywca_nip=...`. Test `ksef_test` w
`tests/test_ksef_e2e.py` korzysta z niego, więc nie wymaga ręcznego przygotowania.

- **Tylko środowisko testowe.** Skrypt zawsze chodzi do `[ksef.srodowiska.test]` i odmawia
  (kod wyjścia 2), gdy ten adres wskazuje host produkcyjny (`api.ksef.mf.gov.pl`) albo
  przedprodukcyjny (`api-demo.ksef.mf.gov.pl`). Z KSeF produkcyjnym nie łączy się żadną drogą.
- **Kontrakt** (OpenAPI KSeF API TE w wersji v2, CIRFMF/ksef-api: `open-api.json`,
  `dane-testowe-scenariusze.md`, `api-changelog.md`): `POST /testdata/person`
  z `nip`, `pesel`, `isBailiff: false` i `description` tworzy osobę z uprawnieniem Owner
  (scenariusz JDG); 400 z `exceptionCode` 30001 znaczy „już istnieje" i przy powtórnym
  uruchomieniu jest sukcesem. Endpointu tworzącego faktury nie ma, dlatego faktura idzie
  łańcuchem wysyłki. Operacje testdata nie wymagają tokenu.
- **Bez osobnego nadawania uprawnień.** `POST /testdata/permissions` istnieje, ale dla
  `authorizedIdentifier` równego NIP-owi kontekstu (tożsamość, którą loguje się program:
  `SubjectIdentifier` typu Nip) brzeg KSeF odpowiada 503 (przy specyfikacji w wersji v2,
  powtarzalny dla każdej pary NIP-NIP, także niezwiązanych z kontem programu). Wzorzec z
  dokumentacji (uprawnienie dla osoby po PESEL) przechodzi, ale nie dotyczy tożsamości
  typu Nip. Owner z `person` wystarcza do wysłania i pobrania faktury na
  `api-test.ksef.mf.gov.pl` (wysyłka z nowo założonego NIP-u, `pull` nabywcy widzi
  fakturę po 1 s).

Testy bez sieci: `tests/test_scripts_ksef_testdata.py` (odmowa poza środowiskiem testowym,
kontrakt ciała żądań, 30001, sumy kontrolne NIP i PESEL).

## Identyfikatory zbiorcze faktur zakupu (art. 108g ust. 1 ustawy o VAT)

Sprzedawca generuje identyfikator zbiorczy w KSeF dla kilku swoich faktur (`POST /collective-identifiers`), a nabywca go czyta. Program robi to po swojej stronie w `ksef/zbiorcze.py`, wołane z `ksef pull` po zapisie faktur:

- `GET /collective-identifiers/ksef/{ksefNumber}`: identyfikatory dla numeru KSeF faktury zakupu,
- `POST /collective-identifiers/invoices`: członkowie identyfikatora (numery KSeF), po 10 identyfikatorów w zapytaniu, ze stronicowaniem.

Zapisujemy wszystkich członków (`ksef_identyfikator_zbiorczy`), bo tytuł przelewu wolno złożyć z identyfikatora tylko wtedy, gdy obejmuje dokładnie płacone faktury. Faktura bez identyfikatora dostaje dzień sprawdzenia (`faktura_zakupu.zbiorcze_sprawdzono`) i wraca do sprawdzenia następnego dnia, dopóki jest świeża (90 dni od wystawienia). Sprawdzenie idzie osobnym zadaniem po pobraniu (`uslugi.ksef.uzupelnij_zbiorcze`, zlecenie `ksef_zbiorcze`), a nie w trakcie `ksef pull`: pobranie nie czeka na zapytania o identyfikatory. Błąd jednej faktury (400 albo 404) trafia do `WynikZbiorczych.bledy` i nie przerywa sprawdzania pozostałych. Inny błąd (odmowa KSeF, zerwane połączenie) przerywa krok, więc niesprawdzone faktury zostają na następne sprawdzenie.

Tytuł składa `bank/przelew_zbiorczy.py`, a lista „Do zapłaty” (`uslugi.kontrahenci.do_zaplaty`) dokleja go do faktur jednego dostawcy.

### Generowanie identyfikatora (`ksef/zbiorcze.py::generuj`)

Nabywca także może wygenerować identyfikator dla swoich faktur zakupu: `POST /collective-identifiers` z body `invoices` (`ksefNumber` każdej faktury). Woła to `ksef identyfikator-zbiorczy`, okno (ekran Kontrahenci, karta „Do zapłaty — rachunki do sprawdzenia”) i strona (zlecenie `ksef_identyfikator_zbiorczy`). Zestaw sprawdza się przed uwierzytelnieniem i wywołaniem API:

- co najmniej dwie różne faktury (API: `minItems` 2), najwyżej 500 (domyślny limit KSeF),
- wszystkie z KSeF (faktura spoza KSeF nie ma numeru), wszystkie od jednego sprzedawcy (KSeF odrzuca mieszany zestaw kodem 71004, więc program nie wysyła go wcale),
- zestaw nie jest już dokładnie objęty istniejącym identyfikatorem w bazie.

Odpowiedź `201` zwraca `collectiveIdentifierNumber` (35 znaków). Program zapisuje go razem z numerami KSeF jego członków i wpisuje `ksef_identyfikator_zbiorczy_wygenerowany` do dziennika. Odmowa API (kod błędu w treści) nie zostawia wiersza. Pola `payment` i `description` nie są wysyłane: tytuł przelewu ich nie potrzebuje, a dane przesłane do KSeF nie są cofane.

Ponowienia (`ponawianie`) dotyczą tylko wywołań bezpiecznych. POST, który tworzy identyfikator, przy 429 zwraca odpowiedź jako wynik, bez ponowienia na ślepo; użytkownik ponawia polecenie po chwili.

## Kody QR KOD I / KOD II (tryb offline24)

Źródło: `CIRFMF/ksef-api`, plik [`kody-qr.md`](https://github.com/CIRFMF/ksef-api/blob/main/kody-qr.md).
Wymagane do wizualizacji PDF faktur i trybu offline24.

Po wystawieniu faktury w trybie offline aplikacja kliencka generuje **dwa** kody QR na
wizualizacji dokumentu:

### KOD I — weryfikacja faktury

- **Cel:** pozwala odbiorcy zweryfikować i pobrać dane faktury z systemu KSeF.
- **Format URL:** `https://qr-test.ksef.mf.gov.pl/invoice/{NIP}/{DATA}/{HASH}`
  (środowisko testowe; na produkcji domena bez `-test`).
- **Wejścia:** NIP sprzedawcy (10 cyfr), data wystawienia w formacie `DD-MM-YYYY`, skrót SHA-256
  pliku faktury w kodowaniu Base64URL.
- **Etykieta pod kodem:** numer KSeF, jeśli już nadany; w przeciwnym razie `"OFFLINE"`.

### KOD II — weryfikacja wystawcy (tylko faktury offline)

- **Cel:** potwierdza autentyczność i uprawnienia wystawcy faktury offline (certyfikat offline
  KSeF).
- **Format URL:** `https://qr-test.ksef.mf.gov.pl/certificate/{TYP_KONTEKSTU}/{ID_KONTEKSTU}/{NIP_SPRZEDAWCY}/{NR_SERYJNY_CERTYFIKATU}/{HASH}/{PODPIS}`
- **Wejścia:** typ identyfikatora kontekstu (`Nip` / `InternalId` / `NipVatUe` / `PeppolId`),
  wartość identyfikatora kontekstu, NIP sprzedawcy, numer seryjny certyfikatu offline KSeF, skrót
  SHA-256 pliku (Base64URL), podpis cyfrowy ścieżki URL kluczem prywatnym certyfikatu.
- **Algorytmy podpisu:** RSA (RSASSA-PSS) + SHA-256, klucz ≥2048 bit, lub ECDSA (P-256/SHA-256,
  kodowanie IEEE P1363 lub ASN.1 DER).
- **Etykieta pod kodem:** `"CERTYFIKAT"`.

### Kiedy który

Obu kodów wymaga **wyłącznie faktura offline**. Faktura wysłana i przyjęta online normalnie
(nie-offline) dostaje na wizualizacji sam odpowiednik KOD I (z realnym numerem KSeF zamiast
`"OFFLINE"`) — bez KOD II, bo nie ma czego uwierzytelniać certyfikatem offline.

**Konsekwencja dla `faktury` i `ksef`:** generator
QR (`segno`, już w stosie) potrzebuje w trybie offline zarówno skrótu SHA-256 dokumentu, jak i
dostępu do certyfikatu offline (podpis KOD II) — to wiąże moduł `ksef` z modułem `core.sekrety`
(certyfikat) już na etapie generowania wizualizacji, nie tylko przy wysyłce.
