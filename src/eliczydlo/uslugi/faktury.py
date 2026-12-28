"""Kompozycja „wystaw fakturę -> wyślij -> zaksięguj przychód w KPIR ->
zasil rejestr VAT -> eksportuj" (przeniesione z
`eliczydlo/__main__.py::_polecenie_faktury_wystaw` i
`_zaksieguj_przychod_z_faktury`).

`faktury` nie zależy od `kpir` — ten moduł jest
świadomym wyjątkiem od tej reguły, dokładnie tak jak wcześniej CLI.
`uslugi` jest warstwą NAD modułami domenowymi, wolno jej sklejać
`faktury`, `kpir` i `rejestr_vat` w jedną operację. To jest DOKŁADNIE ta
sklejka, przeniesiona tu, a
nie przepisana."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Callable

import httpx
from lxml import etree

from eliczydlo.bledy import FakturyError, KpirError, KonfiguracjaError, NieprawidloweDaneError, SekretyError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.sekrety import CertyfikatOffline, wczytaj_certyfikat_offline_ksef
from eliczydlo.core.transakcja import po_zatwierdzeniu, transakcja
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury import wizualizacja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury import korekta as faktury_korekta
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.faktury.model import (
    STAWKI_ZALICZKI,
    DaneFaktury,
    DaneZaliczki,
    PozycjaFaktury,
    ZaliczkaRozliczana,
    podsumuj_pozycje,
)
from eliczydlo.faktury.numeracja import Seria, niedokonczony_szkic
from eliczydlo.faktury.widok import WierszFaktury, faktury_roku
from eliczydlo.faktury.wystaw import (
    OfflinePrzypadek,
    TrybWystawienia,
    WynikWystawienia,
)
from eliczydlo.core import zegar
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef.proba import ma_probe, odmow_gdy_otwarta
from eliczydlo.ksef.rozstrzygnij import warunek_zamkniety_bez_proby
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki.momenty import data_przychodu_pit, dzien_przychodu_faktury, okres_miesieczny
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi.wejscie import operacja


def _wymagaj_kpir(cfg: Konfiguracja) -> None:
    """Brama toru KPiR — `uslugi.kpir.wymagaj_ksiege_podatkowej`, wołana
    przez import LOKALNY. Spółka cywilna księguje faktury w tej samej KPiR co JDG.

    Import na górze pliku domknąłby cykl `uslugi.faktury -> uslugi.kpir
    -> uslugi.rozliczenie -> uslugi.ksef -> uslugi.faktury` i wywrócił
    ładowanie pakietu na `OdswiezenieWizualizacji` — nazwie, której ten
    moduł jeszcze nie zdążył zdefiniować (zmierzone, nie przewidziane).
    W chwili WYWOŁANIA cyklu już nie ma: wszystkie moduły są załadowane.

    Osobna funkcja zamiast trzech identycznych importów lokalnych, żeby
    powód stał w jednym miejscu, a nie w trzech kopiach komentarza."""
    from eliczydlo.uslugi.kpir import wymagaj_ksiege_podatkowej

    wymagaj_ksiege_podatkowej(cfg)


def _wymagaj_przed_zakonczeniem(cfg: Konfiguracja, conn: sqlite3.Connection, data: date) -> None:
    """Brama końca działalności: wpis KPiR z datą po zakończeniu odmawia
    `uslugi.kpir.wymagaj_przed_zakonczeniem`. Lokalny import jak w `_wymagaj_kpir`."""
    from eliczydlo.uslugi.kpir import wymagaj_przed_zakonczeniem

    wymagaj_przed_zakonczeniem(cfg, conn, data)


def _brak_kursu_kpir(numer: str, faktura_id: int) -> str:
    """Komunikat odmowy KPiR dla faktury w walucie bez kursu KPiR: usługa okresowa wystawiona przed końcem okresu.
    Kurs NBP bierze się z tabeli dnia przed końcem okresu, więc droga naprawy to uzupełnienie kursu i księgowanie."""
    return (
        f"Faktura {numer} w walucie nie ma kursu KPiR: usługa okresowa wystawiona przed końcem okresu. "
        "Kurs NBP z dnia przed końcem okresu uzupełnia się po tym dniu: "
        f"python -m eliczydlo kurs uzupelnij --sprzedaz --faktura {faktura_id} --z-nbp, "
        f"a potem python -m eliczydlo faktury dokoncz-ksiegowanie --faktura {faktura_id}."
    )


def zaksieguj_przychod_z_faktury(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    wynik: WynikWystawienia,
    dane: DaneFaktury,
    *,
    potwierdzono_9a: bool,
) -> int:
    """Sklejka `faktury` -> `kpir` (`faktury` nie może
    zależeć od `kpir`) — dokładnie ten sam wzorzec co `podatki`/`kpir`.
    Wpis powstaje ZAWSZE od razu, niezależnie od trybu wystawienia:
    `nr_ksef` (kolumna 3) trafia do wpisu, jeśli już go mamy (tryb
    online), albo zostaje pusty (tryb offline — uzupełni go `ksef
    dosylka` przez `kpir.zamkniecie.uzupelnij_nr_ksef`, jedyny
    dozwolony wyjątek od blokady zamkniętego miesiąca z nie
    nowy mechanizm). `zrodlo_id=wynik.faktura_id` jest kluczem, po
    którym dosyłka odnajdzie ten wpis później.

    `potwierdzono_9a` jest PRZEKAZANE z tego samego argumentu, który już
    przeszedł (albo zablokował) `faktury.wystaw` wyżej — `kpir.model`
    ma WŁASNE, niezależne wywołanie `stop_9a.sprawdz` (obrona w
    głębi, nie duplikat do zignorowania): gdyby ten kod kiedyś został
    wywołany z pominięciem `faktury.wystaw`, blokada i tak zadziała
    poprawnie, bo dostaje prawdziwą wartość potwierdzenia, nie `True` na
    sztywno."""
    # Data przychodu w PIT to NIE data wystawienia faktury (art. 14
    # ust. 1c ustawy o PIT: dzień wykonania usługi, nie później niż
    # dzień wystawienia albo zapłaty). Do program księgował po
    # dacie wystawienia — przy usłudze wykonanej pod koniec miesiąca i
    # zafakturowanej w następnym przychód lądował o miesiąc za późno.
    dzien_przychodu = data_przychodu_pit(
        dane.data_sprzedazy, dane.data_wystawienia, okresowa=dane.usluga_okresowa
    )
    _wymagaj_przed_zakonczeniem(cfg, conn, dzien_przychodu)
    kwota_kpir = dane.netto_pln_kpir
    if kwota_kpir is None:
        raise FakturyError(_brak_kursu_kpir(wynik.numer, wynik.faktura_id), kod="kpir.brak_kursu_nbp")
    return kpir_model.zaksieguj_przychod(
        conn,
        rok=dzien_przychodu.year,
        miesiac=okres_miesieczny(dzien_przychodu),
        data_zdarzenia=dzien_przychodu,
        kraj_kontrahenta=dane.nabywca.kod_kraju,
        nip_kontrahenta=dane.nabywca.nip,
        nazwa_kontrahenta=dane.nabywca.nazwa,
        opis=f"Faktura {wynik.numer}",
        kwota_netto=kwota_kpir,
        nip_pracodawcow=cfg.nip_pracodawcow,
        nr_ksef=wynik.nr_ksef,
        potwierdzono_9a=potwierdzono_9a,
        zrodlo_id=wynik.faktura_id,
    )


def _instrukcja_storna(
    *,
    numer: str,
    nr_ksef: str | None,
    miesiac: str,
    dzien_przychodu: date,
    slad_dziennika: str,
) -> str:
    """Komunikat dla właściciela, gdy przychód po wysyłce trafia do zamkniętego miesiąca KPiR.

    Przychód należy do miesiąca dnia przychodu (art. 14 ust. 1c PIT), a nie do miesiąca wystawienia.
    Program nie otwiera zamkniętego miesiąca i nie przenosi przychodu do otwartego, więc komunikat nie
    podaje komendy, która by to zrobiła. Mówi, co zostaje do rozstrzygnięcia poza programem."""
    return (
        f"Faktura {numer} jest już w KSeF"
        + (f" (numer {nr_ksef})" if nr_ksef else "")
        + f", ale miesiąc {miesiac} (dzień przychodu {dzien_przychodu.isoformat()}) jest zamknięty "
        "i nie przyjmie nowego wpisu.\n"
        "SKUTEK: przychód NIE został zaksięgowany w KPiR. Rejestr VAT jest zasilony, "
        "faktura jest w rejestrze krajowym i nie ma odpowiednika w księdze — trzeba to domknąć ręcznie.\n"
        f"CO ZROBIĆ: przychód należy do miesiąca {miesiac}. Nie wpisuj go do późniejszego miesiąca, "
        "bo przesunąłby przychód na inny okres podatkowy. Sposób ujęcia w zamkniętym miesiącu rozstrzyga "
        "biuro albo właściciel, a program nie otwiera zamkniętego miesiąca KPiR.\n"
        "DLACZEGO NIE do zamkniętego miesiąca: zamknięcie zapisuje sumę "
        "kontrolną wpisów, a jeżeli za ten miesiąc poszedł już JPK_V7M, "
        "dopisanie rozjechałoby księgę ze złożoną deklaracją.\n"
        "Odmowa jest w dzienniku zdarzeń jako "
        f"`{slad_dziennika}.odmowa_kpir`."
    )


def _odmowa_kpir_po_wysylce(
    blad: KpirError | FakturyError,
    *,
    faktura_id: int,
    numer: str,
    nr_ksef: str | None,
    miesiac: str,
    dzien_przychodu: date,
    slad_dziennika: str,
) -> str:
    """Zdanie dla właściciela, gdy faktura już jest w KSeF, a wpisu KPiR nie ma.

    Odmowa KPiR po wysyłce nie cofa rejestru VAT ani PDF-u: wraca jako wynik, a faktura
    zostaje na liście niezaksięgowanych. Zamknięty miesiąc ma swój komunikat z
    gotową komendą; każda inna przyczyna idzie dosłownie z jej własnym tekstem."""
    if isinstance(blad, KpirError) and blad.kod == "kpir.miesiac_zamkniety":
        return _instrukcja_storna(
            numer=numer,
            nr_ksef=nr_ksef,
            miesiac=miesiac,
            dzien_przychodu=dzien_przychodu,
            slad_dziennika=slad_dziennika,
        )
    return (
        f"Faktura {numer}"
        + (f" (numer KSeF {nr_ksef})" if nr_ksef else "")
        + f" (id={faktura_id}) jest w KSeF, ale wpisu w KPiR nie ma: {blad}\n"
        "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE: drugie wysłanie to duplikat w KSeF.\n"
        "SKUTEK: rejestr VAT jest zasilony, przychód w KPiR nie. Gdy przyczyna zniknie, "
        f"domknij księgowanie: `faktury dokoncz-ksiegowanie --faktura {faktura_id}`."
    )


def _zapisz_odmowe_kpir(conn: sqlite3.Connection, operacja: str, faktura_id: int, powod: str) -> None:
    """Ślad odmowy w dzienniku: po wysyłce nie ma wyjątku, który by go zostawił, więc zapisuje go sam program."""
    dziennik.zapisz(
        conn,
        operacja=f"{operacja}.odmowa_kpir",
        encja="faktura_sprzedazy",
        dane_przed={"faktura_id": faktura_id},
        dane_po={"powod": powod},
    )


def zastrzezenie_po_wysylce(wynik: object) -> str | None:
    """Zdania dla właściciela, gdy faktura JEST w KSeF, a wpis KPiR albo zapis po wysyłce nie jest pełny.

    Wynik niesie to w `odmowa_kpir` (KPiR) i `nie_dokonczono` (pozostałe kroki). Spółka nie ma pola
    `odmowa_kpir`, stąd `getattr`. `None`, gdy zapis jest kompletny. Okna czytają to jedną funkcją
    i po takim wyniku nie włączają ponownego wystawienia: numer KSeF jest już zajęty."""
    czesci = [
        tekst
        for tekst in (getattr(wynik, "odmowa_kpir", None), getattr(wynik, "nie_dokonczono", None))
        if tekst
    ]
    return "\n\n".join(czesci) or None


def tresc_wystawienia(numer: str, status: str, nr_ksef: object) -> str:
    """Okno, strona i CLI po wystawieniu faktury mówią to samo. Status `wyslana` to tryb online bez numeru
    jeszcze: sesja przyjęta, numer w drodze. Nie wolno wtedy pisać o trybie offline, bo użytkownik wystawiłby fakturę drugi raz."""
    brak = "(brak — wysłana, numeru jeszcze brak, nie wysyłaj ponownie)" if status == "wyslana" else "(brak — tryb offline)"
    return f"Wystawiono fakturę {numer} — status: {status}.\nNumer KSeF: {nr_ksef or brak}"


def nie_dokonczono_po_wysylce(
    conn: sqlite3.Connection,
    *,
    faktura_id: int,
    numer: str,
    nr_ksef: str | None,
    slad: str,
    blad: Exception,
    polecenie: str | None = None,
    co_zrobic: str | None = None,
) -> str:
    """Zdanie dla właściciela, gdy faktura JEST w KSeF, a zapis po wysyłce padł wyjątkiem (rejestr VAT,
    PDF, eksport, dekret spółki). Transakcja księgująca wycofała się w całości albo zapis został zatwierdzony
    i brakuje tylko PDF-u albo eksportu. `polecenie` podaje wołający, bo spółka potrzebuje `--termin`.
    `co_zrobic` zastępuje domyślne zdanie o dokończeniu, gdy wołający wie, że polecenie nie domyka zapisu.
    Ślad idzie do dziennika."""
    return _zdanie_nie_dokonczono(
        conn,
        faktura_id=faktura_id,
        numer=numer,
        nr_ksef=nr_ksef,
        slad=slad,
        powod=f"{type(blad).__name__}: {blad}",
        polecenie=polecenie,
        co_zrobic=co_zrobic,
    )


def _zdanie_nie_dokonczono(
    conn: sqlite3.Connection,
    *,
    faktura_id: int,
    numer: str,
    nr_ksef: str | None,
    slad: str,
    powod: str,
    polecenie: str | None,
    co_zrobic: str | None = None,
) -> str:
    """Ślad w dzienniku i zdanie dla właściciela po błędzie zapisu po wysyłce: wyjątkiem albo odmową PDF-u wynikiem."""
    if co_zrobic is None:
        if polecenie is None:
            polecenie = f"faktury dokoncz-ksiegowanie --faktura {faktura_id}"
        co_zrobic = (
            f"`{polecenie}` dopisze brakujące ogniwa (wpis KPiR albo dekret, rejestr VAT, PDF, "
            "eksport); sprawdza, czego brakuje."
        )
    # Ślad to zapis do bazy, a przyczyną błędu może być sama baza (pełny dysk, zablokowana tabela). Wtedy
    # zapis też pada: wyjątek wyszedłby bez numeru KSeF i bez zakazu ponownego wystawienia, więc zdanie
    # wraca zawsze, a brak śladu jest w nim powiedziany wprost.
    try:
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                operacja=f"{slad}.nie_dokonczono",
                encja="faktura_sprzedazy",
                dane_przed={"faktura_id": faktura_id},
                dane_po={"powod": powod, "nr_ksef": nr_ksef},
                encja_id=faktura_id,
            )
        stan_sladu = "Ślad zapisano w dzienniku zdarzeń."
    except Exception as blad_sladu:
        stan_sladu = (
            f"Śladu w dzienniku zdarzeń NIE ma ({type(blad_sladu).__name__}: {blad_sladu}); "
            "po naprawie bazy sprawdź `faktury niezaksiegowane`."
        )
    return (
        f"Faktura {numer}"
        + (f" (numer KSeF {nr_ksef})" if nr_ksef else "")
        + f" JEST w KSeF, ale program nie dokończył zapisu po wysyłce: {powod}\n"
        "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE: drugie wysłanie to duplikat w KSeF.\n"
        f"CO ZROBIĆ: {co_zrobic} {stan_sladu}"
    )


@dataclass(frozen=True)
class FakturaNiezaksiegowana:
    """Faktura, która opuściła program, ale nie zostawiła po sobie
    pełnego śladu w księgach."""

    faktura_id: int
    numer: str
    rok: int
    data_wystawienia: date | None
    #: Data sprzedaży z wiersza (NULL dla części importów); dzień przychodu liczy się z niej.
    data_sprzedazy: date | None
    miesiac: str | None
    status: str
    nr_ksef: str | None
    #: `None` gdy faktura w walucie nie ma jeszcze kursu KPiR: wtedy nie ma kwoty do wpisu w KPiR.
    netto: Decimal | None
    nabywca_nip: str
    nabywca_nazwa: str
    nabywca_kod_kraju: str
    potwierdzono_9a: bool
    brak_kpir: bool
    brak_rejestru_vat: bool
    brak_daty_wystawienia: bool
    miesiac_zamkniety: bool

    @property
    def czego_brakuje(self) -> str:
        braki = []
        if self.brak_daty_wystawienia:
            braki.append("daty wystawienia")
        if self.brak_kpir:
            braki.append("wpisu w KPiR")
        if self.brak_rejestru_vat:
            braki.append("wiersza w rejestrze VAT sprzedaży")
        return " i ".join(braki)


# Wpisu KPiR wymaga faktura, która jest przychodem w KPiR. Zaliczka (ZAL) nie jest
# przychodem (art. 14 ust. 3 pkt 1 PIT), faktura do paragonu jest już w raporcie kasy
# (§ 12 ust. 3 rozporządzenia o KPiR). Korekta zaliczki (KOR_ZAL ma serię FK) i korekta
# faktury do paragonu dziedziczą ten skutek po korygowanej, bo korekta nie niesie własnej serii ani flagi.
_WYMAGA_WPISU_KPIR_SQL = """
    (k.id IS NULL
     AND f.seria <> 'ZAL'
     AND f.faktura_do_paragonu = 0
     AND COALESCE(kor.seria, '') <> 'ZAL'
     AND COALESCE(kor.faktura_do_paragonu, 0) = 0)
"""

_SELECT_FAKTURY_Z_BRAKAMI = f"""
SELECT
    f.id                AS faktura_id,
    f.numer             AS numer,
    f.rok               AS rok,
    f.data_wystawienia  AS data_wystawienia,
    f.data_sprzedazy    AS data_sprzedazy,
    f.usluga_okresowa   AS usluga_okresowa,
    f.koryguje_fakture_id AS koryguje_fakture_id,
    f.typ_korekty       AS typ_korekty,
    f.status            AS status,
    f.nr_ksef           AS nr_ksef,
    CASE WHEN f.waluta <> 'PLN' AND f.netto_pln_kpir IS NULL THEN NULL
         ELSE COALESCE(f.netto_pln_kpir, f.netto_przychodu, f.netto) END AS netto,
    f.nabywca_nip       AS nabywca_nip,
    f.nabywca_nazwa     AS nabywca_nazwa,
    f.nabywca_kod_kraju AS nabywca_kod_kraju,
    f.potwierdzono_9a   AS potwierdzono_9a,
    {_WYMAGA_WPISU_KPIR_SQL} AS brak_kpir,
    (r.id IS NULL)      AS brak_rejestru_vat
FROM faktura_sprzedazy AS f
LEFT JOIN faktura_sprzedazy AS kor
       ON kor.id = f.koryguje_fakture_id
LEFT JOIN kpir_wpis AS k
       ON k.zrodlo_typ = 'faktura_sprzedazy' AND k.zrodlo_id = f.id
LEFT JOIN rejestr_vat_sprzedaz AS r
       ON r.faktura_sprzedazy_id = f.id
"""

_ZAPYTANIE_NIEZAKSIEGOWANE = (
    _SELECT_FAKTURY_Z_BRAKAMI
    + f"""WHERE f.status IN ('wyslana', 'przyjeta', 'offline')
  AND ({_WYMAGA_WPISU_KPIR_SQL} OR r.id IS NULL)
ORDER BY f.rok, f.nr_w_roku
"""
)

#: Ta sama faktura po id, BEZ filtra na braki: używa jej `faktura_do_domkniecia_po_zatwierdzeniu`.
_ZAPYTANIE_FAKTURA_PO_ID = _SELECT_FAKTURY_Z_BRAKAMI + "WHERE f.id = ?\n"

#: Faktury, które przychodem ryczałtu są, a nie mają wpisu w ewidencji. Dowód to numer faktury w `numer_dowodu`
#: albo ten sam numer KSeF; korekta ewidencji dowodu nie zastępuje.
_ZAPYTANIE_RYCZALT_BEZ_EWIDENCJI = (
    _SELECT_FAKTURY_Z_BRAKAMI
    + f"""WHERE f.status IN ('wyslana', 'przyjeta', 'offline')
  AND {_WYMAGA_WPISU_KPIR_SQL}
  AND NOT EXISTS (
      SELECT 1 FROM ryczalt_przychod AS rp
       WHERE rp.numer_dowodu = f.numer
          OR (COALESCE(f.nr_ksef, '') <> '' AND rp.nr_ksef = f.nr_ksef)
  )
