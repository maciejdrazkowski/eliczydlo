# kpir — księga przychodów i rozchodów

## Koszt zakupu i VAT nieodliczony

Koszt zakupu z faktury KSeF w kolumnie KPiR (12–15) to netto plus VAT, którego
program nie odlicza (`rejestr_vat.model.vat_nieodliczony`). Źródło: art. 23 ust. 1
pkt 43 lit. a tiret drugie ustawy o PIT (Dz.U. 2026 poz. 592): podatek naliczony
nie jest kosztem tylko w tej części, w której przysługuje jego odliczenie.
Odliczenie `brak` daje VAT cały w kosztach, `częściowe` (proporcja, np. 50% dla
pojazdu z art. 86a ustawy o VAT) daje resztę po proporcji, `pełne` nic.

Gdy użytkownik nie podał prawa, zakup KSeF dostaje je z dnia wpływu
(`uslugi.zwolnienie_vat.prawo_domyslne_zakupu`): czynny podatnik `pełne`; zwolniony, niezarejestrowany
i utrata zwolnienia przed dniem utraty `brak`, więc cały VAT idzie do kosztu. Zakup
z dnia utraty i późniejszy dostaje `pełne`. Nieustalony status to odmowa. Jawny
wybór zostaje bez zmian.

Faktura KSeF w PLN wchodzi do kosztu z netto. W innej walucie wchodzi netto w złotych
(`faktura_zakupu.netto_pln`) z kursem NBP z dnia przed wystawieniem (art. 11a ust. 2 PIT).
Brak kursu daje odmowę `kpir.brak_kursu_nbp`, która podaje polecenie uzupełnienia
(`kurs uzupelnij --faktura ID --z-nbp` albo `--kurs K --tabela T`).

Zwykła faktura zakupu (KSeF i spoza KSeF) wchodzi do KPiR w roku wystawienia, w miesiącu
wystawienia albo późniejszym: koszt uproszczony potrąca się w roku poniesienia (art. 22 ust. 4
PIT). Inny rok odmawia `kpir.rok_inny_niz_wystawienia`, miesiąc przed wystawieniem
`kpir.miesiac_przed_wystawieniem`. Miesiąc wpisu wybiera człowiek; domyślnie to miesiąc wystawienia.

Program obsługuje tylko metodę uproszczoną KPiR. Ustawa dopuszcza też metodę memoriałową (art. 22 ust. 6 PIT,
pod warunkiem stałości w każdym roku), której program nie prowadzi. W metodzie uproszczonej dzień poniesienia
kosztu to dzień wystawienia faktury (art. 22 ust. 6b PIT), a koszt potrąca się w roku, w którym
go poniesiono (ust. 4). Program przyjmuje wpis w późniejszym miesiącu tego samego roku bez odmowy.
Taki wpis przesuwa koszt w miesiącu, więc zmienia zaliczki miesięczne, a nie roczny koszt.
Odmowa takich wpisów zmieniłaby działające wpisy, więc program ich nie odmawia.

Korekta zakupu ma swój miesiąc (ust. 7c, patrz wyżej).

Środek trwały (flaga `srodek_trwaly`) dzieli się progiem `PROG_SRODKA_TRWALEGO`
(10 000 zł) z art. 22d ust. 1 PIT, liczonym od wartości początkowej (netto plus
VAT nieodliczony, art. 22g ust. 3):

- do progu włącznie koszt wchodzi w miesiącu zakupu, razem z VAT nieodliczonym,
- powyżej progu koszt w KPiR wynosi zero, a koszt liczą odpisy z ewidencji
  środków trwałych; wynik niesie wartość początkową i zdanie o przyjęciu środka.

Zakup spoza KSeF bez importu VAT nie ma VAT nieodliczonego; zapis z takim VAT
odmawia kodem `kpir.brak_importu_vat`. Jego polski VAT wchodzi do kosztu tylko, gdy przy dodawaniu faktury wybrano
`vat_obcy_do_kosztow`; ten wybór jest wymagany, gdy na fakturze jest kwota VAT.

Korekta zakupu bez flagi środka ma ujemny VAT nieodliczony i zmniejsza koszt
razem z netto. Korekta oznaczona jako środek trwały jest odmawiana przed zapisem.

## Korekta kosztu zakupu z KSeF (art. 22 ust. 7c i 7d ustawy o PIT)

Faktura korygująca z KSeF (`RodzajFaktury` KOR, KOR_ZAL, KOR_ROZ) wymaga przyczyny korekty, którą
wybiera człowiek: `--przyczyna-korekty` w CLI, pole w oknie i na stronie. Bez niej odmowa kodem
`kpir.korekta_bez_przyczyny`; program nie zgaduje przyczyny. Przyczyna `pozostale` wchodzi w miesiąc
otrzymania, a `blad_rachunkowy` w miesiąc kosztu faktury pierwotnej (art. 22 ust. 7c ustawy o PIT tego
nie obejmuje). Zwykła faktura z przyczyną jest odmawiana kodem `kpir.przyczyna_bez_korekty`.

