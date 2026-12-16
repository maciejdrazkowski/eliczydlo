-- Ulga na złe długi wierzyciela (art. 89a ust. 1 ustawy o VAT): zastosowana przez człowieka
-- dla faktury sprzedaży. Jeden wiersz na stawkę, bo korekta podstawy i podatku idzie do
-- kolumn tej stawki (K_15/K_16, K_17/K_18, K_19/K_20). Kwoty są dodatnie; w JPK wchodzą
-- ze znakiem minus w okresie `okres` (miesiąc, w którym upłynęło 90 dni od terminu).
CREATE TABLE IF NOT EXISTS rejestr_vat_zle_dlugi (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faktura_sprzedazy_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
    -- Stawka w rozumieniu `rejestr_vat.model._KOLUMNY_STAWKI`: '23', '8' albo '5'.
    stawka TEXT NOT NULL CHECK (stawka IN ('23', '8', '5')),
    okres TEXT NOT NULL CHECK (okres GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'),
    netto TEXT NOT NULL,
    vat TEXT NOT NULL,
    data_zastosowania TEXT NOT NULL CHECK (date(data_zastosowania) IS data_zastosowania),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (faktura_sprzedazy_id, stawka)
);

CREATE TRIGGER IF NOT EXISTS trg_rejestr_vat_zle_dlugi_entity_id
AFTER INSERT ON rejestr_vat_zle_dlugi
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_zle_dlugi
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
