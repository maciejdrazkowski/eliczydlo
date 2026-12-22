-- Dobrowolna chorobowa wspólnika (art. 11 ust. 2 u.s.u.s.: na wniosek osoby z art. 6 ust. 1 pkt 5, a wspólnik do nich
-- należy). NULL = brak odpowiedzi właściciela: składki tego okresu odmawiają, bo program nie zgaduje.
-- 1 = chorobowa zgłoszona (podstawa i składka 2,45%), 0 = nie zgłoszona.
-- Istniejące wiersze dostają NULL i nic w nich się nie zmienia, dopóki właściciel nie odpowie.
ALTER TABLE okres_wspolnika ADD COLUMN chorobowa INTEGER NULL
    CHECK (chorobowa IS NULL OR chorobowa IN (0, 1));
