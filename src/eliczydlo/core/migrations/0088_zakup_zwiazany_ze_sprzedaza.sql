-- Migracja 0088: decyzja właściciela, że zakup z wpływem przed dniem utraty
-- zwolnienia z VAT jest związany ze sprzedażą opodatkowaną (art. 91 ust. 7d
-- ustawy o VAT: korekta podatku naliczonego dokonywana w deklaracji za okres,
-- w którym wystąpiła zmiana prawa do obniżenia podatku, czyli w miesiącu utraty).
--
-- Wiersz powstaje wyłącznie z decyzji właściciela (ekran VAT i JPK, CLI albo
-- strona, jedna usługa `uslugi.zwolnienie_vat.ustaw_zwiazek_zakupu`). Brak wiersza
-- znaczy „nie ustalono”: zakup zostaje poza P_48 w swoim okresie. Wiersz nie
-- rusza okresu zakupu w rejestrze; przenosi jego VAT do P_48 miesiąca utraty.
-- Data decyzji jest częścią treści, bo od niej zależy, w którym momencie
-- właściciel oświadczył zamiar i brak towaru zużytego do dnia utraty.
CREATE TABLE IF NOT EXISTS zakup_zwiazany_ze_sprzedaza (
    faktura_zakupu_id INTEGER PRIMARY KEY REFERENCES faktura_zakupu (id),
    data_decyzji TEXT NOT NULL CHECK (date(data_decyzji) IS data_decyzji),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT ''
);

-- Ten sam wzorzec znacznika podmiotu co w migracji 0061 (wyzwalacz, nie
-- DEFAULT, bo wartość jest różna w każdej instalacji).
CREATE TRIGGER IF NOT EXISTS trg_zakup_zwiazany_ze_sprzedaza_entity_id
AFTER INSERT ON zakup_zwiazany_ze_sprzedaza
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE zakup_zwiazany_ze_sprzedaza
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;
