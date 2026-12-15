-- Uzasadnienie korekty deklaracji z nadpłatą ponad próg z art. 81 § 2b OP.
-- Pisemne uzasadnienie nie trafia do pliku XML, więc dowód, że było, siedzi
-- w bazie przy korekcie, którą program przygotował. Jedna tabela dla zeznania
-- PIT-36L i obu JPK VAT: przepis jest jeden.
CREATE TABLE IF NOT EXISTS uzasadnienie_korekty (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('PIT-36L', 'JPK_V7M', 'JPK_V7K')),
    okres TEXT NOT NULL,
    nadplata TEXT NOT NULL,
    uzasadnienie TEXT NOT NULL CHECK (length(trim(uzasadnienie)) > 0),
    zapisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
