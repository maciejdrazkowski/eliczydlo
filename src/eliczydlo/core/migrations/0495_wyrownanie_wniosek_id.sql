-- Migracja 0495: wyrównanie macierzyńskie wiąże się z wnioskiem, a nie z umową zasiłku.
--
-- Art. 31 ust. 4 dotyczy osoby, więc wyrównanie może trafić na zasiłek z innej umowy tej samej osoby.
-- Kolumna `wniosek_id` mówi, który wniosek objął wiersz 311: kwota należy do umowy wniosku, a czyszczenie
-- i liczenie idą po `wniosek_id`. UNIQUE (umowa_placowa_id, data_porodu) we wniosku zostaje: jeden wniosek na umowę.
--
-- Istniejące wiersze z wyrównaniem dostają wniosek ich własnej umowy: ta sama umowa, ta sama data porodu
-- i miesiąc należności równy miesiącowi wniosku. Wiersz bez takiego wniosku zostaje z `wniosek_id` NULL.

ALTER TABLE nieobecnosc_zus_rsa
    ADD COLUMN wniosek_id INTEGER REFERENCES wniosek_wyrownania_macierzynskiego (id);

UPDATE nieobecnosc_zus_rsa
   SET wniosek_id = (
       SELECT w.id
         FROM wniosek_wyrownania_macierzynskiego AS w
        WHERE w.umowa_placowa_id = nieobecnosc_zus_rsa.umowa_placowa_id
          AND w.data_porodu = nieobecnosc_zus_rsa.data_porodu
          AND w.miesiac_naleznosci = nieobecnosc_zus_rsa.wyrownanie_miesiac_naleznosci
   )
 WHERE wyrownanie_macierzynskiego IS NOT NULL
   AND wyrownanie_miesiac_naleznosci IS NOT NULL;

CREATE INDEX idx_nieobecnosc_zus_rsa_wniosek
    ON nieobecnosc_zus_rsa (wniosek_id)
    WHERE wniosek_id IS NOT NULL;
