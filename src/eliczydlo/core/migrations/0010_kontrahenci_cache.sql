-- Migracja 0010: cache adresów kontrahentów w module `kontrahenci`
-- (biała lista, GUS BIR1, CEIDG v3, VIES;
-- cache z datą). Zasilana przez `kontrahenci sprawdz {nip}` (dane z
-- białej listy VAT / GUS BIR1), odczytywana przez `jpk.pkpir` przy
-- generowaniu K_5B (
-- Krawędź `jpk -> kontrahenci` jest
-- jednostronna i wyłącznie do odczytu.
--
-- Jeden wiersz na NIP (najnowszy stan wypiera poprzedni — `zapisz`
-- robi UPSERT), `data_zapisu` dokumentuje, kiedy dane przyszły ze
-- źródła (cache z datą).

CREATE TABLE kontrahenci_cache (
    nip TEXT PRIMARY KEY,
    nazwa TEXT,
    adres TEXT NOT NULL,
    data_zapisu TEXT NOT NULL
);
