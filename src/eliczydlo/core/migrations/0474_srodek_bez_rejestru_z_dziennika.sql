-- Flaga środka zakupu bez wiersza rejestru VAT dla faktur zaksięgowanych przed 0435. Migracja 0435 dała 0 wszystkim
-- istniejącym fakturom, a dziennik `ksiegowanie_faktury_zakupu` zapisuje `srodek_trwaly` od dawna. Tam, gdzie wpis
-- dziennika mówi, że zakup był środkiem, a faktura nie ma wiersza rejestru VAT, flaga dostaje 1, żeby skrzynka
-- i przyjęcie środka znów widziały taki zakup. Reszta zostaje bez zmian. Wiersz rejestru rozstrzyga sam, więc tam
-- flagi nie dotykamy.
UPDATE faktura_zakupu
   SET srodek_trwaly_bez_rejestru = 1
 WHERE srodek_trwaly_bez_rejestru = 0
   AND NOT EXISTS (
       SELECT 1 FROM rejestr_vat_zakup AS r WHERE r.faktura_zakupu_id = faktura_zakupu.id
   )
   AND EXISTS (
       SELECT 1 FROM dziennik_zdarzen AS d
        WHERE d.operacja = 'ksiegowanie_faktury_zakupu'
          AND d.encja = 'kpir_wpis'
          AND json_extract(d.dane_po, '$.faktura_zakupu_id') = faktura_zakupu.id
          AND json_extract(d.dane_po, '$.srodek_trwaly') = 1
   );
