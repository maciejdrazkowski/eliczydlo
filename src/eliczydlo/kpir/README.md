# kpir — księga przychodów i rozchodów

## Koszt zakupu i VAT nieodliczony

Koszt zakupu z faktury KSeF w kolumnie KPiR (12–15) to netto plus VAT, którego
program nie odlicza (`rejestr_vat.model.vat_nieodliczony`). Źródło: art. 23 ust. 1
pkt 43 lit. a tiret drugie ustawy o PIT (Dz.U. 2026 poz. 592): podatek naliczony
nie jest kosztem tylko w tej części, w której przysługuje jego odliczenie.
Odliczenie `brak` daje VAT cały w kosztach, `częściowe` (proporcja, np. 50% dla
pojazdu z art. 86a ustawy o VAT) daje resztę po proporcji, `pełne` nic.

Faktura KSeF w PLN wchodzi do kosztu z netto. W innej walucie wchodzi netto w złotych
(`faktura_zakupu.netto_pln`) z kursem NBP z dnia przed wystawieniem (art. 11a ust. 2 PIT).
Brak kursu daje odmowę `kpir.brak_kursu_nbp`.

Środek trwały (flaga `srodek_trwaly`) dzieli się progiem `PROG_SRODKA_TRWALEGO`
(10 000 zł) z art. 22d ust. 1 PIT, liczonym od wartości początkowej (netto plus
VAT nieodliczony, art. 22g ust. 3):

- do progu włącznie koszt wchodzi w miesiącu zakupu, razem z VAT nieodliczonym,
- powyżej progu koszt w KPiR wynosi zero, a koszt liczą odpisy z ewidencji
  środków trwałych; wynik niesie wartość początkową i zdanie o przyjęciu środka.

Zakup spoza KSeF nie ma VAT nieodliczonego w tej regule; jego polski VAT wchodzi
do kosztu tylko przez `vat_obcy_do_kosztow` (odmowa kodem
`kpir.vat_obcy_do_kosztow`, gdy podano inną kwotę).

Korekta zakupu bez flagi środka ma ujemny VAT nieodliczony i zmniejsza koszt
razem z netto. Korekta oznaczona jako środek trwały jest odmawiana przed zapisem.

## Korekta kosztu zakupu z KSeF (art. 22 ust. 7c i 7d ustawy o PIT)

Faktura korygująca z KSeF (`RodzajFaktury` KOR, KOR_ZAL, KOR_ROZ) wchodzi do KPiR
w miesiącu, w którym ją otrzymano: dzień przyjęcia w KSeF, liczony w dniu polskim,
to ten sam okres, który rejestr VAT bierze do prawa do odliczenia. Inny miesiąc
jest odmawiany kodem `kpir.korekta_poza_miesiacem_otrzymania`. Wpis korekty ma rok
miesiąca otrzymania, nie rok jej wystawienia.

Zmniejszenie kosztu nie schodzi poniżej zera: to, czego nie da się odjąć od kosztów
miesiąca (kol. 12, 13 i 16 wpisów już zapisanych w chwili księgowania), idzie do
przychodu w kol. 10 (art. 22 ust. 7d). Część, którą koszty miesiąca pokrywają, odejmuje się
od kolumny kosztu wybranej przy księgowaniu korekty. Późniejszy zakup w tym
miesiącu nie przelicza już zapisanej korekty: dochód wychodzi taki sam, zmienia się
tylko podział między kol. 10 a kol. 12 do 16.

## Reguły księgowania zakupu (`kpir reguly-zakupu`)

Reguła na sprzedawcę (NIP): kolumna KPiR, prawo do odliczenia VAT i flaga środka.
Reguła tylko PODPOWIADA przy księgowaniu, nie księguje sama: wpis KPiR i rejestr
VAT powstają wyłącznie z decyzji użytkownika.

Propozycja zapisania reguły pojawia się po N jednakowych decyzjach dla tego
samego NIP. N to `[kpir] prog_reguly_zakupu` w `config.toml`, bez wartości
domyślnej: brak klucza wyłącza propozycje. Odrzucenie propozycji dotyczy decyzji,
nie sprzedawcy.

## Reprezentacja (art. 23 ust. 1 pkt 23 ustawy o PIT)

