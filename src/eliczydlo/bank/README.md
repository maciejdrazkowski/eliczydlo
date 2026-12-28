# bank

Import wyciągów bankowych (MT940/CSV), dopasowanie płatności do faktur
i raport rozrachunków — planu (`plan-program-ksiegowy.md`).

## Ograniczenie krytyczne: `bank` pisze do KPIR tylko w dwóch przypadkach

Wyciąg bankowy **nie jest dowodem księgowym** — księguje się fakturę,
nie przelew. Ten moduł:

- do KPIR pisze tylko w dwóch przypadkach: różnica kursowa przy przypisaniu pozycji do faktury w walucie obcej
  (art. 24c PIT, `kpir.roznice_kursowe`; w księgach handlowych różnicę rozlicza domknięcie rozrachunków) oraz
  składki płatnika DRA w kolumnie 15 przy zatwierdzeniu przelewu ZUS (w JDG, gdy wpłaty pokrywają należne;
  spółka dostaje dekret). Tych kwot nie wpisuj ręcznie drugi raz. `faktury` tylko do odczytu;
- nigdy nie modyfikuje wierszy `faktura_sprzedazy`/`faktura_zakupu` —
  zero `UPDATE`/`ALTER` na tych tabelach w tym module. "Faktura
  opłacona" jest zawsze WYPROWADZONE przez `JOIN` z
  `wyciag_pozycja.faktura_sprzedazy_id`/`faktura_zakupu_id` (ustawianym
  wyłącznie przez `bank.dopasowanie`), nigdy zapisane jako osobny stan
  na fakturze. `bank.rozrachunki` liczy "nieopłacone" właśnie w ten
  sposób.

Poza własną `wyciag_pozycja` (migracja `0007_bank_wyciagi.sql`) moduł pisze też do `bank_wyciag`,
`bank_regula`, `bank_propozycja_decyzja`, `bank_propozycja_wplata` i do `rachunek_bankowy` (migracja `0026`, przez
`rachunki.py`) — to kartoteka rachunków, nie dowód księgowy, więc
ograniczenie wyżej (żadnego zapisu do KPIR, żadnej mutacji faktur) jej
nie dotyczy w inny sposób niż reszty modułu.

## Moduły

| Plik | Odpowiada za |
|---|---|
| `model.py` | `PozycjaWyciagu` (wspólny model niezależny od formatu), klucz idempotencji, `importuj()` i `zapisz_wyciagi()` (zapis pozycji i wyciągów do SQLite) |
| `mt940.py` | Parser MT940 — samodzielny, nie owija biblioteki `mt-940` (uzasadnienie w docstringu modułu) |
| `csv_import.py` | Parser CSV z parametryzowalnym mapowaniem kolumn (`ProfilCSV`) |
| `dopasowanie.py` | Dopasowanie pozycji wyciągu do faktur — program proponuje, nie rozstrzyga; od 1.01.2027 r. kontrola tytułu przelewu (art. 108g: numer KSeF, gdy nabywca i dostawca są czynni na dzień płatności, status dostawcy z `status_vat_dostawcy_na_dzien`; jeden przelew za kilka faktur; ostrzeżenie o art. 105a przy zapłacie za zakup poza MPP od 1.01.2027 r., z wyjątkiem faktury z P_18A = 1 o kwocie ponad próg MPP (art. 105a ust. 3 pkt 5) i zapłaty w MPP) |
| `przelew_mpp.py` | Komunikat przelewu MPP (art. 108a ust. 3) dla zakupu z P_18A = 1: kwota podatku, brutto, numer faktury albo KSeF (od 1.01.2027 r.), NIP dostawcy; P_18A czytany z dokumentu XML, a brak pewnego P_18A to odmowa |
| `przelew_zbiorczy.py` | Tytuł przelewu za kilka faktur jednego dostawcy (art. 108g ust. 1 ustawy o VAT): identyfikator zbiorczy z KSeF tylko wtedy, gdy obejmuje dokładnie te faktury; inaczej numery KSeF i wskazanie polecenia `ksef pull` albo `ksef identyfikator-zbiorczy` (generuje identyfikator z KSeF); gdy numery nie mieszczą się w tytule, tytułu nie ma i trzeba podzielić przelew albo wygenerować identyfikator. Faktury od różnych dostawców to odmowa |
| `eksport.py` | `dane/eksport/wyciagi-{rok}.csv`, deterministyczny, wzorowany na `rejestr_vat/eksport.py` |
| `rozrachunki.py` | Raport: nieopłacone faktury + wpłaty bez faktury |
| `reguly.py` | Propozycje wpisów dla pozycji bez faktury (mikrorachunek, rachunek ZUS, reguły tytułów); odczyt propozycji, zapis reguł tytułów i decyzji o propozycjach |
| `salda.py` | Rozjazdy łańcucha sald wyciągów (`RozjazdSalda`); czysty odczyt, rozstrzygnięcie w `uslugi.bank` |
| `rachunki.py` | Kartoteka `rachunek_bankowy` (migracja 0026): walidacja IBAN (suma kontrolna ISO 7064 MOD 97-10) i surowy zapis/przełączanie rachunku domyślnego — warstwa usług nad nim: `uslugi.bank.dodaj_rachunek`/`ustaw_rachunek_domyslny` |

## Klucz idempotencji (pełne uzasadnienie: `model.py`, docstring `klucz_idempotencji`)

`hash_pozycji = sha256(rachunek_wlasny | data_waluty | data_ksiegowania
| kwota | saldo_po | opis_znormalizowany | kontrahent_rachunek_znorm |
referencja_banku_znorm)`.

`rachunek_wlasny` wchodzi po normalizacji (`rachunki.znormalizuj_rachunek_wlasny`: bez spacji, z PL przed 26 cyframi).
Wiersz zapisany przed tą normalizacją ma hash z numerem w postaci z pliku. Ponowny import tego pliku rozpoznaje
go po treści (`model._ile_pod_starym_kluczem`): rachunek po normalizacji `:25:`, data waluty, kwota, saldo, referencja,
opis bez białych znaków, a kontrahent tylko gdy w wierszu jest pusty. Liczy pary, więc dwie identyczne operacje z pliku
dają dwie pozycje. Pozycja nie zapisuje się ponownie, a hashów w bazie się nie przelicza.

To samo dotyczy wyciągu (`bank_wyciag`, `model._id_wyciagu_pod_starym_kluczem`): wiersz ze starym rachunkiem wraca
zamiast drugiego wiersza, gdy po normalizacji `:25:` (`rachunki.rachunek_z_pola_25`) mają ten sam numer, salda i datę
zamknięcia. Wyciąg z innym saldem zamknięcia to osobna wersja i dostaje własny wiersz.

Numer referencyjny banku **nie wystarcza sam** jako klucz — bywa
unikalny wyłącznie w obrębie jednego wyciągu (niektóre banki zerują
liczniki referencji co miesiąc). Zamiast tego klucz opiera się na
**saldzie bieżącym po transakcji** (`saldo_po`), liczonym przez
akumulację od salda otwarcia przez kolejne pozycje w kolejności
występowania w pliku (MT940 nie podaje salda per-transakcję wprost, ale
da się je odtworzyć — `bank.mt940` robi to podczas parsowania).

