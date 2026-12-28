"""Kompozycja `ksef dosylka` + uzupełnienie kolumny 3 KPIR + eksport,
brama do rozstrzygania nierozstrzygniętych prób wysyłki oraz deklaracja
przypadku trybu offline i daty zakończenia przyczyny po wystawieniu
(`zadeklaruj_przypadek_offline`, art. 106nha ustawy o VAT).

Po udanej dosyłce faktury wystawionej w trybie offline24,
uzupełnia kolumnę 3 (nr KSeF) odpowiadającego wpisu
KPIR przez `kpir.zamkniecie.uzupelnij_nr_ksef` — jedyny dozwolony
wyjątek od blokady zamkniętego miesiąca z użyty tu wprost, bez
budowania drugiego mechanizmu.

Ta sama kompozycja obowiązuje po rozstrzygnięciu przerwanej wysyłki na
„doszła": faktura dostaje numer KSeF dokładnie tak, jakby wysyłka się
udała, więc kolumna 3 KPIR musi zostać uzupełniona tą samą drogą — inaczej
faktura odzyskana po awarii miałaby w księdze pustą kolumnę 3, a nikt by
się o tym nie dowiedział."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from pathlib import Path

import httpx

from eliczydlo.bledy import POLECENIE_ZASTEPCZEJ, KsefError, NieprawidloweDaneError, nazwa_bledu

from eliczydlo.core import dziennik, podmiot
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst, ustaw
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.wystaw import PRZYPADKI_OFFLINE, polecenie_zamiast_zamknietego_szkicu
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.podatki.momenty import dzien_w_polsce
from eliczydlo.uslugi.zamkniecie_okresu import czy_miesiac_zamkniety
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import certyfikaty as ksef_certyfikaty
from eliczydlo.ksef import dosylka as ksef_dosylka
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef import zbiorcze as ksef_zbiorcze
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi.faktury import (
    OdswiezenieWizualizacji,
    nie_dokonczono_po_wysylce,
    odswiez_pdf_po_zatwierdzeniu,
)
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class UzupelnienieKolumny3:
    """Co się stało z kolumną 3 (nr KSeF) wpisu KPIR odpowiadającego
    fakturze, która właśnie dostała numer KSeF."""

    #: Id wpisu KPIR, którego kolumna 3 została (albo była już)
    #: uzupełniona; `None`, jeśli faktura nie miała nadanego numeru KSeF
    #: albo brak odpowiadającego wpisu KPIR.
    kpir_wpis_id: int | None = None
    #: `True` wyłącznie, gdy numer KSeF jest znany, a mimo to nie
    #: znaleziono wpisu KPIR ze `zrodlo_id` tej faktury.
    brak_wpisu_kpir: bool = False
    #: `True` wyłącznie w spółce (księgi handlowe), gdy numer KSeF jest znany,
    #: a faktura nie ma dekretu w księgach. Spółka nie prowadzi KPiR, więc
    #: `brak_wpisu_kpir` jej nie dotyczy i zostaje `False`.
    brak_dekretu: bool = False
    #: Wartość kolumny 3 SPRZED tego wywołania, jeśli była już
    #: uzupełniona wcześniej (wtedy `uzupelniono_teraz` jest `False`).
    kolumna_juz_wypelniona: str | None = None
    uzupelniono_teraz: bool = False
    eksport: list[Path] = field(default_factory=list)
    #: Błąd zapisu kolumny 3 jako tekst; `None`, gdy zapis się udał. Kolumna 3 zostaje wtedy pusta,
    #: więc następna dosyłka ją nadrobi (`_nadrob_kolumne3_przyjetych`).
    blad: str | None = None
    #: Błąd eksportu KPiR po zapisie kolumny 3, już zapisany w dzienniku. Kolumny 3 nie da się wtedy
    #: ponowić dosyłką, więc naprawia go `faktury dokoncz-ksiegowanie`.
    blad_eksportu: str | None = None


def zloz_wniosek_certyfikatu(
    cfg: Konfiguracja,
    srodowisko: str,
    typ: str,
    nazwa: str = "",
    *,
    numer_referencyjny: str | None = None,
    conn: sqlite3.Connection | None = None,
    client: httpx.Client | None = None,
) -> ksef_certyfikaty.WynikWniosku:
    """Wniosek o certyfikat KSeF (`ksef.certyfikaty.zloz_i_zapisz`): okno, strona przez kolejkę i CLI
    dostają ten sam wynik. Wniosek nie pisze dziennika zdarzeń: dowodem złożenia jest plik w sekretach
    i stan zadania kolejki, nie wpis."""
    return ksef_certyfikaty.zloz_i_zapisz(
        cfg,
        srodowisko,
        typ,
        nazwa,
        numer_referencyjny=numer_referencyjny,
        conn=conn,
        client=client,
    )


def opis_ksiegi_po_doszlej(kpir: UzupelnienieKolumny3) -> str:
    """Zdania o stanie księgi po rozstrzygnięciu „doszła”, wspólne dla okna i strony.

    Faktura jest w KSeF, ale bez wpisu w księdze sprawa wygląda na załatwioną, choć przychód
    i VAT nie są zapisane. CLI wypisuje to samo (`_wypisz_kolumne3`), więc okno i strona mają to
    samo. Zwraca pusty napis, gdy nie ma nic do powiedzenia."""
    if kpir.blad is not None:
        return f"UWAGA — kolumna 3 KPiR NIE uzupełniona: {kpir.blad}. Ponów dosyłkę, nadrobi ją."
    if kpir.blad_eksportu is not None:
        return kpir.blad_eksportu
    if kpir.brak_wpisu_kpir:
        return (
            "UWAGA — faktury NIE MA w KPiR ani w rejestrze VAT, a kolumna 3 NIE została "
            "uzupełniona. Księgowanie tej faktury nie zostało dokończone. Dopisz wpisy przyciskiem "
            "„Dokończ księgowanie” na ekranie faktur sprzedaży albo poleceniem "
            "`faktury dokoncz-ksiegowanie`. Dopiero wtedy sprawa jest załatwiona."
        )
    if kpir.brak_dekretu:
        return (
            "UWAGA — faktury NIE MA w księgach (brak dekretu i wpisu w rejestrze VAT). "
            "Księgowanie tej faktury nie zostało dokończone. Dopisz dekret przyciskiem "
            "„Dokończ księgowanie” na ekranie faktur sprzedaży albo poleceniem "
            "`faktury dokoncz-ksiegowanie`. Dopiero wtedy sprawa jest załatwiona."
        )
    if kpir.uzupelniono_teraz:
        return "Kolumna 3 KPiR uzupełniona numerem KSeF."
    if kpir.kolumna_juz_wypelniona:
        return f"Kolumna 3 KPiR była już uzupełniona ({kpir.kolumna_juz_wypelniona})."
    return ""


def _uzupelnij_kolumne3(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_id: int,
    nr_ksef: str | None,
) -> UzupelnienieKolumny3:
    """Wspólny dla dosyłki i rozstrzygania krok „faktura ma już numer
    KSeF — wpisz go do księgi". Idempotentny: kolumna raz wypełniona nie
    jest nadpisywana."""
    if not nr_ksef:
        return UzupelnienieKolumny3()
    # Import w funkcji, żeby ładowanie `uslugi.ksef` nie ciągnęło `uslugi.ksiegi_dokumenty`.
    from eliczydlo.uslugi import ksiegi_dokumenty

    if ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        bez_dekretu = any(
            f.faktura_id == faktura_id
            for f in ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn)
        )
        return UzupelnienieKolumny3(brak_dekretu=bez_dekretu)

    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT id, rok, kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' "
        "AND zrodlo_id = ?",
        (faktura_id,),
    ).fetchone()
    if wpis is None:
        # Brak wpisu alarmuje tylko fakturę, którą `niezaksiegowane` uznaje za wymagającą wpisu KPiR. Ryczałt,
        # zaliczka i faktura do paragonu wpisu nie mają z założenia, więc ich brak nie jest zaległym księgowaniem.
        from eliczydlo.uslugi import faktury as uslugi_faktury

        brak_wpisu = any(
            f.faktura_id == faktura_id and f.brak_kpir for f in uslugi_faktury.niezaksiegowane(cfg, conn)
        )
        return UzupelnienieKolumny3(brak_wpisu_kpir=brak_wpisu)
    if wpis["kol3_nr_ksef"]:
        return UzupelnienieKolumny3(
            kpir_wpis_id=wpis["id"], kolumna_juz_wypelniona=wpis["kol3_nr_ksef"]
        )

    kpir_zamkniecie.uzupelnij_nr_ksef(conn, wpis["id"], nr_ksef)
    # Eksport idzie za rokiem wpisu KPiR, nie za rokiem z numeru faktury: usługa z 31.12 i faktura z 4.01
    # nosi numer następnego roku, a wpis KPiR leży w roku usługi (C218#4).
    # Kolumna 3 jest już zapisana, więc błąd eksportu nie wraca wyjątkiem: następna dosyłka tej kolumny
    # nie nadrobi, a PDF i eksport odtwarza `faktury dokoncz-ksiegowanie` z dziennika.
    try:
        eksport = eksportuj_po_zmianie(cfg, conn, int(wpis["rok"]))
    except Exception as blad:
        return UzupelnienieKolumny3(
            kpir_wpis_id=wpis["id"],
            uzupelniono_teraz=True,
            blad_eksportu=_blad_eksportu(conn, faktura_id=faktura_id, nr_ksef=nr_ksef, blad=blad),
        )
    return UzupelnienieKolumny3(kpir_wpis_id=wpis["id"], uzupelniono_teraz=True, eksport=eksport)


def _blad_eksportu(
    conn: sqlite3.Connection, *, faktura_id: int, nr_ksef: str, blad: Exception
) -> str:
    """Zdanie o eksporcie KPiR, który nie wyszedł po zapisanej kolumnie 3. Ślad idzie do dziennika
    (`faktura_dosylka_ksef.nie_dokonczono`), na którym opiera się `faktury dokoncz-ksiegowanie`."""
    numer = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    zdanie = nie_dokonczono_po_wysylce(
        conn,
        faktura_id=faktura_id,
        numer=str(numer),
        nr_ksef=nr_ksef,
        slad="faktura_dosylka_ksef",
        blad=blad,
    )
    return f"kolumna 3 KPiR zapisana, eksport KPiR NIE wykonany. {zdanie}"


def _domknij_po_numerze_ksef(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_id: int,
    nr_ksef: str | None,
) -> tuple[UzupelnienieKolumny3, OdswiezenieWizualizacji]:
    """Domyka księgę (kolumnę 3 KPiR i eksport) oraz PDF faktury, która ma numer KSeF.

    Trzy kroki mają osobne błędy, bo każdy zostawia co innego do zrobienia. Błąd kolumny 3 wraca w `blad`:
    kolumna zostaje pusta i następna dosyłka ją nadrobi (`_nadrob_kolumne3_przyjetych`). Błąd eksportu wraca w
    `blad_eksportu`, a błąd PDF-u w `wizualizacja.powod_odmowy`; oba trafiają do dziennika i odtwarza je
    `faktury dokoncz-ksiegowanie`. Nic z tego nie wraca wyjątkiem, bo wyjątek przerywałby partię i zostawiał faktury
    przyjęte przez KSeF bez wyniku w pamięci wołającego."""
    if not nr_ksef:
        return UzupelnienieKolumny3(), OdswiezenieWizualizacji()
    # Zaległość z wcześniejszego zapisu liczymy PRZED własnym śladem `do_domkniecia`, bo ten ślad sam by ją zamykał.
    zaleglosc = faktura_id in uslugi_faktury.braki_po_zatwierdzeniu(conn, [faktura_id])
    # Ślad przed domknięciem: proces przerwany po nadaniu numeru KSeF nie zostawia innego śladu, a bez niego
    # `faktury dokoncz-ksiegowanie` nie wie, że PDF i eksport czekają.
    with transakcja(conn):
        dziennik.zapisz(
            conn,
            operacja="faktura_dosylka_ksef.do_domkniecia",
            encja="faktura_sprzedazy",
            encja_id=faktura_id,
            dane_po={"faktura_id": faktura_id, "nr_ksef": nr_ksef},
        )
    try:
        kpir = _uzupelnij_kolumne3(cfg, conn, faktura_id=faktura_id, nr_ksef=nr_ksef)
    except Exception as blad:
        kpir = UzupelnienieKolumny3(blad=f"{nazwa_bledu(blad)}: {blad}")
    # PDF idzie niezależnie od kolumny 3: dokument ma pokazywać numer KSeF, nawet gdy księga jeszcze nie.
    wizualizacja = odswiez_pdf_po_zatwierdzeniu(cfg, conn, faktura_id, slad="faktura_dosylka_ksef")
    # Przy wcześniejszej zaległości domknięcie zamyka ją tylko wtedy, gdy ten bieg wykonał eksport. Kolumna 3 albo
    # PDF bez eksportu zostawiają księgę nieaktualną, więc wpis byłby nieprawdziwy i zaległość musi zostać w braki.
    if (
        kpir.blad is None
        and kpir.blad_eksportu is None
        and wizualizacja.powod_odmowy is None
        and (not zaleglosc or bool(kpir.eksport))
    ):
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                operacja="faktura_dosylka_ksef.domkniete",
                encja="faktura_sprzedazy",
                encja_id=faktura_id,
                dane_po={"faktura_id": faktura_id},
            )
    return kpir, wizualizacja


@dataclass(frozen=True)
class WynikDosylkiPozycji:
    dosylka: ksef_dosylka.WynikDosylkiFaktury
    #: Id wpisu KPIR, którego kolumna 3 została (albo była już)
    #: uzupełniona; `None`, jeśli faktura nie miała nadanego numeru KSeF
    #: (`dosylka.nr_ksef` puste) albo brak odpowiadającego wpisu KPIR.
    kpir_wpis_id: int | None
    #: `True` wyłącznie, gdy `dosylka.nr_ksef` jest ustawione, a mimo to
    #: nie znaleziono wpisu KPIR ze `zrodlo_id=dosylka.faktura_id`.
    brak_wpisu_kpir: bool
    #: Patrz `UzupelnienieKolumny3.brak_dekretu`.
    brak_dekretu: bool
    #: Wartość kolumny 3 SPRZED tego wywołania, jeśli była już
    #: uzupełniona wcześniej (wtedy `uzupelniono_teraz` jest `False`).
    kolumna_juz_wypelniona: str | None
    uzupelniono_teraz: bool
    eksport: list[Path]
    #: PDF odświeżony numerem KSeF nadanym przy dosyłce. Faktura
    #: wystawiona offline dostała wizualizację BEZ numeru — dopóki jej się
    #: nie odtworzy, na dysku leży dokument zaprzeczający księdze.
    wizualizacja: OdswiezenieWizualizacji = OdswiezenieWizualizacji()
    #: Błąd zapisu kolumny 3 po przyjęciu numeru KSeF; `None`, gdy się udało. Kolumna zostaje pusta,
    #: więc nadrobi ją następna dosyłka.
    blad_domkniecia: str | None = None
    #: Błąd eksportu KPiR po zapisanej kolumnie 3 (zdanie z dziennika); `None`, gdy eksport się udał.
    blad_eksportu: str | None = None
    #: `True` dla faktury przyjętej przez KSeF wcześniej, którą ten bieg nadrabiał, a nie dosyła, albo dla
    #: faktury odrzuconej wcześniej, której ujęcie ten bieg zdejmował.
    nadrobienie: bool = False
    #: Polecenie faktury zastępczej dla odrzuconej faktury (puste dla pozostałych): odrzucona nie wraca do księgi.
    polecenie_zastepcze: str = ""


def _nadrob_kolumne3_przyjetych(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> list[WynikDosylkiPozycji]:
    """Domyka księgę faktur sprzedaży przyjętych przez KSeF, którym kolumna 3 KPiR została pusta.

    Dosyłka bierze tylko status 'offline', a domknięcie księgi idzie zaraz po zapisie wyniku
    (`po_fakturze`). Proces przerwany między tymi krokami zostawia fakturę 'przyjeta' z numerem KSeF
    bez numeru w KPiR, PDF i JPK_PKPIR, i żadna późniejsza dosyłka by tego nie nadrobiła. Ten krok
    odpala się przy każdym biegu dosyłki i jest idempotentny (`_uzupelnij_kolumne3`)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        """
        SELECT f.id, f.numer, f.nr_ksef
          FROM faktura_sprzedazy AS f
         WHERE f.status = 'przyjeta' AND f.nr_ksef IS NOT NULL
           AND EXISTS (
               SELECT 1 FROM kpir_wpis AS k
                WHERE k.zrodlo_typ = 'faktura_sprzedazy' AND k.zrodlo_id = f.id
                  AND k.kol3_nr_ksef IS NULL)
         ORDER BY f.id
        """
    ).fetchall()
    bledy: list[WynikDosylkiPozycji] = []
    for wiersz in wiersze:
        kpir, wizualizacja = _domknij_po_numerze_ksef(
            cfg, conn, faktura_id=wiersz["id"], nr_ksef=wiersz["nr_ksef"]
        )
        # Odmowa PDF-u przy nadrabianiu idzie do wyniku tak samo jak przy dosyłce: bez tego zostaje cicho.
        if kpir.blad is not None or kpir.blad_eksportu is not None or wizualizacja.powod_odmowy:
            bledy.append(
                WynikDosylkiPozycji(
                    dosylka=ksef_dosylka.WynikDosylkiFaktury(
                        faktura_id=wiersz["id"],
                        numer=wiersz["numer"],
                        nr_ksef=wiersz["nr_ksef"],
                        status="przyjeta",
                    ),
                    kpir_wpis_id=None,
                    brak_wpisu_kpir=False,
                    brak_dekretu=False,
                    kolumna_juz_wypelniona=None,
                    uzupelniono_teraz=kpir.uzupelniono_teraz,
                    eksport=[],
                    wizualizacja=wizualizacja,
                    blad_domkniecia=kpir.blad,
                    blad_eksportu=kpir.blad_eksportu,
                    nadrobienie=True,
                )
            )
    return bledy