- `pozostale`: korekta wchodzi do KPiR w miesiącu, w którym ją otrzymano. Dzień nadania numeru KSeF,
  liczony w dniu polskim, to ten sam okres, który rejestr VAT bierze do prawa do odliczenia (art. 106na
  ust. 3 ustawy o VAT). Inny miesiąc jest odmawiany kodem `kpir.korekta_poza_miesiacem_otrzymania`.
  Wpis korekty ma rok miesiąca otrzymania, nie rok jej wystawienia. Gdy korektę otrzymano po zakończeniu działalności,
  wchodzi ona do ostatniego miesiąca działalności (art. 22 ust. 7f ustawy o PIT), a inny miesiąc jest odmawiany.
- `blad_rachunkowy`: błąd rachunkowy albo oczywista omyłka, w obu kierunkach (korekta zmniejsza albo zwiększa koszt). Program czyta numer KSeF faktury korygowanej
  z XML korekty i miesiąc z wpisu KPiR tej faktury. Inny miesiąc jest odmawiany kodem
  `kpir.korekta_bledu_poza_miesiacem_pierwotnym`. Rejestr VAT zostaje przy dniu otrzymania, bo to odrębny podatek.
  Gdy miesiąc kosztu pierwotnego jest zamknięty, program go nie zmienia: korekta wchodzi w miesiąc otrzymania
  z kosztem zero, a inny podany miesiąc odmawia kodem `kpir.korekta_bledu_pierwotny_zamkniety`, który wskazuje miesiąc
  otrzymania. Zmiana kosztu trafia do tabeli `poprawa_kosztu_zakupu` (migracja 0473), przypisanej do miesiąca pierwotnego.
  Ta kwota wchodzi do kosztów miesiąca pierwotnego w zaliczkach narastająco i do dochodu roku pierwotnego, dokładnie raz.
  Opis wpisu dostaje krótki ogon (miesiąc i kwota do poprawy w PIT), a wynik pełne zdanie; przy złożonym zeznaniu za rok
  pierwotny mówi, że potrzebna jest korekta zeznania. Korekta zakupu z limitem samochodu (pkt 46, 46a, 47) bierze rodzaj
  limitu z wpisu faktury pierwotnej (`kpir_wpis.samochod_rodzaj`) i stosuje ten sam ułamek na jej miesiąc. Wpis bez
  zapisanego rodzaju to odmowa `kpir.samochod_pierwotnej_nie_zapisany`; z wyborem podanym przy korekcie koszt liczy się na
  miesiąc pierwotny. Korekta raty leasingu (pkt 47a) przy pierwotnej z rodzajem `leasing` wymaga danych leasingu podanych
  przy korekcie (`--leasing-wartosc-samochodu`, `--leasing-kategoria`, `--leasing-czesc-objeta-limitem`, bez nich odmowa
  `kpir.korekta_leasing_bez_danych`); ułamek liczy się na miesiąc pierwotny, a korekta zmniejszająca koszt dostaje go ze znakiem
  minus. Przy podstawie pojazd_86a bez rodzaju obowiązuje ta sama odmowa co przy zakupie (zob. „Koszt zakupu
  i VAT nieodliczony”). Opis wpisu nie przekracza 256 znaków (`MAKS_OPIS_KPIR`, limit pola K_6); gdy same dopiski się nie mieszczą,
  odmowa kodem `kpir.opis_za_dlugi` przed zapisem. Korekta błędu
  nie daje przychodu z art. 22 ust. 7d. Gdy zamknięte są oba miesiące, odmowa kodem `kpir.korekta_bledu_oba_zamkniete` mówi, że korekty nie da się zapisać, i nie wskazuje żadnego zamkniętego miesiąca.

### Oryginał korekty zmniejszającej

Korekta z kwotą ujemną potrzebuje oryginału, który XML wskazuje w `DaneFaKorygowanej` (inaczej
`kpir.korekta_bez_oryginalu`):

- oryginał w programie musi być ujęty w KPiR z niezerowym kosztem (`kpir.korekta_oryginalu_bez_kosztu`; środek
  trwały powyżej progu idzie odpisami), a faktury z różnych miesięcy to `kpir.korekta_kilka_okresow`;
- oryginał pominięty albo będący reprezentacją nie był kosztem: korekta zmienia tylko VAT w rejestrze, bez
  wpisu KPiR;
- oryginał spoza programu (spoza KSeF albo ujęty przed programem) wymaga potwierdzenia
  `--oryginal-spoza-programu` (`kpir.korekta_oryginal_spoza_programu`). Przy błędzie rachunkowym `--miesiac` to
  miesiąc pierwotnego kosztu, który podaje człowiek.

Korekta zwiększająca bez błędu rachunkowego wchodzi w miesiąc otrzymania. Program sprawdza tylko, czy jej oryginał
nie jest pominięty ani reprezentacją (`kpir.korekta_zwieksza_oryginal_nie_kosztem`). Korekta zwiększająca z błędem
rachunkowym idzie w miesiąc kosztu pierwotnego tak jak zmniejszająca: poprawa do PIT, gdy ten miesiąc jest zamknięty.

