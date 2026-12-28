# jpk

Generatory JPK (`jpk.v7m`, kwartalny `jpk.v7k`, `jpk.pkpir`,
`jpk.st`), klient e-bramki (`jpk.bramka`), uzgodnienie KPIR<->JPK
(`jpk.uzgodnienie`), czytelny podgląd pliku JPK_V7M i JPK_V7K oraz UPO
e-Deklaracji (`jpk.podglad`). Czysty konsument: czyta
`rejestr_vat`/`kpir`/`kontrahenci` (ten ostatni — patrz
niżej), nigdy nie księguje ani nie zapisuje do cudzych tabel.

## Certyfikat MF do szyfrowania

Klucz AES paczki szyfruje się certyfikatem `jpk/certyfikaty/mf-{srodowisko}.pem`. Ostatni dzień
jego ważności (`notAfter`) jest jeszcze dobry, od następnego dnia `jpk.szyfrowanie` odmawia
wysyłki z komunikatem o dacie wygaśnięcia. Czujka przepisów zgłasza certyfikat `mf-prod.pem` 60
dni przed końcem ważności. Wymiana: nowy plik z podatki.gov.pl w tym samym katalogu.

## JPK_V7K(3) — `jpk.v7k`

Podatnik kwartalny (mały podatnik, art. 99 ust. 2 i 3 ustawy o VAT,
wybór metody w profilu podatkowym) przesyła JPK_V7K za każdy miesiąc
kwartału: plik niesie ewidencję za ten jeden miesiąc, a deklarację za
cały kwartał dopiero w pliku za ostatni miesiąc (w schemie `Deklaracja`
ma `minOccurs="0"`). Elementy dokumentu piszą wspólne funkcje `jpk.v7m`
(`naglowek_jpk`, `podmiot1_*`, `pozycje_szczegolowe`, `pouczenia`,
`wiersz_*`, `ewidencja`); własne jest tylko złożenie dokumentu i
nagłówek deklaracji (VAT-7K (17), element `Kwartal`). Schemat:
`core/schematy_xsd/JPK_V7K(3)_schemat.xsd` (wzór CRD 2025/12/19/14089,
walidowany przed zapisem jak przy V7M). Kwoty deklaracji sumują się z
surowych wierszy trzech miesięcy i zaokrąglają RAZ (art. 63 §1
Ordynacji podatkowej); P_39 dotyczy poprzedniej deklaracji V7K albo,
przy przejściu z metody miesięcznej, V7M, a kwotę wyznacza kolejność źródeł z następnego akapitu.

W pliku V7M P_39 to P_62 deklaracji za okres bezpośrednio poprzedni, z V7M albo z V7K
(`jpk.dane._p39_okresu`). Źródła w tej kolejności: (1) plik, który urząd przyjął za poprzedni okres, czytany z dysku
i sprawdzony skrótem SHA-256 z wysyłki; (2) wpis `jpk nadwyzka-otwarcia --okres RRRR-MM --kwota KWOTA` (także 0);
(3) deklaracja za poprzedni okres w programie, tylko gdy urząd niczego nie przyjął; (4) zero, gdy poprzedni okres
jest sprzed działalności albo sprzed statusu czynnego. Szkic nie wyznacza P_39, gdy coś przyjęto, bo ponowne
generowanie go nadpisuje. Przyjęty plik, którego nie da się odczytać, bez wpisu daje odmowę z nazwą pliku.
Po przyjętym złożeniu poza programem plik przestaje wyznaczać P_39 i pierwszeństwo ma wpis. Wpisu nie da się zapisać,
gdy za poprzedni okres urząd przyjął czytelny plik: odmawia `jpk.nadwyzka_z_pliku`. Tak działa przejście
z kwartałów na miesiące (art. 99 ust. 4 ustawy o VAT) i powrót na miesiące (art. 99 ust. 3c–3e,
5 i 6 ustawy o VAT: deklaracje miesięczne od pierwszego miesiąca kwartału, w którym zaszła
przyczyna, albo następnego), bo ostatnia deklaracja przed okresem jest wtedy kwartalna.