ORDER BY f.rok, f.nr_w_roku
"""
)


def niezaksiegowane(cfg: Konfiguracja, conn: sqlite3.Connection) -> list[FakturaNiezaksiegowana]:
    """Tryb awarii nr 2 ścieżki faktury: faktura wyszła do
    KSeF (albo została wystawiona w trybie offline24), ale księgowanie
    nie doszło do końca.

    Ten stan powstaje, gdy proces padnie między wysyłką a zapisem — i
    jest niewidoczny, dopóki ktoś o niego nie zapyta: faktura wygląda w
    bazie normalnie, brakuje jej tylko odpowiednika po drugiej stronie.

    Warunek jest w pełni wyliczalny z istniejących kolumn, ZERO migracji:
    `zrodlo_typ`/`zrodlo_id` i indeks `idx_kpir_wpis_zrodlo` istnieją od
    migracji 0003, a `rejestr_vat_sprzedaz.faktura_sprzedazy_id` ma
    UNIQUE od 0005. Świadomie nie dodano nowego statusu faktury:
    `CHECK` na `faktura_sprzedazy.status` dopuszcza pięć wartości, a
    SQLite nie pozwala go zmienić bez przebudowy tabeli z trzema kluczami
    obcymi — czyli migracja ryzykowna dla stanu, który da się policzyć.

    Status `robocza` jest tu POZA zakresem celowo: szkic bez wysyłki to
    tryb 1 i 3 (`ksef proby`, `ksef rozstrzygnij`), nie ten."""
    poprzednie_row_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(_ZAPYTANIE_NIEZAKSIEGOWANE).fetchall()
    finally:
        conn.row_factory = poprzednie_row_factory
    # Zapytanie łapie też fakturę ryczałtu z wpisem VAT, której KPiR nie dotyczy: bez braku KPiR i rejestru nie ma
    # czego domykać, więc odpada z listy.
    return [f for f in _faktury_z_wierszy(cfg, conn, wiersze) if f.brak_kpir or f.brak_rejestru_vat]


def ryczalt_bez_ewidencji(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> list[FakturaNiezaksiegowana]:
    """Faktury sprzedaży podatnika na ryczałcie w miesiącu `okres` bez przychodu w ewidencji (`ryczalt_przychod`).

    Przy ryczałcie brak KPiR nie jest brakiem, więc `niezaksiegowane` tych faktur nie widzi. Korekta bez zmiany
    netto nie zmienia przychodu i odpada. ZAL i faktury do paragonu, także ich korekty, nie są przychodem ewidencji.
    """
    poprzednie_row_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(_ZAPYTANIE_RYCZALT_BEZ_EWIDENCJI).fetchall()
    finally:
        conn.row_factory = poprzednie_row_factory
    wiersze = [
        w
        for w in wiersze
        if w["koryguje_fakture_id"] is None or w["netto"] is None or Decimal(w["netto"]) != 0
    ]
    return [f for f in _faktury_z_wierszy(cfg, conn, wiersze) if f.miesiac == okres and not f.brak_kpir]


def _faktury_z_wierszy(
    cfg: Konfiguracja, conn: sqlite3.Connection, wiersze: list[sqlite3.Row]
) -> list[FakturaNiezaksiegowana]:
    # Import leniwy: `uslugi.ksiegi_dokumenty` (przez predykat) importuje ten moduł.
    from eliczydlo.uslugi import zamkniecie_okresu

    # Jedna odpowiedź na dzień i na miesiąc na całe wywołanie: wiersze tej samej listy dzielą dni i miesiące.
    forma_po_dniu: dict[date, bool] = {}
    zamkniety_po_miesiacu: dict[str, bool] = {}
    wynik = []
    for w in wiersze:
        # `faktura_sprzedazy.data_wystawienia` jest NULLowalna (migracja 0004,
        # linia 21), a zapytanie bierze statusy `wyslana`/`przyjeta`/`offline`
        # — czyli faktury, ktore juz opuscily program. Bez tego sprawdzenia
        # `date.fromisoformat(None)` wywracalo cala funkcje `TypeError`-em, a
        # z nia pasek krokow pieciu ekranow procesu, bramke zamkniecia miesiaca
        # i ekran Kontrola: uzytkownik dostawal blad techniczny zamiast zdania
        # o tym, co jest nie tak.
        #
        # Faktura bez daty ZOSTAJE na liscie i ma `miesiac = None`. Wypadniecie
        # jej stad byloby gorsze niz wywrocenie: zniknelaby po cichu dokladnie
        # ta faktura, ktora wyszla do KSeF i nie wiadomo, do ktorego okresu
        # nalezy. Wolajacy filtrujacy po `miesiac` musi traktowac `None` jako
        # „nalezy do kazdego okresu" — tak jak `rozliczenie._nalezy_do_okresu`.
        surowa_data = w["data_wystawienia"]
        data_wystawienia = (
            date.fromisoformat(surowa_data) if surowa_data is not None else None
        )
        surowa_sprzedaz = w["data_sprzedazy"]
        data_sprzedazy = (
            date.fromisoformat(surowa_sprzedaz) if surowa_sprzedaz is not None else None
        )
        # Miesiąc wpisu KPiR to miesiąc dnia przychodu, nie wystawienia (art. 14 ust. 1c PIT).
        # Usługa okresowa bez daty sprzedaży nie ma dnia przychodu (koniec okresu): wiersz zostaje bez miesiąca.
        okresowa = bool(w["usluga_okresowa"])
        if w["koryguje_fakture_id"] is not None:
            # Korekta ma wpis wg TypKorekty (`_dzien_ksiegowy_korekty`); miesiąc i forma idą z tego samego dnia co zapis.
            dzien_przychodu = (
                _dzien_ksiegowy_korekty(
                    conn,
                    korygowana_id=w["koryguje_fakture_id"],
                    typ_korekty=w["typ_korekty"],
                    data_wystawienia=data_wystawienia,
                )
                if data_wystawienia
                else None
            )
        else:
            dzien_przychodu = (
                dzien_przychodu_faktury(data_sprzedazy, data_wystawienia, okresowa=okresowa)
                if data_wystawienia and (data_sprzedazy is not None or not okresowa)
                else None
            )
        miesiac = okres_miesieczny(dzien_przychodu) if dzien_przychodu is not None else None
        # Podatnik na ryczałcie nie prowadzi KPiR: jego faktura nie ma wpisu do domknięcia, więc to nie jest brak KPiR.
        ryczalt = False
        if dzien_przychodu is not None:
            if dzien_przychodu not in forma_po_dniu:
                forma_po_dniu[dzien_przychodu] = podatki_profil.forma_ryczalt_dnia(conn, dzien_przychodu)
            ryczalt = forma_po_dniu[dzien_przychodu]
        miesiac_zamkniety = False
        if miesiac is not None:
            if miesiac not in zamkniety_po_miesiacu:
                zamkniety_po_miesiacu[miesiac] = zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, miesiac)
            miesiac_zamkniety = zamkniety_po_miesiacu[miesiac]
        wynik.append(
            FakturaNiezaksiegowana(
                faktura_id=w["faktura_id"],
                numer=w["numer"],
                rok=w["rok"],
                data_wystawienia=data_wystawienia,
                data_sprzedazy=data_sprzedazy,
                miesiac=miesiac,
                status=w["status"],
                nr_ksef=w["nr_ksef"],
                netto=None if w["netto"] is None else Decimal(w["netto"]),
                nabywca_nip=w["nabywca_nip"] or "",
                nabywca_nazwa=w["nabywca_nazwa"] or "",
                nabywca_kod_kraju=w["nabywca_kod_kraju"],
                potwierdzono_9a=bool(w["potwierdzono_9a"]),
                brak_kpir=bool(w["brak_kpir"]) and not ryczalt,
                brak_rejestru_vat=bool(w["brak_rejestru_vat"]),
                brak_daty_wystawienia=miesiac is None,
                # Bez daty nie ma jak orzec, czy miesiac jest zamkniety.
                # `False` mowi „nie twierdze, ze zamkniety”, a nie „otwarty” —
                # wlasciwa informacja idzie do uzytkownika przez `czego_brakuje`.
                miesiac_zamkniety=miesiac_zamkniety,
            )
        )
    return wynik


#: Brak na liście faktury, której zapis po zatwierdzeniu został bez PDF-u albo eksportu.
BRAK_PDF_LUB_EKSPORT = "PDF albo eksport do dokończenia"


def braki_po_zatwierdzeniu(conn: sqlite3.Connection, faktury_ids: list[int]) -> dict[int, str]:
    """Faktury z zatwierdzonym zapisem, które czekają na PDF albo eksport (`_zostalo_po_zatwierdzeniu`).

    Są poza `niezaksiegowane`, bo ich księgi są pełne, ale przycisk „Dokończ księgowanie” na liście włącza się
    po niepustym braku. Bez tego zdania faktura została bez przycisku, a jedynym wyjściem było CLI."""
    return {fid: BRAK_PDF_LUB_EKSPORT for fid in faktury_ids if _zostalo_po_zatwierdzeniu(conn, fid)}


def wiersze_roku_z_brakami(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int
) -> tuple[WierszFaktury, ...]:
    """Lista faktur roku wzbogacona o to, czego im brakuje w
    księgach — jedno wywołanie dla ekranu Faktury sprzedaży.

    Sklejka `faktury` + `kpir`/`rejestr_vat` należy do `uslugi`,
    bo `faktury.widok` nie ma prawa zaglądać do ksiąg. Bez tego
    GUI widziałoby fakturę „wysłaną" i nie miało skąd wiedzieć,
    że nie ma jej w księdze.

    `cfg` jest tu WYŁĄCZNIE po to, żeby zapytać bramę `uslugi.kpir
    .wymagaj_kpir`: „brak" liczony jest względem księgi
    podatkowej, więc podmiotowi na księgach rachunkowych ta kolumna
    mówiłaby o księdze, której on nie prowadzi."""
    _wymagaj_kpir(cfg)
    braki = {f.faktura_id: f.czego_brakuje for f in niezaksiegowane(cfg, conn)}
    wiersze = faktury_roku(conn, rok)
    po_zatwierdzeniu = braki_po_zatwierdzeniu(conn, [w.id for w in wiersze])
    return tuple(
        replace(
            w,
            braki_ksiegowania=", ".join(
                z for z in (braki.get(w.id, ""), po_zatwierdzeniu.get(w.id, "")) if z
            ),
        )
        for w in wiersze
    )


@dataclass(frozen=True)
class OdswiezenieWizualizacji:
    """Co się stało z PDF-em faktury po tym, jak numer KSeF dojechał
    później niż sam dokument."""

    #: Ścieżka zapisanego PDF-u; `None`, gdy nic nie powstało.
    sciezka: Path | None = None
    #: `True`, gdy plik został właśnie zapisany (nowy albo nadpisany).
    zapisano: bool = False
    #: Wypełnione, gdy program ODMÓWIŁ odświeżenia — z powodem. Odmowa
    #: NIE jest błędem operacji księgowej: księga jest już domknięta, a
    #: PDF to wizualizacja. Ale milczenie byłoby gorsze niż odmowa.
    powod_odmowy: str | None = None


@dataclass(frozen=True)
class WynikDokonczenia:
    faktura: FakturaNiezaksiegowana
    kpir_wpis_id: int | None
    rejestr_vat_id: int | None
    eksport: list[Path]
    #: Co się stało z wizualizacją PDF. Faktura domykana trybem awarii
    #: nr 2 często nie ma jej wcale — była wysłana do KSeF, ale zapisy po
    #: stronie ksiąg (razem ze ścieżką PDF) nigdy się nie dokończyły.
    wizualizacja: OdswiezenieWizualizacji = OdswiezenieWizualizacji()
    #: Pełny tekst odmowy wpisu KPiR, gdy faktura jest już w KSeF. Rejestr VAT i PDF zapisano mimo odmowy;
    #: `None`, gdy KPiR przyjął wpis.
    odmowa_kpir: str | None = None
    #: Zdanie, gdy eksport audytowy po zatwierdzonym zapisie nie przeszedł (`nie_dokonczono_po_wysylce`);
    #: `None`, gdy eksport się udał. PDF-u dotyczy `wizualizacja.powod_odmowy`.
    nie_dokonczono: str | None = None
    #: Zdanie, gdy wiersz rejestru VAT zasilono w okresie, którego JPK jest już złożony albo wysłany bez wyniku.
    #: `None`, gdy okres jest otwarty albo rejestru VAT nie zasilano.
    korekta_jpk: str | None = None


def _data_wystawienia_z_xml(conn: sqlite3.Connection, faktura_id: int) -> date | None:
    """Data wystawienia z dokumentu faktury (FA(3), P_1), gdy wiersz jej nie ma. `None`, gdy faktura nie ma
    zapisanego pliku XML albo element nie jest datą: wtedy program nie zgaduje daty."""
    wiersz = conn.execute("SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    if wiersz is None or not wiersz[0] or not Path(wiersz[0]).is_file():
        return None
    try:
        korzen = etree.fromstring(Path(wiersz[0]).read_bytes())
    except etree.XMLSyntaxError:
        return None
    try:
        return date.fromisoformat(korzen.xpath("string(//*[local-name()='P_1'])").strip())
    except ValueError:
        return None


def _wymagaj_ponowienia_korekty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    szkic_id: int,
    numer: str,
    dane: DaneFaktury,
) -> None:
    """Korekta FK po nieudanej próbie. W spółce ponowienie odmawia: dekretacja nie księguje FK, a wysyłka
    zostawiłaby korektę w KSeF bez storna. W JDG ponowienie zostaje, z kontrolami KPiR tej korekty."""
    wiersz = conn.execute(
        "SELECT k.id, k.numer, s.typ_korekty FROM faktura_sprzedazy AS s "
        "JOIN faktura_sprzedazy AS k ON k.id = s.koryguje_fakture_id WHERE s.id = ?",
        (szkic_id,),
    ).fetchone()
    if wiersz is None:
        raise FakturyError(
            f"Korekta {numer} nie wskazuje faktury korygowanej, więc nie ma czego sprawdzić. Nic nie wysłano.",
            kod="faktury.ponow_bez_korygowanej",
        )
    korygowana_id, korygowana_numer, typ_korekty = int(wiersz[0]), str(wiersz[1]), wiersz[2]
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        raise FakturyError(
            f"Korekta {numer} (id={szkic_id}) po nieudanej próbie nie jest wysyłana ponownie: w spółce ponowienie "
            "nie księguje korekty (dekretacja odmawia FK), więc zostawiłoby ją w KSeF bez storna. Nic nie wysłano.\n"
            "CO ZROBIĆ: (1) ta sama korekta tego samego dnia: `python -m eliczydlo faktury koryguj --faktura "
            f"{korygowana_numer} ...` z tymi samymi danymi wznówi ten szkic; zmieniona treść odmówi przed wysyłką. "
            f"(2) szkic nie do wznowienia: `python -m eliczydlo faktury zamknij-szkic --id {szkic_id} --uzasadnienie "
            "\"...\" --potwierdzam`.",
            kod="faktury.ponow_fk_w_spolce",
        )
    druga = conn.execute(
        "SELECT numer, status FROM faktura_sprzedazy WHERE koryguje_fakture_id = ? AND id <> ? "
        "AND status IN ('wyslana', 'przyjeta', 'offline') LIMIT 1",
        (korygowana_id, szkic_id),
    ).fetchone()
    if druga is not None:
        raise FakturyError(
            f"Fakturę {korygowana_numer} już koryguje {druga[0]} (status {druga[1]!r}). Ponowienie {numer} dałoby "
            "drugą korektę tej samej sprzedaży. Nic nie wysłano.",
            kod="faktury.ponow_druga_korekta",
        )
    # Korekta idzie do KSeF od razu, więc jej P_1 musi być dniem wysyłki (jak w `_przygotuj_korekte`). Ponowienie
    # z datą z pierwszej próby wysłałoby ją w innym dniu niż wystawienie, więc odmowa przed wysyłką.
    dzisiaj = zegar.teraz().date()
    if dane.data_wystawienia != dzisiaj:
        raise FakturyError(
            f"Korekta {numer} ma datę wystawienia {dane.data_wystawienia.isoformat()}, a dziś jest {dzisiaj.isoformat()}. "
            "Korekta idzie do KSeF od razu, więc ponowienie z datą z pierwszej próby wysłałoby ją w innym dniu niż "
            "wystawienie. Nic nie wysłano.\n"
            f"CO ZROBIĆ: zamknij szkic (`python -m eliczydlo faktury zamknij-szkic --id {szkic_id} --uzasadnienie \"...\" "
            "--potwierdzam`) i wystaw korektę dzisiaj.",
            kod="faktury.ponow_korekta_inna_data",
        )
    rok, _miesiac, data_zdarzenia = _okres_kpir_korekty(
        conn,
        korygowana_id=korygowana_id,
        numer_korygowanej=korygowana_numer,
        typ_korekty=typ_korekty,
        data_wystawienia=dane.data_wystawienia,
    )
    kpir_model.wymagaj_remanent(conn, rok)
    _wymagaj_przed_zakonczeniem(cfg, conn, data_zdarzenia)
    from eliczydlo.uslugi import zamkniecie_okresu

    if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, okres_miesieczny(data_zdarzenia)):
        raise FakturyError(
            f"Miesiąc {okres_miesieczny(data_zdarzenia)} w KPiR jest zamknięty, a korekta {numer} zapisałaby wpis "
            "w tym miesiącu. Nic nie wysłano.",
            kod="faktury.ponow_zamkniety_miesiac",
        )


def _wymagaj_ponowienia_ksiegowego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    przygotowane: faktury_wystaw.PrzygotowanePonowienie,
    forma_zaplaty: str | None,
) -> None:
    """Kontrole księgowe zwykłego wystawienia i wznowienia szkicu, na danych z zapisanego XML i bazy: te same funkcje,
    nie drugie kopie. Od pierwszej próby mogły minąć tygodnie, więc zamknięty miesiąc KPiR, remanent,
    koniec działalności, okres ksiąg i JPK, dekret spółki oraz zaliczki ROZ sprawdza się tu PRZED wysyłką i logowaniem."""
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

    szkic_id = przygotowane.szkic.id
    seria = przygotowane.seria
    dane = faktury_odtworz.odtworz_z_bazy(conn, szkic_id)

    okres_vat = rv_model.okres_sprzedazy(conn, szkic_id)
    if rv_model.okres_zamkniety_jpk(conn, okres_vat):
        raise FakturyError(
            f"JPK za {okres_vat} jest złożony albo wysłany bez znanego wyniku, a faktura {przygotowane.szkic.numer} "
            "trafiłaby do rejestru tego okresu. Nic nie wysłano.",
            kod="faktury.ponow_zamkniety_jpk",
        )

    if seria == "FK":
        _wymagaj_ponowienia_korekty(cfg, conn, szkic_id, przygotowane.szkic.numer, dane)
        return

    spolka = uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    if seria != "ZAL" and not dane.faktura_do_paragonu and not spolka:
        _sprawdz_przychod_kpir_przed_numerem(cfg, conn, dane)
    termin = faktury_odtworz.termin_platnosci_z_xml(conn, szkic_id)
    if spolka:
        if seria == "ROZ":
            uslugi_ksiegi_dokumenty.wymagaj_terminu_roz(seria, termin)
        # Konto wpłaty ZAL wybiera ta sama funkcja co przy wystawieniu, więc dekret po przyjęciu
        # i kontrola przed wysyłką liczą je tak samo. Brak formy odmawia tu, przed logowaniem do KSeF.
        konta: dict[str, str] | None = None
        schemat_wplaty = "zaliczka_wplata"
        if uslugi_ksiegi_dokumenty.forma_zaplaty_zaliczki_wymagana(cfg, seria):
            konta, schemat_wplaty = uslugi_ksiegi_dokumenty.konta_i_schemat_wplaty_zaliczki(forma_zaplaty)
        uslugi_ksiegi_dokumenty._sprawdz_dekret_przed_numerem(
            conn, seria=seria, dane=dane, termin=termin, konta=konta, schemat_wplaty=schemat_wplaty
        )
    if seria == "ROZ":
        zaliczki_ids = faktury_odtworz.zaliczki_rozliczenia_ids(conn, szkic_id)
        faktury_wystaw.sprawdz_zaliczki_do_rozliczenia(
            conn, seria, zaliczki_ids, nabywca_nip=dane.nabywca.nip or ""
        )
        faktury_wystaw.sprawdz_tozsamosc_zaliczek(
            conn,
            zaliczki_ids,
            rodzaj_id=dane.nabywca.rodzaj_id or "",
            kod_kraju=dane.nabywca.kod_kraju or "",
            waluta=dane.waluta,
        )


def podsumowanie_ponowienia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    dzisiaj: date,
) -> faktury_wystaw.PodsumowaniePonowienia:
    """Odczyt przed ponowieniem dla okna, strony i CLI: numer, środowisko próby i P_1, a też to, czy ponowienie
    wymaga formy zapłaty. Pole formy decyduje tu usługa, a klient je tylko pokazuje. Nic nie zapisuje."""
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

    odczyt = faktury_wystaw.podsumowanie_ponowienia(conn, faktura_id, dzisiaj=dzisiaj)
    seria = conn.execute("SELECT seria FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
    return replace(
        odczyt,
        forma_zaplaty_wymagana=uslugi_ksiegi_dokumenty.forma_zaplaty_zaliczki_wymagana(cfg, str(seria)),
    )


def ponow_wysylke_zapisanej(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    forma_zaplaty: str | None = None,
    http: httpx.Client | None = None,
) -> faktury_wystaw.WynikPonowienia:
    """Ponowienie wysyłki szkicu po próbie bez wyniku: jedna usługa dla CLI, okna, strony i kolejki. Kontrole
    księgowe stoją przed wysyłką i logowaniem, a kontekst operatora niesie `operacja` do dziennika.

    `forma_zaplaty` jest potrzebna tylko dla ZAL w księgach spółki (patrz `forma_zaplaty_zaliczki_wymagana`); dla
    innych faktur jest ignorowana, jak przy wystawieniu."""
    with operacja(conn, kontekst):
        return faktury_wystaw.ponow_wysylke_zapisanej(
            cfg,
            conn,
            faktura_id,
            http=http,
            sprawdz_przed_wysylka=lambda przygotowane: _wymagaj_ponowienia_ksiegowego(
                cfg, conn, przygotowane, forma_zaplaty
            ),
        )


def dokoncz_ksiegowanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    kontekst: Kontekst,
    gtu: frozenset[str] | None = None,
    tp: bool | None = None,
) -> WynikDokonczenia:
    """Domknięcie trybu awarii nr 2 — BEZ ponownej wysyłki.

    To jest cały sens tej funkcji: faktura jest już w rejestrze
    krajowym, więc wolno dokończyć wyłącznie zapisy po stronie ksiąg.
    Żadna ścieżka stąd nie dotyka KSeF-u, bo powtórna wysyłka to
    duplikat, którego nikt nie usunie.

    Uzupełniany jest tylko brakujący element — zasilenie rejestru VAT
    jest idempotentne (UNIQUE na `faktura_sprzedazy_id`), a wpis KPiR
    powstaje tylko wtedy, gdy go nie ma.

    Miesiąc zamknięty kończy się odmową i instrukcją storna, dokładnie
    jak przy pierwszym księgowaniu — 
    nie ma tu wyjątku, bo tryb awarii nie zmienia stanu ksiąg."""
    _wymagaj_kpir(cfg)
    with operacja(conn, kontekst):
        do_zrobienia = [f for f in niezaksiegowane(cfg, conn) if f.faktura_id == faktura_id]
        if not do_zrobienia:
            # Księgi są pełne, ale PDF po zatwierdzeniu nie powstał (błąd PDF-u albo eksportu): domknięcie to
            # odtworzenie PDF-u i eksport, bez ponownego wpisu do KPiR i rejestru VAT.
            pdf = faktura_do_domkniecia_po_zatwierdzeniu(cfg, conn, faktura_id)
            do_zrobienia = [pdf] if pdf is not None else []
        if not do_zrobienia:
            raise FakturyError(
                f"Faktura id={faktura_id} nie ma niedokończonego księgowania. "
                "Listę faktur do domknięcia pokazuje `faktury niezaksiegowane`.", kod="faktury.brak_niedokonczonego_ksiegowania")
        faktura = do_zrobienia[0]

        # Straż stoi przed transakcją, nie w środku: `zaksieguj_przychod`
        # i `zasilanie_sprzedaz` obie wywracają się o `None` w dacie —
        # ta druga w dwóch różnych miejscach, zależnie od tego, czy
        # `data_sprzedazy` też jest pusta. Odmowa z nazwanym powodem
        # zamiast `TypeError` spod losowego numeru linii.
        # Data wystawienia bywa pusta po awarii bazy, a dokument wysłany do KSeF już ją niesie (P_1). Program czyta ją
        # z XML-u i zapisuje w wierszu, a bez XML-u nie zgaduje daty.
        data_wystawienia = faktura.data_wystawienia
        data_z_xml: date | None = None
        if data_wystawienia is None:
            data_z_xml = _data_wystawienia_z_xml(conn, faktura_id)
            if data_z_xml is None:
                raise FakturyError(
                    f"Faktura {faktura.numer} (id={faktura.faktura_id}) nie ma daty wystawienia, a w bazie ani w "
                    "pliku XML faktury jej nie ma. Bez niej nie ma miesiąca wpisu w KPiR ani okresu rejestru VAT, "
                    "więc księgowanie nie ruszy. Program nie zgaduje daty: przywróć plik XML tej faktury "
                    "(z kopii zapasowej) i powtórz:\n"
                    f"    python -m eliczydlo faktury dokoncz-ksiegowanie --faktura {faktura.faktura_id}",
                    kod="faktury.bez_daty_wystawienia",
                )
            data_wystawienia = data_z_xml
            faktura = replace(faktura, data_wystawienia=data_z_xml)

        # Dzień przychodu liczy się z dat faktury tą samą funkcją co przy
        # zwykłym wystawieniu (art. 14 ust. 1c PIT), nie z daty wystawienia:
        # po rozdzieleniu dat domknięcie wpisywało przychód w miesiącu wystawienia.
        okresowa = bool(
            conn.execute("SELECT usluga_okresowa FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()[0]
        )
        if okresowa and faktura.data_sprzedazy is None:
            raise FakturyError(
                f"Faktura {faktura.numer} (id={faktura.faktura_id}) jest rozliczana w okresach, ale nie ma daty "
                "sprzedaży, czyli końca okresu rozliczeniowego. Uzupełnij datę sprzedaży na fakturze.",
                kod="faktury.okresowa_bez_daty_sprzedazy",
            )
        # Oznaczenia GTU i TP sprawdza się PRZED transakcją: brak ich to odmowa, która nie może zostawić
        # wpisu KPiR bez rejestru VAT. Przy fakturze zapisują się w transakcji tylko wtedy, gdy zasilamy rejestr.
        gtu_rejestru: frozenset[str] = frozenset()
        tp_rejestru = False
        if faktura.brak_rejestru_vat:
            gtu_rejestru, tp_rejestru = rv_model.gtu_i_tp_faktury(conn, faktura.faktura_id, gtu=gtu, tp=tp)
        elif gtu is not None or tp is not None:
            # Rejestr VAT jest już zasilony: podane oznaczenia tylko się sprawdzają, niczego nie zapisują.
            rv_model.gtu_i_tp_faktury(conn, faktura.faktura_id, gtu=gtu, tp=tp)

        dzien_przychodu = dzien_przychodu_faktury(faktura.data_sprzedazy, data_wystawienia, okresowa=okresowa)
        miesiac = okres_miesieczny(dzien_przychodu)

        kpir_wpis_id: int | None = None
        rejestr_vat_id: int | None = None
        odmowa_kpir: str | None = None
        korekta_jpk: str | None = None

        with transakcja(conn):
            dziennik.zapisz_probe(
                conn,
                operacja="faktura_dokonczenie_ksiegowania",
                encja="faktura_sprzedazy",
                dane_przed={
                    "faktura_id": faktura.faktura_id,
                    "numer": faktura.numer,
                    "nr_ksef": faktura.nr_ksef,
                    "brak_kpir": faktura.brak_kpir,
                    "brak_rejestru_vat": faktura.brak_rejestru_vat,
                },
                encja_id=faktura.faktura_id,
            )

            if data_z_xml is not None:
                conn.execute(
                    "UPDATE faktura_sprzedazy SET data_wystawienia = ? WHERE id = ?",
                    (data_z_xml.isoformat(), faktura_id),
                )
                dziennik.zapisz(
                    conn,
                    operacja="faktura_uzupelnienie_daty_wystawienia",
                    encja="faktura_sprzedazy",
                    dane_przed={"faktura_id": faktura_id, "data_wystawienia": None},
                    dane_po={"data_wystawienia": data_z_xml.isoformat()},
                    encja_id=faktura_id,
                )

            # Brak wpisu KPiR liczy `niezaksiegowane` przed transakcją, więc drugi proces może go już dodać. Wpis
            # szukamy po typie źródła, bo `zrodlo_id` to też id zakupu. Drugi wpis zdwoiłby przychód.
            if faktura.brak_kpir and conn.execute(
                "SELECT 1 FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ? LIMIT 1",
                (faktura.faktura_id,),
            ).fetchone():
                faktura = replace(faktura, brak_kpir=False)

            if faktura.brak_kpir or faktura.brak_rejestru_vat:
                _wycofaj_ujecie_odrzuconej(cfg, conn, faktura.faktura_id)

            if faktura.brak_kpir:
                try:
                    # Faktura korygująca (seria FK) ma własny miesiąc i opis
                    # wpisu — wyznacza je `TypKorekty`, nie data wystawienia
                    # (`_zaksieguj_korekte_w_kpir`). Bez tego rozgałęzienia
                    # domknięcie przerwanej korekty zaksięgowałoby ją jak
                    # zwykłą fakturę „Faktura FK/…” w miesiącu wystawienia.
                    if _czy_korekta(conn, faktura.faktura_id):
                        kpir_wpis_id = _zaksieguj_korekte_w_kpir(cfg, conn, faktura.faktura_id)
                    else:
                        _wymagaj_przed_zakonczeniem(cfg, conn, dzien_przychodu)
                        if faktura.netto is None:
                            raise FakturyError(
                                _brak_kursu_kpir(faktura.numer, faktura.faktura_id), kod="kpir.brak_kursu_nbp"
                            )
                        kpir_wpis_id = kpir_model.zaksieguj_przychod(
                            conn,
                            rok=dzien_przychodu.year,
                            miesiac=miesiac,
                            data_zdarzenia=dzien_przychodu,
                            kraj_kontrahenta=faktura.nabywca_kod_kraju,
                            nip_kontrahenta=faktura.nabywca_nip,
                            nazwa_kontrahenta=faktura.nabywca_nazwa,
                            opis=f"Faktura {faktura.numer}",
                            kwota_netto=faktura.netto,
                            nip_pracodawcow=cfg.nip_pracodawcow,
                            nr_ksef=faktura.nr_ksef,
                            potwierdzono_9a=faktura.potwierdzono_9a,
                            zrodlo_id=faktura.faktura_id,
                        )
                except (KpirError, FakturyError) as blad:
                    # Faktura jest już w KSeF: odmowa KPiR wraca wynikiem, a rejestr VAT
                    # i PDF zapisują się dalej, bo nie zależą od wpisu KPiR.
                    odmowa_kpir = _odmowa_kpir_po_wysylce(
                        blad,
                        faktura_id=faktura.faktura_id,
                        numer=faktura.numer,
                        nr_ksef=faktura.nr_ksef,
                        miesiac=miesiac,
                        dzien_przychodu=dzien_przychodu,
                        slad_dziennika="faktura_dokonczenie_ksiegowania",
                    )
                    _zapisz_odmowe_kpir(conn, "faktura_dokonczenie_ksiegowania", faktura.faktura_id, odmowa_kpir)

            if faktura.brak_rejestru_vat:
                okres_vat = rv_model.okres_sprzedazy(conn, faktura.faktura_id)
                if rv_model.okres_zamkniety_jpk(conn, okres_vat):
                    korekta_jpk = (
                        f"JPK za {okres_vat} jest złożony albo wysłany bez znanego wyniku, trzeba wysłać "
                        "korektę ewidencji (art. 109 ust. 3e ustawy o VAT)."
                    )
                rv_model.zapisz_gtu_i_tp(conn, faktura.faktura_id, gtu_rejestru, tp_rejestru)
                rejestr_vat_id = rv_model.zasilanie_sprzedaz(
                    conn, faktura.faktura_id, gtu=gtu_rejestru, tp=tp_rejestru
                )

            dziennik.zapisz(
                conn,
                operacja="faktura_dokonczenie_ksiegowania",
                encja="faktura_sprzedazy",
                dane_przed={"faktura_id": faktura.faktura_id},
                dane_po={
                    "kpir_wpis_id": kpir_wpis_id,
                    "rejestr_vat_id": rejestr_vat_id,
                    "odmowa_kpir": odmowa_kpir is not None,
                },
                encja_id=faktura.faktura_id,
            )

        # Zapis z transakcji jest zatwierdzony, więc PDF i eksport idą PO nim. Ich błąd wraca jako
        # `nie_dokonczono`/`powod_odmowy` i trafia do dziennika: bez tego kolejne `dokoncz-ksiegowanie`
        # nie miałoby czego domknąć (`_zostalo_po_zatwierdzeniu`).
        wizualizacja = odswiez_pdf_po_zatwierdzeniu(cfg, conn, faktura_id)
        # Wpis KPiR idzie w roku dnia przychodu, a numer faktury niesie rok wystawienia: eksport obu lat.
        lata = sorted({faktura.rok, dzien_przychodu.year})
        eksport: list[Path] = []
        # Odmowa PDF-u wynikiem to niedokończony zapis, tak jak wyjątek: kod wyjścia dokończenia to odnotowuje.
        nie_dokonczono: str | None = wizualizacja.powod_odmowy
        try:
            eksport = [plik for rok_pliku in lata for plik in eksportuj_po_zmianie(cfg, conn, rok_pliku)]
        except Exception as blad_eksportu:
            zdanie_eksportu = nie_dokonczono_po_wysylce(
                conn,
                faktura_id=faktura.faktura_id,
                numer=faktura.numer,
                nr_ksef=faktura.nr_ksef,
                slad="faktura_dokonczenie_ksiegowania",
                blad=blad_eksportu,
            )
            nie_dokonczono = zdanie_eksportu if nie_dokonczono is None else f"{nie_dokonczono}\n{zdanie_eksportu}"

        return WynikDokonczenia(
            faktura=faktura,
            kpir_wpis_id=kpir_wpis_id,
            rejestr_vat_id=rejestr_vat_id,
            eksport=eksport,
            wizualizacja=wizualizacja,
            odmowa_kpir=odmowa_kpir,
            nie_dokonczono=nie_dokonczono,
            korekta_jpk=korekta_jpk,
        )


def _certyfikat_kod_ii(cfg: Konfiguracja, srodowisko: str, *, offline: bool) -> CertyfikatOffline | None:
    """Certyfikat do KOD II tylko dla faktury offline. Brak pliku daje `None`
    (wołający wstrzymuje PDF), uszkodzony plik to `SekretyError`: wtedy nie
    ma czego cicho pominąć."""
    if not offline:
        return None
    return wczytaj_certyfikat_offline_ksef(cfg, srodowisko)


def certyfikat_kod_ii_przy_wystawieniu(
    cfg: Konfiguracja, srodowisko: str, *, offline: bool
) -> CertyfikatOffline | None:
    """Przy wystawieniu brak albo błąd certyfikatu nie zatrzymuje faktury: PDF
    po prostu nie powstaje (`pdf_bez_kodu_ii`), a powstaje po dosłaniu faktury
    do KSeF; przyczynę odmowy niesie wynik `ksef dosylka` (`wizualizacja.powod_odmowy`). Wołają ją oba tory ksiąg, JDG i spółka."""
    try:
        return _certyfikat_kod_ii(cfg, srodowisko, offline=offline)
    except (KonfiguracjaError, SekretyError):
        return None


def _srodowisko_faktury(conn: sqlite3.Connection, faktura_id: int) -> str | None:
    """Środowisko KSeF, w którym faktura jest albo ma być: z przyjętej (albo wysłanej) próby, a dla faktury
    offline z zapisu wystawienia albo dosyłki (`srodowisko_offline`, migracja 0277). `None`, gdy żadnego nie
    ma. Program nie zgaduje: stopka i certyfikat KOD II zależą od tego środowiska, a domyślne z configu
    bywa inne niż to, w którym faktura poszła."""
    proba = conn.execute(
        "SELECT srodowisko FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NOT NULL "
        "AND wynik IN ('przyjeta', 'wyslana') ORDER BY id DESC LIMIT 1",
        (faktura_id,),
    ).fetchone()
    if proba is not None:
        return str(proba[0])
    wiersz = conn.execute("SELECT srodowisko_offline FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)).fetchone()
    if wiersz is None or wiersz[0] is None:
        return None
    return str(wiersz[0])


def odswiez_wizualizacje(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int
) -> OdswiezenieWizualizacji:
    """Generuje PDF faktury na nowo, z numerem KSeF, który jest w bazie
    TERAZ.

    Wizualizacja powstawała dotąd DOKŁADNIE RAZ — przy wystawieniu, z
    numerem KSeF znanym w tamtej chwili. Faktura wystawiona w trybie
    offline24 dostaje ten numer dopiero przy `ksef dosylka` albo przy
    rozstrzygnięciu przerwanej próby, a faktura domknięta trybem awarii
    nr 2 (`dokoncz_ksiegowanie`) nie miała PDF-u w ogóle. W obu
    przypadkach na dysku zostawał dokument, który zaprzeczał stanowi
    księgi.

    ŹRÓDŁEM JEST ZAPISANY XML, nie baza. `DaneFaktury` odtwarza się z
    pliku, który poszedł (albo miał pójść) do KSeF, i sprawdza bajt w
    bajt, że z odtworzonych danych powstaje dokładnie ten sam XML —
    `faktury.odtworz.sprawdz_odtworzenie`. Odtworzenie, którego nie da
    się potwierdzić, kończy się ODMOWĄ: ten PDF idzie do kontrahenta i
    nie wolno mu się różnić od dokumentu w rejestrze krajowym.

    Środowisko na stopce i w certyfikacie KOD II bierze się z zapisu próby wysyłki albo
    `srodowisko_offline`, a nie z domyślnego z konfiguracji. Bez takiego zapisu odmowa."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT numer, status, nr_ksef, sciezka_xml, sciezka_pdf, tryb_wystawienia FROM faktura_sprzedazy "
        "WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if wiersz is None:
        raise ValueError(f"Nie ma faktury sprzedaży #{faktura_id}.")
    if not wiersz["sciezka_xml"]:
        return OdswiezenieWizualizacji(
            powod_odmowy=(
                f"Faktura {wiersz['numer']} nie ma zapisanego XML — nie ma z "
                "czego odtworzyć wizualizacji."
            )
        )

    sciezka_xml = Path(wiersz["sciezka_xml"])
    if not sciezka_xml.is_file():
        return OdswiezenieWizualizacji(
            powod_odmowy=(
                f"Plik XML faktury {wiersz['numer']} nie istnieje ({sciezka_xml}) "
                "— wizualizacji nie da się odtworzyć bez zmiany treści faktury."
            )
        )

    xml_bytes = sciezka_xml.read_bytes()
    try:
        dane = faktury_odtworz.odtworz_z_bazy(conn, faktura_id)
        faktury_odtworz.sprawdz_odtworzenie(dane, xml_bytes)
    except (FakturyError, ValueError) as blad:
        return OdswiezenieWizualizacji(
            sciezka=Path(wiersz["sciezka_pdf"]) if wiersz["sciezka_pdf"] else None,
            powod_odmowy=(
                f"Nie odtworzono danych faktury {wiersz['numer']} pewnie, więc "
                f"PDF został BEZ ZMIAN: {blad}"
            ),
        )

    # Ta funkcja biegnie PO krokach KSeF (dosyłka, rozstrzygnięcie próby,
    # dokończenie) — zła sekcja [faktura] ma tu dać odmowę jak każda inna,
    # a nie wyjątek, który przerwałby pętlę dosyłki.
    try:
        marka = wizualizacja.marka_z_konfiguracji(cfg)
    except KonfiguracjaError as blad:
        return OdswiezenieWizualizacji(
            sciezka=Path(wiersz["sciezka_pdf"]) if wiersz["sciezka_pdf"] else None,
            powod_odmowy=f"PDF faktury {wiersz['numer']} został BEZ ZMIAN: {blad}",
        )
    sciezka_pdf = sciezka_xml.with_suffix(".pdf")
    offline = wiersz["tryb_wystawienia"] == "offline"
    srodowisko = _srodowisko_faktury(conn, faktura_id)
    if srodowisko is None:
        # `ksef srodowisko-offline` przyjmuje tylko fakturę w statusie 'offline'. Faktura wysłana online ma
        # środowisko w zakończonej próbie wysyłki; bez niej żadne polecenie programu go nie uzupełni.
        otwarta = conn.execute(
            "SELECT id FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NULL ORDER BY id DESC LIMIT 1",
            (faktura_id,),
        ).fetchone()
        if wiersz["status"] == "offline":
            dalej = (
                "Ustal je poleceniem `ksef srodowisko-offline --faktura-id ID --srodowisko test|prod` i powtórz."
            )
        elif otwarta is not None:
            dalej = (
                f"Faktura ma otwartą próbę wysyłki nr {otwarta[0]}: `ksef rozstrzygnij --proba {otwarta[0]}` "
                "zapyta KSeF, czy faktura doszła; wtedy próba dostaje wynik i środowisko staje się znane."
            )
        else:
            dalej = (
                f"Faktura ma status {wiersz['status']!r}, a `ksef srodowisko-offline` przyjmuje tylko faktury "
                "w statusie 'offline', więc tu nie pomoże. Program nie ma polecenia, które dopisze środowisko "
                "do faktury bez zakończonej próby wysyłki; trzeba zgłosić brak tej próby."
            )
        return OdswiezenieWizualizacji(
            sciezka=Path(wiersz["sciezka_pdf"]) if wiersz["sciezka_pdf"] else None,
            powod_odmowy=(
                f"PDF faktury {wiersz['numer']} został BEZ ZMIAN: nie wiadomo, w którym środowisku KSeF "
                f"jest faktura. {dalej}"
            ),
        )
    try:
        kod_ii = _certyfikat_kod_ii(cfg, srodowisko, offline=offline)
    except (KonfiguracjaError, SekretyError) as blad:
        return OdswiezenieWizualizacji(
            sciezka=Path(wiersz["sciezka_pdf"]) if wiersz["sciezka_pdf"] else None,
            powod_odmowy=f"PDF faktury {wiersz['numer']} został BEZ ZMIAN: {blad}",
        )
    if wizualizacja.pdf_bez_kodu_ii(offline=offline, nr_ksef=wiersz["nr_ksef"], kod_ii=kod_ii):
        return OdswiezenieWizualizacji(
            sciezka=Path(wiersz["sciezka_pdf"]) if wiersz["sciezka_pdf"] else None,
            powod_odmowy=(
                f"PDF faktury {wiersz['numer']} został BEZ ZMIAN: faktura offline bez numeru KSeF "
                "wymaga certyfikatu offline (KOD II), a ten nie jest wczytany."
            ),
        )
    with transakcja(conn):
        conn.execute(
            "UPDATE faktura_sprzedazy SET sciezka_pdf = ? WHERE id = ?",
            (str(sciezka_pdf), faktura_id),
        )
        po_zatwierdzeniu(
            conn,
            lambda: wizualizacja.generuj_pdf(
                dane,
                xml_bytes,
                srodowisko=srodowisko,
                nr_ksef=wiersz["nr_ksef"],
                sciezka_wyjsciowa=sciezka_pdf,
                marka=marka,
                offline=offline,
                kod_ii=kod_ii,
            ),
        )
    return OdswiezenieWizualizacji(sciezka=sciezka_pdf, zapisano=True)


