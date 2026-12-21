-- Migracja 0253 (zeznanie PIT-36 i zaliczki uproszczone, art. 27f, art. 6 ust. 2, art. 44 ust. 6b ustawy o PIT).
--
-- Dziecko: dwie dane potrzebne do progu dochodu ulgi na dzieci. Samotne wychowywanie (art. 6 ust. 4c
-- i 4g) i orzeczenie z art. 26 ust. 7d (art. 27f ust. 2e). NULL to brak danej, a nie „nie”: program
-- odmawia tylko wtedy, gdy wynik zależy od brakującej danej. Wiersze sprzed tej migracji zostają z NULL.
--
-- Małżonek: składki społeczne małżonka w groszach (poz. 209 PIT-36). Dochód małżonka do podstawy
-- i do progu ulgi to dochód po tych składkach (art. 27f ust. 2a). NULL odmawia wspólnego zeznania.
--
-- Zaliczki uproszczone: od tej migracji dochód_r1 to dochód z zeznania złożonego w roku R-1 (za R-2),
-- a dochód_r2 z zeznania złożonego w roku R-2 (za R-3). Wpisane wcześniej kwoty opisywały lata o rok
-- za wczesne, więc się je czyści i podatnik wpisuje je od nowa.

ALTER TABLE zeznanie_pit36_dziecko ADD COLUMN samotnie_wychowuje INTEGER
    CHECK (samotnie_wychowuje IS NULL OR samotnie_wychowuje IN (0, 1));

ALTER TABLE zeznanie_pit36_dziecko ADD COLUMN ma_orzeczenie INTEGER
    CHECK (ma_orzeczenie IS NULL OR ma_orzeczenie IN (0, 1));

ALTER TABLE zeznanie_pit36_dane ADD COLUMN malzonek_skladki_spoleczne_grosze INTEGER
    CHECK (malzonek_skladki_spoleczne_grosze IS NULL OR malzonek_skladki_spoleczne_grosze >= 0);

UPDATE zaliczka_uproszczona_podstawa SET dochod_r1 = NULL, dochod_r2 = NULL;