JPK_V7K generuje się tylko dla małego podatnika VAT w roku podatkowym: status (art. 2 pkt 25 lit. a ustawy o VAT) ustala sprzedaż z VAT roku poprzedniego wobec limitu 2 000 000 euro (pośrednik albo agent: 45 000 euro, art. 2 pkt 25 lit. b). Odmawia też, gdy sprzedaż bieżącego roku do 2. miesiąca kwartału przekroczy limit (art. 99 ust. 5). Limit to kurs NBP z pierwszego dnia roboczego października roku poprzedniego, potwierdzony poleceniem `maly-podatnik kurs zapisz --rok RRRR` (`podatki.maly_podatnik`). Bez potwierdzonego kursu przy niezerowej sprzedaży generowanie odmawia; przy sprzedaży ponad limit odmawia z komunikatem o JPK_V7M. Gdy za rok poprzedni nie ma żadnego wpisu sprzedaży (rejestr sprzedaży ani raport kasy), a działalność trwa od wcześniej, zero jest pewne dopiero po potwierdzeniu zerowej sprzedaży poleceniem `maly-podatnik zerowa-sprzedaz potwierdz --rok RRRR`; `zerowa-sprzedaz cofnij --rok RRRR` je cofa. Potwierdzenie nie działa, gdy za ten rok pojawi się wpis sprzedaży: wtedy liczy się ewidencja.

P_67 (obniżenie zobowiązania z art. 108d ustawy o VAT) wpisuje się w JPK_V7M, gdy za okres zapisano zapłatę z rachunku VAT przed terminem (`obnizenie_zobowiazania_vat`, migracja 0246). Kwota S nie wchodzi do schemy: P_51 zostaje z Z, a zapłaca się pomniejszoną kwotę. `DaneOkresuJPK.vat_naliczony_zaplacony_mpp` to licznik udziału z art. 108c ust. 2 (faktury zakupu zapłacone w MPP), bez zmiany pliku.

WDT albo eksport (z faktury albo z przemieszczenia), który za okres wchodzi ze stawką krajową bez wpisanej albo
potwierdzonej stawki (migracja 0285), stoi w `DaneOkresuJPK.odmowy_pozycji` z numerem dokumentu i poleceniem
`rejestr-vat stawka-krajowa` (faktura) albo `rejestr-vat przemieszczenie-stawka` (przemieszczenie). Zbieranie danych
nie rzuca wyjątku, więc podgląd, uzgodnienie i rozliczenia działają dalej. Odmawia dopiero tworzenie pliku:
`jpk.v7m.generuj` i `jpk.v7k.generuj` (wołane przez `uslugi.jpk.generuj_v7m` i `generuj_v7k`), a także wysyłka, przed zapisem pliku i wiersza deklaracji (kod
`jpk.brak_stawki_krajowej`). Plik bez takiej dostawy zaniżałby podatek (art. 42 ust. 12 ustawy o VAT).
W JPK_V7K plik za miesiąc 1 albo 2 kwartału zbiera tylko własną ewidencję, więc odmowa pozycji z miesiąca 3 (np. eksport
bez dowodu i ze stawką do potwierdzenia, wchodzący w grudniu) nie blokuje tych plików. Plik za miesiąc 3, który niesie
deklarację, odmawia za cały kwartał, bo jego sumy obejmują trzy miesiące.
`DaneOkresuJPK.uwagi_pozycji` to uwagi o WDT z przemieszczenia: brak dowodu wywozu w miesiącu obowiązku, dowód po
terminie (korekta z art. 42 ust. 12a) i dostawa wypadająca z okresu stawki krajowej. Nie blokują pliku ani VAT-UE.
`jpk v7m`, `jpk v7k`, okno i strona wypisują je obok zapisanego pliku. Strona nie daje wtedy pobrania: pokazuje
ścieżkę zapisanego pliku i listę.

## JPK_PKPIR(3) — `jpk.pkpir`

P_3 (koszty uzyskania) liczy się wg objaśnienia 22 pkt 2 lit. a i b DU/2025/1299: spis początkowy plus kol. 12 i 13 plus kol. 16, minus spis końcowy, minus wynagrodzenia w naturze ujęte w innych kolumnach (`kpir.model.ustaw_wynagrodzenie_natura`). P_4 to przychód minus P_3 i jest tym samym dochodem, co w PIT-36L. Generowanie odmawia, dopóki rok nie ma zamkniętych miesięcy i obu spisów. K_5A to nazwa kontrahenta z `kontrahenci.cache` (wiersz z NIP-em) albo nazwa firmy z `config.toml` (wiersz bez kontrahenta); brak nazwy to odmowa `jpk.brak_nazwy_kontrahenta`.

