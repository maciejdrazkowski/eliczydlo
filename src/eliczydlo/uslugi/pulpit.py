"""Kompozycja danych Pulpitu GUI ("Pulpit —
Stan księgi, najbliższe terminy, co niewpisane a powinno być, lista
blokad po stronie użytkownika"). Jedno wywołanie, `dane_pulpitu`,
zbiera wszystkie cztery — GUI (`gui/`) tylko wyświetla to, co ta funkcja
zwraca; żadnej z tych rzeczy nie liczy samo."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime

from eliczydlo.core.config import RODZAJ_KSIEGI, Konfiguracja
from eliczydlo.kpir.stan import StanKsiegi, stan_ksiegi
from eliczydlo.ksiegi.model import OkresObrotowy
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.terminarz.model import Termin
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi.harmonogram import ostrzezenie_dla_pulpitu
from eliczydlo.bledy import nazwa_bledu
from eliczydlo.uslugi.rozliczenie import _blokady_uzytkownika, _miesiace_okresu_obrotowego, _odmowa_profilu

#: Napisy `Konfiguracja.rodzaj_ksiegi` — brane z `core.config
#: .RODZAJ_KSIEGI`, czyli z tego samego słownika, który tłumaczy formę
# prawną na rodzaj księgi w całym programie.
#:
#: Potrzebne WYŁĄCZNIE do wypełnienia `DanePulpitu.rodzaj_ksiegi`, które
#: GUI czyta do wyboru napisu etykiety. O TOR pyta się predykatem
#: `uslugi.ksiegi_dokumenty.prowadzi_ksiegi_handlowe`, nie porównaniem do
#: tych stałych: właściwość `cfg.rodzaj_ksiegi` ODMAWIA na configu sprzed
#: pola `[firma] forma_prawna`, a predykat na tym samym configu spokojnie
# odpowiada „nie".
_KSIEGI_HANDLOWE = RODZAJ_KSIEGI["sp_zoo"]
_KPIR = RODZAJ_KSIEGI["jdg"]

#: Napisy dla roku innego niż bieżący: luk i kompletności program nie liczy. Okno i strona biorą je stąd,
#: więc nie rozjadą się w zdaniu, które mówi „nie wiadomo”.
NAPIS_KOMPLETNOSCI_NIE_LICZONEJ = "Kompletność nie jest liczona dla roku, który jeszcze się nie zaczął."
NAPIS_LUK_NIE_LICZONYCH = "NIE WIADOMO — luki nie są liczone dla roku, który jeszcze się nie zaczął."
#: Rok sprzed założenia działalności: nie ma w nim czego księgować, więc luk się nie liczy.
POWOD_PRZED_STARTEM = "Działalność zaczęła się {start}: za {rok} rok nie ma jeszcze czego księgować."
#: Spółka bez okresu obrotowego na bieżący rok: zakres miesięcy jest pusty, więc bez tego napisu wyglądałby jak
#: „brak luk”. Program nie wie, czy miesiące nie mają dekretów, czy okresu nie założono, i tego nie zgaduje.
POWOD_BRAK_OKRESU = (
    "Brak okresu obrotowego na {rok} rok: kompletność miesięcy liczy się z okresów obrotowych, a bez okresu "
    "program nie wie, czy miesiące są zaksięgowane. Okres zakłada polecenie `ksiegi okres otworz`."
)


@dataclass(frozen=True)
class DanePulpitu:
    rok: int
    stan: StanKsiegi
    terminy: tuple[Termin, ...]
    #: Miesiące 'YYYY-MM' od początku roku wybranego (albo od
    #: `data_rozpoczecia`, jeśli późniejsza) do dziś, w których księga
    #: NIE ma żadnego wpisu — puste, jeśli `rok` różni się od bieżącego
    #: roku kalendarzowego.
    miesiace_bez_wpisow: tuple[str, ...]
    #: Opisy "DO UZUPEŁNIENIA" pól config.toml blokujących kolejne etapy
    #: (JPK, deklaracje) — puste, jeśli wszystko uzupełnione.
    blokady: tuple[str, ...]
    #: Jedno zdanie o automacie pobierania faktur z KSeF, gdy ten milczy
    # — `None`, gdy pobrania idą. Niepobrana faktura kosztowa nie
    #: zgłasza się sama: nie ma jej ani w KPiR, ani w rejestrze VAT, więc
    #: żadna inna sekcja pulpitu o niej nie wie.
    automat_pobierania: str | None
    #: `cfg.rodzaj_ksiegi` podmiotu, dla którego dane policzono
    #: (`"kpir"` albo `"ksiegi_handlowe"`). GUI (`gui/screens/pulpit.py`)
    #: czyta to pole WYŁĄCZNIE do wyboru napisu etykiety ("wpisy" kontra
    #: "dekrety") — rozgałęzienie LICZĄCE zostaje tutaj, w usłudze
    # (reguła 4),  
    rodzaj_ksiegi: str
    #: Jedno zdanie o tym, dlaczego lista `terminy` jest NIEPEŁNA —
    #: puste, gdy jest pełna. Dziś jedyny powód: spółka bez ani jednego
    #: okresu obrotowego, dla której terminu CIT-8 ani terminu
    #: sprawozdania finansowego nie ma z czego policzyć (liczą się od
    #: `okres_obrotowy.data_do`, nie z kalendarza).
    #:
    # Pole powstało z: `terminy_podmiotu` gubiła pozycję
    #: ostrzegawczą Skrzynki, więc Pulpit spółki bez okresu wyglądał
    #: dokładnie jak „nic nie czeka". Brak wiedzy ma być widoczny.
    #:
    #: JEDYNE pole tej struktury z wartością domyślną. Domyślnik nie jest
    #: wygodą wołającego (produkcyjny jest jeden — `dane_pulpitu` niżej —
    #: i wypełnia je zawsze), tylko odpowiedzią PRAWDZIWĄ: pusty napis
    #: znaczy „lista terminów jest pełna", a nie „nie wiem". Dzięki temu
    #: struktura zbudowana bez tego argumentu nie kłamie.
    terminy_uwaga: str = ""
    # Obowiązki PO TERMINIE od `data_rozpoczecia`
    #: — ta sama funkcja, co Skrzynka i `rozliczenie zaleglosci`. `None`
    #: znaczy „nie liczono” (struktura zbudowana ręcznie), nie „nic nie
    #: zalega”; `dane_pulpitu` wypełnia zawsze.
    zaleglosci: uslugi_zaleglosci.Zaleglosci | None = None
    #: Baza bez żadnego zapisu w żadnym roku (`_nowy_podmiot`). Pusty wybrany rok tego nie znaczy: na
    #: początku stycznia działająca firma nie ma jeszcze remanentu ani wpisu, a ryczałtowiec nie ma ich wcale.
    nowy_podmiot: bool = False
    #: Tylko księgi handlowe: miesiące okresów obrotowych wybranego roku do dziś, a z nich te z dekretem.
    #: GUI liczy z nich kompletność, bo `stan` dla spółki jest pusty. Dla KPiR i dla innych lat zero.
    miesiace_w_zakresie: int = 0
    miesiace_z_dekretami: int = 0
    #: `False`, gdy `rok` nie jest bieżącym rokiem kalendarzowym albo spółka nie ma okresu na ten rok. Wtedy pusta
    #: `miesiace_bez_wpisow` NIE znaczy „brak luk”, tylko „nie liczono”, więc ekrany pokazują NIE WIADOMO zamiast
    #: „Brak luk do dziś.” i „2 z 2”.
    miesiace_liczone: bool = True
    #: Powód, dla którego `miesiace_liczone` jest `False` z powodu braku okresu obrotowego w roku. Okno,
    #: strona i CLI pokazują ten sam napis. Pusty dla roku przyszłego: wtedy ekrany piszą `NAPIS_*`.
    powod_nieliczenia: str = ""
    #: Ryczałt nie prowadzi KPiR: luki liczone są z `ryczalt_przychod` (ewidencja przychodów ryczałtu), a nie z dekretów.
    ryczalt: bool = False

    @property
    def do_sprawdzenia(self) -> int:
        """Ile rzeczy wymaga uwagi: jedna liczba dla stopki okna i strony. Zero pozwala napisać, że nic
        nie wymaga uwagi, więc liczy się tu też wszystko po terminie i wszystko, czego nie ustalono."""
        return (
            len(self.blokady)
            + len(self.miesiace_bez_wpisow)
            + (1 if self.automat_pobierania else 0)
            + (1 if self.terminy_uwaga else 0)
            + (1 if self.powod_nieliczenia else 0)
            + (len(self.zaleglosci.pozycje) if self.zaleglosci is not None else 0)
            + len(self.zaleglosci_nie_ustalono)
        )

    @property
    def zaleglosci_nie_ustalono(self) -> tuple[str, ...]:
        """Zdania o okresach, dla których program nie umiał rozstrzygnąć,
        czy coś zalega (`Zaleglosci.nie_sprawdzono`) — ekran MUSI je
        pokazać, bo milczenie wyglądałoby jak „nic nie zalega”."""
        if self.zaleglosci is None:
            return ()
        return tuple(
            f"Nie ustalono za {n.okres}: {n.powod}"
            for n in self.zaleglosci.nie_sprawdzono
        )


def _nowy_podmiot(conn: sqlite3.Connection) -> bool:
    """Czy w bazie nie ma jeszcze żadnego zapisu ksiąg ani faktury, w żadnym roku i w żadnym torze."""
    return not any(
        conn.execute(f"SELECT 1 FROM {tabela} LIMIT 1").fetchone()
        for tabela in ("remanent", "kpir_wpis", "ryczalt_przychod", "dekret", "faktura_sprzedazy", "faktura_zakupu")
    )


def _zaleglosci_izolowane(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date, *, z_kopii: bool
) -> uslugi_zaleglosci.Zaleglosci:
    """Zaległości z izolacją awarii jak w Skrzynce (`skrzynka_pracy`):
    wyjątek źródła NIE kładzie Pulpitu i nie zamienia się w cichy brak
    zaległości, tylko trafia do `nie_sprawdzono` z powodem (reguła
    twarda 5). Okres w takiej pozycji to cały zakres, którego nie
    policzono."""
    try:
        return uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzisiaj, z_kopii=z_kopii)
    except Exception as blad:  # noqa: BLE001 — izolacja awarii per źródło
        zakres = f"{cfg.data_rozpoczecia:%Y-%m}–{dzisiaj:%Y-%m}"
        return uslugi_zaleglosci.Zaleglosci(
            na_dzien=dzisiaj,
            pozycje=(),
            nie_sprawdzono=(
                uslugi_zaleglosci.Nieustalone(
                    zakres, "zaległości", f"zaległości nie zostały policzone: {blad}"
                ),
            ),
        )


def _terminy_izolowane(
    cfg: Konfiguracja, conn: sqlite3.Connection, dzisiaj: date
) -> tuple[tuple[Termin, ...], str]:
    """Terminy z izolacją awarii jak w Skrzynce (`skrzynka_pracy`):
    `terminy_podmiotu` czyta bazę, więc jej wyjątek NIE kładzie Pulpitu
    i nie zamienia się w cichą pustą listę — idzie do `terminy_uwaga`
    z powodem (reguła twarda 5)."""
    try:
        return (
            tuple(uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj)),
            uslugi_skrzynka.uwaga_terminow(cfg, conn, dzisiaj),
        )
    except Exception as blad:  # noqa: BLE001 — izolacja awarii per źródło
        return (), f"Terminów nie policzono: {nazwa_bledu(blad)}: {blad}"


def _miesiace_przedzialu(od_miesiaca: str, do_miesiaca: str) -> frozenset[str]:
    """Etykiety 'YYYY-MM' od `od_miesiaca` do `do_miesiaca` włącznie; pusty zbiór, gdy `od` jest po `do`."""
    wynik: set[str] = set()
    rok, miesiac = (int(x) for x in od_miesiaca.split("-"))
    rok_do, miesiac_do = (int(x) for x in do_miesiaca.split("-"))
    while (rok, miesiac) <= (rok_do, miesiac_do):
        wynik.add(f"{rok:04d}-{miesiac:02d}")
        if miesiac == 12:
            rok, miesiac = rok + 1, 1
        else:
            miesiac += 1
    return frozenset(wynik)


def _miesiace_bez_wpisow(
    obecne: frozenset[str], od_miesiaca: str, do_miesiaca: str
) -> tuple[str, ...]:
    """Czysta arytmetyka dat na już wyliczonym zbiorze `obecne` (etykiety
    'YYYY-MM' miesięcy, które MAJĄ wpis albo dekret) — bez żadnej reguły
    podatkowej, tylko wyliczenie brakujących etykiet w przedziale
    [od_miesiaca, do_miesiaca].

    Używa jej WYŁĄCZNIE tor KPiR (`obecne` = `{m.miesiac for m in stan
    .miesiace}`). Tor ksiąg rachunkowych liczy inaczej i nie może inaczej:
    jego kandydatami są miesiące okresów obrotowych, nie każdy miesiąc
    przedziału — patrz `dane_pulpitu` i."""
    if od_miesiaca > do_miesiaca:
        return ()
    return tuple(sorted(_miesiace_przedzialu(od_miesiaca, do_miesiaca) - obecne))


def _okresy_roku(conn: sqlite3.Connection, rok: int) -> list[OkresObrotowy]:
    """Okresy obrotowe nachodzące na rok kalendarzowy `rok`.

    Pulpit pyta o ROK (bo taki jest jego przełącznik u góry ekranu), a
    spółka księguje w OKRESACH — i te dwie skale nie muszą się pokrywać
    Lista bywa dłuższa niż jednoelementowa:
    okres kończący się w połowie roku i następny po nim nachodzą na ten
    sam rok kalendarzowy."""
    return [
        okres
        for okres in uslugi_ksiegi.okresy(conn)
        if okres.data_od.year <= rok <= okres.data_do.year
    ]


def _miesiace_okresow(okresy: list[OkresObrotowy]) -> frozenset[str]:
    """Miesiące ('RRRR-MM') należące do któregokolwiek z `okresow`.

    Wyliczane `uslugi.rozliczenie._miesiace_okresu_obrotowego` — tą samą
    arytmetyką, którą `waliduj_gotowosc_roku` wybiera miesiące do
    sprawdzenia przy zamykaniu roku spółki. Druga kopia tej pętli
    rozjechałaby Pulpit z bramą zamknięcia przy pierwszym okresie
    dłuższym niż dwanaście miesięcy."""
    miesiace: set[str] = set()
    for okres in okresy:
        miesiace.update(_miesiace_okresu_obrotowego(okres))
    return frozenset(miesiace)


def _miesiace_z_dekretow(
    conn: sqlite3.Connection, okresy: list[OkresObrotowy]
) -> frozenset[str]:
    """Miesiące, w których dziennik księgowań `okresow` ma choć jeden
    dekret — z DOWOLNYM statusem (dekret roboczy też się liczy: skoro
    istnieje, miesiąc nie jest "bez wpisu"; to, że czeka na zatwierdzenie,
    jest osobnym problemem, zgłaszanym w kroku 3 procesu miesięcznego
    (`uslugi.rozliczenie._problemy_ksiag`), nie na Pulpicie).

    Liczone z `uslugi.ksiegi.dekrety_okresu` (dziennik księgowań) —
    CELOWO nie z `kpir_wpis`, którego spółka nie ma i mieć nie powinna
