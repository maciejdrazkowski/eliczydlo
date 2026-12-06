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
3. transakcja „wynik": nowy status i numer KSeF na `faktura_sprzedazy`,
   zamknięcie próby, wpis do dziennika. Plik UPO zapisuje się przez
   `po_zatwierdzeniu`, żeby wycofanie tej transakcji nie zostawiało UPO
   na dysku bez odpowiadającej mu kolumny `sciezka_upo`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from functools import partial
from pathlib import Path

import httpx

from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.bledy import nazwa_bledu
from eliczydlo.ksef.proba import odmow_gdy_otwarta, otworz_probe
from eliczydlo.terminarz.swieta import swieta_ustawowe


def _czy_dzien_roboczy(dzien: date) -> bool:
    """Nie sobota, nie niedziela, nie święto ustawowe — ten sam predykat,
    na którym stoi `terminarz.model.przesun_na_dzien_roboczy`. Dzień
    roboczy to dzień niebędący sobotą, niedzielą ani dniem ustawowo
    wolnym; święta liczy `terminarz.swieta.swieta_ustawowe`. W biegu
    terminu liczonego w dniach roboczych dzień zdarzenia nie wchodzi
    do biegu (art. 12 § 1 Ordynacji podatkowej, t.j. Dz.U. 2026
    poz. 622), a § 5 przesuwa tylko ostatni dzień terminu przypadający
    na dzień wolny."""
    if dzien.weekday() >= 5:
        return False
    return dzien not in swieta_ustawowe(dzien.year)


def dzien_roboczy_numer(od: date, numer: int) -> date:
    """`numer`-ty dzień roboczy PO dacie `od` — dnia zdarzenia nie liczy
    się (art. 12 § 1 Ordynacji podatkowej, t.j. Dz.U. 2026 poz. 622).
    Pętla po dniach z pomijaniem sobót, niedziel i świąt (predykat
    `_czy_dzien_roboczy`), a NIE „+n dni kalendarzowych i przesunięcie":
    przeszkody w biegu terminu go wydłużają, więc siódmy dzień roboczy
    od środy 28.04.2027 to 10.05.2027 (1.05 sobota, 3.05 święto,
    8-9.05 weekend), a nie 5.05.2027."""
    dzien = od
    policzone = 0
    while policzone < numer:
        dzien += timedelta(days=1)
        if _czy_dzien_roboczy(dzien):
            policzone += 1
    return dzien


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


class DosylkaError(RuntimeError):
    """Faktura ma status 'offline' w bazie, ale jej plik XML nie
    istnieje na dysku — stan bazy i stan plików rozjechały się, dosyłka
    nie może kontynuować w ciemno."""


class NumerKsefJuzNadanyError(RuntimeError):
    """Faktura wybrana do dosyłki (status 'offline') ma w bazie już
    zapisany numer KSeF — z jakiegoś powodu nadany, zanim ta dosyłka
    ruszyła (np. wcześniejsza wysyłka do innego środowiska KSeF, testowego
    albo produkcyjnego, po której status w bazie nie został zaktualizowany).

    W przeciwieństwie do `ksef.rozstrzygnij._zamknij` (który dopuszcza
    ZAPISANIE TEGO SAMEGO numeru drugi raz, bo to nie jest podmiana) —
    tutaj nowy numer jest jeszcze nieznany: dosyłka dostaje go dopiero z
    ODPOWIEDZI KSeF, PO wysłaniu XML-a. Nie da się więc sprawdzić przed
    wysyłką, czy nowy numer będzie taki sam jak stary — a HTTP do KSeF
    nie da się cofnąć, gdyby się okazało, że jednak nie. Jedyne bezpieczne
    miejsce na tę straż jest PRZED wysyłką, dla całej partii naraz, tak
    jak `odmow_gdy_otwarta` — stąd odmowa bezwarunkowa, nie porównanie
    numerów."""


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