Ten sam wzorzec co `jpk.v7m`: `buduj_xml()` (czysta funkcja, bez sieci,
`data_wytworzenia` wstrzykiwana) i `generuj()` (orkiestracja pełna: zbiera
z `kpir_wpis` + `kpir.zamkniecie_roku`, buduje XML, waliduje wobec
`eliczydlo/core/schematy_xsd/JPK_PKPiR(3).xsd`, zapisuje do `20_BIEZACE/{rok}/jpk/`).

**Sieć nie jest potrzebna do niczego w tym module.** `JPK_PKPiR(3).xsd`
faktycznie deklaruje importy podschematów (`etd:DefinicjeTypy`,
`kus:KodyUrzedowSkarbowych`) adresami `http://crd.gov.pl/...`, ale
`core.xsd.WalidatorXSD` rozwiązuje te adresy lokalnie — podschematy leżą
w `eliczydlo/core/schematy_xsd/` obok schemy głównej (patrz
`eliczydlo/core/schematy_xsd/README.md`, sekcja o `uri_mapper`). Testy walidujące wobec realnej schemy
nie wymagają sieci i nie noszą markera `@pytest.mark.siec_test`, bo walidacja wobec urzędowej schemy ma się dziać przy
każdym `pytest -q`, a nie tylko wtedy, gdy ktoś o niej pamięta.

**Uwaga merytoryczna**: numeracja kolumn `K_xx` w tej wersji schemy
to STARA numeracja 17-kolumnowa (schema z 2024-10-30, sprzed wejścia w
życie Dz.U. 2025 poz. 1299 od 01.01.2026), różna od nowej 19-kolumnowej
numeracji, której używa `kpir.kolumny`/`kpir_wpis` w tym programie.
Dodatkowo pola `K_3A` (nr dowodu), `K_5A`/`K_5B` (kontrahent: nazwa,
adres) są w schemie WYMAGANE (brak `minOccurs="0"`), mimo że model KPIR
zostawia odpowiadające
kolumny puste dla wpisów z kontrahentem identyfikowanym przez NIP.
`K_3A`/`K_5A` dostają uczciwy fallback na realne dane z księgi
(`_nr_dowodu`, `_kontrahent_nazwa` w `pkpir.py`).

`K_5B` (adres) NIE dostaje żadnej wartości zastępczej — `zbierz` ustala
K_5B (`_ustal_adres`) z dwóch źródeł zależnie od tego, czy wiersz ma
kontrahenta (kolumna 5 = NIP): Z kontrahentem — adres z
`kontrahenci.cache` (nowa zależność `jpk -> kontrahenci`, wyłącznie do
odczytu; cache zasilany przez CLI `kontrahenci sprawdz {nip}`), brak
wpisu w cache = odmowa (`jpk.brak_adresu_kontrahenta`, treść wskazuje
NIP, `kontrahenci sprawdz` i ręczne `kontrahenci dodaj`; braki wszystkich wierszy idą jednym błędem).
Sprzedaż krajowa, której NIP-u nie ma w cache, bierze nazwę i adres z faktury. BEZ kontrahenta (remanent, odpis
amortyzacyjny, koszty B+R) — adres własnej firmy z `config.toml [firma]
adres` (`Konfiguracja.firma_adres`), puste pole = `KonfiguracjaError`.
Model KPIR (`kpir_wpis`) sam w sobie nie jest zmieniany — adres istnieje
wyłącznie w pamięci, na poziomie generowania XML.

Dla rolnika RR, zagranicznego dostawcy spoza KSeF, nabywcy bez identyfikatora (BrakID) i krajowej sprzedaży bez wpisu w cache nazwę i adres (K_5A, K_5B) bierze się z faktury, a nie z danych firmy.

## JPK_ST(1) — `jpk.st`

Ewidencja środków trwałych i WNiP. Ten sam wzorzec co `jpk.pkpir`
(`buduj_xml()` czysta, `data_wytworzenia` wstrzykiwana, `generuj()`
waliduje wobec `eliczydlo/core/schematy_xsd/JPK_ST(1)_v1-2.xsd` i zapisuje do
`20_BIEZACE/{rok}/jpk/`). Schema importuje dokładnie te same dwie schemy
pomocnicze co `JPK_PKPiR(3)`, więc rezolucja offline działała od
pierwszego uruchomienia — nic nie trzeba było dopobierać.

