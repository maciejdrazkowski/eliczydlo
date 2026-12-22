-- Dekret różnicy kursowej przy zapłacie zobowiązania w walucie obcej wiąże się z dekretem tej zapłaty.
-- Bez wiązania storno zapłaty zdejmowało rozliczenie rozrachunku, ale różnica zostawała w księgach, a ponowne
-- domknięcie tej samej pozycji wyciągu księgowało ją drugi raz. Wiersz powstaje w tej samej transakcji co dekret
-- różnicy, więc zapłata i jej różnica są jednym faktem. Zapłaty sprzed tej migracji nie mają wiersza: program nie
-- zgaduje dekretu różnicy po kwocie, tylko mówi, że trzeba go stornować osobno.
CREATE TABLE dekret_roznicy_zaplaty (
    dekret_roznicy_id INTEGER PRIMARY KEY REFERENCES dekret (id),
    -- Jedna zapłata ma co najwyżej jedną różnicę kursową. Bez UNIQUE storno zapłaty nie wiedziałby, którą różnicę zdjąć.
    dekret_zaplaty_id INTEGER NOT NULL UNIQUE REFERENCES dekret (id),
    utworzono TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER trg_dekret_roznicy_zaplaty_entity_id
AFTER INSERT ON dekret_roznicy_zaplaty
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE dekret_roznicy_zaplaty
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