**Wykrywa**: ponowny import dokładnie tego samego wyciągu (kryterium
akceptacji — 100% deduplikacji przy podwójnym imporcie
syntetycznego MT940 z 20 pozycjami) oraz ponowne pobranie wyciągu o tej
samej treści. Dwie NAPRAWDĘ różne transakcje o identycznej dacie/kwocie/
opisie NIE są traktowane jako duplikat, gdy pozycja ma saldo po operacji (MT940 albo CSV z kolumną salda),
bo różnią się saldem bieżącym. Bez salda identyczna operacja z innego pliku jest pominięta jako duplikat,
bo klucz nie ma salda. Powtórzenia w tym samym pliku dostają numer kolejny. Po imporcie sprawdź liczbę pominiętych
duplikatów; w `[bank_csv]` ustaw `kolumna_saldo_po`, jeśli bank ją eksportuje.

**NIE wykrywa**: bank przesyłający "poprawiony" wyciąg z przeformatowanym
polem `:86:` (inna kolejność podpól niż normalizacja `\s+`→` ` potrafi
ujednolicić) tworzy pozorną nową pozycję; ten sam przelew widoczny w
dwóch nakładających się wyciągach z RÓŻNYM przeliczonym saldem otwarcia
też nie zostanie rozpoznany jako duplikat. Oba przypadki ujawniają się
jako para pozycji o tej samej dacie/kwocie/opisie — wymagają przejrzenia
ręcznego, jak każde niepewne dopasowanie.

## Próg pewności dopasowania (pełne uzasadnienie: `dopasowanie.py`)

Automatyczny zapis dopasowania następuje WYŁĄCZNIE przy `'pewne'`, co
wymaga **podwójnego potwierdzenia jednocześnie**:

- **Sprzedaż** (wpłata, `kwota > 0`): numer faktury (`FV/{rok}/{nr}` albo korekty `FK/{rok}/{nr}`,
  tolerancyjny na separator — kontrahent wpisuje go ręcznie w tytule
  przelewu) w opisie **ORAZ** kwota zgodna co do grosza z `brutto`
  dokładnie jednej takiej faktury.
- **Zakup** (zapłata dostawcy, `kwota < 0`): numer faktury dostawcy (do 3 znaków tylko razem z NIP) LUB
  numer KSeF faktury w opisie **ORAZ** kwota zgodna co do grosza z `brutto`
  dokładnie jednej takiej faktury. Sam NIP dostawcy daje `niepewne`: abonament
  płaci tę samą kwotę za każdą fakturę tego dostawcy. Faktury pominięte
  nie są kandydatami. Faktura opłacona gotówką (`zaplata_bez_rachunku`) jest kandydatem tylko wtedy, gdy opis wskazuje
  ją numerem, a nie wskazuje żadnej nieopłaconej: zawsze `niepewne`, z powodem, że nie ma już czego zapłacić.

Rachunek kontrahenta (IBAN) **nie jest** samodzielnym kryterium — obecny
model danych nie przechowuje rachunku kontrahenta per fakturę (tylko
NIP), więc nie ma z czym go porównać. Pole `kontrahent_rachunek` nie służy
do dopasowania do faktury, ale jest używane: rozpoznaje przelew na mikrorachunek i na rachunek składkowy ZUS
(`bank/reguly.py`) oraz ocenia koszt zapłaty (czy rachunek był w wykazie MF w dniu zlecenia i czy trzeba ZAW-NR;
`uslugi/kontrahenci.py`). Rachunek rozpoznaje się w opisie MT940
wzorcem rachunku: numer z PL albo goły 26-cyfrowy, bez rachunku własnego; gdy numerów jest kilka, pole zostaje puste). Rejestr kontrahentów z ich rachunkami
(tabela `kontrahent`) jeszcze nie istnieje.

Wszystko poniżej progu jest `'niepewne'` — FK zostaje `NULL`, pozycja
trafia na listę do ręcznego przejrzenia (`dopasuj_wszystkie().do_przejrzenia`)
z uzasadnieniem (`Kandydat.powod`), nigdy nie jest zapisywana jako
rozstrzygnięcie. Powód świadomej konserwatywności: fałszywe automatyczne
dopasowanie jest gorsze niż jego brak, bo znika z pola widzenia.

## Odczyt nierozliczonych pozycji bez mutacji

`dopasuj_wszystkie()` jest jedynym automatycznym zapisem dopasowania (ręczne robi
`zatwierdz_dopasowanie`) — i robi to jako efekt uboczny liczenia zbioru
nierozliczonych pozycji. Ekran, który ma tylko POKAZAĆ ile pozycji
czeka na rozliczenie (np. krok procesu rozliczenia miesiąca), **nie
wolno mu wołać `dopasuj_wszystkie()`** — otwarcie takiego ekranu
zmieniałoby księgi.

Do tego służy `dopasowanie.pozycje_nierozliczone(conn, okres=None)`:
czysty odczyt, zwraca `PozycjaNierozliczona` dla każdej pozycji
wyciągu bez faktury i bez decyzji („brak dopasowania” albo decyzja o propozycji), opcjonalnie
ograniczony do miesiąca (`okres`, format `'RRRR-MM'`). Nic nie
zapisuje. Współdzieli z `dopasuj_wszystkie()` sam SELECT "co jest
nierozliczone" (`_wiersze_nierozliczone()`), żeby obie ścieżki liczyły
dokładnie to samo. Warstwa usług wystawia to jako
`uslugi.bank.nierozliczone_pozycje(conn, okres)` — bez `Kontekst`, bo
nic nie mutuje.

## Rozstrzygnięcie ręczne niepewnej pozycji

Do tej zmiany `pozycje_nierozliczone()`/`dopasuj_wszystkie()` wykrywały
niepewność i ją nazywały, ale nie było żadnej funkcji zdejmującej JEDNĄ
pozycję z listy do przejrzenia — właściciel widział wiersz, ale nie miał
czym go zamknąć.

Rozstrzygnięcie to co najmniej dwie różne czynności:

- `dopasowanie.zatwierdz_dopasowanie(conn, pozycja_id, *, faktura_id, typ, kurs_platnosci=None, zaplata_mpp=None, data_zlecenia=None)`
  — łączy pozycję z KONKRETNYM kandydatem (`typ` = `'sprzedaz'` albo
  `'zakup'`), ustawia FK i `pewnosc_dopasowania = 'pewne'` (ta sama
  wartość co dopasowanie automatyczne — potwierdzenie właściciela jest
  co najmniej tak pewne jak własny próg programu).
