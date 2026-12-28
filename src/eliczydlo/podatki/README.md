# podatki — CIT: koszt samochodu i ulga na złe długi

Moduł CIT spółki z o.o. to `podatki/cit.py` (ewidencja różnic, dochód podatkowy,
zaliczka) i `uslugi/cit.py` (polecenia dla CLI, okna i strony). Wartości liczbowe
leżą w `podatki/rejestr_regul.py` z podstawą prawną przy każdej.

## Odsetki za zwłokę (`odsetki.py`)

`podatki/odsetki.py` liczy odsetki dla zaległości (`uslugi/zaleglosci.py`), koszt planu rat (`koszt_planu`)
i dzień bez odsetek (`ostatni_dzien_bez_odsetek`). Wszystkie wołają te same funkcje. Próg bierze się z rejestru:
dla podatków trzy opłaty za polecenie, dla składek 1% minimalnego wynagrodzenia. Opłata prolongacyjna w `koszt_planu`
liczy się jedną stawką z dnia wniosku: to szacunek, bo art. 57 § 3 OP każe brać stawkę z dnia decyzji, a ten dzień funkcja nie zna.
`odsetki_stale` (stała stopa podana wprost, bez progu, do grosza) i `dzienny_koszt` (stawka dnia z rejestru) to osobne funkcje w tym module; nie zastępują rachunku zaległości.
`kary_skarbowe.py` (widełki kar z minimalnego wynagrodzenia, sankcje VAT z art. 112b ustawy o VAT) i `egzekucja.py` (koszty egzekucji z art. 64 ustawy o postępowaniu egzekucyjnym w administracji) liczą z reguł w rejestrze: minimalne wynagrodzenie, stawki sankcji i opłat. Ułamki kar (1/10, 1/3, 5 ×) i próg 25 % z art. 56b są stałymi przepisu w `kary_skarbowe.py`.

## Koszt samochodu osobowego (KŚT 741)

Limit odpisu z art. 16 ust. 1 pkt 4 ustawy o CIT:

| Samochód                                   | Limit   | Reguła                         |
|--------------------------------------------|---------|--------------------------------|
| elektryczny albo wodorowy                  | 225 000 zł | pkt 4 lit. a               |
| spalinowy, emisja poniżej 50 g/km          | 150 000 zł | pkt 4 lit. b               |
| spalinowy, emisja od 50 g/km               | 100 000 zł | pkt 4 lit. c               |

Samochód wprowadzony do ewidencji przed 1.01.2026 (art. 30 ustawy z 2.12.2021, Dz.U. 2021 poz. 2269)
ma w lit. c dotychczasowe 150 000 zł. Liczy się data wprowadzenia, nie miesiąc odpisu. Leasing operacyjny
i najem (pkt 49a) tego wyboru nie robi: taki samochód nie jest w ewidencji podatnika, a art. 30 go nie obejmuje.

Odpis ponad limit nie jest kosztem. Program sam dopisuje nadwyżkę do nkup, gdy księguje odpis (`ksiegi amortyzacja ksieguj`, `srodki-trwale odpis`).
Polecenie `cit samochod nkup` (`--rodzaj leasing` albo `uzywanie`) liczy nkup tylko od opłat leasingu lub najmu i od wydatków na używanie:

- **leasing, najem i dzierżawa (pkt 49a)**: podajesz wartość samochodu, napęd,
  emisję i część opłaty objętą limitem (spłata wartości z harmonogramu, ust. 5c).
  Przy najmie cała opłata;
- **używanie w użytku mieszanym (pkt 51)**: program odejmuje 25 % wydatków
  (`podatki/rejestr_regul.py`, `CIT_SAMOCHOD_UDZIAL_WYLACZONY_51`).

Napęd i emisję CO2 wpisujesz w karcie środka (okno: „Dane samochodu…”) albo
poleceniem `ksiegi amortyzacja samochod --srodek ID --naped ... --emisja-co2 ...`.
Odpisy zaksięgowane przed takim wpisem albo po jego zmianie poprawia się poleceniem
`ksiegi amortyzacja limit-samochodu --srodek ID`: bez `--zatwierdz` pokazuje podgląd, a z kodem z podglądu zapisuje wszystkie
poprawki naraz. Okres z innym tytułem na dekrecie odpisu i odpis za rok ze złożonym CIT-8 program zostawia człowiekowi.
Samochód spalinowy bez emisji dostaje odmowę: limit zależy od emisji, a program
nie zgaduje jej z dokumentu. Leasing bez danych też jest odmawiany, bez wiersza.

