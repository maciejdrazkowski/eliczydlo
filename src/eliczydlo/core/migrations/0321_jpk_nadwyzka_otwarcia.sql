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

-- Czy nabycie z UE (WNT albo import art. 33a) jest środkiem trwałym: 1 tak, 0 nie. NULL to wiersz sprzed
-- wyboru: program nie zgaduje, a JPK za jego okres odmawia do uzupełnienia (`rejestr-vat nabycie-odliczenie`).
-- Od tego zależy, czy wiersz idzie do K_40/K_41 (środki trwałe), czy do K_42/K_43 (pozostałe).
ALTER TABLE rejestr_vat_nabycie_towarow ADD COLUMN srodek_trwaly INTEGER
    CHECK (srodek_trwaly IS NULL OR srodek_trwaly IN (0, 1));

-- Remanent na koniec miesiąca (art. 44 ust. 2 ustawy o PIT): różnica z poprzednim stanem wchodzi do
-- dochodu tego miesiąca (art. 24 ust. 2), a z niej zaliczka i podstawa składki zdrowotnej. Grudzień nie
-- ma tu wiersza: koniec roku idzie przez `remanent` (typ 'koncowy'). `miesiac`: RRRR-MM, `wartosc`: TEXT
-- jak pozostałe kwoty, zawsze >= 0 (sprawdza `kpir.remanent_miesieczny.zapisz_remanent_miesieczny`).
CREATE TABLE IF NOT EXISTS remanent_miesieczny (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    miesiac TEXT NOT NULL UNIQUE CHECK (miesiac GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
    wartosc TEXT NOT NULL,
    data TEXT NOT NULL
);
