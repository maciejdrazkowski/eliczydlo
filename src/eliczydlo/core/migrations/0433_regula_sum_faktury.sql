-- Sumy dokumentu sprzedaży, które odtwarza się z XML, a nie liczy na nowo. `regula_sum = 1` dostają tylko te
-- dokumenty sprzed tej migracji, których kwoty bieżąca reguła liczy inaczej niż reguła, która je wystawiła:
--   * faktura rozliczeniowa (seria 'ROZ'): stara reguła dzieliła resztę do zapłaty proporcją brutto zamówienia,
--     bieżąca odejmuje zaliczki stawka po stawce;
--   * jej korekta KOR_ROZ (seria 'FK', korygowana ma serię 'ROZ'): różnica tamtych sum;
--   * sprzedaż OSS (IOSS) z pozycją ze stawką państwa konsumenta: stare P_15 nie zawierało podatku państwa,
--     a sprzedaż szła w P_13_8 zamiast P_13_5 i P_14_5.
-- Dla nich sumy idą z XML, a `sprawdz_odtworzenie` nie porównuje dokumentu z nową budową.
-- Każda inna faktura zostaje z 0: jej kwoty liczą się jak dotąd i straż bajtów dalej jej pilnuje. Zapis wiersza
-- w `numeracja.py` nie podaje tej kolumny, więc nowe dokumenty dostają wartość domyślną.
ALTER TABLE faktura_sprzedazy ADD COLUMN regula_sum INTEGER NOT NULL DEFAULT 0 CHECK (regula_sum IN (0, 1));
UPDATE faktura_sprzedazy
   SET regula_sum = 1
 WHERE sciezka_xml IS NOT NULL
   AND (
        seria = 'ROZ'
        OR (seria = 'FK' AND koryguje_fakture_id IN (SELECT id FROM faktura_sprzedazy WHERE seria = 'ROZ'))
        OR id IN (SELECT faktura_id FROM pozycja_faktury_sprzedazy WHERE oss_stawka_panstwa IS NOT NULL)
   );
