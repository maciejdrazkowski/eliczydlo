"""Orkiestracja wystawienia i wysyłki faktury sprzedaży.
Klei razem `numeracja`, `core.stop_9a`, `kontrahenci.bialalista`,
`fa3`, `core.xsd` i `ksef.wyslij` — świadomie NA POZIOMIE `faktury`, nie
`kpir`: `faktury` nie zależy od `kpir`.
Ewentualne zaksięgowanie przychodu w
KPIR po udanym wystawieniu to sklejka na poziomie CLI
(`eliczydlo/__main__.py`), analogicznie do wzorca `podatki`/`kpir`.

Kolejność kroków (w tej właśnie kolejności, żaden nie jest przestawialny
bez złamania gwarancji):

1. `core.stop_9a.sprawdz` — TWARDY stop (wyjątek), jedyny blokujący
   krok w tym module. Świadomie PRZED rezerwacją numeru: gdyby numer był
   rezerwowany najpierw, faktura zablokowana stopem 9a zostawiałaby
   trwały wiersz 'robocza' z przypisanym numerem, którego nikt nie
   dokończy — to jest dokładnie ten rodzaj "zmarnowanego numeru", przed
   którym ma chronić `faktury.numeracja`.
   Kontrahent (`nabywca_nip`) jest więc parametrem jawnym tej
   funkcji, nie czymś wyciąganym dopiero z `DaneFaktury` po zbudowaniu.
1a. Odczyt domyślnego aktywnego rachunku bankowego firmy (kartoteka
   `rachunek_bankowy`, migracja 0026) — TWARDY stop, z
   tego samego powodu co art. 9a: PRZED rezerwacją numeru, żeby brak
   skonfigurowanego rachunku nie zostawiał osieroconego szkicu z
   zajętym numerem.
2. Rezerwacja/wznowienie numeru (`faktury.numeracja`).
3. `kontrahenci.bialalista.sprawdz` — WYŁĄCZNIE ostrzeżenia, nigdy
   nie blokuje.
4. Budowa FA(3) (`faktury.fa3`) + walidacja XSD
   (`core.xsd.waliduj_lub_wyjatek` — XML niewalidujący się nigdy nie
   wychodzi z programu).
5. Zapis XML na dysk, aktualizacja wiersza `faktura_sprzedazy` (razem z
   numerem rachunku bankowego z kroku — snapshot, nie wskaźnik na
   kartotekę, patrz migracja 0027).
6. Tryb 'online': wysyłka do KSeF (`ksef.wyslij`), zapis UPO, status
   'przyjeta'/'wyslana'. Tryb 'offline': status 'offline' — offline24
   (art. 106nda ustawy o VAT) albo zadeklarowany przypadek awaryjny
   (`OfflinePrzypadek`); dosłanie do KSeF jest osobnym poleceniem
   (`ksef dosylka`, poza zakresem tego pliku; offline24 ma termin
   liczony przez `ksef.dosylka.termin_dosylki_offline24`, a
   'komunikat' dosyłki nie ma), a wizualizacja PDF (KOD I, a dla trybu
   offline także KOD II z certyfikatu offline) jest budowana przez
   `faktury.wizualizacja`, nie tutaj. Faktura offline bez numeru KSeF i bez
   certyfikatu nie dostaje PDF-u przy wystawieniu; PDF powstaje po dosłaniu.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Callable, Literal

import httpx

from eliczydlo.core import dziennik, sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.plik_wyniku import ZapisPoWysylce, zapisz_wpis_z_plikiem
from eliczydlo.core.stop_9a import sprawdz as stop_9a_sprawdz
from eliczydlo.core.transakcja import aktywna as transakcja_aktywna, transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.faktury import numeracja
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, metoda_kasowa_dotyczy, nabywca_sprawdzany_w_wykazie
from eliczydlo.oss import sprzedaz as oss_sprzedaz
from eliczydlo.kontrahenci import bialalista
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.bledy import FakturaOdrzuconaError, FakturyError, KsefError, PodatkiError, SekretyError, nazwa_bledu
from eliczydlo.ksef.proba import (
    ma_probe,
    odmow_gdy_inna_tresc,
    odmow_gdy_otwarta,
    otworz_probe,
    data_wytworzenia_z_proby,
    zapisany_xml,
)
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import vat_kasowy as podatki_vat_kasowy

__all__ = [
    "OfflinePrzypadek",
    "TrybWystawienia",
    "WynikPonowienia",
    "WynikWystawienia",
    "ponow_wysylke_zapisanej",
    "wystaw",
]

TrybWystawienia = Literal["online", "offline"]

#: Zadeklarowany przypadek trybu offline (ustawa o VAT, t.j. Dz.U. 2026
#: poz. 1263). Tryb offline BEZ przypadku to offline24 (art. 106nda
#: ust. 1): faktura elektroniczna wg wzoru, legalna w każdym roku, z
#: obowiązkiem dosyłki do KSeF niepóźniej niż w następnym dniu roboczym
#: po dniu wystawienia (ust. 2). Przypadki awaryjne mają RÓŻNE skutki,
#: więc program pyta o konkretny, zamiast traktować „awarię" jako jedną
#: chorobę:
#: - 'awaria': awaria ogłoszona komunikatem w Biuletynie Informacji
#:   Publicznej (art. 106ne ust. 1) — dosyłka w terminie 7 dni roboczych
#:   od dnia zakończenia awarii wskazanego w komunikacie (art. 106nf
#:   ust. 4);
#: - 'niedostepnosc': niedostępność KSeF (art. 106ne ust. 4, art. 106nh)
#:   — dosyłka niepóźniej niż w następnym dniu roboczym po zakończeniu
#:   niedostępności (art. 106nh ust. 2);
#: - 'komunikat': awaria ogłoszona w środkach społecznego przekazu, bo
#:   Biuletyn był niedostępny (art. 106ne ust. 3, art. 106ng) — dosyłki
#:   nie ma wcale (art. 106nf ust. 7, art. 106nha pkt 2).
OfflinePrzypadek = Literal["awaria", "niedostepnosc", "komunikat"]

#: Te same wartości do sprawdzenia w biegu: CLI i kolejka dostają
#: napisy (z wiersza poleceń i z JSON), których typowanie nie widzi.
#: Publiczne, bo tę samą listę waliduje `uslugi.ksef
#: .zadeklaruj_przypadek_offline` przy zmianie przypadku po wystawieniu
#: (art. 106nha ustawy o VAT).
PRZYPADKI_OFFLINE: frozenset[str] = frozenset(
    ("awaria", "niedostepnosc", "komunikat")
)


@dataclass(frozen=True)
class WynikWystawienia:
    faktura_id: int
    numer: str
    status: str
    tryb_wystawienia: TrybWystawienia
    nr_ksef: str | None
    sciezka_xml: Path
    sciezka_upo: Path | None
    ostrzezenia_bialej_listy: list[str]
    # Rachunek zapisany na fakturze — DOKŁADNIE ten, który
    #: `wystaw` odczytał z kartoteki `rachunek_bankowy` i zapisał do
    #: `faktura_sprzedazy` w tym wywołaniu. `str`, nie `str | None`: ta
    #: klasa powstaje wyłącznie PO udanym odczycie rachunku (patrz
    #: `_rachunek_wlasny_domyslny` — bez niego funkcja kończy się
    #: `FakturyError` (kod `faktury.brak_domyslnego_rachunku`) wcześniej). Wołający, którzy budują
    #: `DaneFaktury` do PDF/eksportu z tego wyniku (np.
    #: `uslugi.faktury.wystaw_i_zaksieguj`), doklejają te pola przez
    #: `dataclasses.replace`.
    rachunek_iban: str
    rachunek_bank: str | None
    #: Ostrzeżenia o stanie SEKRETU KSeF użytego przy TEJ wysyłce (
    #: bliźniak `ostrzezenia_bialej_listy` powyżej — inny temat, osobne
    #: pole) — np. hasło do `.p12` jawnym tekstem. Puste w trybie
    #: `offline` (brak uwierzytelnienia w ogóle) i w normalnym przebiegu
    #: online (DPAPI/self-signed testowy).
    ostrzezenia_bezpieczenstwa: list[str] = field(default_factory=list)
    #: Ostrzeżenia VAT UE (`DaneFaktury.ostrzezenia_vat_ue`): przypomnienie o informacji podsumowującej
    #: przy 0 WDT i np II oraz pytanie, czy sprzedaż dla nabywcy z numerem VAT UE to towar czy usługa.
    ostrzezenia_vat_ue: list[str] = field(default_factory=list)
    #: Faktura wystawiona po terminie z art. 106i (`DaneFaktury.ostrzezenia_terminu`).
    ostrzezenia_terminu: list[str] = field(default_factory=list)
    #: Faktura na metodzie kasowej: PDF musi nieść te same wyrazy co P_16 w XML.
    metoda_kasowa: bool = False
    #: Ostrzeżenia o limicie zwolnienia z VAT (art. 113 ust. 5) dla tej sprzedaży.
    #: Liczy je warstwa klienta (`klienci/polecenia.wystaw_fakture`), bo wiedza
    #: o limicie leży w `uslugi`, a ta warstwa jej nie importuje. Puste, gdy
    #: sprzedaż nie jest zwolniona albo nie przekracza limitu.
    ostrzezenia_limitu_vat: list[str] = field(default_factory=list)
    #: Błąd zapisu pliku UPO po wysłaniu do KSeF (`PlikWynikuError`, tekst). Wysyłka się dokonała, więc
    #: wystawienie i księgowanie zostają; plik czeka w `plik_oczekujacy` na `eliczydlo plik ponow`.
    ostrzezenie_pliku_upo: str | None = None


#: Polecenie, którym wystawia się nową fakturę danej serii w miejsce odrzuconej.
POLECENIE_ZASTEPCZEJ: dict[str, str] = {
    "FV": "faktury wystaw ... --zastepuje {numer}",
    "ZAL": "faktury zaliczka ... --zastepuje {numer}",
    "ROZ": "faktury rozliczenie ... --zastepuje {numer}",
    "FK": "faktury koryguj ... (ponowna korekta tej samej faktury)",
}

#: Polecenie nowej faktury bez zastępowania (szkic, który nikogo nie zastępował, nie był w obiegu).
POLECENIE_NOWEJ: dict[str, str] = {
    "FV": "faktury wystaw ...",
    "ZAL": "faktury zaliczka ...",
    "ROZ": "faktury rozliczenie ...",
    "FK": "faktury koryguj ...",
}


def polecenie_zamiast_zamknietego_szkicu(conn: sqlite3.Connection, faktura_id: int, *, po_probie: bool) -> str:
    """Jedno zdanie o tym, czym zastąpić szkic zamknięty poleceniem `zamknij-szkic`. Okno, strona, CLI i wznowienie
    planu biorą je stąd, więc mówią to samo.

    Po próbie szkic mógł wyjść do KSeF, więc zastępuje go zastępcza z `--zastepuje` za jego numer. Bez próby szkic nie
    wyszedł: gdy zastępował inną fakturę, zastępcza idzie za nią; w pozostałych przypadkach wystawia się nową fakturę
    bez zastępowania, bo `--zastepuje` za numer szkicu zablokowałoby numer, którego nikt nie zastępuje."""
    seria, numer = conn.execute("SELECT seria, numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    if po_probie:
        return f"Zastępczą wystaw poleceniem `python -m eliczydlo {POLECENIE_ZASTEPCZEJ[seria].format(numer=numer)}`."
    zastepowana = conn.execute(
        "SELECT z.numer FROM faktura_sprzedazy AS s JOIN faktura_sprzedazy AS z ON z.id = s.zastepuje_fakture_id "
        "WHERE s.id = ?",
        (faktura_id,),
    ).fetchone()
    if zastepowana is not None:
        return (
            f"Szkic zastępował fakturę {zastepowana[0]}: zastępczą wystaw poleceniem "
            f"`python -m eliczydlo {POLECENIE_ZASTEPCZEJ[seria].format(numer=zastepowana[0])}`."
        )
    rodzaj = "korektę" if seria == "FK" else "fakturę"
    return (
        "Szkic nie był wysłany do KSeF, więc nic nie zastępuje: wystaw nową "
        f"{rodzaj} poleceniem `python -m eliczydlo {POLECENIE_NOWEJ[seria]}`."
    )


def _sprawdz_zastepowana(
    conn: sqlite3.Connection, faktura_id: int, seria: numeracja.Seria, *, wznawiany_id: int | None
) -> None:
    """Zastępować wolno WYŁĄCZNIE fakturę odrzuconą, tylko raz i fakturą tego samego rodzaju:
    zwykła faktura w miejsce korekty, zaliczki albo rozliczenia ujęłaby sprzedaż drugi raz.

    Bez pierwszego warunku dałoby się „zastąpić" fakturę przyjętą przez
    KSeF, czyli wystawić drugą fakturę na tę samą sprzedaż. Bez drugiego —
    jedna odrzucona faktura rodziłaby dwie zastępcze, każdą z własnym
    numerem i własnym przychodem."""
    wiersz = conn.execute(
        "SELECT numer, status, seria FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None:
        raise FakturyError(f"Nie ma faktury #{faktura_id} do zastąpienia.", kod="faktury.wystaw_faktury")
    numer, status = wiersz[0], wiersz[1]
    if status != "odrzucona":
        raise FakturyError(
            f"Faktura {numer} ma status '{status}', nie 'odrzucona'. Zastępcza "
            "faktura jest wyjściem po odmowie KSeF — nie sposobem na "
            "poprawienie faktury, która w KSeF jest.", kod="faktury.wystaw_faktury")
    if wiersz[2] != seria:
        polecenie = POLECENIE_ZASTEPCZEJ[wiersz[2]].format(numer=numer)
        raise FakturyError(
            f"Faktura {numer} jest serii {wiersz[2]}, a wystawiasz fakturę serii {seria}. "
            f"W jej miejsce wystaw fakturę tego samego rodzaju: `{polecenie}`.",
            kod="faktury.zastepcza_innej_serii")
    # Wznawiany szkic sam wskazuje tę fakturę, więc nie liczy się jako druga zastępcza. `IS NOT` z NULL
    # działa tu jak "nie wyklucza nic".
    juz = conn.execute(
        "SELECT numer FROM faktura_sprzedazy WHERE zastepuje_fakture_id = ? AND id IS NOT ?",
        (faktura_id, wznawiany_id),
    ).fetchone()
    if juz is not None:
        raise FakturyError(
            f"Faktura {numer} ma już fakturę zastępczą ({juz[0]}). Druga "
            "oznaczałaby dwa przychody z jednej sprzedaży.", kod="faktury.wystaw_faktury")


def _wymagaj_szkicu(
    conn: sqlite3.Connection,
    szkic: numeracja.SzkicFaktury,
    xml_bytes: bytes | None = None,
    *,
    ponowienie: bool = False,
) -> None:
    """Szkic nadal czeka na wystawienie, a przy podanych bajtach XML nadal niesie treść tego wystawienia.
    Dwa procesy naraz (strona i plan cykliczny) podejmują ten sam szkic, więc drugi musi ustąpić.

    Przy ponowieniu drugi proces wysłał już tę fakturę albo zamknął szkic: powtórka po numer to druga faktura,
    więc komunikat mówi tylko, żeby sprawdzić status, a nie powtarzać polecenia."""
    status = conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (szkic.id,)).fetchone()[0]
    ta_tresc = xml_bytes is None or conn.execute(
        "SELECT 1 FROM dokument WHERE encja_typ = 'faktura_sprzedazy' AND encja_id = ? AND hash_sha256 = ?",
        (szkic.id, dokumenty_model.skrot(xml_bytes)),
    ).fetchone() is not None
    if status != "robocza" or not ta_tresc:
        if ponowienie:
            raise FakturyError(
                f"Faktura {szkic.numer} (id={szkic.id}) została już obsłużona przez inny proces (drugie kliknięcie "
                f"albo drugi klient), więc ponowienie nic nie wysłało. Sprawdź jej status w liście faktur. "
                "NIE wystawiaj nowej faktury za tę sprzedaż: dostałaby kolejny numer i zdublowałaby ją.",
                kod="faktury.ponowienie_zajete")
        raise FakturyError(
            f"Numer {szkic.numer} zajęło w tej samej chwili drugie wystawianie faktury. Ta faktura nie została "
            "wystawiona ani wysłana. Sprawdź listę faktur i powtórz polecenie, a dostanie kolejny numer.",
            kod="faktury.szkic_zajety")


def klucz_nabywcy(kod_kraju: str | None, rodzaj_id: str | None, nip: str | None, nazwa: str | None) -> tuple[str | None, ...]:
    """Tożsamość nabywcy przy porównaniu wskazania zastępowania: identyfikator (NIP, numer VAT UE albo inny), a gdy
    go nie ma, nazwa i kraj. Inny kraj albo rodzaj identyfikatora to inny nabywca, bo program nie zgaduje, że to ta
    sama osoba. Nazwa porównuje się bez wielkości liter i odstępów, bo to ten sam zapis, nie inna sprzedaż."""
    if nip:
        return ("id", kod_kraju, rodzaj_id, nip.strip())
    return ("bez_id", kod_kraju, " ".join((nazwa or "").split()).casefold())


def _nabywca_zapisanej(conn: sqlite3.Connection, faktura_id: int) -> tuple[str, str | None, tuple[str | None, ...]]:
    """Numer, nazwa i klucz nabywcy faktury zapisanej w bazie (ta sama tożsamość co `klucz_nabywcy`)."""
    numer, nip, nazwa, kod_kraju, rodzaj_id = conn.execute(
        "SELECT numer, nabywca_nip, nabywca_nazwa, nabywca_kod_kraju, nabywca_rodzaj_id "
        "FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    return numer, nazwa, klucz_nabywcy(kod_kraju, rodzaj_id, nip, nazwa)


def zastepowana_wystawienia(
    conn: sqlite3.Connection,
    rok: int,
    seria: numeracja.Seria,
    zastepuje_fakture_id: int | None,
    nabywca: Podmiot,
) -> int | None:
    """Faktura odrzucona, którą zastąpi to wystawienie. Wznowienie przerwanego szkicu bez flagi
    `--zastepuje` bierze wskazanie zapisane w szkicu i go nie kasuje. Wskazanie innej faktury niż
    zapisana odmawia, bo szkic nie może zastępować dwóch faktur.

    Wskazanie przeniesione ze szkicu (bez flagi) idzie na nową treść tylko wtedy, gdy nowy nabywca to ten sam
    co nabywca faktury odrzuconej. Inaczej zdjęcie jej ujęcia zabrałoby przychód komuś innemu, więc odmowa
    przed rezerwacją numeru z dwiema drogami: flaga `--zastepuje` (jawne zastąpienie) albo odpięcie wskazania.
    Flaga równa wskazaniu szkicu to jawne potwierdzenie i nie porównuje nabywcy.

    Funkcja jest wołana przed kontrolami usług, żeby zdjęcie ujęcia i odmowy liczyły się z tym samym wskazaniem,
    które zapisze szkic."""
    szkic = numeracja.niedokonczony_szkic(conn, rok, seria)
    if szkic is None:
        return zastepuje_fakture_id
    zapisane = conn.execute(
        "SELECT zastepuje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (szkic.id,)
    ).fetchone()[0]
    if zapisane is None:
        return zastepuje_fakture_id
    if zastepuje_fakture_id == zapisane:
        return int(zapisane)
    if zastepuje_fakture_id is None:
        numer_odrzuconej, nazwa_odrzuconej, klucz_odrzuconej = _nabywca_zapisanej(conn, zapisane)
        if klucz_odrzuconej != klucz_nabywcy(nabywca.kod_kraju, nabywca.rodzaj_id, nabywca.nip, nabywca.nazwa):
            raise FakturyError(
                f"Szkic {szkic.numer} zastępuje fakturę {numer_odrzuconej} dla nabywcy "
                f"{nazwa_odrzuconej or '(bez nazwy)'}, a nowa faktura jest dla nabywcy "
                f"{nabywca.nazwa or '(bez nazwy)'}. Wskazanie przeszło ze szkicu, a program nie przenosi "
                "zastępowania na innego nabywcę bez decyzji.\n"
                f"CO ZROBIĆ: jeśli nowa faktura ma zastąpić {numer_odrzuconej}, powtórz polecenie z "
                f"`--zastepuje {numer_odrzuconej}`. Jeśli nie ma, odepnij wskazanie od szkicu: "
                f"`faktury odepnij-zastepowana --rok {rok} --seria {seria}`, a potem wystaw fakturę ponownie.",
                kod="faktury.zastepowana_inny_nabywca")
        return int(zapisane)
    raise FakturyError(
        f"Szkic {szkic.numer} zastępuje już fakturę id={zapisane}. Nie wznowię go jako zastępcy "
        f"faktury id={zastepuje_fakture_id}: program nie zgaduje, którą sprzedaż zastępuje szkic.",
        kod="faktury.wystaw_faktury")


def lancuch_odrzuconych(conn: sqlite3.Connection, odrzucona_id: int) -> list[int]:
    """`odrzucona_id` i wszystkie faktury, które ona zastępowała, idąc w górę `zastepuje_fakture_id`.

    Zastępcza za zastępczą odrzuconą (F3 za F2, a F2 za F1) musi zdjąć ujęcie także F1. F2 była
    odrzucona online, więc nigdy nie została zaksięgowana i sama nie ma czego zdjąć. Wspólne dla toru
    JDG (`uslugi.faktury`) i spółki (`uslugi.ksiegi_dokumenty`)."""
    wynik: list[int] = []
    biezaca: int | None = odrzucona_id
    while biezaca is not None:
        wynik.append(biezaca)
        wiersz = conn.execute(
            "SELECT zastepuje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (biezaca,)
        ).fetchone()
        biezaca = None if wiersz is None else wiersz[0]
    return wynik


def _lancuch_ma_ujecie(conn: sqlite3.Connection, odrzucona_id: int) -> bool:
    """Czy odrzucona albo któraś z faktur, które zastąpiła, jest ujęta: wpis KPiR, wiersz rejestru VAT
    albo czynny dekret. Bez ujęcia zmiana daty sprzedaży nie przenosi żadnej sprzedaży między okresami."""
    for id_faktury in lancuch_odrzuconych(conn, odrzucona_id):
        ujeta = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?) "
            "OR EXISTS(SELECT 1 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?) "
            "OR EXISTS(SELECT 1 FROM dokument AS dok JOIN dekret AS d ON d.dokument_id = dok.id "
            "WHERE dok.encja_typ = 'faktura_sprzedazy' AND dok.encja_id = ? "
            "AND d.storno_do_dekretu_id IS NULL AND d.status IN ('roboczy', 'zatwierdzony'))",
            (id_faktury, id_faktury, id_faktury),
        ).fetchone()[0]
        if ujeta:
            return True
    return False


def sprawdz_date_zastepczej(
    conn: sqlite3.Connection,
    odrzucona_id: int,
    data_sprzedazy: date,
    seria: numeracja.Seria,
    *,
    potwierdzono_zmiane_daty: bool,
) -> None:
    """Zastępcza z inną datą sprzedaży niż odrzucona. Gdy łańcuch ma ujęcie, storno wpada w miesiąc
    odrzuconej, a nowe ujęcie w miesiąc `data_sprzedazy`, czyli sprzedaż przechodzi między okresami. Taka
    zmiana wymaga jawnego potwierdzenia (`potwierdzono_zmiane_daty`), a bez niego odmowa idzie PRZED
    rezerwacją numeru. Bez ujęcia w łańcuchu zmiana daty nie przesuwa żadnego okresu i nie wymaga potwierdzenia."""
    wiersz = conn.execute(
        "SELECT numer, data_sprzedazy FROM faktura_sprzedazy WHERE id = ?", (odrzucona_id,)
    ).fetchone()
    numer, dzien_odrzuconej = wiersz[0], wiersz[1]
    if dzien_odrzuconej is None:
        raise FakturyError(
            f"Faktura odrzucona {numer} nie ma zapisanej daty sprzedaży, więc zastępczej nie ma z czym "
            "porównać. Program nie zgaduje daty.",
            kod="faktury.zastepcza_inna_data_sprzedazy",
        )
    if dzien_odrzuconej != data_sprzedazy.isoformat():
        if not _lancuch_ma_ujecie(conn, odrzucona_id):
            return
        if potwierdzono_zmiane_daty:
            return
        if seria == "ZAL":
            # Data sprzedaży zaliczki to data otrzymania zapłaty, więc jedyne pole, które zmienia datę, to --data-otrzymania.
            co_zrobic = (
                f"CO ZROBIĆ: dla zaliczki datą sprzedaży jest data otrzymania zapłaty, więc ustaw właściwą "
                f"--data-otrzymania: {dzien_odrzuconej} albo {data_sprzedazy.isoformat()}. Przy zmianie okresu "
                "dodaj --potwierdzam-zmiane-daty-sprzedazy (program sprawdzi zamknięte okresy i wysłany JPK dla obu miesięcy)."
            )
        else:
            co_zrobic = (
                f"CO ZROBIĆ: jeśli właściwa jest data {dzien_odrzuconej}, wystaw zastępczą z "
                f"--data-sprzedazy {dzien_odrzuconej}. Jeśli właściwa jest {data_sprzedazy.isoformat()}, "
                "dodaj --potwierdzam-zmiane-daty-sprzedazy (program sprawdzi zamknięte okresy i wysłany JPK dla obu miesięcy)."
            )
        raise FakturyError(
            f"Data sprzedaży zastępczej ({data_sprzedazy.isoformat()}) różni się od daty sprzedaży "
            f"faktury odrzuconej {numer} ({dzien_odrzuconej}), a odrzucona jest ujęta w księgach. Zastępcza "
            "przeniosłaby sprzedaż do innego okresu, więc wymaga jawnego potwierdzenia.\n"
            f"{co_zrobic}",
            kod="faktury.zastepcza_inna_data_sprzedazy",
        )


def _rachunek_wlasny_domyslny(conn: sqlite3.Connection) -> tuple[str, str | None, str | None]:
    """Odczytuje JEDYNY dopuszczalny rachunek do wydrukowania na nowej
    fakturze: wiersz kartoteki `rachunek_bankowy`
    (migracja 0026) z `wlasciciel_typ = 'wlasny'`, `aktywny = 1` i
    `domyslny = 1` naraz. Indeks częściowy `uq_rachunek_bankowy_domyslny`
    gwarantuje, że takich wierszy jest co najwyżej jeden — zapytanie
    dostaje więc zero albo jeden wynik, nigdy więcej.

    Zero wyników — czy to dlatego, że kartoteka jest pusta, czy dlatego,
    że żaden z wpisanych rachunków nie został oznaczony jako domyślny —
    kończy się TWARDĄ odmową. Program nie zgaduje: ani nie bierze
    "jedynego rachunku, jaki jest" (właściciel mógł go wpisać z myślą o
    czymś innym niż wystawianie faktur), ani nie miesza pól z kilku
    wierszy."""
    wiersz = conn.execute(
        "SELECT iban, nazwa_banku, waluta FROM rachunek_bankowy "
        "WHERE wlasciciel_typ = 'wlasny' AND aktywny = 1 AND domyslny = 1"
    ).fetchone()
    if wiersz is None:
        raise FakturyError(
            "Nie ma domyślnego, aktywnego rachunku bankowego firmy — faktury "
            "sprzedaży nie da się wystawić bez numeru rachunku do zapłaty.\n"
            "CO ZROBIĆ: dodaj własny rachunek firmy poleceniem "
            "`bank rachunek dodaj --nazwa NAZWA --iban IBAN --waluta PLN --domyslny` "
            "albo na ekranie „Kartoteki — Rachunki bankowe”. Gdy masz już inny rachunek "
            "domyślny, przełącz go poleceniem `bank rachunek ustaw-domyslny --id N` "
            "albo tym samym ekranem. Domyślny rachunek jest dokładnie jeden, własny i aktywny.",
            kod="faktury.brak_domyslnego_rachunku")
    return wiersz[0], wiersz[1], wiersz[2]


def ostrzezenie_waluty_rachunku(conn: sqlite3.Connection, waluta: str) -> str | None:
    """Ostrzeżenie przed wysyłką, gdy domyślny rachunek firmy ma inną walutę niż faktura. Wydruk pokaże rachunek
    w jego walucie, więc właściciel musi to wiedzieć przed wysłaniem. Rachunek bez zapisanej waluty (NULL to waluta
    nieznana, nie PLN) przy fakturze obcej też dostaje ostrzeżenie. Brak domyślnego rachunku nie jest tu błędem:
    odmowę wystawienia robi `_rachunek_wlasny_domyslny`. Czysty odczyt."""
    wiersz = conn.execute(
        "SELECT waluta FROM rachunek_bankowy WHERE wlasciciel_typ = 'wlasny' AND aktywny = 1 AND domyslny = 1"
    ).fetchone()
    if wiersz is None:
        return None
    waluta_rachunku = wiersz[0]
    if waluta_rachunku is None:
        if waluta == "PLN":
            return None
        return (
            f"Program nie zna waluty domyślnego rachunku firmy, a faktura jest w walucie {waluta}. "
            "Nie wiadomo, w jakiej walucie wydrukowany będzie rachunek do zapłaty."
        )
    if waluta_rachunku == waluta:
        return None
    if waluta_rachunku != "PLN":
        # Wystawienie odmawia takiego rachunku przed numerem (`faktury.rachunek_w_innej_walucie`), więc ostrzeżenie
        # nie może zapowiadać wydruku, którego nie będzie.
        return (
            f"Domyślny rachunek firmy jest w walucie {waluta_rachunku}, a faktura w walucie {waluta}. "
            "Wystawienie odmówi, dopóki rachunek domyślny nie będzie w walucie faktury albo w PLN. "
            "CO ZROBIĆ: ustaw inny rachunek domyślny poleceniem `bank rachunek ustaw-domyslny --id N`."
        )
    return (
        f"Domyślny rachunek firmy jest w walucie {waluta_rachunku}, a faktura w walucie {waluta}. "
        f"Na wydruku pojawi się rachunek w walucie {waluta_rachunku}."
    )


def _odmow_przy_ukladzie_plaskim_certyfikatu(cfg: Konfiguracja, srodowisko: str) -> None:
    """Certyfikat KSeF w starym, płaskim układzie katalogu sekretów odmawia przed rezerwacją
    numeru (reguła twarda 8). Ta sama reguła co `ksef.auth`, która bez tego odmawiałaby dopiero
    po otwarciu próby wysyłki i zostawiała ją otwartą, choć do KSeF nic nie wyszło."""
    komunikat = sekrety.komunikat_ukladu_plaskiego(cfg, f"ksef-{srodowisko}.p12")
    if komunikat is not None:
        raise SekretyError(komunikat, kod="sekrety.uklad_plaski")


def _seria_ma_numer_programu(conn: sqlite3.Connection, rok: int, seria: numeracja.Seria) -> bool:
    """Czy `faktura_sprzedazy` ma wiersz tej serii i roku. Każdy wiersz tam powstał przez rezerwację numeru
    w programie (`numeracja.zarezerwuj_numer`), bo faktury z poprzedniego programu trafiają do `faktura_import`."""
    return conn.execute(
        "SELECT EXISTS(SELECT 1 FROM faktura_sprzedazy WHERE rok = ? AND seria = ?)", (rok, seria)
    ).fetchone()[0] == 1


def sprawdz_przed_numerem(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    seria: numeracja.Seria,
    nabywca_nip: str,
    potwierdzono_9a: bool,
    tryb: TrybWystawienia,
    srodowisko: str | None,
) -> None:
    """Odmowy, które `wystaw` zgłasza PRZED rezerwacją numeru i PRZED
    KSeF. Woła je też adapter planu przed oznaczeniem planu jako
    `wystawiana`, więc odmowa pada zanim cokolwiek zostanie zapisane.
    Tryb online sprawdza też certyfikat KSeF środowiska (`srodowisko` albo domyślne z configu);
    tryb offline nie łączy się z KSeF, więc go nie dotyczy.

    Otwarta próba KSeF sprawdza się tylko na NIEDOKOŃCZONYM szkicu: jeśli
    szkicu nie ma, nie ma też próby, którą trzeba by rozstrzygnąć. Ten
    sam warunek `odmow_gdy_otwarta` sprawdza `wystaw` w transakcji, po
    rezerwacji numeru, bo między tę odmową a rezerwacją mógł ktoś zapisać
    próbę."""
    # Faktury sprzed programu zna program tylko wtedy, gdy ich numeracja nie zaczyna się od nowa: jeśli w tej
    # serii i roku nie ma żadnego wiersza z numerem z programu, numeracja zaczęłaby się od 1 i powtórzyłaby
    # numery w KSeF. Gdy wiersz jest, program zna ostatni numer i numeruje dalej, więc odmowy nie ma.
    # Odmowa idzie przed rezerwacją numeru.
    if cfg.pierwsza_sprzedaz_wystawiona and not _seria_ma_numer_programu(conn, rok, seria):
        raise FakturyError(
            f"config.toml [dzialalnosc] pierwsza_sprzedaz_wystawiona = true, a w serii {seria} za rok {rok} "
            "baza nie ma żadnej faktury wystawionej przez program. Program nie zna ostatniego numeru faktur "
            "sprzed programu i zacząłby numerować od 1, co powtórzyłoby numery w KSeF. "
            f"CO ZROBIĆ: jeśli w {rok} r. nie wystawiono poza programem żadnej faktury tej serii, ustaw "
            "pierwsza_sprzedaz_wystawiona = false, a program zacznie numerować od 1. Jeśli takie faktury są, "
            "wystawianie jest wstrzymane, bo program nie przejmuje cudzej numeracji.",
            kod="faktury.numeracja_przed_programem",
        )
    stop_9a_sprawdz(nabywca_nip, cfg.nip_pracodawcow, potwierdzono=potwierdzono_9a)
    if tryb != "offline":
        srodowisko_wysylki = srodowisko or cfg.ksef_srodowisko_domyslne
        _odmow_przy_ukladzie_plaskim_certyfikatu(cfg, srodowisko_wysylki)
        ksef_auth.sprawdz_certyfikat(cfg, srodowisko_wysylki)
    _rachunek_wlasny_domyslny(conn)
    szkic = numeracja.niedokonczony_szkic(conn, rok, seria)
    if szkic is not None:
        odmow_gdy_otwarta(conn, szkic.id, szkic.numer)


def sprawdz_zaliczki_do_rozliczenia(
    conn: sqlite3.Connection,
    seria: numeracja.Seria,
    zaliczki_ids: tuple[int, ...],
    *,
    nabywca_nip: str,
) -> None:
    """Faktura ROZ rozlicza zaliczki wystawione (seria ZAL), a każda zaliczka tylko
    raz (art. 106f ust. 3). Zaliczka po korekcie (KOR_ZAL) jest rozliczana w stanie po tej
    korekcie (`uslugi.faktury.zaliczki_do_rozliczenia`). Szkic ROZ w statusie 'robocza' pomijam:
    to ten sam niedokończony szkic, który `wystaw` podejmuje od nowa, a nie drugi dokument."""
    if seria == "FK":
        # Korekta ROZ (KOR_ROZ) niesie zaliczki korygowanej faktury rozliczeniowej. Są już
        # rozliczone tą fakturą, więc blokada „już rozliczona” ich nie dotyczy.
        return
    if (seria == "ROZ") != bool(zaliczki_ids):
        raise FakturyError(
            "Fakturę ROZ wystawia się wyłącznie z zaliczkami do rozliczenia, a zaliczki "
            "wskazuje tylko seria ROZ.", kod="faktury.wystaw_faktury")
    if len(set(zaliczki_ids)) != len(zaliczki_ids):
        raise FakturyError(
            "Ta sama zaliczka jest podana dwa razy. Każdą zaliczkę podaj raz.",
            kod="faktury.wystaw_faktury")
    for zaliczka_id in zaliczki_ids:
        wiersz = conn.execute(
            "SELECT numer, seria, status, nabywca_nip FROM faktura_sprzedazy WHERE id = ?", (zaliczka_id,)
        ).fetchone()
        if wiersz is None:
            raise FakturyError(
                f"Nie ma faktury zaliczkowej #{zaliczka_id}.", kod="faktury.wystaw_faktury")
        numer, rodzaj, status = wiersz[0], wiersz[1], wiersz[2]
        if rodzaj != "ZAL":
            raise FakturyError(
                f"{numer} nie jest fakturą zaliczkową (seria {rodzaj}), więc nie da się jej rozliczyć.",
                kod="faktury.wystaw_faktury")
        if (wiersz[3] or "") != nabywca_nip:
            # Pomyłka w numerze zaliczki pomniejszyłaby fakturę jednego nabywcy o wpłatę drugiego.
            raise FakturyError(
                f"Zaliczka {numer} jest wystawiona innemu nabywcy niż faktura rozliczeniowa. Podaj zaliczkę "
                "tego nabywcy, a przy zmianie strony umowy najpierw skoryguj zaliczkę.",
                kod="faktury.zaliczka_innego_nabywcy")
        if status not in ("przyjeta", "wyslana", "offline"):
            raise FakturyError(
                f"Zaliczka {numer} ma status {status!r}. Rozlicza się wyłącznie zaliczkę "
                "faktycznie wystawioną.", kod="faktury.wystaw_faktury")
        juz = conn.execute(
            "SELECT f.numer FROM rozliczenie_zaliczki AS rz "
            "JOIN faktura_sprzedazy AS f ON f.id = rz.rozliczenie_id "
            "WHERE rz.zaliczka_id = ? AND f.status NOT IN ('odrzucona', 'robocza')",
            (zaliczka_id,),
        ).fetchone()
        if juz is not None:
            raise FakturyError(
                f"Zaliczka {numer} jest już rozliczona fakturą {juz[0]}. Druga faktura "
                "rozliczająca taką zaliczkę zliczałaby VAT dwa razy.",
                kod="faktury.wystaw_faktury")
        # Korekta zaliczki z otwartą próbą bez wyniku: KSeF mógł ją przyjąć, więc stan zaliczki, który ROZ
        # by odliczyła, nie jest znany. `zaliczka_do_rozliczenia` bierze tylko korekty w statusach wysłanych,
        # a korekta z nierozstrzygniętą próbą może wciąż być w statusie roboczym. Odmowa stoi tutaj,
        # przed rezerwacją numeru.
        korekty = conn.execute(
            "SELECT id, numer FROM faktura_sprzedazy WHERE koryguje_fakture_id = ?", (zaliczka_id,)
        ).fetchall()
        for korekta_id, korekta_numer in korekty:
            odmow_gdy_otwarta(conn, korekta_id, korekta_numer)
        # Przychód z zaliczki ujęty przy wykonaniu (`zaksieguj_wykonanie_zaliczki`) już jest w KPiR
        # netto zaliczki. ROZ wniosłaby pełne netto zamówienia drugi raz, więc odmowa przed numerem.
        wpis_kpir = conn.execute(
            "SELECT id FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?",
            (zaliczka_id,),
        ).fetchone()
        if wpis_kpir is not None:
            raise FakturyError(
                f"Zaliczka {numer} ma już przychód w KPiR (wpis id={wpis_kpir[0]}), ujęty przy wykonaniu "
                "zamówienia. Faktura rozliczeniowa wniosłaby pełne netto zamówienia drugi raz.",
                kod="faktury.wystaw_faktury")


def sprawdz_tozsamosc_zaliczek(
    conn: sqlite3.Connection,
    zaliczki_ids: tuple[int, ...],
    *,
    rodzaj_id: str,
    kod_kraju: str,
    waluta: str,
) -> None:
    """Zaliczka pomniejsza fakturę rozliczeniową tylko u tego samego nabywcy i w tej samej walucie (art. 106f ust. 3
    ustawy o VAT). NIP sprawdza `sprawdz_zaliczki_do_rozliczenia`, ale nabywca zagraniczny bez numeru ma pusty NIP,
    więc dwaj tacy nabywcy przeszliby tam jako ten sam. Tu porównuje się rodzaj identyfikatora i kraj. Kwot program
    nie przelicza między walutami, więc waluta zaliczki musi być walutą faktury rozliczeniowej."""
    for zaliczka_id in zaliczki_ids:
        numer, zal_rodzaj, zal_kraj, zal_waluta = conn.execute(
            "SELECT numer, nabywca_rodzaj_id, nabywca_kod_kraju, waluta FROM faktura_sprzedazy WHERE id = ?",
            (zaliczka_id,),
        ).fetchone()
        if (zal_rodzaj, zal_kraj) != (rodzaj_id, kod_kraju):
            raise FakturyError(
                f"Zaliczka {numer} jest wystawiona innemu nabywcy niż faktura rozliczeniowa (inny rodzaj "
                "identyfikatora albo kraj). Podaj zaliczkę tego nabywcy.",
                kod="faktury.zaliczka_innego_nabywcy",
            )
        if zal_waluta != waluta:
            raise FakturyError(
                f"Zaliczka {numer} jest w walucie {zal_waluta}, a faktura rozliczeniowa w {waluta}. Program nie "
                "przelicza kwot między walutami, więc zaliczka musi być w walucie rozliczenia.",
                kod="faktury.zaliczka_inna_waluta",
            )


def _sprawdz_sprzedaz_poza_zawieszeniem(
    conn: sqlite3.Connection, seria: numeracja.Seria, data_sprzedazy: date, zbycie_srodka_trwalego: bool
) -> None:
    """W okresie zawieszenia przedsiębiorca nie wykonuje działalności ani nie osiąga
    bieżących przychodów (art. 25 ust. 1 ustawy Prawo przedsiębiorców), więc sprzedaż
    datowana w zawieszeniu nie istnieje. Korekta (seria FK) poprawia sprzedaż sprzed
    zawieszenia i dlatego jest wyjątkiem. Zbycie własnych środków trwałych i wyposażenia (art. 25 ust. 2 pkt 3)
    wymaga jawnej flagi wystawiającego, bo program nie zgaduje tego z pozycji faktury."""
    if seria == "FK" or zbycie_srodka_trwalego:
        return
    if podatki_profil.czy_zawieszona(conn, data_sprzedazy):
        raise FakturyError(
            f"Data sprzedaży {data_sprzedazy.isoformat()} przypada w zawieszeniu działalności "
            "wpisanym do CEIDG albo KRS. W okresie zawieszenia przedsiębiorca nie wykonuje działalności "
            "(art. 25 ust. 1 ustawy Prawo przedsiębiorców), a może zbywać tylko własne środki trwałe "
            "i wyposażenie (art. 25 ust. 2 pkt 3). Wybierz datę sprzedaży poza zawieszeniem albo "
            "zaznacz, że to zbycie własnego środka trwałego lub wyposażenia.",
            kod="faktury.sprzedaz_w_zawieszeniu")


def sprawdz_rok_serii(dane: DaneFaktury, rok: int) -> None:
    """Numer faktury niesie rok serii (FV/{rok}/N), a KSeF i katalog roku biorą go z numeru. Data wystawienia
    w innym roku niż wybrany rok przeniosłaby fakturę do złego roku, więc odmowa idzie przed rezerwacją numeru."""
    if dane.data_wystawienia.year != rok:
        raise FakturyError(
            f"Data wystawienia {dane.data_wystawienia.isoformat()} jest w innym roku niż wybrany rok serii ({rok}). "
            "Numer faktury niesie rok serii, więc wybierz rok zgodny z datą wystawienia albo zmień datę.",
            kod="faktury.wystaw_faktury")


def _sprawdz_budowlana_nabywca(dane: DaneFaktury) -> None:
    """Usługa budowlana przesuwa obowiązek VAT na dzień wystawienia tylko na rzecz podatnika albo osoby
    prawnej (art. 19a ust. 5 pkt 3 w zw. z art. 106b ust. 1 pkt 1 ustawy o VAT). Nabywca bez identyfikatora
    (BrakID) tego warunku nie spełnia, a program nie zgaduje, kim jest: odmowa idzie przed rezerwacją numeru.
    Korekta nie podlega tej odmowie: korekta faktury zapisanej wcześniej dziedziczy flagę z korygowanej
    (`faktury/korekta.py`), a art. 106j ust. 1 ustawy o VAT nakazuje ją wystawić. Faktury zapisane wcześniej
    ta kontrola nie rusza."""
    if dane.korekta is not None:
        return
    if dane.usluga_budowlana and dane.nabywca.rodzaj_id == "brak_id":
        raise FakturyError(
            "Faktury nie wystawiono. Usługa budowlana przesuwa obowiązek VAT na dzień wystawienia tylko dla "
            "nabywcy będącego podatnikiem albo osobą prawną (art. 19a ust. 5 pkt 3 w zw. z art. 106b ust. 1 pkt 1 "
            "ustawy o VAT). Nabywca bez identyfikatora (BrakID) ma zasadę ogólną: odznacz „usługa budowlana”, "
            "a obowiązek powstanie z chwilą wykonania usługi.",
            kod="faktury.budowlana_bez_identyfikatora",
        )


def _sprawdz_zgodnosc_serii(
    dane: DaneFaktury, seria: numeracja.Seria, typ_korekty: int | None
) -> None:
    """Treść dokumentu musi pasować do serii, zanim zarezerwuje się numer:
    seria FK niesie korektę o tym samym typie, seria ZAL niesie zaliczkę,
    pozostałe serie nie niosą ani jednej, ani drugiej."""
    if dane.korekta is not None:
        # Każda korekta (KOR, KOR_ZAL, KOR_ROZ) idzie w serii FK z tym samym typem korekty.
        if seria != "FK" or dane.korekta.typ != typ_korekty:
            raise FakturyError(
                f"Treść faktury nie pasuje do serii {seria}: korekta (seria FK) ma typ "
                f"korekty {dane.korekta.typ}, a rezerwowany jest typ {typ_korekty}.",
                kod="faktury.wystaw_faktury")
        return
    oczekiwana = "ZAL" if dane.zaliczka is not None else "ROZ" if dane.rozliczone_zaliczki else "FV"
    if seria != oczekiwana:
        raise FakturyError(
            f"Treść faktury nie pasuje do serii {seria}: ta treść należy do serii {oczekiwana}.",
            kod="faktury.wystaw_faktury")


def _sprawdz_metode_kasowa_faktury(
    conn: sqlite3.Connection, probe: DaneFaktury, *, od_dzialalnosci: Callable[[], date] | None = None
) -> bool:
    """Czy faktura idzie na metodzie kasowej (art. 21 ust. 1 ustawy o VAT), zwraca P_16 = 1.

    Brak odpowiedzi w profilu to odmowa: program nie wie, czy podatnik rozlicza się kasowo.
    Przy metodzie kasowej odmowa, gdy profil nie jest kwartalny, podatnik przekroczył limit małego
    podatnika, faktura nie jest w PLN, to korekta albo krajowy nabywca nie jest znany z wykazu. Te
    sprawdzenia biegną przed rezerwacją numeru (reguła twarda 8)."""
    # WDT idzie zwykłą drogą: bez P_16 i bez odpowiedzi z profilu. Rejestr VAT pyta tę samą funkcję.
    if not metoda_kasowa_dotyczy(p.stawka_vat for p in probe.pozycje):
        return False
    dzien = probe.data_sprzedazy
    metoda = podatki_profil.metoda_kasowa_w_dniach(conn, [dzien])
    if metoda is not True:
        zdanie = podatki_profil.komunikat_metody_kasowej(conn, metoda)
        if zdanie is not None:
            raise FakturyError(f"Faktury nie wystawiono. {zdanie}", kod="faktury.metoda_kasowa")
        return False
    niekasowe = sorted({p.stawka_vat for p in probe.pozycje} - set(podatki_vat_kasowy.STAWKI_KASOWE))
    if niekasowe:
        raise FakturyError(
            "Faktury nie wystawiono. Metoda kasowa rozlicza stawki 23, 8, 5, 0 i zw, a na fakturze jest "
            f"{', '.join(niekasowe)}: program takiej faktury na metodzie kasowej nie rozlicza (art. 21 ust. 1 "
            "ustawy o VAT), więc jej nie wystawia.",
            kod="faktury.metoda_kasowa_stawka",
        )
    # Data rozpoczęcia jest potrzebna tylko do limitu małego podatnika przy metodzie kasowej, więc wołający
    # podaje ją jako funkcję czytaną dopiero tutaj: firma bez metody kasowej nie musi mieć jej w configu.
    try:
        podatki_vat_kasowy.wymagaj_metody_kasowej(
            conn, dni=(dzien, dzien), od_dzialalnosci=None if od_dzialalnosci is None else od_dzialalnosci()
        )
    except PodatkiError as blad:
        raise FakturyError(f"Faktury nie wystawiono. {blad}", kod="faktury.metoda_kasowa") from blad
    if probe.waluta != "PLN":
        raise FakturyError(
            "Faktury nie wystawiono. Faktura na metodzie kasowej w walucie obcej nie jest jeszcze "
            "rozliczana: podatek liczy się w złotych po kursie z dnia wykonania, a program tego "
            "nie wylicza.",
            kod="faktury.metoda_kasowa_waluta",
        )
    if probe.korekta is not None:
        raise FakturyError(
            "Faktury nie wystawiono. Korekta faktury na metodzie kasowej nie jest jeszcze rozliczana.",
            kod="faktury.metoda_kasowa_korekta",
        )
    if nabywca_sprawdzany_w_wykazie(probe.nabywca.rodzaj_id):
        if podatki_vat_kasowy.czynny_nabywca_z_wykazu(conn, probe.nabywca.nip, dzien) is None:
            raise FakturyError(
                "Faktury nie wystawiono. Metoda kasowa: nie wiadomo, czy nabywca jest czynnym podatnikiem "
                f"VAT na dzień dostawy {dzien.isoformat()}. Sprawdź NIP nabywcy na ten dzień: kontrahenci sprawdz NIP --data {dzien.isoformat()}. Od tego zależy termin 180 dni "
                "(art. 21 ust. 1 pkt 2 ustawy o VAT).",
                kod="faktury.metoda_kasowa_nabywca",
            )
    return True


def _sprawdz_wejscie_wobec_szkicu_po_probie(
    conn: sqlite3.Connection,
    *,
    rok: int,
    seria: numeracja.Seria,
    koryguje_fakture_id: int | None,
    typ_korekty: int | None,
    zastepuje_fakture_id: int | None,
    zaliczki_ids: tuple[int, ...],
) -> None:
    """Szkic tej serii i roku, który był już wysyłany do KSeF, wznawia się tylko tą samą operacją.

    Wystawienie podejmuje pierwszy niedokończony szkic roku i serii. Gdyby nowe wejście (korygowana faktura, typ
    korekty, zastępowana faktura, zaliczki ROZ) różniło się od zapisanego w szkicu, szkic zmieniłby operację po
    wysłaniu, a KSeF dostałby drugą korektę albo drugą fakturę tej samej sprzedaży. Odmowa stoi PRZED rezerwacją
    numeru i przed wysyłką, z id szkicu i numerem oraz z dwiema drogami: ponowienie tej samej treści albo zamknięcie
    szkicu (`faktury zamknij-szkic`). Szkic bez próby nie ma czego pilnować i przyjmuje zmianę wejścia.

    Otwarta próba ma pierwszeństwo: faktura mogła dojść, a ponowienie i tak odmówi, więc odmowa każe najpierw
    rozstrzygnąć próbę (`ksef.nierozstrzygnieta_wysylka`)."""
    szkic = numeracja.niedokonczony_szkic(conn, rok, seria)
    if szkic is None or not ma_probe(conn, szkic.id):
        return
    zapisane = conn.execute(
        "SELECT koryguje_fakture_id, typ_korekty, zastepuje_fakture_id FROM faktura_sprzedazy WHERE id = ?",
        (szkic.id,),
    ).fetchone()
    zapisana_zaliczki = tuple(
        int(w[0])
        for w in conn.execute(
            "SELECT zaliczka_id FROM rozliczenie_zaliczki WHERE rozliczenie_id = ? ORDER BY zaliczka_id", (szkic.id,)
        ).fetchall()
    )
    podane_zaliczki = tuple(sorted(zaliczki_ids))
    # Brak `zastepuje_fakture_id` znaczy dziedziczenie wskazania ze szkicu (`zastepowana_wystawienia`), więc nie jest zmianą.
    zastepuje_zgodne = zastepuje_fakture_id is None or zapisane[2] == zastepuje_fakture_id
    zgodne = (
        zapisane[0] == koryguje_fakture_id
        and zapisane[1] == typ_korekty
        and zastepuje_zgodne
        and zapisana_zaliczki == podane_zaliczki
    )
    if zgodne:
        return
    odmow_gdy_otwarta(conn, szkic.id, szkic.numer)
    raise FakturyError(
        f"Szkic {szkic.numer} (id={szkic.id}) był już wysyłany do KSeF, a nowe wystawienie "
        "ma inną operację (inna korygowana faktura, typ korekty, zastępowana faktura albo zaliczki). "
        "Nic nie wysłano i nie zarezerwowano nowego numeru.\n"
        f"CO ZROBIĆ: (1) ponowić tę samą operację: `python -m eliczydlo faktury ponow-wysylke --id {szkic.id}` "
        "wyśle zapisaną treść bez zmian; (2) zamknąć szkic jako odrzucony: "
        f"`python -m eliczydlo faktury zamknij-szkic --id {szkic.id} --uzasadnienie \"...\" --potwierdzam`, "
        "potem wystawić nową operację.",
        kod="faktury.szkic_po_probie_inna_operacja",
    )


def _sprawdz_szkic_innego_nabywcy(
    conn: sqlite3.Connection,
    szkic: numeracja.SzkicFaktury | None,
    *,
    nabywca: Podmiot,
    koryguje_fakture_id: int | None,
) -> None:
    """Szkic bez próby wysyłki, z zapisaną sprzedażą, nie przyjmuje po cichu innego nabywcy ani innej korygowanej faktury.
    Wystawienie wzięłoby ten wiersz i nadpisało jego nabywcę, kwoty i XML danymi drugiej sprzedaży, a poprzednia
    sprzedaż przepadłaby bez śladu. Odmowa stoi przed rezerwacją numeru i przed wysyłką. Ten sam nabywca, który
    poprawia kwoty, przechodzi jak dotąd. Szkic po próbie wysyłki ma osobną kontrolę (`_sprawdz_wejscie_wobec_szkicu_po_probie`)."""
    if szkic is None or ma_probe(conn, szkic.id):
        return
    zapisane = conn.execute(
        "SELECT nabywca_nazwa, brutto, waluta, koryguje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (szkic.id,)
    ).fetchone()
    if zapisane is None or zapisane[0] is None:
        return
    _, nazwa, klucz_zapisanego = _nabywca_zapisanej(conn, szkic.id)
    klucz_nowego = klucz_nabywcy(nabywca.kod_kraju, nabywca.rodzaj_id, nabywca.nip, nabywca.nazwa)
    if klucz_zapisanego == klucz_nowego and zapisane[3] == koryguje_fakture_id:
        return
    if klucz_zapisanego == klucz_nowego and zapisane[3] is not None:
        korygowana = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zapisane[3],)).fetchone()[0]
        raise FakturyError(
            f"Szkic {szkic.numer} (id={szkic.id}) jest korektą faktury {korygowana}, a nowe wystawienie koryguje inną "
            "fakturę. Nic nie zapisano. "
            f"CO ZROBIĆ: dokończ tamtą korektę poleceniem `python -m eliczydlo faktury koryguj --faktura {korygowana} ...` "
            "z tymi samymi danymi, albo zamknij szkic: "
            f"`python -m eliczydlo faktury zamknij-szkic --id {szkic.id} --uzasadnienie \"...\" --potwierdzam`, "
            "a potem wystaw nową korektę.",
            kod="faktury.szkic_innego_nabywcy",
        )
    raise FakturyError(
        f"Szkic {szkic.numer} (id={szkic.id}) ma zapisaną sprzedaż dla nabywcy {nazwa} na {zapisane[1]} {zapisane[2]}, "
        "a nowe wystawienie dotyczy innej sprzedaży. Nic nie zapisano. "
        "CO ZROBIĆ: dokończ tamtą sprzedaż, czyli wystaw ją jeszcze raz dla tego samego nabywcy, albo zamknij szkic: "
        f"`python -m eliczydlo faktury zamknij-szkic --id {szkic.id} --uzasadnienie \"...\" --potwierdzam`, "
        "a potem wystaw nową fakturę.",
        kod="faktury.szkic_innego_nabywcy",
    )


def _sprawdz_szkic_nie_nalezy_do_planu(conn: sqlite3.Connection, rok: int, seria: numeracja.Seria) -> None:
    """Szkic przypisany do planu w `wystawiana` należy do tego planu. Inne wystawienie podjęłoby go
    z nową treścią (`wystaw` wznawia pierwszy niedokończony szkic roku i serii), a KSeF dostałby tę
    fakturę pod numerem planu, którego treść już nie pasuje. Odmowa stoi przed każdym zapisem;
    drogą naprawczą jest wznowienie planu."""
    szkic = numeracja.niedokonczony_szkic(conn, rok, seria)
    if szkic is None:
        return
    plan = conn.execute(
        "SELECT id FROM plan_faktury WHERE faktura_id = ? AND status = 'wystawiana'", (szkic.id,)
    ).fetchone()
    if plan is None:
        return
    raise FakturyError(
        f"Szkic {szkic.numer} należy do planu nr {plan[0]}, który jest w wystawianiu. "
        "Inne wystawienie przejęłoby ten szkic i zmieniło jego treść, a KSeF dostałby ją pod numerem planu. "
        f"Wznów plan: `faktury plan wznow --id {plan[0]}` (pyta KSeF, nie wysyła ponownie).",
        kod="faktury.szkic_planu",
    )


@dataclass(frozen=True)
class _WynikWysylkiSzkicu:
    """Co po wysyłce szkicu zostaje dla wołającego: status, numer KSeF, UPO i ostrzeżenia sesji."""

    status: str
    nr_ksef: str | None
    sciezka_upo: Path | None
    ostrzezenie_pliku_upo: str | None
    ostrzezenia_bezpieczenstwa: list[str]


def _wyslij_szkic(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    szkic: numeracja.SzkicFaktury,
    xml_bytes: bytes,
    srodowisko: str,
    http: httpx.Client | None,
    wskazowka_po_bledzie_logowania: str,
    ponowienie: bool = False,
) -> _WynikWysylkiSzkicu:
    """Wysyła GOTOWE bajty XML szkicu do KSeF i zapisuje wynik. Wspólna droga `wystaw` i `ponow_wysylke_zapisanej`,
    więc obie zostawiają ten sam ślad: zamiar, odmowę, przyjęcie, UPO i wpis dziennika.

    Kolejność jest wiążąca. Logowanie stoi przed zapisem zamiaru: gdy KSeF nie działa albo certyfikat jest zły,
    nic nie wyszło, więc faktura nie czeka na rozstrzygnięcie. Zamiar zatwierdza się przed żądaniem HTTP, bo
    wysyłki nie da się cofnąć. `ponowienie` dopisuje do dziennika ślad, że poszła zapisana treść bez formularza."""
    # Zamiar wysyłki trwa tylko wtedy, gdy zatwierdza go zewnętrzna transakcja, a nie savepoint. Wewnątrz cudzej
    # transakcji zabity proces cofnąłby ślad wysłania, więc odmowa idzie przed pierwszym żądaniem HTTP.
    if transakcja_aktywna(conn):
        raise KsefError(
            f"Faktury {szkic.numer} nie wysłano do KSeF: wysyłka działa poza blokiem transakcji, bo jej ślad musi "
            "zostać zatwierdzony razem z wysyłką. CO ZROBIĆ: wywołaj wystawienie poza `transakcja(conn)`.",
            kod="ksef.wysylka_w_transakcji",
        )
    # Logowanie stoi przed zapisem zamiaru, tak jak w dosyłce: gdy KSeF nie działa albo certyfikat jest zły,
    # nic nie wyszło, więc faktura nie czeka na rozstrzygnięcie.
    try:
        sesja = ksef_auth.uwierzytelnij(cfg, srodowisko=srodowisko, client=http, conn=conn)
    except httpx.HTTPError as blad_logowania:
        # Osobny błąd od zerwania w trakcie wysyłki: tam nie wiadomo, czy faktura doszła, a tu na pewno nie wyszła.
        raise KsefError(
            f"Nie udało się zalogować do KSeF ({nazwa_bledu(blad_logowania)}). Faktura {szkic.numer} nie została "
            f"wysłana i czeka jako szkic. {wskazowka_po_bledzie_logowania}",
            kod="ksef.logowanie_bez_lacza",
        ) from blad_logowania

    # Zamiar wysyłki zatwierdzamy PRZED żądaniem HTTP, w osobnej krótkiej
    # transakcji. Wysyłki do KSeF nie da się wycofać, więc program musi
    # umieć odróżnić „nie wysłano" od „wysłano i nie wiadomo, co się
    # stało". Bez tego wiersza proces zabity w trakcie żądania zostawiałby
    # stan nieodróżnialny od faktury, która nigdy nie ruszyła — a wtedy
    # wznowienie wysyłałoby ją drugi raz.
    #
    # `odmow_gdy_otwarta` wołane przez wołającego sprawdziło, że otwartej próby nie ma, ale
    # od tamtego sprawdzenia minęła budowa XML i walidacja XSD — drugi
    # pisarz (GUI, zadanie Harmonogramu) mógł w tym oknie przejść to samo
    # sprawdzenie. Dlatego zapis idzie przez `otworz_probe`: kolizję
    # wyłapuje indeks w bazie (migracja 0025), a nie sprawdzenie w kodzie.
    # Próba i `ksef_session_ref` zapisują się w funkcji zwrotnej, tuż przed POST-em faktury. Wcześniejszy błąd
    # (logowanie, otwarcie sesji) nie zostawia więc otwartej próby, a próba, która istnieje, zna już numer sesji.
    proba_id: int | None = None

    def przed_wyslaniem(session_ref: str) -> None:
        nonlocal proba_id
        with transakcja(conn):
            _wymagaj_szkicu(conn, szkic, xml_bytes, ponowienie=ponowienie)
            proba_id = otworz_probe(conn, szkic.id, szkic.numer, srodowisko)
            conn.execute(
                "UPDATE faktura_sprzedazy SET ksef_session_ref = ? WHERE id = ?", (session_ref, szkic.id)
            )

    try:
        base_url = cfg.ksef_base_url(srodowisko)
        wynik_wysylki = ksef_wyslij.wyslij_fakture(
            base_url, sesja, xml_bytes, client=http, conn=conn, przed_wyslaniem=przed_wyslaniem
        )
    except Exception as blad_wysylki:
        if proba_id is None:
            # Przed próbą nic nie poszło do KSeF: stan faktury się nie zmienił, więc nie ma czego zapisywać.
            if isinstance(blad_wysylki, httpx.HTTPError):
                raise KsefError(
                    f"Nie udało się wysłać faktury {szkic.numer} do KSeF ({nazwa_bledu(blad_wysylki)}). Faktura "
                    "na pewno nie wyszła i czeka jako szkic.",
                    kod="ksef.wyslij",
                ) from blad_wysylki
            raise
        # Wyjątek z warstwy HTTP nie rozstrzyga, czy żądanie doszło do
        # KSeF: timeout i zerwane połączenie wyglądają tak samo po stronie
        # klienta niezależnie od tego, co zdołał zrobić serwer. Próba
        # zostaje więc OTWARTA — zamknie ją dopiero sprawdzenie stanu po
        # stronie KSeF. Zapisujemy tylko treść błędu, do diagnozy.
        with transakcja(conn):
            conn.execute(
                "UPDATE proba_wysylki_ksef SET szczegoly = ? WHERE id = ?",
                (f"{nazwa_bledu(blad_wysylki)}: {blad_wysylki}", proba_id),
            )
        raise

    if proba_id is None:
        # Wysyłka wróciła bez wywołania `przed_wyslaniem`: nie wiadomo, czy i z jaką próbą poszła, więc
        # wynik nie zapisuje się do faktury.
        raise KsefError(
            f"Wysyłka faktury {szkic.numer} wróciła bez zapisu próby wysyłki. Wynik nie został zapisany.",
            kod="ksef.wyslij",
        )

    if wynik_wysylki.odrzucona:
        # Twarde „nie" od KSeF. Zapis odmowy i zamknięcie próby idą w
        # JEDNEJ transakcji, przed wyjątkiem — inaczej faktura zostałaby
        # ze statusem nie do odróżnienia od czekającej, a przy następnym
        # wystawieniu `odmow_gdy_otwarta` zablokowałby całą numerację.
        with transakcja(conn):
            conn.execute(
                """
                UPDATE faktura_sprzedazy SET
                    status = 'odrzucona', powod_odrzucenia = ?,
                    ksef_session_ref = ?,
                    zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE id = ?
                """,
                (wynik_wysylki.powod_odrzucenia, wynik_wysylki.session_ref, szkic.id),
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
                    "faktura_id": szkic.id,
                    "numer": szkic.numer,
                    "powod": wynik_wysylki.powod_odrzucenia,
                },
            )
        raise FakturaOdrzuconaError.z_odmowy(
            faktura_id=szkic.id, numer=szkic.numer, powod=wynik_wysylki.powod_odrzucenia
        )

    status_koncowy = "przyjeta" if wynik_wysylki.przyjeta else "wyslana"
    katalog_xml = cfg.sciezka("biezace") / str(szkic.rok) / "sprzedaz"
    sciezka_upo: Path | None = None
    if wynik_wysylki.upo_xml is not None:
        sciezka_upo = katalog_xml / f"{szkic.numer.replace('/', '_')}-UPO.xml"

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
                szkic.id,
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
            encja_id=szkic.id,
            nr_ksef=wynik_wysylki.nr_ksef,
        )
        dane_po_wysylki = {
            "faktura_id": szkic.id,
            "numer": szkic.numer,
            "nr_ksef": wynik_wysylki.nr_ksef,
            "session_ref": wynik_wysylki.session_ref,
            "status": status_koncowy,
        }
        if ponowienie:
            dane_po_wysylki["ponowiono_zapisana_tresc"] = True
        if sciezka_upo is not None and wynik_wysylki.upo_xml is not None:
            zapisz_wpis_z_plikiem(
                conn,
                operacja="faktura_wyslana_ksef",
                encja="faktura_sprzedazy",
                sciezka=sciezka_upo,
                bajty=wynik_wysylki.upo_xml,
                dane_po=dane_po_wysylki,
            )
        else:
            dziennik.zapisz(
                conn,
                operacja="faktura_wyslana_ksef",
                encja="faktura_sprzedazy",
                dane_po=dane_po_wysylki,
            )

    return _WynikWysylkiSzkicu(
        status=status_koncowy,
        nr_ksef=wynik_wysylki.nr_ksef,
        sciezka_upo=None if zapis.blad is not None else sciezka_upo,
        ostrzezenie_pliku_upo=None if zapis.blad is None else str(zapis.blad),
        ostrzezenia_bezpieczenstwa=list(sesja.ostrzezenia_bezpieczenstwa),
    )


def wystaw(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zbuduj_dane: Callable[[str], DaneFaktury],
    *,
    rok: int,
    nabywca_nip: str,
    tryb: TrybWystawienia = "online",
    offline_przypadek: OfflinePrzypadek | None = None,
    srodowisko: str | None = None,
    potwierdzono_9a: bool = False,
    potwierdzono_przesuniecie_progu_oss: bool = False,
    zastepuje_fakture_id: int | None = None,
    potwierdzono_zmiane_daty: bool = False,
    seria: numeracja.Seria = "FV",
    koryguje_fakture_id: int | None = None,
    typ_korekty: int | None = None,
    zaliczki_ids: tuple[int, ...] = (),
    zbycie_srodka_trwalego: bool = False,
    gtu: frozenset[str] = frozenset(),
    tp: bool = False,
    http: httpx.Client | None = None,
) -> WynikWystawienia:
    """Wystawia (i w trybie online — wysyła) fakturę sprzedaży.

    `nabywca_nip` MUSI być przekazany jawnie i PRZED zbudowaniem
    `DaneFaktury`, żeby `core.stop_9a.sprawdz` mógł zablokować operację
    ZANIM numer zostanie zarezerwowany (patrz uzasadnienie w docstringu
    modułu, punkt 1).

    `zbuduj_dane(numer)` jest wywoływane PO zarezerwowaniu/wznowieniu
    numeru, żeby `DaneFaktury.numer` (pole `P_2` w FA(3)) zawsze zgadzało
    się z numerem faktycznie przypisanym w bazie — wołający nie może
    "zgadnąć" numeru z wyprzedzeniem, bo przy wznowieniu przerwanego
    szkicu numer nie jest znany z góry (to właśnie numer szkicu do
    wznowienia, nie nowy). Zwrócone `DaneFaktury.nabywca.nip` MUSI
    zgadzać się z `nabywca_nip` — niezgodność jest błędem budowniczego
    faktury, nie stanem bazy.

    `zastepuje_fakture_id` wskazuje fakturę ODRZUCONĄ przez KSeF, w
    miejsce której powstaje ta. Odrzucona faktura nie istnieje w
    KSeF, ale jej numer został zużyty i nie wraca do puli (migracja
    0004), więc zastępcza dostaje kolejny numer i wskazanie na tamtą.
    Bez tego wskazania w numeracji zostaje dziura, której po latach nikt
    nie wytłumaczy.

    `seria="FK"` wystawia fakturę KORYGUJĄCĄ (migracja 0041): numer z
    osobnej serii `FK/{rok}/{nr}`, wskazanie `koryguje_fakture_id` i
    `typ_korekty` zapisane przy szkicu i przy budowie treści, a
    `zbuduj_dane` ma zwrócić `DaneFaktury` z `korekta`. Sprawdzenie, CZY
    daną fakturę wolno skorygować (status, numer KSeF, otwarty miesiąc),
    należy do wołającego — `uslugi.faktury.koryguj_i_zaksieguj` — i
    biegnie przed tym wywołaniem, czyli przed rezerwacją numeru.

    `offline_przypadek` deklaruje DLACZEGO faktura idzie poza KSeF.
    Bez niego tryb offline to offline24 (art. 106nda ust. 1-2 ustawy
    o VAT, t.j. Dz.U. 2026 poz. 1263): legalny w każdym roku, z
    obowiązkiem dosyłki niepóźniej niż w następnym dniu roboczym po
    dniu wystawienia — termin liczy
    `ksef.dosylka.termin_dosylki_offline24` dla skrzynki pracy.
    Z przypadkiem ('awaria', 'niedostepnosc', 'komunikat') wystawienie
    oznacza stan awarii albo niedostępności KSeF o różnej dosyłce
    (art. 106ne, 106nf, 106ng, 106nh, 106nha ustawy o VAT), przy czym
    'komunikat' dosyłki nie ma wcale, więc faktura tak oznaczona nie
    wraca na listę `ksef dosylka`. Przypadek zapisuje się w kolumnie
    `faktura_sprzedazy.offline_przypadek` (migracja 0052) i w dzienniku
    zdarzeń razem z fakturą. Odmawia przy trybie online i przy
    nieznanym przypadku — sprawdzenie biegnie przed rezerwacją numeru
    (reguła twarda 8)."""
    if (seria == "FK") != (koryguje_fakture_id is not None):
        raise FakturyError(
            "Faktura serii FK musi wskazywać fakturę korygowaną, a faktura "
            "serii FV nie może jej wskazywać.", kod="faktury.wystaw_faktury")
    _sprawdz_szkic_nie_nalezy_do_planu(conn, rok, seria)
    _sprawdz_wejscie_wobec_szkicu_po_probie(
        conn,
        rok=rok,
        seria=seria,
        koryguje_fakture_id=koryguje_fakture_id,
        typ_korekty=typ_korekty,
        zastepuje_fakture_id=zastepuje_fakture_id,
        zaliczki_ids=zaliczki_ids,
    )
    sprawdz_przed_numerem(
        cfg,
        conn,
        rok=rok,
        seria=seria,
        nabywca_nip=nabywca_nip,
        potwierdzono_9a=potwierdzono_9a,
        tryb=tryb,
        srodowisko=srodowisko,
    )
    rachunek_iban, rachunek_bank, rachunek_waluta = _rachunek_wlasny_domyslny(conn)

    # Walidacja przypadku PRZED rezerwacją numeru (reguła twarda 8):
    # oba warunki są znane bez numeru i bez budowy XML, więc złe użycie
    # kończy się komunikatem, a nie osieroconym szkicem z zajętym
    # numerem. Offline24 bez przypadku jest legalny (art. 106nda
    # ust. 1-2 ustawy o VAT) — odmowa dotyczy tylko JAWNYCH błędów
    # użycia, nie samego trybu offline.
    if offline_przypadek is not None:
        if tryb != "offline":
            raise FakturyError(
                "Deklaracja przypadku (--awaria) dotyczy wyłącznie trybu "
                "offline: przy trybie online faktura idzie do KSeF od razu "
                f"i nie ma czego deklarować. Podano: --awaria "
                f"{offline_przypadek} przy --tryb {tryb}.", kod="faktury.wystaw_faktury")
        if offline_przypadek not in PRZYPADKI_OFFLINE:
            raise FakturyError(
                "Przypadek trybu offline musi być jednym z: awaria "
                "(art. 106ne ust. 1 i art. 106nf ustawy o VAT), "
                "niedostepnosc (art. 106nh), komunikat (art. 106ne ust. 3 "
                "i art. 106ng) — każdy ma inną dosyłkę, więc program nie "
                f"zgaduje. Podano: {offline_przypadek!r}.", kod="faktury.wystaw_faktury")

    # Zgodność serii z treścią i poprawność XML sprawdza się PRZED rezerwacją
    # numeru (reguła twarda 8). `zbuduj_dane` to czysta funkcja danych formularza,
    # więc próbna budowa z numerem o właściwym kształcie nic nie zapisuje.
    # Numer z bazy nadal ustala rezerwacja, a właściwa treść powstaje niżej.
    sprawdz_zaliczki_do_rozliczenia(conn, seria, zaliczki_ids, nabywca_nip=nabywca_nip)
    probe = zbuduj_dane(f"{seria}/{rok}/0")
    # Art. 106i ust. 7 przy wystawianiu, przed rezerwacją numeru (nie przy odtwarzaniu z XML).
    probe.sprawdz_wyprzedzenie_wystawienia()
    # Konto w innej walucie niż faktura (np. EUR przy fakturze PLN) wypisałoby obcy IBAN. Konto bez waluty i konto PLN
    # nie blokują: konto PLN przy fakturze walutowej to dawne zachowanie, a brak waluty to dane, których program nie zgaduje.
    if rachunek_waluta is not None and rachunek_waluta != "PLN" and rachunek_waluta != probe.waluta:
        raise FakturyError(
            f"Domyślny rachunek firmy jest w walucie {rachunek_waluta}, a faktura w {probe.waluta}. Nic nie zapisano. "
            "CO ZROBIĆ: ustaw jako domyślny rachunek w walucie "
            f"{probe.waluta} poleceniem `bank rachunek ustaw-domyslny --id N` albo na ekranie „Kartoteki — Rachunki "
            "bankowe”, potem wystaw fakturę ponownie.",
            kod="faktury.rachunek_w_innej_walucie",
        )
    # Wznowienie przerwanego szkicu bez flagi bierze jego zapisane wskazanie (`zastepowana_wystawienia`).
    # Musi biec po `probe`, bo porównuje nabywcę nowej treści z nabywcą odrzuconej faktury.
    szkic_przed_numerem = numeracja.niedokonczony_szkic(conn, rok, seria)
    zastepuje_fakture_id = zastepowana_wystawienia(conn, rok, seria, zastepuje_fakture_id, probe.nabywca)
    if zastepuje_fakture_id is not None:
        _sprawdz_zastepowana(
            conn, zastepuje_fakture_id, seria,
            wznawiany_id=None if szkic_przed_numerem is None else szkic_przed_numerem.id,
        )
    _sprawdz_szkic_innego_nabywcy(
        conn, szkic_przed_numerem, nabywca=probe.nabywca, koryguje_fakture_id=koryguje_fakture_id
    )
    if seria == "ROZ":
        sprawdz_tozsamosc_zaliczek(
            conn, zaliczki_ids,
            rodzaj_id=probe.nabywca.rodzaj_id, kod_kraju=probe.nabywca.kod_kraju, waluta=probe.waluta,
        )
    _sprawdz_zgodnosc_serii(probe, seria, typ_korekty)
    sprawdz_rok_serii(probe, rok)
    _sprawdz_budowlana_nabywca(probe)
    if zastepuje_fakture_id is not None:
        sprawdz_date_zastepczej(
            conn, zastepuje_fakture_id, probe.data_sprzedazy, seria,
            potwierdzono_zmiane_daty=potwierdzono_zmiane_daty,
        )
    metoda_kasowa = _sprawdz_metode_kasowa_faktury(
        conn, probe, od_dzialalnosci=lambda: cfg.data_rozpoczecia
    )
    if metoda_kasowa and seria in ("ZAL", "ROZ"):
        raise FakturyError(
            "Faktury nie wystawiono. Faktura zaliczkowa albo rozliczeniowa na metodzie kasowej nie jest "
            "jeszcze rozliczana (obowiązek przy zaliczce idzie z zapłaty, art. 19a ust. 8).",
            kod="faktury.metoda_kasowa_zaliczka",
        )
    probe = replace(probe, metoda_kasowa=metoda_kasowa)
    _sprawdz_sprzedaz_poza_zawieszeniem(conn, seria, probe.data_sprzedazy, zbycie_srodka_trwalego)
    oss_sprzedaz.sprawdz_sprzedaz(conn, probe, potwierdzono_przesuniecie=potwierdzono_przesuniecie_progu_oss)
    WalidatorXSD(cfg.sciezka("xsd") / "schemat_FA(3)_v1-0E.xsd").waliduj_lub_wyjatek(
        buduj_fa3(probe)
    )

    with transakcja(conn):
        szkic = numeracja.niedokonczony_szkic(conn, rok, seria)
        if szkic is None:
            szkic = numeracja.zarezerwuj_numer(
                conn,
                rok,
                seria,
                koryguje_fakture_id=koryguje_fakture_id,
                typ_korekty=typ_korekty,
            )

        # Wznawiamy szkic, który mógł już wyjść do KSeF. Sprawdzenie musi
        # być tutaj, przed jakąkolwiek pracą — jeżeli poprzednia próba nie
        # ma wyniku, jedyne bezpieczne wyjście to odmówić.
        odmow_gdy_otwarta(conn, szkic.id, szkic.numer)

        if potwierdzono_9a:
            dziennik.zapisz(
                conn,
                operacja="faktura_potwierdzenie_9a",
                encja="faktura_sprzedazy",
                dane_po={"faktura_id": szkic.id, "nabywca_nip": nabywca_nip},
            )
        if potwierdzono_przesuniecie_progu_oss:
            dziennik.zapisz(
                conn,
                operacja="faktura_potwierdzenie_prog_oss",
                encja="faktura_sprzedazy",
                dane_po={"faktura_id": szkic.id, "nabywca_nip": nabywca_nip},
            )

    dane = replace(zbuduj_dane(szkic.numer), metoda_kasowa=metoda_kasowa)
    if dane.numer != szkic.numer:
        raise FakturyError(
            f"Numer w DaneFaktury ({dane.numer!r}) nie zgadza się z numerem "
            f"zarezerwowanego/wznawianego szkicu ({szkic.numer!r}).", kod="faktury.wystaw_faktury")
    if dane.nabywca.nip != nabywca_nip:
        raise FakturyError(
            f"NIP nabywcy w DaneFaktury ({dane.nabywca.nip!r}) nie zgadza się z "
            f"nabywca_nip przekazanym do sprawdzenia art. 9a ({nabywca_nip!r}).", kod="faktury.wystaw_faktury")

    # `dane` z `zbuduj_dane(numer)` NIE niesie rachunku bankowego —
    # wołający (CLI/GUI) nie ma go skąd wziąć, bo `wystaw` dopiero co
    # go rozstrzygnął wyżej.
    # Bez tego doklejenia XML wysłany do KSeF nie miałby
    # rachunku — dokładnie ta niespójność, którą miało usunąć.
    #
    # DRUGIE, POZORNIE zduplikowane doklejenie stoi w
    # `uslugi.faktury.wystaw_i_zaksieguj` (przed `wizualizacja.generuj_pdf`)
    # — i OBA są niezbędne, nie duplikat do wywalenia: ten tutaj woła
    # `zbuduj_dane` PIERWSZY raz, budując `DaneFaktury`, z których liczy się
    # XML; `wystaw_i_zaksieguj` woła `zbuduj_dane` DRUGI raz (osobna
    # instancja), a ten callback wołającego nie ma jak poznać rachunku
    # rozwiązanego tutaj, bo nie dostaje `wynik`. Zmierzone mutacją: wyłączenie
    # DRUGIEGO doklejenia czerwieni `test_wystaw_i_zaksieguj_przenosi_rachunek_do_pdf_nie_tylko_do_wystaw`
    # (`tests/test_integracja_faktury_kpir.py`) bez ruszania żadnego testu w tym pliku.
    dane = replace(dane, rachunek_iban=rachunek_iban, rachunek_bank=rachunek_bank)

    #: NIE `print` tutaj — funkcja domenowa nie ma odbiorcy na
    # stdout (GUI nigdy go nie widzi), a ostrzeżenia z wykazu już
    # jedzie do wołającego jako pole wyniku (`WynikWystawienia
    # .ostrzezenia_bialej_listy` niżej) — CLI je stamtąd wypisuje
    # (`__main__.py::_polecenie_faktury_wystaw`), GUI stamtąd może.
    # Wypisanie TU byłoby drugim, cichszym kanałem tej samej informacji,
    # widocznym wyłącznie temu, kto akurat patrzy w terminal.
    # Wykaz VAT zna tylko NIP. Numer VAT UE albo identyfikator nabywcy spoza UE nie
    # jest NIP-em, więc nie idzie do wykazu jako NIP.
    if dane.nabywca.rodzaj_id == "nip":
        weryfikacja = bialalista.sprawdz(
            dane.nabywca.nip, na_dzien=dane.data_wystawienia, client=http
        )
        biala_lista_stan = {
            "znaleziony": weryfikacja.znaleziony,
            "status_vat": weryfikacja.status_vat,
            "blad": weryfikacja.blad,
        }
        ostrzezenia_bialej = weryfikacja.ostrzezenia
    else:
        biala_lista_stan = {"nie_dotyczy": "nabywca bez NIP, wykaz VAT nie zna jego numeru"}
        ostrzezenia_bialej = []

    # Wznowiony szkic po próbie bez wyniku niesie czas `DataWytworzeniaFa` z zapisanego XML próby. Bez tego ta
    # sama treść zbudowana ponownie miałaby inny skrót i odmowa dotknęłaby też zgodnego wznowienia.
    xml_bytes = buduj_fa3(dane, data_wytworzenia_z_proby(conn, szkic.id))
    xsd_sciezka = cfg.sciezka("xsd") / "schemat_FA(3)_v1-0E.xsd"
    WalidatorXSD(xsd_sciezka).waliduj_lub_wyjatek(xml_bytes)

    katalog_xml = cfg.sciezka("biezace") / str(rok) / "sprzedaz"
    katalog_xml.mkdir(parents=True, exist_ok=True)
    sciezka_xml = katalog_xml / f"{szkic.numer.replace('/', '_')}.xml"
    # Plik powstaje dopiero po zatwierdzeniu wiersza, który trzyma jego
    # ścieżkę — inaczej wycofanie zostawiałoby na dysku XML faktury, o
    # której baza nic nie wie.
    with transakcja(conn):
        # Od wzięcia szkicu minęła budowa XML i pytanie do wykazu VAT: drugie wystawienie mogło go w tym
        # czasie wysłać. Bez tego sprawdzenia dane tej faktury zastąpiłyby dane faktury, która jest w KSeF.
        _wymagaj_szkicu(conn, szkic)
        odmow_gdy_otwarta(conn, szkic.id, szkic.numer)
        # Przed zapisem dokumentu i pliku: wpis dziennika `faktura_zbudowana` wciąż opisuje treść wysłaną w próbie.
        odmow_gdy_inna_tresc(
            conn,
            szkic.id,
            szkic.numer,
            xml_bytes,
            polecenie_zastepcze=POLECENIE_ZASTEPCZEJ[seria].format(numer=szkic.numer),
        )
        conn.execute(
            """
            UPDATE faktura_sprzedazy SET
                data_wystawienia = ?, data_sprzedazy = ?, sprzedawca_nip = ?,
                nabywca_nip = ?, nabywca_nazwa = ?, nabywca_adres = ?, tryb_vat = ?,
                netto = ?, vat = ?, brutto = ?, netto_przychodu = ?, sciezka_xml = ?,
                waluta = ?, netto_pln_kpir = ?,
                kurs_nbp = ?, tabela_nbp = ?, data_publikacji_kursu = ?,
                kurs_pit_nbp = ?, tabela_pit_nbp = ?, data_publikacji_pit_kursu = ?,
                nabywca_kod_kraju = ?, nabywca_rodzaj_id = ?,
                weryfikacja_bialej_listy = ?, tryb_wystawienia = ?,
                potwierdzono_9a = ?, usluga_budowlana = ?, usluga_art19a_5pkt4 = ?, usluga_okresowa = ?, potwierdzenie_wywozu = ?,
                okres_od = ?, okres_do = ?, usluga_art19a_ust3_4 = ?,
                vat_ue_posrednik = ?,
                faktura_do_paragonu = ?,
                zastepuje_fakture_id = ?,
                rachunek_bankowy_iban = ?, rachunek_bankowy_bank = ?,
                koryguje_fakture_id = ?, typ_korekty = ?,
                offline_przypadek = ?,
                miejsce_wystawienia = ?, termin_platnosci = ?, nabywca_rozlicza_podatek = ?,
                vat_ue_ostatni = ?, zwolnienie_sme_kraj = ?,
                gtu = ?, tp = ?,
                zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?
            """,
            (
                dane.data_wystawienia.isoformat(),
                dane.data_sprzedazy.isoformat(),
                dane.sprzedawca.nip,
                dane.nabywca.nip,
                dane.nabywca.nazwa,
                f"{dane.nabywca.adres_l1}, {dane.nabywca.adres_l2}",
                dane.tryb_vat,
                str(dane.netto),
                str(dane.vat),
                str(dane.brutto),
                str(dane.netto_do_przychodu),
                str(sciezka_xml),
                dane.waluta,
                None if dane.netto_pln_kpir is None else str(dane.netto_pln_kpir),
                str(dane.kurs.kurs) if dane.kurs is not None else None,
                dane.kurs.tabela if dane.kurs is not None else None,
                dane.kurs.data_publikacji.isoformat() if dane.kurs is not None else None,
                str(dane.kurs_pit.kurs) if dane.kurs_pit is not None else None,
                dane.kurs_pit.tabela if dane.kurs_pit is not None else None,
                dane.kurs_pit.data_publikacji.isoformat() if dane.kurs_pit is not None else None,
                dane.nabywca.kod_kraju,
                dane.nabywca.rodzaj_id,
                json.dumps(biala_lista_stan, ensure_ascii=False),
                tryb,
                1 if potwierdzono_9a else 0,
                1 if dane.usluga_budowlana else 0,
                1 if dane.usluga_art19a_5pkt4 else 0,
                1 if dane.usluga_okresowa else 0,
                1 if dane.potwierdzenie_wywozu else 0,
                dane.okres_od.isoformat() if dane.okres_od is not None else None,
                dane.okres_do.isoformat() if dane.okres_do is not None else None,
                1 if dane.usluga_art19a_ust3_4 else 0,
                1 if dane.vat_ue_posrednik else 0,
                1 if dane.faktura_do_paragonu else 0,
                zastepuje_fakture_id,
                rachunek_iban,
                rachunek_bank,
                koryguje_fakture_id,
                typ_korekty,
                # NULL dla trybu online i dla offline24 ('przypadek'
                # deklarowany jawnie), wartość tylko dla przypadków
                # awaryjnych. Bezwarunkowy zapis idzie za wzorem pozostałych
                # kolumn: wznowiony szkic może zmienić tryb między próbami,
                # a kolumna ma opisywać TEN XML, nie pierwszą próbę.
                offline_przypadek,
                dane.miejsce_wystawienia,
                None if dane.termin_platnosci is None else dane.termin_platnosci.isoformat(),
                None
                if dane.nabywca_rozlicza_podatek is None
                else ('tak' if dane.nabywca_rozlicza_podatek else 'nie'),
                dane.vat_ue_ostatni,
                dane.zwolnienie_sme_kraj,
                ",".join(sorted(gtu)),
                1 if tp else 0,
                szkic.id,
            ),
        )
        # Powiązanie ROZ z zaliczkami (art. 106f ust. 3). DELETE+INSERT, bo wznowiony
        # szkic może rozliczać inne zaliczki niż za pierwszym razem.
        conn.execute("DELETE FROM rozliczenie_zaliczki WHERE rozliczenie_id = ?", (szkic.id,))
        for zaliczka_id in zaliczki_ids:
            conn.execute(
                "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)",
                (szkic.id, zaliczka_id),
            )
        # Pozycje faktury (tabela `pozycja_faktury_sprzedazy`, migracja 0004) —
        # źródło dla `rejestr_vat` (zadanie: rozbicie sprzedaży per
        # stawka VAT bez ponownego parsowania XML). DELETE+INSERT zamiast
        # UPDATE: idempotentne na wznowieniu przerwanego szkicu (ten sam
        # numer/faktura_id, treść mogła się zmienić między próbami) — to
        # WŁASNE dane robocze tej faktury, nie zaksięgowany zapis KPIR, więc
        # nadpisanie przed ostatecznym wysłaniem nie łamie zasady audytu z
        # (ta dotyczy zaksięgowanych wpisów KPIR/dziennika).
        # Rejestr dokumentów: własna faktura wchodzi tam w chwili,
        # gdy powstaje jej XML. DELETE+INSERT z tego samego powodu, co
        # przy pozycjach faktury — wznowienie przerwanego szkicu buduje
        # XML na nowo i ma on inne bajty, a to wciąż dane robocze przed
        # wysłaniem, nie zaksięgowany zapis. Wiersz z nadanym numerem
        # KSeF nie daje się skasować (`zapomnij_o_encji`).
        dokumenty_model.zapomnij_o_encji(
            conn,
            encja_typ="faktura_sprzedazy",
            encja_id=szkic.id,
            na_dzien=dane.data_wystawienia,
        )
        # Faktura zastępcza jest kolejną WERSJĄ dokumentu, nie osobnym
        # bytem — inaczej w rejestrze leżą obok siebie dwa dokumenty na
        # jedną sprzedaż i nic nie mówi, że jeden unieważnia drugi.
        poprzedni_dokument = None
        wersja_dokumentu = 1
        if zastepuje_fakture_id is not None:
            poprzedni = conn.execute(
                "SELECT id, wersja FROM dokument "
                "WHERE encja_typ = 'faktura_sprzedazy' AND encja_id = ?",
                (zastepuje_fakture_id,),
            ).fetchone()
            if poprzedni is not None:
                poprzedni_dokument = poprzedni[0]
                wersja_dokumentu = poprzedni[1] + 1

        dokumenty_model.zapisz_dokument(
            conn,
            rodzaj="faktura_sprzedazy",
            sciezka=str(sciezka_xml),
            zrodlo="wystawienie",
            numer_dokumentu=szkic.numer,
            kontrahent_nip=dane.nabywca.nip,
            data_dokumentu=dane.data_wystawienia.isoformat(),
            kwota_brutto=str(dane.brutto),
            hash_sha256=dokumenty_model.skrot(xml_bytes),
            rozmiar_bajtow=len(xml_bytes),
            wersja=wersja_dokumentu,
            poprzednia_wersja_id=poprzedni_dokument,
            encja_typ="faktura_sprzedazy",
            encja_id=szkic.id,
        )
        conn.execute("DELETE FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?", (szkic.id,))
        for lp, pozycja in enumerate(dane.pozycje, start=1):
            conn.execute(
                """
                INSERT INTO pozycja_faktury_sprzedazy (
                    faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
                    stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15, towar_zal15, stan_przed,
                    oss_rodzaj, oss_stawka_panstwa, oss_zrodlo_stawki
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    szkic.id,
                    lp,
                    pozycja.nazwa,
                    str(pozycja.ilosc),
                    pozycja.jm,
                    str(pozycja.cena_netto),
                    str(pozycja.wartosc_netto),
                    pozycja.stawka_vat,
                    str(pozycja.kwota_vat(dane.data_sprzedazy)),
                    str(pozycja.wartosc_brutto(dane.data_sprzedazy)),
                    1 if pozycja.zalacznik_15 else 0,
                    None if pozycja.towar_zal15 is None else (1 if pozycja.towar_zal15 else 0),
                    1 if pozycja.stan_przed else 0,
                    None if pozycja.oss is None else pozycja.oss.rodzaj,
                    None
                    if pozycja.oss is None or pozycja.oss.stawka_panstwa is None
                    else str(pozycja.oss.stawka_panstwa),
                    None if pozycja.oss is None else pozycja.oss.zrodlo,
                ),
            )
        zapisz_wpis_z_plikiem(
            conn,
            operacja="faktura_zbudowana",
            encja="faktura_sprzedazy",
            sciezka=sciezka_xml,
            bajty=xml_bytes,
            dane_po={"faktura_id": szkic.id, "numer": szkic.numer, "tryb": tryb},
        )

    if tryb == "offline":
        # Środowisko zapisane przy wystawieniu: dosyłka wyśle fakturę tylko tam.
        srodowisko_offline = srodowisko or cfg.ksef_srodowisko_domyslne
        with transakcja(conn):
            _wymagaj_szkicu(conn, szkic, xml_bytes)
            conn.execute(
                "UPDATE faktura_sprzedazy SET status = 'offline', srodowisko_offline = ? WHERE id = ?",
                (srodowisko_offline, szkic.id),
            )
            dziennik.zapisz(
                conn,
                operacja="faktura_offline",
                encja="faktura_sprzedazy",
                # Zapis decyzji o wystawieniu poza systemem: NULL/brak
                # przypadku to offline24 (dosyłka do następnego dnia
                # roboczego po wystawieniu, art. 106nda ust. 2 ustawy o
                # VAT), a wartość to zadeklarowany przypadek awaryjny —
                # kolumna `offline_przypadek` niesie to samo do bazy
                # (migracja 0052), dziennik zostawia ślad operacji.
                dane_po={
                    "faktura_id": szkic.id,
                    "numer": szkic.numer,
                    "offline_przypadek": offline_przypadek,
                },
            )
        return WynikWystawienia(
            faktura_id=szkic.id,
            numer=szkic.numer,
            status="offline",
            tryb_wystawienia="offline",
            nr_ksef=None,
            sciezka_xml=sciezka_xml,
            sciezka_upo=None,
            ostrzezenia_bialej_listy=ostrzezenia_bialej,
            rachunek_iban=rachunek_iban,
            rachunek_bank=rachunek_bank,
            ostrzezenia_vat_ue=list(dane.ostrzezenia_vat_ue),
            ostrzezenia_terminu=list(dane.ostrzezenia_terminu),
            metoda_kasowa=metoda_kasowa,
        )

    srodowisko = srodowisko or cfg.ksef_srodowisko_domyslne
    wynik = _wyslij_szkic(
        cfg,
        conn,
        szkic=szkic,
        xml_bytes=xml_bytes,
        srodowisko=srodowisko,
        http=http,
        wskazowka_po_bledzie_logowania="Ponów wystawienie albo wystaw ją w trybie offline.",
    )

    return WynikWystawienia(
        faktura_id=szkic.id,
        numer=szkic.numer,
        status=wynik.status,
        tryb_wystawienia="online",
        nr_ksef=wynik.nr_ksef,
        sciezka_xml=sciezka_xml,
        sciezka_upo=wynik.sciezka_upo,
        ostrzezenie_pliku_upo=wynik.ostrzezenie_pliku_upo,
        ostrzezenia_bialej_listy=ostrzezenia_bialej,
        rachunek_iban=rachunek_iban,
        rachunek_bank=rachunek_bank,
        ostrzezenia_bezpieczenstwa=wynik.ostrzezenia_bezpieczenstwa,
        ostrzezenia_vat_ue=list(dane.ostrzezenia_vat_ue),
        ostrzezenia_terminu=list(dane.ostrzezenia_terminu),
        metoda_kasowa=metoda_kasowa,
    )