def odswiez_pdf_po_zatwierdzeniu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    slad: str = "faktura_dokonczenie_ksiegowania",
    polecenie: str | None = None,
) -> OdswiezenieWizualizacji:
    """`odswiez_wizualizacje` dla domykania ksiąg: zapis jest już zatwierdzony, więc błąd PDF-u nie
    cofa KPiR ani rejestru VAT. Błąd idzie do dziennika jako `nie_dokonczono` (`nie_dokonczono_po_wysylce`),
    żeby `_zostalo_po_zatwierdzeniu` widziało do domknięcia PDF i kolejne `dokoncz-ksiegowanie` go odtworzyło.
    Odmowa PDF-u wynikiem (brak certyfikatu KOD II, zła sekcja [faktura]) też idzie do dziennika, bo bez śladu
    `_zostalo_po_zatwierdzeniu` nie widzi PDF-u do domknięcia. Wraca jako powód odmowy, tak jak `nie_dokonczono`
    przy wystawieniu."""
    try:
        wynik = odswiez_wizualizacje(cfg, conn, faktura_id)
    except Exception as blad:
        numer, nr_ksef = conn.execute(
            "SELECT numer, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
        ).fetchone()
        return OdswiezenieWizualizacji(
            powod_odmowy=nie_dokonczono_po_wysylce(
                conn,
                faktura_id=faktura_id,
                numer=str(numer),
                nr_ksef=nr_ksef,
                slad=slad,
                blad=blad,
                polecenie=polecenie,
            )
        )
    if wynik.powod_odmowy is None:
        return wynik
    # Odmowa wynikiem zostawia ten sam ślad co wyjątek: bez niego `_zostalo_po_zatwierdzeniu` nie widzi PDF-u
    # do domknięcia, a po poprawie configu nie ma czego dokończyć.
    numer, nr_ksef = conn.execute(
        "SELECT numer, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    return OdswiezenieWizualizacji(
        sciezka=wynik.sciezka,
        zapisano=wynik.zapisano,
        powod_odmowy=_zdanie_nie_dokonczono(
            conn,
            faktura_id=faktura_id,
            numer=str(numer),
            nr_ksef=nr_ksef,
            slad=slad,
            powod=wynik.powod_odmowy,
            polecenie=polecenie,
        ),
    )


