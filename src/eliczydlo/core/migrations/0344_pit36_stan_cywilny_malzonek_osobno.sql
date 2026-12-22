-- Migracja 0344: stan cywilny podatnika, sposób zaliczek małżonka i dochód małżonka rozliczającego się
-- osobno w zeznaniu PIT-36 (tabela `zeznanie_pit36_dane`, migracja 0120).
--
-- Próg ulgi na dzieci (art. 27f ust. 2 pkt 1 lit. a) to 112 000 zł łącznie dla podatnika i małżonka
-- pozostających w związku małżeńskim przez cały rok, także wtedy, gdy rozliczają się osobno. Program musi
-- więc znać stan cywilny oraz dochód i składki małżonka przy każdym rozliczeniu. Sposób zaliczek małżonka
-- idzie do pozycji P_53 albo P_55 przy wspólnym rozliczeniu (art. 44 ust. 3g i 6b).
--
-- Nowe kolumny są NULL dla istniejących wierszy. Program nie zgaduje: zeznanie z ulgą na dzieci odmawia,
-- dopóki stan cywilny nie zostanie wpisany, a wspólne rozliczenie odmawia bez sposobu zaliczek małżonka.

ALTER TABLE zeznanie_pit36_dane ADD COLUMN stan_cywilny TEXT
    CHECK (stan_cywilny IS NULL OR stan_cywilny IN ('malzenstwo_caly_rok', 'inny'));

ALTER TABLE zeznanie_pit36_dane ADD COLUMN malzonek_sposob_zaliczek TEXT
    CHECK (malzonek_sposob_zaliczek IS NULL OR malzonek_sposob_zaliczek IN ('miesieczne', 'kwartalne', 'uproszczone'));

ALTER TABLE zeznanie_pit36_dane ADD COLUMN malzonek_osobno_dochod_grosze INTEGER
    CHECK (malzonek_osobno_dochod_grosze IS NULL OR malzonek_osobno_dochod_grosze >= 0);

ALTER TABLE zeznanie_pit36_dane ADD COLUMN malzonek_osobno_skladki_grosze INTEGER
    CHECK (malzonek_osobno_skladki_grosze IS NULL OR malzonek_osobno_skladki_grosze >= 0);
