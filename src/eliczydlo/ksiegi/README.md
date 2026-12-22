# Księgi handlowe (`ksiegi`)

Moduł ksiąg spółki z o.o.: plan kont, dziennik i dekretacja, rozrachunki, amortyzacja, bilans
otwarcia, obroty i salda, polityka rachunkowości, zamknięcie okresu i sprawozdanie finansowe.
Jednoosobowa działalność prowadzi KPiR i tego modułu nie używa.

## Co tu jest

- `polityka.py`: polityka rachunkowości jako wersjonowany wiersz z datą obowiązywania. `ustal`
  wymaga uchwały i zapisuje nową wersję. Poprzednią, obowiązującą w dniu startu, domyka dniem
  poprzedzającym (nie nadpisuje jej). Polityka startująca w dniu, od którego już jest wiersz,
  zastępuje go, jeśli okres nie jest zamknięty; poprzednia wersja idzie do dziennika jako
  `dane_przed`. Zmiana nie sięga dni okresów zamkniętych. `obowiazujaca` odmawia, gdy na dany dzień nie ma polityki, bo program nie wybiera wariantu
  sprawozdania ani uproszczeń za jednostkę. Zmiana wchodzi od pierwszego dnia roku obrotowego
  (UoR art. 8 ust. 2). Amortyzacja bilansowa spółki kapitałowej może być tylko własna (UoR art. 32
  ust. 8 pkt 2).
- `zamkniecie.py`: zamknięcie okresu z pieczęcią, która zapisuje politykę, na którą liczono wynik. Rozliczenie wyniku (`rozlicz_wynik`) przyjmuje tylko konto 820 albo 801 (`KONTA_PODZIALU_WYNIKU`); inne konto to odmowa `ksiegi.konto_podzialu_wyniku` przed dekretem.
- `sprawozdanie.py`: bilans i RZiS; wariant RZiS i załącznik biorą się z polityki, nie z argumentu.

## Kto wywołuje politykę

- Okno (`gui/screens/ksiegi_polityka.py`) i strona (`web/trasy/ksiegi_polityka.py`) wołają
  `klienci/polecenia.py` (`pobierz_polityke_rachunkowosci`, `ustal_polityke_rachunkowosci`), które
  przechodzą przez `uslugi/ksiegi.py`.
- Wiersz poleceń `ksiegi polityka ustal` i `ksiegi polityka pokaz` wywołuje `uslugi/ksiegi.py`
  wprost. Wszystkie trzy drogi zapisują ten sam wiersz i pokazują tę samą odmowę.

## Kto zmienia plan kont

- Zasianie wzorca, dodanie konta, zamknięcie datą i znacznik JPK_KR: okno (`gui/screens/ksiegi_plan_kont.py`),
  strona (`web/trasy/ksiegi_plan_kont.py`)
  wołają `klienci/polecenia.py` (`zasiej_plan_kont`, `dodaj_konto`, `zamknij_konto`,
  `ustaw_znacznik_jpk_kr`, `ustaw_konto_sprawozdania`), a te przechodzą przez `uslugi/ksiegi.py`. Wiersz poleceń (`ksiegi konto zasiej|dodaj|zamknij|znacznik|sprawozdanie`) woła `uslugi/ksiegi.py` wprost.
- Konto syntetyczne spoza wzorca wchodzi do bilansu i RZiS po wskazaniu konta wzorcowego, z którym dzieli pozycje
  (`konto.sprawozdanie_jak`). Bez wskazania sprawozdanie z saldem na takim koncie odmawia. Konto własne o numerze
  wzorcowym (246, 821) wskazuje się tym samym numerem (`--jak N`): wtedy `sprawozdanie_jak` pokazuje N, a znacznik
  `sprawozdanie_wzorcowe` (migracja 0355) mówi, że to konto idzie do swojej pozycji.
