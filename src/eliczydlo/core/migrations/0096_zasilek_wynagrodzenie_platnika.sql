-- Migracja 0096: przełącznik „płatnik pobiera wynagrodzenie” przy zasiłku chorobowym (313)
-- wypłacanym przez płatnika. Wynagrodzenie płatnika (DRA V.02) to 0,1 % kwoty prawidłowo
-- wypłaconych świadczeń (§ 1 rozporządzenia MPiPS z 14.12.1998, Dz.U. 1998 nr 153 poz. 1005,
-- wydanego na podstawie art. 3 ust. 2 u.s.u.s.), więc każdy zasiłek płatnika niesie decyzję.
--
-- Wiersze sprzed tej migracji dostają 0 (przed 0096 nie było pytania o wynagrodzenie). Zasiłek
-- wypłacany przez ZUS też ma 0, bo płatnik nie wypłaca kwoty, od której liczy się wynagrodzenie.
-- Jedną decyzję za miesiąc pilnuje usługa `uslugi.place`.

BEGIN;

ALTER TABLE nieobecnosc_zus_rsa ADD COLUMN pobiera_wynagrodzenie INTEGER NOT NULL DEFAULT 0
    CHECK (pobiera_wynagrodzenie IN (0, 1));

COMMIT;