@dataclass(frozen=True)
class WynikPonowienia:
    """Wynik `ponow_wysylke_zapisanej`: wysłano zapisaną treść, bez budowy XML i bez danych z formularza."""

    faktura_id: int
    numer: str
    status: str
    nr_ksef: str | None
    #: Środowisko, do którego poszła ponowiona wysyłka (z próby), żeby wynik je nazywał.
    srodowisko: str
    sciezka_xml: Path
    sciezka_upo: Path | None
    ostrzezenie_pliku_upo: str | None
    ostrzezenia_bezpieczenstwa: list[str] = field(default_factory=list)
    #: Plan cykliczny, który wciąż stoi w `wystawiana` na tej fakturze (wysyłka poszła poza przejściem planu).
    #: Plan domyka się wznowieniem (`faktury plan wznow`) bez wysyłki; inne wystawienie z planu go nie wystawi.
    plan_do_wznowienia: int | None = None


@dataclass(frozen=True)
class PodsumowaniePonowienia:
    """Co ponowienie wyśle: numer, środowisko pierwszej próby i data wystawienia (P_1) z zapisanej treści.
    Okno, strona i CLI czytają to samo przed potwierdzeniem, a `ostrzezenie_daty` mówi, gdy data nie jest dzisiejsza."""

    faktura_id: int
    numer: str
    srodowisko: str | None
    data_wystawienia: date | None
    ostrzezenie_daty: str | None
    #: Czy ponowienie wymaga formy zapłaty zaliczki (ZAL w księgach spółki). Wypełnia usługa `uslugi.faktury`.
    forma_zaplaty_wymagana: bool = False


