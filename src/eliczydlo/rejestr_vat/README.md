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
  Poza zakresem tej wersji (bez marży, bonów i OSS) jest tylko `TP` (powiązania,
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

## WNT, import towarów (art. 33a) i dowody wywozu

Moduł `nabycie.py` i tabele `rejestr_vat_nabycie_towarow` (migracja 0167) oraz
`dowod_wdt_eksportu` (migracja 0168). Wiersz nabycia powstaje z ręcznie wpisanych
danych dokumentu (faktura dostawcy z UE, zgłoszenie celne), bo faktury z UE nie ma
w KSeF. Jeden wiersz niesie obie strony rejestru:

- WNT: sprzedażowa K_23 (podstawa) i K_24 (podatek), zakupowa K_42/K_43 (prawo do
  odliczenia pełne). Dostawca z numerem VAT UE z kraju UE; bez niego odmowa.
  Kwota po kursie NBP z dnia poprzedzającego obowiązek; obowiązek jak przy WDT
  (`podatki.momenty.obowiazek_wdt`).
- import art. 33a: K_25/K_26 i K_42/K_43 z IMP=1; numer zgłoszenia celnego w
  `dowod`, `NrKontrahenta` = `BRAK`. Obowiązek z dnia dopuszczenia.

Stawka 23, 8 albo 5 % wynika z rodzaju towaru i wpisuje ją użytkownik; inne
stawki są odmową. Kurs i numer tabeli A podaje użytkownik (program nie ma dostępu
do NBP); bez nich dla waluty innej niż PLN odmowa.

Dowód wywozu (`dowod_wdt_eksportu`): stawka 0 % dla WDT (`0 WDT`) albo eksportu
(`0 EX`) wymaga dowodu zapisanego do terminu deklaracji za okres dostawy: 25. dnia
następnego miesiąca, przesuniętego na dzień roboczy (`nabycie.termin_deklaracji`).
Przy generowaniu JPK_V7M (także kwartalnego JPK_V7K w miesiącu deklaracji) brak
dowodu albo dowód po terminie to odmowa z kodem `rejestr_vat.dowod_brak` albo
`rejestr_vat.dowod_po_terminie`. Program nie wykazuje wtedy stawki 0 % w tym okresie.

Wejście: `rejestr-vat nabycie-wnt`, `rejestr-vat nabycie-import`,
`rejestr-vat dowod-wdt` w CLI, a w oknie i na stronie „VAT-UE” trzy formularze
o tej samej funkcji (`uslugi.towary_ue`, reguła 4 `AGENTS.md`).