- `dopasowanie.oznacz_bez_dopasowania(conn, pozycja_id)` — zapisuje, że
  ŻADEN kandydat nie pasuje. To NIE jest "nic nie rób": bez zapisu ta
  sama pozycja wracałaby do przejrzenia w nieskończoność. Zapis idzie do
  osobnej tabeli `wyciag_pozycja_bez_dopasowania` (migracja 0031) —
  świadomie NIE trzecia wartość w CHECK `pewnosc_dopasowania`, żeby
  uniknąć przebudowy tabeli (ten sam rodzaj operacji, który w migracji
  0029 kiedyś po cichu zgubił `entity_id`); poza tym semantycznie „brak
  dopasowania" jest faktem o pozycji, nie stopniem pewności JAKIEGOŚ
  dopasowania.

Obie funkcje odmawiają (kod `bank.pozycja_juz_rozstrzygnieta`) na pozycji, która
ma już FK ustawione albo już ma zapisane rozstrzygnięcie „brak
dopasowania" — rozstrzygnięcie nie jest do powtórzenia. Odmawia też pozycja rozdzielona na faktury (`rozdziel_wplate`: przydziały wpłaty w `wyciag_pozycja_przypisanie`, przydziały wydatku na faktury zakupu w `wyciag_pozycja_przypisanie_zakup`), również przy propozycji wpisu i ponownym rozdziale: najpierw `bank cofnij-przypisanie --pozycja N` (wpłata) albo `bank cofnij-rozdzial-zakupu --pozycja N` (wydatek). Obie zapisują do
`dziennik_zdarzen` (`dopasowanie_platnosci_reczne` /
`dopasowanie_platnosci_brak`) — to mutacja księgowa dokonana ręcznie, ma
zostać ślad kto i kiedy.

Rozdział wydatku na kilka faktur zakupu (`dopasowanie.rozdziel_zaplate_zakupu(conn, pozycja_id, *, przydzialy,
zaplata_mpp=None, zgoda_na_nadplate=False)`, cofnięcie: `cofnij_rozdzial_zakupu`) zapisuje przydziały w
`wyciag_pozycja_przypisanie_zakup` (migracja 0323). Rozdział wpłaty na kilka faktur sprzedaży (`rozdziel_wplate`) zapisuje
je w `wyciag_pozycja_przypisanie`. FK na pozycji zostaje NULL w obu, więc pozycja nie wraca do automatu. Pozycja rozdzielona
nie da się rozstrzygnąć ani przypisaniem, ani „brakiem dopasowania”: odmowa `bank.rozdzial_juz_rozdzielona` (wydatek) albo
`bank.pozycja_juz_rozstrzygnieta` (wpłata). Oba rozdziały odmawiają przed pierwszym zapisem, gdy:

- suma przydziałów nie równa się płatności (`bank.rozdzial_suma`);
- przydział jest niedodatni albo ma ułamek grosza (`bank.rozdzial_kwota`);
- rachunek nie jest w złotych (`bank.rozdzial_waluta_rachunku`) albo faktura nie jest w złotych
  (`bank.rozdzial_waluta_faktury`); rachunek bez wpisu w kartotece albo bez waluty dostaje podpowiedź, a nie domyślne PLN;
- faktura zakupu ma brutto <= 0 (`bank.rozdzial_brutto_niedodatnie`);
- płatność jest już rozliczona w księgach (rozliczenie rozrachunku, `bank.rozdzial_rozliczona`) albo ma czynny dekret
  wpłaty (`bank.rozdzial_dekret_czynny`): rozdział zaksięgowałby ją drugi raz;
- faktura jest już opłacona (`bank.faktura_juz_oplacona`), także gotówką albo ręczną zapłatą VAT kasowego, albo przydział
  przekracza resztę (`bank.nadplata_faktury`). Reszta odejmuje przydziały obu rozdziałów, gotówkę (`zaplata_bez_rachunku`)
  i ręczne zapłaty kasowe (`vat_kasowy_zaplata`, `vat_kasowy_zaplata_zakup`). Brak danych o zapłacie z innej waluty to
  `bank.brak_danych_o_zaplacie`, nie zero.

Nadpłata ponad resztę faktury wymaga zgody (`--zgoda-na-nadplate`, pole w oknie i na stronie). Bez zgody odmowa
`bank.nadplata_faktury` mówi, jak ją zgodzić. Ze zgodą przydział przechodzi, a raport rozrachunków pokazuje nadpłatę jako
kwotę do zwrotu.

Blokada duplikatu między ręcznymi zapłatami działa w obu kierunkach. Zapis gotówki (`zaplata_bez_rachunku`, `uslugi.kontrahenci`)
odmawia, gdy ręczna zapłata VAT kasowego tej faktury ma ten sam dzień i kwotę (`zaplata.juz_zapisana_reczna`). Zapis ręcznej
zapłaty VAT kasowego (`uslugi.vat_kasowy`) odmawia, gdy gotówka ma ten sam dzień i kwotę (`podatki.vat_kasowy_juz_zapisana_gotowka`).
Obie liczą się w `zaplaty_zakupu`, więc drugi zapis policzyłby jedną wpłatę dwa razy. Ręczna zapłata VAT kasowego tej samej
wpłaty co pozycja wyciągu odmawia kodem `bank.kasowa_reczna_ta_sama_wplata`. Gotówka i pozycja wyciągu nie mają wzajemnej
blokady przy ręcznym przypisaniu: reszta je przepuszcza, jeśli zostaje wystarczająco, więc taka para liczy się dwa razy.

`zaplata_mpp` to jedna odpowiedź na przelew. „Tak” zapisuje się przy każdej jego fakturze, także bez obowiązku MPP,
bo przelew w MPP jest jeden. „Nie” zapisuje się tylko przy fakturach, które wymagają odpowiedzi: P_18A = 1 powyżej
progu albo P_18A nieodczytany, gdy opis wyciągu nie niesie `/VAT/` z kwotą tej faktury. Każdy przydział zapisuje
swój znacznik w `zaplata_mpp`. Brak odpowiedzi przy takiej fakturze odmawia `bank.mpp_brak_odpowiedzi`, tak jak przy pojedynczym przypisaniu,
gdy P_18A = 1 powyżej progu albo gdy faktura w walucie obcej nie ma kwoty w złotych (brak kursu albo pliku XML zakupu), więc nie wiadomo, czy próg jest
przekroczony. Przy P_18A nieodczytanym, a także przy P_18A = 0, brak odpowiedzi zapisuje NULL w `zaplata_mpp`
i nie odmawia: program nie orzeka, że zapłata była zwykła. Okno (pytanie po odmowie), strona (pole tak/nie bez
wartości domyślnej) i `bank rozdziel-zakupu --mpp tak|nie` przekazują odpowiedź do tej samej usługi.

Gdy `/VAT/` w opisie równa się sumie VAT wszystkich faktur rozdziału, przelew jest w MPP bez pytania: każda faktura
dostaje znacznik 1, także bez odpowiedzi (brak odpowiedzi tu nie odmawia). Odpowiedź „nie” odmawia kodem
`bank.mpp_sprzeczne` przed zapisem, tak samo przy `bank rozdziel-zakupu` i przy zmianie znacznika przydziału
(`ustaw_znacznik_mpp`). Brak `/VAT/`, nieznany VAT którejkolwiek faktury albo faktura bez kwoty w złotych (brak kursu albo pliku XML zakupu) zostawiają
zachowanie opisane wyżej.

