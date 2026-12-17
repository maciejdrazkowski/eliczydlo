-- Identyfikator zbiorczy KSeF (art. 108g ust. 1 ustawy o VAT): przelew za kilka faktur
-- ustrukturyzowanych niesie w tytule numer KSeF każdej faktury albo identyfikator zbiorczy
-- nadany przez KSeF. Sprzedawca generuje identyfikator dla swoich faktur, a nabywca czyta
-- go z API. Tytuł wolno złożyć z identyfikatora tylko wtedy, gdy obejmuje dokładnie te
-- faktury, które się płaci, więc zapisujemy wszystkich członków identyfikatora, a nie tylko
-- jego numer.
CREATE TABLE IF NOT EXISTS ksef_identyfikator_zbiorczy (
    identyfikator TEXT NOT NULL CHECK (length(identyfikator) = 35),
    nr_ksef TEXT NOT NULL,
    PRIMARY KEY (identyfikator, nr_ksef)
);

CREATE INDEX IF NOT EXISTS ix_ksef_identyfikator_zbiorczy_nr_ksef
    ON ksef_identyfikator_zbiorczy (nr_ksef);

-- Dzień ostatniego sprawdzenia identyfikatorów w KSeF dla faktury zakupu. NULL znaczy, że
-- jeszcze nie sprawdzono. Większość faktur nie ma identyfikatora, więc brak wpisu w
-- `ksef_identyfikator_zbiorczy` przy wypełnionej dacie to zwykły wynik, nie błąd.
ALTER TABLE faktura_zakupu ADD COLUMN zbiorcze_sprawdzono TEXT;
