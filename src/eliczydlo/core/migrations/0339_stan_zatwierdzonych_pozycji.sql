-- Stan zatwierdzonych list osoby, na którym policzono pozycję listy płac: id pozycji zatwierdzonych
-- list tej osoby z wypłatą albo należnością w latach listy, po przecinku, w chwili dodania pozycji.
-- Zatwierdzenie porównuje go z obecnym stanem i odmawia, gdy od tej chwili zatwierdzono inną listę tej
-- osoby, bo pozycja liczyła narastanie bez niej.
--
-- NULL to pozycja sprzed tej migracji: nie wiadomo, na jakim stanie ją liczono, więc takiej pozycji
-- zatwierdzenie nie przepuszcza. Pusty tekst znaczy, że osoba nie miała wtedy zatwierdzonych pozycji.

ALTER TABLE pozycja_listy_plac ADD COLUMN stan_zatwierdzonych TEXT;

-- Oświadczenie o dniach wynagrodzenia za czas choroby, które ta osoba wykorzystała u innych płatników w roku
-- kalendarzowym (art. 92 § 1 pkt 1 KP: 33 dni na pracownika w roku, nie na umowę). Limit dni na listach
-- płatnika liczy się po tej liczbie. Każda nieobecność niesie deklarację, więc ostatnia wygrywa.
CREATE TABLE IF NOT EXISTS oswiadczenie_chorobowe_roku (
    ubezpieczony_id INTEGER NOT NULL REFERENCES ubezpieczony (id),
    rok INTEGER NOT NULL CHECK (rok BETWEEN 2000 AND 2100),
    dni_u_innych_platnikow INTEGER NOT NULL CHECK (dni_u_innych_platnikow >= 0),
    PRIMARY KEY (ubezpieczony_id, rok)
);
