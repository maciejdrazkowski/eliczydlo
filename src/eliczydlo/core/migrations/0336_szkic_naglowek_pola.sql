-- Migracja 0336: pola nagłówka faktury sprzedaży, które przerwany szkic nie zapisywał.
--
-- Kreator przy wznowieniu wypełnia formularz z tego, co zapisano w `faktura_sprzedazy` przed wysyłką
-- (`faktury.wystaw`). Miejsce wystawienia, termin płatności, rozliczenie przez nabywcę, numer VAT UE
-- ostatniego i kraj zwolnienia SME nie miały kolumn, więc wznowienie wstawiało dzisiejsze albo puste
-- wartości. NULL w starych wierszach znaczy „nie zapisano”, a nie „brak”: wznowienie wtedy to pokazuje
-- i nie uzupełnia pola zgadywaniem.

ALTER TABLE faktura_sprzedazy ADD COLUMN miejsce_wystawienia TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN termin_platnosci TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN nabywca_rozlicza_podatek TEXT
    CHECK (nabywca_rozlicza_podatek IS NULL OR nabywca_rozlicza_podatek IN ('tak', 'nie'));
ALTER TABLE faktura_sprzedazy ADD COLUMN vat_ue_ostatni TEXT;
ALTER TABLE faktura_sprzedazy ADD COLUMN zwolnienie_sme_kraj TEXT;

-- C030#6 (JPK_KR_PD): korekty przychodu niepodatkowego i kosztu spoza ksiąg idą do właściwego pola RPD.
-- `charakter` dotyczy przychodu niepodatkowego: 'trwaly' idzie do K_1 (przychody zwolnione), 'przejsciowy'
-- do K_2 (przychody niepodlegające opodatkowaniu w roku bieżącym). NULL = wiersz sprzed tej migracji,
-- którego charakteru program nie zna; generator wpisuje go do K_2 z ostrzeżeniem.
-- `rok_ujecia_w_ksiegach` dotyczy kosztu spoza ksiąg: rok ujęcia w księgach lat ubiegłych idzie do K_6,
-- NULL zostaje w K_8. Rok musi być wcześniejszy niż rok początku okresu (sprawdza `podatki.cit`).
ALTER TABLE roznica_podatkowa ADD COLUMN charakter TEXT
    CHECK (charakter IS NULL OR charakter IN ('trwaly', 'przejsciowy'));
ALTER TABLE roznica_podatkowa ADD COLUMN rok_ujecia_w_ksiegach INTEGER
    CHECK (rok_ujecia_w_ksiegach IS NULL OR rok_ujecia_w_ksiegach BETWEEN 1990 AND 9999);

-- C030#9 (JPK_KR_PD): okres po zmianie roku obrotowego i początek przyjętego roku obrotowego.
-- `pierwszy_po_zmianie_roku` = 1 dopuszcza okres dłuższy niż 12 miesięcy, najwyżej 23 (art. 3 ust. 1 pkt 9
-- UoR; art. 8 ust. 3 CIT). NULL = okres nie oznaczony (stare wiersze).
-- `poczatek_roku_obrotowego` to początek przyjętego roku obrotowego, od którego liczy się „drugą połowę
-- roku” pierwszego okresu spółki. NULL = 1 stycznia.
ALTER TABLE okres_obrotowy ADD COLUMN pierwszy_po_zmianie_roku INTEGER
    CHECK (pierwszy_po_zmianie_roku IS NULL OR pierwszy_po_zmianie_roku IN (0, 1));
ALTER TABLE okres_obrotowy ADD COLUMN poczatek_roku_obrotowego TEXT
    CHECK (poczatek_roku_obrotowego IS NULL OR date(poczatek_roku_obrotowego) IS poczatek_roku_obrotowego);
