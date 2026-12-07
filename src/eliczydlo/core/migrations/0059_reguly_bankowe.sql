-- Migracja 0059: reguły bankowe dla pozycji wyciągu bez faktury oraz
-- asercje sald wyciągów.
--
-- Trzy nowe tabele. Wszystkie dotyczą tego samego zadania: pozycja wyciągu, która nie pasuje do żadnej faktury,
-- może zostać rozpoznana po TWARDYCH cechach (numer rachunku odbiorcy
-- równy mikrorachunkowi podatkowemu z NIP podatnika albo rachunkowi
-- składkowemu ZUS z config.toml [zus]; tytuł zgodny z regułą zapisaną
-- przez użytkownika) i zaproponowana jako wpis — wpłata w ewidencji
-- `wplata` albo klasifikacja (prowizja bankowa). PROGRAM NICZEGO NIE
-- KSIĘGUJE SAM: decyzja użytkownika (zatwierdzenie, odrzucenie, korekta
-- okresu) jest osobnym wierszem, a faktyczną wpłatę tworzy ta sama
-- usługa, którą woła `podatki wplata dodaj`.

-- Reguły tytułów zapisane przez użytkownika. `wzorzec` przechowujemy
-- znormalizowany (białe znaki złożone w jedno, tekst obniżony) —
-- dopasowanie to znormalizowany `contains`, nie wyrażenie regularne,
-- żeby reguła zapisana przez księgowego działała dokładnie tak, jak ją
-- widzi. Unikalny wzorzec zapobiega dwóm regułom o identycznej treści,
-- których kolejność byłaby przypadkowa.
CREATE TABLE IF NOT EXISTS bank_regula (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wzorzec TEXT NOT NULL UNIQUE,
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('podatek', 'zus', 'prowizja')),
    etykieta TEXT NOT NULL,
    aktywna INTEGER NOT NULL DEFAULT 1,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Ten sam wzorzec znacznika podmiotu co w migracji 0031 (wyzwalacz, nie
-- DEFAULT, bo wartość jest różna w każdej instalacji).
CREATE TRIGGER IF NOT EXISTS trg_bank_regula_entity_id
AFTER INSERT ON bank_regula
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE bank_regula
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Wyciąg jako CAŁOŚĆ (saldo otwarcia i zamknięcia z pól :60F:/.:62F:
-- MT940). Do dziś baza trzymała wyłącznie pozycje (`wyciag_pozycja`,
-- migracja 0007), a parser sprawdzał zgodność sald w locie i odmawiał
-- całego importu przy rozjeździe — rozjazd nie dawał się więc pokazać
-- w skrzynce pracy z kwotą różnicy. Od tej migracji wyciąg zapisujemy
-- z saldami, a zgodność (saldo otwarcia + suma pozycji = saldo
-- zamknięcia; saldo otwarcia = saldo zamknięcia poprzedniego wyciągu)
-- liczy czysta funkcja `bank.salda.rozjazdy` nad bazą. Pozycje CSV nie
-- mają sald i nie tworzą wierszy tej tabeli — brak danych to brak
-- asercji, nigdy zgadywanie.
CREATE TABLE IF NOT EXISTS bank_wyciag (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rachunek_wlasny TEXT NOT NULL,
    numer TEXT,                            -- referencja wyciągu z pola :20:
    saldo_otwarcia TEXT NOT NULL,          -- Decimal jako TEXT, z pola :60F:/.:60M:
    saldo_zamkniecia TEXT,                 -- Decimal jako TEXT, z pola :62F:/.:62M:; NULL, gdy plik kończy się bez zamknięcia
    data_otwarcia TEXT,                    -- 'YYYY-MM-DD' z pola :60F:/.:60M:
    data_zamkniecia TEXT,                  -- 'YYYY-MM-DD' z pola :62F:/.:62M:
    zrodlo_pliku TEXT NOT NULL,
    hash_wyciagu TEXT NOT NULL UNIQUE,     -- idempotencja: rachunek | numer | salda | data zamknięcia
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE TRIGGER IF NOT EXISTS trg_bank_wyciag_entity_id
AFTER INSERT ON bank_wyciag
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE bank_wyciag
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Decyzja użytkownika o propozycji wpisu. JEDNO aktualne
-- rozstrzygnięcie na pozycję (indeks unikalny) — ten sam wzorzec co
-- `rozstrzygniecie_duplikatu` (migracja 0030) i
-- `wyciag_pozycja_bez_dopasowania` (migracja 0031): pełną historię
-- niesie `dziennik_zdarzen`, tabela trzyma stan bieżący. Bez tej
-- tabeli odrzucona propozycja wracałaby na listę przy każdym
-- odświeżeniu — ręczna decyzja nie ma być nadpisywana ani proponowana
-- ponownie.
CREATE TABLE IF NOT EXISTS bank_propozycja_decyzja (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    pozycja_id INTEGER NOT NULL REFERENCES wyciag_pozycja (id),

    decyzja TEXT NOT NULL CHECK (decyzja IN ('zatwierdzona', 'odrzucona')),
    rodzaj TEXT CHECK (rodzaj IN ('podatek', 'zus', 'prowizja')),
    rodzaj_wplaty TEXT,                    -- wplaty.RODZAJ_*, gdy decyzja wskazuje wpłatę
    okres TEXT,                            -- 'RRRR-MM' po ewentualnej korekcie użytkownika
    data_wplaty TEXT,                      -- 'YYYY-MM-DD' po ewentualnej korekcie
    -- Bez `ON DELETE`: wpłatę wskazaną przez decyzję usuwa tylko cofnięcie
    -- decyzji (`uslugi.bank.cofnij_decyzje_propozycji`), nigdy gole `DELETE`.
    wplata_id INTEGER REFERENCES wplata (id),
    -- Prawda, gdy zatwierdzenie utworzyło wpłatę; fałsz, gdy dowiązało wpłatę
    -- wpisaną wcześniej ręcznie. Od tego zależy, czy cofnięcie usunie wpłatę,
    -- czy tylko ją odepnie od pozycji.
    wplata_utworzona INTEGER NOT NULL DEFAULT 0 CHECK (wplata_utworzona IN (0, 1)),
    rozstrzygnieto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK (wplata_utworzona = 0 OR wplata_id IS NOT NULL)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_bank_propozycja_decyzja_pozycja
    ON bank_propozycja_decyzja (pozycja_id);

CREATE TRIGGER IF NOT EXISTS trg_bank_propozycja_decyzja_entity_id
AFTER INSERT ON bank_propozycja_decyzja
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE bank_propozycja_decyzja
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;