def _faktury_offline(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    # Przypadek 'komunikat' (awaria ogłoszona w środkach społecznego
    # przekazu, bo Biuletyn Informacji Publicznej był niedostępny,
    # art. 106ne ust. 3 ustawy o VAT) NIE wraca na listę: dosyłki nie ma
    # wcale (art. 106ng w zw. z art. 106nf ust. 7 — po zakończeniu takiej
    # awarii obowiązek dosyłki nie powstaje — i art. 106nha pkt 2).
    # Faktura zostaje ze statusem 'offline' i bez numeru KSeF i to jest
    # jej stan KOŃCOWY, nie zaległość.
    return conn.execute(
        "SELECT id, numer, sciezka_xml, nr_ksef FROM faktura_sprzedazy "
        "WHERE status = 'offline' "
        "AND (offline_przypadek IS NULL OR offline_przypadek <> 'komunikat') "
        "ORDER BY id"
    ).fetchall()


def _odmow_gdy_ma_juz_numer(wiersz: sqlite3.Row) -> None:
    """Straż PRZED uwierzytelnieniem i przed pierwszą wysyłką partii —
    patrz `NumerKsefJuzNadanyError` po uzasadnienie, dlaczego tu, a nie
    po powrocie z KSeF."""
    if not wiersz["nr_ksef"]:
        return
    raise NumerKsefJuzNadanyError(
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
        "poleceniem, zanim ponowisz dosyłkę."
    )


def dosylka(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
) -> list[WynikDosylkiFaktury]:
    """Wysyła do KSeF wszystkie faktury sprzedaży ze statusem
    'offline' POZA przypadkiem 'komunikat' (wyłączenie w
    `_faktury_offline`, z przepisem w komentarzu tamtego zapytania).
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
    `status == 'odrzucona'`)."""
    wiersze = _faktury_offline(conn)
    if not wiersze:
        return []

    # Straż PRZED uwierzytelnieniem i przed pierwszą wysyłką, dla CAŁEJ
    # partii naraz. Sprawdzenie per fakturę w środku pętli zostawiałoby
    # część faktur wysłaną, zanim odmowa dotarłaby do wołającego — a
    # jedna zablokowana faktura ma zatrzymać przebieg, nie zostać po
    # cichu pominięta.
    for wiersz in wiersze:
        odmow_gdy_otwarta(conn, wiersz["id"], wiersz["numer"])
        _odmow_gdy_ma_juz_numer(wiersz)

    srodowisko = srodowisko or cfg.ksef_srodowisko_domyslne
    sesja = ksef_auth.uwierzytelnij(cfg, srodowisko=srodowisko, client=http, conn=conn)
    base_url = cfg.ksef_base_url(srodowisko)

    wyniki: list[WynikDosylkiFaktury] = []
    for wiersz in wiersze:
        sciezka_xml = Path(wiersz["sciezka_xml"])
        if not sciezka_xml.is_file():
            raise DosylkaError(
                f"Faktura {wiersz['numer']} (id={wiersz['id']}) ma status "
                f"'offline', ale plik XML {sciezka_xml} nie istnieje — nie "
                "da się dosłać bez zmiany treści faktury."
            )
        xml_bytes = sciezka_xml.read_bytes()

        # Straż na początku funkcji sprawdziła CAŁĄ partię, ale między nią
        # a tym zapisem leży uwierzytelnienie w KSeF (i wysyłki wcześniej
        # przetworzonych faktur) — drugi pisarz mógł w tym oknie przejść to
        # samo sprawdzenie. `otworz_probe` opiera odmowę na indeksie w bazie
        # (migracja 0025), więc nie zależy ona od tego, kto woła INSERT.
        with transakcja(conn):
            proba_id = otworz_probe(conn, wiersz["id"], wiersz["numer"], srodowisko)

        try:
            wynik_wysylki = ksef_wyslij.wyslij_fakture(
                base_url, sesja, xml_bytes, client=http, conn=conn
            )
        except Exception as blad_wysylki:
            # Próba zostaje OTWARTA (`zakonczono_ts` NULL): wyjątek z
            # warstwy HTTP nie rozstrzyga, czy żądanie doszło do KSeF.
            with transakcja(conn):
                conn.execute(
                    "UPDATE proba_wysylki_ksef SET szczegoly = ? WHERE id = ?",
                    (f"{nazwa_bledu(blad_wysylki)}: {blad_wysylki}", proba_id),
                )
            raise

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
            wyniki.append(
                WynikDosylkiFaktury(
                    faktura_id=wiersz["id"],
                    numer=wiersz["numer"],
                    nr_ksef=None,
                    status="odrzucona",
                    powod_odrzucenia=wynik_wysylki.powod_odrzucenia,
                    # Tylko pierwszy element niesie ostrzeżenie partii —
                    # patrz komentarz przy `ostrzezenia_bezpieczenstwa`.
                    ostrzezenia_bezpieczenstwa=(
                        tuple(sesja.ostrzezenia_bezpieczenstwa) if not wyniki else ()
                    ),
                )
            )
            continue

        sciezka_upo = None
        if wynik_wysylki.upo_xml is not None:
            sciezka_upo = sciezka_xml.with_name(sciezka_xml.stem + "-UPO.xml")

        status_koncowy = "przyjeta" if wynik_wysylki.przyjeta else "wyslana"
        with transakcja(conn):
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
            upo_xml = wynik_wysylki.upo_xml
            if sciezka_upo is not None and upo_xml is not None:
                po_zatwierdzeniu(conn, partial(sciezka_upo.write_bytes, upo_xml))
            dziennik.zapisz(
                conn,
                operacja="faktura_dosylka_ksef",
                encja="faktura_sprzedazy",
                dane_po={
                    "faktura_id": wiersz["id"],
                    "numer": wiersz["numer"],
                    "nr_ksef": wynik_wysylki.nr_ksef,
                    "status": status_koncowy,
                },
            )
        wyniki.append(
            WynikDosylkiFaktury(
                faktura_id=wiersz["id"],
                numer=wiersz["numer"],
                nr_ksef=wynik_wysylki.nr_ksef,
                status=status_koncowy,
                # Tylko pierwszy element niesie ostrzeżenie partii —
                # patrz komentarz przy `ostrzezenia_bezpieczenstwa`.
                ostrzezenia_bezpieczenstwa=(
                    tuple(sesja.ostrzezenia_bezpieczenstwa) if not wyniki else ()
                ),
            )
        )
    return wyniki
