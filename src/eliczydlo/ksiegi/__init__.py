"""Księgi rachunkowe (handlowe).

Moduł symetryczny do `eliczydlo.kpir`: `kpir` prowadzi podatkową księgę
przychodów i rozchodów osoby fizycznej, `ksiegi` prowadzi księgi
rachunkowe z zapisem dwustronnym. Oba tory są ROZŁĄCZNE i żaden nie
importuje drugiego — rozgałęzienie po formie prawnej podmiotu żyje w
warstwie usług i w nawigacji, nigdy jako `if spółka` wewnątrz modułu
domenowego.

Podział na pliki:

* `model` — typy wspólne, przeliczanie kwot na grosze i okres obrotowy
  (para dat, nie rok jako liczba);
* `plan_kont` — konta, seed startowy, walidacja spójności;
* `dziennik` — dekret, zapis, niezmienniczość Wn = Ma i storno czerwone;
* `ksiega_glowna` — zapisy konta chronologicznie, z saldem narastającym;
* `obroty_salda` — zestawienie obrotów i sald z podwójną kontrolą sum;
* `eksport` — deterministyczne zrzuty CSV do `dane/eksport/`;
* `rozrachunki` — analityka po NIP-ie, rozliczanie częściowe, wiekowanie;
* `dekretacja` — schemat dekretu jako dane, most dokument → dekret,
  storno przy korekcie;
* `bilans_otwarcia` — pierwszy dekret spółki, kapitał zakładowy, salda
  kont kapitałów;
* `amortyzacja` — druga stawka (bilansowa) obok podatkowej, plan odpisów
  i miesięczny dekret amortyzacji;
* `polityka` — polityka rachunkowości jako wersjonowany wiersz z datą
  obowiązywania i uchwałą organu zatwierdzającego;
* `zamkniecie` — przeksięgowanie wyniku, pieczęć okresu, twardość
  zamknięcia;
* `sprawozdanie` — mapowanie konto → pozycja jako dane (plik
  `sprawozdanie_zal5.csv`), bilans i RZiS z kontrolą aktywa = pasywa.

`model`, `plan_kont`, `dziennik`, `rozrachunki`, `dekretacja`,
`bilans_otwarcia`, `amortyzacja`, `polityka` i `zamkniecie` PISZĄ do
bazy; `ksiega_glowna`, `obroty_salda`, `sprawozdanie` i `eksport`
wyłącznie z niej czytają i nie mają ani
jednej własnej tabeli. To nie jest podział
estetyczny: księga główna zmaterializowana obok dziennika ma dwa źródła
prawdy i rozjeżdża się przy pierwszym stornie, bo korekta musi wtedy
trafić w dwa miejsca. Z tego samego powodu `dekretacja` nie zakłada
własnej tabeli powiązań dokumentu z dekretem — wskazanie
`dekret.dokument_id` istnieje od migracji 0033.

Nazwa `dziennik` jest tu w znaczeniu księgowym (dziennik księgowań), a
nie w znaczeniu `eliczydlo.core.dziennik` (dziennik zdarzeń
technicznych). Moduły tego pakietu importują ten drugi jako
`core_dziennik`, żeby nikt nie pomylił ich przy czytaniu.
"""
