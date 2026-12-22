-- Unieważnienie wpisu w rejestrach korespondencji z organem (pełnomocnictwo, wniosek o interpretację,
-- informacja MDR). Pismo ma je od 0242. Wpis pomyłkowy zostaje w bazie i w dzienniku z oznaczeniem,
-- a nie znika, więc ślad po literówce jest widoczny. Skrzynka i terminy go pomijają.
-- CHECK taki sam jak w `pismo_organu`: data jest wtedy i tylko wtedy, gdy jest powód.

ALTER TABLE pelnomocnictwo ADD COLUMN uniewazniono TEXT
    CHECK (uniewazniono IS NULL OR length(uniewazniono) = 10);
ALTER TABLE pelnomocnictwo ADD COLUMN powod_uniewazniania TEXT
    CHECK ((uniewazniono IS NULL) = (powod_uniewazniania IS NULL));

ALTER TABLE interpretacja_indywidualna ADD COLUMN uniewazniono TEXT
    CHECK (uniewazniono IS NULL OR length(uniewazniono) = 10);
ALTER TABLE interpretacja_indywidualna ADD COLUMN powod_uniewazniania TEXT
    CHECK ((uniewazniono IS NULL) = (powod_uniewazniania IS NULL));

ALTER TABLE mdr_informacja ADD COLUMN uniewazniono TEXT
    CHECK (uniewazniono IS NULL OR length(uniewazniono) = 10);
ALTER TABLE mdr_informacja ADD COLUMN powod_uniewazniania TEXT
    CHECK ((uniewazniono IS NULL) = (powod_uniewazniania IS NULL));
