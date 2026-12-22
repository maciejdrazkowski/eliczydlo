-- Złożenie informacji kwartalnej SME (art. 113b ust. 14 i 15 ustawy o VAT), odnotowane przez człowieka.
-- Program nie wysyła informacji do e-Urzędu Skarbowego (ust. 18), więc wpis to oświadczenie: rok, kwartał
-- i dzień złożenia. Pozycja kwartału znika ze Skrzynki po wpisie. Jeden wpis na kwartał; korekty informacji
-- program nie modeluje.
CREATE TABLE IF NOT EXISTS sme_informacja_zlozona (
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2999),
    kwartal INTEGER NOT NULL CHECK (kwartal BETWEEN 1 AND 4),
    data_zlozenia TEXT NOT NULL CHECK (date(data_zlozenia) IS data_zlozenia),
    entity_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (rok, kwartal)
);

CREATE TRIGGER IF NOT EXISTS trg_sme_informacja_zlozona_entity_id
AFTER INSERT ON sme_informacja_zlozona
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE sme_informacja_zlozona
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
