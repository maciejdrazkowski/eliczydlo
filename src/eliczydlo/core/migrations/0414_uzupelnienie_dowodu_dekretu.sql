-- Uzupełnienie numeru, daty i typu dowodu dekretu, który już jest zatwierdzony (UoR art. 21 ust. 1 pkt 1,
-- art. 23 ust. 2 pkt 2). Dekret bez numeru dowodu (albo z typem bez numeru) nie ma skąd wziąć dowodu, a JPK_KR_PD
-- go odmawia; zamknięty rok nie daje się otworzyć z powrotem, więc potrzebna jest droga naprawy dla danych już zapisanych.
--
-- Zatwierdzonego dekretu nie zmienia `trg_dekret_zatwierdzony_niezmienny` (migracja 0325), więc uzupełnienie
-- idzie do osobnej tabeli, a nie obchodzi wyzwalacza. Wiersz nie zmienia kwot, kont ani dat dekretu. Jest dopisywany
-- raz na dekret, nie zmienia się i nie kasuje się go. Każde uzupełnienie ma wpis w `dziennik_zdarzen`.
--
-- Kolumna jest pusta, gdy pole dekretu już ma wartość: uzupełnienie wypełnia tylko pola puste. Widok `dekret_dowod`
-- zlicza pola dekretu z uzupełnieniem, więc odczyty (JPK, księgi, storno) widzą jeden dowód.

BEGIN;

CREATE TABLE dekret_uzupelnienie_dowodu (
    id INTEGER PRIMARY KEY,
    dekret_id INTEGER NOT NULL UNIQUE REFERENCES dekret(id),
    numer_dowodu TEXT CHECK (numer_dowodu IS NULL OR TRIM(numer_dowodu) <> ''),
    data_dowodu TEXT,
    typ_dowodu TEXT CHECK (typ_dowodu IS NULL OR typ_dowodu IN (
        'zewnetrzny_obcy', 'zewnetrzny_wlasny', 'wewnetrzny',
        'zbiorczy', 'zastepczy', 'rozliczeniowy', 'korygujacy'
    )),
    dziennik_zdarzen_id INTEGER NOT NULL REFERENCES dziennik_zdarzen(id),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (numer_dowodu IS NOT NULL OR data_dowodu IS NOT NULL OR typ_dowodu IS NOT NULL)
);

-- Pole, które dekret ma już wypełnione, nie dostaje wartości z uzupełnienia; dekret z dokumentem w kartotece
-- bierze dowód z kartoteki, a roboczy poprawia się wprost.
CREATE TRIGGER trg_uzupelnienie_dowodu_tylko_puste_pola
BEFORE INSERT ON dekret_uzupelnienie_dowodu
WHEN EXISTS (
    SELECT 1 FROM dekret AS d
     WHERE d.id = NEW.dekret_id
       AND (
            (NEW.numer_dowodu IS NOT NULL AND d.numer_dowodu IS NOT NULL)
         OR (NEW.data_dowodu IS NOT NULL AND d.data_dowodu IS NOT NULL)
         OR (NEW.typ_dowodu IS NOT NULL AND d.typ_dowodu IS NOT NULL)
         OR d.dokument_id IS NOT NULL
         OR d.status NOT IN ('zatwierdzony', 'stornowany')
       )
)
BEGIN
    SELECT RAISE(ABORT, 'Uzupełnienie dowodu wypełnia tylko puste pola zatwierdzonego dekretu bez dokumentu w kartotece.');
END;

-- Wyjątek jest wąski, jak w 0211 i 0372: wolno wpisać tylko pusty znacznik podmiotu, reszta wiersza zostaje bez zmian.
CREATE TRIGGER trg_uzupelnienie_dowodu_bez_zmian
BEFORE UPDATE ON dekret_uzupelnienie_dowodu
WHEN NOT (
    OLD.entity_id = ''
    AND NEW.entity_id <> ''
    AND NEW.id IS OLD.id
    AND NEW.dekret_id IS OLD.dekret_id
    AND NEW.numer_dowodu IS OLD.numer_dowodu
    AND NEW.data_dowodu IS OLD.data_dowodu
    AND NEW.typ_dowodu IS OLD.typ_dowodu
    AND NEW.dziennik_zdarzen_id IS OLD.dziennik_zdarzen_id
)
BEGIN
    SELECT RAISE(ABORT, 'Uzupełnienia dowodu nie zmienia się: zostaje jako ślad tego, co uzupełniono i kiedy.');
END;

CREATE TRIGGER trg_dekret_uzupelnienie_dowodu_entity_id
AFTER INSERT ON dekret_uzupelnienie_dowodu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dekret_uzupelnienie_dowodu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

CREATE TRIGGER trg_uzupelnienie_dowodu_bez_usuwania
BEFORE DELETE ON dekret_uzupelnienie_dowodu
BEGIN
    SELECT RAISE(ABORT, 'Uzupełnienia dowodu nie usuwa się: zostaje jako ślad.');
END;

-- Dowód dekretu z uzupełnieniem: pole dekretu, a gdy jest puste, pole uzupełnienia.
CREATE VIEW dekret_dowod AS
SELECT d.id AS dekret_id,
       COALESCE(d.numer_dowodu, u.numer_dowodu) AS numer_dowodu,
       COALESCE(d.data_dowodu, u.data_dowodu) AS data_dowodu,
       COALESCE(d.typ_dowodu, u.typ_dowodu) AS typ_dowodu
  FROM dekret AS d
  LEFT JOIN dekret_uzupelnienie_dowodu AS u ON u.dekret_id = d.id;

COMMIT;
