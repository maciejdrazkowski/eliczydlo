-- Migracja 0006: JPK_V7M wygenerowane per okres
-- (dla ciągłości P_39 "nadwyżka z poprzedniej deklaracji" narastająco
-- między okresami oraz dla uzgodnienia KPIR<->JPK) i archiwum
-- wysyłek do e-bramki JPK_VAT z UPO.
--
-- `jpk` jest CZYSTYM KONSUMENTEM rejestrów VAT i KPIR —
-- te dwie tabele są WŁASNYMI danymi modułu `jpk` (wynik jego własnej
-- pracy), nie zapisem do cudzych tabel.

CREATE TABLE IF NOT EXISTS jpk_v7m_deklaracja (
    okres TEXT PRIMARY KEY,               -- 'YYYY-MM'
    sciezka_xml TEXT NOT NULL,
    -- Pola deklaracyjne kluczowe dla ciągłości narastającej i uzgodnienia
    -- KPIR<->JPK — kwoty jako TEXT (Decimal), zero float w
    -- modułach domenowych.
    p_37_suma_podstaw TEXT NOT NULL,       -- łączna wysokość podstawy opodatkowania (sprzedaż)
    p_38_podatek_nalezny TEXT NOT NULL,
    p_48_podatek_naliczony TEXT NOT NULL,
    p_51_do_zaplaty TEXT NOT NULL,
    p_53_nadwyzka_naliczonego TEXT NOT NULL,
    p_62_do_przeniesienia TEXT NOT NULL,   -- staje się P_39 następnego okresu
    wygenerowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS jpk_v7m_wysylka (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL REFERENCES jpk_v7m_deklaracja (okres),
    tryb_autoryzacji TEXT NOT NULL CHECK (tryb_autoryzacji IN ('token_eus', 'dane_autoryzujace')),
    srodowisko TEXT NOT NULL DEFAULT 'test' CHECK (srodowisko IN ('test', 'prod')),
    status TEXT NOT NULL DEFAULT 'wyslane'
        CHECK (status IN ('wyslane', 'przetworzone', 'odrzucone')),
    numer_referencyjny TEXT,
    upo_ref TEXT,
    sciezka_upo TEXT,
    komunikat_bledu TEXT,
    wyslano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_jpk_v7m_wysylka_okres ON jpk_v7m_wysylka (okres);