Zmniejszenie kosztu z art. 22 ust. 7c (przyczyna `pozostale`) nie schodzi poniżej zera: to, czego nie da się odjąć od kosztów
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
nie sprzedawcy. Jedna propozycja na NIP: gdy sprzedawca ma dwie decyzje powyżej progu,
wygrywa częstsza, a remis nie daje propozycji. Odrzucenie zdejmuje tę jedną; druga
staje się propozycją dopiero wtedy.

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

Ręczny przychód bez faktury (`kpir zaksieguj przychod --opis --kwota --data --rok --miesiac --dowod`; `--dowod` jest wymagany, a `--nip` i `--nazwa` są opcjonalne) to ta sama usługa co okno i strona. Okno i strona wymagają numeru dowodu i nie podpowiadają żadnej wartości. Numer dowodu trafia do kolumny 4 KPiR i do pliku JPK_PKPIR. Przychód z faktury sprzedaży tym poleceniem się nie księguje: faktura bez wpisu KPiR dostaje radę `python -m eliczydlo faktury dokoncz-ksiegowanie --faktura N`, które wiąże wpis z fakturą.

Ta sama reguła działa przy wystawieniu faktury (`faktury wystaw`): wpis przychodu dostaje
ostrzeżenie, gdy dzień zapisu jest po terminie. CLI wypisuje je jako `OSTRZEŻENIE`. Okno
i strona wystawiania faktur pokazują je po wystawieniu: okno w osobnym oknie dialogowym, strona w podsumowaniu zadania.

## Korekta kosztu o VAT po utracie zwolnienia (art. 113 ust. 5 VAT, objaśnienie 15)

`kpir korekta-vat --rok R`, przycisk w oknie KPiR i na stronie KPiR, zmniejsza koszty o VAT zakupów sprzed utraty
zwolnienia, które właściciel ustalił do odliczenia w miesiącu utraty (art. 91 ust. 7d
ustawy o VAT). Ten VAT był kosztem, bo w okresie zwolnienia nie było czego odliczać.

Wpis dowodu wewnętrznego idzie do miesiąca PO miesiącu utraty, bo objaśnienie każe
skorygować koszty po zakończeniu miesiąca. Koszty tego miesiąca zmniejszają się
najwyżej do zera. Nadwyżka idzie do przychodu w kol. 10, tak jak przy korekcie kosztu
(art. 22 ust. 7d PIT). Drugi wpis za ten sam rok utraty odmawia kodem
`kpir.korekta_vat_juz_zaksiegowana` z Lp. istniejącego wpisu, nawet gdy utrata przesunęła się na inny miesiąc. Wyzwalacz to `uslugi.zwolnienie_vat
.korekta_kosztow_vat`, który liczy te same zbiory co P_48 miesiąca utraty.

## Wynagrodzenie w naturze (`kpir natura`)

Wynagrodzenie w naturze jest częścią kolumny 14 wpisu z listy płac. Jeśli jego koszt
jest też wykazany w innej kolumnie (np. zakup towarów w kolumnie 12), kwotę trzeba
odjąć od wydatków: objaśnienie 22 pkt 2 lit. b DU/2025/1299. Program zapisuje ją przy
wpisie przez `kpir.model.ustaw_wynagrodzenie_natura` (tabela `wynagrodzenie_natura`).
Kwota nie może być ujemna ani większa od kolumny 14 wpisu. Kwota 0 zdejmuje wynagrodzenie
w naturze z wpisu i tak cofa się pomyłkę. Wpis w zamkniętym miesiącu jest odmawiany. Ta sama kwota pomniejsza koszty miesiąca, koszty roku, dochód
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
  Bramka `uslugi.kpir.wymagaj_przed_zakonczeniem` stoi przed zapisem wpisu: przychód,
  zakup z faktury (data wystawienia), korekta, remanent początkowy, wynagrodzenia i składki z list
  płac, składki z DRA oraz różnica kursowa z przypisania płatności (data zapłaty, art. 24c PIT). Wyjątek: korekta zakupu
  z KSeF otrzymana po zakończeniu nie przechodzi przez bramkę, wchodzi do ostatniego miesiąca (patrz wyżej).
  Dzień zakończenia sam jest dopuszczalny.
- Spis z natury na dzień zakończenia nie jest wpisem KPiR, więc bramka go nie dotyczy. Zapisuje się
  w tabeli remanentów: `python -m eliczydlo dzialalnosc spis --pozycja NAZWA:ILOSC:JM:CENA:STAWKA_VAT:ZBIOR`.
  Każda pozycja niesie zbiór: `remanent` (składnik remanentu KPiR, § 20 rozporządzenia DU/2025/1299,
  bez stawki, `-`), `spis_vat` (tylko spis VAT, np. wyposażenie, art. 14 ust. 5 ustawy o VAT) albo `oba`.
  Stawka 23, 8, 5, 0 albo zw jest wtedy i tylko wtedy, gdy zbiór to `spis_vat` albo `oba`. Spis bez
  towarów wymaga jawnego `--spis-pusty`. Wartość remanentu to suma składników ze zbiorem `remanent`
  albo `oba`; podatek od spisu (P_33) to VAT ze wszystkich pozycji ze stawką. Gdy działalność kończy się
  31.12, spis tego dnia to spis zakończenia.