`_wiersze_nierozliczone()` (współdzielony SELECT opisany wyżej) wyklucza
pozycje z wpisem w `wyciag_pozycja_bez_dopasowania` — dlatego ponowne
`dopasuj_wszystkie()` NIGDY nie nadpisuje ręcznej decyzji „brak
dopasowania".

Różnice kursowe z art. 24c PIT (`kpir/roznice_kursowe.py`): przypisanie pozycji wyciągu do faktury w walucie obcej liczy różnicę w tej samej transakcji przy KPiR. W księgach handlowych różnicę liczy domknięcie rozrachunków, a `--kurs` i `--kwota-waluty` są odmową (`bank.roznica_w_ksiegach`).

Część netto faktury po kursie NBP z dnia powstania (`netto_pln` z migracji 0050 dla zakupu, `netto_pln_kpir` dla sprzedaży) porównuje się z tą samą częścią po kursie dnia zapłaty albo wpływu. Część w złotych liczy się z proporcji do brutto pokrytego łącznie, więc suma części po pełnym pokryciu równa się `netto_pln` co do grosza. Dla zakupu do podstawy wchodzi też VAT obcy wybrany do kosztów (`vat_obcy_do_kosztow`) i VAT nieodliczony wg rejestru VAT zakupu.

Kurs: zapłata z rachunku w złotych nie wymaga kursu, bo wynika z kwoty (złote podzielone przez część faktury w walucie, którą pokrywa przelew). Rachunek w walucie faktury wymaga kursu NBP z ostatniego dnia roboczego przed zapłatą. Bez `--kurs` program pobiera go sam, a podany musi być równy tabeli (art. 24c ust. 4); program nie zna kursu, po którym bank przeliczył wpływ.

Datę wpisu KPiR wybiera jedna funkcja (`_data_wpisu`). Zakup datuje się od dnia powstania kosztu, czyli wystawienia faktury, gdy zapłata była wcześniej (art. 24c ust. 7, art. 22 ust. 6b PIT). Sprzedaż datuje się od dnia wpływu. Kurs i `roznica_kursowa.data_platnosci` zostają z dnia zapłaty. Dodatnia różnica przychodu idzie do KPiR kol. 10, ujemna (koszt) do kol. 15, jako dowód wewnętrzny. Wiersz `roznica_kursowa` (migracje 0133, 0280, 0492) wiąże pozycję z wpisem KPiR; przy zerowej różnicy wpisu nie ma.

Zapłata z rachunku w złotych albo w walucie faktury może pokrywać część faktury. Kolejne zapłaty liczą się z poprzednich, a poprawić można tylko ostatni wiersz. Brakująca prowizja zostaje niezapłaconą resztą.

Zapłata za środek trwały przed przyjęciem do używania nie idzie do KPiR. Różnicę dolicza się do wartości początkowej środka (art. 22g ust. 5 PIT) po jawnej zgodzie (`--potwierdz-srodek`). Gdy korekty nie da się zrobić (odpisy, wartość różna od faktury, faktura bez oznaczenia środka), program ostrzega z kwotą do doliczenia, a robi ją człowiek. Cofnięcie przypisania zdejmuje korektę ze środka; przy środku z odpisami odmawia przed zapisem (`bank.roznica_srodek_z_odpisami`).

Odmowy (nic nie zostaje zapisane): zaliczka KSeF (ZAL i KOR_ZAL) oraz faktura sprzedaży z serią ZAL w walucie obcej (`bank.roznica_zaliczka`, program jeszcze nie rozlicza zapłaty zaliczki); wpływ przed dniem przychodu sprzedaży (`bank.roznica_przed_faktura`, przypisanie zatrzymane do rozstrzygnięcia; usługa okresowa liczy się od końca okresu); faktura KSeF z VAT bez wpisu w rejestrze VAT zakupu (`bank.roznica_brak_rejestru_vat`, najpierw `kpir zaksieguj zakup --faktura-id ID --miesiac RRRR-MM`); korekta w walucie (`bank.roznica_korekta`); kwota w walucie faktury ponad to, co zostało z faktury (`bank.roznica_kwota_waluty_poza_zakresem`); faktura bez kursu w bazie; rachunek bez waluty w kartotece; rachunek w innej walucie niż faktura; przypisanie kolejnej zapłaty, gdy inna pozycja tej faktury nie ma wiersza różnicy (`bank.roznica_inna_pozycja_bez_wiersza`; parę bez wiersza zapisuje automat w spółce, a w KPiR zapisał przed tą zmianą). Faktura w złotych nie ma różnicy: przypisuje się jak dawniej, a kwota w walucie faktury przy niej jest odmową. Automat (`dopasuj_wszystkie`) nie liczy różnic. Przy KPiR i fakturze spoza PLN nie zapisuje takiej pary jako pewnej: idzie do przejrzenia z powodem o kursie NBP, a przypisuje się ją ręcznie z kursem (`bank rozstrzygnij --kurs`). Spółka (`roznica_w_kpir=False`) nie zmienia się: różnicę liczy domknięcie rozrachunków. Pary zapisane przed tą zmianą uzupełnia się poleceniem `bank roznica-kursowa uzupelnij --pozycja ID` (`--kurs` albo `--kwota-waluty`), raz; powtórka odmawia, bo różnica już jest w KPiR.

Błędne przypisanie naprawia się `uslugi.bank.cofnij_przypisanie` (`bank cofnij-przypisanie --pozycja ID`): zdejmuje FK, przydziały rozdzielonej wpłaty
i znacznik MPP, kasuje wiersz `roznica_kursowa`, a wpis KPiR dostaje storno w miesiącu pierwotnego wpisu (art. 22 ust. 7c PIT), więc przy zamkniętym
miesiącu cofnięcie odmawia. Odmawia też, gdy pozycja jest rozliczona w księgach (`bank.cofniecie_rozliczone`), ma czynny dekret wpłaty
(`bank.cofniecie_dekret_czynny`) albo ma różnicę kursową, a faktura późniejszą zapłatę (`bank.cofniecie_inna_zaplata`). Zapłatę rozdzieloną na faktury
zakupu cofa `bank cofnij-rozdzial-zakupu`.

Rozstrzygnięcie „brak dopasowania” cofa `uslugi.bank.cofnij_brak_dopasowania` (`bank cofnij-brak --pozycja ID`): usuwa wpis z `wyciag_pozycja_bez_dopasowania`, pozycja wraca do przejrzenia, a dziennik dostaje `dopasowanie_platnosci_brak_cofniete`. Odmawia, gdy pozycja takiego rozstrzygnięcia nie ma (`bank.brak_dopasowania_nie_ma`).

Warstwa usług: `uslugi.bank.zatwierdz_dopasowanie(...)` mutuje
`wyciag_pozycja` (kolumny w eksporcie CSV), więc — jak każda taka mutacja
w tym module — kończy się regeneracją `wyciagi-{rok}.csv`.
`uslugi.bank.oznacz_bez_dopasowania(...)` pisze wyłącznie do osobnej
tabeli, więc świadomie NIE regeneruje eksportu (treść wyszłaby bajt w
bajt identyczna).

