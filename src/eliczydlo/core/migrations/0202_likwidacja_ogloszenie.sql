-- Migracja 0202: data ogłoszenia o otwarciu likwidacji i wezwaniu wierzycieli (KSH art. 279).
--
-- POWÓD. Likwidatorzy ogłaszają o rozwiązaniu spółki i otwarciu likwidacji, wzywając
-- wierzycieli do zgłoszenia wierzytelności w ciągu trzech miesięcy od ogłoszenia. Od tej
-- daty liczy się najwcześniejszy podział majątku: nie wcześniej niż sześć miesięcy od
-- ogłoszenia (KSH art. 286 § 1). Ogłoszenie następuje po otwarciu, więc data idzie do wiersza
-- likwidacji, a nie do osobnej tabeli: jedna likwidacja, jedno ogłoszenie.
--
-- Migracja biegnie po 0197, bo dopisuje kolumnę do tabeli, którą 0197 tworzy. Numer niższy
-- wykonałby się przed nią na świeżej bazie.
--
-- Data wpisuje się raz. Druga data to nowe zdarzenie, którego program nie zgaduje, więc
-- wiersz otwarcia zostaje w pełni zamrożony poza tą jedną kolumną.

ALTER TABLE likwidacja ADD COLUMN data_ogloszenia TEXT
    CHECK (data_ogloszenia IS NULL OR date(data_ogloszenia) IS data_ogloszenia);

-- Zamrożenie z 0197 blokuje każdy UPDATE wiersza, więc nie dałoby się dopisać daty ogłoszenia.
-- Nowe zamrożenie obejmuje wszystkie pola otwarcia, a data ogłoszenia ma własne reguły poniżej.
DROP TRIGGER IF EXISTS trg_likwidacja_bez_zmian;

CREATE TRIGGER IF NOT EXISTS trg_likwidacja_bez_zmian
BEFORE UPDATE OF data_otwarcia, podstawa, okres_przed_id, okres_id, entity_id, utworzono_ts ON likwidacja
BEGIN
    SELECT RAISE(ABORT,
        'Otwarcie likwidacji nie zmienia się po zapisie. Zmiana daty to nowe zdarzenie, nie edycja wiersza.');
END;

-- Ogłoszenie wpisuje się raz: zmiana wymagałaby zgadywania, która data obowiązuje.
CREATE TRIGGER IF NOT EXISTS trg_likwidacja_ogloszenie_raz
BEFORE UPDATE OF data_ogloszenia ON likwidacja
WHEN OLD.data_ogloszenia IS NOT NULL
BEGIN
    SELECT RAISE(ABORT,
        'Data ogłoszenia o otwarciu likwidacji jest już wpisana i nie zmienia się.');
END;

-- Ogłoszenie ukazuje się po otwarciu, więc data sprzed otwarcia jest błędem wpisu.
CREATE TRIGGER IF NOT EXISTS trg_likwidacja_ogloszenie_po_otwarciu
BEFORE UPDATE OF data_ogloszenia ON likwidacja
WHEN NEW.data_ogloszenia < OLD.data_otwarcia
BEGIN
    SELECT RAISE(ABORT,
        'Ogłoszenie o otwarciu likwidacji nie może być wcześniejsze niż dzień otwarcia.');
END;
