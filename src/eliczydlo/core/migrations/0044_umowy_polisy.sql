-- Migracja 0044: rejestr umów i polis z terminem wygaśnięcia.
--
-- Polisa OC, umowa najmu, abonament — każda z nich kończy się w dniu,
-- którego program dotąd nie znał. Wygaśnięcie polisy zauważone po fakcie
-- to okres bez ochrony, więc rejestr trzyma datę i Skrzynka pracy
-- ostrzega przed nią z wyprzedzeniem, które ustawia właściciel
-- (`[umowy] dni_ostrzezenia_o_wygasnieciu` w config.toml, BEZ wartości
-- domyślnej — `uslugi.umowy.prog_ostrzezenia`).
--
-- `data_wygasniecia` jest NULL wyłącznie dla umowy zapisanej jawnie jako
-- bezterminowa (`bezterminowa = 1`). CHECK pilnuje, że jedno wyklucza
-- drugie: brak daty bez tego znacznika byłby niewiedzą udającą umowę bez
-- końca, a umowa bez końca nigdy nie trafi do ostrzeżeń.
--
-- Plik umowy albo polisy (skan, PDF) nie ma tu własnej kolumny ze
-- ścieżką: idzie przez rejestr dokumentów (`uslugi.dokumenty
-- .zarejestruj_kopie`, kopia w `dane/zalaczniki/`), a wiersz umowy
-- wskazuje go przez `dokument_id`. Jeden mechanizm plików dla całego
-- programu.

BEGIN;

CREATE TABLE IF NOT EXISTS umowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('umowa', 'polisa')),
    -- Czego dotyczy, słowami właściciela: 'OC działalności', 'najem biura'.
    nazwa TEXT NOT NULL CHECK (length(trim(nazwa)) > 0),
    -- Druga strona (ubezpieczyciel, wynajmujący) — opcjonalnie.
    kontrahent TEXT,
    -- Numer polisy albo umowy nadany przez drugą stronę — opcjonalnie.
    numer TEXT,
    -- 'YYYY-MM-DD': ostatni dzień obowiązywania.
    data_wygasniecia TEXT
        -- `date()` zwraca NULL dla napisu, który nie jest datą, a CHECK
        -- przepuszcza NULL — stąd `coalesce`, bez niego '31.03.2027' by przeszło.
        CHECK (data_wygasniecia IS NULL
               OR coalesce(date(data_wygasniecia) = data_wygasniecia, 0)),
    bezterminowa INTEGER NOT NULL CHECK (bezterminowa IN (0, 1)),
    dokument_id INTEGER REFERENCES dokument (id),
    uwagi TEXT,
    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((bezterminowa = 1) = (data_wygasniecia IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_umowa_wygasniecie
    ON umowa (data_wygasniecia);

CREATE INDEX IF NOT EXISTS idx_umowa_entity
    ON umowa (entity_id);

-- Znacznik podmiotu jak w migracji 0016.
CREATE TRIGGER IF NOT EXISTS trg_umowa_entity_id
AFTER INSERT ON umowa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE umowa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