- `python -m eliczydlo dzialalnosc wykaz` wypisuje wykaz składników majątku na dzień zakończenia
  (art. 24 ust. 3a ustawy o PIT) jako CSV z nagłówkiem. Czysty odczyt. Dla JDG i spółki cywilnej; spółka podaje środki wypłacone wspólnikom: `--wyplacone-wspolnikom KWOTA` (0,00, gdy nic nie wypłacono). Składnik bez daty
  nabycia odmawia całego wykazu (`kpir.wykaz_brak_daty_nabycia`), bo data przyjęcia nie jest datą nabycia.
  Wydatki na nabycie to osobna dana (`srodki-trwale uzupelnij --wydatki-nabycia`, 0 dla darowizny), nie wartość
  początkowa; składnik bez nich odmawia wykazu (`kpir.wykaz_brak_wydatkow_nabycia`).

## Przekształcenie JDG w spółkę (`przeksztalcenie`)

Data wpisu do KRS zapisuje się w tabeli `przeksztalcenie` (migracja 0199) przez
`python -m eliczydlo przeksztalcenie zapisz --data RRRR-MM-DD`; druga data to odmowa. Datę wpisu zapisuje się
osobno w każdej bazie, której dotyczy: w bazie JDG i w bazie spółki (każda ma własny wiersz, więc jeden wpis
nie przechodzi do drugiej). Rodzaj ksiąg bazy wybiera skutki:

- W bazie JDG ostatni dzień KPiR to dzień przed wpisem. Bramka `uslugi.kpir.wymagaj_przed_zakonczeniem`
  odmawia wpisu z datą po tym dniu (kod `kpir.po_zakonczeniu`), a dzień wpisu sam jest już zamknięty.
- Wykaz składników majątku (`przeksztalcenie wykaz`, art. 24 ust. 3f ustawy o PIT) i spis z natury
  (`przeksztalcenie spis --pozycja ...`, stawka VAT każdej pozycji) liczą się na dzień wpisu tą samą
  funkcją co spis przy zakończeniu (`uslugi.zakonczenie.zapisz_spis_na_dzien`). Spis wymaga remanentu
  początkowego roku wpisu.
- W bazie spółki termin otwarcia ksiąg to 15 dni od wpisu (art. 12 ust. 1 pkt 3 ustawy o rachunkowości);
  pozycja w skrzynce znika, gdy okres obrotowy obejmuje dzień wpisu.
- Stawka CIT w roku wpisu i w roku następnym to 19 % (art. 19 ust. 1a pkt 2 ustawy o CIT), bez
  potwierdzenia człowieka. Od kolejnego roku 9 % wraca tylko po potwierdzeniu warunków.
- Sukcesja praw i obowiązków (art. 93a § 4 Ordynacji podatkowej) i tytuł wspólnika to komunikat;
  program nie przenosi zobowiązań i nie ustala tytułu ubezpieczenia.

Okno, strona i CLI zapisują wpis tą samą usługą (`uslugi.przeksztalcenie.zapisz`); okno i strona wołają ją przez
`klienci.polecenia.zapisz_przeksztalcenia`. W bazie
JDG sekcja jest na ekranie Remanenty, razem z wykazem i spisem; w bazie spółki na Skrzynce pracy, w sekcji
„Przekształcenie w spółkę”. Druga data to odmowa w każdym kliencie.

Błędną datę poprawia `python -m eliczydlo przeksztalcenie korekta --data RRRR-MM-DD --potwierdz "KORYGUJ WPIS PRZEKSZTAŁCENIA"`.
Ta sama usługa stoi za oknem (przycisk „Popraw datę wpisu…”) i stroną (formularz pod wpisem). Korekta sprawdza nową
datę jak zapis (przyszłość, start działalności, wpisy KPiR) i odmawia, gdy na dotychczasowej dacie jest zapisany
spis z natury, bo remanent końcowy się nie przesuwa. Poprzednia data zostaje w dzienniku zdarzeń razem z nową.

- Podatek od spisu z natury (art. 14 ust. 5 ustawy o VAT) wchodzi do P_33 deklaracji za miesiąc (JPK_V7M)
  albo kwartał (JPK_V7K) dnia zakończenia. Kwartalna deklaracja sumuje P_33 z trzech miesięcy.
- Skrzynka pokazuje wyrejestrowanie z VAT bez daty (ustawa nie podaje terminu): VAT-Z do 2026, od 2027
  wniosek o wykreślenie z CEIDG zamiast VAT-Z. Znika po odnotowaniu złożenia (`zlozenia dodaj`).
- PIT-4R za rok zaprzestania płatnika ma termin w dniu zaprzestania (art. 38 ust. 1b ustawy o PIT),
  bez zwykłego terminu 31 stycznia następnego roku.

