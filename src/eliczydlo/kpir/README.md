# kpir — księga przychodów i rozchodów

## Koszt zakupu i VAT nieodliczony

Koszt zakupu z faktury KSeF w kolumnie KPiR (12–15) to netto plus VAT, którego
program nie odlicza (`rejestr_vat.model.vat_nieodliczony`). Źródło: art. 23 ust. 1
pkt 43 lit. a tiret drugie ustawy o PIT (Dz.U. 2026 poz. 592): podatek naliczony
nie jest kosztem tylko w tej części, w której przysługuje jego odliczenie.
Odliczenie `brak` daje VAT cały w kosztach, `częściowe` (proporcja, np. 50% dla
pojazdu z art. 86a ustawy o VAT) daje resztę po proporcji, `pełne` nic.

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

## Zakończenie działalności (`dzialalnosc`)

Data zakończenia to `data_zakonczenia` w `[dzialalnosc]` configu. Program jej nie zapisuje sam:
`python -m eliczydlo dzialalnosc zakonczenie --data RRRR-MM-DD` zostawia ślad w dzienniku zdarzeń
i wypisuje blok do wklejenia (`data_zakonczenia = RRRR-MM-DD`, bez cudzysłowu, bo to data TOML).
Druga data przy ustawionej już dacie to odmowa.

Skutki w KPiR:

- Wpis KPiR z datą po dniu zakończenia nie powstaje. Odmowa ma kod `kpir.po_zakonczeniu`.
  Bramka `uslugi.kpir.wymagaj_przed_zakonczeniem` stoi przed każdym zapisem wpisu: przychód,
  zakup z faktury (data wystawienia), korekta, remanent początkowy, wynagrodzenia i składki z list
  płac oraz składki z DRA. Dzień zakończenia sam jest dopuszczalny.
- Spis z natury na dzień zakończenia nie jest wpisem KPiR, więc bramka go nie dotyczy. Zapisuje się
  w tabeli remanentów: `python -m eliczydlo dzialalnosc spis --pozycja NAZWA:ILOSC:JM:CENA:STAWKA_VAT`
  (stawka 23, 8, 5, 0 albo zw; każda pozycja ją niesie, art. 14 ust. 5 ustawy o VAT). Spis bez
  towarów wymaga jawnego `--spis-pusty`. Wartość spisu to suma pozycji. Gdy działalność kończy się
  31.12, spis tego dnia to spis zakończenia, czyli wymaga stawek.
- `python -m eliczydlo dzialalnosc wykaz` wypisuje wykaz składników majątku na dzień zakończenia
  (art. 24 ust. 3a ustawy o PIT) jako CSV z nagłówkiem. Czysty odczyt.

Okno (Remanenty, sekcja „Zakończenie działalności”) i strona (Remanenty) wołają te same funkcje
`uslugi.zakonczenie` co CLI. Zmiany daty w configu robi człowiek.

## Samochód osobowy w użytku mieszanym

Limit 75% kosztów używania samochodu osobowego w użytku mieszanym (art. 23 ust. 1
pkt 46a ustawy o PIT: 25% wydatków wyłączone, gdy samochód służy też do celów
niezwiązanych z działalnością) jest po stronie użytkownika: program go nie modeluje,
a do kosztu w 100% wchodzi także połowa VAT z art. 86a.