- Zasianie działa tylko na pustym planie. Konto z zapisami nie znika: zamknięcie ustawia datę
  ostatniego dnia użycia, a późniejszy dekret na nim odmawia.
## Kto wywołuje okres obrotowy

- Okno (ekran Zamknięcia, sekcja tylko dla ksiąg handlowych) i strona wołają `klienci/polecenia.py`
  (`otworz_okres_obrotowy`, `zamknij_okres`, `rozlicz_wynik_finansowy`), a te `uslugi/ksiegi.py`.
  Wiersz poleceń `ksiegi okres otworz`, `ksiegi zamknij` i `ksiegi wynik-rozlicz` woła te same funkcje.
- Zamknięcie okresu jest na liście potwierdzeń `klienci/zdalne.py`, bo pieczęć i blokada są nieodwracalne.

## Koniec okresu w połowie miesiąca

Rok obrotowy kończy się ostatnim dniem miesiąca. Okres, który kończy się wcześniej, wymaga przyczyny
zamknięcia ksiąg z `PODSTAWY_ZAMKNIECIA` (art. 12 ust. 2 pkt 2–6 UoR, art. 8 ust. 6 CIT): kolumna
`okres_obrotowy.podstawa_zamkniecia` (migracja 0338), zapisana też w dzienniku zdarzeń. Bez niej odmawia
`ksiegi.okres_koniec_nie_na_koncu_miesiaca`. Otwarcie likwidacji zamyka księgi osobną drogą
(`zamkniecie_znane`, `uslugi/likwidacja.py`).

## Różnica kursowa przy zapłacie zobowiązania (art. 15a CIT)

Faktura zakupu w walucie obcej wchodzi do ksiąg w złotych po kursie NBP z dnia
poprzedzającego wystawienie (`dekret_kurs_waluty`, migracja 0178). Zobowiązanie
zapisane w złotych zdejmuje dekret zapłaty, a różnica między tym, co zapłacono,
a tym, co zapisano, idzie osobnym dekretem:

- zapłacono więcej w złotych: koszt finansowy, konto 755 Wn, bank 130 Ma
  (art. 15a ust. 3 pkt 2 ustawy o CIT);
- zapłata mniejsza od zobowiązania: program jej nie rozlicza (patrz niżej).

Różnicę liczy `uslugi.ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu`, czyli ta
sama droga co zwykłe domknięcie z wyciągu. Warunki, przy których pozycja zostaje
pominięta z komunikatem zamiast zapisu:

- rachunek, z którego przyszła zapłata, jest w walucie innej niż PLN (waluta z kartoteki
  `rachunek_bankowy`); dotyczy to każdej faktury, także złotowej. Program nie przelicza kursu,
  więc kwota z wyciągu nie idzie do dekretu. Zapłatę dekretuje się ręcznie i rozlicza
  `ksiegi rozrachunki rozlicz --pozycja`. Rachunek bez waluty w kartotece nie jest odmawiany z tego powodu;
- zobowiązanie było już częściowo zapłacone (`rozliczono` różne od zera);
- kwota z wyciągu jest mniejsza od zobowiązania po kursie z dnia powstania.

**Zapłata mniejsza od zobowiązania nie zamyka faktury.** Z samej kwoty nie da się
odróżnić części faktury od przychodu kursowego: gdy złoty się umocni, pełna
zapłata w złotych też jest mniejsza od zobowiązania po dawnym kursie. Program nie
zgaduje, więc pozostawia pozycję człowiekowi. Wybór za właściciela: zamknięcie
faktury mniejszą kwotą uznałoby częściową zapłatę za całość i zdjęło z ksiąg dług,
który może jeszcze istnieć. Przychód kursowy (art. 15a ust. 2 pkt 2 ustawy o CIT)
w ten sposób nie jest ujmowany automatycznie.

## Zamknięcie roku a zobowiązania w walucie obcej

