-- Wspólnik spółki cywilnej i jego udział w dochodzie (art. 8 ust. 1 ustawy o PIT). Udział to
-- ułamek zwykły, a nie procent, bo jedna trzecia nie ma skończonego zapisu w procentach, a suma
-- udziałów musi wyjść dokładnie 1. Program nie zgaduje udziałów: wpisuje je człowiek, a suma jest
-- sprawdzana przy liczeniu zaliczek (`uslugi.spolka_cywilna.policz_zaliczki`). Forma opodatkowania
-- wspólnika (liniowy albo skala) jest jego wyborem, bo od niej zależy, czy jego przychody ze
-- spółki łączą się z innymi (art. 8 ust. 1a).

BEGIN;

CREATE TABLE IF NOT EXISTS wspolnik_spolki (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nazwa TEXT NOT NULL CHECK (length(trim(nazwa)) > 0),
    udzial_licznik INTEGER NOT NULL CHECK (udzial_licznik > 0),
    udzial_mianownik INTEGER NOT NULL CHECK (udzial_mianownik >= udzial_licznik),
    forma_opodatkowania TEXT NOT NULL CHECK (forma_opodatkowania IN ('liniowy', 'skala')),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Znacznik podmiotu na każdym wierszu (migracja 0016): wyzwalacz wpisuje go sam.
CREATE TRIGGER IF NOT EXISTS trg_wspolnik_spolki_entity_id
AFTER INSERT ON wspolnik_spolki
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE wspolnik_spolki
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
