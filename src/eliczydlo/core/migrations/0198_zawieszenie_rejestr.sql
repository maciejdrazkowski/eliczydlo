-- Migracja 0198: rejestr, w którym wpisano zawieszenie działalności.
--
-- POWÓD. Zawieszenie wpisuje się do CEIDG (jednoosobowa działalność) albo do KRS
-- (spółka). Różnią się końcem: w KRS okres trwa od 30 dni do 24 miesięcy, a
-- bezterminowe zawieszenie nie istnieje. Tabela musi więc mówić, którym rejestrem
-- jest wpis, a komunikaty i odmowy muszą go nazywać. Istniejące wiersze są wpisami
-- CEIDG: dotychczasowa droga zapisu była tylko dla JDG.

--
-- KOLUMNĘ DODAJE 0213, nie ta migracja. Baza, która dostała 0203 przed 0198 (wydanie z migracjami do 0221 bez 0198),
-- dostawała `rejestr` tutaj i drugi raz w 0213: aktualizacja stawała na „duplicate column name”. W nowej bazie
-- kolumna stąd i tak ginęła przy przebudowie tabeli w 0203, więc między 0198 a 0213 nic jej nie czyta. Baza, która
-- ma już obie migracje, nie wykonuje ich ponownie, a baza z samą 0198 i 0203 dostaje kolumnę w 0213.

SELECT 1;