## Format CSV — bank nieznany, mapowanie parametryzowalne

Właściciel nie ma jeszcze realnego wyciągu CSV (konto firmowe otwarte,
pierwszy wyciąg jeszcze nie nadszedł), więc format banku jest nieznany z
góry. `csv_import.ProfilCSV` mapuje nazwy kolumn wymaganych przez model
na nazwy kolumn w nagłówku pliku źródłowego; `PROFIL_DOMYSLNY` to punkt
startu (typowe polskie nazwy kolumn), nie założenie o konkretnym banku.
Nagłówek pliku, który nie zawiera wszystkich kolumn wymaganych przez
wskazany profil, jest błędem jawnym (`NieprawidloweDaneError` z kodem
`bank.csv_nieznany_naglowek`) z listą brakujących kolumn — parser nigdy
nie zgaduje najbliższego dopasowania.

## Parser MT940 — dlaczego własny, nie biblioteka `mt-940`

Biblioteka `mt-940` jest już w zależnościach stosu
(`src/requirements.lock`), ale to zadanie ma twarde wymaganie:
**nierozpoznana pozycja to wyjątek z numerem linii i cytatem tej linii,
nigdy pominięcie**. Biblioteki ogólnego przeznaczenia do MT940 są
projektowane odwrotnie — maksymalizują liczbę sparsowanych plików kosztem
cichego ignorowania pól/wariantów, których nie rozpoznają. Owinięcie
takiej biblioteki dodatkową warstwą kontrolną i tak wymagałoby własnego
śledzenia numerów linii (biblioteka ich nie eksponuje) — prostszy i
bardziej przewidywalny jest własny, świadomie ograniczony parser
(`mt940.py`, pełny opis zakresu w docstringu modułu).

## Propozycje wpisów i salda wyciągów (migracje 0059, 0060)

Propozycja wpisu powstaje dla pozycji bez faktury, rozpoznanej po twardej
cesze: mikrorachunek podatkowy wyliczony z NIP firmy (podatek), rachunek
składkowy ZUS z configu `[zus]` (składki ZUS) albo reguła tytułu.
Propozycja niczego nie księguje.

- Podatek: rodzaj wpłaty i okres z tytułu, tylko gdy odczyt jest jednoznaczny
  (jeden symbol formularza, jeden okres RRMM albo RRKk). Symbol to cały token:
  `PPL`, `PPE`, `VAT-7`, `JPK-V7M`, `JPK-V7K`, `VAT-7K`. `PIT-36L` i `CIT-8` to zeznania
  roczne: płatność z nich nie daje rodzaju wpłaty (okres `26R` też nie).
  `PIT` z okresem miesięcznym (`PIT 26M11`) to zaliczka przy skali, tak jak `PPL`
  przy podatku liniowym; goły `PIT` bez okresu i goły `CIT` to płatność z decyzji.
  Okres kwartalny (`26K03` albo `26K3`) czytany jest z symbolem VAT, z `PPL` i `PIT`
  (kwartalna zaliczka PIT), z `CIT` (kwartalna zaliczka CIT) oraz z `PPE` (zaliczka ryczałtu
  za kwartał). Wpłata kwartału VAT jest jedyną wpłatą kwartału: ewidencja dostaje miesiąc 3
  kwartału (art. 103 ust. 2 ustawy o VAT), zaliczki PIT i ryczałtu też. Zaliczka CIT dostaje miesiąc 3 kwartału, gdy cały kwartał leży w jednym okresie obrotowym (art. 25 ust. 1b i 1c CIT). Kwartał przecinający granicę okresów obrotowych (łamany rok) nie ma okresu: tytuł nie wskazuje, którego okresu zaliczka to dotyczy, więc program okresu nie podaje i pokazuje to zdanie w propozycji. `PIT-4R` i
  `CIT 6R` to inne formularze.
- ZUS: rodzaju składki nie daje tytuł. Zatwierdzenie wymaga rodzaju (JDG: składka zdrowotna,
  składki społeczne właściciela albo składki płatnika DRA; spółka tylko składki płatnika DRA), sumy
  podziału równej całemu przelewowi (`--skladka` raz na każdy rodzaj) i okresu podanego przy zatwierdzeniu.
  Składki płatnika zapisuje usługa DRA (`uslugi.place`): w JDG może dodać wpis KPiR kolumny 15, w spółce
  dekret. Tytuł ZUS nie daje okresu.
- Prowizja: zatwierdzenie zapisuje tylko klasyfikację. Nie tworzy wpłaty ani wpisu
  w KPiR, dlatego pola okresu, rodzaju, daty i kwoty muszą być puste.
- Wpłata: istniejąca niepowiązana wpłata o tym samym rodzaju, okresie, kwocie i dacie
  zostaje dowiązana (`wplata.wyciag_pozycja_id`), a nie duplikowana. Odmawia
  zapisu (`bank.wplata_bliska`) wpłata tego samego rodzaju, która zgadza się kwotą i datą
  przy innym okresie, albo ma ten sam okres i zgadza się kwotą lub datą. Sama zgodna kwota
  albo sama data przy innym okresie nie odmawia. Dokładnie zgodne (kwota, data i okres naraz)
  dowiązują, a więcej niż jedna taka wpłata jest niejednoznaczna.
- Pozycja z decyzją (zatwierdzona albo odrzucona) znika z listy nierozliczonych
  kroku Bank.

Salda (`bank.salda`): zgodność salda zamknięcia z pozycjami wyciągu sprawdza
parser przy imporcie. Niezgodny plik jest odrzucany w całości przed zapisem
(`bank.mt940_saldo`). Łańcuch sald kolejnych wyciągów tego samego rachunku (otwarcie
= zamknięcie poprzednika) nie odrzuca importu: rozjazd widać w skrzynce i na ekranie
Bank. Rozstrzyga go użytkownik poleceniem
`bank salda rozstrzygnij --wyciag ID --uzasadnienie TEXT`, które zapisuje decyzję dla
PARY (wyciąg, poprzednik). Pozycje nie są przepinane, a nowy import tworzy nową parę. Gdy poprzedni wyciąg nie ma salda zamknięcia (plik ucięty przed `:62F:`), para nie jest uznawana za zgodną: daje pozycję „nie da się sprawdzić” bez kwoty, z prośbą o pełny plik.

## Polecenia CLI

Zarejestrowane w `src/eliczydlo/__main__.py`. Każda komenda
mutująca `wyciag_pozycja` przechodzi przez `uslugi.bank`, która po
mutacji regeneruje `dane/eksport/wyciagi-{rok}.csv` — CLI nie pilnuje
tego samo (ten sam wzorzec co `uslugi.eksport` dla księgi).