def podsumowanie_ponowienia(conn: sqlite3.Connection, faktura_id: int, *, dzisiaj: date) -> PodsumowaniePonowienia:
    """Odczyt bez zapisu: numer, środowisko ostatniej próby i data wystawienia z wiersza faktury."""
    wiersz = conn.execute(
        "SELECT numer, data_wystawienia FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None:
        raise FakturyError(f"Nie ma faktury #{faktura_id}.", kod="faktury.wystaw_faktury")
    proba = conn.execute(
        "SELECT srodowisko FROM proba_wysylki_ksef WHERE faktura_id = ? ORDER BY id DESC LIMIT 1", (faktura_id,)
    ).fetchone()
    data = date.fromisoformat(str(wiersz[1])) if wiersz[1] else None
    ostrzezenie = None
    if data is not None and data != dzisiaj:
        ostrzezenie = (
            f"Ponowienie wyśle datę wystawienia {data.isoformat()} z pierwszej próby, a dziś jest "
            f"{dzisiaj.isoformat()}. Treść nie zmienia się: data idzie do KSeF tak, jak była w pierwszej próbie."
        )
    return PodsumowaniePonowienia(
        faktura_id=faktura_id,
        numer=str(wiersz[0]),
        srodowisko=None if proba is None else str(proba[0]),
        data_wystawienia=data,
        ostrzezenie_daty=ostrzezenie,
    )


# Serie zapisane w CHECK na `faktura_sprzedazy.seria` (migracja 0067): słownik zawęża napis z bazy do `Seria`.
_SERIE_W_BAZIE: dict[str, numeracja.Seria] = {"FV": "FV", "FK": "FK", "ZAL": "ZAL", "ROZ": "ROZ"}


def _seria_z_bazy(wartosc: str) -> numeracja.Seria:
    """Seria wiersza `faktura_sprzedazy` jako `Seria`. Inna wartość to odmowa, nie seria domyślna."""
    seria = _SERIE_W_BAZIE.get(wartosc)
    if seria is None:
        raise FakturyError(
            f"Faktura ma serię {wartosc!r}, której program nie zna, więc nie da się jej ponowić.",
            kod="faktury.ponow_seria_nieznana",
        )
    return seria


@dataclass(frozen=True)
class PrzygotowanePonowienie:
    """Szkic po próbie bez wyniku, sprawdzony i gotowy do wysyłki tą samą treścią. Dostaje go punkt kontroli
    (`sprawdz_przed_wysylka`) PRZED logowaniem do KSeF, żeby kontrole księgowe widziały to, co poszłoby do urzędu."""

    szkic: numeracja.SzkicFaktury
    seria: numeracja.Seria
    xml_bytes: bytes
    srodowisko: str


def ponow_wysylke_zapisanej(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    http: httpx.Client | None = None,
    sprawdz_przed_wysylka: Callable[[PrzygotowanePonowienie], None] | None = None,
) -> WynikPonowienia:
    """Wysyła do KSeF DOKŁADNIE tę treść, która była w ostatniej próbie szkicu bez wyniku, bez zmian.

    Bajty bierze z zapisanego XML, sprawdzonego skrótem z dziennika (`ksef.proba.zapisany_xml`), a nie z formularza,
    więc nic po stronie wołającego nie może zmienić treści. To jedyna droga, na której szkic z przerwaną próbą
    wychodzi z tą samą treścią, jeśli formularz nie odtwarza wszystkich pól (np. GTU i TP nie wracają przy wznowieniu).
    Księgowanie po przyjęciu domyka osobno `faktury dokoncz-ksiegowanie`, jak przy każdej przyjętej fakturze bez wpisu."""
    wiersz = conn.execute(
        "SELECT numer, status, rok, nr_w_roku, sciezka_xml, seria FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if wiersz is None:
        raise FakturyError(f"Nie ma faktury #{faktura_id}.", kod="faktury.wystaw_faktury")
    numer, status, rok, nr_w_roku, sciezka_xml, seria = wiersz[0], wiersz[1], wiersz[2], wiersz[3], wiersz[4], wiersz[5]
    if status != "robocza":
        raise FakturyError(
            f"Faktura {numer} ma status '{status}'. Ponowić wysyłkę można tylko szkic, który czeka na wysłanie "
            "po próbie bez wyniku.", kod="faktury.ponow_zly_stan")
    seria_szkicu = _seria_z_bazy(seria)
    proba = conn.execute(
        "SELECT srodowisko FROM proba_wysylki_ksef WHERE faktura_id = ? ORDER BY id DESC LIMIT 1",
        (faktura_id,),
    ).fetchone()
    if proba is None:
        raise FakturyError(
            f"Szkic {numer} nie był wysyłany do KSeF, więc nie ma czego ponawiać. Wystaw go zwykłym poleceniem "
            "`faktury wystaw`.", kod="faktury.ponow_bez_proby")
    odmow_gdy_otwarta(conn, faktura_id, numer)
    xml_bytes = zapisany_xml(conn, faktura_id)
    srodowisko = proba[0]
    szkic = numeracja.SzkicFaktury(id=faktura_id, numer=numer, rok=rok, nr_w_roku=nr_w_roku)
    # Kontrole księgowe przed wysyłką i logowaniem (usługa). Odmowa wyjątkiem, zanim cokolwiek wyjdzie do KSeF.
    if sprawdz_przed_wysylka is not None:
        sprawdz_przed_wysylka(PrzygotowanePonowienie(szkic=szkic, seria=seria_szkicu, xml_bytes=xml_bytes, srodowisko=srodowisko))
    wynik = _wyslij_szkic(
        cfg,
        conn,
        szkic=szkic,
        xml_bytes=xml_bytes,
        srodowisko=srodowisko,
        http=http,
        wskazowka_po_bledzie_logowania="Ponów polecenie, gdy połączenie wróci.",
        ponowienie=True,
    )

    plan = conn.execute(
        "SELECT id FROM plan_faktury WHERE faktura_id = ? AND status = 'wystawiana'", (faktura_id,)
    ).fetchone()
    return WynikPonowienia(
        faktura_id=faktura_id,
        numer=numer,
        status=wynik.status,
        nr_ksef=wynik.nr_ksef,
        srodowisko=srodowisko,
        sciezka_xml=Path(sciezka_xml),
        sciezka_upo=wynik.sciezka_upo,
        ostrzezenie_pliku_upo=wynik.ostrzezenie_pliku_upo,
        ostrzezenia_bezpieczenstwa=wynik.ostrzezenia_bezpieczenstwa,
        plan_do_wznowienia=None if plan is None else int(plan[0]),
    )
