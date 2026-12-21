-- Migracja 0245: dostawa towarów, dla której podatnikiem jest nabywca (art. 17 ust. 1 pkt 5
-- ustawy o VAT). Zakup od podatnika bez siedziby i stałego miejsca prowadzenia działalności
-- w Polsce to faktura spoza KSeF (`zrodlo = 'poza_ksef'`), a VAT należny i naliczony wchodzą
-- do JPK_V7M po obu stronach rejestru.
--
-- Flaga `art17_dostawa` jest na fakturze zakupu. Kolumny importu usług (`podatek_import_pln`,
-- `prawo_do_odliczenia_importu`, `proporcja_odliczenia_importu`, `data_obowiazku`, `kurs_vat`,
-- `tabela_vat`, `netto_vat_pln`) niosą tu VAT z odwrotnego obciążenia: to ta sama para
-- faktura–VAT–prawo do odliczenia, więc nie dubluje się je w osobnych kolumnach. Import usług
-- i ten zakup rozróżnia flaga, nie nazwa kolumny.
--
-- Strona sprzedażowa (K_31/K_32 w SprzedazWiersz) leży w osobnej tabeli, jak import usług
-- w `rejestr_vat_import_uslug` (migracja 0050). Strona zakupowa to zwykły wiersz
-- `rejestr_vat_zakup` (K_42/K_43), więc JPK czyta obie strony z jednej faktury.

ALTER TABLE faktura_zakupu ADD COLUMN art17_dostawa INTEGER CHECK (art17_dostawa IS NULL OR art17_dostawa = 1);

-- Stawka VAT dostawy towaru wpisana przez człowieka: program nie zna klasyfikacji towaru,
-- więc stawki nie zgaduje. Dopuszczalne są stawki: podstawowa i obniżone z art. 41 ust. 1 i 2 ustawy.
ALTER TABLE faktura_zakupu ADD COLUMN art17_stawka TEXT CHECK (art17_stawka IS NULL OR art17_stawka IN ('23', '8', '5'));

CREATE TABLE rejestr_vat_dostawa_art17 (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL,                             -- 'YYYY-MM', wg obowiązku podatkowego
    faktura_zakupu_id INTEGER NOT NULL UNIQUE REFERENCES faktura_zakupu (id),
    kod_kraju_tin TEXT,                              -- KodKrajuNadaniaTIN: tylko numer VAT UE
    nr_kontrahenta TEXT NOT NULL,
    nazwa_kontrahenta TEXT NOT NULL,
    dowod_sprzedazy TEXT NOT NULL,
    data_wystawienia TEXT NOT NULL,
    data_sprzedazy TEXT,                             -- data dostawy, gdy różni się od wystawienia
    k_31 TEXT NOT NULL,                              -- podstawa dostawy z art. 17 ust. 1 pkt 5
    k_32 TEXT NOT NULL,                              -- podatek należny z tej dostawy
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX idx_rejestr_vat_dostawa_art17_okres ON rejestr_vat_dostawa_art17 (okres);

CREATE TRIGGER trg_rejestr_vat_dostawa_art17_entity_id
AFTER INSERT ON rejestr_vat_dostawa_art17
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE rejestr_vat_dostawa_art17
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