def _zostalo_po_zatwierdzeniu(conn: sqlite3.Connection, faktura_id: int) -> bool:
    """Czy po zatwierdzonym zapisie zostało coś do domknięcia (PDF albo eksport), i nic tego jeszcze nie zamknęło.

    Dowodem jest dziennik, nie stan plików: `nie_dokonczono` powstaje tylko przy błędzie po zatwierdzeniu, a
    udane domknięcie zostawia wpis `faktura_dokonczenie_*` z tym samym `encja_id`. Dziennik jest append-only, więc
    liczy się kolejność id. Zabity proces nie zostawia wpisu `nie_dokonczono`, więc wysłana faktura, której XML jest
    na dysku, a PDF zapisany w bazie i nieobecny na dysku, też jest do domknięcia. Bez XML nic nie zgadujemy."""
    wysylka = conn.execute(
        "SELECT status, sciezka_xml, sciezka_pdf FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    if (
        wysylka is not None
        and wysylka[0] in ("wyslana", "przyjeta", "offline")
        and wysylka[1]
        and Path(wysylka[1]).is_file()
        and wysylka[2]
        and not Path(wysylka[2]).is_file()
    ):
        return True
    porazka = conn.execute(
        "SELECT MAX(id) FROM dziennik_zdarzen WHERE encja = 'faktura_sprzedazy' AND encja_id = ? "
        "AND operacja LIKE '%.nie_dokonczono'",
        (faktura_id,),
    ).fetchone()[0]
    if porazka is None:
        return False
    domkniecie = conn.execute(
        "SELECT MAX(id) FROM dziennik_zdarzen WHERE encja = 'faktura_sprzedazy' AND encja_id = ? "
        "AND operacja IN ('faktura_dokonczenie_ksiegowania', 'faktura_dokonczenie_dekretacji')",
        (faktura_id,),
    ).fetchone()[0]
    return domkniecie is None or domkniecie < porazka


def faktura_do_domkniecia_po_zatwierdzeniu(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int
) -> FakturaNiezaksiegowana | None:
    """Faktura, której KPiR i rejestr VAT są zapisane, a po zatwierdzeniu został błąd PDF-u albo eksportu.

    Taki stan nie ma braków w `niezaksiegowane` (księgi są pełne), więc `dokoncz-ksiegowanie` musi go obsługiwać
    osobno: odtworzy PDF i wykona eksport, bez ponownego wpisu. `None`, gdy nic nie zostało.

    Flagi `brak_kpir` i `brak_rejestru_vat` są tu wymuszone na `False`: wołający wie, że faktury nie ma
    w `niezaksiegowane` (spółka ma inne zapytanie o braki, więc jej flagi byłyby fałszywe)."""
    if not _zostalo_po_zatwierdzeniu(conn, faktura_id):
        return None
    poprzednie_row_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersze = conn.execute(_ZAPYTANIE_FAKTURA_PO_ID, (faktura_id,)).fetchall()
    finally:
        conn.row_factory = poprzednie_row_factory
    faktury = _faktury_z_wierszy(cfg, conn, wiersze)
    if not faktury:
        return None
    return replace(faktury[0], brak_kpir=False, brak_rejestru_vat=False)


@dataclass(frozen=True)
class WynikWystawieniaIZaksiegowania:
    wystawienie: WynikWystawienia
    #: `None` tylko, gdy zapis po wysyłce padł zanim zbudowano dane (patrz `nie_dokonczono`).
    dane: DaneFaktury | None
    #: `None`, gdy faktura offline bez numeru KSeF nie ma certyfikatu KOD II: PDF
    #: powstanie po dosłaniu (`odswiez_wizualizacje`).
    sciezka_pdf: Path | None
    #: `None` dla zaliczki (seria ZAL): zaliczka nie jest przychodem w KPiR.
    kpir_wpis_id: int | None
    #: `None`, gdy zapis rejestru VAT nie doszedł do skutku (patrz `nie_dokonczono`).
    rejestr_vat_id: int | None
    eksport: list[Path]
    #: Zdanie o zapisie przychodu po terminie (§ 11 ust. 2 rozporządzenia o KPiR). `None`, gdy
    #: termin nie minął albo wpisu KPiR nie ma (zaliczka).
    ostrzezenie_zapisu: str | None = None
    #: Pełny tekst odmowy wpisu KPiR po wysyłce do KSeF (rejestr VAT zapisany). `None`, gdy KPiR przyjął wpis.
    odmowa_kpir: str | None = None
    #: Zdanie dla właściciela, gdy faktura jest w KSeF, a zapis po wysyłce padł wyjątkiem. `None`, gdy
    #: zapis się dopełnił. Wtedy nie wolno wysyłać ponownie: numer KSeF jest już zajęty.
    nie_dokonczono: str | None = None


def sprawdz_przed_numerem(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    nabywca_nip: str,
    potwierdzono_9a: bool,
    tryb: TrybWystawienia,
    srodowisko: str | None,
) -> None:
    """Odmowy `wystaw_i_zaksieguj`, które padają PRZED rezerwacją numeru:
    tor KPiR, zły wpis `[faktura]` w configu (wizualizacja PDF czytana przed
    KSeF), art. 9a, rachunek własny i otwarta próba KSeF na niedokończonym
    szkicu. Adapter planu TORU KPiR woła to przed oznaczeniem planu jako
    `wystawiana`; tor ksiąg ma lustro
    `uslugi.ksiegi_dokumenty.sprawdz_przed_numerem`, bo ta brama toru
    odmawiałaby spółce zamiast sprawdzić wspólne warunki.
    `wystaw_i_zaksieguj` sprawdza to samo przez `wystaw`."""
    _wymagaj_kpir(cfg)
    wizualizacja.marka_z_konfiguracji(cfg)
    faktury_wystaw.sprawdz_przed_numerem(
        cfg,
        conn,
        rok=rok,
        seria="FV",
        nabywca_nip=nabywca_nip,
        potwierdzono_9a=potwierdzono_9a,
        tryb=tryb,
        srodowisko=srodowisko,
    )


def sprawdz_zaliczki_przed_numerem(
    conn: sqlite3.Connection,
    seria: Seria,
    zaliczki_ids: tuple[int, ...],
    *,
    nabywca_nip: str,
    probe: DaneFaktury,
    rok: int,
) -> None:
    """Odmowy zaliczek, które `wystaw` zgłasza PRZED rezerwacją numeru (art. 106f ust. 3): zaliczka innego nabywcy,
    już rozliczona, w innym stanie albo w innej walucie, oraz data wystawienia w innym roku niż rok serii.
    Tylko odczyt, bez zapisu i bez numeru. `probe` to treść
    zbudowana z numerem o właściwym kształcie, tak jak w `wystaw`; tożsamość nabywcy ROZ czyta z niej, a nie z formularza."""
    faktury_wystaw.sprawdz_zaliczki_do_rozliczenia(conn, seria, zaliczki_ids, nabywca_nip=nabywca_nip)
    if seria == "ROZ":
        faktury_wystaw.sprawdz_tozsamosc_zaliczek(
            conn,
            zaliczki_ids,
            rodzaj_id=probe.nabywca.rodzaj_id,
            kod_kraju=probe.nabywca.kod_kraju,
            waluta=probe.waluta,
        )
    faktury_wystaw.sprawdz_rok_serii(probe, rok)


def zaliczka_z_napisow(kwota_zaplaty: str, stawka: str, data_otrzymania: str) -> DaneZaliczki:
    """Kwota zapłaty, stawka i data otrzymania z NAPISÓW formularza (okno, strona, kolejka) na
    `DaneZaliczki`. Kwota przez `core.kwoty.parsuj_kwote`: odmowa przy złym formacie, bez wartości
    domyślnej (reguła 5). Adapter w `klienci/` nie zna `Decimal` (test architektury)."""
    try:
        kwota = parsuj_kwote(kwota_zaplaty)
        data = date.fromisoformat(data_otrzymania)
    except (NieprawidloweDaneError, ValueError) as blad:
        raise FakturyError(f"Zła kwota albo data zaliczki: {blad}", kod="faktury.zaliczka_dane") from blad
    # Nowa zaliczka musi mieć dodatnią kwotę (`DaneFaktury` odmawia zera). Zero niesie tylko korekta KOR_ZAL, która
    # zwraca całość; tę funkcję wołają wyłącznie nowe ZAL, więc odmowa jest tu, przed numerem i wysyłką.
    if kwota <= 0:
        raise FakturyError(
            "Kwota zapłaty zaliczki musi być dodatnia. Zerową zaliczkę zwraca korekta zaliczki do 0,00 (KOR_ZAL), "
            "a nowa zaliczka z kwotą 0 nie ma czego dokumentować.",
            kod="faktury.zaliczka_dane",
        )
    # Stawka zawężona do Literal zaliczki (S_P). Inna wartość to odmowa po polsku, nie wyjątek z `__post_init__`.
    stawka_zawezona = next((s for s in STAWKI_ZALICZKI if s == stawka), None)
    if stawka_zawezona is None:
        raise FakturyError(
            f"Stawka zaliczki {stawka!r} nie ma wartości S_P — dopuszczone: {', '.join(STAWKI_ZALICZKI)}.",
            kod="faktury.zaliczka_dane",
        )
    return DaneZaliczki(kwota_zaplaty=kwota, stawka=stawka_zawezona, data_otrzymania=data)


def zaliczki_do_rozliczenia(
    conn: sqlite3.Connection, zaliczki_ids: tuple[int, ...]
) -> tuple[ZaliczkaRozliczana, ...]:
    """Zaliczki ZAL z bazy w postaci, z której `DaneFaktury` odlicza je w ROZ
    (art. 106f ust. 3). Stan zaliczki to stan PO jej przyjętej korekcie (KOR_ZAL), a bez
    korekty XML zaliczki (`faktury.odtworz.zaliczka_do_rozliczenia`)."""
    wynik: list[ZaliczkaRozliczana] = []
    for zaliczka_id in zaliczki_ids:
        wiersz = conn.execute(
            "SELECT numer, seria FROM faktura_sprzedazy WHERE id = ?", (zaliczka_id,)
        ).fetchone()
        if wiersz is None:
            raise FakturyError(
                f"Nie ma faktury zaliczkowej #{zaliczka_id}.", kod="faktury.wystaw_faktury")
        if wiersz[1] != "ZAL":
            raise FakturyError(
                f"{wiersz[0]} nie jest fakturą zaliczkową (seria {wiersz[1]}), więc nie da się jej rozliczyć.",
                kod="faktury.wystaw_faktury")
        wynik.append(faktury_odtworz.zaliczka_do_rozliczenia(conn, zaliczka_id))
    return tuple(wynik)


def _ostrzezenie_zapisu_przychodu(dane: DaneFaktury, kpir_wpis_id: int | None, *, ryczalt: bool = False) -> str | None:
    """Zdanie o zapisie przychodu po terminie z KPiR (§ 11 ust. 2 rozporządzenia). Liczy je
    wystawienie zwykłe i korekta, więc okno, strona i CLI dostają ten sam tekst. Bez wpisu
    KPiR (zaliczka, spółka) nie ma czego pilnować. Przy ryczałcie zamiast terminu KPiR mówi, gdzie
    wpisać przychód, bo bez tego zdania przychód faktury zostałby poza ewidencją."""
    if ryczalt:
        return (
            "Podatnik na ryczałcie: przychód tej faktury nie idzie do KPiR. Wpisz go w ewidencji przychodów "
            "ryczałtu: `ryczalt przychod dodaj` (dowód: numer faktury; punkt art. 12 podajesz sam)."
        )
    if kpir_wpis_id is None:
        return None
    return terminarz_model.ostrzezenie_zapisu_przychodu(
        okres_miesieczny(data_przychodu_pit(dane.data_sprzedazy, dane.data_wystawienia, okresowa=dane.usluga_okresowa)),
        zegar.teraz().date(),
    )


def _sprawdz_nowy_miesiac_zastepczej(conn: sqlite3.Connection, odrzucona_id: int, data_sprzedazy: date) -> None:
    """Zmiana daty sprzedaży zastępczej przenosi sprzedaż do miesiąca `data_sprzedazy`: jego KPiR musi być
    otwarty, a JPK_V7M za ten miesiąc jeszcze niewysłany. Sprawdzane PRZED numerem (reguła 8)."""
    data_odrzuconej = conn.execute(
        "SELECT data_sprzedazy FROM faktura_sprzedazy WHERE id = ?", (odrzucona_id,)
    ).fetchone()[0]
    if str(data_odrzuconej) == data_sprzedazy.isoformat():
        return
    miesiac = f"{data_sprzedazy:%Y-%m}"
    kpir_model.wymagaj_miesiac_otwarty(conn, miesiac)
    if rv_model.okres_zamkniety_jpk(conn, miesiac):
        raise FakturyError(
            f"JPK za {miesiac} jest złożony albo wysłany bez znanego wyniku, a zastępcza z datą sprzedaży w tym okresie zmieniłaby ten plik. "
            "Program nie koryguje złożonego JPK.",
            kod="faktury.zastepcza_po_wyslanym_jpk",
        )


def _sprawdz_jpk_wiersza_odrzuconej(conn: sqlite3.Connection, odrzucona_id: int, *, kod: str) -> None:
    """Wiersz rejestru VAT odrzuconej faktury nie zejdzie, gdy JPK za jego okres (albo za późniejszy, który go
    niesie) jest złożony albo wysłany bez wyniku. Ta sama reguła przed numerem, przy zdejmowaniu ujęcia i przy
    dosyłce."""
    okres = rv_model.okres_wiersza_zamkniety_jpk(conn, odrzucona_id)
    if okres is not None:
        raise FakturyError(
            f"JPK obejmujący {okres} (albo późniejszy okres, który go niesie) jest złożony albo wysłany bez "
            "znanego wyniku, a zdjęcie ujęcia odrzuconej faktury zmieniłoby ten okres. Wymagałoby to korekty "
            "złożonego JPK, której program nie robi.",
            kod=kod,
        )


def _sprawdz_zastapienie_przed_numerem(conn: sqlite3.Connection, odrzucona_id: int) -> None:
    """Odmowa PRZED rezerwacją numeru zastępczej, gdy ujęcia odrzuconej (albo którejś z faktur,
    które zastąpiła) nie da się zdjąć: miesiąc jej wpisu KPiR jest zamknięty albo JPK_V7M za okres
    jej wiersza rejestru jest już wysłany. Po wysyłce do KSeF takiej odmowy nie ma czym odwrócić."""
    for id_odrzuconej in faktury_wystaw.lancuch_odrzuconych(conn, odrzucona_id):
        for wiersz in conn.execute(
            "SELECT DISTINCT miesiac FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?",
            (id_odrzuconej,),
        ).fetchall():
            if kpir_model.czy_miesiac_zamkniety(conn, str(wiersz[0])):
                raise FakturyError(
                    "Faktura odrzucona przez KSeF była ujęta w KPiR w zamkniętym miesiącu "
                    f"{wiersz[0]}. Zdjęcie jej ujęcia wymagałoby wpisu w tym miesiącu, a program go nie otwiera.\n"
                    "CO ZROBIĆ: nie wystawiaj zastępczej, dopóki miesiąc jest zamknięty, albo uzgodnij z biurem sposób ujęcia.",
                    kod="faktury.zastepcza_w_zamknietym_miesiacu",
                )
        _sprawdz_jpk_wiersza_odrzuconej(conn, id_odrzuconej, kod="faktury.zastepcza_po_wyslanym_jpk")


def _wycofaj_ujecie_odrzuconej(cfg: Konfiguracja, conn: sqlite3.Connection, zastepcza_id: int) -> None:
    """Zdejmuje z księgi sprzedaż faktur odrzuconych przez KSeF, które zastępuje `zastepcza_id`:
    bezpośredniego poprzednika i cały łańcuch wcześniejszych zastępstw (`_lancuch_odrzuconych`).

    Faktura offline jest w KPiR i w rejestrze VAT od wystawienia. Dosyłka ją odrzuca, więc
    w KSeF jej nie ma, a zastępcza księgowałaby tę samą sprzedaż drugi raz. Tu: ujemny wpis
    KPiR w miesiącu pierwotnego wpisu (saldo wpisów odrzuconej wychodzi zero) i usunięcie
    jej wiersza rejestru VAT. Odrzucona online nie ma ujęcia, więc nic się nie dzieje.
    Idempotentne: kolejne wywołanie nie widzi już salda ani wiersza."""
    conn.row_factory = sqlite3.Row
    zastepujaca = zastepcza_id
    while True:
        odrzucona_id = conn.execute(
            "SELECT zastepuje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (zastepujaca,)
        ).fetchone()[0]
        if odrzucona_id is None:
            return
        odrzucona = conn.execute(
            "SELECT id, numer, nabywca_kod_kraju, nabywca_nip, nabywca_nazwa, potwierdzono_9a "
            "FROM faktura_sprzedazy WHERE id = ?",
            (odrzucona_id,),
        ).fetchone()
        numer_zastepczej = conn.execute(
            "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zastepujaca,)
        ).fetchone()[0]
        _zdejmij_ujecie(cfg, conn, odrzucona, numer_zastepczej)
        zastepujaca = odrzucona_id


def _zdejmij_ujecie(
    cfg: Konfiguracja, conn: sqlite3.Connection, odrzucona: sqlite3.Row, numer_zastepczej: str | None
) -> None:
    """Zdejmuje ujęcie jednej odrzuconej faktury (KPiR w jej miesiącu i wiersz rejestru VAT).

    Odmowa JPK pada przed zapisem, a wołający (dokończenie też) wykonuje tę funkcję w transakcji, którą wycofa się w całości."""
    _sprawdz_jpk_wiersza_odrzuconej(conn, odrzucona["id"], kod="faktury.zastepcza_po_wyslanym_jpk")
    wpisy = conn.execute(
        "SELECT rok, miesiac, data_zdarzenia, kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody "
        "FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ? ORDER BY id",
        (odrzucona["id"],),
    ).fetchall()
    if wpisy:
        kol9 = sum((Decimal(str(w["kol9_wartosc_sprzedanych_towarow"])) for w in wpisy), Decimal("0"))
        kol10 = sum((Decimal(str(w["kol10_pozostale_przychody"])) for w in wpisy), Decimal("0"))
        if kol9 + kol10 != 0:
            # Storno bierze rok, miesiąc i datę z ostatniego dodatniego wpisu (po cofnięciu wykonania ostatnią pozycją
            # jest storno); gdy dodatniego nie ma, z pierwszego.
            wzorzec = _ostatni_dodatni_wpis_kpir(wpisy) or wpisy[0]
            try:
                kpir_model.zaksieguj_przychod(
                    conn,
                    rok=int(wzorzec["rok"]),
                    miesiac=str(wzorzec["miesiac"]),
                    data_zdarzenia=date.fromisoformat(str(wzorzec["data_zdarzenia"])),
                    kraj_kontrahenta=odrzucona["nabywca_kod_kraju"],
                    nip_kontrahenta=odrzucona["nabywca_nip"],
                    nazwa_kontrahenta=odrzucona["nabywca_nazwa"],
                    opis=(
                        f"Storno {odrzucona['numer']} (odrzucona przez KSeF, zastąpiona {numer_zastepczej})"
                        if numer_zastepczej is not None
                        else f"Storno {odrzucona['numer']} (odrzucona przez KSeF przy dosyłce)"
                    ),
                    kwota_netto=-kol9,
                    kol10_pozostale_przychody=-kol10,
                    nip_pracodawcow=cfg.nip_pracodawcow,
                    potwierdzono_9a=bool(odrzucona["potwierdzono_9a"]),
                    zrodlo_id=odrzucona["id"],
                )
            except KpirError as zamkniety:
                if zamkniety.kod != "kpir.miesiac_zamkniety":
                    raise
                raise FakturyError(
                    f"Storno ujęcia {odrzucona['numer']} nie mieści się w zamkniętym miesiącu KPiR. "
                    "CO ZROBIĆ: uzgodnij z biurem sposób ujęcia, zanim wystawisz zastępczą.",
                    kod="faktury.w_zamknietym_miesiacu",
                ) from zamkniety
    rv_model.wycofaj_sprzedaz(conn, odrzucona["id"])