def _polecenie_zastepcze(numer: str) -> str:
    """Polecenie faktury zastępczej dla faktury `numer`. Seria z numeru wybiera polecenie, tak jak w `odrzuc-numer-zajety`."""
    return POLECENIE_ZASTEPCZEJ[numer.split("/", 1)[0]].format(numer=numer)


def _nadrob_storno_odrzuconych(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, pominiete: set[int]
) -> list[WynikDosylkiPozycji]:
    """Zdejmuje ujęcie faktur offline, które KSeF odrzucił przy dosyłce, a których storno przerwano.

    `ksef.dosylka` zapisuje odrzucenie, a storno idzie dopiero potem, w osobnej transakcji. Proces przerwany
    między tymi krokami zostawia fakturę 'odrzucona' z ujęciem w księgach. Dosyłka bierze tylko faktury 'offline',
    więc żaden kolejny bieg by tego nie zdjął. Krok idzie PO dosyłce przy każdym biegu, także bez faktur do wysłania,
    i jest idempotentny: po udanym stornie faktura znika z `odrzucone_z_zywym_ujeciem`. `pominiete` to faktury tej
    partii, których wynik już jest w pozycjach. Odrzuconą online domyka zastępcza, więc jej tu nie ruszamy."""
    pozycje: list[WynikDosylkiPozycji] = []
    for odrzucona in uslugi_faktury.odrzucone_z_zywym_ujeciem(conn):
        if odrzucona.tryb_wystawienia != "offline" or odrzucona.faktura_id in pominiete:
            continue
        storno_nieudane = ksef_dosylka.storno_odrzuconej(
            conn, odrzucona.faktura_id, lambda faktura_id: _storno_przy_odrzuceniu(cfg, conn, faktura_id)
        )
        # Eksport idzie tylko po udanym stornie: przy porażce księga się nie zmieniła.
        kpir = UzupelnienieKolumny3() if storno_nieudane else _eksport_po_odrzuceniu(cfg, conn, odrzucona.faktura_id)
        pozycje.append(
            WynikDosylkiPozycji(
                dosylka=ksef_dosylka.WynikDosylkiFaktury(
                    faktura_id=odrzucona.faktura_id,
                    numer=odrzucona.numer,
                    nr_ksef=None,
                    status="odrzucona",
                    powod_odrzucenia=odrzucona.powod_odrzucenia,
                    storno_nieudane=storno_nieudane,
                ),
                kpir_wpis_id=None,
                brak_wpisu_kpir=False,
                brak_dekretu=False,
                kolumna_juz_wypelniona=None,
                uzupelniono_teraz=False,
                eksport=kpir.eksport,
                blad_eksportu=kpir.blad_eksportu,
                nadrobienie=True,
                polecenie_zastepcze=_polecenie_zastepcze(odrzucona.numer),
            )
        )
    return pozycje