Okno (Remanenty, sekcja „Zakończenie działalności”) i strona (Remanenty) wołają te same funkcje
`uslugi.zakonczenie` co CLI. Zmiany daty w configu robi człowiek.
## Różnice kursowe (art. 24c PIT, `kpir/roznice_kursowe.py`)

Przypisanie pozycji wyciągu do faktury w walucie obcej (`bank rozstrzygnij`, okno, strona) liczy różnicę między częścią netto faktury po kursie NBP z dnia powstania a tą samą częścią po kursie dnia zapłaty albo wpływu. Część w złotych liczy się z proporcji do brutto pokrytego łącznie (`_czesc_netto_i_roznica`), nie z zapisanych wierszy, więc zmiana podstawy kosztu między zapłatami nie przenosi starych kwot.

Data wpisu KPiR wybierana jest w jednym miejscu (`kpir.roznice_kursowe._data_wpisu`): dla sprzedaży to dzień wpływu, dla zakupu dzień powstania kosztu, czyli wystawienia faktury, gdy zapłata była wcześniej (art. 24c ust. 7 i art. 22 ust. 6b PIT). Kurs zawsze z dnia zapłaty. Wpis dowodu wewnętrznego (`kpir.model.zaksieguj_roznice_kursowa`): dodatnia przychodu do kol. 10, ujemna (koszt) do kol. 15. Wiersz `roznica_kursowa` (migracje 0133, 0280, 0492) wiąże pozycję z wpisem.

Zapłata za środek trwały przed jego przyjęciem do używania nie idzie do KPiR. Różnica dolicza się do wartości początkowej środka (art. 22g ust. 5 PIT, `kpir.srodki_trwale.koryguj_wartosc_o_roznice_kursowa`), a wiersz zapisuje kwotę i id środka (`korekta_srodka`, `korekta_srodka_id`). Cofnięcie, poprawka i wycofanie dostawy zdejmują tę zapisaną kwotę. Środek z odpisami albo z wartością różną od faktury zostaje do ręcznej korekty.

Faktura w złotych nie ma różnicy i nic się nie zmienia, a kwota w walucie faktury przy niej jest odmową. Odmowy (nic nie zostaje zapisane): zaliczka KSeF (ZAL i KOR_ZAL) oraz sprzedaży z serią ZAL w walucie obcej (`bank.roznica_zaliczka`), faktura KSeF z VAT bez wpisu w rejestrze VAT zakupu (`bank.roznica_brak_rejestru_vat`), wpływ przed dniem przychodu sprzedaży (przy usłudze okresowej koniec okresu), kurs bez którego nie da się policzyć różnicy, zapłata większa niż to, co zostało z faktury w walucie (`bank.roznica_kwota_waluty_poza_zakresem`). Zapłata z rachunku w złotych wymaga kwoty w walucie faktury (`kwota_waluty`); różnica liczy się z tej części (netto i netto_pln w tej samej proporcji), a bez kwoty program odmawia. Zapłata z rachunku w walucie faktury też może pokrywać część faktury; brakująca prowizja zostaje niezapłaconą resztą.

VAT obcy wybrany do kosztów (`vat_obcy_do_kosztow`) wchodzi do kwoty netto zakupu, a dla faktury KSeF część VAT nieodliczonego wg rejestru VAT. Import usług (odwrotne obciążenie) do tej kwoty nie wchodzi.
Zakup, którego koszt nie wchodzi do KPiR (reprezentacja, faktura pominięta w księgach), nie ma różnicy:
przypisanie i wiersz `roznica_kursowa` się zapisują, wpisu KPiR nie ma. Zakup będący środkiem trwałym odmawia
z `bank.roznica_srodek_trwaly` przy zapłacie do dnia jego przyjęcia do używania: różnica naliczona do tego dnia koryguje cenę
nabycia (art. 22g ust. 5 ustawy o PIT), a tej korekty program nie robi. Późniejsza zapłata idzie do kol. 10 albo 15 zależnie od znaku różnicy, jak przy każdym zakupie.

Kolejne zapłaty z rachunku w złotych tej samej faktury liczą się tak samo, każda we własnym
wierszu, dopóki ich kwoty nie dojdą do brutto; większa kwota niż to, co zostało, jest odmową.
Część netto po kursie NBP to różnica między częścią pokrytą łącznie a tym, co już zaksięgowano,
więc po pełnym pokryciu suma części równa się netto_pln co do grosza. Zapłata, której różnica
wyszła zero, nie daje wpisu w KPiR, ale wiersz zostaje, bo zajmuje część faktury.

Automat `bank dopasuj` w KPiR nie przypisuje sam faktury w walucie obcej: zostawia ją jako niepewną, do
`bank rozstrzygnij` z kursem. Pary zapisane wcześniej przez automat bez różnicy pokazuje `bank roznica-kursowa pary`,
a domyka je `bank roznica-kursowa uzupelnij` (także okno i strona). Przypisanie kolejnej zapłaty tej faktury, gdy inna pozycja tej faktury nie ma
wiersza, jest odmową (`bank.roznica_inna_pozycja_bez_wiersza`). Tak samo przy parze sprzed tej zmiany,
której różnica wyszła zero.