def wycofaj_ujecie_odrzuconej_dosylki(cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int) -> None:
    """Zdejmuje ujęcie faktury offline, którą KSeF odrzucił przy dosyłce: ujemny wpis KPiR w jej miesiącu i
    usunięcie wiersza rejestru VAT. Wołane w osobnej transakcji po zapisie odrzucenia (`ksef.dosylka`), a odmowa
    (wysłany JPK_V7M) pada przed pierwszym zapisem. Idempotentne, bo saldo wpisów KPiR wychodzi zero i wiersz
    rejestru już nie istnieje."""
    _sprawdz_jpk_wiersza_odrzuconej(conn, faktura_id, kod="faktury.odrzucona_po_wyslanym_jpk")
    conn.row_factory = sqlite3.Row
    odrzucona = conn.execute(
        "SELECT id, numer, nabywca_kod_kraju, nabywca_nip, nabywca_nazwa, potwierdzono_9a "
        "FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    _zdejmij_ujecie(cfg, conn, odrzucona, numer_zastepczej=None)


def _wymagaj_nie_ryczalt(conn: sqlite3.Connection, dzien: date) -> None:
    """Wykonanie zaliczki księguje przychód w KPiR, którego ryczałt nie prowadzi. Odmowa przed zapisem; przychód
    zaliczki podatnik wpisuje w ewidencji ryczałtu sam."""
    if podatki_profil.forma_ryczalt_dnia(conn, dzien):
        raise FakturyError(
            f"Podatnik na ryczałcie ({dzien.isoformat()}) nie prowadzi KPiR, a wykonanie zaliczki wpisuje przychód "
            "do KPiR. Nic nie zostało zapisane.\n"
            "CO ZROBIĆ: wpisz przychód zaliczki w ewidencji `ryczalt przychod dodaj` (punkt i dowód podajesz sam).",
            kod="faktury.forma_ryczalt")


def _sprawdz_przychod_kpir_przed_numerem(cfg: Konfiguracja, conn: sqlite3.Connection, dane: DaneFaktury) -> None:
    """Odmowy zapisu przychodu w KPiR, które dotąd wypadały dopiero po wysyłce: zamknięty miesiąc
    przychodu, brak remanentu początkowego roku przychodu i data po końcu działalności. Ten sam predykat
    co plan (`uslugi.kartoteka.wymagaj_ksiegowania_przychodu_przed_numerem`) i ten sam dzień przychodu co przy
    zapisie (`zaksieguj_przychod_z_faktury`), więc odmowa tu jest pewna, a sieci nie ma czego cofać.
    Forma podatnika (ryczałt nie prowadzi KPiR) rozstrzyga w tym samym predykacie co plan, nie tutaj."""
    from eliczydlo.uslugi import kartoteka as uslugi_kartoteka

    uslugi_kartoteka.wymagaj_ksiegowania_przychodu_przed_numerem(
        cfg,
        conn,
        data_sprzedazy=dane.data_sprzedazy,
        data_wystawienia=dane.data_wystawienia,
        okresowa=dane.usluga_okresowa,
    )


def wystaw_i_zaksieguj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zbuduj_dane: Callable[[str], DaneFaktury],
    *,
    kontekst: Kontekst,
    rok: int,
    nabywca_nip: str,
    tryb: TrybWystawienia = "online",
    offline_przypadek: OfflinePrzypadek | None = None,
    srodowisko: str | None = None,
    potwierdzono_9a: bool = False,
    zastepuje_fakture_id: int | None = None,
    potwierdzono_zmiane_daty: bool = False,
    potwierdzono_przesuniecie_progu_oss: bool = False,
    seria: Seria = "FV",
    gtu: frozenset[str] = frozenset(),
    tp: bool = False,
    zaliczki_ids: tuple[int, ...] = (),
    zbycie_srodka_trwalego: bool = False,
    http: httpx.Client | None = None,
) -> WynikWystawieniaIZaksiegowania:
    """Wystawienie faktury, wysyłka (albo tryb offline24), zapis PDF,
    zaksięgowanie przychodu w KPIR, zasilenie rejestru VAT sprzedaży i
    eksport audytowy — jedna kompozycja, jedno wywołanie z CLI/GUI.

    Wyjątki `PodatkiError` (kod `podatki.ryzyko_utraty_liniowego`) i
    `FakturyError` (kod `faktury.wystaw_faktury`) propagują się z
    `faktury.wystaw.wystaw` bez zmiany typu — żadna mutacja (poza
    ewentualną rezerwacją numeru, patrz `faktury/wystaw.py`) nie
    następuje, więc nie ma czego eksportować."""
    _wymagaj_kpir(cfg)
    # Szata graficzna PDF czytana PRZED wysyłką do KSeF: zły wpis [faktura]
    # w config.toml ma odmówić, zanim faktura trafi do rejestru krajowego,
    # a nie zostawić jej tam bez wizualizacji.
    marka = wizualizacja.marka_z_konfiguracji(cfg)
    # Odmowy KPiR (zamknięty miesiąc, brak remanentu, data po końcu działalności) pytają PRZED
    # rezerwacją numeru i wysyłką do KSeF (AGENTS, reguła 8). Zaliczka i faktura do paragonu do KPiR nie idą.
    probe = zbuduj_dane(f"{seria}/{rok}/0")
    if seria != "ZAL" and not probe.faktura_do_paragonu:
        _sprawdz_przychod_kpir_przed_numerem(cfg, conn, probe)
    with operacja(conn, kontekst):
        # Wznowienie przerwanego szkicu bez flagi idzie po jego zapisanym wskazaniu, tak jak w `faktury.wystaw`.
        zastepuje_fakture_id = faktury_wystaw.zastepowana_wystawienia(
            conn, rok, seria, zastepuje_fakture_id, probe.nabywca
        )
        if zastepuje_fakture_id is not None:
            _sprawdz_zastapienie_przed_numerem(conn, zastepuje_fakture_id)
            if potwierdzono_zmiane_daty:
                _sprawdz_nowy_miesiac_zastepczej(conn, zastepuje_fakture_id, zbuduj_dane("PROBA").data_sprzedazy)
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane,
            rok=rok,
            nabywca_nip=nabywca_nip,
            tryb=tryb,
            offline_przypadek=offline_przypadek,
            srodowisko=srodowisko,
            potwierdzono_9a=potwierdzono_9a,
            zastepuje_fakture_id=zastepuje_fakture_id,
            potwierdzono_zmiane_daty=potwierdzono_zmiane_daty,
            potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
            seria=seria,
            gtu=gtu,
            tp=tp,
            zaliczki_ids=zaliczki_ids,
            zbycie_srodka_trwalego=zbycie_srodka_trwalego,
            http=http,
        )

        dane: DaneFaktury | None = None
        try:
            # `zbuduj_dane` jest wołane tu PONOWNIE (pierwsze wywołanie jest
            # wewnątrz `faktury_wystaw.wystaw`, przed rezerwacją numeru) —
            # wołający nie ma jak wpisać do niego rachunku bankowego, bo
            # `wystaw` czyta go dopiero PO stronie bazy (
            # `_rachunek_wlasny_domyslny`), żeby był DOKŁADNIE ten sam
            # rachunek, co ten zapisany na fakturze. `replace` dokleja go
            # do świeżo zbudowanych danych przed użyciem do PDF-u — inaczej
            # wizualizacja pokazywałaby pustą linijkę mimo zapisanego wiersza.
            #
            # NIE duplikat `replace` z `faktury.wystaw.wystaw` — tamten
            # doklejał do INNEJ instancji `DaneFaktury` (tej,
            # z której powstaje XML), ta instancja jest świeża, bo
            # `zbuduj_dane` wywołane tu po raz drugi nie widzi `wynik` i nie
            # może sam wiedzieć, jaki rachunek `wystaw` rozwiązał. Usunięcie
            # TEGO `replace` zostawiłoby PDF (i `WynikWystawieniaIZaksiegowania.
            # dane`) bez rachunku mimo że baza i XML KSeF już go mają —
            # zmierzone mutacją, patrz `test_wystaw_i_zaksieguj_przenosi_rachunek_do_pdf_nie_tylko_do_wystaw`
            # w `tests/test_integracja_faktury_kpir.py`.
            dane = replace(
                zbuduj_dane(wynik.numer),
                rachunek_iban=wynik.rachunek_iban,
                rachunek_bank=wynik.rachunek_bank,
                metoda_kasowa=wynik.metoda_kasowa,
            )

            srodowisko_pdf = srodowisko or cfg.ksef_srodowisko_domyslne
            kod_ii = certyfikat_kod_ii_przy_wystawieniu(cfg, srodowisko_pdf, offline=tryb == "offline")
            sciezka_pdf = wynik.sciezka_xml.with_suffix(".pdf")
            bez_pdf = wizualizacja.pdf_bez_kodu_ii(
                offline=tryb == "offline", nr_ksef=wynik.nr_ksef, kod_ii=kod_ii
            )

            # Zapis ścieżki PDF, przychód w KPIR i rejestr VAT w JEDNEJ transakcji.
            # Do były to trzy niezależne commity: awaria po drugim z nich
            # zostawiała fakturę wysłaną do KSeF i zaksięgowaną w księdze, ale poza
            # rejestrem VAT — czyli deklarację niezgodną z księgą, bez żadnego
            # sygnału, że tak się stało.
            with transakcja(conn):
                dziennik.zapisz_probe(
                    conn,
                    operacja="faktura_zaksiegowanie",
                    encja="faktura_sprzedazy",
                    dane_przed={
                        "faktura_id": wynik.faktura_id,
                        "numer": wynik.numer,
                        "nr_ksef": wynik.nr_ksef,
                        "status_ksef": wynik.status,
                    },
                    encja_id=wynik.faktura_id,
                )
                conn.execute(
                    "UPDATE faktura_sprzedazy SET sciezka_pdf = ? WHERE id = ?",
                    (None if bez_pdf else str(sciezka_pdf), wynik.faktura_id),
                )

                # Faktura zaliczkowa nie jest przychodem w KPiR: art. 14 ust. 3 pkt 1 ustawy o PIT
                # wyłącza wpłaty na poczet dostaw wykonanych w następnych okresach. Przychód
                # wpisze faktura rozliczeniowa przy wykonaniu. Faktura do paragonu jest już w raporcie
                # kasy (§ 12 ust. 3 rozporządzenia o KPiR), więc też nie idzie do KPiR.
                kpir_wpis_id: int | None = None
                odmowa_kpir: str | None = None
                # Zastępcza za fakturę odrzuconą przez KSeF zdejmuje najpierw jej ujęcie,
                # żeby ta sama sprzedaż nie weszła do ksiąg dwa razy.
                _wycofaj_ujecie_odrzuconej(cfg, conn, wynik.faktura_id)
                przychod_do_kpir = seria != "ZAL" and not dane.faktura_do_paragonu
                dzien_przychodu_wyst = data_przychodu_pit(
                    dane.data_sprzedazy, dane.data_wystawienia, okresowa=dane.usluga_okresowa
                )
                # Ryczałt nie prowadzi KPiR: jego przychód idzie do ewidencji, którą podatnik wpisuje sam.
                ryczalt = przychod_do_kpir and podatki_profil.forma_ryczalt_dnia(conn, dzien_przychodu_wyst)
                # Usługa okresowa w walucie przed końcem okresu nie ma jeszcze kursu KPiR. Wpis dopisze
                # `faktury dokoncz-ksiegowanie` po uzupełnieniu kursu, a brak wpisu w tej chwili to nie odmowa.
                kurs_kpir_czeka = dane.netto_pln_kpir is None
                if przychod_do_kpir and not ryczalt and not kurs_kpir_czeka:
                    try:
                        kpir_wpis_id = zaksieguj_przychod_z_faktury(
                            cfg, conn, wynik, dane, potwierdzono_9a=potwierdzono_9a
                        )
                    except (KpirError, FakturyError) as blad:
                        # Faktura jest już w KSeF: odmowa wraca wynikiem, rejestr VAT i PDF zostają.
                        # KPiR w złotych: dla faktury w walucie to przychód po kursie art. 11a ustawy o PIT.
                        dzien_przychodu = data_przychodu_pit(dane.data_sprzedazy, dane.data_wystawienia, okresowa=dane.usluga_okresowa)
                        odmowa_kpir = _odmowa_kpir_po_wysylce(
                            blad,
                            faktura_id=wynik.faktura_id,
                            numer=wynik.numer,
                            nr_ksef=wynik.nr_ksef,
                            miesiac=okres_miesieczny(dzien_przychodu),
                            dzien_przychodu=dzien_przychodu,
                            slad_dziennika="faktura_zaksiegowanie",
                        )
                        _zapisz_odmowe_kpir(conn, "faktura_zaksiegowanie", wynik.faktura_id, odmowa_kpir)

                # Zasilenie rejestru VAT — czyta faktura_sprzedazy
                # (właśnie zaktualizowaną wyżej), nie zależy od kpir_wpis.
                rejestr_vat_id = rv_model.zasilanie_sprzedaz(
                    conn, wynik.faktura_id, gtu=gtu, tp=tp
                )

            # Zapis jest zatwierdzony: błąd PDF albo eksportu nie cofa KPiR ani rejestru VAT.
            # Wraca w `nie_dokonczono`, a zapisane pola zostają.
            niedokonczone: list[str] = []
            sciezka_wynik = None if bez_pdf else sciezka_pdf
            if not bez_pdf:
                try:
                    wizualizacja.generuj_pdf(
                        dane,
                        wynik.sciezka_xml.read_bytes(),
                        srodowisko=srodowisko_pdf,
                        nr_ksef=wynik.nr_ksef,
                        sciezka_wyjsciowa=sciezka_pdf,
                        marka=marka,
                        offline=tryb == "offline",
                        kod_ii=kod_ii,
                    )
                except Exception as blad_pdf:
                    sciezka_wynik = None
                    niedokonczone.append(
                        nie_dokonczono_po_wysylce(
                            conn,
                            faktura_id=wynik.faktura_id,
                            numer=wynik.numer,
                            nr_ksef=wynik.nr_ksef,
                            slad="faktura_zaksiegowanie",
                            blad=blad_pdf,
                        )
                    )
            eksport: list[Path] = []
            try:
                # Rok numeru i rok dnia przychodu bywają różne (przełom roku), więc eksport obu lat.
                lata = sorted({int(wynik.numer.split("/")[1]), data_przychodu_pit(dane.data_sprzedazy, dane.data_wystawienia, okresowa=dane.usluga_okresowa).year})
                eksport = [plik for rok_pliku in lata for plik in eksportuj_po_zmianie(cfg, conn, rok_pliku)]
            except Exception as blad_eksportu:
                niedokonczone.append(
                    nie_dokonczono_po_wysylce(
                        conn,
                        faktura_id=wynik.faktura_id,
                        numer=wynik.numer,
                        nr_ksef=wynik.nr_ksef,
                        slad="faktura_zaksiegowanie",
                        blad=blad_eksportu,
                    )
                )

            return WynikWystawieniaIZaksiegowania(
                wystawienie=wynik,
                dane=dane,
                sciezka_pdf=sciezka_wynik,
                kpir_wpis_id=kpir_wpis_id,
                rejestr_vat_id=rejestr_vat_id,
                eksport=eksport,
                ostrzezenie_zapisu=_ostrzezenie_zapisu_przychodu(dane, kpir_wpis_id, ryczalt=ryczalt),
                odmowa_kpir=odmowa_kpir,
                nie_dokonczono="\n\n".join(niedokonczone) or None,
            )
        except Exception as blad:
            # Faktura jest już w KSeF (`wynik`): każdy błąd po wysyłce wraca wynikiem z numerem, nie wyjątkiem.
            return WynikWystawieniaIZaksiegowania(
                wystawienie=wynik,
                dane=dane,
                sciezka_pdf=None,
                kpir_wpis_id=None,
                rejestr_vat_id=None,
                eksport=[],
                nie_dokonczono=nie_dokonczono_po_wysylce(
                    conn,
                    faktura_id=wynik.faktura_id,
                    numer=wynik.numer,
                    nr_ksef=wynik.nr_ksef,
                    slad="faktura_zaksiegowanie",
                    blad=blad,
                ),
            )


@dataclass(frozen=True)
class _PlanKorekty:
    """Wszystko, co `koryguj_i_zaksieguj` ustaliło przed rezerwacją numeru."""

    korygowana_id: int
    nabywca_nip: str
    potwierdzono_9a: bool
    typ_korekty: int
    zbuduj_dane: Callable[[str], DaneFaktury]
    rok_kpir: int
    #: "VAT" (FV), "ZAL" (zaliczka, KOR_ZAL) albo "ROZ" (rozliczenie, KOR_ROZ).
    rodzaj_korygowanej: str
    #: ROZ: zaliczki rozliczone przez korygowaną fakturę (korekta rozlicza te same); inaczej ().
    zaliczki_ids: tuple[int, ...]
    #: Treść korygowanej faktury odtworzona z XML (stan przed korektą); księgi spółki z niej liczą stan po.
    korygowana: DaneFaktury
    seria: Seria
    #: Korekta faktury do paragonu nie wchodzi do KPiR, bo jej korygowana też nie weszła.
    faktura_do_paragonu: bool
    #: Podatnik na ryczałcie w dniu korekty: przychód idzie do ewidencji ryczałtu, nie do KPiR.
    ryczalt: bool


@dataclass(frozen=True)
class WynikOdpiecia:
    szkic_id: int
    szkic_numer: str
    #: Numer faktury odrzuconej, od której szkic został odpięty.
    odpieta_od_numeru: str


