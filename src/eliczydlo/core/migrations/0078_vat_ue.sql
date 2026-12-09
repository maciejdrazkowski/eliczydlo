-- Migracja 0078: informacje VAT-UE i VAT-UEK (art. 100-101 ustawy o VAT).
--
-- POWÓD. Program nie miał informacji podsumowującej: WDT, usługi art. 28b na
-- rzecz podatnika z UE i transakcje trójstronne nie wychodziły z rejestru do
-- żadnego dokumentu. Korektę (VAT-UEK) nie da się policzyć bez tego, CO
-- FAKTYCZNIE ZŁOŻONO, więc baza przechowuje stan złożony, a nie tylko plik.
--
-- ZAŁOŻENIA:
--   * dane pochodzą z `rejestr_vat_sprzedaz` (okres, kwoty w PLN ze znakiem
--     korekty) i z `faktura_sprzedazy` (kraj, numer VAT UE, rodzaj nabywcy);
--   * kwoty w informacji są w PEŁNYCH ZŁOTYCH (TKwotaC = xsd:integer), więc
--     zaokrąglenie jest jedno, na sumie per pozycja, nie per faktura;
--   * VAT-UEK nie niesie stanu całego okresu, tylko zmiany, więc stan złożony
--     zapisujemy PEŁNY (po każdej informacji), żeby BYŁO kolejnej korekty
--     było stanem urzędu, a nie ostatnim plikiem.
--
-- `vat_ue_posrednik`: P_Dd=2 (art. 136 ust. 1-2 ustawy o VAT) — firma jest
-- pośrednikiem w uproszczonej procedurze trójstronnej. Zwykła WDT ma P_Dd=1.
-- Flaga dotyczy wyłącznie faktury sprzedaży z WDT; pilnuje tego usługa.
ALTER TABLE faktura_sprzedazy ADD COLUMN vat_ue_posrednik INTEGER NOT NULL DEFAULT 0
    CHECK (vat_ue_posrednik IN (0, 1));

-- Jedna wygenerowana informacja (plik XML na dysku). `zlozenie_id` wypełnia się
-- dopiero przy odnotowaniu złożenia; NULL znaczy „wygenerowana, nie złożona”.
-- Informacja złożona jest jedynym źródłem BYŁO dla korekty tego okresu.
CREATE TABLE vat_ue_informacja (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL CHECK (length(okres) = 7),          -- 'RRRR-MM'
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('VAT-UE', 'VAT-UEK')),
    sciezka_xml TEXT NOT NULL CHECK (length(sciezka_xml) > 0),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    zlozenie_id INTEGER UNIQUE REFERENCES zlozenie (id),
    wygenerowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX idx_vat_ue_informacja_okres ON vat_ue_informacja (okres);

CREATE TRIGGER trg_vat_ue_informacja_entity_id
AFTER INSERT ON vat_ue_informacja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE vat_ue_informacja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- PEŁNY stan informacji: jedna pozycja = jedna para (kraj, numer VAT UE, grupa,
-- flaga). `grupa` WDT (Grupa1, flaga 1/2) albo USL (Grupa3, usługi art. 28b,
-- flaga 0, bo schema nie ma dla niej P_xd). Kwota to pełne złote, nieujemne.
CREATE TABLE vat_ue_informacja_pozycja (
    informacja_id INTEGER NOT NULL REFERENCES vat_ue_informacja (id),
    grupa TEXT NOT NULL CHECK (grupa IN ('WDT', 'USL')),
    kraj TEXT NOT NULL CHECK (length(kraj) = 2),
    nr_vat TEXT NOT NULL CHECK (length(nr_vat) BETWEEN 1 AND 12),
    flaga INTEGER NOT NULL CHECK (flaga IN (0, 1, 2)),
    kwota INTEGER NOT NULL CHECK (kwota >= 0),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((grupa = 'WDT' AND flaga IN (1, 2)) OR (grupa = 'USL' AND flaga = 0)),
    PRIMARY KEY (informacja_id, grupa, kraj, nr_vat, flaga)
);

CREATE TRIGGER trg_vat_ue_informacja_pozycja_entity_id
AFTER INSERT ON vat_ue_informacja_pozycja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE vat_ue_informacja_pozycja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