## Zapłata z rachunku walutowego, cofnięcie i ostrzeżenia (art. 24c ust. 4 PIT)

Kurs przy zapłacie z rachunku w walucie faktury to kurs NBP z ostatniego dnia roboczego przed dniem zapłaty. Program bierze go z tabeli NBP (`kursy/nbp.py`). Podany kurs (`bank rozstrzygnij --kurs`) musi być równy tabeli, inaczej przypisanie odmawia. Brak tabeli też jest odmową: program nie zgaduje kursu.

`bank cofnij-przypisanie --pozycja N` (okno i strona wołają tę samą usługę) zdejmuje przypisanie, przydziały rozdzielonej wpłaty i różnicę kursową. Wpis KPiR tej różnicy zostaje skorygowany stornem w miesiącu zapłaty: ta sama kolumna (10 albo 15) dostaje kwotę ujemną, więc jej suma wraca do stanu sprzed zapłaty. Cofnięcie odmawia przed zapisem, gdy faktura ma inną płatność z wyciągu (`bank.cofniecie_inna_zaplata`, najpierw cofnij późniejszą), gdy pozycja jest już rozliczona w księgach handlowych (`bank.cofniecie_rozliczone`, najpierw `ksiegi rozrachunki cofnij` i storno wpłaty w księgach), gdy pozycja ma czynny dekret wpłaty (`bank.cofniecie_dekret_czynny`, najpierw storno tego dekretu), albo gdy miesiąc zapłaty jest zamknięty. Odmowa nic nie zapisuje. Pozycja wraca jako „niepewna” i cofnięta para zostaje zapamiętana: automat nie przypnie tej samej pary ponownie jako pewnej, tylko zostawi ją do przejrzenia.

Ostrzeżenie: wypłata z rachunku w walucie obcej zmniejsza środki własne w tej walucie. Program nie liczy różnicy od tych środków (art. 24c ust. 3 pkt 3 oraz ust. 2 pkt 3 ustawy o PIT), więc przypisanie zwraca ostrzeżenie, które CLI, okno i strona pokazują. Tę różnicę trzeba rozliczyć poza programem.

Zapłata bez rachunku (gotówka) za fakturę w walucie obcej nie idzie przez rachunek ani wyciąg, więc program nie liczy od niej różnicy kursowej. Komunikat kosztu tej faktury (`uslugi.kontrahenci.komunikat_kosztu_faktury`) dopisuje wtedy ostrzeżenie, a CLI, okno i strona pokazują ten komunikat zaraz po zapisie zapłaty. Tę różnicę trzeba rozliczyć poza programem: dzień zapłaty to dzień uregulowania zobowiązania w jakiejkolwiek formie (art. 24c ust. 7 PIT).

## Spółka cywilna (`forma_prawna = "sp_cywilna"`, art. 24a i art. 8 ust. 1 ustawy o PIT)

Spółka cywilna prowadzi KPiR jak JDG. Wpisy, remanenty, zamknięcia, eksport i JPK_PKPiR
idą tą samą drogą, a JPK_PKPiR idzie pod NIP-em spółki (`Podmiot1/OsobaNiefizyczna`).
Podatku dochodowego spółka nie płaci. Dochód dzielą wspólnicy według udziałów, a PIT
rozlicza każdy z nich. PIT-36L, PIT-37, straty i zaliczki właściciela odmawiają spółce
kodem `konfiguracja.forma_prawna_bez_pit_spolki`.

Spis z natury na dzień rozwiązania spółki (art. 14 ust. 5 ustawy o VAT) sporządza się przez
`dzialalnosc spis`, okno Remanenty albo stronę, tak samo jak u JDG. Datę rozwiązania wpisuje człowiek do
configu `[dzialalnosc] data_zakonczenia`: zapis daty przez `dzialalnosc zakonczenie` jest tylko dla JDG. Wykaz
składników (art. 24 ust. 3a ustawy o PIT) robi także spółka cywilna: w oknie (Remanenty, sekcja
„Zakończenie działalności”) i na stronie program pyta o środki wypłacone wspólnikom. Polecenie
`dzialalnosc stan` działa dla obu form (tylko odczyt).

