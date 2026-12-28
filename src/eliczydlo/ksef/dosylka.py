"""`ksef dosylka` — dosłanie faktur wystawionych w trybie offline24
(mitygacja:
awaria/niedostępność KSeF w dniu wystawienia). Bez dosyłki tryb offline
jest ślepą uliczką — faktura powstaje, dostaje etykietę "OFFLINE" na
wizualizacji i zostaje w niej na zawsze.

Operuje BEZPOŚREDNIO na SQL `faktura_sprzedazy`, dokładnie tak jak
`ksef.pull` operuje bezpośrednio na `faktura_zakupu` — bez importu
modułu `faktury` (ten sam, już ustalony wzorzec, nie nowy wyjątek od
kierunku zależności).

XML NIE jest budowany od nowa: dosyłka wysyła DOKŁADNIE ten sam plik,
który powstał i został zwalidowany wobec XSD przy `faktury wystaw
--tryb offline` — treść faktury offline nie może się zmienić między
wystawieniem a dosłaniem (to byłaby inna faktura, nie ta sama, dosłana
później).

## Granica transakcji a wysyłka 

Każda faktura przechodzi przez trzy kroki i DWIE rozłączne transakcje —
wysyłka leży między nimi, poza jakąkolwiek transakcją, bo KSeF nie
wycofuje się razem z bazą:

1. transakcja „zamiar": wiersz `proba_wysylki_ksef` (migracja 0014).
   Zatwierdzony PRZED żądaniem HTTP, więc proces zabity w trakcie
   wysyłki zostawia otwartą próbę — stan odróżnialny od „nie wysłano".
   Zanim ruszy cokolwiek, `ksef.proba.odmow_gdy_otwarta` sprawdza, czy
   któraś z faktur do dosłania nie ma już otwartej próby: przerwana
   dosyłka wysłałaby ją inaczej DRUGI RAZ, czyli zrobiłaby dokładnie ten
   duplikat, przed którym broni cały ten mechanizm.
2. POZA transakcją: `ksef_wyslij.wyslij_fakture`. Wyjątek z tej warstwy
   NIE zamyka próby (timeout wygląda po stronie klienta tak samo
   niezależnie od tego, co zdążył zrobić serwer), zapisuje tylko treść
   błędu do diagnozy.
3. transakcja „wynik”: nowy status i numer KSeF na `faktura_sprzedazy`,
   zamknięcie próby, wpis do dziennika. Plik UPO idzie przez
   `core.plik_wyniku.zapisz_wpis_z_plikiem`: wpis i bajty w tej samej
   transakcji, plik po commicie, a przy awarii zapisu wpis zostaje do
   ponowienia.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx

from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.plik_wyniku import ZapisPoWysylce, zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import aktywna as transakcja_aktywna, transakcja
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.bledy import KsefError, nazwa_bledu
from eliczydlo.ksef.proba import (
    KOD_DUPLIKATU_W_KSEF,
    dostala_duplikat,
    odmow_gdy_otwarta,
    otwarta_proba,
    otworz_probe,
    zapisany_xml,
)
from eliczydlo.terminarz.swieta import dzien_roboczy_numer


def termin_dosylki_offline24(data_wystawienia: date) -> date:
    """Dzień graniczny dosyłki offline24: następny dzień roboczy po dniu
    wystawienia (art. 106nda ust. 2 ustawy o VAT, t.j. Dz.U. 2026
    poz. 1263: „niepóźniej niż w następnym dniu roboczym po dniu jej
    wystawienia")."""
    return dzien_roboczy_numer(data_wystawienia, 1)


def termin_dosylki_niedostepnosci(zakonczono: date) -> date:
    """Dzień graniczny dosyłki faktur wystawionych w stanie
    niedostępności KSeF: następny dzień roboczy po dniu zakończenia
    niedostępności wskazanym w Biuletynie Informacji Publicznej
    (art. 106nh ust. 2 ustawy o VAT) — ta sama reguła liczenia co
    offline24."""
    return dzien_roboczy_numer(zakonczono, 1)


def termin_dosylki_awarii(zakonczono: date) -> date:
    """Dzień graniczny dosyłki faktur wystawionych podczas awarii KSeF
    ogłoszonej w Biuletynie Informacji Publicznej: siódmy dzień roboczy
    od dnia zakończenia awarii wskazanego w komunikacie o zakończeniu
    (art. 106nf ust. 4 ustawy o VAT; dzień zdarzenia nie wchodzi do
    biegu, art. 12 § 1 Ordynacji podatkowej)."""
    return dzien_roboczy_numer(zakonczono, 7)


@dataclass(frozen=True)
class WynikDosylkiFaktury:
    faktura_id: int
    numer: str
    nr_ksef: str | None
    status: str
    #: Powód odmowy dosłownie tak, jak podał KSeF (`WynikWysylki
    #: .powod_odrzucenia` w ksef/wyslij.py) — ustawione WYŁĄCZNIE gdy
    #: `status == 'odrzucona'`. `None` w każdym innym przypadku, także
    #: gdy KSeF odrzucił, ale nie podał powodu (patrz `wyslij.py`).
    powod_odrzucenia: str | None = None
    #: Ustawione dla `status == 'odrzucona'`, gdy ujęcia odrzuconej faktury nie udało się zdjąć: odrzucenie
    #: zapisało się mimo to, a tekst mówi, dlaczego ujęcie stoi i co zrobić. `None`, gdy storno się udało.
    storno_nieudane: str | None = None
    #: Powód pominięcia faktury z partii (`status == 'pominieta'`): jej środowisko nie jest
    #: zapisane albo nie zgadza się z wybranym. Taka faktura nie idzie do KSeF w tym przebiegu
    #: i zostaje offline, a reszta partii idzie dalej. Dalej jest `None`.
    powod_pominiecia: str | None = None
    #: Błąd zapisu pliku UPO dosyłki (`PlikWynikuError`, tekst). Dosyłka się dokonała; plik czeka w
    #: `plik_oczekujacy` na `eliczydlo plik ponow`.
    ostrzezenie_pliku_upo: str | None = None
    #: Ostrzeżenia o stanie sekretu KSeF użytego przy CAŁEJ partii dosyłki
    #: — np. hasło do `.p12` jawnym tekstem. `uwierzytelnij`
    #: w `dosylka` niżej biegnie RAZ, przed pętlą po fakturach, więc
    #: ostrzeżenie jest własnością partii, nie pojedynczej faktury.
    #: `dosylka` nie ma dziś osobnego typu wyniku partii (zwraca
    #: `list[WynikDosylkiFaktury]` wprost) — dodanie go tylko dla tego
    #: pola rozlałoby się na `uslugi.ksef`, CLI i testy dużo szerzej, niż
    #: wymaga tego. Zamiast tego ostrzeżenie jedzie na PIERWSZYM
    #: elemencie listy (gwarantowanie obecnym, gdy w ogóle doszło do
    #: uwierzytelnienia — `dosylka` wraca wcześniej, listą pustą, PRZED
    #: `uwierzytelnij`, gdy nie ma nic do wysłania) — pozostałe elementy
    #: mają tu pustą krotkę, żeby odbiorca wypisał ostrzeżenie RAZ, nie
    #: raz na fakturę.
    ostrzezenia_bezpieczenstwa: tuple[str, ...] = ()


#: Kod wyjątku, gdy faktura zmieniła stan między odczytem partii a wysyłką (inny proces ją przyjął albo zamknął).
KOD_OBSLUZONA_PRZEZ_INNY = "ksef.dosylka_obsluzona"


class FakturaObsluzonaPrzezInny(KsefError):
    """Faktura nie jest już offline bez numeru KSeF. Rzucany przed POST-em faktury, więc nic nie wyszło."""


def faktury_offline(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    # Przypadek 'komunikat' (awaria ogłoszona w środkach społecznego
    # przekazu, bo Biuletyn Informacji Publicznej był niedostępny,
    # art. 106ne ust. 3 ustawy o VAT) NIE wraca na listę: dosyłki nie ma
    # wcale (art. 106ng w zw. z art. 106nf ust. 7 — po zakończeniu takiej
    # awarii obowiązek dosyłki nie powstaje — i art. 106nha pkt 2).
    # Faktura zostaje ze statusem 'offline' i bez numeru KSeF i to jest
    # jej stan KOŃCOWY, nie zaległość.
    return conn.execute(
        "SELECT id, numer, sciezka_xml, nr_ksef, srodowisko_offline, nabywca_nazwa, brutto, waluta FROM faktura_sprzedazy "
        "WHERE status = 'offline' "
        "AND (offline_przypadek IS NULL OR offline_przypadek <> 'komunikat') "
        "ORDER BY id"
    ).fetchall()


def _odmow_gdy_ma_juz_numer(wiersz: sqlite3.Row) -> None:
    """Straż PRZED uwierzytelnieniem i przed pierwszą wysyłką partii —
    patrz odmowa `ksef.numer_ksef_juz_nadany` po uzasadnienie, dlaczego tu, a nie
    po powrocie z KSeF."""
    if not wiersz["nr_ksef"]:
        return
    raise KsefError(
        f"Faktura {wiersz['numer']} (id={wiersz['id']}) ma status 'offline', "
        f"ale w bazie już ma zapisany numer KSeF: {wiersz['nr_ksef']}. Dosyłka "
        "nadałaby jej DRUGI numer i po cichu nadpisała nim ten pierwszy — "
        "numer KSeF jest identyfikatorem dokumentu w rejestrze państwowym, "
        "jego zniknięcie nie jest kosmetyką, tylko utratą dowodu.\n"
        "Program ODMAWIA dosłania CAŁEJ partii, dopóki ten stan nie zostanie "
        "wyjaśniony — jedna niejasna faktura ma zatrzymać przebieg, nie "
        "zostać po cichu pominięta razem z resztą.\n"
        "CO ZROBIĆ: sprawdź ręcznie w aplikacji KSeF (środowisko test i "
        f"prod), czy faktura pod numerem {wiersz['nr_ksef']} tam istnieje. "
        "Jeśli tak — ta faktura była już skutecznie wysłana i status "
        "'offline' w bazie jest błędny; popraw go świadomie, poza tym "
        "poleceniem, dopiero potem powtórz dosyłkę dla pozostałych faktur. "
        "Jeśli numer w bazie jest pozostałością po czymś innym (np. ręcznej "
        "poprawce w środowisku testowym) — usuń go świadomie, też poza tym "
        "poleceniem, zanim ponowisz dosyłkę.", kod="ksef.numer_ksef_juz_nadany")


def _powod_duplikatu(numer: str, faktura_id: int, proba_id: int) -> str:
    """Powód pominięcia faktury, której KSeF odpowiedział 440. Próba zostaje otwarta, więc faktura
    nie idzie w tej partii; reszta partii idzie dalej, bo ta jedna faktura nie może jej zatrzymać."""
    return (
        f"Faktura {numer} (id={faktura_id}) dostała od KSeF odpowiedź 440 (duplikat): pod jej numerem "
        "jest w KSeF inny dokument. Próba zostaje otwarta, a ta faktura czeka na rozstrzygnięcie. "
        "CO ZROBIĆ: jeśli to inny dokument, zamknij próbę poleceniem "
        f"`ksef odrzuc-numer-zajety --proba {proba_id} --potwierdzam --uzasadnienie \"...\"` "
        "i wystaw fakturę zastępczą; jeśli to ta sama faktura, rozstrzygnij ją "
        f"`ksef rozstrzygnij-recznie --proba {proba_id}`."
    )


def _ostrzezenia_pozycji(sesja, wyniki: list[WynikDosylkiFaktury]) -> tuple[str, ...]:
    """Ostrzeżenia bezpieczeństwa sesji niesie JEDNA pozycja partii: pierwsza wysłana. Pozycja pominięta
    (brak pliku, inny proces) nie zajmuje tego miejsca, więc ostrzeżenie nie ginie z całej partii."""
    if any(w.ostrzezenia_bezpieczenstwa for w in wyniki):
        return ()
    return tuple(sesja.ostrzezenia_bezpieczenstwa)


def _powod_pominiecia_srodowiska(wiersz: sqlite3.Row, srodowisko: str) -> str | None:
    """Straż PER FAKTURA, PRZED uwierzytelnieniem: faktura offline idzie tylko do środowiska, w którym
    została wystawiona. Wiersz bez zapisanego środowiska (sprzed migracji 0277) albo z innym niż
    wybrane nie wchodzi do tej partii i zostaje na liście z powodem. Jeden taki wiersz nie zatrzymuje
    reszty: zablokowany byłby cały tryb offline, a środowiska program nie zgaduje."""
    zapisane = wiersz["srodowisko_offline"]
    if zapisane is None:
        return (
            f"Faktura {wiersz['numer']} (id={wiersz['id']}) nie ma zapisanego środowiska KSeF "
            "(wystawiona przed migracją 0277). Dosyłka nie zgaduje, dokąd ją wysłać. "
            "CO ZROBIĆ: ustal, w którym środowisku została wystawiona, i zapisz to poleceniem "
            f"`ksef srodowisko-offline --faktura-id {wiersz['id']} --srodowisko test|prod`.")
    if zapisane != srodowisko:
        return (
            f"Faktura {wiersz['numer']} (id={wiersz['id']}) została wystawiona offline w środowisku "
            f"'{zapisane}', a ta dosyłka idzie do '{srodowisko}'. Dosyłka nie wysyła do innego "
            f"środowiska niż zapisane. CO ZROBIĆ: uruchom dosyłkę ze środowiskiem '{zapisane}'.")
    return None


def _storno_odrzuconej(
    conn: sqlite3.Connection, faktura_id: int, storno: Callable[[int], None] | None
) -> str | None:
    """Zdejmuje ujęcie faktury, którą KSeF odrzucił, w osobnej transakcji, już po zapisie odrzucenia.

    Storno wychodzi w całości albo wcale (zagnieżdżona transakcja). Każdy błąd, także nie-domenowy, jest
    tu łapany: odrzucenie jest już w KSeF i w bazie, więc porażka storna nie może go cofnąć. Powód trafia
    do dziennika i do wyniku razem z tym, co zrobić. Zwraca tekst powodu albo `None`, gdy storno się udało."""
    if storno is None:
        return None
    try:
        with transakcja(conn):
            storno(faktura_id)
        return None
    except Exception as blad:  # noqa: BLE001 — porażka storna nie cofa odrzucenia, patrz docstring
        szczegol = f"{nazwa_bledu(blad)}: {blad}"
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                operacja="faktura_storno_odrzuconej_nieudane",
                encja="faktura_sprzedazy",
                encja_id=faktura_id,
                dane_po={"faktura_id": faktura_id, "powod": szczegol},
            )
        return (
            f"Ujęcia tej faktury nie udało się zdjąć ({szczegol}). Faktura jest odrzucona przez KSeF i nadal "
            "stoi w księgach, a Skrzynka pokazuje ją, dopóki ujęcie zostaje. CO ZROBIĆ: usuń przeszkodę z "
            "komunikatu (np. zamknięty miesiąc KPiR, rozliczony rozrachunek, wysłany JPK) i uzgodnij z biurem "
            "zdjęcie ujęcia."
        )


def zawez_wybor(wiersze: list[sqlite3.Row], faktury: tuple[int, ...]) -> list[sqlite3.Row]:
    """Zawęa dosyłkę do wskazanych faktur. Pusty wybór i id spoza listy dosyłki odmawiają przed
    uwierzytelnieniem i przed pierwszą wysyłką; wynik zachowuje kolejność listy dosyłki."""
    if not faktury:
        raise KsefError("Zaznacz co najmniej jedną fakturę.", kod="ksef.dosylka_pusta")
    znane = {w["id"] for w in wiersze}
    for faktura_id in faktury:
        if faktura_id not in znane:
            raise KsefError(f"Faktura {faktura_id} nie czeka na dosłanie.", kod="ksef.dosylka_nieznana")
    return [w for w in wiersze if w["id"] in faktury]


def dosylka(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
    po_fakturze: Callable[[WynikDosylkiFaktury], None] | None = None,
    # Wołane PO zapisie odrzucenia (status, próba, dziennik) w osobnej transakcji. Storno ujęcia wychodzi
    # w całości albo wcale, a jego porażka nie cofa odrzucenia, bo KSeF już odmówił przyjęcia.
    storno_przy_odrzuceniu: Callable[[int], None] | None = None,
    po_otwarciu_proby: Callable[[int, int, str], None] | None = None,
    # Wybrane faktury offline; `None` to wszystkie czekające, jak dotąd. Zawężenie idzie przed uwierzytelnieniem.
    faktury: tuple[int, ...] | None = None,
) -> list[WynikDosylkiFaktury]:
    """Wysyła do KSeF wszystkie faktury sprzedaży ze statusem
    'offline' POZA przypadkiem 'komunikat' (wyłączenie w
    `faktury_offline`, z przepisem w komentarzu tamtego zapytania).
    Pusta lista wejściowa (brak faktur offline) zwraca pustą listę
    wyników — nie jest błędem.

    DECYZJA (odrzucenie w partii,): `WynikWysylki.odrzucona` (KSeF
    powiedział WPROST „nie" o TEJ fakturze — trzeci, w pełni
    rozstrzygnięty koniec wysyłki, patrz ksef/wyslij.py) jest zapisywane
    TYM SAMYM wzorcem co `faktury/wystaw.py` (status='odrzucona',
    powod_odrzucenia, próba zamknięta wynikiem 'odrzucona', wpis
    dziennika `faktura_odrzucona_ksef`), ale w PRZECIWIEŃSTWIE do
    `wystaw` funkcja ta NIE podnosi tu wyjątku (nie ma odpowiednika
    `FakturaOdrzuconaError` w tej pętli) — zapisuje odrzucenie i
    KONTYNUUJE z kolejną fakturą partii.

    Powód: wyjątek z warstwy HTTP wyżej w tej samej pętli zatrzymuje
    przebieg, bo zostawia stan NIEZNANY (nie wiadomo, czy żądanie doszło
    do KSeF — kontynuacja ryzykowałaby duplikat). Odrzucenie to co innego:
    to stan W PEŁNI ROZSTRZYGNIĘTY i już ZAPISANY w jednej transakcji
    (status, powód, zamknięta próba, dziennik) — nie ma żadnego ryzyka w
    przetworzeniu kolejnej faktury partii. Zatrzymanie całej dosyłki z
    powodu JEDNEJ odrzuconej faktury zostawiałoby pozostałe, poprawne
    faktury offline uwięzione (tryb offline bez dosyłki jest ślepą
    uliczką — patrz docstring modułu) tylko dlatego, że któraś inna
    okazała się wadliwa; ani cichy `continue` bez zapisu w wyniku (druga
    zakazana opcja) nie wchodzi w grę — odrzucenie MUSI być widoczne w
    zwróconej liście (`WynikDosylkiFaktury.status == 'odrzucona'`,
    `.powod_odrzucenia` ustawiony), a wołający (`uslugi.ksef`, CLI) mają
    obowiązek to wypisać, nie połknąć. Faktura odrzucona w dosyłce ma
    `nr_ksef IS NULL`, więc jest osiągalna dla `faktury wystaw
    --zastepuje-fakture-id` dokładnie tak jak odrzucona online
    (`faktury/wystaw.py:_sprawdz_zastepowana` sprawdza tylko
    `status == 'odrzucona'`).

    `po_fakturze` wołane jest po zatwierdzeniu KAŻDEJ faktury partii, także odrzuconej, zanim
    ruszy następna. Wynik faktury, którą KSeF już przyjął, nie zostaje tylko w pamięci: gdy
    kolejna faktura rzuci wyjątkiem, wołający dostał już jej kolumnę 3, PDF i eksport.

    `po_otwarciu_proby(proba_id, faktura_id, numer)` wołane jest zaraz po otwarciu próby wysyłki, PRZED
    żądaniem do KSeF. Wyjątek po tym punkcie zostawia próbę otwartą: wysyłka mogła dojść, więc wołający
    musi odróżnić „nic nie wysłano” od „wysyłka w toku”."""
    wiersze = faktury_offline(conn)
    if faktury is not None:
        wiersze = zawez_wybor(wiersze, faktury)
    if not wiersze:
        return []

    # Straż PRZED uwierzytelnieniem i przed pierwszą wysyłką, dla CAŁEJ
    # partii naraz. Sprawdzenie per fakturę w środku pętli zostawiałoby
    # część faktur wysłaną, zanim odmowa dotarłaby do wołającego. Odmowa
    # całej partii dotyczy wyłącznie otwartej próby i konfliktu numeru KSeF; środowisko
    # dotyczy pojedynczej faktury, więc jej wiersz jest pomijany z powodem.
    srodowisko = srodowisko or cfg.ksef_srodowisko_domyslne
    do_wyslania: list[sqlite3.Row] = []
    pominiete: list[WynikDosylkiFaktury] = []
    for wiersz in wiersze:
        otwarta = otwarta_proba(conn, wiersz["id"])
        if otwarta is not None and dostala_duplikat(otwarta):
            # Próba z 440 zostaje otwarta do ręcznego rozstrzygnięcia. Ta jedna faktura nie może
            # blokować partii: nie idzie ponownie (próba otwarta), a reszta idzie dalej.
            pominiete.append(WynikDosylkiFaktury(
                faktura_id=wiersz["id"], numer=wiersz["numer"], nr_ksef=None, status="pominieta",
                powod_pominiecia=_powod_duplikatu(wiersz["numer"], wiersz["id"], otwarta["id"]),
            ))
            continue
        odmow_gdy_otwarta(conn, wiersz["id"], wiersz["numer"])
        _odmow_gdy_ma_juz_numer(wiersz)
        powod = _powod_pominiecia_srodowiska(wiersz, srodowisko)
        if powod is None:
            do_wyslania.append(wiersz)
        else:
            pominiete.append(WynikDosylkiFaktury(
                faktura_id=wiersz["id"], numer=wiersz["numer"], nr_ksef=None,
                status="pominieta", powod_pominiecia=powod,
            ))
    if not do_wyslania:
        # Bez uwierzytelnienia i bez żadnego żądania: partia została w całości pominięta.
        return pominiete

    # Ślad każdej wysyłki (próba) musi zostać zatwierdzony razem z wysyłką. W cudzej transakcji zabity proces
    # cofnąłby go, a faktura wyszłaby do KSeF drugi raz, więc odmowa idzie przed pierwszym żądaniem HTTP.
    if transakcja_aktywna(conn):
        raise KsefError(
            "Dosyłki do KSeF nie wolno uruchomić w bloku transakcji, bo ślad wysyłki musi zostać zatwierdzony razem z "
            "wysyłką. Nic nie wysłano. CO ZROBIĆ: wywołaj dosyłkę poza `transakcja(conn)`.",
            kod="ksef.wysylka_w_transakcji",
        )

    sesja = ksef_auth.uwierzytelnij(cfg, srodowisko=srodowisko, client=http, conn=conn)
    base_url = cfg.ksef_base_url(srodowisko)

    wyniki: list[WynikDosylkiFaktury] = []
    for wiersz in do_wyslania:
        sciezka_xml = Path(wiersz["sciezka_xml"])
        try:
            xml_bytes = zapisany_xml(conn, wiersz["id"])
        except KsefError as blad_pliku:
            # Treści nie da się ustalić (brak pliku albo inny skrót niż w dzienniku): ta faktura zostaje offline,
            # a partia idzie dalej.
            wyniki.append(WynikDosylkiFaktury(
                faktura_id=wiersz["id"], numer=wiersz["numer"], nr_ksef=None, status="pominieta",
                powod_pominiecia=(
                    f"Faktura {wiersz['numer']} (id={wiersz['id']}) nie została wysłana do KSeF i nie ma numeru KSeF, "
                    f"więc nie idzie w dosyłce: {blad_pliku}. Przywróć plik XML z kopii pod jego ścieżkę (albo uruchom "
                    "`plik ponow`, jeśli błąd o nim mówi), potem ponów dosyłkę; termin dosyłania biegnie dalej."
                ),
            ))
            continue

        # Straż na początku funkcji sprawdziła CAŁĄ partię, ale między nią
        # a tym zapisem leży uwierzytelnienie w KSeF (i wysyłki wcześniej
        # przetworzonych faktur) — drugi pisarz mógł w tym oknie przejść to
        # samo sprawdzenie. `otworz_probe` opiera odmowę na indeksie w bazie
        # (migracja 0025), więc nie zależy ona od tego, kto woła INSERT.
        proba_id: int | None = None

        def przed_wyslaniem(session_ref: str) -> None:
            # Próba i numer sesji zapisują się tuż przed POST-em faktury, po otwarciu sesji w KSeF.
            nonlocal proba_id
            with transakcja(conn):
                stan = conn.execute(
                    "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (wiersz["id"],)
                ).fetchone()
                if stan[0] != "offline" or stan[1] is not None:
                    raise FakturaObsluzonaPrzezInny(
                        f"status {stan[0]!r}, numer KSeF {stan[1]!r}. Nic nie wysłano.",
                        kod=KOD_OBSLUZONA_PRZEZ_INNY,
                    )
                proba_id = otworz_probe(conn, wiersz["id"], wiersz["numer"], srodowisko)
                conn.execute(
                    "UPDATE faktura_sprzedazy SET ksef_session_ref = ? WHERE id = ?",
                    (session_ref, wiersz["id"]),
                )
            if po_otwarciu_proby is not None:
                po_otwarciu_proby(proba_id, wiersz["id"], wiersz["numer"])

        try:
            wynik_wysylki = ksef_wyslij.wyslij_fakture(
                base_url, sesja, xml_bytes, client=http, conn=conn, przed_wyslaniem=przed_wyslaniem
            )
        except FakturaObsluzonaPrzezInny as blad_stanu:
            wyniki.append(WynikDosylkiFaktury(
                faktura_id=wiersz["id"], numer=wiersz["numer"], nr_ksef=None, status="pominieta",
                powod_pominiecia=(
                    f"Faktura {wiersz['numer']} (id={wiersz['id']}) obsłużona przez inny proces: {blad_stanu}"
                ),
            ))
            continue
        except Exception as blad_wysylki:
            if proba_id is None:
                # Przed POST-em faktury nie otwarto próby: nic nie zapisujemy. Błąd połączenia dostaje komunikat
                # z numerem faktury, bo CLI pokazuje `KsefError`, a nie surowy wyjątek httpx.
                if isinstance(blad_wysylki, httpx.HTTPError):
                    raise KsefError(
                        f"Faktura {wiersz['numer']} (id={wiersz['id']}) nie wyszła do KSeF: połączenie zerwało się "
                        f"przed wysłaniem ({blad_wysylki}). Nic nie zapisano; dosyłkę można ponowić.",
                        kod="ksef.wyslij",
                    ) from blad_wysylki
                raise
            # Próba zostaje OTWARTA (`zakonczono_ts` NULL): wyjątek z
            # warstwy HTTP nie rozstrzyga, czy żądanie doszło do KSeF.
            with transakcja(conn):
                conn.execute(
                    "UPDATE proba_wysylki_ksef SET szczegoly = ? WHERE id = ?",
                    (f"{nazwa_bledu(blad_wysylki)}: {blad_wysylki}", proba_id),
                )
            if not (isinstance(blad_wysylki, KsefError)
                    and blad_wysylki.kod == KOD_DUPLIKATU_W_KSEF):
                raise
            # 440: KSeF wprost mówi, że pod tym numerem jest inny dokument. Nic po stronie faktury
            # się nie zmieniło, więc reszta partii idzie dalej (patrz `_powod_duplikatu`).
            wyniki.append(WynikDosylkiFaktury(
                faktura_id=wiersz["id"], numer=wiersz["numer"], nr_ksef=None, status="pominieta",
                powod_pominiecia=_powod_duplikatu(wiersz["numer"], wiersz["id"], proba_id),
                ostrzezenia_bezpieczenstwa=(
                    _ostrzezenia_pozycji(sesja, wyniki)
                ),
            ))
            continue

        if proba_id is None:
            raise KsefError(
                f"Wysyłka faktury {wiersz['numer']} wróciła bez zapisu próby wysyłki. Wynik nie został zapisany.",
                kod="ksef.wyslij",
            )

        if wynik_wysylki.odrzucona:
            # Trzeci koniec wysyłki (patrz `WynikWysylki.odrzucona` w
            # ksef/wyslij.py) — KSeF powiedział WPROST „nie" o TEJ
            # fakturze. Ten sam wzorzec zapisu co `faktury/wystaw.py`
            #: status 'odrzucona' + powod_odrzucenia, próba
            # zamknięta wynikiem 'odrzucona', wpis dziennika
            # faktura_odrzucona_ksef — w JEDNEJ transakcji. W
            # PRZECIWIEŃSTWIE do `wystaw` NIE podnosimy tu wyjątku —
            # patrz DECYZJA w docstringu `dosylka` wyżej — tylko
            # zapisujemy odrzucenie i przechodzimy do następnej faktury.
            with transakcja(conn):
                conn.execute(
                    """
                    UPDATE faktura_sprzedazy SET
                        status = 'odrzucona', powod_odrzucenia = ?,
                        ksef_session_ref = ?,
                        zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    WHERE id = ?
                    """,
                    (wynik_wysylki.powod_odrzucenia, wynik_wysylki.session_ref, wiersz["id"]),
                )
                conn.execute(
                    """
                    UPDATE proba_wysylki_ksef SET
                        zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                        wynik = 'odrzucona', szczegoly = ?
                    WHERE id = ?
                    """,
                    (wynik_wysylki.powod_odrzucenia, proba_id),
                )
                dziennik.zapisz(
                    conn,
                    operacja="faktura_odrzucona_ksef",
                    encja="faktura_sprzedazy",
                    dane_po={
                        "faktura_id": wiersz["id"],
                        "numer": wiersz["numer"],
                        "powod": wynik_wysylki.powod_odrzucenia,
                    },
                )
            storno_nieudane = _storno_odrzuconej(conn, wiersz["id"], storno_przy_odrzuceniu)
            wyniki.append(
                WynikDosylkiFaktury(
                    faktura_id=wiersz["id"],
                    numer=wiersz["numer"],
                    nr_ksef=None,
                    status="odrzucona",
                    powod_odrzucenia=wynik_wysylki.powod_odrzucenia,
                    storno_nieudane=storno_nieudane,
                    # Tylko pierwszy element niesie ostrzeżenie partii —
                    # patrz komentarz przy `ostrzezenia_bezpieczenstwa`.
                    ostrzezenia_bezpieczenstwa=(
                        _ostrzezenia_pozycji(sesja, wyniki)
                    ),
                )
            )
            if po_fakturze is not None:
                po_fakturze(wyniki[-1])
            continue

        sciezka_upo = None
        if wynik_wysylki.upo_xml is not None:
            sciezka_upo = sciezka_xml.with_name(sciezka_xml.stem + "-UPO.xml")

        status_koncowy = "przyjeta" if wynik_wysylki.przyjeta else "wyslana"
        with ZapisPoWysylce() as zapis, transakcja(conn):
            conn.execute(
                """
                UPDATE faktura_sprzedazy SET
                    status = ?, nr_ksef = ?, ksef_session_ref = ?, upo_ref = ?,
                    sciezka_upo = ?, zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE id = ?
                """,
                (
                    status_koncowy,
                    wynik_wysylki.nr_ksef,
                    wynik_wysylki.session_ref,
                    wynik_wysylki.upo_ref,
                    str(sciezka_upo) if sciezka_upo else None,
                    wiersz["id"],
                ),
            )
            conn.execute(
                """
                UPDATE proba_wysylki_ksef SET
                    zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                    wynik = ?, nr_ksef = ?
                WHERE id = ?
                """,
                (status_koncowy, wynik_wysylki.nr_ksef, proba_id),
            )
            dokumenty_model.ustaw_nr_ksef(
                conn,
                encja_typ="faktura_sprzedazy",
                encja_id=wiersz["id"],
                nr_ksef=wynik_wysylki.nr_ksef,
            )
            dane_po_dosylki = {
                "faktura_id": wiersz["id"],
                "numer": wiersz["numer"],
                "nr_ksef": wynik_wysylki.nr_ksef,
                "status": status_koncowy,
            }
            upo_xml = wynik_wysylki.upo_xml
            if sciezka_upo is not None and upo_xml is not None:
                zapisz_wpis_z_plikiem(
                    conn,
                    operacja="faktura_dosylka_ksef",
                    encja="faktura_sprzedazy",
                    sciezka=sciezka_upo,
                    bajty=upo_xml,
                    dane_po=dane_po_dosylki,
                )
            else:
                dziennik.zapisz(
                    conn,
                    operacja="faktura_dosylka_ksef",
                    encja="faktura_sprzedazy",
                    dane_po=dane_po_dosylki,
                )
        wyniki.append(
            WynikDosylkiFaktury(
                faktura_id=wiersz["id"],
                numer=wiersz["numer"],
                nr_ksef=wynik_wysylki.nr_ksef,
                status=status_koncowy,
                ostrzezenie_pliku_upo=None if zapis.blad is None else str(zapis.blad),
                # Tylko pierwszy element niesie ostrzeżenie partii —
                # patrz komentarz przy `ostrzezenia_bezpieczenstwa`.
                ostrzezenia_bezpieczenstwa=(
                    _ostrzezenia_pozycji(sesja, wyniki)
                ),
            )
        )
        if po_fakturze is not None:
            po_fakturze(wyniki[-1])
    return wyniki + pominiete


def ustaw_srodowisko_offline(
    conn: sqlite3.Connection,
    faktura_id: int,
    srodowisko: str,
    *,
    potwierdzono_zmiane: bool = False,
) -> str:
    """Zapisuje środowisko KSeF faktury offline (wiersz sprzed migracji 0277 albo zapisany wcześniej).

    Program nie zgaduje środowiska: podaje je człowiek, a dosyłka potem wysyła tylko tam. Pierwszy zapis
    nie wymaga potwierdzenia. Zmiana już zapisanego środowiska wymaga `potwierdzono_zmiane=True`, a okno, strona
    i CLI pokazują człowiekowi stare i nowe środowisko przed tą flagą. Po jakiejkolwiek próbie wysyłki
    (otwartej albo zamkniętej) zmiana jest odmawiana zawsze, bo próba mogła już dojść do KSeF w zapisanym
    środowisku. Brakujące środowisko po zamkniętej próbie da się uzupełnić tylko środowiskiem tej próby. Każdy zapis idzie do dziennika z poprzednią wartością."""
    if srodowisko not in ("test", "prod"):
        raise KsefError(
            f"Środowisko musi być test albo prod, podano {srodowisko!r}.", kod="ksef.dosylka")
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT numer, status, srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None:
        raise KsefError(f"Faktura o id={faktura_id} nie istnieje.", kod="ksef.dosylka")
    if wiersz["status"] != "offline":
        raise KsefError(
            f"Faktura {wiersz['numer']} ma status {wiersz['status']!r}, a środowisko zapisuje się "
            "tylko dla faktur czekających na dosyłkę (status 'offline').", kod="ksef.dosylka")
    zapisane = wiersz["srodowisko_offline"]
    # Otwarta próba ma własną odmowę (stan nierozstrzygnięty); zamknięta próba odmawia poniżej.
    odmow_gdy_otwarta(conn, faktura_id, wiersz["numer"])
    if zapisane == srodowisko:
        return srodowisko
    srodowiska_prob = {
        proba["srodowisko"]
        for proba in conn.execute(
            "SELECT DISTINCT srodowisko FROM proba_wysylki_ksef WHERE faktura_id = ?", (faktura_id,)
        )
    }
    # Wiersz bez środowiska, który ma już zakończoną próbę, wolno uzupełnić tylko środowiskiem tej próby.
    # Bez tego wyjątku dosyłka pomijałaby go zawsze, a żadne polecenie by go nie odblokowało.
    if srodowiska_prob and (zapisane is not None or srodowiska_prob != {srodowisko}):
        raise KsefError(
            f"Faktura {wiersz['numer']} ma już próbę wysyłki do KSeF (środowisko próby: "
            f"{', '.join(sorted(srodowiska_prob))}, zapisane przy fakturze: {zapisane or 'brak'}), więc środowiska "
            f"{srodowisko} nie zapisuje się ani z potwierdzeniem, ani bez. Próba mogła już dojść do KSeF. "
            "Próby pokazuje `ksef proby`.",
            kod="ksef.srodowisko_po_probie")
    if zapisane is not None and not potwierdzono_zmiane:
        raise KsefError(
            f"Faktura {wiersz['numer']} ma zapisane środowisko {zapisane!r}. Zmiana na {srodowisko!r} "
            f"wymaga potwierdzenia: stare środowisko {zapisane!r} -> nowe {srodowisko!r}. Bez potwierdzenia "
            "nic nie zmieniono. Powtórz polecenie z `--potwierdzam`.",
            kod="ksef.srodowisko_zmiana_bez_potwierdzenia")
    with transakcja(conn):
        conn.execute(
            "UPDATE faktura_sprzedazy SET srodowisko_offline = ?, "
            "zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE id = ? AND status = 'offline'",
            (srodowisko, faktura_id),
        )
        dziennik.zapisz(
            conn,
            operacja="faktura_srodowisko_offline_ustawione",
            encja="faktura_sprzedazy",
            encja_id=faktura_id,
            dane_przed={"srodowisko": zapisane},
            dane_po={"faktura_id": faktura_id, "numer": wiersz["numer"], "srodowisko": srodowisko},
        )
    return srodowisko
