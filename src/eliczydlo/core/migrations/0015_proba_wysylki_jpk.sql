-- Migracja 0015: znacznik próby wysyłki JPK_V7M do bramki e-US.
--
-- Wysyłka deklaracji do urzędu jest tak samo nieodwracalna jak wysyłka
-- faktury do KSeF, a konsekwencja pomyłki jest tego samego rodzaju:
-- ponowne złożenie tej samej deklaracji to drugi dokument w rejestrze
-- urzędu, a ciche porzucenie to deklaracja uznana za niezłożoną (odsetki,
-- czynny żal).
--
-- Do tej migracji `uslugi/jpk.py` nie miało czym odróżnić „nie wysłano" od
-- „wysłano i nie wiadomo, co się stało". Zamiar wysyłki szedł do
-- `dziennik_zdarzen` jako obejście, bo `jpk_v7m_wysylka.status` ma
-- CHECK (status IN ('wyslane','przetworzone','odrzucone')) — a żadna z tych
-- trzech wartości nie znaczy „nie wiem". Dziennik zdarzeń jest jednak
-- append-only strumieniem audytu dla człowieka, nie stanem, o który wolno
-- pytać kodem: nie ma w nim czego zamknąć po powrocie z sieci, więc wpis
-- „zamiar" wyglądał tak samo pół sekundy po starcie i pół roku po udanej
-- wysyłce.
--
-- Ta tabela zapisuje ZAMIAR, w osobnej transakcji zatwierdzonej PRZED
-- żądaniem HTTP. Wiersz bez `zakonczono_ts` oznacza dokładnie jedno:
-- „wyszliśmy do bramki i nie wiemy, co się stało". Kolejna wysyłka tego
-- samego okresu przy takim wierszu jest ODMAWIANA — rozstrzygnąć może
-- wyłącznie sprawdzenie stanu po stronie urzędu (e-Urząd Skarbowy,
-- wykaz złożonych deklaracji).
--
-- Dlaczego osobna tabela, a nie kolumna w `jpk_v7m_wysylka`: tamta tabela
-- jest rejestrem ZŁOŻONYCH deklaracji (numer referencyjny, UPO) i wiersz
-- powstaje w niej dopiero po powrocie z bramki. Próba musi być trwała
-- ZANIM cokolwiek wyjdzie, i musi przetrwać także sytuację, w której
-- powrotu nie ma wcale. Przy okazji jest to append-only ślad WSZYSTKICH
-- prób, nie tylko ostatniej — przy dochodzeniu, czy doszło do podwójnego
-- złożenia, liczy się właśnie historia prób.

CREATE TABLE IF NOT EXISTS proba_wysylki_jpk (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    okres TEXT NOT NULL REFERENCES jpk_v7m_deklaracja (okres),
    srodowisko TEXT NOT NULL,
    tryb_autoryzacji TEXT NOT NULL
        CHECK (tryb_autoryzacji IN ('token_eus', 'dane_autoryzujace')),
    rozpoczeto_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    -- NULL = próba nierozstrzygnięta. Nie wolno na jej podstawie ani wysłać
    -- ponownie, ani uznać deklaracji za niezłożoną.
    zakonczono_ts TEXT,
    wynik TEXT CHECK (wynik IN ('przetworzone', 'wyslane', 'odrzucone')),
    numer_referencyjny TEXT,
    szczegoly TEXT
);

CREATE INDEX IF NOT EXISTS idx_proba_wysylki_jpk_okres
    ON proba_wysylki_jpk (okres);
