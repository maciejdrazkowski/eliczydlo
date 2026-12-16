-- Migracja 0198: rejestr, w którym wpisano zawieszenie działalności.
--
-- POWÓD. Zawieszenie wpisuje się do CEIDG (jednoosobowa działalność) albo do KRS
-- (spółka). Różnią się końcem: w KRS okres trwa od 30 dni do 24 miesięcy, a
-- bezterminowe zawieszenie nie istnieje. Tabela musi więc mówić, którym rejestrem
-- jest wpis, a komunikaty i odmowy muszą go nazywać. Istniejące wiersze są wpisami
-- CEIDG: dotychczasowa droga zapisu była tylko dla JDG.

ALTER TABLE okres_zawieszenia ADD COLUMN rejestr TEXT NOT NULL DEFAULT 'ceidg'
    CHECK (rejestr IN ('ceidg', 'krs'));
