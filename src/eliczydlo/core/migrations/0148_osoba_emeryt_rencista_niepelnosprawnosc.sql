-- Karta osoby: prawo do emerytury lub renty i stopień niepełnosprawności, które idą do kodu
-- tytułu ubezpieczenia w DRA i RCA (zał. nr 24 cz. I pkt 2 i 3 rozporządzenia o dokumentach
-- rozliczeniowych, DU 2026 poz. 518): piąty znak kodu to ustalone prawo do emerytury (0 nie,
-- 1 emerytura, 2 renta), szósty to stopień niepełnosprawności (0 brak orzeczenia, 1-4 stopnie).
--
-- Domyślne 0 zachowuje dotychczasowe bazy: osoba bez wpisu ma kod tytułu jak dotąd.

ALTER TABLE ubezpieczony
    ADD COLUMN prawo_emerytury_renty TEXT NOT NULL DEFAULT '0'
    CHECK (prawo_emerytury_renty IN ('0', '1', '2'));

ALTER TABLE ubezpieczony
    ADD COLUMN stopien_niepelnosprawnosci TEXT NOT NULL DEFAULT '0'
    CHECK (stopien_niepelnosprawnosci IN ('0', '1', '2', '3', '4'));
