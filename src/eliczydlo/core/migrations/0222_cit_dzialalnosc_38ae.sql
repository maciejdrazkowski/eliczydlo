-- Odpowiedź spółki o działalność z art. 38ae ust. 4 pkt 1 ustawy o CIT (DU/2026/1584 art. 24):
-- czy prowadzi wydobycie gazu lub ropy, produkcję paliw ciekłych, obrót gazem, paliwami lub
-- ropą, przesył albo dystrybucję energii. Odpowiedź wpisuje człowiek w kartotece CIT, której
-- dotyczy. NULL znaczy brak odpowiedzi; program pyta dopiero, gdy przychód roku poprzedniego
-- przekracza próg z przepisu, więc istniejące kartoteki nie wymagają wpisu.
ALTER TABLE profil_cit ADD COLUMN dzialalnosc_38ae TEXT
    CHECK (dzialalnosc_38ae IS NULL OR dzialalnosc_38ae IN ('tak', 'nie'));
