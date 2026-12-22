-- Migracja 0293: zatwierdzony dekret idzie za swoją datą, gdy okres obrotowy zostaje skrócony.
--
-- Otwarcie likwidacji kończy rok obrotowy dniem przed otwarciem (UoR art. 12 ust. 2 pkt 6), a wpisuje się je
-- często po fakcie. Zapisy zatwierdzone po tym dniu należą do okresu likwidacji. Wyzwalacz z 0033 nie dopuszczał
-- żadnej zmiany poza stornem, więc jeden taki zapis blokował otwarcie na zawsze: daty zapisu nie wolno zmienić,
-- a storno dziedziczy datę.
--
-- Druga dopuszczona zmiana to sam `okres_id`, i tylko gdy data operacji leży w nowym okresie, a poza dotychczasowym.
-- Numer, data, kwoty, opis i dowód zostają bez zmian, więc treść zapisu się nie zmienia (UoR art. 23 ust. 1).

BEGIN;

DROP TRIGGER trg_dekret_zatwierdzony_niezmienny;

CREATE TRIGGER trg_dekret_zatwierdzony_niezmienny
BEFORE UPDATE ON dekret
WHEN OLD.status IN ('zatwierdzony', 'stornowany')
 AND NOT (
        NEW.numer = OLD.numer
    AND NEW.data_operacji = OLD.data_operacji
    AND NEW.data_zaksiegowania = OLD.data_zaksiegowania
    AND NEW.opis = OLD.opis
    AND NEW.rodzaj = OLD.rodzaj
    AND NEW.dokument_id IS OLD.dokument_id
    AND NEW.storno_do_dekretu_id IS OLD.storno_do_dekretu_id
    AND NEW.zatwierdzono_ts IS OLD.zatwierdzono_ts
    AND NEW.utworzono_ts = OLD.utworzono_ts
    AND NEW.entity_id = OLD.entity_id
    AND NEW.osoba_odpowiedzialna IS OLD.osoba_odpowiedzialna
    AND NEW.typ_dowodu IS OLD.typ_dowodu
    AND NEW.uzasadnienie_dowodu IS OLD.uzasadnienie_dowodu
    AND NEW.wykaz_dowodow IS OLD.wykaz_dowodow
    AND (
        (NEW.status = 'stornowany' AND OLD.status = 'zatwierdzony' AND NEW.okres_id = OLD.okres_id)
        OR (
            NEW.status = OLD.status
            AND NEW.okres_id <> OLD.okres_id
            AND EXISTS (SELECT 1 FROM okres_obrotowy AS n
                         WHERE n.id = NEW.okres_id AND n.status = 'otwarty'
                           AND OLD.data_operacji BETWEEN n.data_od AND n.data_do)
            AND NOT EXISTS (SELECT 1 FROM okres_obrotowy AS s
                             WHERE s.id = OLD.okres_id AND OLD.data_operacji BETWEEN s.data_od AND s.data_do)
        )
    )
 )
BEGIN
    SELECT RAISE(ABORT,
        'Zatwierdzonego dekretu nie wolno zmienić. Dopuszczalne jest tylko oznaczenie go jako stornowanego albo przypisanie do okresu, w którym leży jego data, gdy dotychczasowy okres został skrócony. Poprawkę treści wprowadza się osobnym dekretem storna, żeby księga pokazywała, co było zaksięgowane pierwotnie i czym to poprawiono.');
END;

COMMIT;
