-- Migracja 0022: dane, których wymaga JPK_ST(1), a których ewidencja
-- środków trwałych nigdy nie zbierała.
--
-- Od 1 stycznia 2026 r. podatnik prowadzący PKPiR i składający JPK_V7M
-- ma obowiązek prowadzić ewidencję środków trwałych elektronicznie i
-- przesyłać ją strukturą JPK_ST(1) — w terminie złożenia zeznania
-- rocznego. Struktura wymaga trzech rzeczy, których tabela
-- `srodek_trwaly` (migracja 0003) nie ma:
--
--   * G_2 albo G_3 — DATA NABYCIA. To nie to samo co data przyjęcia do
--     używania (G_4, `data_przyjecia`), którą tabela trzyma od początku.
--     Sprzęt kupiony 20 grudnia i wprowadzony do ewidencji 2 stycznia ma
--     dwie różne daty i schema chce obu.
--   * G_6 — SPOSÓB NABYCIA (umowa sprzedaży / darowizna / wkład
--     niepieniężny / wytworzenie / faktura VAT / inne). Pole wymagane,
--     bez wartości domyślnej w schemie.
--   * wybór między G_2 a G_3 — czy składnik jest ŚRODKIEM TRWAŁYM czy
--     WARTOŚCIĄ NIEMATERIALNĄ I PRAWNĄ. Schema stawia tu `xsd:choice`,
--     więc nie da się wypełnić obu ani żadnego. Program obsługiwał oba
--     rodzaje w jednej tabeli, nie zapisując, który to który.
--
-- `dokument_przyjecia` (G_5) jest w schemie opcjonalny — dopisany tu,
-- bo to realna dana z dokumentu OT, a nie da się jej wpisać później bez
-- kolumny.
--
-- Wszystkie kolumny są NULL-owalne i nie mają wartości domyślnej.
-- Środki przyjęte przed tą migracją mają tu NULL, bo tych danych nikt
-- nie zebrał, a wpisanie im czegokolwiek („pewnie kupione tego samego
-- dnia co przyjęte", „pewnie faktura") byłoby wymyśleniem treści
-- deklaracji składanej do urzędu. Generator JPK_ST odmawia
-- wygenerowania pliku dla środka z brakującą daną i wskazuje, który to
-- środek i czym go uzupełnić — patrz `eliczydlo/jpk/st.py`.
--
-- CHECK-i przepuszczają NULL (`NULL IN (...)` daje NULL, nie fałsz), więc
-- istniejące wiersze przechodzą migrację bez zmian, a nowe wartości są
-- ograniczone do słowników ze schemy: `TNabycia` (S/D/N/W/F/I) i wybór
-- G_2/G_3.

ALTER TABLE srodek_trwaly ADD COLUMN rodzaj_skladnika TEXT
    CHECK (rodzaj_skladnika IN ('srodek_trwaly', 'wnip'));

ALTER TABLE srodek_trwaly ADD COLUMN data_nabycia TEXT;

ALTER TABLE srodek_trwaly ADD COLUMN sposob_nabycia TEXT
    CHECK (sposob_nabycia IN ('S', 'D', 'N', 'W', 'F', 'I'));

ALTER TABLE srodek_trwaly ADD COLUMN dokument_przyjecia TEXT;
