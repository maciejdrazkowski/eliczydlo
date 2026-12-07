-- Deklarowana podstawa wymiaru składek społecznych na okres
-- ubezpieczenia (art. 18 ust. 8, art. 18a i art. 18c ustawy o systemie
-- ubezpieczeń społecznych). Kwoty przechowuje się jako TEXT z zapisem
-- dziesiętnym (nigdy REAL) — ta sama konwencja co `faktura_zakupu`
-- (migracja 0050) i tabele księgowe. NULL znaczy „właściciel nie
-- zdeklarował”, a program przy tytule wymagającym podstawy odmawia
-- (`podatki.skladki_spoleczne`), zamiast przyjmować najniższą
-- dopuszczalną kwotę za twierdzenie bez pokrycia.

ALTER TABLE okres_ubezpieczenia
    ADD COLUMN podstawa_deklarowana TEXT;

-- Zapis dziesiętny pilnuje zwykły CHECK — kolumna jest opcjonalna,
-- więc puste znaczy NULL, a nie 0.00.