**Obowiązek ustalony u źródła** (szczegóły i linki:
`eliczydlo/core/schematy_xsd/README.md`): przesyłanie ewidencji środków trwałych
strukturą `JPK_ST(1)` jest roczne, z terminem złożenia równym terminowi zeznania
rocznego. Za który rok, według art. 66 ust. 1 ustawy zmieniającej: od 2026 dla
podatnika składającego JPK_V7M, od 2027 dla pozostałych. Termin i rok liczy
`uslugi.skrzynka._termin_jpk_kpir`. `ZnacznikST=2`
(ewidencja dla PKPiR); wariant `EWP` (`ZnacznikST=1`, ryczałt) nie jest
obsługiwany: podatnik na ryczałcie (forma na 31.12) dostaje odmowę `jpk.st_forma_ryczalt`, a nie plik z `ZnacznikST=2`.

**Zwolnienie za lata 2026–2028.** JDG nie składa JPK_ST za te lata: rozporządzenia MFiG
z Dz.U. 2026 poz. 1695 § 1 pkt 2 (księgi) i poz. 1697 § 1 (ryczałt), w rejestrze klucz
`jpk_st_pit_zwolnienie`. Termin za te lata nazywa wtedy tylko JPK_PKPiR. Od 2029 obowiązek
wraca. Polecenie `jpk st --rok` generuje plik także dobrowolnie. Spółka nie ma osobnego
JPK_ST: ewidencja środków trwałych wchodzi do JPK_KR_PD (K_5 i K_8 z amortyzacji). Zwolnienie
z Dz.U. 2026 poz. 1444 (klucz `ksiegi_st_cit_zwolnienie`) nie zdejmuje tego pliku, tylko dopisuje
uwagę przy terminie.

**Uwaga: schema chce trzech danych, których ewidencja nie miała.**
`G_2`/`G_3` (data nabycia — INNA niż data przyjęcia do używania z `G_4`),
`G_6` (sposób nabycia, słownik `TNabycia`: S/D/N/W/F/I) i rozstrzygnięcie
środek trwały vs WNiP (`xsd:choice` między `G_2` a `G_3`). Migracja 0022
dodała odpowiednie kolumny do `srodek_trwaly` jako NULL-owalne; środek
bez tych danych powoduje odmowę `jpk.brak_danych_srodka_trwalego` — generator
ODMAWIA i wskazuje, którego środka to dotyczy oraz jak go uzupełnić
Ta sama zasada, co przy `K_5B` w
`jpk.pkpir`: żadnej treści zastępczej w polu deklaracji.

**Pułapka `G_10`:** to `etd:TProcentowy`, czyli wartość W PROCENTACH,
a `srodek_trwaly.stawka_amortyzacji_roczna` trzyma UŁAMEK (`0.20` = 20%).
Wpisanie ułamka wprost deklaruje stawkę 0,20% i przechodzi walidację XSD
bez błędu — osobny test tego pilnuje.

`G_10` to stawka BAZOWA środka. `G_11` (stawka roku zmiany, art. 22i ust. 9 PIT)
jest w pliku tylko za rok, w którym stawkę zmieniono.

Pola opcjonalne, których program świadomie nie wypełnia: `G_13`, `G_16`,
`G_17` (aktualizacje wartości początkowej i odpisów — program nie zna
aktualizacji wyceny).

Sekwencja `G_18`–`G_20` (wykreślenie z ewidencji: data zbycia, przyczyna,
numer dokumentu) JEST wypełniana od migracji 0024 — nieaktualne od tego
momentu twierdzenie, że program nie prowadzi ewidencji zbycia ani
likwidacji środka trwałego, stało tu dłużej, niż powinno.
`kpir.srodki_trwale.zbadz_skladnik` zapisuje `data_zbycia`/
`przyczyna_zbycia`/`dokument_zbycia` w `srodek_trwaly`, a generator
(`jpk.st._wiersz`) wypełnia nimi trójkę G_18/G_19/G_20 dla środków zbytych najpóźniej 31.12 roku pliku, czyli takich, które
mają wypełnione `data_zbycia` — sekwencja jest w schemie „wszystko albo
nic", więc dla środków bez zbycia jest w XML-u nieobecna, nie pusta.
Tylko `G_21` (numer KSeF dokumentu zbycia) zostaje pominięty świadomie:
`srodek_trwaly` nie trzyma numeru KSeF zbycia, tylko odsyłacz do wpisu
KPiR (`kpir_wpis_zbycia_id`) — dociągnięcie numeru wymagałoby joina przez
fakturowanie i wysyłki KSeF, poza zakresem tego generatora. Szczegóły i
uzasadnienie: sekcja „G_18–G_20" w docstringu `jpk/st.py`.