Ręczny nkup (`cit roznica dodaj --rodzaj nkup`) bez `--dekret` i bez `--dra`: podstawa z limitem odpisu bez numeru
dekretu jest odmową. W okresie z odpisem samochodu osobowego program pyta wprost: koszt ponad limit podajesz z
numerem dekretu odpisu, inny koszt potwierdzasz flagą `--inny-koszt-niz-limit-samochodu`, która trafia do dziennika
zdarzeń wpisu. Numer dekretu wskazuje wyłącznie dekret odpisu samochodu osobowego; zwykły dekret odmawia. Odmowa
podaje najwyżej pięć dekretów odpisów z miesiącem i nazwą składnika, najpierw z miesiąca daty ujęcia; resztę widać na karcie
składnika w ekranie „Środki trwałe” i w „Dzienniku”. Bez odpisu w okresie potwierdzenie też jest przyjmowane i zapisywane w dzienniku.

## Ulga na złe długi (art. 18f CIT)

Rozrachunek z terminem płatności, niezapłacony po 90 dniach, zmienia podstawę
opodatkowania. Terminy liczy się od pierwszego dnia po terminie (ust. 11), więc
90. dzień to `termin + 90 dni`.

| Strona     | 90. dzień (wpis)                         | Zapłata (wpis)                           |
|------------|------------------------------------------|------------------------------------------|
| dłużnik    | zwiększa podstawę (nkup), ust. 1 pkt 2 i ust. 6 | zmniejsza podstawę, ust. 8        |
| wierzyciel | zmniejsza podstawę, ust. 1 pkt 1 i ust. 5 | zwiększa podstawę, ust. 7           |

W zaliczkach ta sama korekta wchodzi od okresu rozliczeniowego, w którym minęło
90 dni: art. 25 ust. 19 pkt 1 i 2, odwrócenia ust. 23 i 24, terminy wpisu ust. 21 i 22.

Program pokazuje kandydatów, a korektę wpisuje człowiek:

- `cit zle-dlugi kandydaci [--na-dzien RRRR-MM-DD]`: rozrachunki z etapem do
  wpisu (`dzien_90` albo `rozliczenie`);
- `cit zle-dlugi ujmij --rozrachunek N --potwierdzam`: wpis korekty. Flaga
  `--potwierdzam` jest wymagana, bo warunki z ust. 9, 10 i 18 program nie sprawdzi
  sam: dłużnik nie jest w restrukturyzacji, upadłości ani likwidacji (ust. 10
  pkt 1), transakcja jest handlowa w działalności obu stron opodatkowanych w
  Polsce (ust. 9 i 10 pkt 3), a strony nie są podmiotami powiązanymi (ust. 18).
  Dla dłużnika wpis `--koszt KWOTA` to kwota w złotych z całej faktury zakupu zaliczona do
  kosztów (ust. 1 pkt 2): od 0,01 do bazy kosztowej w złotych, czyli brutto minus VAT odliczony.
  Faktura w walucie obcej liczy brutto i VAT w złotych kursem z dekretu, tak jak dekret.
  Kwota korekty to saldo × koszt / brutto faktury, oba w złotych. Dla należności pole zostaje puste: przychodem
  jest netto faktury sprzedaży, a saldo × netto / brutto.

Odmowy, bez zapisu: brak kwoty kosztowej dla dłużnika (`cit.zly_dlug_koszt_nie_podano`);
kwota kosztowa poza zakresem albo zerowa (`cit.zly_dlug_koszt_zakres`); kwota kosztowa
podana dla należności albo etapu rozliczenia (`cit.zly_dlug_koszt_nie_dotyczy`); warunki niepotwierdzone (`cit.zly_dlug_warunki`); 90. dzień
jeszcze nie minął (`cit.zly_dlug_przed_90`); od wystawienia minęły 2 lata
licząc od końca roku (`cit.zly_dlug_2_lata`, ust. 10 pkt 2); rozrachunek już
zapłacony w chwili pierwszego wpisu, także po 90. dniu (`cit.zly_dlug_zaplacony`); gdy zapłata przyszła po złożeniu zeznania, korektę zeznania zrób poza programem; za rok ze złożonym CIT-8
(`cit.zly_dlug_okres_zamkniety`), bo korekta wchodzi do zeznania za ten rok.

Każdy wpis to wiersz `roznica_podatkowa` plus wiersz w `zly_dlug_cit`
(migracja 0196), który wiąże go z rozrachunkiem i etapem. Jeden rozrachunek ma
co najwyżej jeden wpis etapu `dzien_90` i po jednym wpisie `rozliczenie` na każdą wpłatę (migracja 0310). Wiersz `zly_dlug_cit` nie zmienia się po zapisie, z jednym wyjątkiem: pusty znacznik podmiotu (`entity_id`) może zostać uzupełniony (migracja 0372).

### Wybory za właściciela

- Wpis ujmuje korektę na 90. dzień od terminu, a nie na dzień wpisu, bo ust. 1
  każe ją ująć w zeznaniu roku, w którym minęło 90 dni.
