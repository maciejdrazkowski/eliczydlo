-- Stan cywilny podatnika za rok (art. 27f ust. 2 pkt 1 ustawy o PIT) i dochód małżonka rozliczającego się
-- osobno (art. 27f ust. 2a). Od nich zależy próg ulgi na dzieci, więc program bez nich nie liczy ulgi.
-- Wartości stanu to te same napisy co `pit36_xml.STANY_CYWILNE`.
-- NULL to brak wpisu: ulga na dzieci bez stanu odmawia, a program nie zgaduje progu.
-- Dochód i składki małżonka osobno idą w groszach, jak pozostałe kwoty małżonka (migracja 0120).
-- Brak NOT NULL i DEFAULT jest celowy, tak jak w 0373. Istniejące wiersze dostają NULL.
ALTER TABLE zeznanie_pit36_dane ADD COLUMN stan_cywilny TEXT
    CHECK (stan_cywilny IS NULL OR stan_cywilny IN ('malzenstwo_caly_rok', 'inny'));
ALTER TABLE zeznanie_pit36_dane ADD COLUMN malzonek_osobno_dochod_grosze INTEGER
    CHECK (malzonek_osobno_dochod_grosze IS NULL OR malzonek_osobno_dochod_grosze >= 0);
ALTER TABLE zeznanie_pit36_dane ADD COLUMN malzonek_osobno_skladki_grosze INTEGER
    CHECK (malzonek_osobno_skladki_grosze IS NULL OR malzonek_osobno_skladki_grosze >= 0);
