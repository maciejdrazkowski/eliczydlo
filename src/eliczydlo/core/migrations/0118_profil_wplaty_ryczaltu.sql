-- Sposób wpłacania ryczałtu wybiera podatnik w profilu podatkowym (art. 21 ust. 1 i 1a
-- ustawy o zryczałtowanym podatku dochodowym): co miesiąc albo co kwartał. Domyślnie
-- `miesieczna`, bo to reguła ustawy (ust. 1); kwartalny wybór wymaga spełnienia warunku
-- z ust. 1b (przychód roku poprzedniego do 200 000 euro albo rozpoczęcie działalności),
-- który sprawdza usługa ewidencji przy wyliczeniu zaliczki kwartalnej.
-- Istniejące profile dostają `miesieczna`: nie zmienia to niczego, co już policzono.

BEGIN;

ALTER TABLE profil_podatkowy
    ADD COLUMN wplaty_ryczaltu TEXT NOT NULL DEFAULT 'miesieczna'
    CHECK (wplaty_ryczaltu IN ('miesieczna', 'kwartalna'));

COMMIT;