- Datę korekty odwrotnej ustala art. 18f ust. 5–8 i art. 25 ust. 21–23. Wpłata przed terminem zaliczki za okres 90. dnia: data 90. dnia. Później w tym samym roku: data wpłaty. Po końcu roku, a przed złożeniem zeznania: ostatni dzień roku (albo 90. dzień); podaj `--zlozenie-zeznania RRRR-MM-DD`, bez tego odmowa `cit.zly_dlug_brak_zlozenia`. Po złożeniu zeznania: data wpłaty.
- Rozrachunek zapłacony przed 90. dniem nie dostaje korekty i nie pojawia się
  wśród kandydatów.
- Ulga CIT nie zapisuje korekt VAT. Korektę nabywcy (art. 89b, K_46/K_47) program sam dodaje do JPK_V7 z dat i zapłat (nie dodawaj jej drugi raz). Ulgę wierzyciela (art. 89a) stosujesz poleceniem `korekty-vat ulga-zle-dlugi --faktura-sprzedaz ID`.
  Skrzynka pracy pokazuje VAT w osobnej pozycji.

## Stan cywilny i ulga na dzieci w PIT-36 (art. 27f ust. 2 pkt 1 ustawy o PIT)

Stan cywilny za rok ma trzy wartości (`pit36_xml.STANY_CYWILNE`), a próg ulgi na jedno dziecko zależy od niego:

- `malzenstwo_caly_rok`: małżeństwo przez cały rok, próg 112 000 zł łącznie z dochodem małżonka (lit. a);
- `slub_w_trakcie_roku`: małżeństwo zawarte w trakcie roku, próg 56 000 zł z dochodu samego podatnika (lit. b, „w tym również przez część roku”); dochód małżonka do progu nie wchodzi; także tu flaga samotnego wychowywania (art. 6 ust. 4c) podnosi próg do 112 000 zł, a przy dochodzie 56 000–112 000 zł bez tej odpowiedzi program odmawia;
- `inny`: próg 56 000 zł z dochodu podatnika, a samotne wychowywanie (art. 6 ust. 4c) to flaga dziecka w `pit36_ulgi`.

Wspólne rozliczenie przy ślubie w trakcie roku jest dozwolone (art. 6 ust. 2 pkt 2) i wymaga danych małżonka; rozliczenie osobne nie wymaga jego dochodu. Brak stanu przy uldze na dzieci to odmowa, a program nie zgaduje progu. Okno, strona i CLI wołają te same funkcje. Stan zapisany przed migracją 0411 zostaje (ta sama tabela `zeznanie_pit36_dane`, przebudowana z nowym CHECK).

## Skutek kwoty i porównanie form (`skutek_kwoty.py`)

`skutek_kwoty` to rok bez kwoty minus rok z kwotą, dla skali, liniowego, ryczałtu i CIT; dodatnia wartość znaczy mniej do zapłaty.
`porownanie_form` zestawia skalę, liniowy i ryczałt jednoosobowej działalności, rosnąco po łącznym obciążeniu. Rachunek roku robią
`obliczenia`, `cit` i `ryczalt`, a stawki i progi są z rejestru na dzień roku. `danina` liczy daninę solidarnościową od podstawy
PIT z progiem i stawką na 1 grudnia roku. Brak reguły na rok to odmowa `podatki.brak_reguly`, nie zero.
Forma idzie z karty (`forma`), a bez niej z konfiguracji i profilu na 1 grudnia: spółka z o.o. liczy CIT z ewidencji roku, spółka cywilna
bierze formę i udział wspólnika z odpowiedzi. Udział dzieli kwotę spółki i dochód z księgi, ale nie odpowiedź `dochod_z`, która jest
dochodem wspólnika. Dochód z księgi to dolne oszacowanie za zamknięte miesiące i tak jest opisany w wyniku.

## Drogi wypłaty zysku (`drogi_wyplaty.py`)

`drogi_wyplaty` liczy kwotę na rękę dla dywidendy, powołania, mieszanki (pensja do progu skali, reszta dywidendą), najmu od spółki i faktury z JDG na ryczałcie, malejąco po kwocie na rękę. Kwota to zysk przed wypłatą i przed CIT. `porownanie_spolki` zestawia spółkę z dwoma wspólnikami i z jedynym wspólnikiem. `pelny_zus_roczny` liczy pełny ZUS spółki z Funduszem Pracy. Stawki z rejestru na rok; brak reguły całej drogi to odmowa, brak reguły jednego wiersza (składka zdrowotna JDG, składka zdrowotna wspólnika) to pusty wiersz z powodem. Zaokrąglenie tylko wyniku na rękę, raz, na końcu. Zastrzeżenie „to nie jest porada” dołącza ekran przy wyświetlaniu.
