-- Migracja 0468: dowód wywozu i stawka krajowa WDT z przemieszczenia oraz wycofanie dostawy z art. 17.
-- Same kolumny dopisane: wiersze sprzed migracji mają w nich NULL.

BEGIN;

-- Dowód wywozu do WDT z przemieszczenia (art. 42 ust. 1 pkt 2 i ust. 14 ustawy o VAT). Wpisuje się po fakcie, a WDT
-- bez dowodu w terminie wchodzi ze stawką krajową w okresie następnym (art. 42 ust. 12). NULL dla wszystkich
-- rodzajów poza WDT i dla WDT bez dowodu.
ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN dowod_wywozu_data TEXT
    CHECK (dowod_wywozu_data IS NULL OR length(dowod_wywozu_data) = 10);
ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN dowod_wywozu_dokument TEXT
    CHECK (dowod_wywozu_dokument IS NULL OR length(trim(dowod_wywozu_dokument)) > 0);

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

-- Stawka krajowa WDT z przemieszczenia (uwaga R006#5, art. 42 ust. 12 ustawy o VAT). Program jej nie zna: podaje ją
-- użytkownik (`rejestr-vat przemieszczenie-stawka`). Potrzebna dopiero w okresie, w którym dostawa wchodzi ze stawką krajową.
-- Wiersze WNT i wylaczenia zostają NULL; sprawdza to kod (`rejestr_vat.przemieszczenia.zapisz_stawke_krajowa`).
ALTER TABLE rejestr_vat_przemieszczenie ADD COLUMN stawka_krajowa TEXT
    CHECK (stawka_krajowa IS NULL OR stawka_krajowa IN ('23', '8', '5'));

-- Storno kosztu wycofanego zakupu (`kpir.model.zaksieguj_storno_zakupu`) wskazuje fakturę zakupu tą kolumną, a nie
-- przez `zrodlo_typ`: wpis zakupu ma `zrodlo_typ = 'faktura_zakupu'`, a storno zostaje `dowod_wewnetrzny`. Dzięki temu
-- odczyty księgowania zakupu po `zrodlo_typ` nie biorą storna za zakup. JPK_PKPiR bierze z tej faktury kontrahenta.
-- Jedno storno na fakturę: indeks częściowy, bo wiersze bez storna mają NULL.
ALTER TABLE kpir_wpis ADD COLUMN storno_faktury_zakupu_id INTEGER REFERENCES faktura_zakupu (id);
CREATE UNIQUE INDEX uq_kpir_storno_faktury_zakupu ON kpir_wpis (storno_faktury_zakupu_id)
    WHERE storno_faktury_zakupu_id IS NOT NULL;

COMMIT;
