-- Migracja 0213: przywraca kolumnę `rejestr` w `okres_zawieszenia`, którą 0203 zgubiło.
--
-- POWÓD. 0198 dodaje `rejestr` (CEIDG albo KRS), a 0203 przebudowuje tabelę z listy kolumn
-- bez `rejestr`: po 0203 odczyt zawieszenia pada z „no such column: rejestr”. Migracji 0203
-- ani 0198 nie zmieniamy (istniejące migracje są nietykalne), więc kolumnę dokładamy ponownie
-- tą samą definicją co w 0198. Wartości 'krs' zapisane między 0198 a 0203 nie są odtwarzane:
-- żadna baza nie przeszła jeszcze obu migracji. Istniejące wiersze dostają 'ceidg'.

ALTER TABLE okres_zawieszenia ADD COLUMN rejestr TEXT NOT NULL DEFAULT 'ceidg'
    CHECK (rejestr IN ('ceidg', 'krs'));
