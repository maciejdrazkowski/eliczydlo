-- Waluta salda wyciągu z pola :60F:/:60M: (bank/mt940.py). Wyciągi sprzed tej migracji dostają NULL: ich
-- waluty program nie zna, więc nie zgaduje „zł” (`bank.salda.kwota_z_waluta` pokazuje „w nieznanej walucie”).
ALTER TABLE bank_wyciag ADD COLUMN waluta TEXT
    CHECK (waluta IS NULL OR waluta GLOB '[A-Z][A-Z][A-Z]');

-- Składki wspólnika spółki cywilnej za miesiąc, wpisane przez człowieka (art. 30c ust. 2 ustawy o PIT):
-- społeczne (pkt 1) i zdrowotna zapłacona (pkt 2, limit roczny liczy `podatki.wspolnicy`). Zero też trzeba
-- wpisać: brak wiersza za miesiąc od stycznia to odmowa zaliczki, nie zero.
CREATE TABLE IF NOT EXISTS skladki_wspolnika_spolki (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wspolnik_id INTEGER NOT NULL REFERENCES wspolnik_spolki (id),
    miesiac TEXT NOT NULL CHECK (miesiac GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    spoleczne_grosze INTEGER NOT NULL CHECK (spoleczne_grosze >= 0),
    zdrowotna_grosze INTEGER NOT NULL CHECK (zdrowotna_grosze >= 0),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (wspolnik_id, miesiac)
);

-- Znacznik podmiotu na każdym wierszu (migracja 0016): wyzwalacz wpisuje go sam.
CREATE TRIGGER IF NOT EXISTS trg_skladki_wspolnika_spolki_entity_id
AFTER INSERT ON skladki_wspolnika_spolki
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE skladki_wspolnika_spolki
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Składki odliczone od dochodu w zaliczce. Zaliczki sprzed tej migracji dostają 0: liczono je bez odliczenia,
-- i tak też są opisane. Ich poprawa idzie przez cofnięcie i ponowne liczenie.
ALTER TABLE zaliczka_wspolnika ADD COLUMN odliczona_spoleczne_grosze INTEGER NOT NULL DEFAULT 0
    CHECK (odliczona_spoleczne_grosze >= 0);
ALTER TABLE zaliczka_wspolnika ADD COLUMN odliczona_zdrowotna_grosze INTEGER NOT NULL DEFAULT 0
    CHECK (odliczona_zdrowotna_grosze >= 0);