def _tresc_przerwanej_dosylki(
    pozycje: list[WynikDosylkiPozycji],
    przyczyna: Exception,
    otwarta: tuple[int, int, str] | None,
) -> str:
    """Tekst przerwania dla CLI, okna, strony i trybu zdalnego: wiadomość wyjątku to jedyne, co
    worker zapisuje w zadaniu, więc numery faktur przyjętych muszą być w niej."""
    linie = [f"Dosyłka przerwana: {nazwa_bledu(przyczyna)}: {przyczyna}."]
    przyjete = [pozycja.dosylka for pozycja in pozycje if pozycja.dosylka.nr_ksef]
    if przyjete:
        linie.append(
            "Już w KSeF i zapisane w bazie: "
            + "; ".join(f"{wynik.numer} (numer KSeF {wynik.nr_ksef})" for wynik in przyjete)
            + "."
        )
    if otwarta is not None:
        proba_id, faktura_id, numer = otwarta
        linie.append(
            f"Wysyłka faktury {numer} (id={faktura_id}) jest otwarta i nie wiadomo, czy KSeF ją przyjął. "
            f"Nie ponawiaj dosyłki: najpierw rozstrzygnij próbę `ksef rozstrzygnij --proba {proba_id}`."
        )
    else:
        linie.append("Ponów `ksef dosylka`, żeby dosłać resztę.")
    return " ".join(linie)


class DosylkaPrzerwanaError(KsefError):
    """Partia dosyłki przerwana wyjątkiem po tym, jak cokolwiek poszło do KSeF. Odmowa sprzed pierwszej
    wysyłki nie jest tą klasą: idzie dalej z pierwotnym kodem. `pozycje` to faktury, które przed
    przerwaniem dostały wynik i domknięcie księgi; są już zapisane w bazie."""

    def __init__(
        self,
        pozycje: list[WynikDosylkiPozycji],
        przyczyna: Exception,
        otwarta: tuple[int, int, str] | None,
    ) -> None:
        super().__init__(
            _tresc_przerwanej_dosylki(pozycje, przyczyna, otwarta), kod="ksef.dosylka_przerwana"
        )
        self.pozycje = pozycje


def _zdanie_eksportu_po_odrzuceniu(cfg: Konfiguracja, lata: set[int], przyczyna: str) -> str:
    """Zdanie dla właściciela: pliki eksportu po odrzuceniu nie są odświeżone i co z tym zrobić.

    JDG i spółka cywilna eksportują na żądanie, więc zdanie podaje polecenia dla lat `lata`. Spółka nie ma
    eksportu na żądanie: pliki odświeży następny zapis w księgach."""
    zdanie = f"pliki eksportu po odrzuceniu nie zostały odświeżone ({przyczyna})."
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return f"{zdanie} Pliki odświeży następny zapis w księgach spółki."
    if lata:
        polecenia = " ".join(f"`kpir eksportuj ksiega --rok {rok}`" for rok in sorted(lata))
    else:
        polecenia = "`kpir eksportuj ksiega --rok RRRR` dla roku wystawienia faktury"
    return f"{zdanie} Uruchom {polecenia} oraz `rejestr-vat eksportuj-sprzedaz`."


def _eksport_po_odrzuceniu(cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int) -> UzupelnienieKolumny3:
    """Eksport lat, których dotyczy odrzucona faktura: roku wpisu KPiR i roku wystawienia.

    Storno zmienia KPiR, rejestr VAT i dziennik spółki, a bez nowego eksportu CSV dalej pokazują przychód
    odrzuconej faktury. Błąd wraca w `blad_eksportu` ze zdaniem, co uruchomić, a nie w `blad`: odrzucona faktura
    nie ma numeru KSeF, więc następna dosyłka jej kolumny 3 nie nadrobi i zdanie o kolumnie 3 byłoby fałszywe."""
    lata: set[int] = set()
    try:
        lata = {
            int(wiersz[0])
            for wiersz in conn.execute(
                "SELECT rok FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?",
                (faktura_id,),
            ).fetchall()
        }
        wystawienie = conn.execute(
            "SELECT data_wystawienia FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
        ).fetchone()[0]
        lata.add(date.fromisoformat(str(wystawienie)).year)
        eksport = [sciezka for rok in sorted(lata) for sciezka in eksportuj_po_zmianie(cfg, conn, rok)]
    except Exception as blad:
        return UzupelnienieKolumny3(
            blad_eksportu=_zdanie_eksportu_po_odrzuceniu(cfg, lata, f"{nazwa_bledu(blad)}: {blad}")
        )
    return UzupelnienieKolumny3(eksport=eksport)


