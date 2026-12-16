-- Migracja 0188: teksty i odpowiedzi tak/nie, których e-Sprawozdanie (SFJMAZ(2),
-- SFJMIZ(2)) wymaga, a których program nie wyprowadza z ksiąg: uproszczenia (P_4),
-- założenie kontynuacji działalności (P_5A, P_5B i jego opis) oraz informacja
-- dodatkowa.
--
-- Wiersz jest na rok kalendarzowy, bo sprawozdanie roczne kończy się 31 grudnia,
-- a te teksty zmieniają się najwyżej raz na rok. Brak wiersza albo pustego pola to
-- pozycja do uzupełnienia przed eksportem, nie wartość domyślna.

BEGIN;

CREATE TABLE sprawozdanie_teksty (
    rok INTEGER PRIMARY KEY CHECK (rok BETWEEN 1900 AND 2999),
    uproszczenia TEXT CHECK (uproszczenia IS NULL OR trim(uproszczenia) <> ''),
    kontynuacja TEXT CHECK (kontynuacja IS NULL OR kontynuacja IN ('tak', 'nie')),
    zagrozenie TEXT CHECK (zagrozenie IS NULL OR zagrozenie IN ('tak', 'nie')),
    zagrozenie_opis TEXT CHECK (zagrozenie_opis IS NULL OR trim(zagrozenie_opis) <> ''),
    informacja_dodatkowa TEXT CHECK (informacja_dodatkowa IS NULL OR trim(informacja_dodatkowa) <> ''),

    utworzono TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

COMMIT;