## JPK_EWP(4) — `jpk.ewp`

Ewidencja przychodów ryczałtowca (art. 12 ustawy o zryczałtowanym podatku
dochodowym). Generator buduje XML z wierszy ewidencji (`uslugi.ryczalt`), a
`data_wytworzenia` jest wstrzykiwana. Plik przechodzi walidację XSD przed
zapisem (`core/schematy_xsd/JPK_EWP(4)_schemat.xsd`, kopia MF).

- Czas wytworzenia musi mieć strefę. Nagłówek niesie go w UTC z literą `Z`
  (`czas_utc`), bo naiwny czas lokalny oznaczony `Z` przesunąłby plik o strefę.
- K_9 to stawka zapisana w ewidencji w dniu uzyskania przychodu, w postaci,
  którą przyjmuje enumeracja XSD (17, 15, 14, 12.5, 12, 10, 8.5, 5.5, 3).
- Przyjmowane są punkty 1, 1b (od 1.01.2027 r.), 2, 2a, 2b, 3, 4, 5, 6 i 7. Punkt 4 ma próg narastająco w roku, a wpis przekraczający próg trzeba podzielić.
  Punkt 8 jest odmawiany z przepisem. Okres bez wpisów też jest odmową, bo
  `LiczbaWierszy` musi być większe od zera.
- Ponowne wygenerowanie tego samego okresu nadpisuje plik. Każdy zapis ma
  wpis w dzienniku zdarzeń z SHA-256 pliku.
- Obowiązek JPK_EWP(4): art. 15 ust. 12 ustawy o zryczałtowanym podatku dochodowym
  (dodany art. 9 pkt 11 ustawy z 29.10.2021, Dz.U. poz. 2105, od 1.01.2026) i broszura MF
  (rozdz. 1). Za 2026 r. obowiązek mają płatnicy JPK_V7M (VAT czynny, rozliczenie
  miesięczne), od 2027 r. każdy podatnik ryczałtu. `--pierwsze-zlozenie` (CelZlozenia 1)
  odmawia, gdy okres nie jest pełnym zakończonym rokiem albo podatnik nie ma obowiązku.
  Bez tej flagi plik ma CelZlozenia 0 (na żądanie). Program niczego nie wysyła.
- `--korekta` (CelZlozenia 2, korekta obligatoryjnego JPK): broszura MF dopuszcza kod 2
  tylko dla obligatoryjnego pliku. Usługa odmawia, gdy okres nie jest pełnym zakończonym
  rokiem, podatnik nie ma obowiązku albo w dzienniku nie ma pierwszego pliku
  (CelZlozenia 1) za ten rok. Plik ma ten sam okres i ten sam XSD co pierwsze złożenie.
- Założenie: obowiązek ocenia się wg profilu obowiązującego na koniec roku, bo przepis
  nie rozstrzyga, kiedy oceniać „obowiązany przesyłać” w trakcie roku (zmiana VAT albo
  częstotliwości w maju nie jest brana pod uwagę przed 31 grudnia).
- Korekta (wiersz z kwotą ujemną) ma datę uzyskania, która może być w roku następnym.
  Wtedy trafia do pliku roku tej daty, a plik roku wpisu jej nie zawiera. Plik już złożony za rok poprawiasz flagą `--korekta` (CelZlozenia 2).
- Pola K_5 (numer KSeF) i K_6-K_7 (kraj i identyfikator kontrahenta) wypełniają się z wpisu ewidencji, gdy są w nim podane. K_10 (uwagi) nie jest wypełniane.
- Plik nazywa się `JPK_EWP_<od>_<do>_cel<0|1|2>.xml`, więc plik z innym celem za ten sam
  okres nie nadpisuje poprzedniego.

### Podgląd pliku i UPO — `jpk.podglad`