def odepnij_zastepowana_od_szkicu(
    conn: sqlite3.Connection, *, rok: int, seria: Seria = "FV", kontekst: Kontekst
) -> WynikOdpiecia:
    """Zdejmuje ze szkicu wskazanie zastępowanej faktury. Potrzebne, gdy nowa treść ma innego nabywcę niż
    faktura odrzucona, a użytkownik nie chce ją zastąpić (`faktury_wystaw.zastepowana_wystawienia` odmawia wtedy
    wznowienia z tym wskazaniem). Szkic zostaje z tym samym numerem, a faktura odrzucona wraca do stanu sprzed
    zastąpienia. Ujęcia nie rusza: zdejmuje się je dopiero przy zaksięgowaniu zastępczej, a jej jeszcze nie ma.
    Odpięcie idzie do dziennika zdarzeń razem z poprzednim wskazaniem."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            szkic = niedokonczony_szkic(conn, rok, seria)
            if szkic is None:
                raise FakturyError(
                    f"Nie ma przerwanego szkicu faktury serii {seria} za rok {rok}, więc nie ma czego odpinać.",
                    kod="faktury.brak_szkicu",
                )
            zapisane = conn.execute(
                "SELECT zastepuje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (szkic.id,)
            ).fetchone()[0]
            if zapisane is None:
                raise FakturyError(
                    f"Szkic {szkic.numer} nie zastępuje żadnej faktury, więc nie ma czego odpinać.",
                    kod="faktury.szkic_bez_zastepowanej",
                )
            odmow_gdy_otwarta(conn, szkic.id, szkic.numer)
            numer_odrzuconej = conn.execute(
                "SELECT numer FROM faktura_sprzedazy WHERE id = ?", (zapisane,)
            ).fetchone()[0]
            # Szkic bez próby wysyłki nie ma nabywcy z KSeF: po odpięciu zapisany nabywca wraca do pustego, a nowe
            # wystawienie może go podać od nowa. Kody kraju i rodzaju id zostają, bo to kolumny NOT NULL.
            bez_proby = not ma_probe(conn, szkic.id)
            nabywca_przed = conn.execute(
                "SELECT nabywca_nazwa FROM faktura_sprzedazy WHERE id = ?", (szkic.id,)
            ).fetchone()[0]
            if bez_proby:
                conn.execute(
                    "UPDATE faktura_sprzedazy SET zastepuje_fakture_id = NULL, nabywca_nazwa = NULL, nabywca_nip = NULL, "
                    "nabywca_adres = NULL, zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                    (szkic.id,),
                )
            else:
                conn.execute(
                    "UPDATE faktura_sprzedazy SET zastepuje_fakture_id = NULL, "
                    "zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                    (szkic.id,),
                )
            dane_przed = {
                "faktura_id": szkic.id,
                "numer": szkic.numer,
                "zastepuje_fakture_id": zapisane,
                "zastepuje_numer": numer_odrzuconej,
            }
            if bez_proby:
                dane_przed["nabywca_nazwa"] = nabywca_przed
            dziennik.zapisz(
                conn,
                operacja="faktura_odpieto_zastepowana",
                encja="faktura_sprzedazy",
                dane_przed=dane_przed,
                dane_po={"faktura_id": szkic.id, "numer": szkic.numer, "zastepuje_fakture_id": None},
                encja_id=szkic.id,
            )
    return WynikOdpiecia(szkic_id=szkic.id, szkic_numer=szkic.numer, odpieta_od_numeru=numer_odrzuconej)


def _okres_rejestru_sprzedazy(conn: sqlite3.Connection, faktura_id: int) -> str | None:
    """Okres JPK, w którym rejestr VAT ujął sprzedaż faktury, albo `None`, gdy wiersza nie ma."""
    wiersz = conn.execute(
        "SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()
    return None if wiersz is None else str(wiersz[0])


def _czy_korekta(conn: sqlite3.Connection, faktura_id: int) -> bool:
    wiersz = conn.execute(
        "SELECT seria FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    return wiersz is not None and wiersz[0] == "FK"


def _dzien_ksiegowy_korekty(
    conn: sqlite3.Connection, *, korygowana_id: int, typ_korekty: int, data_wystawienia: date
) -> date | None:
    """Dzień, którym korekta trafia do księgi. Od niego zależą forma (ryczałt czy KPiR) i miesiąc wpisu.

    Ten sam wybór co `_okres_kpir_korekty`: TypKorekty=2 księguje się w dniu wystawienia korekty. TypKorekty=1
    (oraz 3, które `_okres_kpir_korekty` i tak odmawia) księguje się w miesiącu ujęcia korygowanej, więc dniem jest
    dzień przychodu korygowanej, a nie data wystawienia korekty. Forma liczona z daty wystawienia korekty dawała
    inną odpowiedź niż lista i zapis, gdy podatnik zmienił formę między tymi datami."""
    if typ_korekty == 2:
        return data_wystawienia
    wiersz = conn.execute(
        "SELECT data_sprzedazy, data_wystawienia, usluga_okresowa FROM faktura_sprzedazy WHERE id = ?",
        (korygowana_id,),
    ).fetchone()
    surowa_sprzedaz, surowe_wystawienie, okresowa = wiersz[0], wiersz[1], bool(wiersz[2])
    if surowe_wystawienie is None or (okresowa and surowa_sprzedaz is None):
        return None
    sprzedaz = date.fromisoformat(surowa_sprzedaz) if surowa_sprzedaz is not None else None
    return dzien_przychodu_faktury(sprzedaz, date.fromisoformat(surowe_wystawienie), okresowa=okresowa)


def _okres_kpir_korekty(
    conn: sqlite3.Connection,
    *,
    korygowana_id: int,
    numer_korygowanej: str,
    typ_korekty: int,
    data_wystawienia: date,
) -> tuple[int, str, date]:
    """(rok, miesiąc, data zdarzenia) wpisu KPiR faktury korygującej.

    Data zdarzenia to ZAWSZE data wystawienia korekty, bo dowodem wpisu
    jest dokument korygujący.
    `TypKorekty`=1 (skutek w dacie ujęcia faktury pierwotnej): miesiąc
    WPISU KPiR faktury korygowanej, tego, który już stoi w księdze. Gdy ten
    miesiąc różni się od miesiąca wystawienia korekty, odmowa: data korekty
    nie mieści się w miesiącu pierwotnym, a sposobu ujęcia takiej korekty
    wstecz właściciel nie rozstrzygnął (reguła 5). `TypKorekty`=2: miesiąc
    wystawienia korekty. `TypKorekty`=3 nie niesie w FA(3) daty, więc
    odmowa (reguła 5: program nie zgaduje)."""
    if typ_korekty == 2:
        return data_wystawienia.year, okres_miesieczny(data_wystawienia), data_wystawienia
    if typ_korekty != 1:
        raise FakturyError(
            f"TypKorekty={typ_korekty} nie jest obsługiwany. Program księguje korektę "
            "w dacie ujęcia faktury pierwotnej (1) albo w dacie wystawienia korekty "
            "(2); dla „daty innej” (3) FA(3) nie niesie daty, a program jej nie zgaduje.", kod="faktury.korekta_niedozwolona")
    wpisy = conn.execute(
        "SELECT rok, miesiac, data_zdarzenia FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ? ORDER BY id",
        (korygowana_id,),
    ).fetchall()
    if len(wpisy) != 1:
        raise FakturyError(
            f"Faktura {numer_korygowanej} ma {len(wpisy)} wpisów KPiR wskazujących na nią "
            "(oczekiwany dokładnie jeden). Bez jednego wpisu pierwotnego nie wiadomo, "
            "w którym miesiącu ująć korektę skutkującą w dacie faktury pierwotnej.\n"
            "CO ZROBIĆ: domknij księgowanie faktury korygowanej "
            "(`faktury niezaksiegowane`, `faktury dokoncz-ksiegowanie`) i powtórz.", kod="faktury.korekta_niedozwolona")
    rok, miesiac, _data_pierwotna = wpisy[0]
    if str(miesiac) != okres_miesieczny(data_wystawienia):
        raise FakturyError(
            f"Faktura {numer_korygowanej} jest w KPiR w miesiącu {miesiac}, a korekta "
            f"ma datę {data_wystawienia.isoformat()} (miesiąc "
            f"{okres_miesieczny(data_wystawienia)}). Korekty TypKorekty=1 z innego "
            "miesiąca niż faktura pierwotna program nie księguje: sposób ujęcia "
            "takiej korekty wstecz w KPiR czeka na decyzję właściciela.", kod="faktury.korekta_niedozwolona")
    return int(rok), str(miesiac), data_wystawienia


def _zaksieguj_korekte_w_kpir(cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int) -> int:
    """Wpis KPiR faktury korygującej `faktura_id` — RÓŻNICA przychodu
    (kol. 9 i 11, `faktura_sprzedazy.netto_przychodu` korekty: dla KOR_ROZ to różnica
    pełnego netto zamówienia, a nie kwoty pozostałej do VAT), kol. 3 = numer KSeF
    korekty, opis „Korekta FK/… do FV/…”, `zrodlo_id` = id korekty.

    Czyta wszystko z bazy, nie z pamięci wołającego: woła ją i wystawienie
    korekty (`koryguj_i_zaksieguj`), i domknięcie przerwanego księgowania
    (`dokoncz_ksiegowanie`) — obie drogi mają dać ten sam wpis."""
    conn.row_factory = sqlite3.Row
    w = conn.execute(
        """
        SELECT k.numer, k.nr_ksef, k.netto_przychodu, k.typ_korekty, k.data_wystawienia,
               k.nabywca_nip, k.nabywca_nazwa, k.nabywca_kod_kraju, k.potwierdzono_9a,
               f.id AS korygowana_id, f.numer AS numer_korygowanej
          FROM faktura_sprzedazy AS k
          JOIN faktura_sprzedazy AS f ON f.id = k.koryguje_fakture_id
         WHERE k.id = ? AND k.seria = 'FK'
        """,
        (faktura_id,),
    ).fetchone()
    if w is None:
        raise FakturyError(f"Faktura id={faktura_id} nie jest fakturą korygującą.", kod="faktury.korekta_niedozwolona")
    try:
        rok, miesiac, data_zdarzenia = _okres_kpir_korekty(
            conn,
            korygowana_id=w["korygowana_id"],
            numer_korygowanej=w["numer_korygowanej"],
            typ_korekty=w["typ_korekty"],
            data_wystawienia=date.fromisoformat(w["data_wystawienia"]),
        )
    except FakturyError as blad:
        if blad.kod != "faktury.korekta_niedozwolona":
            raise
        raise FakturyError(
            f"Korekta {w['numer']} (KSeF {w['nr_ksef']}) jest w KSeF, ale nie ma wpisu "
            f"KPiR: {blad}",
            kod="faktury.ksiegowanie_korekty_po_wysylce",
        ) from blad
    _wymagaj_przed_zakonczeniem(cfg, conn, data_zdarzenia)
    return kpir_model.zaksieguj_przychod(
        conn,
        rok=rok,
        miesiac=miesiac,
        data_zdarzenia=data_zdarzenia,
        kraj_kontrahenta=w["nabywca_kod_kraju"],
        nip_kontrahenta=w["nabywca_nip"],
        nazwa_kontrahenta=w["nabywca_nazwa"],
        opis=f"Korekta {w['numer']} do {w['numer_korygowanej']}",
        kwota_netto=Decimal(w["netto_przychodu"]),
        nip_pracodawcow=cfg.nip_pracodawcow,
        nr_ksef=w["nr_ksef"],
        potwierdzono_9a=bool(w["potwierdzono_9a"]),
        zrodlo_id=faktura_id,
    )


def _przygotuj_korekte(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    numer_korygowanej: str,
    nowe_netto: Mapping[int, Decimal] | None,
    nowa_kwota_zaplaty: Decimal | None,
    przyczyna: str,
    typ_korekty: int,
    data_wystawienia: date,
    termin_platnosci: date | None,
    dzisiaj: date,
    kpir: bool = True,
    przyczyna_od_wystawienia: bool | None = None,
    data_przyczyny: date | None = None,
    srodowisko: str | None = None,
) -> _PlanKorekty:
    """Wszystkie odmowy korekty — przed rezerwacją numeru (reguła 8).

    `kpir=False` dla ksiąg spółki: pominięte są wyłącznie sprawdzenia miesiąca KPiR, bo
    księgi spółki nie mają wpisu w miesiącu. Reszta (treść, stan przed, JPK) jest wspólna."""
    conn.row_factory = sqlite3.Row
    f = conn.execute(
        "SELECT id, seria, status, nr_ksef, data_wystawienia, potwierdzono_9a, "
        "waluta, faktura_do_paragonu FROM faktura_sprzedazy WHERE numer = ?",
        (numer_korygowanej,),
    ).fetchone()
    if f is None:
        raise FakturyError(f"Nie ma faktury sprzedaży o numerze {numer_korygowanej}.", kod="faktury.korekta_niedozwolona")
    if f["seria"] not in ("FV", "ZAL", "ROZ"):
        raise FakturyError(
            f"{numer_korygowanej} jest fakturą korygującą. Korekty korekty program nie "
            "wystawia — koryguje się fakturę podstawową, zaliczkową albo rozliczeniową.",
            kod="faktury.korekta_niedozwolona")
    if f["seria"] == "ZAL":
        if nowa_kwota_zaplaty is None or nowe_netto is not None:
            raise FakturyError(
                f"{numer_korygowanej} jest fakturą zaliczkową: korektę podaje się nową kwotą "
                "zapłaty, a nie pozycjami LP:NETTO.", kod="faktury.korekta_niedozwolona")
    elif nowe_netto is None or nowa_kwota_zaplaty is not None:
        raise FakturyError(
            f"{numer_korygowanej}: korektę podaje się pozycjami LP:NETTO, a nie kwotą zapłaty "
            "zaliczki.", kod="faktury.korekta_niedozwolona")
    if f["status"] != "przyjeta" or not f["nr_ksef"]:
        raise FakturyError(
            f"Faktura {numer_korygowanej} ma status {f['status']!r}"
            + ("" if f["nr_ksef"] else " i nie ma numeru KSeF")
            + ". Korygować wolno wyłącznie fakturę przyjętą w KSeF (status "
            "'przyjeta', z numerem KSeF) — korekta wskazuje ją numerem KSeF. "
            "Faktura odrzucona dostaje fakturę zastępczą (`faktury wystaw --zastepuje`), "
            "nie korektę.", kod="faktury.korekta_niedozwolona")
    # Korekta idzie do tego samego środowiska KSeF, w którym przyjęto fakturę korygowaną. Numer KSeF z jednego
    # środowiska w drugim nie istnieje, a wysłanej korekty nie da się cofnąć, więc odmowa idzie przed numerem.
    przyjeta_w = conn.execute(
        "SELECT srodowisko FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NOT NULL "
        "AND wynik IN ('przyjeta', 'wyslana') ORDER BY id DESC LIMIT 1",
        (f["id"],),
    ).fetchone()
    docelowe = srodowisko or cfg.ksef_srodowisko_domyslne
    if przyjeta_w is not None and przyjeta_w["srodowisko"] != docelowe:
        raise FakturyError(
            f"Faktura {numer_korygowanej} została przyjęta w KSeF środowiska {przyjeta_w['srodowisko']!r}, "
            f"a korekta szłaby do {docelowe!r}. Korekta idzie tam, gdzie faktura korygowana: podaj "
            f"--srodowisko {przyjeta_w['srodowisko']}.",
            kod="faktury.korekta_niedozwolona")
    # Korekta nie niesie waluty ani kursu NBP faktury korygowanej (`faktury.korekta` nie przenosi ich z korygowanej),
    # a `DaneFaktury` odmawia korekty w walucie obcej. Odmowa przed rezerwacją numeru, nie błąd po wysyłce.
    # Nabywca spoza Polski odtwarza się z XML (`odtworz_z_bazy`), więc nie jest powodem odmowy.
    if f["waluta"] != "PLN":
        raise FakturyError(
            f"Korekta faktury {numer_korygowanej} w walucie {f['waluta']!r} nie jest jeszcze obsługiwana: "
            "korekta nie niesie waluty ani kursu NBP faktury korygowanej. "
            "Nic nie zostało wysłane ani zarezerwowane.",
            kod="faktury.korekta_niedozwolona")
    # Korekta idzie do KSeF w tym samym wywołaniu, więc jej data wystawienia to dzień wysyłki. Data z innego dnia
    # wsteczna albo przyszła: wysyłka i rozliczenie w okresie VAT (art. 29a ust. 13c ustawy o VAT) by się rozjechały.
    if data_wystawienia != dzisiaj:
        raise FakturyError(
            f"Korekta idzie do KSeF od razu, więc jej data wystawienia musi być dzisiejsza ({dzisiaj.isoformat()}), "
            f"a podano {data_wystawienia.isoformat()}. Korekta z innej daty wymagałaby wysyłki w innym dniu niż "
            "wystawienie, a program tego nie wykonuje. Wystaw korektę z dzisiejszą datą.",
            kod="faktury.korekta_niedozwolona")
    # Korekta z nierozstrzygniętą wysyłką (utracona odpowiedź KSeF) blokuje kolejną niezależnie od roku i statusu
    # szkicu. Straż przy wystawieniu (`odmow_gdy_otwarta`) patrzy tylko na szkic roku wystawienia, więc po zmianie
    # roku zarezerwowałaby nowy numer FK/RRRR/1 i wysłała drugą korektę tej samej faktury.
    otwarta = conn.execute(
        "SELECT k.id, k.numer FROM faktura_sprzedazy AS k "
        "WHERE k.koryguje_fakture_id = ? AND EXISTS ("
        "SELECT 1 FROM proba_wysylki_ksef AS p WHERE p.faktura_id = k.id AND p.zakonczono_ts IS NULL)",
        (f["id"],),
    ).fetchone()
    if otwarta is not None:
        odmow_gdy_otwarta(conn, otwarta["id"], otwarta["numer"])
    juz = conn.execute(
        "SELECT numer, status FROM faktura_sprzedazy "
        "WHERE koryguje_fakture_id = ? AND status IN ('wyslana', 'przyjeta', 'offline')",
        (f["id"],),
    ).fetchone()
    if juz is not None:
        raise FakturyError(
            f"Faktura {numer_korygowanej} ma już korektę {juz['numer']} (status "
            f"{juz['status']!r}). Kolejna korekta musiałaby liczyć „stan przed” od stanu "
            "po tamtej korekcie — tego program jeszcze nie robi i nie zgaduje.", kod="faktury.korekta_niedozwolona")

    # Korekta liczy „stan przed” z DOKUMENTU w KSeF, nie z tabel pomocniczych:
    # treść odtworzona z zapisanego XML musi go odbudować bajt w bajt.
    if f["seria"] == "ZAL":
        if kpir_model.saldo_przychodu_faktury(conn, f["id"]) != 0:
            raise FakturyError(
                f"Zaliczka {numer_korygowanej} jest już ujęta w KPiR przy wykonaniu zamówienia. "
                "Korekta zaliczki po wykonaniu zmieniłaby przychód, którego program nie przelicza.",
                kod="faktury.korekta_niedozwolona")
        # ROZ z nierozstrzygniętą wysyłką (utracona odpowiedź KSeF) mogła zostać przyjęta, choć jej szkic stoi w
        # `robocza`. Odmowa jak przy korekcie faktury: program nie zgaduje, czy ROZ już odjęło zaliczkę.
        otwarta_roz = conn.execute(
            "SELECT r.id, r.numer FROM rozliczenie_zaliczki AS rz "
            "JOIN faktura_sprzedazy AS r ON r.id = rz.rozliczenie_id "
            "WHERE rz.zaliczka_id = ? AND EXISTS ("
            "SELECT 1 FROM proba_wysylki_ksef AS p WHERE p.faktura_id = r.id AND p.zakonczono_ts IS NULL)",
            (f["id"],),
        ).fetchone()
        if otwarta_roz is not None:
            odmow_gdy_otwarta(conn, otwarta_roz["id"], otwarta_roz["numer"])
        # Zaliczka rozliczona fakturą ROZ: korekta zmieniłaby kwotę, którą ROZ już odjęło.
        rozliczona = conn.execute(
            "SELECT r.numer FROM rozliczenie_zaliczki AS rz "
            "JOIN faktura_sprzedazy AS r ON r.id = rz.rozliczenie_id "
            "WHERE rz.zaliczka_id = ? AND r.status NOT IN ('odrzucona', 'robocza')",
            (f["id"],),
        ).fetchone()
        if rozliczona is not None:
            raise FakturyError(
                f"Zaliczka {numer_korygowanej} jest już rozliczona fakturą {rozliczona[0]}. Korektę "
                f"zaliczki po rozliczeniu wystawia się jako korektę faktury rozliczeniowej (KOR_ROZ) "
                f"na {rozliczona[0]}. Taka korekta zmienia pozycje zamówienia, a kwoty zaliczek zostają "
                "jak w rozliczeniu; zmiany kwoty zaliczki po rozliczeniu program nie obsługuje.",
                kod="faktury.korekta_niedozwolona")
    try:
        korygowana = faktury_odtworz.odtworz_z_bazy(conn, f["id"])
        faktury_odtworz.sprawdz_odtworzenie(
            korygowana, Path(_sciezka_xml(conn, f["id"])).read_bytes()
        )
    except (FakturyError, ValueError, OSError) as blad:
        raise FakturyError(
            f"Treści faktury {numer_korygowanej} nie odtworzono pewnie z jej XML, więc "
            f"nie ma od czego liczyć korekty: {blad}", kod="faktury.korekta_niedozwolona") from blad
    # Usługa z art. 19a ust. 5 pkt 4 ma obowiązek VAT zależny od terminu płatności, a korekta dziedziczy
    # znacznik z korygowanej. Termin w JDG nie wynika z faktury korygowanej, więc bez tej odmowy `DaneFaktury`
    # zgłasza ValueError dopiero przy budowie treści w `wystaw`, czyli w CLI jako ślad stosu. Spółka dostaje
    # tę odmowę wcześniej (`uslugi.ksiegi_dokumenty`, `ksiegi.termin_niewskazany`), więc tutaj tylko KPiR.
    if kpir and f["seria"] != "ZAL" and korygowana.usluga_art19a_5pkt4 and termin_platnosci is None:
        raise FakturyError(
            f"Korekta faktury {numer_korygowanej} jest usługą z art. 19a ust. 5 pkt 4: obowiązek VAT zależy od "
            "terminu płatności, a termin nie wynika z faktury korygowanej i program go nie przenosi. Podaj termin "
            "korekty: w CLI `faktury koryguj --termin RRRR-MM-DD`, w oknie i na stronie pole „Termin płatności”.",
            kod="faktury.korekta_niedozwolona")
    # Treść korekty (pozycje „przed” i „po”, typ, przyczyna, daty) sprawdza i
    # buduje `faktury.korekta` — reguła 19: dane faktury konstruuje
    # wyłącznie `faktury/**`.
    # Miesiąc obowiązku korygowanej to okres, który rejestr VAT ujął dla jej sprzedaży. Nie zgaduje się go z P_6:
    # faktura wystawiona przed dostawą ma obowiązek z wystawienia (`rejestr_vat.model`).
    okres_obowiazku = _okres_rejestru_sprzedazy(conn, f["id"])
    # TypKorekty=1 ujmuje podwyższkę w okresie obowiązku, więc przejdzie tylko, gdy ten okres nie jest złożony w JPK
    # i (na torze KPiR) nie jest zamknięty. Od tego zależy, czy komunikat może go wskazać (`faktury.korekta`).
    from eliczydlo.uslugi import zamkniecie_okresu

    # Ryczałt nie prowadzi KPiR, więc jego faktura nie ma miesiąca KPiR do sprawdzenia (jak niżej). O formie
    # decyduje dzień wpisu, który miałaby korekta z TypKorekty=1.
    dzien_typu_1 = _dzien_ksiegowy_korekty(conn, korygowana_id=f["id"], typ_korekty=1, data_wystawienia=data_wystawienia)
    ryczalt_typu_1 = dzien_typu_1 is not None and podatki_profil.forma_ryczalt_dnia(conn, dzien_typu_1)
    typ_1_mozliwy = False
    if okres_obowiazku is not None and not rv_model.okres_zamkniety_jpk(conn, okres_obowiazku):
        kpir_zamkniety = (
            kpir and f["seria"] != "ZAL" and not f["faktura_do_paragonu"] and not ryczalt_typu_1
            and zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, okres_obowiazku)
        )
        typ_1_mozliwy = not kpir_zamkniety
    if f["seria"] == "ZAL":
        assert nowa_kwota_zaplaty is not None
        zbuduj_dane = faktury_korekta.przygotuj_korekte_zaliczki(
            korygowana,
            nr_ksef_korygowanej=f["nr_ksef"],
            nowa_kwota_zaplaty=nowa_kwota_zaplaty,
            przyczyna=przyczyna,
            typ_korekty=typ_korekty,
            data_wystawienia=data_wystawienia,
            termin_platnosci=termin_platnosci,
            okres_obowiazku=okres_obowiazku,
            typ_1_mozliwy=typ_1_mozliwy,
            przyczyna_od_wystawienia=przyczyna_od_wystawienia,
            data_przyczyny=data_przyczyny,
        )
    else:
        assert nowe_netto is not None
        zbuduj_dane = faktury_korekta.przygotuj_korekte(
            korygowana,
            nr_ksef_korygowanej=f["nr_ksef"],
            nowe_netto=nowe_netto,
            przyczyna=przyczyna,
            typ_korekty=typ_korekty,
            data_wystawienia=data_wystawienia,
            termin_platnosci=termin_platnosci,
            okres_obowiazku=okres_obowiazku,
            typ_1_mozliwy=typ_1_mozliwy,
            przyczyna_od_wystawienia=przyczyna_od_wystawienia,
            data_przyczyny=data_przyczyny,
        )

    # Ryczałt nie prowadzi KPiR: korekta jego faktury nie ma wpisu do odtworzenia ani miesiąca do sprawdzenia.
    # Forma korekty idzie za dniem jej wpisu, nie za datą wystawienia: przy TypKorekty=1 wpis jest w miesiącu korygowanej.
    dzien_ksiegowy = _dzien_ksiegowy_korekty(
        conn, korygowana_id=f["id"], typ_korekty=typ_korekty, data_wystawienia=data_wystawienia
    )
    ryczalt = (
        kpir
        and f["seria"] != "ZAL"
        and not f["faktura_do_paragonu"]
        and dzien_ksiegowy is not None
        and podatki_profil.forma_ryczalt_dnia(conn, dzien_ksiegowy)
    )
    if not kpir or f["seria"] == "ZAL" or f["faktura_do_paragonu"] or ryczalt:
        # Zaliczka nie jest w KPiR (art. 14 ust. 3 pkt 1 PIT), więc zamknięty miesiąc KPiR jej nie blokuje.
        # Księgi spółki (`kpir=False`) nie mają miesiąca KPiR; datę dekretów niesie korekta.
        rok_kpir = data_wystawienia.year
    else:
        rok_kpir, miesiac_kpir, data_zdarzenia = _okres_kpir_korekty(
            conn,
            korygowana_id=f["id"],
            numer_korygowanej=numer_korygowanej,
            typ_korekty=typ_korekty,
            data_wystawienia=data_wystawienia,
        )
        from eliczydlo.uslugi import zamkniecie_okresu

        if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, miesiac_kpir):
            raise FakturyError(
                f"Miesiąc {miesiac_kpir}, w którym ma być ujęta korekta, jest zamknięty. "
            "Korekta wysłana do KSeF nie miałaby wpisu w księdze — dlatego odmowa "
            "przed wysyłką.", kod="faktury.korekta_niedozwolona")
        # Te same odmowy przed numerem co przy przychodzie faktury (`_sprawdz_przychod_kpir_przed_numerem`):
        # bez remanentu roku albo po końcu działalności `_zaksieguj_korekte_w_kpir` odmawiałaby już po wysyłce.
        kpir_model.wymagaj_remanent(conn, rok_kpir)
        _wymagaj_przed_zakonczeniem(cfg, conn, data_zdarzenia)

    rejestr = conn.execute(
        "SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (f["id"],)
    ).fetchone()
    if rejestr is None:
        raise FakturyError(
            f"Faktura {numer_korygowanej} nie ma wiersza w rejestrze VAT sprzedaży, a z "
            "niego korekta bierze okres i oznaczenia GTU/TP.\n"
            "CO ZROBIĆ: `faktury dokoncz-ksiegowanie` dla faktury korygowanej, potem powtórz.", kod="faktury.korekta_niedozwolona")
    okres_vat = str(rejestr["okres"]) if typ_korekty == 1 else okres_miesieczny(data_wystawienia)
    # Złożony JPK, który niesie wiersz tego okresu (V7M za miesiąc i późniejsze, V7K wg reguły z
    # rejestr_vat.model), blokuje korektę tak samo jak przy zmianie wiersza po storno.
    if rv_model.okres_zamkniety_jpk(conn, okres_vat):
        raise FakturyError(
            f"JPK obejmujący okres {okres_vat} jest złożony albo wysłany bez znanego wyniku, a korekta ma "
            "skutek w tym okresie. Wymagałaby korekty złożonego JPK, której program nie robi. "
            f"CO ZROBIĆ: wystaw w KSeF poza programem korektę z TypKorekty={typ_korekty}, nadaj jej numer spoza serii FK "
            f"programu, potem ujmij ją w korekcie JPK_V7 za {okres_vat}. Nic nie zostało wysłane.",
            kod="faktury.korekta_niedozwolona")

    # ROZ: korekta rozlicza te same zaliczki co korygowana (lista zamrożona w `rozliczenie_zaliczki`).
    # Kolejność wierszy to kolejność `FakturaZaliczkowa` w XML korygowanej; korekta ją zachowuje, bo
    # odtworzenie KOR_ROZ paruje wiersze z XML po pozycji.
    zaliczki_ids: tuple[int, ...] = ()
    if f["seria"] == "ROZ":
        zaliczki_ids = faktury_odtworz.zaliczki_rozliczenia_ids(conn, f["id"])
    return _PlanKorekty(
        korygowana_id=f["id"],
        nabywca_nip=korygowana.nabywca.nip,
        potwierdzono_9a=bool(f["potwierdzono_9a"]),
        typ_korekty=typ_korekty,
        zbuduj_dane=zbuduj_dane,
        rok_kpir=rok_kpir,
        rodzaj_korygowanej={"FV": "VAT", "ZAL": "ZAL", "ROZ": "ROZ"}[f["seria"]],
        zaliczki_ids=zaliczki_ids,
        korygowana=korygowana,
        seria=f["seria"],
        faktura_do_paragonu=bool(f["faktura_do_paragonu"]),
        ryczalt=ryczalt,
    )


def _sciezka_xml(conn: sqlite3.Connection, faktura_id: int) -> str:
    wiersz = conn.execute(
        "SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None or not wiersz[0]:
        raise ValueError(f"Faktura sprzedaży #{faktura_id} nie ma zapisanego XML.")
    return str(wiersz[0])


def koryguj_i_zaksieguj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_korygowanej: str,
    nowe_netto: Mapping[int, Decimal] | None = None,
    nowa_kwota_zaplaty: Decimal | None = None,
    przyczyna: str,
    typ_korekty: int,
    data_wystawienia: date,
    termin_platnosci: date | None = None,
    srodowisko: str | None = None,
    http: httpx.Client | None = None,
    przyczyna_od_wystawienia: bool | None = None,
    data_przyczyny: date | None = None,
    potwierdzono_9a: bool = False,
    dzisiaj: date,
) -> WynikWystawieniaIZaksiegowania:
    """Faktura korygująca sprzedaży FA(3) (`RodzajFaktury=KOR`, seria
    `FK/{rok}/{nr}`): wystawienie, wysyłka do KSeF, PDF, wpis KPiR z
    różnicą przychodu, wiersz rejestru VAT z różnicami i eksport — ta
    sama droga co `wystaw_i_zaksieguj`, przez `faktury.wystaw.wystaw`.

    `nowe_netto` — nowa wartość netto pozycji korygowanej, po numerze
    pozycji (`NrWierszaFa` faktury korygowanej). Ilość, jednostka, nazwa i
    stawka zostają; cena jednostkowa wynika z nowej wartości.

    `przyczyna_od_wystawienia` — przy podwyżce w innym miesiącu niż obowiązek podatkowy faktury (TypKorekty=1 i 2)
    obowiązkowe: True, gdy przyczyna istniała już przy wystawieniu (TypKorekty=1 przechodzi, TypKorekty=2 wskazuje
    TypKorekty=1), False, gdy powstała później. Wtedy `data_przyczyny` to dzień, w którym powstała: TypKorekty=1 wymaga
    miesiąca obowiązku faktury, TypKorekty=2 miesiąca korekty. Inna data to odmowa z instrukcją
    (`faktury.korekta._sprawdz_podwyzke_z_innego_miesiaca`).

    `potwierdzono_9a` — potwierdzenie art. 9a z formularza (JDG): zapisuje się w wierszu korekty i w KPiR, a korekta
    dziedziczy potwierdzenie korygowanej faktury.

    `dzisiaj` — dzień wysyłki (wołający podaje dzisiejszą datę): korekta online ma datę wystawienia równą dzisiejszej.

    Odmowy (`FakturyError`, kod `faktury.korekta_niedozwolona`) padają PRZED rezerwacją numeru i
    wysyłką (reguła 8) — `_przygotuj_korekte`. Wysyłka wyłącznie w trybie
    online: korekta offline24 nie jest obsługiwana.

    Strony, miejsce wystawienia, data sprzedaży i tryb VAT pochodzą z XML
    faktury korygowanej (odtworzonego bajt w bajt), nie z konfiguracji ani
    z argumentów — korekta dotyczy tej samej transakcji. Rachunek do
    zapłaty i biała lista — jak przy każdej fakturze (`faktury.wystaw`)."""
    _wymagaj_kpir(cfg)
    plan = _przygotuj_korekte(
        cfg,
        conn,
        numer_korygowanej=numer_korygowanej,
        nowe_netto=nowe_netto,
        nowa_kwota_zaplaty=nowa_kwota_zaplaty,
        przyczyna=przyczyna,
        typ_korekty=typ_korekty,
        data_wystawienia=data_wystawienia,
        termin_platnosci=termin_platnosci,
        przyczyna_od_wystawienia=przyczyna_od_wystawienia,
        data_przyczyny=data_przyczyny,
        dzisiaj=dzisiaj,
        srodowisko=srodowisko,
    )
    marka = wizualizacja.marka_z_konfiguracji(cfg)
    zbuduj_dane = plan.zbuduj_dane

    with operacja(conn, kontekst):
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane,
            rok=data_wystawienia.year,
            nabywca_nip=plan.nabywca_nip,
            tryb="online",
            srodowisko=srodowisko,
            potwierdzono_9a=plan.potwierdzono_9a or potwierdzono_9a,
            seria="FK",
            koryguje_fakture_id=plan.korygowana_id,
            typ_korekty=plan.typ_korekty,
            zaliczki_ids=plan.zaliczki_ids,
            http=http,
        )
        dane: DaneFaktury | None = None
        try:
            # Ten sam powód drugiego `replace` co w `wystaw_i_zaksieguj`.
            dane = replace(
                zbuduj_dane(wynik.numer),
                rachunek_iban=wynik.rachunek_iban,
                rachunek_bank=wynik.rachunek_bank,
                metoda_kasowa=wynik.metoda_kasowa,
            )
            srodowisko_pdf = srodowisko or cfg.ksef_srodowisko_domyslne
            sciezka_pdf = wynik.sciezka_xml.with_suffix(".pdf")

            with transakcja(conn):
                dziennik.zapisz_probe(
                    conn,
                    operacja="faktura_korygujaca_zaksiegowanie",
                    encja="faktura_sprzedazy",
                    dane_przed={
                        "faktura_id": wynik.faktura_id,
                        "numer": wynik.numer,
                        "nr_ksef": wynik.nr_ksef,
                        "status_ksef": wynik.status,
                        "koryguje": numer_korygowanej,
                    },
                    encja_id=wynik.faktura_id,
                )
                conn.execute(
                    "UPDATE faktura_sprzedazy SET sciezka_pdf = ? WHERE id = ?",
                    (str(sciezka_pdf), wynik.faktura_id),
                )
                kpir_wpis_id: int | None = None
                odmowa_kpir: str | None = None
                try:
                    # Zaliczka nie jest przychodem (art. 14 ust. 3 pkt 1 PIT), więc nie idzie do KPiR.
                    # Faktura do paragonu jest już w raporcie kasy (§ 12 ust. 3 rozporządzenia o KPiR).
                    if plan.rodzaj_korygowanej != "ZAL" and not plan.faktura_do_paragonu and not plan.ryczalt:
                        kpir_wpis_id = _zaksieguj_korekte_w_kpir(cfg, conn, wynik.faktura_id)
                except (KpirError, FakturyError) as blad:
                    # Korekta jest już w KSeF: odmowa wraca wynikiem, rejestr VAT i PDF zostają.
                    # Miesiąc wpisu korekty to miesiąc korygowanej dla TypKorekty=1, a nie miesiąc wystawienia.
                    _, miesiac_wpisu, dzien_wpisu = _okres_kpir_korekty(
                        conn,
                        korygowana_id=plan.korygowana_id,
                        numer_korygowanej=numer_korygowanej,
                        typ_korekty=plan.typ_korekty,
                        data_wystawienia=dane.data_wystawienia,
                    )
                    odmowa_kpir = _odmowa_kpir_po_wysylce(
                        blad,
                        faktura_id=wynik.faktura_id,
                        numer=wynik.numer,
                        nr_ksef=wynik.nr_ksef,
                        miesiac=miesiac_wpisu,
                        dzien_przychodu=dzien_wpisu,
                        slad_dziennika="faktura_korygujaca_zaksiegowanie",
                    )
                    _zapisz_odmowe_kpir(conn, "faktura_korygujaca_zaksiegowanie", wynik.faktura_id, odmowa_kpir)
                # GTU i TP przechodzą z wiersza rejestru faktury korygowanej
                # (`rejestr_vat.model._okres_i_oznaczenia_korekty`).
                rejestr_vat_id = rv_model.zasilanie_sprzedaz(conn, wynik.faktura_id)
                dziennik.zapisz(
                    conn,
                    operacja="faktura_korygujaca_zaksiegowana",
                    encja="faktura_sprzedazy",
                    encja_id=wynik.faktura_id,
                    dane_po={
                        "faktura_id": wynik.faktura_id,
                        "numer": wynik.numer,
                        "koryguje_fakture_id": plan.korygowana_id,
                        "koryguje": numer_korygowanej,
                        "typ_korekty": plan.typ_korekty,
                        "przyczyna": dane.korekta.przyczyna if dane.korekta else None,
                        "roznica_netto": str(dane.netto),
                        "roznica_vat": str(dane.vat),
                        "roznica_brutto": str(dane.brutto),
                        "kpir_wpis_id": kpir_wpis_id,
                        "rejestr_vat_id": rejestr_vat_id,
                    },
                )
            # Zapis jest zatwierdzony: błąd PDF albo eksportu nie cofa KPiR ani rejestru VAT.
            # Wraca w `nie_dokonczono`, a zapisane pola zostają.
            niedokonczone: list[str] = []
            sciezka_wynik: Path | None = sciezka_pdf
            try:
                wizualizacja.generuj_pdf(
                    dane,
                    wynik.sciezka_xml.read_bytes(),
                    srodowisko=srodowisko_pdf,
                    nr_ksef=wynik.nr_ksef,
                    sciezka_wyjsciowa=sciezka_pdf,
                    marka=marka,
                )
            except Exception as blad_pdf:
                sciezka_wynik = None
                niedokonczone.append(
                    nie_dokonczono_po_wysylce(
                        conn,
                        faktura_id=wynik.faktura_id,
                        numer=wynik.numer,
                        nr_ksef=wynik.nr_ksef,
                        slad="faktura_korygujaca_zaksiegowanie",
                        blad=blad_pdf,
                    )
                )

            lata = sorted({data_wystawienia.year, plan.rok_kpir})
            eksport: list[Path] = []
            try:
                eksport = [plik for rok in lata for plik in eksportuj_po_zmianie(cfg, conn, rok)]
            except Exception as blad_eksportu:
                niedokonczone.append(
                    nie_dokonczono_po_wysylce(
                        conn,
                        faktura_id=wynik.faktura_id,
                        numer=wynik.numer,
                        nr_ksef=wynik.nr_ksef,
                        slad="faktura_korygujaca_zaksiegowanie",
                        blad=blad_eksportu,
                    )
                )
            return WynikWystawieniaIZaksiegowania(
                wystawienie=wynik,
                dane=dane,
                sciezka_pdf=sciezka_wynik,
                kpir_wpis_id=kpir_wpis_id,
                rejestr_vat_id=rejestr_vat_id,
                eksport=eksport,
                ostrzezenie_zapisu=_ostrzezenie_zapisu_przychodu(dane, kpir_wpis_id, ryczalt=plan.ryczalt),
                odmowa_kpir=odmowa_kpir,
                nie_dokonczono="\n\n".join(niedokonczone) or None,
            )
        except Exception as blad:
            # Faktura jest już w KSeF (`wynik`): każdy błąd po wysyłce wraca wynikiem z numerem, nie wyjątkiem.
            return WynikWystawieniaIZaksiegowania(
                wystawienie=wynik,
                dane=dane,
                sciezka_pdf=None,
                kpir_wpis_id=None,
                rejestr_vat_id=None,
                eksport=[],
                nie_dokonczono=nie_dokonczono_po_wysylce(
                    conn,
                    faktura_id=wynik.faktura_id,
                    numer=wynik.numer,
                    nr_ksef=wynik.nr_ksef,
                    slad="faktura_korygujaca_zaksiegowanie",
                    blad=blad,
                ),
            )


@dataclass(frozen=True)
class ZaliczkaNierozliczona:
    """Zaliczka ZAL bez przychodu w KPiR i bez faktury rozliczeniowej ROZ."""

    faktura_id: int
    numer: str
    data_wystawienia: str | None


_ZAPYTANIE_ZALICZKI_NIEROZLICZONE = """
SELECT f.id AS faktura_id, f.numer AS numer, f.data_wystawienia AS data_wystawienia,
       EXISTS (
           SELECT 1 FROM faktura_sprzedazy AS kz
            WHERE kz.koryguje_fakture_id = f.id AND kz.status IN ('wyslana', 'przyjeta', 'offline')
       ) AS ma_korekte
  FROM faktura_sprzedazy AS f
 WHERE f.seria = 'ZAL'
   AND f.status IN ('wyslana', 'przyjeta', 'offline')
   AND ROUND(COALESCE((
       SELECT SUM(CAST(k.kol9_wartosc_sprzedanych_towarow AS REAL) + CAST(k.kol10_pozostale_przychody AS REAL))
         FROM kpir_wpis AS k
        WHERE k.zrodlo_typ = 'faktura_sprzedazy' AND k.zrodlo_id = f.id), 0), 2) = 0
   AND NOT EXISTS (
       SELECT 1 FROM rozliczenie_zaliczki AS rz
         JOIN faktura_sprzedazy AS r ON r.id = rz.rozliczenie_id
        WHERE rz.zaliczka_id = f.id AND r.status NOT IN ('odrzucona', 'robocza'))
 ORDER BY f.rok, f.nr_w_roku
