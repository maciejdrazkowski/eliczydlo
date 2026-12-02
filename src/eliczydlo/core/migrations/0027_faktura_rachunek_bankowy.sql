-- Migracja 0027: numer rachunku bankowego NA fakturze sprzedaży.
--
-- Program wystawia faktury sprzedaży, ale żadna z nich nie mówi, na jaki
-- rachunek nabywca ma przelać należność — nabywca musi dzwonić i pytać
-- albo zgadywać z poprzedniej faktury. To jest najczęściej wysyłany
-- dokument programu, a brakuje mu pola, które czyni go wezwaniem do
-- zapłaty.
--
-- SNAPSHOT, NIE WSKAŹNIK. Faktura dostaje WŁASNE kolumny z numerem
-- rachunku i nazwą banku, zapisywane w chwili wystawienia — NIE kolumnę
-- `rachunek_bankowy_id` wskazującą na kartotekę (migracja 0026,
-- `rachunek_bankowy`). Rachunek firmy się zmienia (zmiana banku,
-- zamknięcie konta, drugi rachunek na inną działalność); gdyby PDF
-- czytał AKTUALNE ustawienie przy każdym odtworzeniu, przedruk faktury
-- sprzed dwóch lat cicho pokazywałby rachunek, którego wtedy jeszcze nie
-- było — i przedruk różniłby się od egzemplarza, który ma nabywca.
-- Faktura jest dokumentem z datą: to, co na niej napisano, musi
-- zostać napisane. Ta sama zasada, którą program już stosuje gdzie
-- indziej (np. `nabywca_nazwa`/`nabywca_adres` zamiast wskazania na
-- kartotekę kontrahenta) — dokument zapisuje stan na dzień wystawienia,
-- nie odsyła do dzisiejszego stanu ustawień.
--
-- ŹRÓDŁO DANYCH przy wystawieniu jest JEDNO: kartoteka `rachunek_bankowy`
-- (migracja 0026), wiersz `wlasciciel_typ = 'wlasny' AND aktywny = 1 AND
-- domyslny = 1` (indeks `uq_rachunek_bankowy_domyslny` gwarantuje co
-- najwyżej jeden taki wiersz). `faktury.wystaw.wystaw()` odmawia
-- wystawienia, gdy takiego wiersza nie ma — nie zgaduje numeru i nie
-- drukuje pustego pola. Ten sam numer rachunku żyłby inaczej w dwóch
-- miejscach (config.toml i tu) i prędzej czy później by się rozjechał —
-- dokładnie ten błąd, którego program dziś unika przy statusie VAT
-- (jedno źródło w `config.toml`, nie kopia w bazie).
--
-- NULL NA OBU KOLUMNACH = "nie wiadomo", NIGDY "nie było". Każda faktura
-- wystawiona PRZED tą migracją ma i będzie mieć NULL — program nie może
-- podstawić za nią rachunku, który był aktywny/domyślny DOPIERO teraz.
-- `faktury.wizualizacja.generuj_pdf` pokazuje wtedy wprost "nie
-- zapisano", nie pustą linijkę i nie zgadnięty numer (przedruk starej
-- faktury nie ma prawa dopisywać do niej wiedzy, której zapisany wiersz
-- nie ma).
--
-- Kolumna `rachunek_bankowy_bank` (nazwa banku) może być NULL nawet gdy
-- `rachunek_bankowy_iban` jest ustawiony — kartoteka `rachunek_bankowy`
-- dopuszcza rachunek bez znanej nazwy banku (migracja 0026,
-- `nazwa_banku TEXT` bez `NOT NULL`), a snapshot nie ma prawa wiedzieć
-- więcej niż źródło, z którego powstał.
--
-- Pole pokazuje się na wizualizacji PDF (od tej migracji) I od
-- zadania wchodzi do XML FA(3) wysyłanego do KSeF
-- (`Platnosc/RachunekBankowy/NrRB`, `faktury.fa3.buduj_fa3`) — schema
-- miała tam na to miejsce od zawsze (`minOccurs="0"`), generator go po
-- prostu nie emitował. Bez tego nabywca pobierający fakturę z KSeF
-- (główna droga od 2026 r.) nie widziałby rachunku, który widnieje na
-- PDF-ie — dwa dokumenty tej samej faktury mówiące co innego.

ALTER TABLE faktura_sprzedazy
    ADD COLUMN rachunek_bankowy_iban TEXT
    CHECK (rachunek_bankowy_iban IS NULL OR trim(rachunek_bankowy_iban) <> '');

ALTER TABLE faktura_sprzedazy
    ADD COLUMN rachunek_bankowy_bank TEXT;
