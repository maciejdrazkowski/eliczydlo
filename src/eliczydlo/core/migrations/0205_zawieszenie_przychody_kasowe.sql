-- Odpowiedź na pytanie, czy przychody i koszty okresu zawieszenia są rozliczane
-- metodą kasową (art. 14c ustawy o PIT). Od niej zależy, czy zostają w podstawie
-- wymiaru składki zdrowotnej: art. 81 ust. 2zd pkt 1 ustawy o świadczeniach
-- opieki zdrowotnej wyłącza przychody i koszty zawieszenia „z wyłączeniem
-- przychodów rozliczanych w tym okresie na podstawie art. 14c”, a koszty
-- potrącone na podstawie art. 22 ust. 4a i 4b tak samo.
--
-- Program nie zna tej metody przy wpisie księgi, więc pyta o nią raz na okres.
-- NULL = nie odpowiedziano, 0 = nie (wyłączone z podstawy), 1 = tak (zostają).
-- Pytanie dotyczy tylko okresów, w których są wpisy przychodu albo kosztu
-- poza zbyciem składników majątku; okres bez takich wpisów może zostać bez
-- odpowiedzi.

ALTER TABLE okres_zawieszenia
    ADD COLUMN przychody_kasowe INTEGER CHECK (przychody_kasowe IN (0, 1));