`ksiegi.zamkniecie` odmawia zamknięcia okresu, jeśli zobowiązanie w walucie obcej jest
otwarte na dzień bilansowy i nie ma jego wyceny (kod `ksiegi.zamkniecie_waluta`). Powodem jest
UoR art. 30 ust. 1: zobowiązanie wycenia się na dzień bilansowy po kursie NBP, a program nie
zgaduje kursu ani różnicy.

**Wycena** to osobne polecenie: `ksiegi wycena zobowiazania --okres N` (okno: ekran Zamknięcie,
przycisk „Wyceń zobowiązania walutowe…”; strona: formularz „Wycena zobowiązań w walucie”). Wola
`uslugi.ksiegi.wycen_zobowiazania_walutowe`, czyli to samo we wszystkich trzech miejscach.

- Kurs: średni kurs NBP z ostatniej tabeli ogłoszonej nie później niż dzień bilansowy
  (`kursy.nbp.kurs_obowiazujacy`), z numerem i datą tabeli zapisanymi w wycenie. Brak kursu to odmowa
  bez zapisu.
- Kwota: część faktury w walucie, która jest otwarta na dzień bilansowy, czyli brutto faktury razy
  `pozostało / kwota` rozrachunku. Zapłata przed dniem bilansowym zmniejsza podstawę, zapłata po
  dniu bilansowym jej nie zmienia.
- Dekret na dzień bilansowy: strata to Wn 755, Ma konto dostawcy (`210.NIP`); zysk to Wn konto
  dostawcy, Ma 750. Rozrachunek faktury zostaje jeden i niezmieniony: wycena nie otwiera nowego
  rozrachunku, więc zapłata rozlicza fakturę po kursie z dnia faktury, jak dotychczas.
- Dekret odwracający taką samą kwotę z zamienionymi stronami pierwszego dnia następnego okresu.
  Wymaga istniejącego okresu od tego dnia, inaczej wycena odmawia przed zapisem.
- `rozrachunki.zgodnosc_z_ksiega` dodaje zapisaną wycenę, więc między dniem bilansowym a
  odwróceniem nie zgłasza rozjazdu.
- Ewidencja CIT: wycena i jej odwrócenie są poza podstawą w obu latach (art. 15a ust. 2 i 3
  ustawy o CIT uznaje różnicę dopiero przy zapłacie). Wpisy idą do `roznica_podatkowa`.
- Ponowna wycena aktywnej pozycji to odmowa (`ksiegi.wycena_juz_wyceniona`). Błędną wycenę
  cofa się poleceniem `ksiegi wycena cofnij --wycena N`: storno obu dekretów, skasowanie wiersza
  wyceny i wpisów CIT. Pozycja wraca do stanu niewycenionego. Storno samego dekretu wyceny odmawia
  (`ksiegi.dekret_wyceny_zobowiazania`).

Zapłata po dniu bilansowym nie zdejmuje blokady, jeśli nie ma wyceny. Zapłata przed dniem
bilansowym zdejmuje pozycję ze stanu na ten dzień, więc jej nie blokuje.

Zapłata z datą przed dniem bilansowym, wpisana PO wycenie, zmienia resztę na ten dzień. Wtedy
zapisana różnica nie odpowiada zobowiązaniu i zamknięcie odmawia (`ksiegi.zamkniecie_wycena_nieaktualna`),
z poleceniem cofnięcia wyceny i ponownej wyceny. Odmowa obejmuje też pozycję już zapłaconą w całości,
bo wycena zostaje w księdze.

Wycenę na stronie zleca się zadaniem workera `wycena_zobowiazan_walutowych` (strona nie ma sieci,
kursy NBP pobiera worker). Wynik albo odmowa domeny wraca jako stan zadania. Lista wycen wybranego okresu
jest w oknie (sekcja „Okres obrotowy”) i na stronie (`/zamkniecia?okres_wycen=`), a cofnięcie wybiera
wycenę z listy. Odczyt listy niczego nie zapisuje.

