-- Migracja 0171: odpowiedzi człowieka na pola CIT-8, których program nie wylicza.
-- Pola wyboru i oświadczenia bez źródła w programie (P_20, P_26, P_33, P_35, P_315–P_321)
-- wpisuje człowiek raz na rok. Zwolnienie z zaliczek na starcie, zyski kapitałowe i brak zdarzeń
-- w blokach, których program nie obsługuje, też są odpowiedziami człowieka: program nie zgaduje.
-- Jedna odpowiedź na rok i pole; korekta zastępuje wiersz, dawna wartość zostaje w dzienniku
-- zdarzeń (`uslugi.cit8`, dane_przed).
--
-- Wartość: '1' = tak, '2' = nie. Dla pól TWybor1 (w XSD tylko wartość 1) '2' znaczy „nie wpisuj”.
-- Potwierdzenie braku zdarzeń w bloku ('blok_wolne', 'blok_doliczenia', 'blok_1994') to wartość '1'.

BEGIN;

CREATE TABLE IF NOT EXISTS cit8_odpowiedz (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2100),
    pole TEXT NOT NULL CHECK (pole IN (
        'P_20', 'P_26_korzysta', 'P_26_utracil', 'P_33', 'P_35',
        'P_315', 'P_316', 'P_317', 'P_318', 'P_320', 'P_321',
        'zyski_kapitalowe', 'blok_wolne', 'blok_doliczenia', 'blok_1994'
    )),
    wartosc TEXT NOT NULL CHECK (wartosc IN ('1', '2')),
    wpisano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    UNIQUE (rok, pole)
);

-- Znacznik podmiotu na każdym wierszu (migracja 0016): wyzwalacz wpisuje go sam.
CREATE TRIGGER IF NOT EXISTS trg_cit8_odpowiedz_entity_id
AFTER INSERT ON cit8_odpowiedz
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE cit8_odpowiedz
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
