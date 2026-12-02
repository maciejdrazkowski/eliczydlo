-- Migracja 0051: `rejestr_vat_zakup.data_wplywu` jako dzień w Polsce.
--
-- POWÓD. Do tej migracji `rejestr_vat.model.zasilanie_zakup` przepisywał do
-- `data_wplywu` całą chwilę z KSeF (`faktura_zakupu.data_przyjecia_ksef`,
-- np. `2026-11-04T06:57:34.088427+00:00`, przykładowa faktura zakupu). JPK_V7M
-- przyjmuje w `DataWplywu` wyłącznie dzień (typ `TDataT`, wzorzec
-- `\d{4}-\d{2}-\d{2}`), więc generator odmawiał JPK za każdy okres z fakturą
-- zakupu z KSeF (walidacja XSD przed zapisem pliku). Program zapisuje teraz
-- dzień w Polsce (`podatki.momenty.dzien_w_polsce`); ta migracja poprawia
-- wiersze zapisane wcześniej.
--
-- Czas w Polsce: UTC+2 od ostatniej niedzieli marca 01:00 UTC do ostatniej
-- niedzieli października 01:00 UTC, poza tym UTC+1 (dyrektywa 2000/84/WE).
-- Ostatnia niedziela miesiąca = niedziela w dniu 1. następnego miesiąca albo
-- po nim, minus 7 dni. `datetime()` w SQLite sprowadza chwilę z przesunięciem
-- do UTC.
--
-- Zmienia tylko chwile ze strefą (`+HH:MM` albo `Z`); chwili bez strefy nie
-- zgaduje. `okres` wierszy zostaje bez zmian: mógł już pójść do złożonego JPK.

BEGIN;

UPDATE rejestr_vat_zakup
SET data_wplywu = date(
    datetime(data_wplywu),
    CASE
        WHEN datetime(data_wplywu) >= datetime(
                 date(substr(datetime(data_wplywu), 1, 4) || '-04-01', 'weekday 0', '-7 days'),
                 '+1 hour')
         AND datetime(data_wplywu) < datetime(
                 date(substr(datetime(data_wplywu), 1, 4) || '-11-01', 'weekday 0', '-7 days'),
                 '+1 hour')
        THEN '+2 hours'
        ELSE '+1 hour'
    END
)
WHERE data_wplywu GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T*[+-][0-9][0-9]:[0-9][0-9]'
   OR data_wplywu GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T*Z';

COMMIT;