Należności w walucie obcej zamknięcie nie blokuje (sprawdza tylko `rodzaj == "zobowiazanie"`),
więc wycena ich nie obejmuje.

## Rozrachunki i termin płatności

Rozrachunek niesie termin płatności (`rozrachunek.termin`). Program liczy z niego
90 dni dla ulgi na złe długi (art. 18f CIT, opisana w `podatki/README.md`) i
pokazuje rozrachunki po terminie w Skrzynce pracy. Zapłata rozlicza rozrachunek
przez `rozliczenie_rozrachunku`, który wskazuje dowód (pozycję wyciągu albo dekret).

Zapis dekretu storna nie wchodzi na listę zapisów do rozliczenia i ręczne rozliczenie nim odmawia (`ksiegi.zapis_storna`).
Dług zdejmuje go tylko domknięcie w `stornuj_dekret`, które robi się razem ze stornem dekretu faktury.

Rozdzielona wpłata (`wyciag_pozycja_przypisanie`) jest robotą osobno dla każdej faktury: jej przydział
zdejmuje rozrachunek tej faktury. Domknięcie zapamiętuje dekret wpłaty w `wyciag_pozycja_dekret_wplaty`,
więc po `ksiegi rozrachunki cofnij` ponowne domknięcie zdejmuje dług tym samym zapisem i nie księguje
wpłaty drugi raz. Rozliczenie przydziału ręcznie (`ksiegi rozrachunki rozlicz` z `wyciag_pozycja_id`) zdejmuje jego
kwotę z ciągu, więc domknięcie księguje tylko resztę przydziału. Dopóki dekret wpłaty jest czynny, nie powstaje drugi. Po stornie dekretu nowe
domknięcie zapisuje nowy dekret, a jeśli stornowany dekret miał czynną różnicę kursową, odmawia
do jej storna.

Dekret czynny blokuje też cofnięcie przypisania w wyciągu (`bank cofnij-przypisanie`): najpierw storno
dekretu wpłaty, potem cofnięcie, inaczej ta sama wpłata zdjęłaby dług drugi raz pod inną fakturą. Domknięcie
pomija pozycję, której czynny dekret zdjął dług innej faktury albo innej kwoty niż przydział, i podaje
polecenie storna tego dekretu.

## Kto księguje dekret i bilans

- Dekret, storno, bilans otwarcia i stawka amortyzacji bilansowej: okno (`gui/screens/ksiegi_dziennik.py`),
  strona (`web/trasy/ksiegi_dziennik.py`) wołają `klienci/polecenia.py`, a te przechodzą przez `uslugi/ksiegi.py`. Wiersz poleceń (`ksiegi dekret ksieguj|storno`, `ksiegi bilans-otwarcia`,
  `ksiegi amortyzacja stawka`) woła `uslugi/ksiegi.py` wprost.
- Storno nie edytuje dekretu: zapisuje nowy dekret z kwotami ujemnymi po tych samych stronach. Dekret
  niezbilansowany dostaje odmowę przed zapisem. Storno zostawia też wiersz rejestru VAT zakupu, a
  ponowne zadekretowanie po stornie może go poprawić (`rejestr_vat/README.md`). Bilans otwarcia przyjmuje
  tylko pierwszy okres spółki.
- Storno idzie razem z tym, co dekret niesie w tej samej transakcji: dekret listy płac zdejmuje jej różnice CIT
  wypłaty po terminie, zapłata w walucie zdejmuje swoją różnicę kursową (`dekret_roznicy_zaplaty`, migracja 0437),
  a storno faktury końcowej zaliczki cofa jej rozliczenie. Różnica kursowa nie stornuje się osobno. Odmowa, gdy
  różnica listy leży w zamkniętym okresie, przychodzi przed zapisem i mówi, co zostaje.
- Stawka amortyzacji bilansowej nie jest stawką podatkową. Program nie podstawia jednej za drugą.

