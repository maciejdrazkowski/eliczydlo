-- Odpowiedź o byłego pracodawcę przy uldze na start i przy składkach preferencyjnych.
--
-- Migracja stoi po 0199, a nie przy swoim pierwotnym numerze: 0136 przebudowuje tabelę
-- ulga_skladkowa z kolumnami sprzed tej zmiany, więc przy zakładaniu nowej bazy kolumna dodana
-- wcześniej zginęłaby. Kolejność stosowania musi być taka, że kolumna powstaje po przebudowie.
--
-- Art. 18 ust. 1 ustawy Prawo przedsiębiorców i art. 18a ust. 2 pkt 2 u.s.u.s. wyłączają ulgę,
-- gdy działalność jest wykonywana na rzecz byłego pracodawcy, u którego przed rozpoczęciem
-- działalności wykonywano pracę w bieżącym lub poprzednim roku kalendarzowym. Program nie
-- zna tej relacji z kartoteki, więc właściciel odpowiada przy zapisie ulgi, a usługa odmawia
-- zapisu bez odpowiedzi.
--
-- NULL zostaje przy ulgach zapisanych przed tą migracją i przy Małym ZUS Plus, gdzie pola
-- przepis nie wymaga w tej postaci.
ALTER TABLE ulga_skladkowa
    ADD COLUMN byly_pracodawca INTEGER
    CHECK (byly_pracodawca IS NULL OR byly_pracodawca IN (0, 1));