def _storno_przy_odrzuceniu(cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int) -> None:
    """Zdejmuje ujęcie faktury, którą KSeF odrzucił przy dosyłce, w tym samym tor co przy zastępczej."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        uslugi_ksiegi_dokumenty.wycofaj_ujecie_odrzuconej_dosylki(conn, faktura_id)
    else:
        uslugi_faktury.wycofaj_ujecie_odrzuconej_dosylki(cfg, conn, faktura_id)


def dosylka_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
) -> list[WynikDosylkiPozycji]:
    with operacja(conn, kontekst):
        conn.row_factory = sqlite3.Row

        # Faktury przyjęte wcześniej, którym księga nie została domknięta, nadrabiamy na starcie; ich błędy
        # idą w wyniku razem z dosyłką, a nie jako wyjątek przed pierwszą wysyłką.
        pozycje: list[WynikDosylkiPozycji] = _nadrob_kolumne3_przyjetych(cfg, conn)

        # Czy partia cokolwiek wysłała (otwarta próba albo przyjęta faktura) i która próba jest otwarta.
        # Odmowa sprzed pierwszej wysyłki nie może dostać opakowania, które mówiłoby, że coś poszło.
        wyslano = False
        otwarta: tuple[int, int, str] | None = None

        def po_otwarciu_proby(proba_id: int, faktura_id: int, numer: str) -> None:
            nonlocal wyslano, otwarta
            wyslano = True
            otwarta = (proba_id, faktura_id, numer)

        def po_fakturze(wynik: ksef_dosylka.WynikDosylkiFaktury) -> None:
            nonlocal wyslano, otwarta
            wyslano = True
            otwarta = None
            # Po KAŻDEJ fakturze partii, a nie po całej: wynik przyjęty przed błędem kolejnej
            # nie może zostać bez kolumny 3 KPiR, eksportu i PDF.
            if wynik.status == "odrzucona":
                # Odrzucenie zmienia KPiR i rejestr (storno), więc eksport idzie za nim, mimo braku numeru KSeF.
                kpir = _eksport_po_odrzuceniu(cfg, conn, wynik.faktura_id)
                wizualizacja = OdswiezenieWizualizacji()
            else:
                kpir, wizualizacja = _domknij_po_numerze_ksef(
                    cfg, conn, faktura_id=wynik.faktura_id, nr_ksef=wynik.nr_ksef
                )
            pozycje.append(
                WynikDosylkiPozycji(
                    dosylka=wynik,
                    kpir_wpis_id=kpir.kpir_wpis_id,
                    brak_wpisu_kpir=kpir.brak_wpisu_kpir,
                    brak_dekretu=kpir.brak_dekretu,
                    kolumna_juz_wypelniona=kpir.kolumna_juz_wypelniona,
                    uzupelniono_teraz=kpir.uzupelniono_teraz,
                    eksport=kpir.eksport,
                    wizualizacja=wizualizacja,
                    blad_domkniecia=kpir.blad,
                    blad_eksportu=kpir.blad_eksportu,
                    polecenie_zastepcze=_polecenie_zastepcze(wynik.numer) if wynik.status == "odrzucona" else "",
                )
            )

        def nadrob_storno() -> None:
            # Storno przerwanej faktury idzie PO dosyłce, nie przed nią: odmowa sprzed pierwszej wysyłki
            # (uwierzytelnienie, otwarta próba, konfiguracja) zostawia księgi nietknięte, a faktura dalej ma ujęcie.
            # Faktury z tej partii pomijamy, bo ich wynik już jest w `pozycje`.
            pozycje.extend(_nadrob_storno_odrzuconych(cfg, conn, pominiete={p.dosylka.faktura_id for p in pozycje}))

        try:
            wyniki = ksef_dosylka.dosylka(
                cfg,
                conn,
                srodowisko=srodowisko,
                http=http,
                po_fakturze=po_fakturze,
                storno_przy_odrzuceniu=lambda faktura_id: _storno_przy_odrzuceniu(cfg, conn, faktura_id),
                po_otwarciu_proby=po_otwarciu_proby,
            )
        except Exception as blad:
            # Odmowa przed pierwszą wysyłką (otwarta próba, numer już nadany, uwierzytelnienie, config) idzie
            # dalej bez zmian: nic nie poszło, więc nie ma czego opakowywać.
            if not wyslano:
                raise
            nadrob_storno()
            # Wyjątek z warstwy HTTP zatrzymuje partię (stan wysyłki nieznany), ale faktury już
            # domknięte są w bazie i wracają w wyjątku, żeby wołający miał co wypisać.
            raise DosylkaPrzerwanaError(pozycje, blad, otwarta) from blad
        nadrob_storno()
        # Faktury pominięte w partii (środowisko nie pasuje albo nie jest zapisane) nie dochodzą do
        # `po_fakturze`, a wołający ma je zobaczyć z powodem: dostają pozycję bez kolumny 3 i eksportu.
        for wynik in wyniki:
            if wynik.status == "pominieta":
                pozycje.append(WynikDosylkiPozycji(
                    dosylka=wynik,
                    kpir_wpis_id=None,
                    brak_wpisu_kpir=False,
                    brak_dekretu=False,
                    kolumna_juz_wypelniona=None,
                    uzupelniono_teraz=False,
                    eksport=[],
                ))
        return pozycje


@dataclass(frozen=True)
class WynikRozstrzygnieciaProby:
    rozstrzygniecie: ksef_rozstrzygnij.WynikRozstrzygniecia
    kpir: UzupelnienieKolumny3
    #: PDF odświeżony numerem KSeF, który dojechał dopiero teraz. Pusty
    #: (bez ścieżki i bez powodu odmowy), gdy faktura numeru nie dostała
    #: — przy „nie doszła" nie ma czego odświeżać.
    wizualizacja: OdswiezenieWizualizacji = OdswiezenieWizualizacji()
    #: Zdanie, czym zastąpić zamknięty szkic (`polecenie_zamiast_zamknietego_szkicu`). Puste poza zamknięciem szkicu.
    zamiast: str = ""


def otwarte_proby(
    conn: sqlite3.Connection, *, okres: str | None = None
) -> list[sqlite3.Row]:
    """Nierozstrzygnięte próby wysyłki — odczyt, nic nie mutuje. Brama
    istnieje, żeby okno i wiersz poleceń miały jedno wejście do tego
    tematu, obok dwóch operacji rozstrzygających niżej.

    `okres` zawęża do prób, które
    blokują zamknięcie TEGO miesiąca — bez niego zachowanie jak dotąd:
    wszystkie otwarte próby w bazie. Wybór daty (faktury, nie próby) i
    zasada „faktura bez daty należy do każdego okresu" opisane w
    `ksef.proba.otwarte_proby`, który tu jedynie deleguje."""
    return ksef_proba.otwarte_proby(conn, okres=okres)


def rozstrzygnij_probe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    kontekst: Kontekst,
    http: httpx.Client | None = None,
) -> WynikRozstrzygnieciaProby:
    """Pyta KSeF o rzeczywisty stan faktury z otwartej próby i — gdy
    faktura tam jest — domyka księgę tak samo jak udana dosyłka."""
    with operacja(conn, kontekst):
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=http)
        kpir, wizualizacja = _domknij_po_numerze_ksef(
            cfg, conn, faktura_id=wynik.faktura_id, nr_ksef=wynik.nr_ksef if wynik.wynik == "doszla" else None
        )
        return WynikRozstrzygnieciaProby(rozstrzygniecie=wynik, kpir=kpir, wizualizacja=wizualizacja)


def uzupelnij_nr_ksef_z_sesji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    http: httpx.Client | None = None,
) -> str | None:
    """Wznowienie planu po przerwanej wysyłce: numer KSeF faktury `wyslana`
    z jej sesji, bez ponownej wysyłki. `None` znaczy, że KSeF go jeszcze nie
    podał (stan bez zmian)."""
    with operacja(conn, kontekst):
        return ksef_rozstrzygnij.przyjmij_nr_ksef_z_sesji(cfg, conn, faktura_id, http=http)


def domknij_ksiegi_po_numerze(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
) -> UzupelnienieKolumny3:
    """Domyka kolumnę 3 KPiR i PDF faktury, która już ma numer KSeF (np. z sesji po wznowieniu planu).

    Wpis KPiR zwykle już istnieje, więc `dokoncz_ksiegowanie` go nie uzupełni. Idempotentne: pełna kolumna 3
    wraca jako `kolumna_juz_wypelniona`, a faktura bez numeru daje pusty wynik. Błąd wraca w `blad`."""
    with operacja(conn, kontekst):
        conn.row_factory = sqlite3.Row
        wiersz = conn.execute(
            "SELECT nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
        ).fetchone()
        if wiersz is None:
            return UzupelnienieKolumny3()
        kpir, _ = _domknij_po_numerze_ksef(
            cfg, conn, faktura_id=faktura_id, nr_ksef=wiersz["nr_ksef"]
        )
        return kpir


def zamknij_szkic_nie_do_ponowienia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    uzasadnienie: str,
    potwierdzono: bool = False,
    http: httpx.Client | None = None,
    teraz: datetime | None = None,
) -> WynikRozstrzygnieciaProby:
    """Zamyka szkic po próbie bez wyniku, którego nie wolno ponowić (brak albo zmiana XML, błąd w treści).

    Szkic bez próby wysyłki zamyka się bez pytania KSeF, także offline (`ksef_rozstrzygnij._zamknij_szkic_bez_proby`).
    Szkic z próbą: najpierw odpytanie KSeF o próbę; gdy KSeF zna fakturę albo nie odpowiada, odmowa. Szkic offline z próbą
    się tu nie zamyka. Po zamknięciu z próbą faktura ma status `odrzucona`, więc zastępcza idzie za jej numer
    (`faktury wystaw --zastepuje`); bez próby zdanie `zamiast` mówi, czy zastępować cokolwiek."""
    with operacja(conn, kontekst):
        wynik = ksef_rozstrzygnij.zamknij_szkic_nie_do_ponowienia(
            cfg, conn, faktura_id, uzasadnienie=uzasadnienie, potwierdzono=potwierdzono, http=http, teraz=teraz
        )
        # Faktura bez numeru KSeF nie ma kolumny 3 do uzupełnienia ani PDF-u do odświeżenia.
        return WynikRozstrzygnieciaProby(
            rozstrzygniecie=wynik,
            kpir=UzupelnienieKolumny3(),
            wizualizacja=OdswiezenieWizualizacji(),
            zamiast=polecenie_zamiast_zamknietego_szkicu(
                conn, faktura_id, po_probie=wynik.proba_id is not None
            ),
        )


def rozstrzygnij_probe_recznie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    kontekst: Kontekst,
    doszla: bool,
    uzasadnienie: str,
    nr_ksef: str | None = None,
    potwierdzono: bool = False,
) -> WynikRozstrzygnieciaProby:
    """Zapisuje stan zastany przez człowieka w aplikacji KSeF — droga
    awaryjna na wypadek, gdy KSeF nie odpowiada, a termin goni."""
    with operacja(conn, kontekst):
        wynik = ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn,
            proba_id,
            doszla=doszla,
            uzasadnienie=uzasadnienie,
            nr_ksef=nr_ksef,
            potwierdzono=potwierdzono,
        )
        kpir, wizualizacja = _domknij_po_numerze_ksef(
            cfg, conn, faktura_id=wynik.faktura_id, nr_ksef=wynik.nr_ksef if wynik.wynik == "doszla" else None
        )
        return WynikRozstrzygnieciaProby(rozstrzygniecie=wynik, kpir=kpir, wizualizacja=wizualizacja)


@dataclass(frozen=True)
class ZadeklarowanyPrzypadek:
    """Stan faktury po deklaracji: przypadek, data zakończenia przyczyny
    z komunikatu MF (jeśli ma zastosowanie) i dzień graniczny dosyłki,
    gdy da się go policzyć (offline24 ma go od daty wystawienia, awaria
    i niedostępność dopiero od podanej daty zakończenia)."""

    faktura_id: int
    numer: str
    offline_przypadek: str | None
    zakonczono: date | None
    #: Dzień graniczny dosyłki albo `None`, gdy nie da się go policzyć
    #: (przypadek 'komunikat' nie ma dosyłki wcale; awaria i
    #: niedostępność bez podanej daty zakończenia nie mają jeszcze
    #: punktu startu biegu).
    termin_dosylki: date | None


def termin_dosylki_faktury(conn: sqlite3.Connection, faktura_id: int) -> date | None:
    """Dzień graniczny dosyłki faktury sprzedaży wystawionej w trybie offline24 (art. 106nda
    ust. 2 ustawy o VAT): następny dzień roboczy po wystawieniu. `None` dla faktury online
    i dla faktury offline z zadeklarowanym przypadkiem, bo tamte terminy liczy `ksef przypadek`."""
    wiersz = conn.execute(
        "SELECT data_wystawienia, tryb_wystawienia, offline_przypadek FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Brak faktury sprzedaży o id {faktura_id}.", kod="ksef.faktura_brak"
        )
    if wiersz[1] != "offline" or wiersz[2] is not None:
        return None
    return ksef_dosylka.termin_dosylki_offline24(date.fromisoformat(str(wiersz[0])))


def ustaw_srodowisko_offline(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    srodowisko: str,
    potwierdzono_zmiane: bool = False,
) -> str:
    """Jedno wejście dla CLI, okna i strony (reguła 4) do zapisu środowiska faktury offline.
    Zasada, potwierdzenie zmiany i odmowa po próbie w `ksef.dosylka.ustaw_srodowisko_offline`."""
    with operacja(conn, kontekst):
        return ksef_dosylka.ustaw_srodowisko_offline(
            conn, faktura_id, srodowisko, potwierdzono_zmiane=potwierdzono_zmiane
        )


def odrzuc_numer_zajety(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    proba_id: int,
    uzasadnienie: str,
    potwierdzono: bool = False,
) -> ksef_rozstrzygnij.WynikRozstrzygniecia:
    """Jedno wejście dla CLI, okna i strony: próba odrzucona kodem 440, pod numerem faktury jest inny dokument.
    Faktura staje się 'odrzucona', a fakturę zastępczą wystawia się istniejącą drogą. Zasada w
    `ksef.rozstrzygnij.odrzuc_numer_zajety`.

    Po odrzuceniu ujecie zdejmuje ta sama droga co dosyłka (`_storno_przy_odrzuceniu`), w osobnej transakcji. Po
    udanym stornie odwieżany jest eksport. Porażka storna i eksportu wraca w wyniku (`storno_nieudane`,
    `blad_eksportu`), a odrzucenie zostaje zapisane, bo KSeF już odmówił przyjęcia."""
    with operacja(conn, kontekst):
        wynik = ksef_rozstrzygnij.odrzuc_numer_zajety(
            conn, proba_id, uzasadnienie=uzasadnienie, potwierdzono=potwierdzono
        )
        storno_nieudane = ksef_dosylka.storno_odrzuconej(
            conn, wynik.faktura_id, lambda faktura_id: _storno_przy_odrzuceniu(cfg, conn, faktura_id)
        )
        if storno_nieudane is not None:
            return replace(wynik, storno_nieudane=storno_nieudane)
        return replace(wynik, blad_eksportu=_eksport_po_odrzuceniu(cfg, conn, wynik.faktura_id).blad_eksportu)


@dataclass(frozen=True)
class WynikZdjeciaUjecia:
    faktura_id: int
    numer: str
    eksport: list[Path]
    blad_eksportu: str | None
    polecenie_zastepcze: str


def zdejmij_ujecie_odrzuconej(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
) -> WynikZdjeciaUjecia:
    """Zdejmuje ujęcie faktury odrzuconej przez KSeF, którego storno się nie udało (np. po zamknięciu rozrachunku).

    Tylko dla faktury 'odrzucona'. Status jest czytany w tej samej transakcji co storno, więc odmowa nic nie zapisuje.
    Odmowa storna (zamknięty okres, złożony JPK, rozliczony rozrachunek) wraca wyjątkiem z powodem, a transakcja
    się wycofuje. Eksport idzie za udanym stornem; jego porażka wraca w `blad_eksportu`."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = conn.execute(
                "SELECT numer, status FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
            ).fetchone()
            if wiersz is None:
                raise KsefError(f"Faktura o id={faktura_id} nie istnieje.", kod="ksef.zdejmij_ujecie")
            numer, status = str(wiersz[0]), wiersz[1]
            if status != "odrzucona":
                raise KsefError(
                    f"Faktura {numer} ma status {status!r}, a ujęcie zdejmuje się wyłącznie z faktury odrzuconej "
                    "przez KSeF. Nic nie zapisano.",
                    kod="ksef.zdejmij_ujecie",
                )
            if not any(
                ujecie.faktura_id == faktura_id for ujecie in uslugi_faktury.odrzucone_z_zywym_ujeciem(conn)
            ):
                raise KsefError(
                    f"Faktura {numer} jest odrzucona, ale jej ujęcia w księgach już nie ma. Nic nie zapisano.",
                    kod="ksef.zdejmij_ujecie",
                )
            _storno_przy_odrzuceniu(cfg, conn, faktura_id)
        kpir = _eksport_po_odrzuceniu(cfg, conn, faktura_id)
        return WynikZdjeciaUjecia(
            faktura_id=faktura_id,
            numer=numer,
            eksport=kpir.eksport,
            blad_eksportu=kpir.blad_eksportu,
            polecenie_zastepcze=_polecenie_zastepcze(numer),
        )


