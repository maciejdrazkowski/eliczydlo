-- Kurs waluty, którym dekret zakupu w walucie obcej przeliczył kwoty na złote.
--
-- Dekret zapisuje kwoty w złotych (art. 21 ust. 3 ustawy o rachunkowości), więc
-- faktura w walucie obcej ma dekret tylko z kursem. Bez zapisanego kursu nie
-- wiadomo, skąd wzięła się kwota w złotych, a to jest dowód księgowy.
--
--   * zrodlo = 'faktura': kurs z `faktura_zakupu` (dzień roboczy przed wystawieniem),
--     gdy jego dzień kursowy jest tym samym dniem roboczym co dzień operacji;
--   * zrodlo = 'nbp': kurs tabeli A NBP pobrany dla dnia operacji.
--
-- Wiersz powstaje w tej samej transakcji co dekret i nie zmienia się po zapisie.
CREATE TABLE IF NOT EXISTS dekret_kurs_waluty (
    dekret_id INTEGER PRIMARY KEY REFERENCES dekret (id),

    waluta TEXT NOT NULL CHECK (length(waluta) = 3 AND waluta = upper(waluta) AND waluta <> 'PLN'),
    kurs TEXT NOT NULL,
    tabela_nbp TEXT NOT NULL,
    data_kursu TEXT NOT NULL,           -- 'YYYY-MM-DD', dzień publikacji tabeli
    zrodlo TEXT NOT NULL CHECK (zrodlo IN ('faktura', 'nbp')),

    -- Kwoty w walucie obcej, z których liczono złote: ślad do sprawdzenia przelicznika.
    netto_waluty TEXT NOT NULL,
    vat_waluty TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS trg_dekret_kurs_waluty_niezmienny_update
BEFORE UPDATE ON dekret_kurs_waluty
BEGIN
    SELECT RAISE(ABORT, 'Kurs waluty dekretu jest częścią dowodu i nie zmienia się po zapisie.');
END;

CREATE TRIGGER IF NOT EXISTS trg_dekret_kurs_waluty_niezmienny_delete
BEFORE DELETE ON dekret_kurs_waluty
BEGIN
    SELECT RAISE(ABORT, 'Kurs waluty dekretu jest częścią dowodu i nie zmienia się po zapisie.');
END;
