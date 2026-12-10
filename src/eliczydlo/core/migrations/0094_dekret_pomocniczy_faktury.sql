-- Dekrety pomocnicze faktury sprzedaży: wpłata zaliczki (ZAL, 130 / 201) i rozliczenie
-- zaliczek (ROZ, 201 / 200). Nie niosą `dokument_id`, bo `ksiegi.dekretacja.dekret_dokumentu`
-- zna jeden czynny dekret na dokument; przypisanie do faktury trzyma ta tabela. Bez niej
-- korekta ZAL i ROZ nie wie, które dekrety stornować.
--
-- Wiersz powstaje w tej samej transakcji co dekret i potem się go nie zmienia. Rola jest
-- nazwą księgową dekretu, nie numerem konta.
CREATE TABLE IF NOT EXISTS dekret_pomocniczy_faktury (
    dekret_id INTEGER PRIMARY KEY REFERENCES dekret (id),
    faktura_id INTEGER NOT NULL REFERENCES faktura_sprzedazy (id),
    rola TEXT NOT NULL CHECK (rola IN ('wplata_zaliczki', 'rozliczenie_zaliczek')),
    entity_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS ix_dekret_pomocniczy_faktura
    ON dekret_pomocniczy_faktury (faktura_id, rola);
