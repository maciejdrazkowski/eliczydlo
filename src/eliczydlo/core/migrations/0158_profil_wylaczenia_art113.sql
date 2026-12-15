-- Wyłączenia z art. 113 ust. 13 ustawy o VAT wskazane przez podatnika w profilu.
-- Odpowiedź jest wymagana tylko przy zapisie profilu ze statusem „zwolniony”, bo tylko wtedy
-- przepis ją rozstrzyga. Wartości: NULL to brak odpowiedzi (wiersze sprzed tej migracji),
-- pusty tekst to odpowiedź „brak wyłączeń”, a kody po przecinku to wskazane rodzaje działalności.
-- Kody sprawdza `podatki.profil`, nie baza, bo lista kodów należy do przepisu, a nie do schematu.
-- Brak NOT NULL i DEFAULT jest celowy: istniejące bazy nie dostają zgadniętej odpowiedzi.
ALTER TABLE profil_podatkowy ADD COLUMN wylaczenia_art113 TEXT;
