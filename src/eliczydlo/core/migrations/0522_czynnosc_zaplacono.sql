-- Migracja 0522: dzień zapłaty PCC przy czynności cywilnoprawnej. Dawne czynności zostają bez daty (NULL), czyli
-- nieoznaczone: program nie zgaduje zapłaty z samej czynności.

ALTER TABLE czynnosc_cywilnoprawna ADD COLUMN zaplacono TEXT CHECK (zaplacono IS NULL OR length(zaplacono) = 10);
