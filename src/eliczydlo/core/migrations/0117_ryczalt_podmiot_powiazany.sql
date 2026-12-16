-- Ewidencja ryczałtu przyjmuje punkt 1b i punkt 4 (od 1.01.2027 r. z flagą podmiotu
-- powiązanego). Punkt 1b to najem, dzierżawa i własność intelektualna od podmiotu powiązanego
-- (art. 12 ust. 1 pkt 1 lit. b, stawka 17%). Punkt 4 ma próg 100 000 zł i od 2027 r.
-- 15% od nadwyżki dla podmiotu powiązanego. Flaga `podmiot_powiazany` stoi przy wierszu,
-- bo tylko człowiek wie, czy kontrahent jest podmiotem powiązanym; istniejące wiersze
-- dostają 0, a program tego nie zgaduje.
--
-- CHECK na `punkt` nie da się rozszerzyć przez ALTER, więc tabela jest odtwarzana: nowa
-- kopia z tymi samymi `id` (korekty wskazują `korygowany_id`), kopia danych, wymiana nazw
-- i odtworzenie indeksu oraz wyzwalaczy z migracji 0066. Więzy kluczy obcych wyłączone na
-- czas przebudowy, bo kolumna `korygowany_id` wskazuje wiersze tej samej tabeli.

PRAGMA foreign_keys = OFF;

BEGIN;

CREATE TABLE ryczalt_przychod_nowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data_wpisu TEXT NOT NULL,
    data_uzyskania TEXT NOT NULL,
    numer_dowodu TEXT NOT NULL CHECK (length(numer_dowodu) BETWEEN 1 AND 256),
    kwota TEXT NOT NULL,
    punkt TEXT NOT NULL CHECK (punkt IN ('1', '1b', '2', '2a', '2b', '3', '4', '5', '6', '7')),
    stawka_procent TEXT NOT NULL,
    korygowany_id INTEGER REFERENCES ryczalt_przychod (id),
    entity_id TEXT NOT NULL DEFAULT '',
    podmiot_powiazany INTEGER NOT NULL DEFAULT 0 CHECK (podmiot_powiazany IN (0, 1)),
    CHECK (
        (korygowany_id IS NULL AND CAST(kwota AS REAL) > 0)
        OR (korygowany_id IS NOT NULL AND CAST(kwota AS REAL) < 0)
    )
);

INSERT INTO ryczalt_przychod_nowa
    (id, data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent, korygowany_id,
     entity_id, podmiot_powiazany)
SELECT id, data_wpisu, data_uzyskania, numer_dowodu, kwota, punkt, stawka_procent, korygowany_id,
       entity_id, 0
  FROM ryczalt_przychod;

DROP TABLE ryczalt_przychod;
ALTER TABLE ryczalt_przychod_nowa RENAME TO ryczalt_przychod;

CREATE INDEX idx_ryczalt_przychod_data_uzyskania ON ryczalt_przychod (data_uzyskania);

CREATE TRIGGER trg_ryczalt_przychod_korekta_nie_koryguje_korekty
BEFORE INSERT ON ryczalt_przychod
WHEN NEW.korygowany_id IS NOT NULL
 AND EXISTS (
    SELECT 1 FROM ryczalt_przychod
     WHERE id = NEW.korygowany_id AND korygowany_id IS NOT NULL
 )
BEGIN
    SELECT RAISE(ABORT, 'ryczalt: korekty nie koryguje się korektą');
END;

CREATE TRIGGER trg_ryczalt_przychod_entity_id
AFTER INSERT ON ryczalt_przychod
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE ryczalt_przychod
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;

PRAGMA foreign_keys = ON;