Wspólników i udziały wpisuje człowiek: `spolka wspolnik dodaj --nazwa N --udzial 1/2 --forma liniowy --od-dnia RRRR-MM-DD`. Każdy udział ma początek okresu (`--od-dnia`) i może mieć koniec (`spolka wspolnik zakoncz --id N --do-dnia RRRR-MM-DD`); omyłkowy koniec usuwa `spolka wspolnik zakoncz --id N --bez-konca`; poprawka wpisu to `spolka wspolnik popraw`. Zaliczek nie liczy się, gdy zestaw wspólników zmienia się w roku przed końcem miesiąca albo gdy wspólnik nie ma początku okresu: art. 8 ust. 1 ustawy o PIT nie mówi, który udział obowiązuje w takiej zmianie.
(udział jako ułamek, suma wszystkich musi dać 1). `spolka zaliczki policz --miesiac RRRR-MM`
liczy zaliczkę każdego wspólnika: dochód narastająco z KPiR, udział, 19 % narastająco,
minus składki społeczne i zdrowotną wspólnika (zdrowotna do limitu rocznego, art. 30c ust. 2 pkt 2 ustawy o PIT)
i zaliczki zapisane wcześniej w roku. Składki wpisuje człowiek za każdy miesiąc od stycznia, także zero:
`spolka skladki zapisz --id N --miesiac RRRR-MM --spoleczne KWOTA --zdrowotna KWOTA` (okno i strona: ekran
„Wspólnicy spółki cywilnej”). Listę za rok pokazuje `spolka skladki lista --id N --rok RRRR`. Gdy brakuje składki
któregoś miesiąca od stycznia, zaliczki nie są liczone. Zaliczka jest zapisana, więc drugi zapis za ten
sam miesiąc odmawia. Wspólnik na skali odmawia: jego zaliczka łączy dochód ze spółki z
innymi dochodami, a program ich nie zna.
`spolka zaliczki cofnij --miesiac RRRR-MM` usuwa zaliczki ostatniego policzonego miesiąca roku
(po zmianie w KPiR), żeby policzyć je jeszcze raz; to samo robi przycisk w oknie i na stronie.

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
niezwiązanych z działalnością) program liczy, gdy przy księgowaniu zakupu wybrano
`--samochod uzywanie_mieszane` (także w oknie i na stronie). Limit obejmuje wtedy netto razem
z VAT nieodliczonym. Bez wybranego ograniczenia do kosztu wchodzi w całości także VAT nieodliczony
z art. 86a: połowa VAT przy proporcji 100 %, a przy niższej proporcji z art. 90 więcej.

## Samochód osobowy (KŚT 741 i 745)

Samochód osobowy o wartości początkowej powyżej najniższego limitu z art. 23 ust. 1 pkt 4 wymaga
kategorii lit. a–c (`kategoria_samochodu`). Najniższy limit to 100 000 zł, a dla samochodu wprowadzonego
do ewidencji przed 1.01.2026 — 150 000 zł (lit. c sprzed 2026). Bez kategorii program odmawia przyjęcia takiego samochodu do ewidencji,
a dla składnika zapisanego wcześniej bez kategorii odmawia odpisu miesięcznego (`kpir.samochod_bez_kategorii`); odpis w ewidencji zostaje pełny, a do KPiR idzie koszt po
limicie: kwota razy limit / wartość samochodu (`srodki_trwale.koszt_samochodu`). Limity
(225 000, 150 000 i 100 000 zł) i udziały są w rejestrze reguł z podstawą w art. 23. Brakującą kategorię dopisuje `srodki-trwale uzupelnij --id N --kategoria-samochodu a|b|c --rok-eksportu RRRR`, a zapisanej nie zmienia.
Samochód wprowadzony do ewidencji przed 1.01.2026 ma w lit. c dotychczasowe 150 000 zł (art. 30 ustawy
z 2.12.2021, Dz.U. 2021 poz. 2269): klucz wybiera `srodki_trwale.klucz_limitu_kategorii` po dacie
przyjęcia z ewidencji, nie po miesiącu odpisu.

KŚT 745 bez kategorii nie jest ani osobowy, ani nieosobowy, dopóki nikt nie odpowie: kolumna `samochod_osobowy` jest NULL. Odpis powyżej najniższego limitu takiego składnika odmawia przed zapisem, a odpowiedź „nie_osobowy” przyjmuje także po zaksięgowanych odpisach, bez ich przeliczania. Lista miesięcy odpisów w pełnej kwocie idzie do dziennika tylko przy odpowiedzi „osobowy”, gdy odpis był ponad limit kategorii albo miesiąc nie ma reguły limitu.

Funkcje publiczne z kluczami rejestru, używane przez inne tory (CIT podaje własne klucze):

- `udzial_limitu_samochodu` i `koszt_samochodu`: limit z pkt 4, 47 i 47a,
- `koszt_leasingu_samochodu` (pkt 47a, leasing, najem, dzierżawa): część opłaty objęta limitem razy (1 − udział) nie wchodzi do kosztu. Program nie zna harmonogramu leasingu ani czasu najmu, więc spłatę wartości samochodu (leasing, ust. 5c) albo całą opłatę (najem) i wartość samochodu podaje człowiek: `kpir zaksieguj zakup --leasing-wartosc-samochodu --leasing-kategoria --leasing-czesc-objeta-limitem` (wszystkie trzy albo żadne), okno księgowania faktury zakupu i strona faktury. Obie kwoty wpisuje się razem z VAT nieodliczonym (art. 23 ust. 5a): ten VAT wchodzi do wartości samochodu i do części objętej limitem;
- `koszt_uzywania_samochodu_mieszany`: pkt 46a, 25 % wyłączone, koszt 75 %,
- `koszt_samochodu_poza_majatkiem`: pkt 46, 20 %.
- `koszt_samochodu_zakupu` (pkt 46, 46a i 47 przy zakupie): rodzaj wybiera człowiek w `kpir zaksieguj zakup --samochod` (`ubezpieczenie` z `--wartosc-samochodu-ubezpieczenia`, `uzywanie_mieszane`, `poza_majatkiem`), w oknie księgowania faktury zakupu i na stronie. Program nie wie z faktury, czy samochód jest w majątku firmy i czy służy też prywatnie, więc bez wyboru koszt idzie w całości. Przy podstawie pojazd_86a (odliczenie częściowe z art. 86a) bez wyboru program odmawia, bo bez rodzaju nie zna limitu, a odmowa zapada, gdy koszt wchodzi do KPiR. Środek trwały powyżej progu 10 000 zł ma koszt zero (odpisy z ewidencji), więc rodzaju nie wymaga; podany wprost inny niż `bez_limitu` odmawia (`kpir.samochod_srodek_powyzej_progu`). Jeden zakup ma jeden limit: z leasingiem (pkt 47a) odmowa.

