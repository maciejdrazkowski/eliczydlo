-- Migracja 0413: źródło proporcji w regułach księgowania zakupu (`regula_zakupu`, migracja 0061).
--
-- Reguła z odliczeniem częściowym podpowiada proporcję. Bez źródła nie wiadomo, czy to proporcja
-- z art. 90 ust. 4, szacunek z ust. 8, połowa VAT z pojazdu (art. 86a) czy prewspółczynnik z art. 86 ust. 2a.
-- Reguły sprzed migracji zostają z NULL: podpowiedź pokazuje proporcję, a źródło wybiera się przy
-- księgowaniu. Program nie zgaduje źródła.
--
-- Odrzucenie propozycji jest decyzją o konkretnym układzie, więc źródło wchodzi do klucza tabeli
-- `odrzucona_propozycja_reguly`. Tabela jest przebudowana, bo SQLite nie zmienia klucza głównego
-- w miejscu. Odrzucenia sprzed migracji dostają '' (brak źródła), tak jak odrzucenia bez częściowego
-- odliczenia.
-- Bez CHECK na kolumnie: SQLite nie pozwala dodać CHECK odwołującego się do innej kolumny tabeli przy ADD COLUMN,
-- a regułę o źródle pilnuje `kpir.reguly.wstaw_regule` przed zapisem (czesciowe wymaga źródła, inne prawo go odrzuca).
ALTER TABLE regula_zakupu ADD COLUMN podstawa_czesciowego TEXT;

CREATE TABLE odrzucona_propozycja_reguly_nowa (
    sprzedawca_nip TEXT NOT NULL,
    kolumna_kosztu TEXT NOT NULL CHECK (kolumna_kosztu IN ('12', '13', '14', '15')),
    prawo_do_odliczenia TEXT NOT NULL CHECK (prawo_do_odliczenia IN ('pelne', 'czesciowe', 'brak')),
    -- Pusty napis = odliczenie bez proporcji (pełne albo brak), jak w migracji 0061.
    proporcja_odliczenia TEXT NOT NULL DEFAULT '',
    -- Pusty napis = brak źródła (odliczenie inne niż częściowe albo odrzucenie sprzed migracji 0413).
    podstawa_czesciowego TEXT NOT NULL DEFAULT '' CHECK (podstawa_czesciowego IN (
        '', 'art90', 'szacunek_ust8', 'pojazd_86a', 'prewspolczynnik_86_2a'
    )),
    srodek_trwaly INTEGER NOT NULL CHECK (srodek_trwaly IN (0, 1)),
    entity_id TEXT NOT NULL DEFAULT '',
    odrzucono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia, proporcja_odliczenia,
                 podstawa_czesciowego, srodek_trwaly)
);

INSERT INTO odrzucona_propozycja_reguly_nowa (
    sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia, proporcja_odliczenia,
    srodek_trwaly, entity_id, odrzucono_ts
)
SELECT sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia, proporcja_odliczenia,
       srodek_trwaly, entity_id, odrzucono_ts
FROM odrzucona_propozycja_reguly;

-- Usunięcie starej tabeli kasuje jej wyzwalacz znacznika podmiotu, więc odtwarzany jest poniżej.
DROP TABLE odrzucona_propozycja_reguly;
ALTER TABLE odrzucona_propozycja_reguly_nowa RENAME TO odrzucona_propozycja_reguly;

CREATE TRIGGER IF NOT EXISTS trg_odrzucona_propozycja_reguly_entity_id
AFTER INSERT ON odrzucona_propozycja_reguly
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE odrzucona_propozycja_reguly
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
