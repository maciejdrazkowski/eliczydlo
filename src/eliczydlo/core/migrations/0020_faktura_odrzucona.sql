-- Migracja 0020: odrzucenie faktury przez KSeF i faktura zastępcza.
--
-- Do tej pory program znał dwa końce wysyłki: przyjęto (jest numer KSeF)
-- albo nie wiadomo (próba otwarta, `0014`). Trzeci koniec — KSeF
-- powiedział WPROST „nie" — nie miał gdzie zamieszkać: faktura zostawała
-- ze statusem `wyslana`, nie do odróżnienia od takiej, która czeka.
--
-- To nie jest stan teoretyczny. Odrzucenie z powodu błędu w treści
-- (zły NIP, niezgodna suma, brak wymaganego pola) jest zwykłym
-- zdarzeniem przy pierwszych fakturach. Faktura odrzucona NIE ISTNIEJE
-- w KSeF, więc:
--   * nie wolno jej zaksięgować w KPiR ani wpuścić do rejestru VAT —
--     byłby to przychód z dokumentu, którego nie ma,
--   * nie wolno jej wysłać ponownie „tak jak była", bo to ta sama
--     odrzucona treść,
--   * jej numer NIE wraca do puli (zasada z migracji 0004): numeracja
--     ma być ciągła i nieodwracalna, a dziura po odrzuconej fakturze
--     jest łatwiejsza do wytłumaczenia niż dwie różne faktury o tym
--     samym numerze.
--
-- Stąd `zastepuje_fakture_id`: poprawiona faktura dostaje NOWY numer i
-- wskazuje na odrzuconą. Bez tego wskazania w księdze zostaje numer,
-- który się nie pojawia, i nikt po latach nie odtworzy, dlaczego.
--
-- `powod_odrzucenia` trzyma to, co powiedział KSeF, dosłownie. Własne
-- streszczenie cudzej odmowy jest bezużyteczne dokładnie wtedy, gdy
-- trzeba ją zrozumieć.

ALTER TABLE faktura_sprzedazy ADD COLUMN powod_odrzucenia TEXT;

ALTER TABLE faktura_sprzedazy ADD COLUMN zastepuje_fakture_id INTEGER
    REFERENCES faktura_sprzedazy (id);

CREATE INDEX IF NOT EXISTS idx_faktura_sprzedazy_zastepuje
    ON faktura_sprzedazy (zastepuje_fakture_id);
