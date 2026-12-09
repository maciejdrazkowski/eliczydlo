-- Sprzedaż w walucie obcej i nabywca zagraniczny (WDT, eksport, np I, np II).
--
-- Są dwa kursy NBP, każdy z własnej podstawy, i oba zatwierdza użytkownik
-- (program ich nie wpisuje sam):
--   * `kurs_nbp` (VAT): art. 31a ustawy o VAT, dzień poprzedzający powstanie
--     obowiązku podatkowego;
--   * `kurs_pit_nbp` (KPiR): art. 11a ust. 1 ustawy o PIT, dzień poprzedzający
--     dzień uzyskania przychodu.
-- Przy każdym kursie zapisujemy numer tabeli i datę jej publikacji. NULL w
-- `kurs_nbp` znaczy fakturę w PLN.
--
-- Nabywca zagraniczny nie ma NIP. `nabywca_rodzaj_id` mówi, czy `nabywca_nip`
-- to numer VAT UE (`vat_ue`), czy inny identyfikator spoza UE (`nr_id`).
-- `nabywca_kod_kraju` jest potrzebny do odtworzenia XML FA(3) z bazy
-- (`faktury.odtworz`); faktury sprzed tej migracji są krajowe.
-- `waluta` (`NOT NULL DEFAULT 'PLN'`) jest już w `faktura_sprzedazy` od migracji 0004,
-- więc tu jej nie dodajemy (drugi ADD COLUMN kończy się błędem `duplicate column`).
-- Podstawa w PLN po kursie KPiR (art. 11a PIT): przychód wpisywany do KPiR. Dla faktury
-- w PLN równa `netto`; faktury sprzed tej migracji mają NULL i czyta się `netto`.
ALTER TABLE faktura_sprzedazy ADD COLUMN netto_pln_kpir TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN kurs_nbp TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN tabela_nbp TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN data_publikacji_kursu TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN kurs_pit_nbp TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN tabela_pit_nbp TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN data_publikacji_pit_kursu TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN nabywca_kod_kraju TEXT NOT NULL DEFAULT 'PL';
ALTER TABLE faktura_sprzedazy ADD COLUMN nabywca_rodzaj_id TEXT NOT NULL DEFAULT 'nip'
    CHECK (nabywca_rodzaj_id IN ('nip', 'vat_ue', 'nr_id'));

-- Podstawy rejestru sprzedaży dla stawek zagranicznych, nazwy wprost wg K_xx
-- z `SprzedazWiersz` w JPK_V7M(3): K_11 poza terytorium kraju (np I i np II),
-- K_12 świadczenie z art. 100 ust. 1 pkt 4 (np II), K_21 WDT, K_22 eksport.
-- Że K_12 jest „w tym” względem K_11, wynika z sumy P_37, a nie z tekstu XSD.
-- Kwoty w złotych (po przeliczeniu kursem VAT z faktury).
ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN k_11 TEXT;
ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN k_12 TEXT;
ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN k_21 TEXT;
ALTER TABLE rejestr_vat_sprzedaz ADD COLUMN k_22 TEXT;