Czytelny podgląd z SAMEGO pliku, nie z bazy: to, co widać, jest dokładnie
tym, co pójdzie (albo poszło) do urzędu. `przejrz_jpk` czyta nagłówek,
część deklaracyjną (pola P_ z nazwami z anotacji XSD) i ewidencję, a potem
kontroluje zgodność dwoma niezależnymi drogami: pola złożone P_37/P_38/P_48
(P_51, P_53, P_62 są WYNIKAMI odejmowania, więc ich nie kontroluje —
test pilnuje, że nie ma ich na liście kontrolowanych) oraz sumy kontrolne
ewidencji (LiczbaWierszySprzedazy, PodatekNalezny = suma K_16..K_34 minus
K_35, K_36, K_360 bez wierszy FP; PodatekNaliczony = suma K_41..K_47).
W pliku JPK_V7K z deklaracją (za ostatni miesiąc kwartału) pola P_xx nie są porównywane z K_xx tego miesiąca, bo deklaracja obejmuje cały kwartał; kontrola zostaje przy P_37, P_38, P_48 i sumach kontrolnych.
Rozbieżności wypisane po polsku, per pole. `przejrz_upo` wyciąga z UPO
numer referencyjny, datę wpływu i skrót dokumentu — bez nich UPO nie
da się pokazać (kod `jpk.podglad_nie_upo`).

Funkcje czytają plik z dysku (`przejrz_jpk(bytes)`) albo bajty; adaptery
dla okna, strony i CLI (`uslugi.jpk.podglad_*`) sięgają po ścieżkę pliku
z wierszy `jpk_v7m_deklaracja` albo `jpk_v7k_deklaracja` i z wierszy wysyłek (odmowa
`jpk.brak_wygenerowanego`, gdy pliku nie ma). Własny plik można wskazać (`--plik`, okno, strona).
Nic nie zapisuje.

### Polecenia CLI (zarejestrowane w `__main__.py`)

