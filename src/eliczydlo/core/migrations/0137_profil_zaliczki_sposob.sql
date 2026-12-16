-- Sposób wpłacania zaliczek PIT wybrany w profilu (art. 44 ust. 3g–3i i 6b–6j ustawy o PIT).
-- 'miesieczne' to zaliczki miesięczne, 'kwartalne' to zaliczki kwartalne dla małego podatnika
-- albo podatnika rozpoczynającego działalność, 'uproszczone' to zaliczki miesięczne w 1/12 podatku
-- od dochodu z zeznania (podstawa z `zaliczka_uproszczona_podstawa`).
-- NULL to brak wyboru: program liczy zaliczki miesięczne, jak przed tą migracją, więc istniejące
-- bazy nie zmieniają wyniku. Brak NOT NULL i DEFAULT jest celowy: wiersz nie dostaje zgadniętej formy.
ALTER TABLE profil_podatkowy ADD COLUMN zaliczki_sposob TEXT
    CHECK (zaliczki_sposob IS NULL OR zaliczki_sposob IN ('miesieczne', 'kwartalne', 'uproszczone'));
