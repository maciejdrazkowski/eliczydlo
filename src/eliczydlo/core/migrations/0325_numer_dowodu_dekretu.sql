-- Numer i data dowodu księgowego przy dekrecie bez dokumentu w kartotece (UoR art. 23 ust. 2 pkt 2).
-- Dekret z `dokument_id` bierze numer i datę z kartoteki, więc ręczny wpis obok niego jest odmową:
-- dwa numery tego samego dowodu rozjechałyby się przy pierwszej kontroli.
-- Oba pola zamraża `trg_dekret_zatwierdzony_niezmienny` (przepisany niżej z migracji 0293), tak jak numer
-- i kwoty: dowód zapisu po zatwierdzeniu się nie zmienia, poprawkę wprowadza się stornem.

BEGIN;

ALTER TABLE dekret ADD COLUMN numer_dowodu TEXT
    CHECK (numer_dowodu IS NULL OR TRIM(numer_dowodu) <> '');

ALTER TABLE dekret ADD COLUMN data_dowodu TEXT;

CREATE TRIGGER IF NOT EXISTS trg_dekret_dowod_z_kartoteki_bez_wpisu
BEFORE INSERT ON dekret
WHEN NEW.dokument_id IS NOT NULL
 AND (NEW.numer_dowodu IS NOT NULL OR NEW.data_dowodu IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT, 'Dekret ma dokument w kartotece: numer i datę dowodu bierze się z kartoteki, nie z wpisu ręcznego (UoR art. 23 ust. 2 pkt 2).');
END;

CREATE TRIGGER IF NOT EXISTS trg_dekret_data_dowodu_wymaga_numeru
BEFORE INSERT ON dekret
WHEN NEW.data_dowodu IS NOT NULL AND NEW.numer_dowodu IS NULL
BEGIN
    SELECT RAISE(ABORT, 'Data dowodu bez numeru dowodu: data bez numeru nie wskazuje, którego dowodu dotyczy.');
END;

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
    AND NEW.numer_dowodu IS OLD.numer_dowodu
    AND NEW.data_dowodu IS OLD.data_dowodu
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