Przy wybranym ograniczeniu VAT nieodliczony z art. 86a podlega mu razem z netto (zob. wyżej).

## Wykaz stawek i metody amortyzacji

Stawkę z Wykazu stawek (załącznik nr 1 do ustawy o PIT, w rejestrze jako `WYKAZ_STAWEK_AMORTYZACYJNYCH`)
bierze przyjęcie, gdy nie podano stawki. Symbol KŚT szuka się najdłuższym pasującym
prefiksem; symbol 491 (KŚT 2010) przekodowuje się na 487. Symbol z dwiema stawkami w różnych
pozycjach (np. 745), wiersz węższy niż rodzaj (kioski w 103, podziemne garaże w 102) i symbol bez
stawki to odmowa: stawkę podaje użytkownik. Stawka wiersza węższego nie obejmuje całego rodzaju,
więc program nie podaje jej symbolowi, tylko zwraca obie stawki z nazwami. Wiersz, co do
którego przegląd z nazwami KŚT 2016 nie dał pewności (np. 325, 561), traktuje się jak węższy.
Zmiana stawki na rok (art. 22i ust. 9) liczy się od stawki zapisanej przy składniku, gdy symbol ma
dwie stawki (wiersz węższy albo dwie pozycje pokrywające rodzaj, np. 745 i 511): składnik musi mieć jedną
z tych stawek (wąskiej albo ogólnej), a inna to odmowa. Symbol z jedną stawką dostaje stawkę z Wykazu.


Zawieszenie działalności (art. 22c pkt 5) pomija raty miesięcy, za które odpis jest zakazany, a ich kwoty
przechodzą na kolejne miesiące bez zawieszenia, więc plan dalej sumuje się do wartości początkowej.

Metody: `liniowa` (art. 22i), `degresywna` (art. 22k ust. 1: w każdym roku stawka razy 2,0 od wartości
pozostałej; od roku, w którym to wychodzi mniej niż liniowo od wartości początkowej, odpisy są
liniowe; zaksięgowany odpis, który różni się od planu, nie przelicza reszty planu; program nie ma sprawdzonej stawki degresywnej sprzed 2026: rejestr reguł wiąże współczynnik 2,0 z 1.01.2026, ale tej daty nie potwierdzono z historii przepisu. Przyjęcie, którego pierwszy odpis wypada przed 2026, odmawia (kod `kpir.degresywna_brak_wspolczynnika`), bo bez sprawdzonej stawki program nie zgaduje), `jednorazowa` (art. 22k ust. 7): suma wartości początkowych
środków z odpisem jednorazowym w roku przyjęcia nie przekracza 50 000 euro przeliczonych kursem NBP
z art. 22k ust. 12 (średni kurs z pierwszego dnia roboczego października roku poprzedniego, zaokrąglony
do 1000 zł). Kurs program pobiera przy przyjęciu; bez kursu odmowa (`kpir.limit_euro_brak_kursu`),
przekroczenie limitu odmowa (`kpir.limit_jednorazowy_przekroczony`). Wartości do 10 000 zł do limitu
nie wchodzą (ust. 9). Jednorazowa dotyczy grup 3–8 bez samochodów osobowych i wyłącznie środków
trwałych, nie WNiP.

`uzywany` (art. 22j): stawka razy najkrótszy okres w miesiącach (24, 36 albo 60 dla grup 3–6 i 8,
30 dla grupy 7) nie może przekroczyć 12. Budynki i budowle program odrzuca.

WNiP (`--rodzaj wnip`) wymaga rodzaju (`--rodzaj-wnip`), bo okres z art. 22m ust. 1 zależy od
rodzaju: licencja na programy i prawa autorskie 24 miesiące, licencja na wyświetlanie filmów
i emisję 24, zakończone prace rozwojowe 12, pozostałe 60. Stawka WNiP sprawdzana jest tym okresem,
używana WNiP też. Krótszy okres z umowy dla licencji na film (ust. 2) program nie obsługuje.
Stawka WNiP podana wprost; Wykaz stawek po KŚT nie dotyczy WNiP.
