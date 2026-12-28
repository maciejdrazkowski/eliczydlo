-- Migracja 0499: wycofanie importu usług po zapisie. Import wpisany z pomyłką dostaje znacznik anulowania,
-- tak jak wiersze dostaw z art. 17 (0368 i rejestr_vat_dostawa_art17), a wiersz się nie kasuje, bo JPK mógł już pójść.
-- Wiersze zapisane przed migracją dostają NULL, czyli są aktywne; program nie zgaduje, że były wycofane.

ALTER TABLE rejestr_vat_import_uslug ADD COLUMN anulowany_powod TEXT
    CHECK (anulowany_powod IS NULL OR length(trim(anulowany_powod)) > 0);
ALTER TABLE rejestr_vat_import_uslug ADD COLUMN anulowano_data TEXT;
