-- Nadwyżka z poprzedniej deklaracji (P_39) wpisana przez człowieka za okres pliku JPK.
--
-- Gdy za okres bezpośrednio przed plikiem nie ma deklaracji w programie (nowy podatnik, miesiąc
-- nie wygenerowany w programie), program nie zna P_39 i nie może przyjąć zera po cichu. Kwotę
-- z deklaracji złożonej poza programem wpisuje się tu (`jpk nadwyzka-otwarcia`). Zero jest kwotą.
-- `okres`: miesiąc pliku, 'RRRR-MM' (dla JPK_V7K koniec kwartału). `kwota`: TEXT, jak pozostałe
-- kwoty JPK, zawsze >= 0 (sprawdza `jpk.dane.zapisz_nadwyzke_otwarcia`).
CREATE TABLE IF NOT EXISTS jpk_nadwyzka_otwarcia (
    okres TEXT PRIMARY KEY,
    kwota TEXT NOT NULL
);
