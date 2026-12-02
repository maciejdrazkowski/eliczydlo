-- Migracja 0038 — jeden rejestr złożeń dokumentów do urzędów.
--
-- POWÓD: program potrafił udowodnić WYSYŁKĘ tylko tam,
-- gdzie sam ją wykonywał: `jpk_v7m_wysylka` i `proba_wysylki_ksef`.
-- Deklaracja ZUS DRA składana przez ePłatnik nie zostawiała w bazie
-- żadnego śladu — `wplata` dowodzi zapłaty, ale zapłata i złożenie
-- deklaracji to dwa osobne obowiązki z osobnymi sankcjami. Po
-- złożeniu DRA za 08-2026 dowód trzeba było odszukiwać ręcznie
-- w portalu ZUS.
--
-- ZAKRES. Ta tabela przyjmuje złożenia, których program NIE wykonuje
-- sam: ZUS DRA (ZUS nie udostępnia API dla płatnika —
-- e-Deklaracje, CEIDG. Tory JPK
-- i KSeF zostają nietknięte; scala je dopiero widok `v_zlozenie`,
-- który czyta z trzech miejsc naraz. Świadomie NIE przenoszę tam
-- działających ścieżek wysyłki: przebudowa sprawdzonego kodu nie
-- kupuje niczego, czego widok nie daje taniej.
--
-- `zrodlo` rozstrzyga, skąd wpis pochodzi: 'program' (wysłał kod)
-- albo 'recznie' (człowiek odhaczył po złożeniu w cudzym portalu).
-- Bez tej kolumny rejestr sugerowałby, że program wysłał coś, czego
-- nie wysłał — a to jest dokładnie ten rodzaj deklaracji zamiast
-- dowodu, którego reszta programu unika.

CREATE TABLE IF NOT EXISTS zlozenie (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Kanał, którym dokument poszedł do urzędu.
    kanal TEXT NOT NULL
        CHECK (kanal IN ('zus_dra', 'edeklaracje', 'ceidg', 'inny')),
    -- Nazwa dokumentu tak, jak nazywa go urząd: 'ZUS DRA', 'PIT-36L',
    -- 'VAT-R', 'CEIDG-1'.
    rodzaj TEXT NOT NULL CHECK (length(rodzaj) > 0),
    -- 'YYYY-MM' dla dokumentów miesięcznych, 'YYYY' dla rocznych,
    -- NULL dla dokumentów bezokresowych (zgłoszenia, aktualizacje).
    okres TEXT CHECK (okres IS NULL OR length(okres) IN (4, 7)),
    -- Identyfikator nadany przez urząd albo przez portal: '01 08-2026'
    -- dla DRA, numer referencyjny dla e-Deklaracji, numer sprawy CEIDG.
    identyfikator TEXT,
    -- Kwota jako TEKST, tak jak w `wplata` — NULL, gdy dokument nie
    -- niesie kwoty (zgłoszenie, aktualizacja danych).
    kwota TEXT CHECK (kwota IS NULL OR length(kwota) > 0),
    -- Data albo znacznik czasu złożenia, wprost z potwierdzenia urzędu.
    zlozono TEXT NOT NULL CHECK (length(zlozono) >= 10),
    status TEXT NOT NULL
        CHECK (status IN ('wyslane', 'przyjete', 'odrzucone')),
    zrodlo TEXT NOT NULL CHECK (zrodlo IN ('program', 'recznie')),
    -- Ścieżka do pobranego poświadczenia (UPO, UPP, potwierdzenie
    -- przedłożenia). Plik zostaje na dysku, w bazie tylko wskazanie.
    sciezka_potwierdzenia TEXT,
    uwagi TEXT,
    utworzono TEXT NOT NULL DEFAULT (datetime('now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_zlozenie_okres
    ON zlozenie (kanal, okres);

CREATE INDEX IF NOT EXISTS idx_zlozenie_entity
    ON zlozenie (entity_id);

CREATE TRIGGER IF NOT EXISTS trg_zlozenie_entity_id
AFTER INSERT ON zlozenie
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zlozenie
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Wspólny odczyt: tabela `zlozenie` plus dwa istniejące tory wysyłki.
-- KSeF wchodzi tylko próbami ROZSTRZYGNIĘTYMI pomyślnie; próba otwarta
-- (`zakonczono_ts IS NULL`) nie dowodzi niczego i nie wolno jej
-- pokazywać jako złożenia (migracja 0014, ten sam argument).
CREATE VIEW IF NOT EXISTS v_zlozenie AS
SELECT
    'zus_i_inne' AS zrodlo_wiersza,
    kanal,
    rodzaj,
    okres,
    identyfikator,
    kwota,
    zlozono,
    status,
    zrodlo,
    sciezka_potwierdzenia,
    entity_id
FROM zlozenie

UNION ALL

SELECT
    'jpk' AS zrodlo_wiersza,
    'jpk_v7m' AS kanal,
    'JPK_V7M' AS rodzaj,
    okres,
    numer_referencyjny AS identyfikator,
    NULL AS kwota,
    wyslano_ts AS zlozono,
    CASE status
        WHEN 'przetworzone' THEN 'przyjete'
        WHEN 'odrzucone' THEN 'odrzucone'
        ELSE 'wyslane'
    END AS status,
    'program' AS zrodlo,
    sciezka_upo AS sciezka_potwierdzenia,
    '' AS entity_id
FROM jpk_v7m_wysylka

UNION ALL

SELECT
    'ksef' AS zrodlo_wiersza,
    'ksef' AS kanal,
    'Faktura KSeF' AS rodzaj,
    NULL AS okres,
    nr_ksef AS identyfikator,
    NULL AS kwota,
    zakonczono_ts AS zlozono,
    CASE wynik
        WHEN 'przyjeta' THEN 'przyjete'
        WHEN 'odrzucona' THEN 'odrzucone'
        ELSE 'wyslane'
    END AS status,
    'program' AS zrodlo,
    NULL AS sciezka_potwierdzenia,
    '' AS entity_id
FROM proba_wysylki_ksef
WHERE zakonczono_ts IS NOT NULL
  AND wynik IN ('przyjeta', 'wyslana');
