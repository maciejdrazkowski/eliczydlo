-- Migracja 0039 — „nie księguję tej faktury zakupu".
--
-- POWÓD. O fakturze zakupu pobranej z KSeF za sierpień
-- 2026 użytkownik nie chce księgować tej faktury.
-- Program nie miał JAK tego zapisać. Faktura zostawała
-- `status_ksiegowania = 'niezaksiegowana'`, a `uslugi.rozliczenie`
-- (pętla po `ksef.widok.faktury_zakupu_roku`) czytała ten stan jako
-- „dowód jeszcze nie wszedł do księgi" i blokowała zamknięcie miesiąca
-- oraz wysyłkę. Blokada nie do zdjęcia inaczej niż zaksięgowaniem —
-- czyli zrobieniem dokładnie tego, czego właściciel nie chce.
--
-- TABELA OBOK, NIE NOWA WARTOŚĆ W `status_ksiegowania`. Ten sam wybór
-- i te same trzy argumenty co w migracji 0030
-- (`rozstrzygniecie_duplikatu`), które tu obowiązują co do słowa:
-- werdykt właściciela jest faktem o DECYZJI, nie właściwością dowodu;
-- faktura pobrana z KSeF jest dowodem zewnętrznym i ma zostać
-- nietknięta; rozstrzygnięcie ma dać się cofnąć, a historię zmian
-- niesie `dziennik_zdarzen`, nie ta tabela.
--
-- Droga przeciwna byłaby dopisaniem `'pominieta'` do `CHECK` na
-- `faktura_zakupu.status_ksiegowania`. SQLite nie zmienia `CHECK` przez
-- `ALTER`, więc to jest pełna przebudowa tabeli wzorem migracji 0009
-- (nowa tabela, `INSERT … SELECT`, `DROP`, `RENAME` przy
-- `PRAGMA foreign_keys = OFF`) — przebudowa tabeli z dowodami
-- zewnętrznymi po to, żeby zapisać zdanie człowieka.
--
-- TRZECI KLUCZ OBCY NA `faktura_zakupu(id)`. Komentarz
-- `0009_faktura_zakupu_kwoty_decimal.sql:19` wymienia dwie tabele
-- wskazujące na `faktura_zakupu(id)` — `rejestr_vat_zakup` i
-- `wyciag_pozycja` — i to dlatego tamta przebudowa szła przy
-- `PRAGMA foreign_keys = OFF`. Ta tabela jest TRZECIA: każda przyszła
-- przebudowa `faktura_zakupu` musi ją uwzględnić, a `0009:19` przestało
-- być pełną listą.
--
-- POWÓD JEST OBOWIĄZKOWY i niepusty (`CHECK (trim(powod) <> '')`).
-- Reguła 5 (AGENTS.md): program nie zgaduje. Pominięcie bez powodu jest
-- dokładnie tą odpowiedzią, której przy kontroli krzyżowej zabraknie —
-- faktura wystawiona na NIP firmy istnieje w rejestrze Ministerstwa
-- Finansów niezależnie od tego, co zrobi ten program.

CREATE TABLE IF NOT EXISTS pominiecie_faktury_zakupu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    faktura_zakupu_id INTEGER NOT NULL UNIQUE
        REFERENCES faktura_zakupu (id),

    -- Tekst swobodny, nie lista zamknięta: lista bez dopracowanej
    -- treści pozycji kończy się wybieraniem pierwszej z brzegu.
    powod TEXT NOT NULL CHECK (trim(powod) <> ''),

    pominieto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Ten sam wzorzec co każda inna tabela biznesowa (migracja 0016,
-- naprawione dla `zakres_skladek_okresu` w 0028) — wyzwalacz, nie
-- DEFAULT, bo wartość jest różna w każdej instalacji. Tabela jest tu
-- NOWA (zero wierszy sprzed tej migracji), więc nie ma czego
-- backfillować.
CREATE TRIGGER IF NOT EXISTS trg_pominiecie_faktury_zakupu_entity_id
AFTER INSERT ON pominiecie_faktury_zakupu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE pominiecie_faktury_zakupu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