```
python -m eliczydlo ryczalt jpk-ewp --od 2026-01-01 --do 2026-12-31
python -m eliczydlo jpk pkpir --rok 2026
    Generuje JPK_PKPIR(3) za cały rok podatkowy 2026 z tabeli kpir_wpis
    (wymaga zapisanego remanentu początkowego i końcowego dla roku —
    kpir.zamkniecie_roku.zapisz_remanent_koncowy). Waliduje wobec XSD,
    zapisuje do 20_BIEZACE/2026/jpk/JPK_PKPiR_2026.xml. Kod wyjścia != 0
    i brak zapisanego pliku, jeśli walidacja XSD się nie powiedzie.

python -m eliczydlo jpk pkpir --rok 2026 --podglad
    Jak wyżej, ale bez zapisu pliku i bez walidacji XSD — tylko wypisuje
    P_1-P_4 (remanenty, koszty, dochód) na stdout do szybkiego podglądu
    przed formalnym zamknięciem roku.

python -m eliczydlo jpk st --rok 2026 [--podglad]
    Generuje JPK_ST(1) — ewidencję środków trwałych i WNiP za rok
    podatkowy. Do pliku wchodzą środki
    przyjęte do używania najpóźniej 31.12 danego roku; ewidencja jest
    narastająca. Odmawia (kod 1), gdy któremuś środkowi brakuje daty
    nabycia, sposobu nabycia albo rodzaju składnika. Odmawia też, gdy
    rata planu do 31.12 nie jest zaksięgowana, a da się ją jeszcze
    zaksięgować (miesiąc otwarty, rok z remanentem początkowym): G_14 i
    G_15 liczą tylko zaksięgowane odpisy. Raty, których nie da się już
    zaksięgować (miesiąc zamknięty albo rok bez remanentu, np. środek z
    lat przed programem), nie blokują pliku: plik powstaje bez nich, a
    wynik wypisuje ostrzeżenie z listą miesięcy, bo plan jest narastający
    i odmowa zablokowałaby plik na zawsze. Miesiące po końcu KPiR (koniec
    działalności z configu albo dzień przed wpisem przekształcenia w spółkę)
    nie wchodzą do kontroli w ogóle: odpisu za nie nie wpisze się do KPiR,
    więc nie są ani odmową, ani ostrzeżeniem. Ta sama kontrola jest w
    `--podglad` (`jpk_st.przygotuj`), który nie zapisuje pliku i nie
    waliduje wobec XSD, ale zbiera dane i stosuje te same odmowy — czyli
    odpowiada na pytanie, czy czegoś brakuje, zanim przyjdzie termin.

python -m eliczydlo jpk v7k --okres 2026-12
    Generuje JPK_V7K(3) za miesiąc kwartału z rejestrów VAT: ewidencja
    tego miesiąca, deklaracja kwartalna tylko w pliku za ostatni
    miesiąc kwartału (art. 99 ust. 2 ustawy o VAT). Waliduje wobec XSD,
    zapisuje do 20_BIEZACE/{rok}/jpk/JPK_V7K_{okres}.xml; korekta po
    przyjętym złożeniu idzie do osobnego pliku `_korekta`. Kolejna korekta
    tego okresu, także ponowne wygenerowanie niewysłanej, dostaje pierwszy
    wolny numer (`_korekta2`, `_korekta3`, ...) i nie nadpisuje poprzedniego
    pliku. Pierwotne złożenie, które już poszło na bramkę produkcyjną bez przyjętego
    UPO (próba nierozstrzygnięta albo odrzucona), też nie jest nadpisywane: nowa
    generacja dostaje `_ponownie`, `_ponownie2`, ... Korekta z
    nadpłatą ponad próg z art. 81 § 2b Ordynacji wymaga
    `--uzasadnienie TEKST`, który trafia do `P_ORDZU` w pliku i do `uzasadnienie_korekty`;
    bez niego generator odmawia (kod `podatki.korekta_bez_uzasadnienia`).
    Nadpłata to P_51 ostatniego przyjętego pliku minus P_51 korekty (w V7K kwoty kwartału). Plik za miesiąc 1 lub 2 kwartału
    nie ma deklaracji, więc progu nie liczy.
    Korekta za okres objęty trwającą kontrolą albo postępowaniem z rejestru
    (`podatki postepowanie`) odmawia z kodem `podatki.korekta_zawieszona_postepowaniem`
    (art. 81b § 1 pkt 1 Ordynacji podatkowej). Dotyczy też korekty zeznania PIT-36L.
    Postepowanie z art. 119g przepuszcza korektę w 14 dniach od doręczenia zawiadomienia z art. 200 § 3
    (art. 81b § 1a); bez daty doręczenia odmawia z kodem `podatki.korekta_119g_bez_doreczenia`.

python -m eliczydlo jpk wyslij-v7k --okres 2026-12 [--srodowisko test|prod] [--tryb-autoryzacji dane_autoryzujace]
    Wysyła wygenerowany plik JPK_V7K do e-bramki JPK_VAT; środowisko i
    tryb autoryzacji jak przy `jpk wyslij` (nietakie środowisko wymaga
    `--potwierdzam-srodowisko`). Operacja NIEODWRACALNA.

python -m eliczydlo srodki-trwale przyjmij ... [--rodzaj srodek_trwaly|wnip] [--data-nabycia YYYY-MM-DD] [--sposob-nabycia S|D|N|W|F|I] [--dokument OT/1/2026]
    Cztery ostatnie opcje to dane wymagane przez JPK_ST (poza
    --dokument, który jest w schemie opcjonalny). Bez nich przyjęcie
    NADAL SIĘ UDA — sprzęt trzeba dać się przyjąć i amortyzować, gdy
    dokument nabycia jest jeszcze w drodze — ale polecenie od razu
    wypisze, czego zabraknie w deklaracji.

python -m eliczydlo srodki-trwale uzupelnij --id 1 --rok-eksportu 2026 [--rodzaj ...] [--data-nabycia ...] [--sposob-nabycia ...] [--dokument ...]
    Uzupełnia te dane dla środka już przyjętego (środki sprzed migracji
    0022 mają je puste). Zmienia wyłącznie podane pola; każda zmiana
    idzie do dziennika ze stanem przed i po. Nie da się tym poleceniem
    ruszyć wartości początkowej, stawki ani daty przyjęcia — na nich
    stoją już zaksięgowane odpisy.

python -m eliczydlo kpir zamknij-rok --rok 2026
    Woła kpir.zamkniecie_roku.zamknij_rok — wymaga uprzedniego zapisania
    remanentu końcowego (patrz niżej) i zamknięcia WSZYSTKICH miesięcy
    roku (kpir zamknij --okres RRRR-MM). Blokuje po fakcie: żadnych dalszych
    zmian w miesiącach tego roku. Zwraca dochód roczny i sumę kontrolną.

python -m eliczydlo kpir remanent-koncowy --rok 2026 --data 2026-12-31 --wartosc 800.00 (--pozycja NAZWA:ILOSC:JM:CENA ... | --spis-pusty, wtedy --wartosc 0) [--dokument ŚCIEŻKA]
    Zapisuje remanent końcowy (spis z natury na 31.12) — wymagany przed
    kpir zamknij-rok i jpk pkpir. Data to 31.12 danego
    roku (§ 20 ust. 1 rozporządzenia DU/2025/1299 — spis na koniec roku podatkowego). Gdy działalność skończyła się albo przekształciła w tym roku, datą jest dzień zakończenia (spis przez `dzialalnosc spis` albo `przeksztalcenie spis`), a remanent na 31.12 jest odmawiany.

python -m eliczydlo podatki pit36l --rok 2026
    Wypisuje (i zapisuje do 20_BIEZACE/2026/deklaracje/2026-pit36l.md)
    dane do ręcznego przepisania w PIT-36L + PIT/B: dochód roczny po
    korekcie remanentowej, składka zdrowotna zapłacona, zaliczki
    zapłacone narastająco, kwota do dopłaty/zwrotu
    (podatki.pit36l_roczny.wylicz + formatuj_wydruk). Program NIE
    wysyła zeznania — wyłącznie liczy i formatuje dane do przepisania.

python -m eliczydlo jpk podglad --okres RRRR-MM | --plik ŚCIEŻKA
    Czytelny podgląd JPK_V7M i JPK_V7K z samego pliku (wygenerowanego za
    okres (V7M albo V7K, według metody z profilu) albo wskazanego przez `--plik`): nagłówek,
    Podmiot1, pola P_ z nazwami,
    sumy kontrolne ewidencji i KONTROLA — rozbieżności pól P_ wobec sum
    kolumn K_ i sum kontrolnych wypisane per pole. NIC nie zapisuje; kod
    wyjścia 1 znaczy „są rozbieżności" (jak `jpk uzgodnij`), odmowa braku
    pliku albo pliku nie-JPK wypisuje BŁĄD.

python -m eliczydlo jpk podglad-upo --okres RRRR-MM | --plik ŚCIEŻKA
    Czytelny podgląd UPO e-Deklaracji: podmiot przyjmujący, numer
    referencyjny, data wpływu, skrót dokumentu i struktury. `--okres`
    bierze UPO ostatniej wysyłki za okres z tabeli `jpk_v7m_wysylka`,
    a gdy tam go nie ma, z `jpk_v7k_wysylka` (podatnik kwartalny)
    (brak jakiegokolwiek UPO to komunikat i kod 1; gdy ostatnia wysyłka UPO nie ma, a wcześniejsza je ma, pokazuje wcześniejsze UPO z uwagą o statusie ostatniej), `--plik` czyta wskazany plik.
    `--okres` domyślnie bierze tylko wysyłkę produkcyjną (`--srodowisko prod`,
    jedyna, która jest złożeniem). UPO z bramki testowej MF wymaga jawnego
    `--srodowisko test` i wtedy ma pierwszy wiersz "Środowisko TEST, bez mocy
    złożenia". `--plik` nie zna środowiska i nie dostaje tego napisu.
```

