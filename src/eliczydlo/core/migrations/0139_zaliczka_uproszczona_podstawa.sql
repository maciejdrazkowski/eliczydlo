-- Podstawa zaliczek uproszczonych (art. 44 ust. 6b ustawy o PIT) wpisana przez podatnika: dochód
-- z zeznania za rok poprzedni (dochod_r1) i za rok poprzedzający o dwa lata (dochod_r2), dla roku
-- podatkowego, którego zaliczki ta podstawa liczy. Kwoty to tekst Decimal, sprawdza je `podatki.zaliczki_sposob`.
-- NULL w dochod_r1 albo dochod_r2 to brak wpisu, a nie zero: program nie zakłada dochodu.
CREATE TABLE IF NOT EXISTS zaliczka_uproszczona_podstawa (
    rok_podatkowy INTEGER PRIMARY KEY CHECK (rok_podatkowy >= 2000),
    dochod_r1 TEXT,
    dochod_r2 TEXT,
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