"""


def zaliczki_nierozliczone(conn: sqlite3.Connection) -> list[ZaliczkaNierozliczona]:
    """Zaliczki, które czekają na przychód: albo zamknięcie zamówienia fakturą ROZ, albo wykonanie
    (`zaksieguj_wykonanie_zaliczki`), gdy zaliczka pokryła całość.

    Lista jest informacyjna. Zaliczka w niej nie blokuje zamknięcia miesiąca, bo nie każda czeka
    na wykonanie od razu (zamknięcie zablokowałoby każdą zaliczkę zapisaną w miesiącu)."""
    wiersze = conn.execute(_ZAPYTANIE_ZALICZKI_NIEROZLICZONE).fetchall()
    return [
        ZaliczkaNierozliczona(
            faktura_id=int(w[0]),
            numer=str(w[1]),
            data_wystawienia=w[2],
        )
        for w in wiersze
        if not (w[3] and _zaliczka_zwrocona_w_calosci(conn, int(w[0])))
    ]


def _zaliczka_zwrocona_w_calosci(conn: sqlite3.Connection, zaliczka_id: int) -> bool:
    """Korekta ZAL do zera zwraca całą zapłatę, więc zaliczka nie czeka już na przychód. Kwotę bierze z XML po korekcie
    (`zaliczka_do_rozliczenia`). Gdy XML nie daje się odczytać, zaliczka zostaje na liście: program nie zgaduje zera."""
    try:
        zaliczka = faktury_odtworz.zaliczka_do_rozliczenia(conn, zaliczka_id).zaliczka
    except (FakturyError, ValueError, OSError):
        return False
    return zaliczka.kwota_zaplaty == 0


@dataclass(frozen=True)
class WykonanaZaliczka:
    faktura_id: int
    numer: str
    kpir_wpis_id: int
    netto: Decimal


@dataclass(frozen=True)
class WynikWykonaniaZaliczki:
    zaliczki: tuple[WykonanaZaliczka, ...]
    #: Suma netto zaliczek zestawu, czyli przychód zamówienia wpisany do KPiR.
    netto: Decimal
    eksport: list[Path]


def _wiersz_zaliczki_do_wykonania(conn: sqlite3.Connection, zaliczka_id: int) -> sqlite3.Row:
    """Odmowy dotyczące jednej zaliczki przed wykonaniem: ZAL, wysłana, nierozliczona fakturą ROZ, nieujęta w KPiR
    i bez nierozstrzygniętej wysyłki korekty albo rozliczenia. Wynik nieznany to możliwy drugi przychód tego samego
    netto, więc taka wysyłka blokuje wykonanie tak samo jak przy korekcie zaliczki."""
    wiersz: sqlite3.Row | None = conn.execute(
        "SELECT id, numer, seria, status, nr_ksef, nabywca_nip, nabywca_nazwa, nabywca_kod_kraju, "
        "potwierdzono_9a FROM faktura_sprzedazy WHERE id = ?",
        (zaliczka_id,),
    ).fetchone()
    if wiersz is None:
        raise FakturyError(f"Nie ma faktury o id={zaliczka_id}.", kod="faktury.wykonanie_zaliczki")
    if wiersz["seria"] != "ZAL":
        raise FakturyError(
            f"{wiersz['numer']} nie jest zaliczką (seria {wiersz['seria']}). Wykonanie zamówienia dotyczy "
            "zaliczki ZAL; zwykłą fakturę domyka `faktury dokoncz-ksiegowanie`.",
            kod="faktury.wykonanie_zaliczki",
        )
    if wiersz["status"] not in ("wyslana", "przyjeta", "offline"):
        raise FakturyError(
            f"Zaliczka {wiersz['numer']} ma status {wiersz['status']!r}; wykonanie księguje się "
            "tylko dla zaliczki wysłanej do KSeF.",
            kod="faktury.wykonanie_zaliczki",
        )
    rozliczona = conn.execute(
        "SELECT r.numer FROM rozliczenie_zaliczki AS rz "
        "JOIN faktura_sprzedazy AS r ON r.id = rz.rozliczenie_id "
        "WHERE rz.zaliczka_id = ? AND r.status NOT IN ('odrzucona', 'robocza')",
        (zaliczka_id,),
    ).fetchone()
    if rozliczona is not None:
        raise FakturyError(
            f"Zaliczka {wiersz['numer']} jest już rozliczona fakturą {rozliczona[0]}: przychód wpisze "
            "ta faktura rozliczeniowa.",
            kod="faktury.wykonanie_zaliczki",
        )
    saldo = kpir_model.saldo_przychodu_faktury(conn, zaliczka_id)
    if saldo != 0:
        raise FakturyError(
            f"Przychód z zaliczki {wiersz['numer']} jest już w KPiR (saldo {saldo} zł).",
            kod="faktury.wykonanie_zaliczki",
        )
    # Korekta tej zaliczki i faktury rozliczające ją: każda z otwartą wysyłką (próba bez wyniku) blokuje wykonanie.
    powiazane = conn.execute(
        "SELECT id, numer FROM faktura_sprzedazy WHERE koryguje_fakture_id = ? "
        "UNION SELECT r.id, r.numer FROM rozliczenie_zaliczki AS rz "
        "JOIN faktura_sprzedazy AS r ON r.id = rz.rozliczenie_id WHERE rz.zaliczka_id = ?",
        (zaliczka_id, zaliczka_id),
    ).fetchall()
    for id_powiazanej, numer_powiazanej in powiazane:
        odmow_gdy_otwarta(conn, int(id_powiazanej), str(numer_powiazanej))
    return wiersz


PozycjeZamowienia = tuple[tuple[str, Decimal, str, Decimal, str, bool], ...]


def _pozycje_zamowienia(pozycje: tuple[PozycjaFaktury, ...]) -> PozycjeZamowienia:
    """Pozycje zamówienia do porównania zestawu zaliczek: nazwa, ilość, jednostka, cena netto, stawka VAT i
    załącznik 15. Kolejność odpada, bo o zamówieniu decyduje zestaw pozycji, a nie kolejność na wydruku."""
    return tuple(sorted((p.nazwa, p.ilosc, p.jm, p.cena_netto, p.stawka_vat, p.zalacznik_15) for p in pozycje))


#: Rodzaj pozycji z załącznika nr 15 na wystawionej fakturze: napis z CLI, okna i strony -> wartość kolumny.
_RODZAJE_ZAL15 = {"towar": 1, "usluga": 0}
#: Statusy faktury wystawionej, jak w rejestrze sprzedaży i w bramce JPK_V7K.
_STATUSY_WYSTAWIONE_ZAL15 = ("wyslana", "przyjeta", "offline")


def _napis_rodzaju_zal15(wartosc: int | None) -> str | None:
    if wartosc is None:
        return None
    return "towar" if wartosc == 1 else "usluga"


def ustaw_rodzaj_zal15(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_id: int,
    lp: int,
    rodzaj: str,
) -> None:
    """Oznacza pozycję wystawionej faktury z załącznika nr 15 jako towar albo usługę. Próg JPK_V7K (art. 99 ust. 3a
    pkt 2 ustawy o VAT) liczy się tylko z towarów, więc bez tego oznaczenia bramka odmawia kwartalnej deklaracji.
    Jedna droga dla CLI, okna i strony.

    Odmowa, gdy rodzaj jest spoza towar/usluga, pozycja nie jest z załącznika nr 15 albo faktura nie jest wystawiona.
    Zmienia tylko `towar_zal15`: XML faktury zostaje bez zmian. Poprzednia i nowa wartość idą do dziennika zdarzeń."""
    if rodzaj not in _RODZAJE_ZAL15:
        raise NieprawidloweDaneError(
            f"Rodzaj pozycji z załącznika nr 15 to towar albo usluga, otrzymano {rodzaj!r}.",
            kod="faktury.zal15_rodzaj",
        )
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT f.numer, f.status, p.zalacznik_15, p.towar_zal15, p.id "
            "FROM pozycja_faktury_sprzedazy AS p JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id "
            "WHERE p.faktura_id = ? AND p.lp = ?",
            (faktura_id, lp),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Faktura id={faktura_id} nie ma pozycji nr {lp}.", kod="faktury.pozycja_brak"
            )
        numer, status, zalacznik_15, przed, pozycja_id = wiersz
        if status not in _STATUSY_WYSTAWIONE_ZAL15:
            raise FakturyError(
                f"Faktura {numer} ma status {status!r}: rodzaj pozycji z załącznika nr 15 oznacza się tylko na "
                "fakturze wystawionej (wysłanej, przyjętej albo offline).",
                kod="faktury.zal15_nie_wystawiona",
            )
        if not zalacznik_15:
            raise FakturyError(
                f"Pozycja {lp} faktury {numer} nie jest z załącznika nr 15: rodzaj towar albo usługa dotyczy "
                "tylko takiej pozycji.",
                kod="faktury.zal15_bez_zalacznika",
            )
        conn.execute(
            "UPDATE pozycja_faktury_sprzedazy SET towar_zal15 = ? WHERE id = ?",
            (_RODZAJE_ZAL15[rodzaj], pozycja_id),
        )
        dziennik.zapisz(
            conn,
            operacja="faktura_rodzaj_zal15",
            encja="faktura_sprzedazy",
            dane_przed={"lp": lp, "towar_zal15": _napis_rodzaju_zal15(przed)},
            dane_po={"lp": lp, "towar_zal15": rodzaj},
            encja_id=faktura_id,
        )


def _przygotuj_wykonanie_zaliczki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zaliczki_ids: tuple[int, ...],
    *,
    data_wykonania: date,
) -> tuple[list[sqlite3.Row], list[DaneZaliczki]]:
    """Przychód z zaliczek, które razem pokryły całe zamówienie: netto każdej wpada do KPiR w dniu wykonania
    usługi (art. 14 ust. 1c PIT), nie w dniu wpłaty. Faktura końcowa nie powstaje, bo zaliczki nie objęły
    tylko części zapłaty (art. 106f ust. 3 ustawy o VAT).

    Jedna zaliczka może pokryć zamówienie w całości, ale tak samo kilka zaliczek tego samego nabywcy, z których
    każda niesie w XML pełne zamówienie. Suma brutto zestawu musi równać się brutto zamówienia; cena zamówienia
    bierze się z pozycji XML zaliczek, a nie z wpisu właściciela. Pozycje każdej zaliczki muszą być te same, bo
    zaliczki o tym samym brutto mogą należeć do różnych zamówień. Odmowy padają przed zapisem."""
    _wymagaj_kpir(cfg)
    if not zaliczki_ids:
        raise FakturyError("Podaj co najmniej jedną zaliczkę zamówienia.", kod="faktury.wykonanie_zaliczki")
    if len(set(zaliczki_ids)) != len(zaliczki_ids):
        raise FakturyError("Ta sama zaliczka jest podana dwa razy.", kod="faktury.wykonanie_zaliczki")
    conn.row_factory = sqlite3.Row
    wiersze = [_wiersz_zaliczki_do_wykonania(conn, zaliczka_id) for zaliczka_id in zaliczki_ids]
    pierwszy = wiersze[0]
    zamowienie_brutto: Decimal | None = None
    pozycje_zamowienia: PozycjeZamowienia | None = None
    zaliczki: list[DaneZaliczki] = []
    for wiersz in wiersze:
        zamowienie = faktury_odtworz.odtworz_z_bazy(conn, wiersz["id"])
        brutto = podsumuj_pozycje(
            zamowienie.pozycje,
            zamowienie.data_wystawienia,
            nabywca_podatnik=zamowienie.nabywca.czy_podatnik,
        ).brutto
        pozycje = _pozycje_zamowienia(zamowienie.pozycje)
        if zamowienie_brutto is None:
            zamowienie_brutto = brutto
            pozycje_zamowienia = pozycje
        elif brutto != zamowienie_brutto:
            raise FakturyError(
                f"Zaliczka {wiersz['numer']} niesie zamówienie {brutto} zł brutto, a {pierwszy['numer']} "
                f"{zamowienie_brutto} zł brutto: to nie jest jedno zamówienie.",
                kod="faktury.wykonanie_zaliczki",
            )
        elif pozycje != pozycje_zamowienia:
            raise FakturyError(
                f"Zaliczka {wiersz['numer']} niesie inne pozycje zamówienia niż {pierwszy['numer']} (nazwa, ilość, "
                "cena, stawka VAT albo załącznik 15): to nie jest jedno zamówienie. Zaliczki o tym samym brutto "
                "mogą należeć do różnych zamówień, więc program nie łączy ich w jedno wykonanie.",
                kod="faktury.wykonanie_zaliczki",
            )
        if wiersz["nabywca_nip"] != pierwszy["nabywca_nip"]:
            raise FakturyError(
                f"Zaliczka {wiersz['numer']} ma innego nabywcę niż {pierwszy['numer']}: zestaw zaliczek "
                "jednego zamówienia ma jednego nabywcę.",
                kod="faktury.wykonanie_zaliczki",
            )
        zaliczki.append(faktury_odtworz.zaliczka_do_rozliczenia(conn, wiersz["id"]).zaliczka)
    assert zamowienie_brutto is not None
    suma = sum((z.kwota_zaplaty for z in zaliczki), Decimal("0.00"))
    numery = ", ".join(str(w["numer"]) for w in wiersze)
    if suma < zamowienie_brutto:
        raise FakturyError(
            f"Zaliczki {numery} wynoszą razem {suma} zł brutto, a zamówienie {zamowienie_brutto} zł brutto: "
            "zaliczka nie pokryła całości. Wykonanie nie księguje części zaliczki; przychód z takiej zaliczki "
            "wpisuje faktura rozliczeniowa (ROZ) na tę zaliczkę.",
            kod="faktury.wykonanie_zaliczki",
        )
    if suma > zamowienie_brutto:
        raise FakturyError(
            f"Zaliczki {numery} wynoszą razem {suma} zł brutto, a zamówienie {zamowienie_brutto} zł brutto: "
            "zaliczka przekracza zamówienie. Nadpłaty program nie księguje jako przychodu tego zamówienia.",
            kod="faktury.wykonanie_zaliczki",
        )
    dzisiaj = zegar.teraz().date()
    if data_wykonania > dzisiaj:
        raise FakturyError(
            f"Wykonanie zamówienia nie może być po dzisiejszym dniu ({dzisiaj:%d.%m.%Y}), a podano "
            f"{data_wykonania:%d.%m.%Y}. Przychód z zaliczki wpisuje się w dniu wykonania usługi, który już nastąpił.",
            kod="faktury.wykonanie_zaliczki",
        )
    ostatnia_wplata = max(z.data_otrzymania for z in zaliczki)
    if data_wykonania < ostatnia_wplata:
        raise FakturyError(
            f"Wykonanie zamówienia {data_wykonania:%d.%m.%Y} jest przed wpłatą zaliczki ({ostatnia_wplata:%d.%m.%Y}). "
            "Usługi nie wykonuje się przed wpłatą, a przychód z zaliczki wpisuje się w dniu wykonania.",
            kod="faktury.wykonanie_zaliczki",
        )
    _wymagaj_nie_ryczalt(conn, data_wykonania)
    _wymagaj_przed_zakonczeniem(cfg, conn, data_wykonania)
    return wiersze, zaliczki


def zaksieguj_wykonanie_zaliczki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zaliczki_ids: tuple[int, ...],
    *,
    data_wykonania: date,
    kontekst: Kontekst,
) -> WynikWykonaniaZaliczki:
    """Zapisuje przychód z zaliczek wykonania. Odmowy i zapisy idzą w jednej transakcji (BEGIN IMMEDIATE), a eksport
    po niej, więc kontrola “już ujmowane” widzi ten sam stan, który zapis zmienia."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersze, zaliczki = _przygotuj_wykonanie_zaliczki(
                cfg, conn, zaliczki_ids, data_wykonania=data_wykonania
            )
            wykonane: list[WykonanaZaliczka] = []
            for wiersz, zaliczka in zip(wiersze, zaliczki):
                kpir_wpis_id = kpir_model.zaksieguj_przychod(
                    conn,
                    rok=data_wykonania.year,
                    miesiac=okres_miesieczny(data_wykonania),
                    data_zdarzenia=data_wykonania,
                    kraj_kontrahenta=wiersz["nabywca_kod_kraju"],
                    nip_kontrahenta=wiersz["nabywca_nip"],
                    nazwa_kontrahenta=wiersz["nabywca_nazwa"],
                    opis=f"Wykonanie zamówienia, zaliczka {wiersz['numer']}",
                    kwota_netto=zaliczka.netto,
                    nip_pracodawcow=cfg.nip_pracodawcow,
                    nr_ksef=wiersz["nr_ksef"],
                    potwierdzono_9a=bool(wiersz["potwierdzono_9a"]),
                    zrodlo_id=wiersz["id"],
                )
                dziennik.zapisz(
                    conn,
                    operacja="faktura_wykonanie_zaliczki",
                    encja="faktura_sprzedazy",
                    dane_przed={"faktura_id": wiersz["id"], "numer": wiersz["numer"]},
                    dane_po={
                        "kpir_wpis_id": kpir_wpis_id,
                        "netto": str(zaliczka.netto),
                        "data_wykonania": data_wykonania.isoformat(),
                    },
                )
                wykonane.append(
                    WykonanaZaliczka(
                        faktura_id=int(wiersz["id"]),
                        numer=str(wiersz["numer"]),
                        kpir_wpis_id=kpir_wpis_id,
                        netto=zaliczka.netto,
                    )
                )
        eksport = eksportuj_po_zmianie(cfg, conn, data_wykonania.year)

    return WynikWykonaniaZaliczki(
        zaliczki=tuple(wykonane),
        netto=sum((w.netto for w in wykonane), Decimal("0.00")),
        eksport=eksport,
    )


