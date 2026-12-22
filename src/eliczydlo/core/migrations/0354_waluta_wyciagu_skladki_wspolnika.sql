-- Waluta salda wyciągu z pola :60F:/:60M: (bank/mt940.py). Wyciągi sprzed tej migracji dostają NULL: ich
-- waluty program nie zna, więc nie zgaduje „zł” (`bank.salda.kwota_z_waluta` pokazuje „w nieznanej walucie”).
ALTER TABLE bank_wyciag ADD COLUMN waluta TEXT
    CHECK (waluta IS NULL OR waluta GLOB '[A-Z][A-Z][A-Z]');