#: Pomyłkowy przypadek można cofnąć do offline24 (bez przypadku): kolumna przypadku wraca wtedy do NULL.
PRZYPADEK_OFFLINE24 = "offline24"


def zadeklaruj_przypadek_offline(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    offline_przypadek: str | None = None,
    zakonczono: date | None = None,
    poczatek: date | None = None,
    dzisiaj: date,
) -> ZadeklarowanyPrzypadek:
    """Jedno wejście dla CLI, okna i strony (reguła twarda 4) do
    zmiany przypadku trybu offline PO wystawieniu i wpisania daty
    zakończenia przyczyny (art. 106nha ustawy o VAT, t.j. Dz.U. 2026
    poz. 1263): kolejny komunikat w trakcie terminu przesuwa bieg
    (art. 106nf ust. 5; art. 106nh ust. 3 pkt 1), komunikat w środkach
    przekazu znosi obowiązek dosyłki (art. 106nf ust. 7; art. 106nh
    ust. 3 pkt 2), a faktura offline24 może po wystawieniu stać się
    'awarią' albo 'komunikatem'. Zapis idzie do kolumn
    `offline_przypadek` / `offline_przypadek_zakonczono` (migracja 0052
    i 0053) i do dziennika zdarzeń; skrzynka pracy przelicza pozycję
    za stanem.

    Data zakończenia pochodzi od użytkownika z komunikatu MF
    (art. 106ne ust. 1 i 4: to komunikaty wyznaczają okres awarii albo
    niedostępności), więc jest faktem, nie zgadywaniem — ale tylko
    dla 'awaria' i 'niedostepnosc': offline24 liczy termin od daty
    wystawienia, a 'komunikat' dosyłki nie ma, więc data dla nich jest
    bezprzedmiotowa i zostaje odmówiona, razem z datą z przyszłości
    (komunikat o zakończeniu podaje dzień miniony) i datą wcześniejszą
    niż wystawienie.

    Przejście faktury na 'niedostepnosc' wymaga daty początku niedostępności
    (`poczatek`, z komunikatu MF). Art. 106nh ust. 1 i 2 przenoszą termin na
    następny dzień roboczy po zakończeniu tylko dla faktury wystawionej W OKRESIE
    niedostępności, a art. 106nha tej przenosiny nie przewiduje. Program nie
    zgaduje, kiedy niedostępność się zaczęła, więc bez daty przejście odmawia, a
    data początku późniejsza niż wystawienie zostawia fakturę na terminie offline24.

    `offline_przypadek='offline24'` cofa pomyłkowy przypadek do trybu bez przypadku (kolumna NULL, data czyszczona).
    Ponowna deklaracja awarii albo niedostępności bez daty zachowuje zapisaną datę, gdy przypadek się nie zmienia."""
    with operacja(conn, kontekst):
        if offline_przypadek is None and zakonczono is None:
            raise KsefError(
                "Podaj przypadek (--awaria awaria|niedostepnosc|komunikat|offline24) "
                "albo datę zakończenia przyczyny (--zakonczono RRRR-MM-DD); "
                "polecenie bez żadnej z nich niczego nie zmienia.",
                kod="ksef.przypadek_offline",
            )
        conn.row_factory = sqlite3.Row
        wiersz = conn.execute(
            "SELECT numer, status, data_wystawienia, offline_przypadek, "
            "offline_przypadek_zakonczono FROM faktura_sprzedazy WHERE id = ?",
            (faktura_id,),
        ).fetchone()
        if wiersz is None:
            raise KsefError(f"Faktura o id={faktura_id} nie istnieje.", kod="ksef.przypadek_offline")
        if wiersz["status"] != "offline":
            raise KsefError(
                f"Faktura {wiersz['numer']} ma status {wiersz['status']!r}, "
                "a deklaracja przypadku i daty zakończenia dotyczy wyłącznie "
                "faktur czekających na dosyłkę (status 'offline').",
                kod="ksef.przypadek_offline",
            )

        # offline24 to powrót bez przypadku: kolumna wraca do NULL, a nie zostaje przy starym przypadku.
        if offline_przypadek == PRZYPADEK_OFFLINE24:
            nowy_przypadek = None
        else:
            nowy_przypadek = offline_przypadek or wiersz["offline_przypadek"]
        if offline_przypadek is not None and offline_przypadek not in (*PRZYPADKI_OFFLINE, PRZYPADEK_OFFLINE24):
            raise KsefError(
                "Przypadek trybu offline musi być jednym z: awaria "
                "(art. 106ne ust. 1 i art. 106nf ustawy o VAT), niedostepnosc "
                "(art. 106nh), komunikat (art. 106ne ust. 3 i art. 106ng), "
                "offline24 (bez przypadku, art. 106nda ust. 1-2). "
                f"Podano: {offline_przypadek!r}.",
                kod="ksef.przypadek_offline",
            )

        data_wystawienia = (
            date.fromisoformat(str(wiersz["data_wystawienia"]))
            if wiersz["data_wystawienia"]
            else None
        )
        if zakonczono is not None:
            if nowy_przypadek not in ("awaria", "niedostepnosc"):
                raise KsefError(
                    "Data zakończenia przyczyny dotyczy wyłącznie przypadków "
                    "'awaria' (dosyłka 7 dni roboczych od zakończenia, "
                    "art. 106nf ust. 4 ustawy o VAT) i 'niedostepnosc' "
                    "(następny dzień roboczy, art. 106nh ust. 2). Offline24 "
                    "liczy termin od daty wystawienia (art. 106nda ust. 2), "
                    "a 'komunikat' dosyłki nie ma wcale (art. 106ng). "
                    f"Przypadek tej faktury jest teraz: {nowy_przypadek!r}.",
                    kod="ksef.przypadek_offline",
                )
            if data_wystawienia is None:
                raise KsefError(
                    "Faktura nie ma zapisanej daty wystawienia, więc nie da "
                    "się sprawdzić, czy data zakończenia nie jest wcześniejsza "
                    "niż wystawienie — wpisz najpierw datę wystawienia.",
                    kod="ksef.przypadek_offline",
                )
            if zakonczono > dzisiaj:
                raise KsefError(
                    f"Data zakończenia {zakonczono.isoformat()} jest z "
                    "przyszłości, a komunikat MF o zakończeniu awarii albo "
                    "niedostępności podaje dzień miniony (art. 106ne ust. 1 "
                    "i 4 ustawy o VAT). Sprawdź datę w komunikacie.",
                    kod="ksef.przypadek_offline",
                )
            if zakonczono < data_wystawienia:
                raise KsefError(
                    f"Data zakończenia {zakonczono.isoformat()} jest "
                    "wcześniejsza niż data wystawienia faktury "
                    f"({data_wystawienia.isoformat()}) — faktura nie mogła "
                    "powstać przed zakończeniem przyczyny, która ją "
                    "usprawiedliwia. Sprawdź datę w komunikacie MF.",
                    kod="ksef.przypadek_offline",
                )
        if poczatek is not None and nowy_przypadek != "niedostepnosc":
            raise KsefError(
                "Początek niedostępności (--poczatek) podaje się wyłącznie z "
                "przypadkiem 'niedostepnosc' (art. 106nh ustawy o VAT), a nie z "
                f"przypadkiem {nowy_przypadek!r}.",
                kod="ksef.przypadek_offline",
            )
        if offline_przypadek == "niedostepnosc" and wiersz["offline_przypadek"] != "niedostepnosc":
            if poczatek is None:
                raise KsefError(
                    "Przejście faktury na 'niedostepnosc' wymaga daty początku "
                    "niedostępności z komunikatu MF (--poczatek RRRR-MM-DD). "
                    "Termin następnego dnia roboczego po zakończeniu (art. 106nh ust. 2) "
                    "należy się tylko fakturze wystawionej w okresie niedostępności "
                    "(art. 106nh ust. 1), a program nie zgaduje, kiedy niedostępność "
                    "się zaczęła.",
                    kod="ksef.przypadek_offline",
                )
        if poczatek is not None:
            if data_wystawienia is None:
                raise KsefError(
                    "Faktura nie ma zapisanej daty wystawienia, więc nie da się "
                    "sprawdzić, czy niedostępność trwała w dniu wystawienia — wpisz "
                    "najpierw datę wystawienia.",
                    kod="ksef.przypadek_offline",
                )
            if poczatek > data_wystawienia:
                raise KsefError(
                    f"Niedostępność zaczęła się {poczatek.isoformat()}, a faktura "
                    f"jest z {data_wystawienia.isoformat()}: faktura nie powstała w "
                    "okresie niedostępności (art. 106nh ust. 1), więc jej termin to "
                    "następny dzień roboczy po wystawieniu (art. 106nda ust. 2), a art. "
                    "106nha pozwala zmienić ją tylko na awarię albo komunikat.",
                    kod="ksef.przypadek_offline",
                )
            if zakonczono is not None and poczatek > zakonczono:
                raise KsefError(
                    f"Początek niedostępności {poczatek.isoformat()} jest późniejszy "
                    f"niż jej zakończenie {zakonczono.isoformat()}. Sprawdź daty w "
                    "komunikacie MF.",
                    kod="ksef.przypadek_offline",
                )

        # Data ma sens tylko przy przypadkach z dosyłką liczoną od
        # zakończenia: zmiana na 'komunikat' albo 'offline24' (NULL) czyści
        # ją, żeby skrzynka nie liczyła terminu od daty, która przestała
        # cokolwiek znaczyć.
        # Ponowna deklaracja tego samego przypadku bez daty zostawia datę z komunikatu MF, bo jej nie podano.
        if nowy_przypadek not in ("awaria", "niedostepnosc"):
            nowa_data = None
        elif zakonczono is not None:
            nowa_data = zakonczono
        elif nowy_przypadek == wiersz["offline_przypadek"] and wiersz["offline_przypadek_zakonczono"]:
            nowa_data = date.fromisoformat(str(wiersz["offline_przypadek_zakonczono"]))
        else:
            nowa_data = None
        with transakcja(conn):
            conn.execute(
                "UPDATE faktura_sprzedazy SET offline_przypadek = ?, "
                "offline_przypadek_zakonczono = ? WHERE id = ?",
                (
                    nowy_przypadek,
                    nowa_data.isoformat() if nowa_data else None,
                    faktura_id,
                ),
            )
            dziennik.zapisz(
                conn,
                operacja="faktura_offline_przypadek",
                encja="faktura_sprzedazy",
                dane_przed={
                    "faktura_id": faktura_id,
                    "offline_przypadek": wiersz["offline_przypadek"],
                    "offline_przypadek_zakonczono": wiersz["offline_przypadek_zakonczono"],
                },
                dane_po={
                    "faktura_id": faktura_id,
                    "offline_przypadek": nowy_przypadek,
                    "offline_przypadek_zakonczono": nowa_data.isoformat() if nowa_data else None,
                    "niedostepnosc_od": poczatek.isoformat() if poczatek else None,
                },
            )

        if nowy_przypadek == "awaria" and nowa_data is not None:
            termin: date | None = ksef_dosylka.termin_dosylki_awarii(nowa_data)
        elif nowy_przypadek == "niedostepnosc" and nowa_data is not None:
            termin = ksef_dosylka.termin_dosylki_niedostepnosci(nowa_data)
        elif nowy_przypadek is None and data_wystawienia is not None:
            termin = ksef_dosylka.termin_dosylki_offline24(data_wystawienia)
        else:
            termin = None
        return ZadeklarowanyPrzypadek(
            faktura_id=faktura_id,
            numer=str(wiersz["numer"]),
            offline_przypadek=nowy_przypadek,
            zakonczono=nowa_data,
            termin_dosylki=termin,
        )


