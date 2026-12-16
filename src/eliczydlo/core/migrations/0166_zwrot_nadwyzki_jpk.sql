-- Zwrot nadwyżki podatku naliczonego (art. 87 ustawy o VAT) wybrany przy generowaniu JPK.
-- P_54 to cała nadwyżka z P_53, a `zwrot_termin` wskazuje, które pole P_55, P_56 albo P_58
-- ją oznacza. NULL = brak zwrotu, nadwyżka idzie do przeniesienia (P_62), jak dotąd.
-- Termin zapisany w deklaracji jest potrzebny, bo P_62 następnego okresu czyta tę kwotę.
ALTER TABLE jpk_v7m_deklaracja ADD COLUMN p_54_zwrot TEXT;
ALTER TABLE jpk_v7m_deklaracja ADD COLUMN zwrot_termin TEXT
    CHECK (zwrot_termin IS NULL OR zwrot_termin IN ('rozliczeniowy-25', 'vat-25', 'rozliczeniowy-180'));

ALTER TABLE jpk_v7k_deklaracja ADD COLUMN p_54_zwrot TEXT;
ALTER TABLE jpk_v7k_deklaracja ADD COLUMN zwrot_termin TEXT
    CHECK (zwrot_termin IS NULL OR zwrot_termin IN ('rozliczeniowy-25', 'vat-25', 'rozliczeniowy-180'));