Zakup, który człowiek oznaczy jako reprezentację (`kpir reprezentacja --faktura-id N`,
przycisk w oknie i w szczegółach faktury zakupu), nie wchodzi do kosztu: kolumny 12
do 15 zostają zerowe razem z VAT nieodliczonym. Program nie rozpoznaje reprezentacji
sam, bo rodzaju wydatku nie zna z dokumentu.

Oznaczenie działa tylko przed zaksięgowaniem faktury. Po zaksięgowaniu odmowa kodem
`kpir.faktura_zakupu_juz_zaksiegowana`, bo wpis KPiR nie ma przeksięgowania. Cofnięcie
przed zaksięgowaniem: `kpir reprezentacja --faktura-id N --cofnij`.

## Termin zapisu przychodów (§ 11 ust. 2 i § 14 rozporządzenia o KPiR)

Przychód za miesiąc zapisany po 20. dniu następnego miesiąca dostaje ostrzeżenie
(`OSTRZEŻENIE` w `kpir zaksieguj przychod`). Wpis zostaje, bo program nie blokuje
zapisu. Termin przypadający na sobotę, niedzielę albo święto przechodzi na dzień
roboczy (art. 12 § 5 Ordynacji podatkowej): za 11.2026 to 21.12.2026, bo 20.12.2026
to niedziela.

Ta sama reguła działa przy wystawieniu faktury (`faktury wystaw`): wpis przychodu dostaje
ostrzeżenie, gdy dzień zapisu jest po terminie. CLI wypisuje je jako `OSTRZEŻENIE`. Okno
i strona wystawiania faktur tego zdania jeszcze nie pokazują.

## Korekta kosztu o VAT po utracie zwolnienia (art. 113 ust. 5 VAT, objaśnienie 15)

`kpir korekta-vat --rok R`, przycisk w oknie KPiR i na stronie KPiR, zmniejsza koszty o VAT zakupów sprzed utraty
zwolnienia, które właściciel ustalił do odliczenia w miesiącu utraty (art. 91 ust. 7d
ustawy o VAT). Ten VAT był kosztem, bo w okresie zwolnienia nie było czego odliczać.

Wpis dowodu wewnętrznego idzie do miesiąca PO miesiącu utraty, bo objaśnienie każe
skorygować koszty po zakończeniu miesiąca. Koszty tego miesiąca zmniejszają się
najwyżej do zera. Nadwyżka idzie do przychodu w kol. 10, tak jak przy korekcie kosztu
(art. 22 ust. 7d PIT). Drugi wpis za ten sam miesiąc odmawia kodem
`kpir.korekta_vat_juz_zaksiegowana`. Wyzwalacz to `uslugi.zwolnienie_vat
.korekta_kosztow_vat`, który liczy te same zbiory co P_48 miesiąca utraty.

## Wynagrodzenie w naturze (`kpir natura`)

Wynagrodzenie w naturze jest częścią kolumny 14 wpisu z listy płac. Jeśli jego koszt
jest też wykazany w innej kolumnie (np. zakup towarów w kolumnie 12), kwotę trzeba
odjąć od wydatków: objaśnienie 22 pkt 2 lit. b DU/2025/1299. Program zapisuje ją przy
wpisie przez `kpir.model.ustaw_wynagrodzenie_natura` (tabela `wynagrodzenie_natura`).
Kwota musi być dodatnia i nie większa od kolumny 14 wpisu. Wpis w zamkniętym miesiącu
jest odmawiany. Ta sama kwota pomniejsza koszty miesiąca, koszty roku, dochód
roczny i P_3 w JPK_PKPiR, a pieczęć zamkniętego roku ją obejmuje.

Program nie wykrywa, czy świadczenie w naturze jest na liście płac: kwotę podaje
użytkownik przy wpisie.

## Różnice kursowe (art. 24c PIT, `kpir/roznice_kursowe.py`)

Przypisanie pozycji wyciągu do faktury w walucie obcej (`bank rozstrzygnij`, okno, strona)
liczy różnicę między częścią netto faktury po kursie NBP z dnia powstania a tą samą częścią
po kursie dnia zapłaty albo wpływu. Różnica wchodzi do KPiR w miesiącu zapłaty jako dowód
wewnętrzny (`kpir.model.zaksieguj_roznice_kursowa`): dodatnia przychodu do kol. 10, ujemna
(koszt) do kol. 15. Wiersz `roznica_kursowa` (migracja 0133) wiąże pozycję z wpisem.

