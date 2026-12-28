-- Koniec identyfikacji IOSS (art. 138e ustawy o VAT): od następnego miesiąca po nim nie ma obowiązku deklaracji
-- VIOSS-DO. `NULL` znaczy identyfikację nadal trwającą, więc zgłoszenia zapisane przed tą migracją działają jak dotąd.
-- Dzień zakończenia nie może być przed dniem zgłoszenia ani być zapisany bez zgłoszenia: pilnuje tego usługa,
-- bo tabela nie zna drugiej kolumny przy samym CHECK.
ALTER TABLE ioss_rejestracja ADD COLUMN data_zakonczenia TEXT
    CHECK (data_zakonczenia IS NULL OR date(data_zakonczenia) IS data_zakonczenia);
