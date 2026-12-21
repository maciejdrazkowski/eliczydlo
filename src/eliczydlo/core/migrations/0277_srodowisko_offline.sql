-- Środowisko KSeF, w którym faktura została wystawiona offline. Dosyłka wysyła ją
-- tylko tam: bez zapisanego środowiska nie wie, dokąd posłać. Wiersze sprzed tej
-- migracji zostają NULL, a dosyłka odmawia ich bez decyzji właściciela.
ALTER TABLE faktura_sprzedazy ADD COLUMN srodowisko_offline TEXT;
