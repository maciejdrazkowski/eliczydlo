# Terminarz

Moduł liczy terminy podatkowe, składkowe i rejestrowe na podstawie danych podmiotu. Nie zna
stawek ani kwot: rok bez wzoru albo bez stawki to odmowa w module, który liczy wartość.

## Co tu jest

- `model.py`: terminy miesięczne, kwartalne i roczne (zaliczka PIT `REGULA_ZALICZKA_PIT`, PIT-4R,
  VAT-UE, roczne KPiR `roczne_kpir`, informacja TPR JDG `tpr_jdg` i spółki `tpr_spolka`), terminy
  cykliczne (`wystapienia`), najbliższy termin
  (`najblizsze`) i przesuwanie na dzień roboczy (`przesun_na_dzien_roboczy`).
- Nazwy wg formy opodatkowania: `opis_formy(forma)` daje wzór zeznania (liniowy PIT-36L, skala PIT-36,
  ryczałt PIT-28) i nazwę wpłaty (ryczałt: „Ryczałt od przychodów ewidencjonowanych”). Forma spoza
  listy to odmowa. Zeznanie roczne układa `zeznanie_roczne_opis(rok, forma)`. Program nie podstawia
  PIT-36L za domyślnie: brak profilu wywołujący zgłasza jako brak (`roczne_kpir` dostaje `forma_zeznania=None`).
- dni terminów (dzień miesiąca albo liczba dni) czyta z rejestru reguł (`podatki/rejestr_regul.py`, zakres
  `ZAKRES_TERMINY`) na pierwszy dzień okresu, za który termin (`dzien_terminu`, `dni_na_wycene_spisu`). Część dat rocznych (np. 30.04, 20.05, 31.12, 14.01) i terminy VIU-DO/IOSS na koniec miesiąca są zapisane w `model.py`, a nie w rejestrze.
- `swieta.py`: Wielkanoc, święta ustawowe i ostatni dzień roboczy przed datą.
- `ics.py`: eksport terminów do pliku kalendarza (`buduj`).

## Zakończenie działalności

Po dniu `data_zakonczenia` z `[dzialalnosc]` terminy przestają wynikać z działalności. Zostają:

- zaliczka PIT za miesiąc zakończenia, płatna do 20. dnia następnego miesiąca; przy wpłatach kwartalnych zaliczka za kwartał, w którym działalność się skończyła: okres to miesiąc 3 tego kwartału (po końcu działalności też), termin 20. dnia miesiąca po kwartale;
- ZWUA do 7 dni od ostatniego dnia tytułu ubezpieczeń (`zus/kedu.py`, `termin_wyrejestrowania`);
- ZUA albo ZZA (ZZA, gdy umowa niesie tylko zdrowotną) do 7 dni od powstania obowiązku umowy z kodem tytułu, z przesunięciem z soboty i dnia wolnego na dzień roboczy (`uslugi/zus.py`, `terminy_zgloszen_zus`; umowa od 2.01.2027: 9.01 to sobota, termin 11.01.2027);
- wycena spisu z natury do 14 dni od jego zakończenia (`dni_na_wycene_spisu`, § 22 ust. 7 rozporządzenia, DU/2025/1299);
- DRA i JPK_V7 (V7M albo V7K) za okres z dniem zakończenia, w zwykłym terminie;
- płatnik: PIT-4R, PIT-11 i PIT-8AR najpóźniej w dniu zaprzestania, bez przesunięcia na dzień roboczy (art. 38 ust. 1b i art. 42g ust. 2 ustawy o PIT);
- zeznanie roczne (PIT-36L, PIT-36 albo PIT-28, wg formy z profilu) i JPK_PKPiR (ryczałt: JPK_EWP) za rok zakończenia do 30 kwietnia następnego roku.

Nie ma już miesięcznych zaliczek ani deklaracji za kolejne miesiące. Spis z natury na 31.12 i jego wycena
zostają na liście tylko wtedy, gdy 31.12 wypada przed dniem zakończenia. Wyliczenie robi `uslugi.skrzynka.terminy_podmiotu`, a tekst
dla okna i strony bierze `uslugi.zakonczenie.konsekwencje_zakonczenia`.