def _ostatni_dodatni_wpis_kpir(wpisy: list[sqlite3.Row]) -> sqlite3.Row | None:
    """Ostatni wpis KPiR z przychodem dodatnim (kol. 9 + kol. 10 > 0). Storno cofnięcia bierze z niego rok, miesiąc i datę."""
    dodatnie = [
        w
        for w in wpisy
        if Decimal(str(w["kol9_wartosc_sprzedanych_towarow"]))
        + Decimal(str(w["kol10_pozostale_przychody"])) > 0
    ]
    return dodatnie[-1] if dodatnie else None


@dataclass(frozen=True)
class PodgladCofniecia:
    """Co cofnięcie wykonania zaliczki zrobi: kwota i miesiąc KPiR, do którego trafi storno. Odczyt bez zapisu."""

    faktura_id: int
    numer: str
    netto: Decimal
    miesiac: str
    data_zdarzenia: date


def _zaliczka_do_cofniecia(conn: sqlite3.Connection, zaliczka_id: int) -> PodgladCofniecia:
    """Odmowy cofnięcia bez zapisu: nie ZAL, saldo 0, brak dodatniego wpisu, zamknięty miesiąc."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT id, numer, seria FROM faktura_sprzedazy WHERE id = ?", (zaliczka_id,)
    ).fetchone()
    if wiersz is None:
        raise FakturyError(f"Nie ma faktury o id={zaliczka_id}.", kod="faktury.wykonanie_zaliczki")
    if wiersz["seria"] != "ZAL":
        raise FakturyError(
            f"{wiersz['numer']} nie jest zaliczką (seria {wiersz['seria']}). Cofa się wykonanie zaliczki ZAL.",
            kod="faktury.wykonanie_zaliczki",
        )
    saldo = kpir_model.saldo_przychodu_faktury(conn, zaliczka_id)
    if saldo == 0:
        raise FakturyError(
            f"Zaliczka {wiersz['numer']} nie ma przychodu w KPiR (saldo 0,00 zł): nie ma czego cofać.",
            kod="faktury.wykonanie_zaliczki",
        )
    wpisy = conn.execute(
        "SELECT rok, miesiac, data_zdarzenia, kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody "
        "FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ? ORDER BY id",
        (zaliczka_id,),
    ).fetchall()
    wzorzec = _ostatni_dodatni_wpis_kpir(wpisy)
    if wzorzec is None:
        raise FakturyError(
            f"Zaliczka {wiersz['numer']} ma saldo {saldo} zł, a żadnego dodatniego wpisu KPiR, z którego wziąłby się "
            "miesiąc storna. Program nie zgaduje miesiąca.",
            kod="faktury.wykonanie_zaliczki",
        )
    miesiac = str(wzorzec["miesiac"])
    if kpir_model.czy_miesiac_zamkniety(conn, miesiac):
        raise FakturyError(
            f"Przychód zaliczki {wiersz['numer']} jest w zamkniętym miesiącu KPiR ({miesiac}). Dla zamkniętego "
            "miesiąca program nie ma drogi do cofnięcia wykonania. CO ZROBIĆ: uzgodnij z biurem sposób ujęcia.",
            kod="faktury.w_zamknietym_miesiacu",
        )
    return PodgladCofniecia(
        faktura_id=int(wiersz["id"]),
        numer=str(wiersz["numer"]),
        netto=saldo,
        miesiac=miesiac,
        data_zdarzenia=date.fromisoformat(str(wzorzec["data_zdarzenia"])),
    )


def podglad_cofniecia_wykonania(conn: sqlite3.Connection, zaliczka_id: int) -> PodgladCofniecia:
    """Odczyt bez zapisu dla pytania przed cofnięciem: numer, kwota netto i miesiąc KPiR, do którego trafi storno."""
    return _zaliczka_do_cofniecia(conn, zaliczka_id)


@dataclass(frozen=True)
class ZaliczkaZPrzychodem:
    """Zaliczka ZAL z przychodem w KPiR: kandydatka do cofnięcia wykonania. Miesiąc i dzień to pozycja, na którą trafi storno."""

    faktura_id: int
    numer: str
    netto: Decimal
    miesiac: str
    data_zdarzenia: date


def zaliczki_z_przychodem(conn: sqlite3.Connection) -> list[ZaliczkaZPrzychodem]:
    """Zaliczki ZAL, których saldo przychodu w KPiR jest różne od zera, czyli wykonane i jeszcze nie cofnięte. Tylko
    odczyt. Zaliczka w zamkniętym miesiącu też się pojawia: odmowę cofnięcia wydaje usługa z powodem."""
    conn.row_factory = sqlite3.Row
    wynik: list[ZaliczkaZPrzychodem] = []
    for zaliczka in conn.execute(
        "SELECT id, numer FROM faktura_sprzedazy WHERE seria = 'ZAL' ORDER BY rok, nr_w_roku"
    ).fetchall():
        if kpir_model.saldo_przychodu_faktury(conn, zaliczka["id"]) == 0:
            continue
        wpisy = conn.execute(
            "SELECT rok, miesiac, data_zdarzenia, kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody "
            "FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ? ORDER BY id",
            (zaliczka["id"],),
        ).fetchall()
        wzorzec = _ostatni_dodatni_wpis_kpir(wpisy)
        if wzorzec is None:
            continue
        wynik.append(
            ZaliczkaZPrzychodem(
                faktura_id=int(zaliczka["id"]),
                numer=str(zaliczka["numer"]),
                netto=kpir_model.saldo_przychodu_faktury(conn, zaliczka["id"]),
                miesiac=str(wzorzec["miesiac"]),
                data_zdarzenia=date.fromisoformat(str(wzorzec["data_zdarzenia"])),
            )
        )
    return wynik


@dataclass(frozen=True)
class WynikCofnieciaWykonania:
    faktura_id: int
    numer: str
    kpir_wpis_id: int
    netto: Decimal
    miesiac: str
    eksport: list[Path]


def cofnij_wykonanie_zaliczki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zaliczka_id: int,
    powod: str,
    *,
    kontekst: Kontekst,
) -> WynikCofnieciaWykonania:
    """Pomyłkowe wykonanie zaliczki: storno przychodu w KPiR zamiast kasowania wpisu. Wpis KPiR zostaje, storno idzie
    ujemnym wierszem w miesiącu wykonania, a saldo zaliczki wraca do zera. Odmowy (w tym pusty powód) przed zapisem."""
    _wymagaj_kpir(cfg)
    if not powod.strip():
        raise FakturyError(
            "Podaj powód cofnięcia wykonania. Powód zostaje w dzienniku przy stornie.",
            kod="faktury.wykonanie_zaliczki",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            podglad = _zaliczka_do_cofniecia(conn, zaliczka_id)
            wpisy = conn.execute(
                "SELECT rok, miesiac, data_zdarzenia, kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody "
                "FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ? ORDER BY id",
                (zaliczka_id,),
            ).fetchall()
            wzorzec = _ostatni_dodatni_wpis_kpir(wpisy)
            if wzorzec is None:
                raise FakturyError("Brak dodatniego wpisu do storna.", kod="faktury.wykonanie_zaliczki")
            faktura = conn.execute(
                "SELECT numer, nr_ksef, nabywca_kod_kraju, nabywca_nip, nabywca_nazwa FROM faktura_sprzedazy WHERE id = ?",
                (zaliczka_id,),
            ).fetchone()
            kpir_wpis_id = kpir_model.zaksieguj_przychod(
                conn,
                rok=int(wzorzec["rok"]),
                miesiac=podglad.miesiac,
                data_zdarzenia=podglad.data_zdarzenia,
                kraj_kontrahenta=faktura["nabywca_kod_kraju"],
                nip_kontrahenta=faktura["nabywca_nip"],
                nazwa_kontrahenta=faktura["nabywca_nazwa"],
                opis=f"Cofnięcie wykonania zamówienia, zaliczka {podglad.numer}: {powod.strip()}",
                kwota_netto=-podglad.netto,
                nip_pracodawcow=cfg.nip_pracodawcow,
                nr_ksef=faktura["nr_ksef"],
                potwierdzono_9a=True,
                zrodlo_id=zaliczka_id,
            )
            dziennik.zapisz(
                conn,
                operacja="faktura_wykonanie_zaliczki_cofniete",
                encja="faktura_sprzedazy",
                dane_przed={"faktura_id": zaliczka_id, "numer": podglad.numer, "saldo": str(podglad.netto)},
                dane_po={
                    "kpir_wpis_id": kpir_wpis_id,
                    "netto": str(-podglad.netto),
                    "miesiac": podglad.miesiac,
                    "powod": powod.strip(),
                },
            )
        eksport = eksportuj_po_zmianie(cfg, conn, podglad.data_zdarzenia.year)
    return WynikCofnieciaWykonania(
        faktura_id=zaliczka_id,
        numer=podglad.numer,
        kpir_wpis_id=kpir_wpis_id,
        netto=-podglad.netto,
        miesiac=podglad.miesiac,
        eksport=eksport,
    )


@dataclass(frozen=True)
class FakturaOdrzucona:
    """Faktura, której KSeF odmówił przyjęcia."""

    faktura_id: int
    numer: str
    rok: int
    data_wystawienia: str | None
    nabywca_nip: str | None
    nabywca_nazwa: str | None
    brutto: str | None
    powod: str | None
    zastapiona_przez: str | None
    seria: str

    @property
    def do_zalatwienia(self) -> bool:
        return self.zastapiona_przez is None


def odrzucone(conn: sqlite3.Connection) -> list[FakturaOdrzucona]:
    """Faktury odrzucone przez KSeF, z informacją, czy któraś już je
    zastąpiła.

    Odrzucona faktura nie znika i nie da się jej odhaczyć: nie ma jej w
    KSeF, a jej numer został zużyty. Jeśli była offline, jej ujęcie w KPiR
    i rejestrze VAT zdejmuje dopiero zastępcza. Jedynym
    domknięciem jest faktura zastępcza (dla korekty: ponowna korekta tej samej faktury) — i dopóki jej nie ma, ta lista ma
    o tym przypominać."""
    wiersze = conn.execute(
        f"""
        SELECT f.id, f.numer, f.rok, f.data_wystawienia, f.nabywca_nip,
               f.nabywca_nazwa, f.brutto, f.powod_odrzucenia,
               COALESCE(z.numer, (
                   SELECT k.numer FROM faktura_sprzedazy AS k
                    WHERE f.seria = 'FK' AND k.seria = 'FK' AND k.koryguje_fakture_id = f.koryguje_fakture_id
                      AND k.id > f.id AND k.status IN ('przyjeta', 'wyslana', 'offline')
               )), f.seria
          FROM faktura_sprzedazy AS f
          LEFT JOIN faktura_sprzedazy AS z ON z.zastepuje_fakture_id = f.id
         WHERE f.status = 'odrzucona'
           AND NOT {warunek_zamkniety_bez_proby('f.id')}
         ORDER BY f.rok, f.nr_w_roku
        """
    ).fetchall()
    return [
        FakturaOdrzucona(
            faktura_id=w[0],
            numer=w[1],
            rok=w[2],
            data_wystawienia=w[3],
            nabywca_nip=w[4],
            nabywca_nazwa=w[5],
            brutto=w[6],
            powod=w[7],
            zastapiona_przez=w[8],
            seria=w[9],
        )
        for w in wiersze
    ]


def faktura_po_numerze(conn: sqlite3.Connection, numer: str) -> int | None:
    """Identyfikator faktury o podanym numerze — właściciel operuje
    numerem z faktury, nie identyfikatorem wiersza w bazie."""
    wiersz = conn.execute(
        "SELECT id FROM faktura_sprzedazy WHERE numer = ?", (numer,)
    ).fetchone()
    return None if wiersz is None else int(wiersz[0])