: kartoteka podatkowej księgi
    przychodów i rozchodów jest pusta dla podmiotu, który jej nie
    prowadzi, więc licząc z niej dla ksiąg rachunkowych dostalibyśmy
    "wszystkie miesiące bez wpisu" zawsze, niezależnie od stanu
    dziennika).

    Bez filtra po roku kalendarzowym: zbiór porównywany jest z
    `_miesiace_okresow`, a ten sam trzyma się granic okresu."""
    miesiace: set[str] = set()
    for okres in okresy:
        for wiersz in uslugi_ksiegi.daty_dekretow(conn, okres.id, okres.data_od, okres.data_do):
            miesiace.add(str(wiersz["data_operacji"])[:7])
    return frozenset(miesiace)


def _stan_ksiag(rok: int) -> StanKsiegi:
    """Analog `kpir.stan.stan_ksiegi` dla ksiąg rachunkowych.

    CELOWO nie liczy przychodu ani kosztu miesiąca: przypisanie kont
    planu kont do "przychodu" albo "kosztu" (zespoły 4/5/7 ustawy o
    rachunkowości) jest decyzją, której nie
    podejmuje i żaden test tego pakietu jej nie wymaga — zmyślona kwota
    na ekranie, który właściciel widzi pierwszy, byłaby dokładnie tym
    samym błędem, który zamyka (reguła twarda 5: program nie
    zgaduje). `remanent_istnieje=True`: remanent (art. 24 ust. 2 ustawy
    o PIT) NIE DOTYCZY ksiąg rachunkowych, więc `True` czyta się tu jako
    "nic z tego tytułu nie brakuje", nigdy jako "remanent spisano".
    Karta "Stan księgi" w oknie zostaje więc pusta dla spółki
    (`miesiace=`) do czasu osobnej decyzji o źródle kwot."""
    return StanKsiegi(rok=rok, remanent_istnieje=True, miesiace=())


def _dzis() -> date:
    """Dzień, względem którego pulpit liczy, gdy wywołujący go nie podał.
    Jedyne miejsce pulpitu, które czyta zegar systemowy: testy podmieniają tę funkcję."""
    return date.today()


def _teraz() -> datetime:
    """Chwila dla ostrzeżenia automatu pobierania. Jedyne miejsce pulpitu, które
    czyta zegar systemowy: testy podmieniają tę funkcję."""
    return datetime.now(UTC)


def dane_pulpitu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    *,
    dzisiaj: date | None = None,
    z_kopii: bool = False,
) -> DanePulpitu:
    """`z_kopii=True` to pulpit na kopii laptopa (bez połączenia): zaległości VAT, których XML zakupu nie ma na tym
    komputerze, idą do `zaleglosci.nie_sprawdzono` z powodem, a nie do kwoty."""
    dzisiaj = dzisiaj or _dzis()
    # O TOR pyta ten sam predykat, co reszta usług — nie `cfg.rodzaj_
    # ksiegi`, która ODMAWIA (`KonfiguracjaError`) na configu sprzed pola
    # `[firma] forma_prawna`. Do stały tu oba naraz: właściwość
    # trzy linie wyżej niż `terminy_podmiotu` pytające predykatem, więc
    # Pulpit przestawał się otwierać dokładnie tam, gdzie reszta programu
    # spokojnie szła torem KPiR.
    ksiegi_handlowe = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    rodzaj_ksiegi = _KSIEGI_HANDLOWE if ksiegi_handlowe else _KPIR

    # Ten sam zestaw terminów, co Skrzynka pracy: KTÓRE terminy
    # dotyczą podmiotu, rozstrzyga `uslugi.skrzynka.terminy_podmiotu`,
    # nie filtr po napisie w tym module — dwa ekrany, jedno źródło.
    terminy, terminy_uwaga = _terminy_izolowane(cfg, conn, dzisiaj)
    stan = _stan_ksiag(rok) if ksiegi_handlowe else stan_ksiegi(conn, rok)
    # Forma dla bieżącego roku liczy się z dziś, dla innego roku z 31.12 tego roku.
    ryczalt = not ksiegi_handlowe and podatki_profil.forma_ryczalt_dnia(
        conn, dzisiaj if rok == dzisiaj.year else date(rok, 12, 31)
    )

    miesiace_w_zakresie = 0
    miesiace_z_dekretami = 0
    powod_nieliczenia = ""
    if rok > dzisiaj.year:
        miesiace_bez: tuple[str, ...] = ()
    elif rok < cfg.data_rozpoczecia.year:
        miesiace_bez = ()
        powod_nieliczenia = POWOD_PRZED_STARTEM.format(start=cfg.data_rozpoczecia.isoformat(), rok=rok)
    else:
        od_miesiaca = cfg.data_rozpoczecia.strftime("%Y-%m")
        if od_miesiaca[:4] != str(rok):
            od_miesiaca = f"{rok}-01"
        # Rok bieżący liczy się do dziś, rok zakończony do grudnia.
        do_miesiaca = dzisiaj.strftime("%Y-%m") if rok == dzisiaj.year else f"{rok}-12"
        if ksiegi_handlowe:
            # Kandydatami są WYŁĄCZNIE miesiące okresów obrotowych
            # Do zakres szedł od `data_
            # rozpoczecia` do dziś bez granic okresu, więc spółka, która
            # okresu jeszcze nie otworzyła — albo otworzyła krótszy niż
            # rok — dostawała listę miesięcy, w których nie ma czego
            # księgować, jako listę zaniedbań.
            okresy_roku = _okresy_roku(conn, rok)
            if not okresy_roku:
                # Zakres byłby pusty i wyglądałby na „brak luk”, więc kompletność się nie liczy.
                powod_nieliczenia = POWOD_BRAK_OKRESU.format(rok=rok)
            obecne = _miesiace_z_dekretow(conn, okresy_roku)
            zakres = {m for m in _miesiace_okresow(okresy_roku) if od_miesiaca <= m <= do_miesiaca}
            miesiace_bez = tuple(sorted(zakres - obecne))
            miesiace_w_zakresie = len(zakres)
            miesiace_z_dekretami = len(zakres & obecne)
        elif ryczalt:
            # Ryczałt nie ma okresów obrotowych: każdy miesiąc od początku roku (albo od startu) do dziś jest w zakresie.
            ewidencja = frozenset(
                str(w[0])
                for w in conn.execute("SELECT DISTINCT substr(data_uzyskania,1,7) FROM ryczalt_przychod").fetchall()
            )
            zakres_ryczalt = _miesiace_przedzialu(od_miesiaca, do_miesiaca)
            miesiace_bez = _miesiace_bez_wpisow(ewidencja, od_miesiaca, do_miesiaca)
            miesiace_w_zakresie = len(zakres_ryczalt)
            miesiace_z_dekretami = len(zakres_ryczalt & ewidencja)
        else:
            miesiace_bez = _miesiace_bez_wpisow(
                frozenset(m.miesiac for m in stan.miesiace), od_miesiaca, do_miesiaca
            )

    blokady = _blokady_uzytkownika(cfg, conn, dzisiaj)
    # Pulpit nie czyta stanu miesiąca, więc odmowę profilu bieżącego miesiąca dokłada tu, a nie w stanie.
    odmowa = _odmowa_profilu(cfg, conn, dzisiaj)
    if odmowa is not None:
        blokady = (*blokady, odmowa)

    return DanePulpitu(
        rok=rok,
        stan=stan,
        terminy=terminy,
        miesiace_bez_wpisow=miesiace_bez,
        blokady=blokady,
        automat_pobierania=ostrzezenie_dla_pulpitu(conn, teraz=_teraz()),
        rodzaj_ksiegi=rodzaj_ksiegi,
        terminy_uwaga=terminy_uwaga,
        zaleglosci=_zaleglosci_izolowane(cfg, conn, dzisiaj, z_kopii=z_kopii),
        nowy_podmiot=_nowy_podmiot(conn),
        miesiace_w_zakresie=miesiace_w_zakresie,
        miesiace_z_dekretami=miesiace_z_dekretami,
        miesiace_liczone=rok <= dzisiaj.year and not powod_nieliczenia,
        powod_nieliczenia=powod_nieliczenia,
        ryczalt=ryczalt,
    )
