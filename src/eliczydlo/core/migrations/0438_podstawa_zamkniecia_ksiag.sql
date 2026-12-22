-- Migracja 0438: podstawa zamknięcia ksiąg przy okresie obrotowym, który kończy się w połowie miesiąca.
--
-- Rok obrotowy to pełne miesiące kalendarzowe (art. 3 ust. 1 pkt 9 UoR), więc koniec w środku miesiąca
-- wymaga przyczyny, a nie tylko życzenia. Księgi zamyka się wtedy na dzień zdarzenia z art. 12 ust. 2
-- pkt 2–6 UoR, a rok podatkowy kończy się tego dnia (art. 8 ust. 6 CIT). Kolumna niesie tę przyczynę
-- przy okresie, żeby odczyt, dziennik i JPK widziały, dlaczego okres kończy się w połowie miesiąca.
--
-- Otwarcie likwidacji zamyka księgi osobną drogą (`zamkniecie_znane` w `uslugi.likwidacja`), więc nie ma
-- go na tej liście. NULL = brak podstawy: stare wiersze i okresy kończące się ostatniego dnia miesiąca.
--
-- Lista kodów jest w `eliczydlo.ksiegi.model.PODSTAWY_ZAMKNIECIA` i musi być taka sama jak w CHECK niżej.
-- Nowy kod to nowa migracja, nie wpis tylko w kodzie.

ALTER TABLE okres_obrotowy ADD COLUMN podstawa_zamkniecia TEXT
    CHECK (podstawa_zamkniecia IS NULL OR podstawa_zamkniecia IN (
        'zakonczenie_dzialalnosci',
        'przeksztalcenie',
        'przejecie_jednostki',
        'podzial_lub_polaczenie',
        'ogloszenie_upadlosci'));
