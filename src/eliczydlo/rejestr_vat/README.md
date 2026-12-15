# rejestr_vat

Rejestry sprzedaży i zakupu z kompletem pól wymaganych przez JPK_V7M(3)
(`eliczydlo/core/schematy_xsd/JPK_V7M(3)_schemat.xsd`).

Czysty konsument: zasilany z `faktura_sprzedazy` +
`pozycja_faktury_sprzedazy` i `faktura_zakupu`. Nigdy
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

- Sprzedaż (`TDowoduSprzedazy`): `RO`, `WEW`, `FP`. Program nie wystawia
  paragonów (brak kasy fiskalnej, model sprzedaży B2B/B2G) —
  `RO`/`FP` w praktyce nie wystąpią, ale kolumna `typ_dokumentu` jest ustawialna
  na wypadek dowodu wewnętrznego (`WEW`).
- Zakup (`TDowoduZakupu`): `MK`, `VAT_RR`, `WEW`.
- Procedury sprzedaży w schemie: `WSTO_EE`, `IED`, `TP`, `TT_WNT`, `TT_D`,
  `MR_T`, `MR_UZ`, `I_42`, `I_63`, `B_SPV`, `B_SPV_DOSTAWA`, `B_MPV_PROWIZJA`.
  Poza zakresem tej wersji (sprzedaż wyłącznie krajowa B2B/B2G, sekcja 9.9
  planu — bez WDT/eksportu/importu/marży/bonów) jest tylko `TP` (powiązania,
  art. 32 ust. 2 pkt 1 ustawy o VAT) — kolumna `tp` istnieje, domyślnie `0`
  (nabywca będący podmiotem powiązanym ze sprzedawcą dostaje fakturę
  z `tp=1`). Znacznik
  ustawia wystawiający: `--tp` w CLI albo „Nabywca to podmiot powiązany (TP)”
  w kreatorze na stronie; kody GTU tak samo (`--gtu`, pola wyboru), sprawdzane
  `kody_gtu()` PRZED wysyłką do KSeF.

### GTU_10 — dotyczy DOSTAWY, nie usługi budowlanej

GTU_10 ( ust. 3 pkt 10 rozporządzenia MF z 15.10.2019 w sprawie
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
  Pozostałe wydatki na pojazd idą z połową VAT. Tabela `rejestr_vat_pojazd`
  (migracja 0164) przechowuje udział. Informację VAT-26 liczy `termin_vat26`:
  do 25. dnia miesiąca po pierwszym wydatku, a gdy to sobota, niedziela albo
  święto, do najbliższego dnia roboczego (art. 115 Ordynacji); nie później niż
  przesłanie JPK za ten miesiąc. Terminy idą do skrzynki i do `korekty-vat vat26`.
  `zasilanie_zakup_pojazdu` to ta sama reguła w postaci funkcji bez zapisu
  pojazdu.
- **Proporcja** (art. 90 ust. 3 i 4): `proporcja_art90` dzieli obrót z prawem
  do odliczenia przez obrót ogółem i zaokrągla w górę do pełnego procenta.
  `uslugi.korekty_vat.proporcja_roku` liczy ją z rejestru sprzedaży roku
  poprzedniego. Z prawem: K_13 (0 %), K_15, K_17, K_19 (stawki), K_21 (WDT),
  K_22 (eksport). Bez prawa: K_10 (zw) i K_11 (niepodlegające). K_12 to „w tym”
  z K_11 (stawka „np II”), więc nie wchodzi osobno do mianownika. Obrót poniżej
  30 000 zł albo brak obrotu to prewspółczynnik szacunkowy z ust. 8 (zawiadomienie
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
- **Korekta środka trwałego** (art. 91 ust. 2, 3 i 7a): człowiek wpisuje zmianę
  prawa do odliczenia poleceniem `korekty-vat zmiana-przeznaczenia` (tabela
  `rejestr_vat_zmiana_przeznaczenia`, migracja 0164). `korekty_zmiany_przeznaczenia`
  dla wartości początkowej powyżej 15 000 zł (netto plus VAT nieodliczony) daje
  jedną piątą różnicy VAT rocznie przez pięć lat, każdą w pierwszym okresie roku
  następnego, w K_44 (zmniejszenie prawa daje kwoty ze znakiem minus). Kwoty
  wchodzą do JPK przez `jpk.dane.zbierz`.
- **Ulga na złe długi wierzyciela** (art. 89a ust. 1): `korekty-vat
  ulga-zle-dlugi` stosuje ulgę do faktury sprzedaży po 90 dniach od terminu
  płatności, bez zapłaty w dopasowaniach bankowych. Korekta idzie do K_19 i K_20
  ze znakiem minus w okresie z `okres_ulgi_zle_dlugi`; zapłata późniejsza daje
  plus w okresie zapłaty (art. 89a ust. 4). Tabela `rejestr_vat_zle_dlugi`
  (migracja 0165).
- **Korekta nabywcy** (art. 89b ust. 1 i 4): faktura zakupu bez zapłaty w 90 dni
  od terminu daje K_46 ze znakiem minus w okresie minięcia 90 dni; zapłata później
  daje K_47 w okresie zapłaty. Wylicza się sama z dat i dopasowań, bez wpisu
  człowieka. Skrzynka pracy pokazuje każdą taką korektę w okresie jako pozycję
  „Korekta art. 89b” z terminem wysyłki JPK_V7M za ten okres.
- **Zmiana przeznaczenia towaru innego niż środek trwały** (art. 91 ust. 7b do
  7d): `zmiana_przeznaczenia` odmawia (kod `korekty.nie_srodek_trwaly`), bo program
  liczy tylko korektę środka z ust. 7a.