MK (`DokumentZakupu` = MK) dostaje faktura od dostawcy na metodzie kasowej (`P_16` = 1 w XML z KSeF, art. 21 ust. 1 ustawy o VAT). Zakup nabywcy na metodzie kasowej (art. 86 ust. 10e ustawy o VAT) wchodzi do ewidencji częściami z zapłat w miesiącu zapłaty bez MK, także przy miesięcznym JPK. Wiersz z `rejestr_vat_zakup.kasowa = 1` pomija zwykłe zbieranie wierszy zakupu. Taki wiersz powstaje także przy P_16 = 1 w XML zakupu (metoda kasowa sprzedawcy). Import usług, dostawa z art. 17, WNT i import towarów z prawem do odliczenia na metodzie kasowej nie wchodzą częściami z zapłat: program odmawia takiego zakupu bez zapłaty w kwartale dnia obowiązku. Zapłatę WNT i importu towarów niesie wiersz nabycia (`data_zaplaty`), więc nabycie zapłacone w kwartale nie trafia do ostrzeżenia kasowego, a nabycie bez daty tam trafia. Zakup tego rodzaju zapisany przed tą odmową zostaje bez zmian, a budowa JPK_V7K za jego kwartał podaje numer dokumentu w ostrzeżeniu. Wiersz od dostawcy na metodzie kasowej bez MK, zapisany przed tą regułą, odmawia JPK za swój okres, dopóki nie zostanie naprawiony poleceniem `korekty-vat mk uzupelnij --faktura-zakup NR` (bez numeru polecenie wypisuje takie zakupy). Naprawa zmienia tylko metodę kasową i MK. Gdy okres jest już w złożonym JPK albo w drodze, naprawy poleceniem nie ma: wiersz idzie do JPK jak dotąd, a pozycja do wyjaśnień podaje powód i to, że korektę rozlicza człowiek poza programem.
