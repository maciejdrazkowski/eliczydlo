-- Migracja 0133: różnice kursowe z art. 24c ustawy o PIT przy parze faktura
-- w walucie obcej i pozycja wyciągu przypisana do tej faktury.
--
-- POWÓD. Koszt z faktury zakupu w walucie (netto_pln, migracja 0050) i przychód
-- z faktury sprzedaży w walucie (netto_pln_kpir, migracja 0065) liczą się po kursie
-- NBP z dnia powstania. Zapłata albo wpływ w innym dniu dają inną wartość w złotych.
-- Ta różnica to koszt albo przychód z art. 24c ust. 2 i 3, więc wchodzi do KPiR
-- w miesiącu zapłaty jako dowód wewnętrzny (`kpir_wpis.zrodlo_typ =
-- 'dowod_wewnetrzny'`, a `zrodlo_typ` już to dopuszcza; tabela `kpir_wpis` bez zmian).
--
-- Tabela wiąże pozycję wyciągu z wpisem KPiR, żeby różnicę dało się wskazać i
-- nie zaksięgować dwa razy. Jedna para na pozycję (UNIQUE `pozycja_id`), jedna
-- zapłata na fakturę (UNIQUE na każdą fakturę, NULL nie kolidują): program liczy
-- różnicę z zapłaty całej faktury, a zapłat częściowych nie rozdziela.
--
-- Kwoty jako TEXT/Decimal, nigdy REAL. `wartosc_nbp_pln` to część netto faktury
-- po kursie NBP, `wartosc_platnosci_pln` ta sama część po kursie dnia zapłaty albo
-- wpływu. `kurs_platnosci` to kurs podany przez człowieka dla rachunku w walucie
-- faktury; NULL, gdy zapłata była w złotych (kurs wynika z kwoty).

BEGIN;

CREATE TABLE roznica_kursowa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pozycja_id INTEGER NOT NULL UNIQUE REFERENCES wyciag_pozycja (id),
    faktura_zakupu_id INTEGER UNIQUE REFERENCES faktura_zakupu (id),
    faktura_sprzedazy_id INTEGER UNIQUE REFERENCES faktura_sprzedazy (id),
    data_platnosci TEXT NOT NULL,                 -- 'YYYY-MM-DD', dzień zapłaty albo wpływu
    wartosc_nbp_pln TEXT NOT NULL,
    wartosc_platnosci_pln TEXT NOT NULL,
    kurs_platnosci TEXT,
    kpir_wpis_id INTEGER NOT NULL UNIQUE REFERENCES kpir_wpis (id),
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    entity_id TEXT NOT NULL DEFAULT '',
    CHECK ((faktura_zakupu_id IS NULL) <> (faktura_sprzedazy_id IS NULL))
);

CREATE TRIGGER trg_roznica_kursowa_entity_id
AFTER INSERT ON roznica_kursowa
WHEN NEW.entity_id = '' AND EXISTS (SELECT 1 FROM podmiot)
BEGIN
    UPDATE roznica_kursowa
       SET entity_id = (SELECT entity_id FROM podmiot)
     WHERE rowid = NEW.rowid;
END;

COMMIT;