Faktura w złotych nie ma różnicy i nic się nie zmienia. Zapłata przed wystawieniem faktury,
kurs bez którego nie da się policzyć różnicy, zapłata częściowa i druga pozycja tej samej
faktury są odmawiane przed zapisem. Automat `bank dopasuj` różnic nie liczy.

## Spółka cywilna (`forma_prawna = "sp_cywilna"`, art. 24a i art. 8 ust. 1 ustawy o PIT)

Spółka cywilna prowadzi KPiR jak JDG. Wpisy, remanenty, zamknięcia, eksport i JPK_PKPiR
idą tą samą drogą, a JPK_PKPiR idzie pod NIP-em spółki (`Podmiot1/OsobaNiefizyczna`).
Podatku dochodowego spółka nie płaci. Dochód dzielą wspólnicy według udziałów, a PIT
rozlicza każdy z nich. PIT-36L, PIT-37, straty i zaliczki właściciela odmawiają spółce
kodem `konfiguracja.forma_prawna_bez_pit_spolki`.

Wspólników i udziały wpisuje człowiek: `spolka wspolnik dodaj --nazwa N --udzial 1/2 --forma liniowy`
(udział jako ułamek, suma wszystkich musi dać 1). `spolka zaliczki policz --miesiac RRRR-MM`
liczy zaliczkę każdego wspólnika: dochód narastająco z KPiR, udział, 19 % narastająco,
minus zaliczki zapisane wcześniej w roku. Zaliczka jest zapisana, więc drugi zapis za ten
sam miesiąc odmawia. Wspólnik na skali odmawia: jego zaliczka łączy dochód ze spółki z
innymi dochodami, a program ich nie zna.

Zaliczka liniowa nie odlicza składki zdrowotnej wspólnika, bo program nie prowadzi składek
wspólników. Wspólnik płacący zdrowotną dostaje zaliczkę wyższą o 19 % tej składki.

Okno i strona: ekran „Wspólnicy spółki cywilnej” (okno w grupie Kartoteki, strona `/wspolnicy-spolki`)
widzi tylko spółka cywilna. Pokazuje wspólników, dopisuje ich i liczy zaliczki za miesiąc przez te same
funkcje co CLI (`klienci.polecenia.wspolnicy_spolki`, `dodaj_wspolnika_spolki`, `policz_zaliczki_wspolnikow`,
`zaliczki_wspolnikow`). Ekrany PIT-u osoby fizycznej (`formy=TYLKO_JDG` w `gui/okno_glowne._GRUPY`, tor
`TOR_JDG` w `web/ekrany_gui.py`) nie powstają przy spółce cywilnej, a przy odmowie PIT w usłudze
taka sama odmowa wskazuje drogę do wspólników.

Płatności miesiąca spółki (krok 6, `uslugi.rozliczenie.platnosci_miesiaca`, i `uslugi.podatki.dane_platnosci`)
nioszą VAT spółki z jej NIP-em i mikrorachunkiem. PIT-36L i składka zdrowotna wspólników nie są pozycjami
spółki. Zaliczki wspólników to zdania w informacjach, bez kodu QR i bez sumy; przed `spolka zaliczki policz`
mówią, że zaliczki nie są policzone, a nie podają zera.

DRA płatnika spółki (gdy zatrudnia) idzie jak w spółce z o.o.: płatnikiem jest spółka, nazwa skrócona z
`[zus] nazwa_skrocona_platnika` w II.p6, a II.p3 oraz p7 do p9 (osoba fizyczna) są puste. Składek wspólników w pliku
nie ma. DRA właściciela (`zus.dra_kedu`) odmawia spółce kodem `konfiguracja.forma_prawna_bez_pit_spolki`, bo
składek za siebie spółka nie płaci.

## Samochód osobowy w użytku mieszanym

Limit 75% kosztów używania samochodu osobowego w użytku mieszanym (art. 23 ust. 1
pkt 46a ustawy o PIT: 25% wydatków wyłączone, gdy samochód służy też do celów
niezwiązanych z działalnością) jest po stronie użytkownika: program go nie modeluje,
a do kosztu w 100% wchodzi także połowa VAT z art. 86a.
