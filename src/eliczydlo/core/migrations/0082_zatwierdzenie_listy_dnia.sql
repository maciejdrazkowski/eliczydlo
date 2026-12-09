-- Migracja 0082: dzień zatwierdzenia listy płac.
--
-- Zlecenie i członek zarządu wchodzą do KPiR w dacie dowodu (art. 22 ust. 6b
-- u.p.d.o.f.). Lista płac nie ma osobnej daty rachunku, więc dowodem jest
-- zatwierdzenie listy jako dowodu wewnętrznego. Ten dzień musi być zapisany
-- w wierszu, bo wpis KPiR liczony później nie może zgadywać, kiedy lista
-- została zatwierdzona.
--
-- Kolumna jest NULL dla list roboczych i dla list zatwierdzonych przed tą
-- migracją; zatwierdzenie ustawia ją w tej samej transakcji co status.

BEGIN;

ALTER TABLE lista_plac ADD COLUMN zatwierdzono_dnia TEXT
    CHECK (zatwierdzono_dnia IS NULL OR date(zatwierdzono_dnia) IS zatwierdzono_dnia);

COMMIT;
