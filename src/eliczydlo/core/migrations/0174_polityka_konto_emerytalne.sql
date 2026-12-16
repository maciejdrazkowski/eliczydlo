-- Migracja 0174: analityka konta 405 z częścią emerytalną (załącznik nr 5,
-- B.V „w tym: emerytalne”).
--
-- Którą analityką spółka księguje składkę emerytalną, decyduje ona sama,
-- więc wskazanie trafia do polityki rachunkowości, a nie jest zgadywane
-- z nazwy konta. NULL znaczy „nie wskazano”: sprawozdanie odmawia dopiero
-- wtedy, gdy na koncie 405 jest kwota, a wskazania brak.

BEGIN;

ALTER TABLE polityka_rachunkowosci ADD COLUMN konto_emerytalne TEXT
    CHECK (konto_emerytalne IS NULL OR konto_emerytalne GLOB '405.?*');

COMMIT;
