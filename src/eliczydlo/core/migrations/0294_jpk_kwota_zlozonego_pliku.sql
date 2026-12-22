-- Migracja 0294: P_51 pliku JPK_V7, który poszedł do urzędu, przy jego wysyłce.
--
-- Nadpłata z korekty (art. 81 § 2b Ordynacji podatkowej) to zobowiązanie ze złożonego pliku pomniejszone o
-- zobowiązanie z korekty. `jpk_v7m_deklaracja` i `jpk_v7k_deklaracja` mają jeden wiersz na okres i wygenerowanie
-- korekty go nadpisuje, więc kwota złożonego pliku musi stać przy wysyłce.
--
-- Dawna wysyłka dostaje kwotę tylko wtedy, gdy wiersz deklaracji nie był potem generowany ponownie. W pozostałych
-- zostaje NULL: program nie zna kwoty i mówi to przy korekcie.

BEGIN;

ALTER TABLE jpk_v7m_wysylka ADD COLUMN p_51_do_zaplaty TEXT;
ALTER TABLE jpk_v7k_wysylka ADD COLUMN p_51_do_zaplaty TEXT;

UPDATE jpk_v7m_wysylka
   SET p_51_do_zaplaty = (SELECT d.p_51_do_zaplaty FROM jpk_v7m_deklaracja AS d
                           WHERE d.okres = jpk_v7m_wysylka.okres AND d.wygenerowano_ts <= jpk_v7m_wysylka.wyslano_ts);

UPDATE jpk_v7k_wysylka
   SET p_51_do_zaplaty = (SELECT d.p_51_do_zaplaty FROM jpk_v7k_deklaracja AS d
                           WHERE d.okres = jpk_v7k_wysylka.okres AND d.wygenerowano_ts <= jpk_v7k_wysylka.wyslano_ts);

COMMIT;