```
python -m eliczydlo bank import-mt940 <plik.sta>
    Parsuje plik MT940 (`bank.mt940.parsuj_wyciagi`) i importuje pozycje
    idempotentnie (`bank.model.importuj`). Plik z niezgodnym saldem
    zamknięcia jest odrzucany w całości, zanim cokolwiek trafi do bazy. Rachunek własny bierze się z
    pola `:25:` wyciągu — gdy go brak, parser podnosi błąd zamiast
    zgadywać, więc ta komenda nie ma opcji `--rachunek`.
    Pozycja, której parser nie rozumie, jest błędem z numerem linii,
    nigdy cichym pominięciem.
    Drukuje: liczbę pozycji w pliku, zaimportowanych, pominiętych duplikatów.

python -m eliczydlo kontrahenci do-zaplaty [--data RRRR-MM-DD]
    Lista „Do zapłaty”: każda faktura zakupu do zapłaty z oznaczeniem progu 15 000 zł i stanem
    sprawdzenia rachunku w wykazie, także ta poniżej progu. Przy fakturze z P_18A = 1 wypisuje
    komunikat MPP (art. 108a ust. 3). `--data` to dzień planowanej zapłaty (domyślnie dziś): od
    1.01.2027 r. komunikat podaje numer KSeF zamiast numeru faktury.

python -m eliczydlo kontrahenci zaplata-bez-rachunku-cofnij --faktura ID --wpis ID --powod TEKST
    Cofa zapłatę gotówką wpisu `--wpis` (`kontrahenci zaplata-bez-rachunku`) tej faktury zakupu; wpis musi być ostatni, inaczej program odmawia. Wpis znika
    z zapłat bez rachunku, a w dzienniku zostają jego dawny stan (data, kwota) i powód. Powód jest
    obowiązkowy: bez niego program odmawia i nic nie cofa.

python -m eliczydlo bank import-csv <plik.csv> [--rachunek IBAN]
    Jak wyżej, dla CSV (`bank.csv_import.parsuj`, profil
    `PROFIL_DOMYSLNY`, albo profil z sekcji `[bank_csv]` config.toml). `--rachunek` uzupełnia numer
    rachunku własnego, bo eksporty z bankowości internetowej zwykle nie mają go w kolumnie.
    Sekcja `[bank_csv]` nazywa kolumny własnego banku (klucze jak pola `ProfilCSV`, bez `nazwa`:
    `kolumna_data_waluty`, `kolumna_opis` i jedna z `kolumna_kwota` albo para `kolumna_kwota_wplyw`
    i `kolumna_kwota_wyplyw`; opcjonalnie pozostałe pola `ProfilCSV`, m.in. `kolumna_data_ksiegowania`, `kolumna_saldo_po` (ważna dla wykrywania duplikatów), `kolumna_kontrahent_nazwa`, `kolumna_kontrahent_rachunek`, `kolumna_referencja`, `separator`, `format_daty`, `format_kwoty_przecinek`).
    Nieznany klucz albo zły układ to odmowa z nazwą klucza (`bank.csv_profil`), a brak sekcji
    oznacza profil domyślny. Okno i strona czytają ten sam config, więc działają tak samo.
    To samo robi okno Bank („Importuj wyciąg CSV…”) i strona Bank („Wgraj wyciąg CSV”):
    wszystkie trzy wołają jedną usługę (`uslugi.bank.importuj_csv_i_eksportuj`).
    Wyciąg MT940 ma ten sam układ: `bank import-mt940`, okno Bank („Importuj wyciąg MT940…”) i strona
    Bank („Wgraj wyciąg MT940”) idą przez `uslugi.bank.importuj_mt940_i_eksportuj`.

python -m eliczydlo bank rachunek ustaw-walute --id ID --waluta KOD
    Ustawia walutę rachunku własnego (wyciąg CSV jej nie podaje). Rachunek bez waluty dostaje ją zawsze.
    Znaną walutę zmienia tylko przy rachunku bez pozycji i wyciągu; z pozycjami odmawia z powodem.
    Okno Rachunki bankowe i strona robią to samo.

python -m eliczydlo bank dopasuj
    `bank.dopasowanie.dopasuj_wszystkie()` na wszystkich niedopasowanych
    pozycjach. Drukuje liczbę dopasowanych automatycznie ('pewne') oraz
    listę do ręcznego przejrzenia z uzasadnieniem każdego wiersza
    (`Kandydat.powod` albo "brak propozycji").

python -m eliczydlo bank roznica-kursowa lista
    Wiersze różnic kursowych z zapłat z rachunku w złotych (`kurs_platnosci IS NULL`): id wiersza, faktura,
    data, kwota w walucie faktury. Ten sam odczyt co okno Bank i strona (`polecenia.wiersze_roznic_do_poprawy`).

python -m eliczydlo bank roznica-kursowa popraw --wiersz ID --kwota-waluty KWOTA
    Ustawia, ile w walucie faktury pokrywa zapłata (`uslugi.bank.popraw_kwote_roznicy`, ten sam zapis co okno
    i strona). Migracja 0280 wpisała w tej kolumnie całe brutto faktury, więc starsze wiersze trzeba poprawić
    kwotą z przelewu; program jej nie zgaduje. Poprawić można tylko ostatni wiersz faktury, a kwota nie może
    przekroczyć tego, co zostało z faktury. Poprawka przelicza różnicę, storno starego wpisu KPiR i nowy wpis
    w jednej transakcji, potem przepisuje `kpir-RRRR.csv` roku płatności; zerowa różnica zostawia samo storno.
    Zamknięty miesiąc odmawia bez zmiany. Gdy kwota, część NBP i wartość płatności zostają takie same,
    nic nie zapisuje i mówi, że zmiany nie ma. Gdy zapłata była za środek przed przyjęciem, a różnica po poprawce
    nie jest zerowa, wynik niesie ostrzeżenie z nową kwotą do doliczenia do ceny nabycia. Nowy wpis KPiR przechodzi
    przez bramkę końca działalności, tak jak zapis różnicy.

python -m eliczydlo bank rozstrzygnij --pozycja ID (--faktura-sprzedaz ID | --faktura-zakup ID | --brak-dopasowania) [--kurs KURS] [--kwota-waluty KWOTA] [--mpp tak|nie] [--data-zlecenia RRRR-MM-DD] [--zgoda-na-nadplate] [--potwierdz-srodek]
    Rozstrzyga JEDNĄ niepewną pozycję z `bank dopasuj` —
    opcje wzajemnie wykluczające się. `--faktura-sprzedaz`/`--faktura-zakup`
    łączy pozycję z konkretną fakturą (`uslugi.bank.zatwierdz_dopasowanie`,
    drukuje eksport zregenerowany). `--kurs` to kurs NBP z ostatniego dnia
    roboczego przed zapłatą, potrzebny tylko przy rachunku w walucie faktury
    w walucie obcej (art. 24c ust. 4); przy zapłacie w złotych nie podaje się go. `--kwota-waluty` przy zapłacie z rachunku w złotych za fakturę w walucie obcej to część faktury w jej walucie, którą pokrywa przelew (cała kwota faktury, gdy przelew ją zamyka); bez niej odmowa. Przy rachunku w walucie faktury zapłata może pokrywać część faktury: kwota pozycji to część brutto, a jej netto liczy się z kursu dnia zapłaty (art. 24c ust. 4). Zapłata większa niż to, co zostało z faktury, odmawia. Zapłata zaliczki KSeF (ZAL i KOR_ZAL) oraz sprzedaży z serią ZAL w walucie obcej odmawia, bo program jeszcze nie rozlicza zapłaty zaliczki. Wpis KPiR zakupu zapłaconego przed fakturą idzie z datą faktury. `--brak-dopasowania` zapisuje, że żaden
    kandydat nie pasuje (`uslugi.bank.oznacz_bez_dopasowania`, eksportu NIE
    regeneruje — nic w nim się nie zmienia).
    `--mpp` (tylko przy `--faktura-zakup`) zapisuje, czy zapłacono w mechanizmie
    podzielonej płatności, w kolumnie `wyciag_pozycja.zaplata_mpp` (migracja 0232). `--data-zlecenia RRRR-MM-DD` (tylko przy `--faktura-zakup`, nie później niż data waluty) zapisuje datę zlecenia przelewu w `wyciag_pozycja.data_zlecenia` (migracja 0319): rachunek w wykazie i status VAT dostawcy ocenia się na tę datę. Bez niej zapłata nie wyłącza kosztu ani nie rodzi ostrzeżenia, tylko trafia do komunikatu jako „nie ustalono”. Zapłaty za fakturę zakupu bez tej daty wypisuje `bank bez-daty-zlecenia` (`dopasowanie.zaplaty_bez_daty_zlecenia`, czysty odczyt); ta sama lista jest w oknie Bank i na stronie Bank, a `bank zlecenie --pozycja N --data RRRR-MM-DD` (okno i strona wołają tę samą usługę) uzupełnia datę później.
    `--zgoda-na-nadplate` przypisuje płatność większą niż reszta do zapłaty faktury. Bez zgody odmowa `bank.nadplata_faktury` mówi, jak ją zgodzić. Ze zgodą raport rozrachunków pokazuje nadpłatę jako kwotę do zwrotu.
    Przy fakturze z P_18A = 1 i kwotą powyżej progu bez podpola `/VAT/` z kwotą VAT tej faktury w opisie
    wyciągu odpowiedź jest wymagana, bez wartości domyślnej. Zapłata poza MPP
    trafia do skrzynki z ryzykiem do 30 % podatku od pozycji z załącznika nr 15 (art. 108a ust. 7 ustawy o VAT).

python -m eliczydlo bank rozdziel --pozycja ID --faktura ID:KWOTA [--faktura ID:KWOTA ...] [--zgoda-na-nadplate]
    Rozdziela JEDNĄ wpłatę z wyciągu (kwota dodatnia) na kilka faktur sprzedaży w złotych (`uslugi.bank.rozdziel_wplate`;
    okno i strona wołają tę samą funkcję). Wydatek rozdziela `bank rozdziel-zakupu`. Warunki: wpłata z rachunku w złotych,
    faktury w złotych, każdy przydział dodatni z co najwyżej dwoma miejscami po przecinku, a suma przydziałów równa wpłacie
    co do grosza (reszty program nie przypisuje sam). Płatność już rozliczona w księgach albo z czynnym dekretem wpłaty to
    odmowa: rozdział zaksięgowałby ją drugi raz. Nadpłata ponad resztę faktury to odmowa bez `--zgoda-na-nadplate`; ze zgodą
    przypisanie przechodzi, a `bank rozrachunki` pokazuje kwotę do zwrotu. Cofa się całość poleceniem
    `bank cofnij-przypisanie --pozycja ID`. Pozycja nie wraca do automatu ani do listy nierozliczonych; eksport CSV się nie
    zmienia, więc wyciągów nie regeneruje.

python -m eliczydlo bank rozdziel-zakupu --pozycja ID --przydzial FAKTURA:KWOTA [--przydzial ...] [--mpp tak|nie] [--zgoda-na-nadplate]
    Rozdziela JEDEN wydatek z wyciągu na kilka faktur zakupu w złotych (`uslugi.bank.rozdziel_zaplate_zakupu`; okno i strona
    wołają tę samą funkcję). Te same warunki i odmowy co przy wpłacie, plus odpowiedź o MPP: `--mpp tak` dotyczy każdej
    faktury przelewu, `--mpp nie` tylko tych, które jej wymagają (zob. sekcję o MPP). Po zapisie wypisuje uwagi kontroli zakupu (art. 108g, 105a) dla każdej faktury, która je ma; okno i strona pokazują te same. Cofa `bank cofnij-rozdzial-zakupu --pozycja ID`.

python -m eliczydlo bank eksportuj
    Regeneruje `dane/eksport/wyciagi-{rok}.csv` dla każdego roku obecnego
    w bazie, bez importu — do użycia po ręcznej korekcie dopasowania.

python -m eliczydlo bank rozrachunki [--dzien YYYY-MM-DD]
    Raport rozrachunków (`bank.rozrachunki.zbuduj_raport` +
    `sformatuj_tekstowo`) na wskazany dzień (domyślnie dziś).
    Termin płatności pochodzi z dokumentu faktury (FA(3)
    `Platnosc/TerminPlatnosci/Termin`); faktury bez terminu w
    dokumencie stoją na liście jako BEZ TERMINU, z powodem, bez
    liczby dni po terminie (patrz `rozrachunki.py`). Reszta do zapłaty liczy się w walucie faktury:
    wpłata z rachunku w tej walucie kwotą wyciągu, wpłata z rachunku w złotych za fakturę w walucie obcej
    kwotą w walucie faktury z wiersza `roznica_kursowa`. Gdy takiego wiersza brak, faktura stoi w swoim brutto, bez korekt (korekty są osobnymi pozycjami),
    z uwagą (`UWAGA:`). Wyjątek: gdy księgi handlowe zamknęły w całości rozrachunek tej faktury (bez wiersza różnicy), faktura znika z listy, bo to dowód zapłaty. Nadpłata po korektach zmniejszających stoi jako kwota `do zwrotu`.

python -m eliczydlo bank propozycje lista
    Wypisuje aktualne propozycje wpisów dla pozycji bez faktury
    (`uslugi.bank.propozycje_wpisow`, czysty odczyt). Propozycja podaje kwotę w złotych,
    więc pozycja z rachunku własnego w innej walucie albo bez waluty w kartotece nie ma
    propozycji; zatwierdzenie i odrzucenie takiej pozycji odmawiają z powodem.

python -m eliczydlo bank propozycje zatwierdz --pozycja ID [--okres RRRR-MM] [--rodzaj R] [--data YYYY-MM-DD] [--skladka RODZAJ=KWOTA]...
    Zatwierdza propozycję: wpłata (podatek) albo klasyfikacja prowizji. Przelew na rachunek składkowy ZUS
    wymaga podziału: `--skladka` raz na każdy rodzaj składki z przelewu (np. `--skladka skladki_spoleczne_wlasciciela=1500,00
    --skladka skladka_zdrowotna=500,00`). Suma kwot musi równać się całemu przelewowi co do grosza, inaczej odmowa bez zapisu.
    Każdy rodzaj daje osobną wpłatę w ewidencji, a wszystkie należą do jednej decyzji. Odmowa przy braku
    `--skladka` podaje podpowiedź z DRA za okres (składki płatnika i zdrowotną, bez społecznych właściciela), jeśli DRA za ten miesiąc jest złożona. Wpłata
    ręczna o tym samym rodzaju, kwocie, dacie i okresie zostaje dowiązana, nie
    dublowana. Odmowę `bank.wplata_bliska` daje wpłata tego samego rodzaju, która
    zgadza się kwotą i datą naraz przy innym okresie, albo ma ten sam okres i zgadza
    się kwotą lub datą. Sama zgodna kwota przy innym okresie nie odmawia: stała
    składka zdrowotna co miesiąc to osobne wpłaty. Zatwierdzenie tworzy wpłatę tą samą bramką zapisu co ręczny wpis: gdy wpłata weszłaby do złożonego zeznania rocznego, odmowa zostawia pozycję bez decyzji. Odmowa domeny na stronie zwalnia
    token formularza, więc poprawione pole można wysłać ponownie tym samym tokenem.

python -m eliczydlo bank propozycje odrzuc --pozycja ID
    Odrzuca propozycję; pozycja znika z listy, a decyzję cofa `propozycje cofnij`.

python -m eliczydlo bank propozycje cofnij --pozycja ID
    Cofa zatwierdzenie albo odrzucenie: pozycja wraca do nierozliczonych. Wpłata
    utworzona przez zatwierdzenie zostaje usunięta (jednym przebiegiem z decyzją);
    wpłata tylko dowiązana zostaje w ewidencji, odpięta od pozycji. Ten sam
    skutek daje przycisk „Cofnij decyzję” w oknie i na stronie Banku.
    Usunięcie wpłaty utworzonej odmawia, gdy wpłata ma dołączone potwierdzenie przelewu
    (plik), gdy wchodzi do złożonego zeznania rocznego (składka zdrowotna: PIT-36L, PIT-28; składka społeczna
    właściciela i zaliczka PIT: PIT-36L, PIT-36, PIT-28; zaliczka ryczałtu: PIT-28; zaliczka CIT: CIT-8), gdy ma wpis
    KPiR kolumny 15 albo jest ratą okresu, którego inna rata ma taki wpis (`podatki.wplata_wpis_kpir`,
    `podatki.wplata_rata_okresu_z_wpisem`), albo gdy jej dekret leży w zamkniętym miesiącu, czyli w spółce
    (`podatki.wplata_okres_zamkniety`). Zamknięcie miesiąca KPiR nie blokuje, bo wpłata jest zdarzeniem kasowym. Odmowa cofa też kasowanie decyzji: pozycja zostaje
    rozstrzygnięta, a wpłata na miejscu. DRA i JPK nie blokują, bo wpłata nie wchodzi do
    tych deklaracji. Odpięcie wpłaty dowiązanej nie jest blokowane: wpłata zostaje z tą
    samą kwotą, okresem i datą. Skutek uboczny: pozycja wraca do nierozliczonych także w
    zamkniętym miesiącu (krok Bank wraca do „Wymaga uwagi”), a ponowne zatwierdzenie z inną
    kwotą lub datą może utworzyć drugą wpłatę. Gdy usunięcie takiej wpłaty składek płatnika przywraca nkup za DRA po terminie, cofnięcie zwraca zdanie „Nkup nr …” i CLI je wypisuje.

python -m eliczydlo bank propozycje decyzje [--okres RRRR-MM]
    Wypisuje rozstrzygnięte propozycje (zatwierdzone i odrzucone) z numerem pozycji
    potrzebnym do `propozycje cofnij`. Czysty odczyt, tak jak ekran Banku.

python -m eliczydlo bank cofnij-przypisanie --pozycja ID
    Cofa przypisanie pozycji wyciągu do faktury, także rozdział wpłaty na faktury sprzedaży (`bank rozdziel`): zdejmuje FK
    i przydziały wpłaty, pozycja wraca do nierozliczonych, a różnica kursowa z KPiR dostaje storno w miesiącu pierwotnego
    wpisu. Odmawia, gdy ten miesiąc jest zamknięty, gdy pozycja z różnicą kursową ma w fakturze późniejszą zapłatę
    (`bank.cofniecie_inna_zaplata`), gdy jest już rozliczona w księgach (`bank.cofniecie_rozliczone`: najpierw
    `ksiegi rozrachunki cofnij --rozliczenie N` i storno) albo gdy ma czynny dekret wpłaty (`bank.cofniecie_dekret_czynny`:
    najpierw `ksiegi dekret storno --dekret N --data-ksiegowania RRRR-MM-DD`). Zapłatę rozdzieloną na faktury zakupu cofa
    `bank cofnij-rozdzial-zakupu`, które odmawia, gdy rozdział wszedł do rozliczeń rozrachunków (`bank.cofniecie_rozliczone`).
    Cofnięta para zostaje zapamiętana, więc automat jej nie przypisze ponownie; ręczne zatwierdzenie tej samej pary działa dalej.

python -m eliczydlo bank mpp --pozycja ID --tak|--nie [--faktura-zakup ID]
    Ustawia znacznik MPP zapłaty już dopasowanej do faktury zakupu (`uslugi.bank.ustaw_znacznik_mpp`),
    gdy automat go nie ustawił. Przy wydatku rozdzielonym na faktury `--faktura-zakup` wskazuje przydział. Podpole /VAT/
    w opisie wyciągu z kwotą VAT tej faktury (przy rozdziale: z sumą VAT wszystkich faktur) odmawia odpowiedzi „nie”.

python -m eliczydlo bank roznica-kursowa pary
    Pary z automatu w walucie obcej bez wiersza różnicy kursowej (czysty odczyt).

python -m eliczydlo bank roznica-kursowa uzupelnij --pozycja ID [--kurs KURS] [--kwota-waluty KWOTA] [--potwierdz-srodek]
    Księguje różnicę kursową dla pary z automatu tą samą funkcją co `bank rozstrzygnij`. Odmawia, gdy wiersz różnicy już istnieje.
    `--potwierdz-srodek` to zgoda na zapłatę za środek trwały przed jego przyjęciem do używania: różnica koryguje
    wartość początkową środka (art. 22g ust. 5), wiersz powstaje bez wpisu KPiR, a program wypisuje ostrzeżenie (`OSTRZEŻENIE:`) tylko wtedy, gdy korekty nie zrobił (odpisy, wartość różna od faktury, faktura bez oznaczenia środka). Bez tej
    zgody zapłata za taki środek, z niezerową różnicą, odmawia z podaniem flagi.

python -m eliczydlo bank regula lista|dodaj|usun
    Reguły tytułów (`bank_regula`): fragment tytułu -> rodzaj propozycji.

python -m eliczydlo bank salda rozstrzygnij --wyciag ID --uzasadnienie TEKST
    Rozstrzyga rozjazd łańcucha sald wyciągu (patrz sekcja wyżej).
```