def _faktura_zakupu_do_pominiecia(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int
) -> sqlite3.Row:
    """Odczyt faktury i DWIE bramki wspólne obu kierunkom decyzji.

    Miesiąc zamknięty odmawia w OBIE strony:
    zamknięty miesiąc jest zapieczętowany, a zmiana
    decyzji o dowodzie po pieczęci jest osobną decyzją i osobną drogą
    (`kpir otworz-miesiac`), nie skutkiem ubocznym pominięcia. Symetria
    jest tu regułą, nie wygodą — pominięcie odwracalne po zamknięciu,
    a nieodwracalne przed nim, byłoby zachętą do zamykania miesiąca po
    to, żeby coś odkręcić.

    `status_ksiegowania = 'zaksiegowana'` odmawia tylko przy pominięciu
    (patrz `pomin_fakture_zakupu`); tutaj jest odczytane, nie ocenione."""
    conn.row_factory = sqlite3.Row
    faktura = conn.execute(
        "SELECT id, numer_faktury, data_wystawienia, status_ksiegowania "
        "FROM faktura_zakupu WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if faktura is None:
        raise KsefError(
            f"Nie ma faktury zakupu id={faktura_id} w bazie.", kod="ksef.pominiecie_faktury_zakupu")

    okres = str(faktura["data_wystawienia"])[:7]
    if czy_miesiac_zamkniety(cfg, conn, okres):
        raise KsefError(
            f"Miesiąc {okres} jest zamknięty — decyzji o fakturze "
            f"{faktura['numer_faktury']} (id={faktura_id}) nie wolno teraz "
            "zmieniać. Otwórz miesiąc, jeśli to naprawdę ta decyzja.", kod="ksef.pominiecie_faktury_zakupu")
    # Zapłaty z różnicą kursową już skutkują kosztem albo przychodem w KPiR według tego, czy faktura wchodzi
    # do kosztu. Zmiana pominięcia przestawiałaby tę część netto, więc odmowa idzie przed zapisem.
    if conn.execute(
        "SELECT 1 FROM roznica_kursowa WHERE faktura_zakupu_id = ? LIMIT 1", (faktura_id,)
    ).fetchone() is not None:
        raise KsefError(
            f"Faktura {faktura['numer_faktury']} (id={faktura_id}) ma zapłaty z różnicą kursową (art. 24c). Pominięcia "
            "nie zmienia się przy takich zapłatach. Najpierw cofnij przypisanie zapłat (`bank cofnij-przypisanie`).",
            kod="ksef.pominiecie_z_roznica_kursowa",
        )
    # `fetchone` jest typowane jako `Any`. Jawne zawezenie tutaj,
    # nie u wolajacych: kazdy z nich odczytuje kolumny po nazwie i bez
    # tego dostawalby `Any`, ktore mypy przepuszcza wszedzie dalej.
    assert isinstance(faktura, sqlite3.Row)
    return faktura


def pomin_fakture_zakupu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    powod: str,
    kontekst: Kontekst,
) -> Path:
    """Zapis decyzji „nie księguję tej faktury" (migracja 0039).

    Faktura ZOSTAJE w bazie jako pobrana i nietknięta — ta funkcja nie
    dotyka ani jednej kolumny `faktura_zakupu`. Przestaje za to blokować
    zamknięcie miesiąca i wysyłkę, bo `ksef.widok.faktury_zakupu_roku`
    (jedyne miejsce liczące `mozna_zaksiegowac`) czyta tę tabelę
    złączeniem.

    ODMAWIA dla faktury już zaksięgowanej: faktura w księdze jest
    elementem KPiR, a wypisanie jej stamtąd to storno, nie pominięcie —
    program nie ma prawa zrobić z jednego drugiego po cichu.

    ODMAWIA dla pustego powodu, zanim dotknie bazy. `CHECK (trim(powod)
    <> '')` w migracji też to złapie, ale wtedy właściciel dostałby
    `IntegrityError` zamiast zdania o tym, czego brakuje (reguła 5).

    Zwraca ścieżkę zregenerowanego `dane/eksport/faktury-zakup.csv` —
    odpowiedź dla urzędu ma istnieć POZA plikiem `.db`, w pliku, który
    idzie do gita."""
    if not powod.strip():
        raise KsefError(
            "Powód pominięcia jest obowiązkowy. Faktura wystawiona na NIP "
            "firmy istnieje w rejestrze Ministerstwa Finansów niezależnie od "
            "tego, co zrobi ten program — powód jest odpowiedzią, której "
            "przy kontroli krzyżowej zabraknie.", kod="ksef.pominiecie_faktury_zakupu")

    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura = _faktura_zakupu_do_pominiecia(cfg, conn, faktura_id)
            if faktura["status_ksiegowania"] == "zaksiegowana":
                raise KsefError(
                    f"Faktura {faktura['numer_faktury']} (id={faktura_id}) jest już "
                    "zaksięgowana — jest elementem KPiR i pominięcie jej teraz "
                    "nie usunęłoby wpisu z księgi. Wycofanie z księgi to storno, "
                    "osobna decyzja i osobna droga.", kod="ksef.pominiecie_faktury_zakupu")
            if ksiegi_dekretacja.faktura_zakupu_ma_dekret(conn, faktura_id):
                raise KsefError(
                    f"Faktura {faktura['numer_faktury']} (id={faktura_id}) ma czynny dekret w księgach, "
                    "więc nie można jej oznaczyć jako pominiętej. Najpierw wystornuj dekret.",
                    kod="ksef.pominiecie_faktury_zakupu")
            # Storno dekretu zostawia wiersz rejestru VAT (JPK mógł już pójść), więc brak czynnego
            # dekretu nie znaczy, że faktura jest poza rejestrem. Pominięcie go nie usunie.
            if conn.execute(
                "SELECT 1 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)
            ).fetchone() is not None:
                raise KsefError(
                    f"Faktura {faktura['numer_faktury']} (id={faktura_id}) ma wiersz w rejestrze VAT zakupu, "
                    "który po stornie dekretu zostaje. Pominięcie nie usunie go z JPK, więc najpierw "
                    "zadekretuj fakturę ponownie.", kod="ksef.pominiecie_faktury_zakupu")

            # Stan SPRZED decyzji, odczytany PRZED upsertem. Drugie
            # `ksef pomin` tej samej faktury NADPISUJE powód, a wpis
            # dziennika bez `dane_przed` nie powiedziałby, co ten nowy
            # powód zastąpił — czyli o zmianie decyzji zostałby ślad
            # mówiący wyłącznie o jej skutku. `cofnij_pominiecie` niżej
            # wypełnia `dane_przed` od początku; to ta sama reguła.
            poprzednie = conn.execute(
                "SELECT powod FROM pominiecie_faktury_zakupu "
                "WHERE faktura_zakupu_id = ?",
                (faktura_id,),
            ).fetchone()

            # `RETURNING id`, nie `kursor.lastrowid`. Po gałęzi
            # `ON CONFLICT DO UPDATE` nie powstaje żaden nowy wiersz, a
            # `lastrowid` zwraca wtedy rowid OSTATNIEGO udanego INSERT-u na
            # TYM POŁĄCZENIU — przy drugim pominięciu tej samej faktury jest
            # nim wiersz `dziennik_zdarzen` z pierwszego. Wpis dziennika
            # wskazywałby więc cudzą encję, a `wpisy_encji` gubiłoby
            # historię tej faktury. Gałąź `or` nie ratowała: `lastrowid`
            # jest wtedy niezerowy, tylko obcy. SQLite zwraca `id` także po
            # UPDATE od 3.35 (venv projektu: 3.50.4).
            zwrocone = conn.execute(
                "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) "
                "VALUES (?, ?) "
                "ON CONFLICT (faktura_zakupu_id) DO UPDATE SET "
                "powod = excluded.powod, "
                "pominieto_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                "RETURNING id",
                (faktura_id, powod.strip()),
            ).fetchall()
            wiersz_id = int(zwrocone[0][0])
            zapisz_wpis_z_plikiem(
                conn,
                operacja="faktura_zakupu_pominieta",
                encja="pominiecie_faktury_zakupu",
                encja_id=wiersz_id,
                sciezka=ksef_pull.sciezka_csv(cfg),
                bajty=ksef_pull.csv_faktur_zakupu(cfg, conn),
                dane_przed=(
                    None
                    if poprzednie is None
                    else {
                        "faktura_zakupu_id": faktura_id,
                        "numer_faktury": faktura["numer_faktury"],
                        "powod": poprzednie["powod"],
                    }
                ),
                dane_po={
                    "faktura_zakupu_id": faktura_id,
                    "numer_faktury": faktura["numer_faktury"],
                    "powod": powod.strip(),
                },
            )

        return ksef_pull.sciezka_csv(cfg)


