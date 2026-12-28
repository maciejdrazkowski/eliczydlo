-- Rozstrzygnięcie zapłaty poza MPP: człowiek potwierdza, że koszt został skorygowany albo że dostawca rozliczył
-- VAT z faktury. Karta zapłaty poza MPP zamyka się wtedy bez zmiany znacznika `zaplata_mpp`, który dalej mówi,
-- jak przelew poszedł do banku.
--
-- `koszt_skorygowany` dotyczy jednej płatności (pozycja wyciągu i faktura, także przydział rozdziału) i zdejmuje
-- jej kartę kosztu. `dostawca_rozliczyl_vat` dotyczy faktury i zdejmuje kartę sankcji dla wszystkich jej płatności.
-- Wiersze znikają razem z przypisaniem albo rozdziałem, który zerował znacznik MPP tej pozycji.
CREATE TABLE IF NOT EXISTS mpp_rozstrzygniecie (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    wyciag_pozycja_id INTEGER NOT NULL
        REFERENCES wyciag_pozycja (id),

    faktura_zakupu_id INTEGER NOT NULL
        REFERENCES faktura_zakupu (id),

    rodzaj TEXT NOT NULL
        CHECK (rodzaj IN ('koszt_skorygowany', 'dostawca_rozliczyl_vat')),

    -- Dzień, który człowiek podał przy zapisie. Program go nie wyznacza.
    data TEXT NOT NULL
        CHECK (data GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),

    entity_id TEXT NOT NULL DEFAULT '',

    UNIQUE (wyciag_pozycja_id, faktura_zakupu_id, rodzaj)
);

CREATE INDEX IF NOT EXISTS idx_mpp_rozstrzygniecie_faktura
    ON mpp_rozstrzygniecie (faktura_zakupu_id);

-- Ten sam wzorzec co w migracji 0039: wyzwalacz, nie DEFAULT, bo identyfikator podmiotu jest inny w każdej
-- instalacji. Tabela jest nowa, więc nie ma czego uzupełniać.
CREATE TRIGGER IF NOT EXISTS trg_mpp_rozstrzygniecie_entity_id
AFTER INSERT ON mpp_rozstrzygniecie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE mpp_rozstrzygniecie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
