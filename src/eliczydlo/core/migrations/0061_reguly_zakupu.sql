-- Migracja 0061: reguły księgowania zakupu według NIP sprzedawcy.

-- Jedna reguła na jednego sprzedawcę: kolumna KPiR, prawo do odliczenia
-- VAT i flaga środka trwałego, które program PODPOWIEDZA przy księgowaniu
-- (`kpir zaksieguj zakup`, okno i strona). Reguła nigdy nie księguje
-- sama — wpis powstaje wyłącznie z decyzji użytkownika, więc żadna
-- kolumna nie przejmuje wartości bez zatwierdzenia. NIP jest unikalny:
-- dwie reguły dla tego samego sprzedawcy różniłyby tylko kolejnością
-- odczytu, czyli przypadkiem.
CREATE TABLE IF NOT EXISTS regula_zakupu (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sprzedawca_nip TEXT NOT NULL UNIQUE,
    kolumna_kosztu TEXT NOT NULL CHECK (kolumna_kosztu IN ('12', '13', '14', '15')),
    -- 'pelne', 'czesciowe' (pojazd mieszany, art. 86a ustawy o VAT) albo
    -- 'brak'. Proporcja odliczenia jest treścią reguły tylko przy
    -- 'czesciowe' — CHECK nie dopuszcza proporcji bez częściowego.
    prawo_do_odliczenia TEXT NOT NULL CHECK (prawo_do_odliczenia IN ('pelne', 'czesciowe', 'brak')),
    proporcja_odliczenia TEXT CHECK (proporcja_odliczenia IS NULL OR prawo_do_odliczenia = 'czesciowe'),
    srodek_trwaly INTEGER NOT NULL CHECK (srodek_trwaly IN (0, 1)),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Ten sam wzorzec znacznika podmiotu co w migracji 0059 (wyzwalacz, nie
-- DEFAULT, bo wartość jest różna w każdej instalacji).
CREATE TRIGGER IF NOT EXISTS trg_regula_zakupu_entity_id
AFTER INSERT ON regula_zakupu
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE regula_zakupu
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

-- Odrzucona propozycja reguły (licznik jednakowych decyzji osiągnął
-- próg z configu, właściciel nie zapisał reguły). Bez trwałego zapisu
-- ta sama propozycja wracałaby po każdym kolejnym księgowaniu tego
-- sprzedawcy. Odrzucenie należy do DECYZJI, nie do sprzedawcy: klucz to
-- cały układ (NIP, kolumna, odliczenie, proporcja, środek trwały), więc
-- odrzucony układ nie wraca, dopóki decyzje księgowania wyglądają tak
-- samo, a zmiana decyzji (inna kolumna, inne odliczenie) może proponować
-- od nowa. Zapisana reguła rozstrzyga wyłącznie propozycję swojej
-- decyzji; nowe odrzucenie tego samego układu odświeża tylko datę.
CREATE TABLE IF NOT EXISTS odrzucona_propozycja_reguly (
    sprzedawca_nip TEXT NOT NULL,
    kolumna_kosztu TEXT NOT NULL CHECK (kolumna_kosztu IN ('12', '13', '14', '15')),
    prawo_do_odliczenia TEXT NOT NULL CHECK (prawo_do_odliczenia IN ('pelne', 'czesciowe', 'brak')),
    -- Pusty napis = odliczenie bez proporcji (pełne albo brak). Treść
    -- porównuje kod w znormalizowanej postaci ułamka (0.5 == 0.50), więc
    -- dwa zapisy tej samej proporcji trafiają w ten sam wiersz.
    proporcja_odliczenia TEXT NOT NULL DEFAULT '',
    srodek_trwaly INTEGER NOT NULL CHECK (srodek_trwaly IN (0, 1)),
    -- Ten sam znacznik podmiotu co w `regula_zakupu` (zapadka z
    -- `test_core_podmiot`); kod nie wymienia go w INSERT — stampuje
    -- wyzwalacz.
    entity_id TEXT NOT NULL DEFAULT '',
    odrzucono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia, proporcja_odliczenia, srodek_trwaly)
);

CREATE INDEX IF NOT EXISTS idx_regula_zakupu_nip ON regula_zakupu (sprzedawca_nip);
CREATE TRIGGER IF NOT EXISTS trg_odrzucona_propozycja_reguly_entity_id
AFTER INSERT ON odrzucona_propozycja_reguly
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE odrzucona_propozycja_reguly
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
