-- NIP spółki przy zdarzeniu przekształcenia: NIP należy do zdarzenia, a nie do ustawienia, więc poprawa dnia go nie blokuje.
-- NULL znaczy, że spółki nie było w programie w chwili zapisu. Inne rodzaje zdarzeń NIP spółki nie dostają.
ALTER TABLE zdarzenie_podmiotu ADD COLUMN nip_spolki TEXT CHECK (nip_spolki IS NULL OR rodzaj = 'przeksztalcenie');

-- Wyzwalacze zdarzenia: ADD COLUMN ich nie zmienia, więc stare zdejmuje się i wkleja wynik wyzwalacze() z nową kolumną.
DROP TRIGGER trg_zdarzenie_podmiotu_zmiana;
DROP TRIGGER trg_zdarzenie_podmiotu_usun;
DROP TRIGGER trg_zdarzenie_podmiotu_podmiana_wstaw;
DROP TRIGGER trg_zdarzenie_podmiotu_podmiana_zmiana;
DROP TRIGGER trg_zdarzenie_podmiotu_cofa;
CREATE TRIGGER trg_zdarzenie_podmiotu_zmiana BEFORE UPDATE ON zdarzenie_podmiotu
WHEN NEW.id IS NOT OLD.id OR NEW.rodzaj IS NOT OLD.rodzaj OR NEW.data IS NOT OLD.data OR NEW.forma IS NOT OLD.forma OR NEW.kapital_gr IS NOT OLD.kapital_gr OR NEW.udzial_gr IS NOT OLD.udzial_gr OR NEW.oplaty_gr IS NOT OLD.oplaty_gr OR NEW.bilans IS NOT OLD.bilans OR NEW.cofa_id IS NOT OLD.cofa_id OR NEW.powod_cofniecia IS NOT OLD.powod_cofniecia OR NEW.utworzono IS NOT OLD.utworzono OR NEW.nip_spolki IS NOT OLD.nip_spolki
BEGIN SELECT RAISE(ABORT, 'baza.zapis_niezmienny|Tego wpisu nie zmienia się. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zdarzenie_podmiotu_usun BEFORE DELETE ON zdarzenie_podmiotu
BEGIN SELECT RAISE(ABORT, 'baza.zapis_nieusuwalny|Tego wpisu nie usuwa się.'); END;
CREATE TRIGGER trg_zdarzenie_podmiotu_podmiana_wstaw BEFORE INSERT ON zdarzenie_podmiotu
WHEN EXISTS (SELECT 1 FROM zdarzenie_podmiotu p WHERE (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zdarzenie_podmiotu_podmiana_zmiana BEFORE UPDATE ON zdarzenie_podmiotu
WHEN EXISTS (SELECT 1 FROM zdarzenie_podmiotu p WHERE p.id <> OLD.id AND (p.id = NEW.id OR (p.cofa_id = NEW.cofa_id)))
BEGIN SELECT RAISE(ABORT, 'baza.podmiana|Zapis zamieniający chroniony wpis nie przechodzi. Dopisz nowy wpis.'); END;
CREATE TRIGGER trg_zdarzenie_podmiotu_cofa BEFORE INSERT ON zdarzenie_podmiotu
WHEN NEW.cofa_id IS NOT NULL AND EXISTS (SELECT 1 FROM zdarzenie_podmiotu o WHERE o.id = NEW.cofa_id AND o.cofa_id IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'baza.cofa_niezgodne|Cofa się wpis, który sam jest cofnięciem.'); END;
