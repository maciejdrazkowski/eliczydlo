-- Migracja 0468: wycofanie dostawy z art. 17. Dowód wywozu i stawkę krajową WDT z przemieszczenia daje migracja 0424.
-- Same kolumny dopisane: wiersze sprzed migracji mają w nich NULL.

BEGIN;

-- Wycofanie dostawy z art. 17 ust. 1 pkt 5 (uwaga R006#4): wiersze sprzedaży i zakupu rejestru VAT oraz faktura
-- dostają znacznik anulowania z powodem i datą. Wiersze zostają (nie są kasowane), a JPK i KPiR ich nie liczą.
-- Storno kosztu w KPiR idzie osobnym wpisem. Faktura dostaje też zwolniony klucz `nr_ksef` (patrz
-- `rejestr_vat.towar_art17.anuluj_dostawe`), więc ta sama faktura może być wpisana ponownie.
ALTER TABLE rejestr_vat_dostawa_art17 ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);
ALTER TABLE rejestr_vat_dostawa_art17 ADD COLUMN anulowano_data TEXT
    CHECK (anulowano_data IS NULL OR length(anulowano_data) = 10);

ALTER TABLE rejestr_vat_zakup ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);
ALTER TABLE rejestr_vat_zakup ADD COLUMN anulowano_data TEXT
    CHECK (anulowano_data IS NULL OR length(anulowano_data) = 10);

ALTER TABLE faktura_zakupu ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);
ALTER TABLE faktura_zakupu ADD COLUMN anulowano_data TEXT
    CHECK (anulowano_data IS NULL OR length(anulowano_data) = 10);

-- Storno kosztu wycofanego zakupu (`kpir.model.zaksieguj_storno_zakupu`) wskazuje fakturę zakupu tą kolumną, a nie
-- przez `zrodlo_typ`: wpis zakupu ma `zrodlo_typ = 'faktura_zakupu'`, a storno zostaje `dowod_wewnetrzny`. Dzięki temu
-- odczyty księgowania zakupu po `zrodlo_typ` nie biorą storna za zakup. JPK_PKPiR bierze z tej faktury kontrahenta.
-- Jedno storno na fakturę: indeks częściowy, bo wiersze bez storna mają NULL.
ALTER TABLE kpir_wpis ADD COLUMN storno_faktury_zakupu_id INTEGER REFERENCES faktura_zakupu (id);
CREATE UNIQUE INDEX uq_kpir_storno_faktury_zakupu ON kpir_wpis (storno_faktury_zakupu_id)
    WHERE storno_faktury_zakupu_id IS NOT NULL;

COMMIT;