def cofnij_pominiecie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
) -> Path:
    """Droga powrotna z pominięcia — blokada zamknięcia wraca, faktura
    znów czeka na zaksięgowanie.

    ODMAWIA po zamknięciu miesiąca, symetrycznie do `pomin_fakture_zakupu`
    (`_faktura_zakupu_do_pominiecia`). ODMAWIA też, gdy nie ma czego
    cofać: „cofnięto" wypisane o fakturze, która nigdy nie była pominięta,
    byłoby deklaracją bez zdarzenia.

    Zwraca ścieżkę zregenerowanego eksportu — tak samo jak pominięcie,
    bo ślad w `dane/eksport/faktury-zakup.csv` ma pokazywać stan
    AKTUALNY, nie tylko moment decyzji."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura = _faktura_zakupu_do_pominiecia(cfg, conn, faktura_id)
            wiersz = conn.execute(
                "SELECT id, powod FROM pominiecie_faktury_zakupu "
                "WHERE faktura_zakupu_id = ?",
                (faktura_id,),
            ).fetchone()
            if wiersz is None:
                raise KsefError(
                    f"Faktura {faktura['numer_faktury']} (id={faktura_id}) nie jest "
                    "pominięta — nie ma czego cofać.", kod="ksef.pominiecie_faktury_zakupu")

            conn.execute(
                "DELETE FROM pominiecie_faktury_zakupu WHERE faktura_zakupu_id = ?",
                (faktura_id,),
            )
            zapisz_wpis_z_plikiem(
                conn,
                operacja="faktura_zakupu_pominiecie_cofniete",
                encja="pominiecie_faktury_zakupu",
                encja_id=int(wiersz["id"]),
                sciezka=ksef_pull.sciezka_csv(cfg),
                bajty=ksef_pull.csv_faktur_zakupu(cfg, conn),
                dane_przed={
                    "faktura_zakupu_id": faktura_id,
                    "numer_faktury": faktura["numer_faktury"],
                    "powod": wiersz["powod"],
                },
            )

        return ksef_pull.sciezka_csv(cfg)


def generuj_identyfikator_zbiorczy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktury_zakupu_ids: Sequence[int],
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
) -> ksef_zbiorcze.WygenerowanyIdentyfikator:
    """Identyfikator zbiorczy KSeF dla faktur zakupu jednego dostawcy: ta sama usługa dla
    `ksef identyfikator-zbiorczy`, okna i strony. Wysyłka do KSeF jest nieodwracalna, a odmowa
    zestawu (różni dostawcy, za mało faktur, spoza KSeF) pada przed wywołaniem API."""
    podmiot.wymagaj_zgodny(conn, kontekst.entity_id)
    with ustaw(kontekst):
        return ksef_zbiorcze.generuj(
            cfg, conn, faktury_zakupu_ids=faktury_zakupu_ids, srodowisko=srodowisko, http=http
        )


_HTTP_TIMEOUT_S = 60.0


def _dzisiaj() -> date:
    return dzien_w_polsce(datetime.now(timezone.utc).isoformat())


def uzupelnij_zbiorcze(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
) -> ksef_zbiorcze.WynikZbiorczych:
    """Sprawdzenie identyfikatorów zbiorczych faktur zakupu, których jeszcze nie sprawdzono. To osobne zadanie
    po pobraniu, a nie jego część: pobranie nie czeka na zapytania o identyfikatory. Bez faktur do sprawdzenia
    nie loguje się w KSeF. Błąd jednej faktury (400, 404, zerwane połączenie) i odmowa uwierzytelnienia
    zostają w `bledy` i nie przerywają pobrania, które już się udało; pozostałe faktury są sprawdzane dalej."""
    podmiot.wymagaj_zgodny(conn, kontekst.entity_id)
    srodowisko = srodowisko or cfg.ksef_srodowisko_domyslne
    dzisiaj = _dzisiaj()
    if not ksef_zbiorcze.do_sprawdzenia(conn, dzisiaj):
        return ksef_zbiorcze.WynikZbiorczych()
    wlasny_klient = http is None
    klient = http or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        with ustaw(kontekst):
            try:
                sesja = ksef_auth.uwierzytelnij(cfg, srodowisko=srodowisko, client=klient, conn=conn)
            except (KsefError, httpx.HTTPError) as blad:
                wynik = ksef_zbiorcze.WynikZbiorczych()
                wynik.bledy.append(f"logowanie do KSeF: {blad}")
                return wynik
            _, wynik = ksef_zbiorcze.uzupelnij(
                cfg, conn, http=klient, base_url=cfg.ksef_base_url(srodowisko), sesja=sesja,
                srodowisko=srodowisko, dzisiaj=dzisiaj,
            )
            return wynik
    finally:
        if wlasny_klient:
            klient.close()


def pull_i_zapisz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodowisko: str | None = None,
    od_daty: date | None = None,
    http: httpx.Client | None = None,
) -> ksef_pull.WynikPull:
    """Brama do pobierania faktur zakupowych z KSeF.

    Przelot do `ksef.pull.pull`, bez własnej logiki — cała orkiestracja
    (okno czasowe, punkt ciągłości, kwarantanna XSD, eksport) siedzi tam
    i tam zostaje. Ta funkcja istnieje po to, żeby okno i wiersz poleceń
    nie sięgały do modułu domenowego wprost: `pull` MUTUJE bazę, a
    reguła 1 testu architektury wymaga, żeby każda mutacja miała jedno
    wejście przez `uslugi/`.

    `conn` otwiera wołający przez `klienci.sesja.otworz_baze`
    — tam są straże (baza zniknęła), (baza nowsza
    niż program), `[tryb] przeniesiono_na` i klucz migracji. Wcześniej
    `pull` otwierał własne połączenie, a ta brama sprawdzała podmiot na
    drugim, krótkotrwałym; teraz jedno połączenie wystarcza.
    """
    podmiot.wymagaj_zgodny(conn, kontekst.entity_id)

    with ustaw(kontekst):
        return ksef_pull.pull(
            cfg, conn, srodowisko=srodowisko, od_daty=od_daty, client=http
        )
