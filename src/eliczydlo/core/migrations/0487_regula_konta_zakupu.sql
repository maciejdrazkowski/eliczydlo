-- Migracja 0487: reguła konta kosztu zakupu dla spółki z o.o. (księgi handlowe).
--
-- Reguła `regula_zakupu` (migracja 0061) zna tylko kolumny KPiR. Spółka księguje na kontach
-- planu kont, więc bez konta reguła nie mogłaby wskazać pozycji dekretu. Jedna reguła na
-- sprzedawcę: konto kosztu, prawo do odliczenia VAT i (przy częściowym) proporcja z jej źródłem.
-- Tabela jest nowa i pusta, nie zmienia danych starych reguł.
--
-- Reguła PODPOWIADA; nie księguje sama. Zapis następuje wyłącznie z decyzji człowieka.
-- Środka trwałego ta reguła nie obejmuje (rejestr VAT środków idzie inną drogą).

CREATE TABLE IF NOT EXISTS regula_konta_zakupu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sprzedawca_nip TEXT NOT NULL UNIQUE,
    konto_numer TEXT NOT NULL REFERENCES konto (numer),
    prawo_do_odliczenia TEXT NOT NULL CHECK (prawo_do_odliczenia IN ('pelne', 'czesciowe', 'brak')),
    -- Proporcja i źródło są treścią reguły tylko przy 'czesciowe'. Odliczenie pełne i brak nie
    -- mogą nieść liczby, której nie ma.
    proporcja_odliczenia TEXT,
    podstawa_czesciowego TEXT CHECK (podstawa_czesciowego IS NULL OR podstawa_czesciowego IN (
        'art90', 'szacunek_ust8', 'pojazd_86a', 'prewspolczynnik_86_2a'
    )),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (prawo_do_odliczenia = 'czesciowe'
           OR (proporcja_odliczenia IS NULL AND podstawa_czesciowego IS NULL))
);

-- Ten sam wzorzec znacznika podmiotu co w migracji 0061 (wyzwalacz, nie DEFAULT,
-- bo wartość jest różna w każdej instalacji).
CREATE TRIGGER IF NOT EXISTS trg_regula_konta_zakupu_entity_id
AFTER INSERT ON regula_konta_zakupu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE regula_konta_zakupu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
