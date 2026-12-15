-- Migracja 0151: przyczyna z art. 11 ust. 2 ustawy zasiłkowej przy zasiłku chorobowym (313).
-- `brak` to zasiłek 80 % podstawy, `ciaza`, `dawca` i `wypadek_w_drodze` to 100 %. Wiersz 313 dostaje przyczynę
-- przy zapisie (`uslugi.place`, odmowa bez przyczyny); pozostałe kody zostają z NULL.
-- Wiersze sprzed migracji mają NULL, bo ich kwota powstała bez wpisu przyczyny.

BEGIN;

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN przyczyna_100 TEXT
    CHECK (przyczyna_100 IS NULL OR przyczyna_100 IN ('brak', 'ciaza', 'dawca', 'wypadek_w_drodze'));

COMMIT;
